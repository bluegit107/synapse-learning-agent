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
    Entity,
    LLMCall,
    Mention,
    MergeSuggestion,
    Relation,
    SourceDocument,
    User,
)
from app.schemas import AtomicDecomposeOut, AtomicOut, PairJudgementOut, RelationBatchOut

pytestmark = [pytest.mark.usefixtures("legacy_pipeline")]  # v1 경로(LLM 분해·골격 S1)를 검증한다 — v2는 test_concept_map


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


def test_pipeline_runs_structure_gate_relations_cards_end_to_end(db, tmp_path):
    source = _make_source(db, tmp_path, LECTURE)
    embedder = FakeEmbedder()
    summary = run_ingestion(source.id, db=db, llm=HeuristicMockLLMProvider(), embedder=embedder)

    assert summary.failed is False and summary.atomic_count >= 5
    db.refresh(source)
    assert source.status == "ready" and source.stage == "done"
    # 1단계: 원문 목차가 계층으로 저장된다(LLM 없음)
    titles = set(db.scalars(select(DocumentSection.title).where(DocumentSection.source_id == source.id)))
    assert {"프로세스 관리", "프로세스", "스레드", "좀비"} <= titles
    atoms = db.scalars(select(AtomicDocument).where(AtomicDocument.source_id == source.id)).all()
    assert all(a.section_id is not None and a.function_tag for a in atoms)
    # 분해 단계 tag_candidates가 태그가 된다(원자문서별 추출 호출 없음)
    assert db.scalar(select(func.count()).select_from(AtomicDocumentTag)
                     .where(AtomicDocumentTag.atomic_id.in_([a.id for a in atoms]))) > 0

    # 게이트: 여러 원자문서에 나오는 "프로세스"는 승격, 한 번 나오는 "킨로스"는 승격 안 됨 — 후보로만 남는다
    names = set(db.scalars(select(Entity.name).where(Entity.user_id == source.user_id)))
    assert "프로세스" in names and "킨로스" not in names
    kinross = db.scalar(select(ConceptCandidate).where(ConceptCandidate.user_id == source.user_id,
                                                       ConceptCandidate.norm_key == "킨로스"))
    assert kinross is not None and kinross.entity_id is None
    # 승격 개념의 멘션은 본문 등장 기준 — 원자문서 여러 개에 걸친다
    proc = db.scalar(select(Entity).where(Entity.user_id == source.user_id, Entity.name == "프로세스"))
    assert db.scalar(select(func.count()).select_from(Mention).where(Mention.entity_id == proc.id)) >= 4

    # 관계는 쌍 판정 배치로(relate), 카드는 승격 개념의 기준 원자문서에만
    purposes = {p for (p,) in db.execute(select(LLMCall.purpose).where(LLMCall.user_id == source.user_id)).all()}
    assert {"decompose", "relate", "generate_card", "embed"} <= purposes and "extract" not in purposes
    # 비용 계량(0.6): 이 문서를 처리하며 낸 호출은 전부 이 문서에 묶인다(카드 생성 포함)
    unlinked = db.scalar(select(func.count()).select_from(LLMCall)
                         .where(LLMCall.user_id == source.user_id, LLMCall.source_id.is_(None)))
    assert unlinked == 0, db.execute(select(LLMCall.agent, LLMCall.purpose).where(
        LLMCall.user_id == source.user_id, LLMCall.source_id.is_(None))).all()
    preds = set(db.scalars(select(Relation.predicate).where(Relation.user_id == source.user_id)))
    assert "REQUIRES" in preds
    cards = db.scalar(select(func.count()).select_from(Card).where(Card.user_id == source.user_id))
    assert 0 < cards <= len(atoms)
    assert source.progress["relation_batches_done"] == source.progress["relation_batches_total"]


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
    """재시작 재처리 비용 방지(P10): 끝난 청크는 progress로 건너뛴다."""
    source = _make_source(db, tmp_path, LECTURE)
    llm = HeuristicMockLLMProvider()
    run_ingestion(source.id, db=db, llm=llm, embedder=FakeEmbedder())
    first = db.scalar(select(func.count()).select_from(AtomicDocument).where(AtomicDocument.source_id == source.id))
    decomposes = sum(1 for c in llm.calls if c["schema"] == "AtomicDecomposeOut")
    run_document(source.id, db=db, llm=llm, embedder=FakeEmbedder())
    again = db.scalar(select(func.count()).select_from(AtomicDocument).where(AtomicDocument.source_id == source.id))
    assert again == first
    assert sum(1 for c in llm.calls if c["schema"] == "AtomicDecomposeOut") == decomposes


