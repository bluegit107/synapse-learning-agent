"""원자 분해 프롬프트/순서부여 — 순수 함수라 네트워크·LLM 없이 검증한다.

스키마(AtomicOut/AtomicDecomposeOut) 자체의 계약 테스트는 tests/test_schemas.py에 있다.
실제 LLM 호출 경로는 tests/test_ingestion_pipeline.py에서 MockLLMProvider로 검증한다.
"""
import pytest
from pydantic import ValidationError

from app.core.decompose import (
    MAX_ATOM_TOKENS,
    approx_tokens,
    assign_order,
    build_user_prompt,
    exceeds_token_budget,
)
from app.schemas import AtomicOut


def test_atomic_out_tag_candidates_default_empty():
    a = AtomicOut(title="t", body_md="b")
    assert a.tag_candidates == []


def test_atomic_out_requires_title_and_body():
    with pytest.raises(ValidationError):
        AtomicOut(body_md="b")  # title 누락


def test_build_user_prompt_includes_heading_path():
    prompt = build_user_prompt("본문", ("1장", "1.1절"))
    assert "1장 > 1.1절" in prompt
    assert "본문" in prompt


def test_build_user_prompt_without_heading_path():
    prompt = build_user_prompt("본문")
    assert "제목 없음" in prompt


def test_exceeds_token_budget_true_for_long_body():
    long_body = "가" * (int(MAX_ATOM_TOKENS * 2.2) + 100)  # CHARS_PER_TOKEN=2.2 초과 유도
    assert exceeds_token_budget(AtomicOut(title="t", body_md=long_body))


def test_exceeds_token_budget_false_for_short_body():
    assert not exceeds_token_budget(AtomicOut(title="t", body_md="짧은 본문"))


def test_approx_tokens_matches_chunking_ratio():
    from app.core.chunking import estimate_tokens
    text = "테스트 문장" * 20
    assert approx_tokens(text) == estimate_tokens(text)


def test_assign_order_starts_at_zero_by_default():
    atoms = [AtomicOut(title="a", body_md="x"), AtomicOut(title="b", body_md="y")]
    ordered = assign_order(atoms)
    assert [i for i, _ in ordered] == [0, 1]


def test_assign_order_respects_offset_for_multi_chunk_sources():
    atoms = [AtomicOut(title="a", body_md="x")]
    ordered = assign_order(atoms, start=5)
    assert ordered[0][0] == 5
