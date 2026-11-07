"""내 호출·비용 사용량(0.6). 집계는 agents/usage."""
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.agents import usage
from app.api.deps import current_user
from app.db import get_db
from app.models import User
from app.schemas import UsageLimitsOut, UsageOut

router = APIRouter()


@router.get("", response_model=UsageOut)
def my_usage(days: int = Query(30, ge=1, le=365), db: Session = Depends(get_db),
             user: User = Depends(current_user)) -> UsageOut:
    return usage.summary(db, user.id, days=days)


@router.get("/limits", response_model=UsageLimitsOut)
def my_limits(db: Session = Depends(get_db), user: User = Depends(current_user)) -> UsageLimitsOut:
    return usage.limits(db, user.id)