def test_chunk_decompose_failure_is_logged_and_skipped_not_fatal(db, tmp_path):
    source = _make_source(db, tmp_path, "# 제목\n\n본문입니다.")
    llm = MockLLMProvider()  # 캔드 응답 없음 → StructuredOutputError
    summary = run_ingestion(source.id, db=db, llm=llm, embedder=FakeEmbedder())
    assert summary.failed is False and summary.atomic_count == 0
    fails = db.scalars(select(LLMCall).where(LLMCall.user_id == source.user_id, LLMCall.purpose == "decompose")).all()
    assert fails and all(not c.ok for c in fails)


def test_surface_variants_become_one_concept_without_merge_queue(db, tmp_path):
    """표기 정규화: 대소문자·단복수 차이는 승격 전에 한 개념 — 병합 제안이 생기지 않는다."""
    body = "\n\n".join(
        f"## Part {i}\n\n{form} is used here with a process." for i, form in
        enumerate(["**Fork**", "**fork**", "**forks**", "**Forks**", "**fork()**"])
    )
    source = _make_source(db, tmp_path, "# Forking\n\n" + body)
    run_ingestion(source.id, db=db, llm=HeuristicMockLLMProvider(), embedder=FakeEmbedder())
    forks = db.scalars(select(Entity).where(Entity.user_id == source.user_id, Entity.norm_key == "fork")).all()
    assert len(forks) == 1
    assert db.scalar(select(func.count()).select_from(MergeSuggestion).where(MergeSuggestion.user_id == source.user_id)) == 0


def test_part_of_direction_is_flipped_when_headings_nest_the_other_way(db, tmp_path):
    """: LLM이 "프로세스 PART_OF 실행 상태"로 뒤집어 내도 목차(프로세스 ⊃ 실행 상태)와 대조해 바로잡는다."""
    body = (
        "# 프로세스\n\n**프로세스**는 여러 상태를 가진다. **프로세스**는 스케줄된다. **프로세스**는 종료된다.\n\n"
        "## 실행 상태\n\n**실행 상태**의 **프로세스**는 CPU를 쓴다.\n\n**실행 상태**는 짧고 **프로세스**가 곧 양보한다."
    )
    source = _make_source(db, tmp_path, body)
    llm = HeuristicMockLLMProvider()
    # 쌍 0 = (A=먼저 소개된 프로세스, B=실행 상태). subject="A" → "프로세스 PART_OF 실행 상태"(뒤집힌 방향)
    llm.register("RelationBatchOut", RelationBatchOut(judgements=[
        PairJudgementOut(pair=0, predicate="PART_OF", subject="A", confidence=0.9),
    ]))
    run_ingestion(source.id, db=db, llm=llm, embedder=FakeEmbedder())
    rel = db.scalar(select(Relation).where(Relation.user_id == source.user_id, Relation.predicate == "PART_OF"))
    names = dict(db.execute(select(Entity.id, Entity.name).where(Entity.user_id == source.user_id)).all())
    assert rel is not None and rel.direction_check == "flipped"
    assert (names[rel.subject_id], names[rel.object_id]) == ("실행 상태", "프로세스")


