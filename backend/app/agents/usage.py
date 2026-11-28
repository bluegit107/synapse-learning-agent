"""사용자별 호출·비용 집계(0.6)와 사용량 한도(5시간 창 + 주 한도). llm_calls를 읽기만 한다."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import Date, cast, func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.cost import DEFAULT_TOKENS, call_cost
from app.core.usage_window import WEEK, WINDOW, current_window
from app.models import LLMCall, SourceDocument
from app.schemas import UsageBucketOut, UsageDayOut, UsageLimitsOut, UsageOut, UsageSourceOut

TOP_SOURCES = 10


def summary(db: Session, user_id: UUID, *, days: int = 30, now: datetime | None = None) -> UsageOut:
    since = (now or datetime.now(UTC)) - timedelta(days=days)
    mine = (LLMCall.user_id == user_id, LLMCall.created_at >= since)
    cost = func.coalesce(func.sum(LLMCall.cost_usd), 0)

    calls, total, unpriced, runs = db.execute(
        select(func.count(), cost, func.count().filter(LLMCall.cost_usd.is_(None)), func.count(func.distinct(LLMCall.run_id)))
        .where(*mine)
    ).one()
    by_purpose = db.execute(
        select(LLMCall.purpose, func.count(), cost,
               func.coalesce(func.sum(LLMCall.prompt_tokens), 0), func.coalesce(func.sum(LLMCall.completion_tokens), 0))
        .where(*mine).group_by(LLMCall.purpose).order_by(cost.desc(), LLMCall.purpose)
    ).all()
    day = cast(func.timezone("UTC", LLMCall.created_at), Date)
    by_day = db.execute(select(day, func.count(), cost).where(*mine).group_by(day).order_by(day)).all()
    by_source = db.execute(
        select(LLMCall.source_id, SourceDocument.filename, func.count(), cost)
        .outerjoin(SourceDocument, SourceDocument.id == LLMCall.source_id)
        .where(*mine, LLMCall.source_id.is_not(None))
        .group_by(LLMCall.source_id, SourceDocument.filename).order_by(cost.desc()).limit(TOP_SOURCES)
    ).all()
    return UsageOut(
        days=days, calls=calls, cost_usd=float(total), unpriced_calls=unpriced, assistant_runs=runs,
        by_purpose=[UsageBucketOut(key=k, calls=n, cost_usd=float(c), prompt_tokens=p, completion_tokens=o)
                    for k, n, c, p, o in by_purpose],
        by_day=[UsageDayOut(day=d, calls=n, cost_usd=float(c)) for d, n, c in by_day],
        by_source=[UsageSourceOut(source_id=sid, filename=fn, calls=n, cost_usd=float(c)) for sid, fn, n, c in by_source],
    )


class UsageLimitError(RuntimeError):
    """한도에 닿았다 — 새 생성·처리를 막는다(만든 것 보기·복습·필기는 언제나 된다)."""

    def __init__(self, resets_at: datetime | None):
        super().__init__("usage limit")
        self.resets_at = resets_at


def _cost_events(db: Session, user_id: UUID, now: datetime) -> list[tuple[datetime, float]]:
    rows = db.execute(select(LLMCall.created_at, LLMCall.cost_usd)
                      .where(LLMCall.user_id == user_id, LLMCall.created_at >= now - 2 * WEEK,
                             LLMCall.cost_usd.is_not(None))).all()
    return [(t, float(c)) for t, c in rows]


def judge_questions(db: Session, user_id: UUID, *, now: datetime | None = None,
                    events: list[tuple[datetime, float]] | None = None) -> tuple[int, datetime | None]:
    """(이번 5시간 창에서 판단 모델로 답한 질문 수, 창 초기화 시각). 답 작성(assistant_compose)을 판단 모델로 한 실행을 센다 —
    로비(작은 모델)·가벼운 모델로 답한 질문은 세지 않는다. 열린 창이 없으면 (0, None)."""
    now = now or datetime.now(UTC)
    _cost, reset = current_window(events if events is not None else _cost_events(db, user_id, now), WINDOW, now)
    if reset is None:
        return 0, None
    n = db.scalar(select(func.count(func.distinct(LLMCall.run_id)))
                  .where(LLMCall.user_id == user_id, LLMCall.purpose == "assistant_compose",
                         LLMCall.model == get_settings().llm_model_judge, LLMCall.created_at >= reset - WINDOW,
                         LLMCall.created_at <= now))
    return int(n or 0), reset


def question_model(db: Session, user_id: UUID, *, now: datetime | None = None) -> tuple[bool, datetime | None]:
    """질문을 가벼운 모델로 답할지 — (가벼운 모델인가, 창 초기화 시각). 한도를 끈 설정·상한 0이면 늘 판단 모델."""
    s = get_settings()
    if not s.usage_limits or s.usage_judge_questions <= 0:
        return False, None
    used, reset = judge_questions(db, user_id, now=now)
    return used >= s.usage_judge_questions, reset


def limits(db: Session, user_id: UUID, *, now: datetime | None = None) -> UsageLimitsOut:
    """5시간 창 + 주 한도의 현재 %와 초기화 시각. 값은 llm_calls의 비용 합(기록 시점 단가)."""
    s = get_settings()
    now = now or datetime.now(UTC)
    events = _cost_events(db, user_id, now)
    w_cost, w_reset = current_window(events, WINDOW, now)
    k_cost, k_reset = current_window(events, WEEK, now)
    w_pct = 100 * w_cost / s.usage_window_usd if s.usage_window_usd > 0 else 0.0
    k_pct = 100 * k_cost / s.usage_week_usd if s.usage_week_usd > 0 else 0.0
    bulk = call_cost(DEFAULT_TOKENS["quiz_item"], s.llm_model_bulk, s.llm_prices()) if s.llm_provider != "mock" else 0.0
    unit = {"quiz_item": round(100 * bulk / s.usage_window_usd, 3) if s.usage_window_usd > 0 else 0.0}
    return UsageLimitsOut(enabled=s.usage_limits, window_pct=round(min(w_pct, 100), 1), window_resets_at=w_reset,
                          week_pct=round(min(k_pct, 100), 1), week_resets_at=k_reset,
                          blocked=s.usage_limits and (w_pct >= 100 or k_pct >= 100), unit_pct=unit,
                          window_usd=s.usage_window_usd,
                          judge_questions_used=judge_questions(db, user_id, now=now, events=events)[0],
                          judge_questions_cap=max(0, s.usage_judge_questions) if s.usage_limits else 0)


def next_utc_midnight(now: datetime | None = None) -> datetime:
    now = now or datetime.now(UTC)
    return (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)


def service_budget_exhausted(db: Session, *, now: datetime | None = None) -> bool:
    """모든 사용자의 오늘(UTC) LLM 비용 합이 GLOBAL_DAILY_USD에 닿았는가. 0이면 상한 없음.
    사용자별 한도와 별개의 마지막 방어선 — 코드를 받은 사람이 많아져도 하루 지출이 이 값을 넘지 않는다."""
    cap = get_settings().global_daily_usd
    if cap <= 0:
        return False
    now = now or datetime.now(UTC)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    spent = db.scalar(select(func.coalesce(func.sum(LLMCall.cost_usd), 0)).where(LLMCall.created_at >= start))
    return float(spent or 0) >= cap


def ensure_budget(db: Session, user_id: UUID) -> None:
    """생성 전에 부른다 — 한도에 닿았으면 UsageLimitError(먼저 닿는 쪽의 초기화 시각)."""
    lim = limits(db, user_id)
    if lim.blocked:
        resets = [r for r, p in ((lim.window_resets_at, lim.window_pct), (lim.week_resets_at, lim.week_pct)) if p >= 100 and r]
        raise UsageLimitError(max(resets) if resets else None)
