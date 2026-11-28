"""agents/ingestion.py 파이프라인 배선 — Mock LLM으로 OPENROUTER_API_KEY 없이 검증한다.

Postgres가 떠 있어야 돈다(실제 기록까지 확인하는 통합 테스트라서). 연결 실패 시 자동 skip —
`make test`의 "DB 없이도 전체가 돈다" 원칙을 깨지 않는다. 생성한 행은 테스트 종료 시
직접 정리한다(User 삭제 → 거의 전부 CASCADE, llm_calls만 SET NULL이라 별도 삭제).
"""
import uuid

import pytest
from sqlalchemy import func, select

from app.agents import ingestion
from app.agents.ingestion import prepare_document, run_document, run_ingestion
from app.core.llm import MockLLMProvider
from app.core.mock_llm import HeuristicMockLLMProvider
from app.db import SessionLocal
from app.models import (
    AtomicDocument,
    AtomicDocumentTag,
    Card,
    ConceptCandidate,
    DocumentSection,
    DocumentSkeleton,
    Entity,
    LLMCall,
    MergeSuggestion,
    SourceDocument,
    User,
)


class FakeEmbedder:
    """core/providers.EmbeddingProvider 계약만 만족하는 결정적 가짜 — 네트워크 없이 돈다.
    constant=False면 텍스트 해시 임베딩(mock 프로바이더) — 같은 제목의 서로 다른 원자문서가 반복 슬라이드로 오판되지 않게."""

    def __init__(self, constant: bool = False):
        from app.core.providers import build_embedding_provider

        self.calls: list[int] = []
        self._hash = None if constant else build_embedding_provider("mock")

    def embed(self, texts):
        self.calls.append(len(texts))
        if self._hash is not None:
            return self._hash.embed(texts)
        return [[0.01] * 1024 for _ in texts]


def _user(db) -> User:
    user = User(email=f"ingestion-test-{uuid.uuid4().hex[:8]}@example.com", password_hash="x")
    db.add(user)
    db.flush()
    return user


def _make_source(db, tmp_path, body: str, user: User | None = None, name: str = "doc.md") -> SourceDocument:
    user = user or _user(db)
    path = tmp_path / f"{uuid.uuid4().hex}-{name}"
    path.write_text(body, encoding="utf-8")
    source = SourceDocument(
        user_id=user.id, filename=name, file_type="md",
        content_hash=uuid.uuid4().hex, storage_path=str(path), status="pending",
    )
    db.add(source)
    db.commit()
    return source


# 굵은 글씨 = 분해 단계 tag_candidates(HeuristicMock) → 후보 어휘. "프로세스"가 여러 원자문서에 나온다.
LECTURE = """# 프로세스 관리

## 프로세스

**프로세스**는 실행 중인 프로그램이다. **프로세스**는 **주소 공간**을 가진다.

**프로세스**는 **스레드**를 선행 개념으로 요구하지 않는다. **주소 공간**은 **프로세스**에 속한다.

## 스레드

**스레드**는 **프로세스** 안에서 실행되는 흐름이다. **스레드**는 **프로세스**를 선행 개념으로 요구한다.

**스레드**와 **프로세스**는 **주소 공간**을 공유한다는 점에서 대조된다.

## 좀비

**좀비 프로세스**는 종료되었지만 회수되지 않은 **프로세스**이다. 한 번만 나오는 **킨로스**도 있다.
"""


