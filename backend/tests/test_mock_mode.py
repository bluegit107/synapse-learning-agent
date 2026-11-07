"""MOCK_MODE — 키 없이 전체 파이프라인을 돌리는 개발자 전용 경로."""
from uuid import uuid4

from app.config import Settings
from app.core import citation
from app.core.decompose import build_user_prompt as decompose_prompt
from app.core.generation import build_answer_prompt, build_card_prompt
from app.core.mock_llm import HeuristicMockLLMProvider
from app.core.providers import EMBED_DIM, HashingEmbedding
from app.core.resolve import cosine_similarity
from app.schemas import AnswerOut, AtomicDecomposeOut, GeneratedCardDraft, RelationBatchOut


def test_mock_mode_blanks_key_and_forces_mock_providers():
    s = Settings(_env_file=None, mock_mode=True, openrouter_api_key="sk-real", llm_provider="openrouter",
                 embedding_provider="openrouter", rerank_provider="openrouter")
    assert s.openrouter_api_key == ""
    assert (s.llm_provider, s.embedding_provider, s.rerank_provider) == ("mock", "mock", "none")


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


def test_decompose_splits_paragraphs_and_uses_nearest_heading():
    chunk = "## 포워딩\n\n**포워딩**은 기법이다.\n\n두 번째 문단."
    out = HeuristicMockLLMProvider().structured(AtomicDecomposeOut, system="", user=decompose_prompt(chunk, ("CA",)))
    atoms = out.parsed.atoms
    assert [a.title for a in atoms] == ["포워딩", "포워딩"]
    assert atoms[0].body_md == "**포워딩**은 기법이다."


def test_relate_maps_cue_words_to_predicates_and_direction():
    """쌍 판정 mock: 두 개념이 함께 나오는 문장의 신호어로 관계 종류를, 먼저 나온 쪽으로 subject를 정한다."""
    from app.core.relations import Batch, Pair
    from app.core.triples import build_user_prompt as relate_prompt

    body = (
        "**포워딩**은 **데이터 해저드**를 선행 개념으로 요구한다. **데이터 해저드**는 **해저드**의 일종이다. "
        "**포워딩**은 **스톨**과 대조된다. **포워딩**은 **레지스터 파일**과 관련된다."
    )
    pairs = (
        Pair("datahazard", "forwarding", (0,), 1),      # A=데이터 해저드(먼저 소개), B=포워딩
        Pair("hazard", "datahazard", (0,), 1),
        Pair("forwarding", "stall", (0,), 1),
        Pair("forwarding", "registerfile", (0,), 1),
        Pair("stall", "hazard", (0,), 1),               # 함께 나오는 문장이 없다 → NONE
    )
    names = {"datahazard": "데이터 해저드", "forwarding": "포워딩", "hazard": "해저드", "stall": "스톨",
             "registerfile": "레지스터 파일"}
    user = relate_prompt(Batch(pairs, (0,)), names, {0: ("포워딩", body)})
    out = HeuristicMockLLMProvider().structured(RelationBatchOut, system="", user=user).parsed
    got = {(j.pair, j.predicate, j.subject) for j in out.judgements}
    assert got == {
        (0, "REQUIRES", "B"),        # 포워딩(B) REQUIRES 데이터 해저드(A)
        (1, "IS_A", "B"),            # 데이터 해저드(B) IS_A 해저드(A)
        (2, "CONTRADICTS", "A"),
        (3, "RELATED_TO", "A"),
        (4, "NONE", "B"),
    }


def test_mock_answer_passes_real_citation_verification():
    """: mock이라도 citation.verify를 우회하지 않는다 — 실제 검증을 통과하는 claim을 만든다."""
    cid, other = uuid4(), uuid4()
    contexts = [(other, "무관한 문장이다."), (cid, "**포워딩**은 ALU 결과를 바로 전달한다.")]
    out = HeuristicMockLLMProvider().structured(AnswerOut, system="", user=build_answer_prompt("포워딩이 뭐야?", contexts))
    claims = [citation.Claim(text=c.text, source_ids=tuple(c.source_ids)) for c in out.parsed.claims]
    emb = HashingEmbedding()

    def sim(text, evidence):
        vs = emb.embed([text, *evidence])
        return [cosine_similarity(vs[0], v) for v in vs[1:]]

    result = citation.verify(claims, dict(contexts), similarity_fn=sim)
    assert result.publishable
    assert out.parsed.claims[0].source_ids == [cid]


def test_mock_card_answer_is_grounded_in_body():
    out = HeuristicMockLLMProvider().structured(GeneratedCardDraft, system="", user=build_card_prompt("힙", "**힙**은 트리다."))
    assert out.parsed.answer == "힙은 트리다."


def test_registered_canned_response_still_wins():
    llm = HeuristicMockLLMProvider()
    canned = RelationBatchOut()
    llm.register("RelationBatchOut", canned)
    assert llm.structured(RelationBatchOut, system="", user="아무거나").parsed is canned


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


def test_decompose_skips_blockquote_only_paragraphs():
    chunk = "> 메타 설명\n\n**힙**은 트리다."
    atoms = HeuristicMockLLMProvider().structured(AtomicDecomposeOut, system="", user=decompose_prompt(chunk)).parsed.atoms
    assert [a.body_md for a in atoms] == ["**힙**은 트리다."]
