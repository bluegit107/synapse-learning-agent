"""업로드 후 전체 파이프라인 오케스트레이션 — 백그라운드 태스크의 진입점 하나.

각 단계(ingestion/cards/metrics)는 5.2가 정한 자기 책임만 진다. 이 모듈은 그것들을
업로드 시점에 순서대로 엮기만 한다 — "언제 무엇을 트리거하는가"의 정책만 여기 있다.
"""
from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID

from sqlalchemy import select

from app.agents.consent import has_llm_consent
from app.agents.ingestion import prepare_document, run_document
from app.db import SessionLocal
from app.models import SourceDocument
from app.schemas import IngestionSummary

log = logging.getLogger(__name__)

# 문서 처리 작업 큐 — 요청 연결과 분리된 프로세스 전역 스레드 풀.
# FastAPI BackgroundTasks는 응답 후에도 "같은 HTTP 연결" 안에서 돌아서, keep-alive 연결로 온 다음 요청
# (두 번째 파일 업로드, 문서 목록 새로고침)이 앞 문서 처리(수 분)가 끝날 때까지 멈췄다(실측).
# 동시에 처리할 문서 수. LLM 호출 총량은 _shared.BACKGROUND_LLM_CONCURRENCY가 따로 묶는다.
DOCUMENT_WORKERS = 4
_jobs = ThreadPoolExecutor(max_workers=DOCUMENT_WORKERS, thread_name_prefix="ingest")
# 이 프로세스에 큐잉됐거나 처리 중인 문서. "멈췄는가"는 경과 시간이 아니라 여기 없음으로 판단한다 —
# 시간 기준(15분)은 큐에서 순서를 기다리는 정상 문서를 멈춘 것으로 오판해 같은 문서를 두 번 처리했다(실측: 원자문서 중복).
_active: set[UUID] = set()
_active_lock = threading.Lock()


def is_active(source_id: UUID) -> bool:
    with _active_lock:
        return source_id in _active


def _submit(fn, source_id: UUID) -> bool:
    with _active_lock:
        if source_id in _active:
            return False  # 이미 큐에 있거나 처리 중 — 중복 실행하지 않는다
        _active.add(source_id)

    def run() -> None:
        try:
            fn(source_id)
        finally:
            with _active_lock:
                _active.discard(source_id)

    _jobs.submit(run)
    return True


def enqueue_upload(source_id: UUID) -> bool:
    return _submit(process_upload, source_id)


def enqueue_continue(source_id: UUID) -> bool:
    """확인(confirm) 뒤 또는 재개 시 — 구조 단계를 건너뛰고 심층 처리만."""
    return _submit(_continue_logged, source_id)


# 이전 이름 호환(API·테스트): indexing에서 멈춘 문서를 이어서 처리한다 — 새 파이프라인에서는 run_document가 멱등이다
enqueue_finish = enqueue_continue


def _consented(source_id: UUID) -> bool:
    """ — 심층 처리(외부 LLM·임베딩 전송) 직전에 한 번 더 본다. API 게이트를 통과한 뒤 동의를 철회했거나,
    재기동 재개(resume_unfinished)처럼 요청 없이 시작되는 경로를 막는다. 동의가 없으면 확인 대기로 되돌린다 —
    사용자가 다시 동의하고 확인을 누르면 이어서 처리된다(끝난 청크는 건너뛴다)."""
    db = SessionLocal()
    try:
        doc = db.get(SourceDocument, source_id)
        if doc is None:
            return False
        if has_llm_consent(db, doc.user_id):
            return True
        doc.status = "awaiting_confirmation"
        db.commit()
        log.warning("consent_required: source %s held before deep processing", source_id)
        return False
    finally:
        db.close()


def _continue_logged(source_id: UUID) -> None:
    try:
        if not _consented(source_id):
            return
        run_document(source_id)
    except Exception:
        log.exception("run_document crashed for source %s", source_id)


def resume_unfinished() -> int:
    """서버 기동 시 이전 프로세스가 끝내지 못한 문서를 다시 큐에 넣는다.

    pending은 구조 단계부터(비용 없음), indexing은 심층 처리를 이어서 한다 — 끝난 청크·관계 배치·카드는
    progress와 기존 행으로 건너뛰므로 재시작해도 이미 쓴 비용을 다시 쓰지 않는다(잃는 것 개선).
    awaiting_confirmation은 사용자 확인을 기다리는 정상 상태라 건드리지 않는다.
    단일 프로세스 배포(uvicorn 워커 1개) 전제 — 워커가 여럿이면 중복 실행된다.
    """
    db = SessionLocal()
    try:
        rows = db.execute(
            select(SourceDocument.id, SourceDocument.status).where(SourceDocument.status.in_(("pending", "indexing")))
        ).all()
    finally:
        db.close()
    for source_id, status in rows:
        (enqueue_upload if status == "pending" else enqueue_continue)(source_id)
    return len(rows)


def process_upload(source_id: UUID) -> IngestionSummary | None:
    """1) 구조 파싱(LLM 없음) → 목차 스켈레톤·비용 추정 → 확인이 필요하면 awaiting_confirmation에서 멈춘다.
    2) 확인이 필요 없으면(설정) 바로 심층 처리(분해 → 승격 → 관계·카드) → ready.

    ready는 "사용자가 그래프·카드에서 이 문서를 볼 수 있다"는 뜻이다. 처리 중에도 끝난 청크·배치는 바로 보인다.
    """
    try:
        state = prepare_document(source_id)
        if state != "indexing" or not _consented(source_id):
            return None
        return run_document(source_id)
    except Exception:  # 백그라운드 태스크라 여기서 남기지 않으면 흔적이 없다
        log.exception("process_upload crashed for source %s", source_id)
        return None
