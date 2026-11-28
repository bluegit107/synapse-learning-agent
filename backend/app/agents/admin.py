"""관리 화면(-8, 2026-11-28) — 사용자 피드백용 읽기 전용 현황. 쓰기·사용자 조작은 없다(코드 발급·회수는 devtools/access_codes 명령 그대로).

개인정보 최소: 이메일은 앞 2자 + 도메인으로 가리고, 문서 이름·질문 글·답은 보이지 않는다. 비용은 llm_calls 합(정가 기준).
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import AccessCode, AccessGrant, AssistantRun, LLMCall, SourceDocument, User
from app.schemas import (
    AdminCodesOut,
    AdminCostRow,
    AdminDayOut,
    AdminFailureOut,
    AdminOverviewOut,
    AdminUsersOut,
)

DAYS = 14


def mask_email(email: str) -> str:
    name, _, domain = email.partition("@")
    return f"{name[:2]}{'*' * max(1, len(name) - 2)}@{domain}" if domain else f"{email[:2]}***"


def _usd(v) -> float:
    return round(float(v or 0), 4)


def overview(db: Session, *, now: datetime | None = None) -> AdminOverviewOut:
    s = get_settings()
    now = now or datetime.now(UTC)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    d1, d7, d30 = now - timedelta(days=1), now - timedelta(days=7), now - timedelta(days=30)

    def cost_since(t: datetime) -> float:
        return _usd(db.scalar(select(func.sum(LLMCall.cost_usd)).where(LLMCall.created_at >= t)))

    users = AdminUsersOut(
        total=db.scalar(select(func.count()).select_from(User)) or 0,
        new_7d=db.scalar(select(func.count()).select_from(User).where(User.created_at >= d7)) or 0,
        active_7d=db.scalar(select(func.count()).select_from(User).where(User.last_login_at >= d7)) or 0,
        with_access=db.scalar(select(func.count(func.distinct(AccessGrant.user_id)))
                              .where(or_(AccessGrant.expires_at.is_(None), AccessGrant.expires_at > now))) or 0,
    )
    codes = AdminCodesOut(
        issued=db.scalar(select(func.count()).select_from(AccessCode)) or 0,
        used=db.scalar(select(func.count()).select_from(AccessCode).where(AccessCode.used_count > 0)) or 0,
        revoked=db.scalar(select(func.count()).select_from(AccessCode).where(AccessCode.revoked_at.is_not(None))) or 0,
    )
    by_agent = [AdminCostRow(key=a, usd=_usd(c), calls=n) for a, c, n in db.execute(
        select(LLMCall.agent, func.sum(LLMCall.cost_usd), func.count()).where(LLMCall.created_at >= today)
        .group_by(LLMCall.agent).order_by(func.sum(LLMCall.cost_usd).desc().nulls_last()))]
    # 날짜는 UTC로 묶는다 — 하루 상한(service_budget_exhausted)과 같은 기준. DB 세션 시간대(KST)로 묶으면 '오늘'과 어긋났다
    day = func.date_trunc("day", func.timezone("UTC", LLMCall.created_at))
    per_day = {r[0].date(): _usd(r[1]) for r in db.execute(
        select(day, func.sum(LLMCall.cost_usd)).where(LLMCall.created_at >= today - timedelta(days=DAYS - 1)).group_by(day))}
    days = [AdminDayOut(day=(today - timedelta(days=i)).date(), usd=per_day.get((today - timedelta(days=i)).date(), 0.0))
            for i in range(DAYS - 1, -1, -1)]
    top = [AdminCostRow(key=mask_email(e), usd=_usd(c), calls=n) for e, c, n in db.execute(
        select(User.email, func.sum(LLMCall.cost_usd), func.count()).join(User, User.id == LLMCall.user_id)
        .where(LLMCall.created_at >= d7).group_by(User.email).order_by(func.sum(LLMCall.cost_usd).desc().nulls_last()).limit(5))]
    recent = [AdminFailureOut(at=at, agent=a, purpose=p, error=(err or "")[:160]) for at, a, p, err in db.execute(
        select(LLMCall.created_at, LLMCall.agent, LLMCall.purpose, LLMCall.error).where(LLMCall.ok.is_(False))
        .order_by(LLMCall.created_at.desc()).limit(8))]
    return AdminOverviewOut(
        generated_at=now, environment=s.environment, llm_provider="mock" if s.mock_mode else s.llm_provider,
        models={"judge": s.llm_model_judge, "bulk": s.llm_model_bulk, "vision": s.llm_model_vision},
        users=users, codes=codes, cost_today=cost_since(today), cost_7d=cost_since(d7), cost_30d=cost_since(d30),
        daily_cap=s.global_daily_usd, by_agent_today=by_agent, days=days, top_users_7d=top,
        llm_failed_24h=db.scalar(select(func.count()).select_from(LLMCall).where(LLMCall.ok.is_(False), LLMCall.created_at >= d1)) or 0,
        runs_failed_24h=db.scalar(select(func.count()).select_from(AssistantRun)
                                  .where(AssistantRun.stop_reason == "error", AssistantRun.created_at >= d1)) or 0,
        docs_failed_7d=db.scalar(select(func.count()).select_from(SourceDocument)
                                 .where(SourceDocument.status == "failed", SourceDocument.created_at >= d7)) or 0,
        recent_failures=recent,
    )
