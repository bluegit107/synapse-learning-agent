"""인증 코어 — 순수 함수. DB나 FastAPI를 import하지 않는다(core 계층 규칙).

설계:
  - 비밀번호 해싱은 Argon2id. bcrypt의 72바이트 절단 문제가 없고 메모리-하드라 GPU 공격에 강하다.
  - 토큰은 짧은 access(15분) + 긴 refresh(30일) 쌍. refresh는 DB에 해시로 저장해 폐기(revoke)가 가능하다.
    JWT만 쓰고 폐기 수단이 없으면 "로그아웃/기기 해제"가 구현 불가능해진다.
  - refresh 토큰은 **회전(rotation)**한다: 사용하면 즉시 폐기하고 새 것을 발급한다.
    탈취된 토큰이 재사용되면 같은 family의 토큰을 전부 폐기해 재사용을 탐지한다.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

ACCESS_TTL = timedelta(minutes=15)
REFRESH_TTL = timedelta(days=30)
ALGORITHM = "HS256"

# OWASP 권장 수준의 보수적 설정. 낮추려면 ADR을 먼저 쓴다.
_hasher = PasswordHasher(time_cost=3, memory_cost=64 * 1024, parallelism=4)


class AuthError(Exception):
    """인증 실패. 호출자는 이유를 사용자에게 구분해 노출하지 않는다(계정 열거 방지)."""


@dataclass(frozen=True)
class TokenPair:
    access_token: str
    refresh_token: str
    refresh_token_hash: str  # DB에 저장되는 값. 원본은 저장하지 않는다.
    expires_at: datetime     # refresh 만료


def hash_password(password: str) -> str:
    if len(password) < 8:
        raise ValueError("password must be at least 8 characters")
    return _hasher.hash(password)


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        _hasher.verify(stored_hash, password)
        return True
    except (VerifyMismatchError, InvalidHashError):
        return False


def needs_rehash(stored_hash: str) -> bool:
    """파라미터를 올린 뒤 로그인 시 자동 업그레이드하기 위한 훅."""
    return _hasher.check_needs_rehash(stored_hash)


def _now() -> datetime:
    return datetime.now(UTC)


def create_access_token(user_id: UUID, secret: str, *, now: datetime | None = None) -> str:
    issued = now or _now()
    payload = {
        "sub": str(user_id),
        "type": "access",
        "iat": int(issued.timestamp()),
        "exp": int((issued + ACCESS_TTL).timestamp()),
    }
    return jwt.encode(payload, secret, algorithm=ALGORITHM)


def decode_access_token(token: str, secret: str) -> UUID:
    """유효하면 user_id를 반환한다. 만료·위조·타입 불일치는 모두 AuthError."""
    try:
        payload: dict[str, Any] = jwt.decode(token, secret, algorithms=[ALGORITHM])
    except jwt.PyJWTError as exc:
        raise AuthError("invalid token") from exc
    if payload.get("type") != "access":
        # refresh 토큰을 access로 쓰려는 시도를 차단한다.
        raise AuthError("wrong token type")
    try:
        return UUID(payload["sub"])
    except (KeyError, ValueError, TypeError) as exc:
        raise AuthError("invalid subject") from exc


def hash_refresh_token(token: str) -> str:
    """refresh 토큰은 원본 대신 해시로 저장한다(DB 유출 시 재사용 방지).

    무작위 고엔트로피 값이므로 느린 KDF가 아니라 SHA-256으로 충분하다 —
    비밀번호와 달리 사전 공격 대상이 아니다.
    """
    return hashlib.sha256(token.encode()).hexdigest()


def issue_token_pair(user_id: UUID, secret: str, *, now: datetime | None = None) -> TokenPair:
    issued = now or _now()
    refresh = secrets.token_urlsafe(48)
    return TokenPair(
        access_token=create_access_token(user_id, secret, now=issued),
        refresh_token=refresh,
        refresh_token_hash=hash_refresh_token(refresh),
        expires_at=issued + REFRESH_TTL,
    )
