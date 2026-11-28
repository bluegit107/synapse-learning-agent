"""개념마다 카드(측정 중 — docs/plans/concept-centric.md) — 근거 고르기·출력 검사·프롬프트. 순수 함수, DB·LLM 없음."""
import uuid

from app.core import concept_cards as cc
from app.core.mock_llm import HeuristicMockLLMProvider
from app.schemas import ConceptCardGen, ConceptCardsGen

BODY = ("Negative sampling draws unobserved items as negative examples so that implicit feedback can be trained "
        "with a logistic loss instead of a full softmax over all items.")


def _ev(body: str, title: str = "t") -> cc.EvidenceAtom:
    return cc.EvidenceAtom(uuid.uuid4(), title, body, 3)


def test_pick_evidence_skips_thin_and_repeated_slides():
    thin = _ev("Today's Class")
    a, b = _ev(BODY), _ev(BODY + " Example.")
    other = _ev("Implicit feedback contains only positive signals such as clicks, views and purchases, so unobserved items are ambiguous.")
    picked, why = cc.pick_evidence(cc.ConceptIn("negative sampling", "", "core", [thin, a, b, other]))
    assert why is None and picked == [a, other]          # 제목 슬라이드·같은 슬라이드 반복은 뺀다
    assert cc.pick_evidence(cc.ConceptIn("x", "", "core", [thin]))[1] == "근거가 목차·제목 슬라이드뿐"
    assert cc.pick_evidence(cc.ConceptIn("x", "", "core", []))[1] == "근거 없음"


def test_cards_problem_asks_for_exact_count_valid_refs_and_distinct_questions():
    k = ConceptCardGen(type="recall", ref=1, question="What is negative sampling?", answer=BODY)
    assert cc.cards_problem(ConceptCardsGen(cards=[k, k.model_copy(update={"question": "Why use it?"})]), 2, 2) is None
    assert "정확히 2장" in cc.cards_problem(ConceptCardsGen(cards=[k]), 2, 2)
    assert "E1~E2" in cc.cards_problem(ConceptCardsGen(cards=[k.model_copy(update={"ref": 3})]), 1, 2)
    assert "같은 문제" in cc.cards_problem(ConceptCardsGen(cards=[k, k]), 2, 2)
    assert cc.is_near_duplicate(BODY + " Indeed.", [BODY]) and not cc.is_near_duplicate("Softmax normalizes scores.", [BODY])


def test_normalize_card_downgrades_mcq_without_three_distractors():
    k = ConceptCardGen(type="mcq", ref=1, question="q", answer="a", distractors=["b", "a", "b"])
    assert cc.normalize_card(k).type == "recall" and cc.normalize_card(k).distractors is None
    ok = k.model_copy(update={"distractors": ["b", "c", "d", "e"]})
    assert cc.normalize_card(ok).distractors == ["b", "c", "d"]


def test_prompts_number_evidence_and_ask_for_card_count():
    c = cc.ConceptIn("negative sampling", "A training technique.", "core", [], aliases=["NS"])
    p = cc.build_cards_prompt(c, [_ev(BODY, "Slide 12")], lang="en")
    assert "[E1] Slide 12" in p and "카드 2장" in p and "English" in p and "(= NS)" in p
    assert "translation" not in p.split("## 근거")[1]
    assert "한국어 표시용 번역" in cc.build_cards_prompt(c, [_ev(BODY)], lang="en", translate_to="ko")


def test_mock_answers_concept_schemas_from_evidence():
    llm = HeuristicMockLLMProvider()
    c = cc.ConceptIn("negative sampling", "", "support", [])
    out = llm.structured(ConceptCardsGen, system=cc.CARDS_SYSTEM_PROMPT, user=cc.build_cards_prompt(c, [_ev(BODY)], lang="en")).parsed
    assert len(out.cards) == 1 and out.cards[0].ref == 1 and out.cards[0].answer in BODY