def test_pipeline_runs_structure_map_and_cards_end_to_end(db, tmp_path, monkeypatch):
    """분해(LLM) → 후보 집계(노드 없음) → 개념 지도 → 지도 개념의 근거 원자문서에만 카드. 예전 관계 판정(relate)은 없다."""
    source = _make_source(db, tmp_path, LECTURE)
    embedder = FakeEmbedder()
    summary = run_ingestion(source.id, db=db, llm=HeuristicMockLLMProvider(), embedder=embedder)

    assert summary.failed is False and summary.atomic_count >= 3   # 원문 구간: 같은 제목 아래 짧은 문단은 이어 붙는다(제목 3개 → 3개)
    db.refresh(source)
    assert source.status == "ready" and source.stage == "done" and source.progress["skeleton"] == "done"
    # 1단계: 원문 목차가 계층으로 저장된다(LLM 없음)
    titles = set(db.scalars(select(DocumentSection.title).where(DocumentSection.source_id == source.id)))
    assert {"프로세스 관리", "프로세스", "스레드", "좀비"} <= titles
    atoms = db.scalars(select(AtomicDocument).where(AtomicDocument.source_id == source.id)).all()
    assert all(a.section_id is not None and a.function_tag for a in atoms)
    assert db.scalar(select(func.count()).select_from(AtomicDocumentTag)
                     .where(AtomicDocumentTag.atomic_id.in_([a.id for a in atoms]))) > 0

    # 후보 집계는 노드를 만들지 않는다 — 한 번 나오는 "킨로스"는 후보로만, 노드는 지도가 정한다
    kinross = db.scalar(select(ConceptCandidate).where(ConceptCandidate.user_id == source.user_id,
                                                       ConceptCandidate.norm_key == "킨로스"))
    assert kinross is not None and kinross.entity_id is None
    names = set(db.scalars(select(Entity.name).where(Entity.user_id == source.user_id)))
    sk = db.get(DocumentSkeleton, source.id)
    assert "프로세스" in names and names == {c["name"] for t in sk.topics for c in t["concepts"]}   # 노드 = 지도 개념뿐

    purposes = {p for (p,) in db.execute(select(LLMCall.purpose).where(LLMCall.user_id == source.user_id)).all()}
    assert {"concept_map", "concept_cards", "embed"} <= purposes and not purposes & {"relate", "decompose", "generate_card"}   # 원자문서는 원문 구간(LLM 없음)
    # 비용 계량(0.6): 이 문서를 처리하며 낸 호출은 전부 이 문서에 묶인다(지도·카드 포함)
    unlinked = db.scalar(select(func.count()).select_from(LLMCall)
                         .where(LLMCall.user_id == source.user_id, LLMCall.source_id.is_(None)))
    assert unlinked == 0, db.execute(select(LLMCall.agent, LLMCall.purpose).where(
        LLMCall.user_id == source.user_id, LLMCall.source_id.is_(None))).all()

    # 카드는 개념마다(DECISIONS 0054) — 카드는 그 개념을 가리키고, 근거는 그 개념의 근거 원자문서다. 'ready' 뒤 단계가 채운다
    concepts = {c["entity_id"]: set(c["evidence_atomic_ids"]) for t in sk.topics for c in t["concepts"] if c.get("entity_id")}
    made = db.execute(select(Card.entity_id, Card.atomic_id).where(Card.user_id == source.user_id)).all()
    assert made and all(e is not None and str(a) in concepts[str(e)] for e, a in made)
    assert source.status == "ready" and source.progress["enrich"] == "done"
    # 개념 지도 진행: 절마다 기록 — 끝나면 절 x/x · 찾은 개념 수 · 최근 이름
    p = source.progress
    assert p["sections_total"] >= 1 and p["sections_done"] == p["sections_total"]
    assert p["concepts_found"] >= 1 and p["recent_concepts"]
    assert source.progress["cards_done"] == source.progress["cards_total"] == len(concepts)
    # 쉬운 설명도 'ready' 뒤에 모든 개념에(근거가 얇은 개념 제외) — 화면 언어(기본 ko)로
    from app.models import ConceptExplanation
    made = db.scalars(select(ConceptExplanation).where(ConceptExplanation.user_id == source.user_id)).all()
    assert made and all(x.lang == "ko" for x in made)
    assert source.progress["explain_done"] == source.progress["explain_total"] == len(made)


def test_upload_path_stops_for_confirmation_before_any_llm_call(db, tmp_path, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "ingest_require_confirmation", True)
    source = _make_source(db, tmp_path, LECTURE)
    state = prepare_document(source.id, db=db)
    db.refresh(source)
    assert state == "awaiting_confirmation" == source.status
    assert source.stage == "structure" and source.estimate["usd"] >= 0 and source.estimate["chunks"] >= 1
    assert source.progress["chunks_total"] >= 1
    assert db.scalar(select(func.count()).select_from(DocumentSection).where(DocumentSection.source_id == source.id)) >= 4
    assert db.scalar(select(func.count()).select_from(LLMCall).where(LLMCall.user_id == source.user_id)) == 0
    assert db.scalar(select(func.count()).select_from(AtomicDocument).where(AtomicDocument.source_id == source.id)) == 0


def test_rerun_skips_finished_chunks_and_does_not_duplicate(db, tmp_path):
    """재시작 재처리 비용 방지(P10): 끝난 청크는 progress로 건너뛴다 — 원자문서를 다시 만들거나 다시 임베딩하지 않는다."""
    source = _make_source(db, tmp_path, LECTURE)
    llm = HeuristicMockLLMProvider()
    run_ingestion(source.id, db=db, llm=llm, embedder=FakeEmbedder())
    first = set(db.scalars(select(AtomicDocument.id).where(AtomicDocument.source_id == source.id)))
    db.refresh(source)
    done = list(source.progress["chunks_done"])
    run_document(source.id, db=db, llm=llm, embedder=FakeEmbedder())
    again = set(db.scalars(select(AtomicDocument.id).where(AtomicDocument.source_id == source.id)))
    db.refresh(source)
    assert again == first and source.progress["chunks_done"] == done   # 같은 원자문서(지우고 다시 만들지 않음)


