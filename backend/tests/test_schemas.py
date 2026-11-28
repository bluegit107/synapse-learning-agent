"""LLM 구조화 출력 계약 — schemas.py에 모인 스키마들의 형태를 고정한다."""
import pytest
from pydantic import ValidationError

from app.schemas import (
    AtomicOut,
    GeneratedCardDraft,
    MergeVerdictOut,
)


def test_atomic_out_function_tag_is_closed_set_with_default():
    assert AtomicOut(title="t", body_md="b").function_tag == "fact"
    assert AtomicOut(title="t", body_md="b", function_tag="taxonomy").function_tag == "taxonomy"
    with pytest.raises(ValidationError):
        AtomicOut(title="t", body_md="b", function_tag="trivia")


def test_card_draft_translation_is_optional():
    """: 번역은 선택 필드 — 없어도 카드 초안은 유효하다."""
    d = GeneratedCardDraft(type="recall", question="q", answer="a")
    assert d.translation is None


def test_merge_verdict_out_requires_reason():
    with pytest.raises(ValidationError):
        MergeVerdictOut(same_entity=True)
