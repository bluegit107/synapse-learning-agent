"""문서 처리 v2 ②③ — 문서 프로필(judge 1회, 이후 프롬프트에 주입)과 원문 구간 원자문서(LLM 없음)."""
import pytest
from sqlalchemy import func, select

from app.agents import ingestion
from app.agents.ingestion import prepare_document, run_ingestion
from app.config import get_settings
from app.core.doc_profile import DocumentProfileOut, GlossaryItemOut, brief, build_user_prompt
from app.core.llm import MockLLMProvider
from app.core.mock_llm import HeuristicMockLLMProvider
from app.models import AtomicDocument, LLMCall
from tests.test_ingestion_pipeline import LECTURE, FakeEmbedder, _make_source

pytestmark = pytest.mark.db


@pytest.fixture
def spans_on(monkeypatch):
    monkeypatch.setattr(get_settings(), "ingest_atomize", "spans")


def _calls(db, source_id, purpose):
    return db.scalar(select(func.count()).select_from(LLMCall).where(LLMCall.source_id == source_id, LLMCall.purpose == purpose))


def test_profile_is_made_once_and_reaches_later_prompts(db, tmp_path):
    source = _make_source(db, tmp_path, LECTURE)
    llm = HeuristicMockLLMProvider()
    run_ingestion(source.id, db=db, llm=llm, embedder=FakeEmbedder())
    db.refresh(source)
    p = source.doc_profile
    assert p["level"] == "intermediate" and {"프로세스", "스레드"} <= {g["term"] for g in p["glossary"]}
    assert _calls(db, source.id, "doc_profile") == 1
    # 이후 생성 프롬프트(분해·카드)에 프로필 블록이 들어간다
    later = [c["user"] for c in llm.calls if c.get("schema") in ("AtomicDecomposeOut", "GeneratedCardDraft")]
    assert later and all("## 문서 프로필" in u for u in later)
    # 다시 돌려도 프로필은 다시 만들지 않는다
    ingestion._profile_stage(db, source.id, source.user_id, llm, ingestion._CallSink())
    assert sum(c.get("schema") == "DocumentProfileOut" for c in llm.calls) == 1


def test_invented_glossary_term_is_sent_back_to_the_model(db, tmp_path):
    source = _make_source(db, tmp_path, LECTURE)
    prepare_document(source.id, db=db, force_continue=True)
    judge = MockLLMProvider()
    bad = DocumentProfileOut(field="OS", level="intro", audience="a", persona="p",
                             glossary=[GlossaryItemOut(term="세마포어", gloss="문서에 없는 용어")])
    good = bad.model_copy(update={"glossary": [GlossaryItemOut(term="좀비 프로세스", gloss="회수 안 된 프로세스")]})
    judge.register("DocumentProfileOut", bad, good)
    ingestion._profile_stage(db, source.id, source.user_id, judge, ingestion._CallSink())
    db.refresh(source)
    assert [g["term"] for g in source.doc_profile["glossary"]] == ["좀비 프로세스"]
    assert any("세마포어" in c.get("repair", "") for c in judge.calls)


def test_failed_profile_does_not_stop_the_document(db, tmp_path):
    source = _make_source(db, tmp_path, LECTURE)
    summary = run_ingestion(source.id, db=db, llm=MockLLMProvider(), embedder=FakeEmbedder())   # 프로필 응답 없음
    db.refresh(source)
    assert source.doc_profile is None and not (summary.failed and summary.error and "Profile" in summary.error)


def test_span_atoms_are_verbatim_and_need_no_llm(db, tmp_path, spans_on):
    source = _make_source(db, tmp_path, LECTURE)
    llm = HeuristicMockLLMProvider()
    summary = run_ingestion(source.id, db=db, llm=llm, embedder=FakeEmbedder())
    assert not summary.failed and summary.atomic_count == 3          # 제목 3개 — 짧은 문단은 같은 제목 아래에서 이어진다
    assert _calls(db, source.id, "decompose") == 0
    assert not any(c.get("schema") == "AtomicDecomposeOut" for c in llm.calls)
    rows = db.execute(select(AtomicDocument.title, AtomicDocument.body_md).where(AtomicDocument.source_id == source.id)).all()
    assert all(b in LECTURE for _, b in rows)                     # 원문 그대로(재작성 없음)
    assert {t for t, _ in rows} == {"프로세스", "스레드", "좀비"}


def test_estimate_drops_decompose_cost_for_spans_and_adds_profile(db, tmp_path, spans_on):
    source = _make_source(db, tmp_path, LECTURE)
    prepare_document(source.id, db=db, force_continue=True)
    db.refresh(source)
    bd = source.estimate["breakdown"]
    assert bd["decompose"] == 0 and bd["profile"] > 0


def test_profile_prompt_samples_long_documents_and_brief_is_empty_without_profile():
    body = "가" * 50_000
    prompt = build_user_prompt("x.pdf", ["1장"], body)
    assert len(prompt) < 12_000 and "[…]" in prompt
    assert brief(None) == ""