def test_map_stage_queues_merge_candidates_for_its_new_nodes_and_retries_once(db, tmp_path, monkeypatch):
    """지도가 만든 새 노드는 기존 노드와 병합 후보로 이어진다(승인 큐) — 예전엔 승격 게이트가 하던 일.
    지도 단계는 한 번 다시 하고, 그래도 실패하면 MapFailed(문서 실패)로 — 예전처럼 공출현 관계로 조용히 내려가지 않는다."""
    user = _user(db)
    source = _make_source(db, tmp_path, "# FSRS\n\nFSRS 설명", user=user)
    db.add(Entity(user_id=user.id, name="FSRS", entity_type="concept", norm_key="fsrs", dense=[0.01] * 1024))
    db.commit()
    tries = []

    def fake_structure(db_, sid, llm, embedder):
        tries.append(sid)
        if len(tries) == 1:
            return False   # 첫 시도는 일시적 실패
        db_.add(Entity(user_id=user.id, name="FSRS 알고리즘", entity_type="concept", norm_key="fsrs 알고리즘", dense=[0.01] * 1024))
        db_.flush()
        return True

    monkeypatch.setattr(ingestion, "_structure_stage", fake_structure)
    new, merges = ingestion._map_stage(db, source.id, MockLLMProvider(), FakeEmbedder(constant=True))
    assert len(tries) == 2 and new == 1 and merges == 1
    assert db.scalar(select(func.count()).select_from(MergeSuggestion).where(MergeSuggestion.user_id == user.id)) == 1

    monkeypatch.setattr(ingestion, "_structure_stage", lambda *a, **k: False)
    with pytest.raises(ingestion.MapFailed):
        ingestion._map_stage(db, source.id, MockLLMProvider(), FakeEmbedder())


def test_source_marked_failed_when_file_missing(db, tmp_path):
    source = _make_source(db, tmp_path, "x")
    source.storage_path = str(tmp_path / "missing.md")
    db.commit()
    summary = run_ingestion(source.id, db=db, llm=MockLLMProvider(), embedder=FakeEmbedder())
    db.refresh(source)
    assert summary.failed and source.status == "failed" and source.error


def test_textless_document_fails_with_reason_not_silent_ready(db, tmp_path):
    source = _make_source(db, tmp_path, "12 34 56")
    summary = run_ingestion(source.id, db=db, llm=MockLLMProvider(), embedder=FakeEmbedder())
    db.refresh(source)
    assert summary.failed and source.status == "failed" and "텍스트를 거의 추출하지 못했습니다" in source.error


def test_repeated_slide_within_document_is_stored_once(db, tmp_path):
    """같은 슬라이드가 두 번(애니메이션 단계) 나와도 원자문서는 하나 — 같은 글·같은 벡터면 이어 붙이지 않는다."""
    body = "# Agenda\n\nProcesses and signals are covered today.\n\n# Agenda\n\nProcesses and signals are covered today."
    source = _make_source(db, tmp_path, body)
    summary = run_ingestion(source.id, db=db, llm=MockLLMProvider(), embedder=FakeEmbedder(constant=True))
    assert summary.atomic_count == 1


def test_cancelled_document_stops_at_next_chunk_boundary(db, tmp_path, monkeypatch):
    source = _make_source(db, tmp_path, LECTURE)
    prepare_document(source.id, db=db, force_continue=True)
    original = ingestion._persist_chunk

    def cancel_then_persist(db_, src, *args, **kwargs):
        # 첫 청크가 끝나기 직전에 사용자가 취소한 상황 — 다른 세션이 status를 바꾼다
        other = SessionLocal()
        other.get(SourceDocument, source.id).status = "cancelled"
        other.commit()
        other.close()
        return original(db_, src, *args, **kwargs)

    monkeypatch.setattr(ingestion, "_persist_chunk", cancel_then_persist)
    summary = run_document(source.id, db=db, llm=HeuristicMockLLMProvider(), embedder=FakeEmbedder())
    db.refresh(source)
    assert summary.failed and summary.error == "cancelled" and source.status == "cancelled"


def test_resume_unfinished_requeues_pending_and_indexing(db, tmp_path, monkeypatch):
    from app.agents import pipeline

    pending = _make_source(db, tmp_path, "x")
    indexing = _make_source(db, tmp_path, "y")
    waiting = _make_source(db, tmp_path, "z")
    indexing.status, waiting.status = "indexing", "awaiting_confirmation"
    db.commit()
    uploads, continues = [], []
    monkeypatch.setattr(pipeline, "enqueue_upload", uploads.append)
    monkeypatch.setattr(pipeline, "enqueue_continue", continues.append)
    pipeline.resume_unfinished()
    assert pending.id in uploads and indexing.id in continues
    assert waiting.id not in uploads + continues     # 사용자 확인 대기는 건드리지 않는다


