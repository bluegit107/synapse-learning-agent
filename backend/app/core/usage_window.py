"""사용량 창 계산 — 순수 함수. Claude·ChatGPT 구독처럼 창 안 첫 과금 호출부터 span 뒤에 초기화된다."""
from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta

WINDOW = timedelta(hours=5)
WEEK = timedelta(days=7)


def current_window(events: Iterable[tuple[datetime, float]], span: timedelta, now: datetime) -> tuple[float, datetime | None]:
    """(시각, 비용) 기록 → (지금 창의 비용 합, 초기화 시각). 지금 열린 창이 없으면 (0, None).
    창은 직전 창이 끝난 뒤 첫 호출에서 열린다 — 오래 쉬었다 오면 한도가 통째로 돌아와 있다."""
    start: datetime | None = None
    total = 0.0
    for t, cost in sorted(events, key=lambda e: e[0]):
        if t > now:
            break
        if start is None or t >= start + span:
            start, total = t, 0.0
        total += cost
    if start is None or now >= start + span:
        return 0.0, None
    return total, start + span
