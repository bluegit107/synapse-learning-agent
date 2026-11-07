"""인증 코어 회귀 테스트 ."""
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.core.security import (
    AuthError,
    create_access_token,
    decode_access_token,
    hash_password,
    hash_refresh_token,
    issue_token_pair,
    verify_password,
)

SECRET = "test-secret-not-for-production"
UID = uuid4()
NOW = datetime(2026, 1, 1, tzinfo=UTC)


def test_password_roundtrip():
    h = hash_password("correct horse battery")
    assert verify_password("correct horse battery", h)
    assert not verify_password("wrong password", h)


def test_same_password_gives_different_hashes():
    """salt가 적용되는지 확인. 같은 해시가 나오면 레인보우 테이블에 노출된다."""
    assert hash_password("samepass123") != hash_password("samepass123")


def test_short_password_rejected():
    with pytest.raises(ValueError):
        hash_password("short")


def test_malformed_hash_does_not_raise():
    """DB가 오염돼도 500이 아니라 인증 실패로 처리되어야 한다."""
    assert not verify_password("anything", "not-a-real-hash")


def test_access_token_roundtrip():
    assert decode_access_token(create_access_token(UID, SECRET), SECRET) == UID


def test_expired_access_token_rejected():
    old = create_access_token(UID, SECRET, now=NOW - timedelta(days=1))
    with pytest.raises(AuthError):
        decode_access_token(old, SECRET)


def test_token_signed_with_other_secret_rejected():
    with pytest.raises(AuthError):
        decode_access_token(create_access_token(UID, "other-secret"), SECRET)


def test_refresh_token_cannot_be_used_as_access():
    """타입 혼동 공격 차단. refresh는 수명이 길어 access로 쓰이면 위험하다."""
    import jwt
    forged = jwt.encode(
        {"sub": str(UID), "type": "refresh", "exp": int((NOW + timedelta(days=1)).timestamp())},
        SECRET, algorithm="HS256",
    )
    with pytest.raises(AuthError):
        decode_access_token(forged, SECRET)


def test_refresh_token_stored_as_hash_only():
    pair = issue_token_pair(UID, SECRET)
    assert pair.refresh_token_hash == hash_refresh_token(pair.refresh_token)
    assert pair.refresh_token not in pair.refresh_token_hash


def test_refresh_tokens_are_unique():
    a, b = issue_token_pair(UID, SECRET), issue_token_pair(UID, SECRET)
    assert a.refresh_token != b.refresh_token
