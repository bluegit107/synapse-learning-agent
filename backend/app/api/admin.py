"""관리 화면 API(-8) — ADMIN_EMAILS의 계정만. 그 밖에는 404(있는지도 모르게). 읽기 전용."""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.agents import admin
from app.api.deps import current_user
from app.config import get_settings
from app.db import get_db
from app.models import User
from app.schemas import AdminOverviewOut

router = APIRouter()


@router.get("/overview", response_model=AdminOverviewOut)
def overview(db: Session = Depends(get_db), user: User = Depends(current_user)) -> AdminOverviewOut:
    if not get_settings().is_admin(user.email):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not found")
    return admin.overview(db)
