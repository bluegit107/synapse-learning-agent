"""이용 코드와 이용 권한(alembic 0030) — 계정은 누구나 만들고, 기능은 코드를 등록한 계정만 쓴다.

막는 곳은 api/deps.require_access 하나다(인증 라우터를 뺀 모든 라우터에 걸린다). 코드 발급·폐기는 화면이 아니라
사용자 피드백 명령(devtools/access_codes.py)으로만 한다 — 관리자 화면을 열지 않으면 그 화면이 뚫릴 일도 없다.
"""
from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core import access_code
from app.models import AccessCode, AccessGrant, User
from app.schemas import AccessOut

PLANS = ("beta", "plus", "pro")


class RedeemError(Exception):
    """등록 거절. reason: invalid(없음·형식·폐기·만료·소진을 가리지 않는다 — 코드 추측에 단서를 주지 않게) | already | throttled."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _active(now: datetime):
    return (AccessGrant.revoked_at.is_(None), (AccessGrant.expires_at.is_(None)) | (AccessGrant.expires_at > now))


def current_grant(db: Session, user_id: UUID, *, now: datetime | None = None) -> AccessGrant | None:
    """지금 유효한 권한 중 가장 오래 가는 것(기한 없음이 먼저)."""
    now = now or datetime.now(UTC)
    return db.scalar(
        select(AccessGrant).where(AccessGrant.user_id == user_id, *_active(now))
        .order_by(AccessGrant.expires_at.desc().nulls_first()).limit(1)
    )


def status(db: Session, user_id: UUID) -> AccessOut:
    required = get_settings().access_gate_enabled()
    grant = current_grant(db, user_id)
    return AccessOut(required=required, active=grant is not None or not required,
                     plan=grant.plan if grant else None, expires_at=grant.expires_at if grant else None)


def has_access(db: Session, user_id: UUID) -> bool:
    return not get_settings().access_gate_enabled() or current_grant(db, user_id) is not None


# 코드 추측 방지(프로세스 메모리) — 계정마다 15분에 5번까지 틀릴 수 있다. 59비트 코드라 이것만으로 충분하고,
# 계정을 여러 개 만들어 돌리는 것은 가입 상한(api/auth)이 막는다.
_FAIL_WINDOW = timedelta(minutes=15)
_FAIL_LIMIT = 5
_fails: dict[UUID, list[datetime]] = {}
_fails_lock = threading.Lock()


def _throttled(user_id: UUID, now: datetime) -> bool:
    with _fails_lock:
        recent = [t for t in _fails.get(user_id, []) if now - t < _FAIL_WINDOW]
        _fails[user_id] = recent
        return len(recent) >= _FAIL_LIMIT


def _record_fail(user_id: UUID, now: datetime) -> None:
    with _fails_lock:
        _fails.setdefault(user_id, []).append(now)


def redeem(db: Session, user: User, raw: str, *, now: datetime | None = None) -> AccessGrant:
    """코드를 이 계정에 등록한다. 커밋은 부른 쪽이 한다(가입과 한 트랜잭션으로 묶을 수 있게).

    코드 행을 잠그고 남은 횟수를 본다 — 1회용 코드를 두 사람이 동시에 넣어도 한 사람만 된다.
    """
    now = now or datetime.now(UTC)
    if _throttled(user.id, now):
        raise RedeemError("throttled")
    normalized = access_code.normalize(raw)
    code = None
    if normalized:
        code = db.scalar(select(AccessCode).where(AccessCode.code_hash == access_code.digest(normalized)).with_for_update())
    usable = (code is not None and code.revoked_at is None and (code.expires_at is None or code.expires_at > now)
              and code.used_count < code.max_uses)
    if code is not None and db.scalar(select(AccessGrant.id).where(AccessGrant.user_id == user.id, AccessGrant.code_id == code.id)):
        raise RedeemError("already")       # 자기가 이미 넣은 코드 — 실패 횟수에 넣지 않는다
    if not usable:
        _record_fail(user.id, now)
        raise RedeemError("invalid")
    code.used_count += 1
    grant = AccessGrant(user_id=user.id, code_id=code.id, plan=code.plan, source="code", granted_at=now,
                        expires_at=now + timedelta(days=code.grant_days) if code.grant_days else None)
    db.add(grant)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise RedeemError("already") from None
    return grant


# --- 사용자 피드백 명령(devtools/access_codes.py)이 쓰는 것 ------------------------------------------------

def create_codes(db: Session, *, count: int = 1, plan: str = "beta", max_uses: int = 1, grant_days: int | None = None,
                 valid_days: int | None = None, note: str | None = None, now: datetime | None = None) -> list[str]:
    """코드를 만들고 **원문**을 돌려준다 — 원문은 여기서 한 번만 나온다(DB에는 해시)."""
    if plan not in PLANS:
        raise ValueError(f"plan must be one of {PLANS}")
    if count < 1 or max_uses < 1:
        raise ValueError("count and max_uses must be >= 1")
    now = now or datetime.now(UTC)
    out = []
    for _ in range(count):
        raw = access_code.generate()
        normalized = access_code.normalize(raw)
        db.add(AccessCode(code_hash=access_code.digest(normalized), hint=access_code.hint(normalized), plan=plan, note=note,
                          max_uses=max_uses, used_count=0, grant_days=grant_days,
                          expires_at=now + timedelta(days=valid_days) if valid_days else None))
        out.append(raw)
    db.flush()
    return out


def list_codes(db: Session) -> list[AccessCode]:
    return list(db.scalars(select(AccessCode).order_by(AccessCode.created_at.desc())))


def revoke_code(db: Session, hint_or_id: str, *, with_grants: bool = False, now: datetime | None = None) -> int:
    """끝 4자리(또는 id)로 코드를 폐기한다 — 더는 등록할 수 없다. with_grants면 그 코드로 얻은 권한도 끊는다.
    돌려주는 값: 폐기한 코드 수(끝자리가 겹치면 여러 개 — 그때는 id로 다시)."""
    now = now or datetime.now(UTC)
    key = hint_or_id.strip().upper()
    codes = [c for c in list_codes(db) if c.revoked_at is None and (c.hint == key or str(c.id) == hint_or_id.strip())]
    if len(codes) > 1 and all(c.hint == key for c in codes):
        raise ValueError("끝자리가 같은 코드가 여러 개다 — id로 지정")
    for c in codes:
        c.revoked_at = now
        if with_grants:
            db.query(AccessGrant).filter(AccessGrant.code_id == c.id, AccessGrant.revoked_at.is_(None)).update({"revoked_at": now})
    db.flush()
    return len(codes)


def grant_user(db: Session, email: str, *, plan: str = "beta", days: int | None = None, now: datetime | None = None) -> AccessGrant:
    """코드 없이 개발자가 직접 권한을 준다(자기 계정 등)."""
    if plan not in PLANS:
        raise ValueError(f"plan must be one of {PLANS}")
    now = now or datetime.now(UTC)
    user = db.scalar(select(User).where(User.email == email.lower()))
    if user is None:
        raise LookupError(email)
    grant = AccessGrant(user_id=user.id, code_id=None, plan=plan, source="operator", granted_at=now,
                        expires_at=now + timedelta(days=days) if days else None)
    db.add(grant)
    db.flush()
    return grant


def revoke_user(db: Session, email: str, *, now: datetime | None = None) -> int:
    now = now or datetime.now(UTC)
    user = db.scalar(select(User).where(User.email == email.lower()))
    if user is None:
        raise LookupError(email)
    return db.query(AccessGrant).filter(AccessGrant.user_id == user.id, AccessGrant.revoked_at.is_(None)).update({"revoked_at": now})


def counts(db: Session, *, now: datetime | None = None) -> dict[str, int]:
    now = now or datetime.now(UTC)
    return {
        "users": db.scalar(select(func.count()).select_from(User)) or 0,
        "users_with_access": db.scalar(select(func.count(func.distinct(AccessGrant.user_id))).where(*_active(now))) or 0,
        "codes": db.scalar(select(func.count()).select_from(AccessCode)) or 0,
    }
