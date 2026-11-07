"""LLM 구조화 출력 계약 — schemas.py에 모인 스키마들의 형태를 고정한다."""
import pytest
from pydantic import ValidationError

from app.schemas import (
    AtomicDecomposeOut,
    AtomicOut,
    GeneratedCardDraft,
    MergeVerdictOut,
    PairJudgementOut,
    RelationBatchOut,
)


def test_atomic_decompose_out_wraps_atoms_list():
    out = AtomicDecomposeOut(atoms=[AtomicOut(title="t", body_md="b")])
    assert len(out.atoms) == 1


def test_atomic_out_function_tag_is_closed_set_with_default():
    assert AtomicOut(title="t", body_md="b").function_tag == "fact"
    assert AtomicOut(title="t", body_md="b", function_tag="taxonomy").function_tag == "taxonomy"
    with pytest.raises(ValidationError):
        AtomicOut(title="t", body_md="b", function_tag="trivia")


def test_pair_judgement_accepts_seven_predicates_and_none():
    """: 4종 → 7종 + 판정 거부(NONE)."""
    for p in ("REQUIRES", "RELATED_TO", "PART_OF", "CONTRADICTS", "IS_A", "SEQUENCE", "USED_FOR", "NONE"):
        assert PairJudgementOut(pair=0, predicate=p, confidence=0.5).predicate == p
    with pytest.raises(ValidationError):
        PairJudgementOut(pair=0, predicate="CAUSES", confidence=0.5)


def test_pair_judgement_confidence_bounded_and_subject_is_a_or_b():
    with pytest.raises(ValidationError):
        PairJudgementOut(pair=0, predicate="REQUIRES", confidence=1.5)
    with pytest.raises(ValidationError):
        PairJudgementOut(pair=0, predicate="REQUIRES", subject="C", confidence=0.5)


def test_relation_batch_defaults_empty():
    assert RelationBatchOut().judgements == []


def test_card_draft_translation_is_optional():
    """: 번역은 선택 필드 — 없어도 카드 초안은 유효하다."""
    d = GeneratedCardDraft(type="recall", question="q", answer="a")
    assert d.translation is None


def test_merge_verdict_out_requires_reason():
    with pytest.raises(ValidationError):
        MergeVerdictOut(same_entity=True)