class _PricedMock(HeuristicMockLLMProvider):
    """규칙 기반 mock과 같은 응답을 내되, 호출마다 실제처럼 토큰 사용량을 보고한다(런타임 비용 상한 검증용)."""

    def structured(self, schema, **kw):
        import time

        from app.core.llm import Usage

        time.sleep(0.1)  # 실제 호출처럼 시간이 걸려야 "아직 시작 안 한 호출 취소"가 결정적으로 일어난다
        result = super().structured(schema, **kw)
        result.usage = Usage(1000, 1000)
        return result


def test_runtime_cost_cap_stops_keeps_finished_chunks_and_resumes_after_confirm(db, tmp_path, monkeypatch):
    """처리 중 실제 비용(llm_calls 토큰 × 단가)이 문서당 상한에 닿으면 멈추고, 끝난 청크는 남기고, 확인하면 이어서 끝낸다.
    원자문서는 원문 구간(LLM 없음)이라 금방 끝나고, 상한은 문서 프로필 호출 몫으로 닿는다 — 개념 지도·카드 전에 멈춘다."""
    from app.agents import concepts
    from app.config import get_settings

    # 섹션마다 청크 예산(약 700토큰)을 넘기게 길게 — 형제 섹션 묶음(_pack_siblings)이 청크 하나로 합치지 않게
    filler = " ".join(["이 문단은 청크 분할을 위한 긴 설명 문장이다."] * 40)
    body = "\n\n".join(
        f"# 장 {i}\n\n**개념{i}**은 **프로세스**와 관련된다. **프로세스**는 실행 단위다. {filler}" for i in range(6)
    )
    source = _make_source(db, tmp_path, body)
    prepare_document(source.id, db=db, force_continue=True)
    # 호출 1회 ≈ $0.0035(mock/heuristic은 단가표에 없어 보수 단가 1/5 USD per 1M) — 두 번째 호출 전에 상한 도달
    monkeypatch.setattr(get_settings(), "ingest_cost_cap_usd", 0.003)
    summary = run_document(source.id, db=db, llm=_PricedMock(), embedder=FakeEmbedder(), concurrency=1)
    db.refresh(source)
    assert summary.error == "cost_cap_reached" and not summary.failed
    assert source.status == "awaiting_confirmation" and source.warning == "cost_cap_reached"
    assert source.progress["spent_usd"] >= 0.003
    kept = db.scalar(select(func.count()).select_from(AtomicDocument).where(AtomicDocument.source_id == source.id))
    done_chunks = len(source.progress["chunks_done"])
    assert kept >= 1 and 1 <= done_chunks <= source.progress["chunks_total"]   # 끝난 부분까지만 저장
    assert db.scalar(select(func.count()).select_from(Entity).where(Entity.user_id == source.user_id)) == 0

    concepts.confirm(db, source.user_id, source.id)
    db.commit()
    assert source.warning == "cost_cap_confirmed"
    summary = run_document(source.id, db=db, llm=_PricedMock(), embedder=FakeEmbedder(), concurrency=1)
    db.refresh(source)
    assert source.status == "ready" and not summary.failed
    assert len(source.progress["chunks_done"]) == source.progress["chunks_total"]
    assert source.progress["spent_usd"] > 0.003     # 누적액은 재개 전후로 이어진다


def test_map_failure_fails_document_and_retry_keeps_atoms(db, tmp_path):
    """개념 지도가 일시적 오류로 두 번 다 실패하면 문서는 실패로 남는다(예전처럼 낮은 품질로 '완료'가 되지 않는다).
    다시 처리하면 나눈 원문(원자문서)은 그대로 두고 지도부터 다시 만든다."""
    from app.core.llm import LLMTransportError

    source = _make_source(db, tmp_path, LECTURE)
    prepare_document(source.id, db=db, force_continue=True)

    class Down(HeuristicMockLLMProvider):
        def structured(self, schema, **kw):
            if schema.__name__ == "SectionConceptsOut":
                raise LLMTransportError("connect refused")
            return super().structured(schema, **kw)

    summary = run_document(source.id, db=db, llm=Down(), embedder=FakeEmbedder(), concurrency=1)
    db.refresh(source)
    assert summary.failed and source.status == "failed" and "개념 지도" in source.error
    atoms = set(db.scalars(select(AtomicDocument.id).where(AtomicDocument.source_id == source.id)))
    assert atoms
    summary = run_document(source.id, db=db, llm=HeuristicMockLLMProvider(), embedder=FakeEmbedder())
    db.refresh(source)
    assert not summary.failed and source.status == "ready"
    assert set(db.scalars(select(AtomicDocument.id).where(AtomicDocument.source_id == source.id))) == atoms
