"""불변식 회귀 테스트. 이 테스트가 깨지면 환각 방지가 무력화된 것이다."""
from uuid import uuid4

import pytest

from app.core.citation import Claim, Verdict, verify, verify_generated_card

A, B, GHOST = uuid4(), uuid4(), uuid4()
CTX = {A: "FSRS는 난이도·안정성·회상확률로 기억을 모델링한다.", B: "Leiden은 연결이 끊긴 커뮤니티를 만들지 않는다."}


def test_valid_citation_passes():
    r = verify([Claim("FSRS는 세 변수로 기억을 모델링한다.", (A,))], CTX)
    assert r.claims[0].verdict is Verdict.OK
    assert r.citation_precision == 1.0


def test_missing_citation_rejected():
    r = verify([Claim("근거 없이 그럴듯한 문장.", ())], CTX)
    assert r.claims[0].verdict is Verdict.NO_CITATION
    assert r.render() == ""


def test_hallucinated_source_id_rejected():
    """검색되지 않은 id를 지어낸 경우 — 가장 위험한 실패 유형."""
    r = verify([Claim("존재하지 않는 문서를 인용.", (GHOST,))], CTX)
    assert r.claims[0].verdict is Verdict.UNKNOWN_SOURCE


def test_partially_hallucinated_source_rejected():
    """유효 id 하나를 섞어 검증을 통과하려는 경우도 막아야 한다(subset 검사)."""
    r = verify([Claim("절반만 진짜 인용.", (A, GHOST))], CTX)
    assert r.claims[0].verdict is Verdict.UNKNOWN_SOURCE


def test_render_excludes_rejected_claims():
    r = verify(
        [Claim("좋은 문장.", (A,)), Claim("나쁜 문장.", (GHOST,)), Claim("무근거 문장.", ())],
        CTX,
    )
    assert r.render() == "좋은 문장."
    assert len(r.rejected) == 2
    assert r.citation_precision == pytest.approx(1 / 3)


def test_weak_support_flagged_when_similarity_given():
    def sim(_text, evidence):
        return [0.1] * len(evidence)

    r = verify([Claim("id는 맞지만 내용이 무관.", (A,))], CTX, similarity_fn=sim)
    assert r.claims[0].verdict is Verdict.WEAK_SUPPORT
    assert not r.claims[0].is_publishable


def test_generated_card_rejected_when_answer_unsupported():
    def sim(_text, evidence):
        return [0.2] * len(evidence)

    checked = verify_generated_card("근거에 없는 정답", [A], CTX, sim)
    assert not checked.is_publishable


# --- 교차 언어 (2026-09-26) ------------------------------------------------

def _lang(text):
    return "ko" if any("가" <= ch <= "힣" for ch in text) else "en"


def test_cross_lingual_claim_skips_entailment_only_when_lang_fn_given():
    """언어가 확실히 다르면 ENTAILMENT를 적용하지 않는다 — 단, GROUNDING은 그대로(지어낸 id는 여전히 탈락)."""
    from app.core.citation import Claim, Verdict, verify

    sid = uuid4()
    retrieved = {sid: "A zombie process is a terminated process that has not been reaped."}
    claim = Claim("좀비 프로세스는 회수되지 않은 종료 프로세스이다.", (sid,))
    low = lambda _t, ev: [0.3 for _ in ev]
    assert verify([claim], retrieved, similarity_fn=low).claims[0].verdict is Verdict.WEAK_SUPPORT
    checked = verify([claim], retrieved, similarity_fn=low, lang_fn=_lang).claims[0]
    assert checked.verdict is Verdict.OK_GROUNDING_ONLY and checked.is_publishable
    fake = Claim("좀비 프로세스는 ...", (uuid4(),))
    assert verify([fake], retrieved, similarity_fn=low, lang_fn=_lang).claims[0].verdict is Verdict.UNKNOWN_SOURCE


def test_same_language_or_unknown_language_still_gets_entailment():
    from app.core.citation import Claim, Verdict, verify

    sid = uuid4()
    retrieved = {sid: "A zombie process is a terminated process."}
    low = lambda _t, ev: [0.3 for _ in ev]
    same = Claim("Zombies are processes.", (sid,))
    assert verify([same], retrieved, similarity_fn=low, lang_fn=_lang).claims[0].verdict is Verdict.WEAK_SUPPORT
    unknown = Claim("좀비", (sid,))
    assert verify([unknown], retrieved, similarity_fn=low, lang_fn=lambda t: None).claims[0].verdict is Verdict.WEAK_SUPPORT


def test_confidence_level_is_display_only():
    from app.core.citation import HIGH_SUPPORT, CheckedClaim, Claim, Verdict, confidence_level
    c = Claim("x", ())
    assert confidence_level(CheckedClaim(c, Verdict.OK, support=HIGH_SUPPORT)) == "high"
    assert confidence_level(CheckedClaim(c, Verdict.OK, support=0.63)) == "medium"
    assert confidence_level(CheckedClaim(c, Verdict.OK_GROUNDING_ONLY)) == "medium"
    assert confidence_level(CheckedClaim(c, Verdict.WEAK_SUPPORT, support=0.5)) is None
