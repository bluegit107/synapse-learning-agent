"""할 일·학습 보조 순수 계산."""
from datetime import UTC, date, datetime, timedelta

import pytest

from app.core.planning import (
    CardLite,
    card_bucket,
    due_forecast,
    next_occurrence,
    position_between,
    readiness,
)


@pytest.mark.parametrize("rule,due,expected", [
    ("daily", date(2026, 10, 2), date(2026, 10, 3)),
    ("weekdays", date(2026, 10, 2), date(2026, 10, 5)),      # 금 → 월
    ("weekly", date(2026, 10, 2), date(2026, 10, 9)),
    ("monthly", date(2026, 1, 31), date(2026, 2, 28)),        # 없는 날 → 말일
    ("monthly", date(2026, 12, 15), date(2027, 1, 15)),
])
def test_next_occurrence(rule, due, expected):
    assert next_occurrence(due, rule) == expected


def test_next_occurrence_rejects_unknown_rule():
    with pytest.raises(ValueError):
        next_occurrence(date(2026, 1, 1), "yearly")


def test_position_between_orders_and_handles_ends():
    assert position_between(1.0, 2.0) == 1.5
    assert position_between(None, 1024.0) < 1024.0
    assert position_between(1024.0, None) > 1024.0
    assert position_between(None, None) > 0


def test_card_bucket_matches_cohort_rules():
    assert card_bucket(CardLite(None, None, None)) == "new"
    assert card_bucket(CardLite(0.99, 0.2, "relearning")) == "weak"   # 방금 틀림 — R이 높아도
    assert card_bucket(CardLite(0.5, 30.0, "review")) == "weak"
    assert card_bucket(CardLite(0.95, 5.0, "review")) == "learning"
    assert card_bucket(CardLite(0.95, 30.0, "review")) == "mature"


def test_readiness_per_day_rounds_up_and_is_none_after_the_date():
    cards = [CardLite(None, None, None)] * 5 + [CardLite(0.95, 30.0, "review")] * 5
    r = readiness(cards, days_left=3)
    assert (r.total, r.mature, r.new, r.per_day) == (10, 5, 5, 2)   # 익숙하지 않은 5장 / 3일 → 하루 2장
    assert r.ratio == 0.5
    assert readiness(cards, days_left=0).per_day is None


def test_due_forecast_buckets_by_local_date_and_folds_overdue_into_today():
    today = date(2026, 10, 2)
    kst_midnight = datetime(2026, 10, 2, 15, 30, tzinfo=UTC)   # 한국 10/3 00:30 → 내일
    dues = [datetime(2026, 9, 20, tzinfo=UTC), kst_midnight, kst_midnight + timedelta(days=30)]
    f = due_forecast(dues, today=today, days=3, tz="Asia/Seoul")
    assert f == [(date(2026, 10, 2), 1), (date(2026, 10, 3), 1), (date(2026, 10, 4), 0)]
