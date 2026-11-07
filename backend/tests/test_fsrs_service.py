"""FSRS 래퍼 성질 테스트.

라이브러리 버전에 따라 구체적 간격 값은 바뀌므로 숫자를 하드코딩하지 않고 성질을 검증한다.
`fsrs` 미설치 환경에서는 스킵된다.
"""
from datetime import UTC, datetime, timedelta

import pytest

fsrs = pytest.importorskip("fsrs")

from app.core.fsrs_service import (
    CardState,
    build_scheduler,
    retrievability,
    review,
)

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def test_desired_retention_bounds_enforced():
    with pytest.raises(ValueError):
        build_scheduler(0.5)
    with pytest.raises(ValueError):
        build_scheduler(0.99)


def test_wrong_parameter_count_rejected():
    with pytest.raises(ValueError):
        build_scheduler(parameters=(0.1, 0.2))


def test_invalid_rating_rejected():
    s = build_scheduler()
    with pytest.raises(ValueError):
        review(CardState.new(), 5, s)


def test_good_rating_schedules_later_than_again():
    s = build_scheduler()
    base = CardState.new()
    _, due_again = review(base, 1, s, now=NOW)
    _, due_good = review(base, 3, s, now=NOW)
    assert due_good > due_again


def test_repeated_good_increases_stability():
    s = build_scheduler()
    state = CardState.new()
    prev = None
    for i in range(4):
        state, _ = review(state, 3, s, now=NOW + timedelta(days=i * 5))
        if prev is not None and state.stability is not None:
            assert state.stability >= prev
        prev = state.stability


def test_retrievability_decays_over_time():
    """R은 저장값이 아니라 경과시간의 함수다."""
    s = build_scheduler()
    state, _ = review(CardState.new(), 3, s, now=NOW)
    r_soon = retrievability(state, s, now=NOW + timedelta(days=1))
    r_later = retrievability(state, s, now=NOW + timedelta(days=60))
    assert r_soon > r_later


def test_card_state_has_no_retrievability_field():
    """스키마 회귀 방지: retrievability를 상태로 되살리려는 변경을 막는다."""
    assert not hasattr(CardState.new(), "retrievability")
