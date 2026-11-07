"""개념의 쉬운 설명(alembic 0029) — 처음 열 때 한 번 만들고 다시 쓴다. doc 문장은 인용 검증, general은 번호·숫자 금지."""
import uuid

import pytest

from app.agents import explain
from app.core import explain as rules
from app.core.llm import MockLLMProvider
from app.models import AtomicDocument, Entity, Mention
from app.schemas import ConceptExplainGen, ExplainSentenceGen
from tests.test_collections_api import _consent, _doc, _login, client  # noqa: F401 — 픽스처 재사용


class SameVector:
    def embed(self, texts):
        return [[1.0] + [0.0] * 1023 for _ in texts]


def _s(kind, text, refs=()):
    return ExplainSentenceGen(kind=kind, text=text, refs=list(refs))


def test_problem_asks_for_grounded_doc_sentences_and_bare_general():
    ok = ConceptExplainGen(sentences=[_s("doc", "음수 샘플링은 관측되지 않은 항목을 음수로 뽑는 방법이다.", [1]),
                                      _s("general", "시험지에서 오답 보기를 섞는 것과 비슷하다.")])
    assert rules.problem(ok, 2) is None
    assert "doc 문장이 없다" in rules.problem(ConceptExplainGen(sentences=[_s("general", "비유")]), 2)
    assert "S1~S2" in rules.problem(ConceptExplainGen(sentences=[_s("doc", "근거 없는 문장")]), 2)
    assert "S1~S2" in rules.problem(ConceptExplainGen(sentences=[_s("doc", "번호 밖", [3])]), 2)
    assert "refs를 비운다" in rules.problem(ConceptExplainGen(sentences=[_s("doc", "a", [1]), _s("general", "b", [1])]), 2)
    docs, general, dropped = rules.tidy(ConceptExplainGen(sentences=[
        _s("doc", "a", [1]), _s("general", "1990년대에 나왔다."), _s("general", "쉬운 비유 하나."),
        _s("general", "또 하나."), _s("general", "세 번째.")]))
    assert docs == [("a", [1])] and general == ["쉬운 비유 하나.", "또 하나."]
    assert {why for _, why in dropped} == {"general_number", "general_cap"}


@pytest.mark.db
def test_explanation_is_made_once_and_reused(db, client):
    h, me = _login(client, db)
    doc = _doc(db, me, "rec.pdf")
    a = AtomicDocument(user_id=me.id, source_id=doc.id, title="Negative sampling",
                       body_md="Negative sampling draws unobserved items as negative examples.", order_in_source=0, page_start=31)
    e = Entity(user_id=me.id, name="Negative sampling", entity_type="concept")
    db.add_all([a, e])
    db.flush()
    db.add(Mention(atomic_id=a.id, entity_id=e.id))
    db.commit()

    assert client.get(f"/graph/nodes/{e.id}/explain", headers=h).json() is None
    assert client.post(f"/graph/nodes/{e.id}/explain", headers=h).status_code == 403   # 동의 전
    _consent(client, h)

    llm = MockLLMProvider()
    llm.register("ConceptExplainGen", ConceptExplainGen(sentences=[
        _s("doc", "음수 샘플링(negative sampling)은 관측되지 않은 항목을 음수 예로 뽑는 방법이다.", [1]),
        _s("general", "오답 보기를 섞어 구별 연습을 시키는 것과 비슷하다.")]))
    out = explain.create(db, me.id, e.id, "ko", llm=llm, embedder=SameVector())
    assert [s.kind for s in out.sentences] == ["doc", "general"]
    assert out.sentences[0].page == 32 and out.sentences[0].source_id == doc.id
    again = client.get(f"/graph/nodes/{e.id}/explain", headers=h).json()
    assert again["sentences"][0]["text"].startswith("음수 샘플링")
    assert client.post(f"/graph/nodes/{e.id}/explain", headers=h).json()["created_at"] == again["created_at"]  # 다시 만들지 않는다
    assert len(llm.calls) == 1

    other_h, _ = _login(client, db)
    assert client.get(f"/graph/nodes/{e.id}/explain", headers=other_h).status_code == 404
    assert explain.get(db, me.id, uuid.UUID(str(e.id)), "en") is None
