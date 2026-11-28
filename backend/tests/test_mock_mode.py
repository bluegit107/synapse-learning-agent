"""MOCK_MODE — 키 없이 전체 파이프라인을 돌리는 개발자 전용 경로."""
from uuid import uuid4

from app.config import Settings
from app.core import citation
from app.core.generation import build_card_prompt
from app.core.mock_llm import HeuristicMockLLMProvider
from app.core.providers import EMBED_DIM, HashingEmbedding
from app.core.resolve import cosine_similarity
from app.schemas import GeneratedCardDraft


def test_mock_mode_blanks_key_and_forces_mock_providers():
    s = Settings(_env_file=None, mock_mode=True, openrouter_api_key="sk-real", llm_provider="openrouter",
                 embedding_provider="openrouter")
    assert s.openrouter_api_key == ""
    assert (s.llm_provider, s.embedding_provider) == ("mock", "mock")


def test_mock_mode_off_keeps_settings():
    s = Settings(_env_file=None, openrouter_api_key="sk-real")
    assert s.openrouter_api_key == "sk-real"
    assert s.llm_provider == "openrouter"


def test_hashing_embedding_is_deterministic_normalized_and_similarity_aware():
    emb = HashingEmbedding()
    a, b, c = emb.embed(["파이프라인 해저드", "파이프라인 해저드", "다익스트라 알고리즘"])
    assert len(a) == EMBED_DIM
    assert a == b
    assert abs(sum(v * v for v in a) - 1.0) < 1e-9
    assert cosine_similarity(a, b) > cosine_similarity(a, c)


def test_mock_card_answer_is_grounded_in_body():
    out = HeuristicMockLLMProvider().structured(GeneratedCardDraft, system="", user=build_card_prompt("힙", "**힙**은 트리다."))
    assert out.parsed.answer == "힙은 트리다."


def test_registered_canned_response_still_wins():
    llm = HeuristicMockLLMProvider()
    canned = GeneratedCardDraft(type="recall", question="q", answer="a")
    llm.register("GeneratedCardDraft", canned)
    assert llm.structured(GeneratedCardDraft, system="", user="아무거나").parsed is canned


def test_mock_generates_both_mcq_and_recall_cards_that_pass_verification():
    llm = HeuristicMockLLMProvider()
    emb = HashingEmbedding()

    def sim(text, evidence):
        vs = emb.embed([text, *evidence])
        return [cosine_similarity(vs[0], v) for v in vs[1:]]

    body = "**포워딩**은 ALU 결과를 바로 전달하는 기법이다. **포워딩**은 **데이터 해저드**를 선행 개념으로 요구한다. **포워딩**은 **스톨**과 대조된다."
    kinds = set()
    for title in ("포워딩", "포워딩 기법", "해저드 해결", "스톨 대안"):
        draft = llm.structured(GeneratedCardDraft, system="", user=build_card_prompt(title, body)).parsed
        kinds.add(draft.type)
        aid = uuid4()
        assert citation.verify_generated_card(draft.answer, [aid], {aid: body}, similarity_fn=sim).is_publishable
        if draft.type == "mcq":
            assert len(draft.distractors) == 3 and draft.answer not in draft.distractors
    assert kinds == {"mcq", "recall"}


