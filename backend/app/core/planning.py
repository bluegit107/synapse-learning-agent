"""할 일·마일스톤과 학습 보조의 순수 계산. DB·시계 없음 — 호출자가 오늘 날짜와 시간대를 준다.

- 반복 할 일의 다음 날짜, 칸반 끌어 옮기기의 순서값(분수 인덱스)
- 학습 보조: 마일스톤(시험 범위 문서)의 카드 준비도, 날짜별 복습 예보
카드 상태 판정은 노드·노드군과 같은 규칙(core/cohort — 성숙 = FSRS 안정도 ≥ 21일)이다. FSRS 값은 그대로 읽기만 한다.
"""
from __future__ import annotations

import calendar
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.core.cohort import MATURE_STABILITY_DAYS, WEAK_CARD_THRESHOLD

STATUSES = ("backlog", "todo", "doing", "done")
RECURRENCES = ("daily", "weekdays", "weekly", "monthly")
MILESTONE_KINDS = ("exam", "deadline", "event", "goal")
POSITION_GAP = 1024.0


def next_occurrence(due: date, rule: str) -> date:
    """반복 할 일을 끝냈을 때 다음 회차의 마감일. monthly는 같은 날, 없는 날이면 그 달 말일(1/31 → 2/28)."""
    if rule == "daily":
        return due + timedelta(days=1)
    if rule == "weekdays":
        nxt = due + timedelta(days=1)
        while nxt.weekday() >= 5:
            nxt += timedelta(days=1)
        return nxt
    if rule == "weekly":
        return due + timedelta(days=7)
    if rule == "monthly":
        y, m = (due.year + 1, 1) if due.month == 12 else (due.year, due.month + 1)
        return date(y, m, min(due.day, calendar.monthrange(y, m)[1]))
    raise ValueError(f"unknown recurrence: {rule}")


def position_between(before: float | None, after: float | None) -> float:
    """칸 안에서 before 다음, after 앞에 놓일 순서값. 한쪽이 없으면 간격만큼 떨어뜨린다."""
    if before is None and after is None:
        return POSITION_GAP
    if before is None:
        return after - POSITION_GAP  # type: ignore[operator]
    if after is None:
        return before + POSITION_GAP
    return (before + after) / 2


# --- 학습 보조 --------------------------------------------------------------------------------------

@dataclass(frozen=True)
class CardLite:
    retrievability: float | None   # None = 아직 복습 안 함
    stability: float | None
    fsrs_state: str | None


def card_bucket(c: CardLite) -> str:
    """new(새 카드) | weak(틀렸거나 잊어 가는) | learning(학습 중) | mature(익숙함)."""
    if c.retrievability is None:
        return "new"
    if c.fsrs_state == "relearning" or c.retrievability < WEAK_CARD_THRESHOLD:
        return "weak"
    if c.stability is not None and c.stability >= MATURE_STABILITY_DAYS:
        return "mature"
    return "learning"


@dataclass(frozen=True)
class Readiness:
    total: int
    mature: int
    learning: int
    new: int
    weak: int
    days_left: int
    per_day: int | None   # 남은 날 동안 하루에 다뤄야 할 카드(익숙하지 않은 것) — 지난 마일스톤이면 None

    @property
    def ratio(self) -> float:
        return self.mature / self.total if self.total else 0.0


def readiness(cards: Iterable[CardLite], days_left: int) -> Readiness:
    counts = {"new": 0, "weak": 0, "learning": 0, "mature": 0}
    for c in cards:
        counts[card_bucket(c)] += 1
    total = sum(counts.values())
    remaining = total - counts["mature"]
    per_day = -(-remaining // days_left) if days_left > 0 else None   # 올림
    return Readiness(total, counts["mature"], counts["learning"], counts["new"], counts["weak"], days_left, per_day)


def due_forecast(dues: Sequence[datetime], *, today: date, days: int, tz: str) -> list[tuple[date, int]]:
    """앞으로 days일 동안 날짜별 복습 도래 카드 수(사용자 현지 날짜). 이미 지난 것은 오늘에 더한다 — 오늘 할 일이다."""
    zone = ZoneInfo(tz)
    out = {today + timedelta(days=i): 0 for i in range(days)}
    last = today + timedelta(days=days - 1)
    for due in dues:
        d = due.astimezone(zone).date()
        d = max(d, today)
        if d <= last:
            out[d] += 1
    return sorted(out.items())