def test_merge_candidate_created_for_similar_promoted_entities_across_documents(db, tmp_path):
    user = _user(db)
    llm = MockLLMProvider()
    llm.register("AtomicDecomposeOut", AtomicDecomposeOut(atoms=[
        AtomicOut(title=f"FSRS {i}", body_md=f"FSRS 설명 {i}", tag_candidates=["FSRS"]) for i in range(3)
    ]))
    llm.register("RelationBatchOut", RelationBatchOut())
    s1 = _make_source(db, tmp_path, "# FSRS\n\nFSRS 설명", user=user)
    run_ingestion(s1.id, db=db, llm=llm, embedder=FakeEmbedder(constant=True))
    llm2 = MockLLMProvider()
    llm2.register("AtomicDecomposeOut", AtomicDecomposeOut(atoms=[
        AtomicOut(title=f"FSRS 알고리즘 {i}", body_md=f"FSRS 알고리즘 설명 {i}", tag_candidates=["FSRS 알고리즘"]) for i in range(3)
    ]))
    llm2.register("RelationBatchOut", RelationBatchOut())
    s2 = _make_source(db, tmp_path, "# FSRS 알고리즘\n\nFSRS 알고리즘 설명", user=user, name="doc2.md")
    summary = run_ingestion(s2.id, db=db, llm=llm2, embedder=FakeEmbedder(constant=True))
    # 의미적 동일성 판단은 승인 큐로 — 가짜 임베딩이 전부 같아 유사도 1.0
    assert summary.pending_merge_count >= 1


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
    llm = MockLLMProvider()
    same = AtomicOut(title="Agenda", body_md="Processes and signals", tag_candidates=[])
    llm.register("AtomicDecomposeOut", AtomicDecomposeOut(atoms=[same, same]))
    llm.register("RelationBatchOut", RelationBatchOut())
    source = _make_source(db, tmp_path, "# A\n\nProcesses and signals")
    summary = run_ingestion(source.id, db=db, llm=llm, embedder=FakeEmbedder(constant=True))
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
    """처리 중 실제 비용(llm_calls 토큰 × 단가)이 문서당 상한에 닿으면 멈추고, 끝난 청크는 남기고, 확인하면 이어서 끝낸다."""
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
    assert kept >= 1 and 1 <= done_chunks < source.progress["chunks_total"]   # 끝난 부분까지만 저장
    assert db.scalar(select(func.count()).select_from(Entity).where(Entity.user_id == source.user_id)) == 0

    concepts.confirm(db, source.user_id, source.id, None, [])
    db.commit()
    assert source.warning == "cost_cap_confirmed"
    summary = run_document(source.id, db=db, llm=_PricedMock(), embedder=FakeEmbedder(), concurrency=1)
    db.refresh(source)
    assert source.status == "ready" and not summary.failed
    assert len(source.progress["chunks_done"]) == source.progress["chunks_total"]
    assert source.progress["spent_usd"] > 0.003     # 누적액은 재개 전후로 이어진다


def test_transient_llm_failure_stops_document_and_retry_redoes_only_that_chunk(db, tmp_path):
    """모델 서버에 못 닿은 청크는 '끝남'으로 기록하지 않는다 — 문서는 실패로 멈추고, 다시 돌리면 그 청크부터(코드 리뷰 2026-10-12).
    예전: 원자 0개로 끝남 처리 → 재개해도 안 돌고 문서는 ready."""
    from app.core.llm import LLMTransportError

    source = _make_source(db, tmp_path, LECTURE)
    prepare_document(source.id, db=db, force_continue=True)

    class Down(HeuristicMockLLMProvider):
        def structured(self, schema, **kw):
            if schema.__name__ == "AtomicDecomposeOut":
                raise LLMTransportError("connect refused")
            return super().structured(schema, **kw)

    summary = run_document(source.id, db=db, llm=Down(), embedder=FakeEmbedder(), concurrency=1)
    db.refresh(source)
    assert summary.failed and source.status == "failed"
    assert not (source.progress or {}).get("chunks_done")
    summary = run_document(source.id, db=db, llm=HeuristicMockLLMProvider(), embedder=FakeEmbedder())
    db.refresh(source)
    assert not summary.failed and source.status == "ready"
    assert db.scalar(select(func.count()).select_from(AtomicDocument).where(AtomicDocument.source_id == source.id)) > 0
