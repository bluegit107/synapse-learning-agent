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


def limits(db: Session, user_id: UUID, *, now: datetime | None = None) -> UsageLimitsOut:
    """5시간 창 + 주 한도의 현재 %와 초기화 시각. 값은 llm_calls의 비용 합(기록 시점 단가)."""
    s = get_settings()
    now = now or datetime.now(UTC)
    rows = db.execute(select(LLMCall.created_at, LLMCall.cost_usd)
                      .where(LLMCall.user_id == user_id, LLMCall.created_at >= now - 2 * WEEK,
                             LLMCall.cost_usd.is_not(None))).all()
    events = [(t, float(c)) for t, c in rows]
    w_cost, w_reset = current_window(events, WINDOW, now)
    k_cost, k_reset = current_window(events, WEEK, now)
    w_pct = 100 * w_cost / s.usage_window_usd if s.usage_window_usd > 0 else 0.0
    k_pct = 100 * k_cost / s.usage_week_usd if s.usage_week_usd > 0 else 0.0
    bulk = call_cost(DEFAULT_TOKENS["quiz_item"], s.llm_model_bulk, s.llm_prices()) if s.llm_provider != "mock" else 0.0
    unit = {"quiz_item": round(100 * bulk / s.usage_window_usd, 3) if s.usage_window_usd > 0 else 0.0}
    return UsageLimitsOut(enabled=s.usage_limits, window_pct=round(min(w_pct, 100), 1), window_resets_at=w_reset,
                          week_pct=round(min(k_pct, 100), 1), week_resets_at=k_reset,
                          blocked=s.usage_limits and (w_pct >= 100 or k_pct >= 100), unit_pct=unit,
                          window_usd=s.usage_window_usd)


def ensure_budget(db: Session, user_id: UUID) -> None:
    """생성 전에 부른다 — 한도에 닿았으면 UsageLimitError(먼저 닿는 쪽의 초기화 시각)."""
    lim = limits(db, user_id)
    if lim.blocked:
        resets = [r for r, p in ((lim.window_resets_at, lim.window_pct), (lim.week_resets_at, lim.week_pct)) if p >= 100 and r]
        raise UsageLimitError(max(resets) if resets else None)
