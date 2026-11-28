"""FastAPI 의존성. 인증이 붙는 유일한 지점이다.

모든 데이터 접근 라우터는 current_user를 통해서만 user_id를 얻는다.
쿼리 파라미터나 바디로 user_id를 받는 엔드포인트를 만들지 않는다 — IDOR의 전형적 경로다.
"""
from uuid import UUID

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from app.agents import access, usage
from app.agents.consent import has_llm_consent
from app.config import get_settings
from app.core.security import AuthError, decode_access_token
from app.db import get_db
from app.models import User

UNAUTHORIZED = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="invalid credentials",
    headers={"WWW-Authenticate": "Bearer"},
)


def current_user(
    authorization: str = Header(default=""),
    db: Session = Depends(get_db),
) -> User:
    if not authorization.startswith("Bearer "):
        raise UNAUTHORIZED
    try:
        user_id: UUID = decode_access_token(authorization[7:], get_settings().jwt_secret)
    except AuthError:
        raise UNAUTHORIZED from None
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise UNAUTHORIZED
    return user


def require_access(user: User = Depends(current_user), db: Session = Depends(get_db)) -> User:
    """이용 코드 게이트(alembic 0030) — 인증 라우터를 뺀 모든 라우터에 걸린다(main.py).

    계정은 누구나 만들 수 있지만 코드를 등록하지 않은 계정은 어떤 기능도 부르지 못한다: 403 access_required.
    프론트는 이 코드로 코드 입력 화면(/access)을 보여준다. 게이트가 꺼진 환경(개발)에서는 그냥 통과한다.
    """
    if not access.has_access(db, user.id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "access_required")
    return user


def consented_user(user: User = Depends(current_user), db: Session = Depends(get_db)) -> User:
    """ — 사용자 문서를 외부 LLM으로 보내는 동작(업로드 처리·심층 처리·질문하기)의 게이트.

    동의가 없으면 403 consent_required. 프론트는 이 코드로 동의 화면을 안내한다. 열람·복습은 current_user만 쓴다.
    과금이 생기는 길목이기도 해서 서비스 전체의 하루 비용 상한(GLOBAL_DAILY_USD)도 여기서 본다 — 닿으면 429.
    """
    if not has_llm_consent(db, user.id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "consent_required")
    if usage.service_budget_exhausted(db):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, {"code": "service_budget", "resets_at": usage.next_utc_midnight().isoformat()})
    return user
