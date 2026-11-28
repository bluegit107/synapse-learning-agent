"""시험 학습 계획(11-28, 최종 개선 P0-2) — 순수 함수, LLM 없음.

시험 범위 커리큘럼(자료 순 → 단원 순 → 개념)에서 아직 익숙하지 않은 개념이 남은 단원을 시험 전날까지의 날에 나눈다.
- 단원은 쪼개지 않는다(한 단원 = 한 번에 공부할 덩어리). 순서는 커리큘럼 그대로(선수 먼저).
- 하루 분량은 '남은 개념 수'로 고르게 — 앞에서부터 누적 몫(전체 × k/날수)을 넘기 직전까지 담는다.
- 시험 전 마지막 review_days일은 새 단원 없이 총복습(약한 개념·모의고사)으로 남긴다. 날이 모자라면 총복습 날을 먼저 줄인다.
- 오늘 시험이거나 지났으면 계획 없음.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from uuid import UUID

REVIEW_DAYS = 1


@dataclass(frozen=True)
class Unit:
    source_id: UUID
    title: str                       # "자료 · 단원"
    concept_ids: tuple[UUID, ...]    # 아직 익숙하지 않은 개념만
    concept_names: tuple[str, ...]


@dataclass
class DayPlan:
    day: date
    units: list[Unit] = field(default_factory=list)
    review: bool = False             # 총복습 날


def plan(units: list[Unit], *, today: date, exam: date, review_days: int = REVIEW_DAYS) -> list[DayPlan]:
    todo = [u for u in units if u.concept_ids]
    days_left = (exam - today).days            # 오늘부터 시험 전날까지 쓸 수 있는 날 수
    if days_left <= 0:
        return []
    review_days = max(0, min(review_days, days_left - 1))
    study_days = days_left - review_days
    if not todo:
        return [DayPlan(today + timedelta(days=i), review=True) for i in range(days_left - review_days, days_left)] if review_days else []
    days: list[DayPlan] = [DayPlan(today + timedelta(days=i)) for i in range(study_days)]
    total = sum(len(u.concept_ids) for u in todo)
    done, k = 0, 0
    for u in todo:
        # 이 단원을 넣으면 오늘 몫(누적 목표)을 넘고 오늘이 이미 차 있으면 다음 날로 — 마지막 날은 남은 것을 다 받는다
        while k < study_days - 1 and days[k].units and done + len(u.concept_ids) > total * (k + 1) / study_days:
            k += 1
        days[k].units.append(u)
        done += len(u.concept_ids)
    plans = [d for d in days if d.units]
    plans += [DayPlan(exam - timedelta(days=review_days - i), review=True) for i in range(review_days)]
    return plans
