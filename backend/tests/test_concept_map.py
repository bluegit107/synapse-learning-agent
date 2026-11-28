"""개념 지도 맵-리듀스(c) — 절마다 원문 + 기존 개념 목록, 목록만 보고 정리, 기존 골격 반영으로 이어진다."""
import pytest
from sqlalchemy import func, select

from app.agents.ingestion import prepare_document, run_ingestion
from app.core import concept_map as cmap
from app.core import spans
from app.core.mock_llm import HeuristicMockLLMProvider
from app.core.skeleton import AtomItem
from app.models import DocumentSkeleton, Entity, LLMCall, Mention, Relation
from tests.test_ingestion_pipeline import FakeEmbedder, _make_source

ATOMS = [AtomItem(i, t, b) for i, (t, b) in enumerate([
    ("프로세스", "**프로세스**는 실행 중인 프로그램이다."),
    ("프로세스", "**문맥 교환**은 **프로세스**를 바꾸는 일이다."),
    ("스레드", "**스레드**는 프로세스 안의 실행 흐름이다."),
])]


def _out(*concepts):
    return cmap.SectionConceptsOut(concepts=[cmap.MappedConceptOut(**c) for c in concepts])


def test_sections_break_at_headings_and_size():
    secs = cmap.sections(ATOMS, ["1장", "1장", "2장"], max_chars=10_000)
    assert [s.atoms for s in secs] == [(0, 1, 2)]                 # 작은 절은 이어 붙인다
    secs = cmap.sections(ATOMS, ["1장", "1장", "2장"], max_chars=80)
    assert [s.atoms for s in secs] == [(0, 1), (2,)]
    assert secs[1].title == "2장"


def test_absorb_reuses_known_concepts_by_same_as_or_name():
    known: list[cmap.Known] = []
    sec = cmap.Section("1장", (0, 1))
    cmap.absorb(known, _out({"name": "프로세스", "definition": "실행 중인 프로그램", "evidence": [0]}), sec)
    cmap.absorb(known, _out({"name": "process", "definition": "x", "evidence": [1], "same_as": "K0"},
                            {"name": "프로세스", "definition": "y", "evidence": [2]}), cmap.Section("2장", (1, 2)))
    assert len(known) == 1 and known[0].evidence == [0, 1, 2] and "process" in known[0].aliases


def test_map_and_reduce_problems_name_bad_numbers():
    sec = cmap.Section("1장", (0, 1))
    assert cmap.map_problem(_out({"name": "a", "definition": "d", "evidence": [0]}), sec, set()) is None
    msg = cmap.map_problem(_out({"name": "a", "definition": "d", "evidence": [5]},
                                {"name": "b", "definition": "d", "evidence": [1], "same_as": "K9"}), sec, {"K0"})
    assert "a: evidence [5]" in msg and "b: same_as K9" in msg
    known = [cmap.Known("K0", "a", "d", "concept", "core")]
    bad = cmap.ConceptReduceOut(summary="s", topics=[cmap.ReduceTopicOut(title="t", concept_ids=["K0", "K7"])])
    assert "K7" in cmap.reduce_problem(bad, known)


def test_assemble_merges_and_places_unassigned_concepts():
    known = [cmap.Known("K0", "프로세스", "d0", "concept", "core", evidence=[0]),
             cmap.Known("K1", "process", "d1", "concept", "core", evidence=[1]),
             cmap.Known("K2", "문맥 교환", "d2", "concept", "support", evidence=[1]),
             cmap.Known("K3", "스레드", "d3", "concept", "core", evidence=[2])]
    red = cmap.ConceptReduceOut(summary="s", topics=[cmap.ReduceTopicOut(title="프로세스", concept_ids=["K0"]),
                                                     cmap.ReduceTopicOut(title="스레드", concept_ids=["K3"])],
                                merges=[cmap.ReduceMergeOut(keep="K0", drop=["K1"])], support=["K3"])
    sk = cmap.assemble(red, known)
    first = sk.topics[0].concepts
    assert [c.name for c in first] == ["프로세스", "문맥 교환"]         # 빠진 K2는 앞 개념의 주제로
    assert first[0].evidence == [0, 1] and "process" in first[0].aliases
    assert sk.topics[1].concepts[0].importance == "support"


LONG_DOC = """# 1장 프로세스

**프로세스**는 실행 중인 프로그램이다. **프로세스**는 **주소 공간**을 가진다.

**문맥 교환**은 CPU가 다른 **프로세스**로 바꾸는 일이다.

# 2장 스레드

**스레드**는 **프로세스** 안의 실행 흐름이다.

**스레드**끼리는 **주소 공간**을 공유한다.

# 3장 동기화

**세마포어**는 **스레드** 사이의 순서를 맞추는 정수 변수다.
"""


@pytest.mark.db
def test_pipeline_builds_skeleton_by_map_reduce_without_llm_decompose(db, tmp_path, monkeypatch):
    monkeypatch.setattr(cmap, "SECTION_CHARS", 120)    # 절 여러 개가 되게 — 앞 절의 개념을 뒤 절이 다시 만들지 않는지 본다
    monkeypatch.setattr(spans, "TARGET_CHARS", 10)     # 문단마다 원자문서 하나 — 분량 상한(원자문서 수 기준)이 개념 5개를 덮게
    source = _make_source(db, tmp_path, LONG_DOC)
    llm = HeuristicMockLLMProvider()
    summary = run_ingestion(source.id, db=db, llm=llm, embedder=FakeEmbedder())
    assert not summary.failed

    calls = dict(db.execute(select(LLMCall.purpose, func.count()).where(LLMCall.source_id == source.id).group_by(LLMCall.purpose)).all())
    assert calls.get("decompose", 0) == 0 and calls["concept_map"] >= 2 and calls["concept_reduce"] == 1
    # 뒤 절의 맵 프롬프트에는 앞 절에서 뽑힌 개념 목록이 들어 있다
    maps = [c["user"] for c in llm.calls if c.get("schema") == "SectionConceptsOut"]
    assert "K0 프로세스" in maps[-1]

    sk = db.get(DocumentSkeleton, source.id)
    names = [c["name"] for t in sk.topics for c in t["concepts"]]
    assert len(names) == len(set(names)) and {"프로세스", "스레드", "세마포어"} <= set(names)    # 절을 넘어도 한 번씩
    ents = {e.name: e for e in db.scalars(select(Entity).where(Entity.user_id == source.user_id))}
    assert {"프로세스", "스레드", "세마포어"} <= set(ents)
    assert db.scalar(select(func.count()).select_from(Mention).where(Mention.entity_id == ents["프로세스"].id)) >= 2
    req = {(s, o) for s, o in db.execute(select(Relation.subject_id, Relation.object_id).where(
        Relation.user_id == source.user_id, Relation.predicate == "REQUIRES", Relation.tier == "strict"))}
    assert (ents["스레드"].id, ents["프로세스"].id) in req                  # 정의에 앞 개념 이름 → 선수


@pytest.mark.db
def test_estimate_includes_concept_map_cost(db, tmp_path):
    source = _make_source(db, tmp_path, LONG_DOC)
    prepare_document(source.id, db=db, force_continue=True)
    db.refresh(source)
    assert source.estimate["breakdown"]["concepts"] > 0 and "decompose" not in source.estimate["breakdown"]
