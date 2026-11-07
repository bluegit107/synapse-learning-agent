"""Google OpenID Connect — 인가 코드 + PKCE 흐름의 순수 부분. HTTP·DB 없음.

흐름: /auth/google/start가 state·nonce·PKCE verifier를 만들어 서명 쿠키에 담고 구글로 보낸다 →
구글이 /auth/google/callback?code&state로 돌려보낸다 → 쿠키의 state와 비교 → 토큰 엔드포인트에서 code를
id_token으로 교환(verifier·client_secret 동반) → 여기서 id_token 클레임을 검증한다.

id_token 서명 검증을 따로 하지 않는 이유: 토큰을 브라우저 등 제3자를 거치지 않고 **구글 토큰 엔드포인트에서
TLS로 직접**(클라이언트 비밀과 함께) 받았다. OpenID Connect Core 1.0 6항이 이 경우 서명 대신
TLS 서버 검증을 허용한다. 대신 iss·aud·exp·nonce·email_verified는 반드시 검사한다.
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
from dataclasses import dataclass
from urllib.parse import urlencode

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
ISSUERS = frozenset({"https://accounts.google.com", "accounts.google.com"})
CLOCK_SKEW_SEC = 60


class OIDCError(ValueError):
    """구글 응답이 기대와 다르다 — 로그인을 거부한다(이유는 사용자에게 구분해 보여주지 않는다)."""


@dataclass(frozen=True)
class Flow:
    state: str
    nonce: str
    verifier: str
    next_path: str


def new_flow(next_path: str) -> Flow:
    return Flow(secrets.token_urlsafe(24), secrets.token_urlsafe(24), secrets.token_urlsafe(48), safe_next(next_path))


def safe_next(path: str | None) -> str:
    """로그인 뒤 돌아갈 경로 — 같은 사이트의 상대 경로만(오픈 리디렉트 방지). '//evil.com', 'https://…'는 '/'로."""
    if not path or not path.startswith("/") or path.startswith("//") or "\\" in path:
        return "/"
    return path


def pkce_challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


def authorize_url(flow: Flow, client_id: str, redirect_uri: str) -> str:
    return AUTHORIZE_URL + "?" + urlencode({
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": flow.state,
        "nonce": flow.nonce,
        "code_challenge": pkce_challenge(flow.verifier),
        "code_challenge_method": "S256",
        "prompt": "select_account",
    })


@dataclass(frozen=True)
class GoogleIdentity:
    sub: str
    email: str
    name: str | None


def _claims(id_token: str) -> dict:
    try:
        payload = id_token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return json.loads(base64.urlsafe_b64decode(payload))
    except (IndexError, ValueError) as exc:
        raise OIDCError("malformed id_token") from exc


def verify_id_token(id_token: str, *, client_id: str, nonce: str, now: float | None = None) -> GoogleIdentity:
    c = _claims(id_token)
    now = time.time() if now is None else now
    if c.get("iss") not in ISSUERS:
        raise OIDCError("wrong issuer")
    aud = c.get("aud")
    if aud != client_id and not (isinstance(aud, list) and client_id in aud):
        raise OIDCError("wrong audience")
    if float(c.get("exp", 0)) + CLOCK_SKEW_SEC < now:
        raise OIDCError("expired")
    if not nonce or c.get("nonce") != nonce:
        raise OIDCError("nonce mismatch")
    if not c.get("sub") or not c.get("email"):
        raise OIDCError("missing subject/email")
    if c.get("email_verified") not in (True, "true"):
        raise OIDCError("email not verified")   # 구글이 확인한 이메일만 계정 연결에 쓴다
    return GoogleIdentity(str(c["sub"]), str(c["email"]).lower(), c.get("name"))
