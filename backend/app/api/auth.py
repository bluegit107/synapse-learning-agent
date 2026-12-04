"""인증 라우터.

외부 인증: 신원 확인은 Google OpenID Connect에 맡긴다(auth/google/*). 이메일+비밀번호는
개발 환경에서만 열린다(Settings.password_auth_enabled). 어느 쪽이든 로그인 뒤 토큰 구조(
짧은 access + 회전 refresh 쿠키)는 같다.

계정 열거(account enumeration) 방지: 로그인 실패 시 "없는 이메일"과 "틀린 비밀번호"를
구분해 알려주지 않는다. 회원가입 중복도 같은 이유로 메시지를 일반화한다.

토큰 저장: refresh는 JSON 바디로도 내려주되(curl/모바일 호환) httpOnly 쿠키로도
같이 준다 — 웹 프론트는 쿠키만 쓰고 몸값(body)의 refresh_token은 무시하면 된다.
"""
import threading
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import jwt
from fastapi import APIRouter, Cookie, Depends, Header, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agents import access as access_agent
from app.agents import account as account_agent
from app.agents import consent as consent_agent
from app.api.deps import current_user
from app.config import get_settings
from app.core import oidc
from app.core.security import (
    hash_password,
    hash_refresh_token,
    issue_token_pair,
    needs_rehash,
    verify_password,
)
from app.db import get_db
from app.models import RefreshToken, User, UserSettings
from app.schemas import (
    AccessOut,
    AccessRedeemIn,
    AccountDeleteIn,
    AuthProvidersOut,
    ConsentIn,
    ConsentOut,
    LoginRequest,
    RegisterRequest,
    SettingsPatch,
    TokenResponse,
    UserOut,
)

router = APIRouter()
INVALID = HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid credentials")
PASSWORD_DISABLED = HTTPException(status.HTTP_403_FORBIDDEN, "password_auth_disabled")
REFRESH_COOKIE = "refresh_token"
FLOW_COOKIE = "oauth_flow"          # state·nonce·PKCE verifier를 담은 서명 쿠키(10분)
FLOW_TTL = timedelta(minutes=10)


def _set_refresh_cookie(response: Response, token: str, expires_at: datetime) -> None:
    settings = get_settings()
    response.set_cookie(
        key=REFRESH_COOKIE, value=token, httponly=True,
        # 개발 환경은 http://localhost라 secure=True면 쿠키가 아예 전송되지 않는다.
        secure=settings.environment != "development",
        samesite="lax", expires=expires_at,
        # path="/auth"로 좁히려 했으나 실제 브라우저(크로스포트 fetch, credentials:"include")에서
        # 재현 가능하게 쿠키가 전송되지 않는 문제를 확인했다 — curl로는 재현 안 되고 실제 Chrome에서만
        # 발생. httpOnly 쿠키는 어차피 path="/"로 두는 경우가 흔하다. 실측 후 범위를 넓혀 해결.
        path="/",
    )


def _issue(
    db: Session, response: Response, user: User, family_id: uuid.UUID | None, user_agent: str | None,
) -> TokenResponse:
    pair = issue_token_pair(user.id, get_settings().jwt_secret)
    db.add(RefreshToken(
        user_id=user.id,
        token_hash=pair.refresh_token_hash,
        family_id=family_id or uuid.uuid4(),
        expires_at=pair.expires_at,
        user_agent=user_agent,
    ))
    db.commit()
    _set_refresh_cookie(response, pair.refresh_token, pair.expires_at)
    return TokenResponse(access_token=pair.access_token, refresh_token=pair.refresh_token)


@router.get("/providers", response_model=AuthProvidersOut)
def providers() -> AuthProvidersOut:
    """로그인 화면이 어떤 버튼을 보여줄지 — 설정된 것만."""
    s = get_settings()
    return AuthProvidersOut(google=s.google_auth_enabled(), password=s.password_auth_enabled(),
                            registration=s.registration_open, access_codes=s.access_gate_enabled())


# 가입 남용 방어 — 코드 없는 계정은 아무 기능도 못 쓰지만, 계정 행 자체를 끝없이 만들게 두지는 않는다.
# ① 같은 주소에서 한 시간에 N개(프로세스 메모리) ② 서비스 전체 하루 N개(DB — 재시작해도 유지).
_REG_WINDOW = timedelta(hours=1)
_reg_by_ip: dict[str, list[datetime]] = {}
_reg_lock = threading.Lock()


def client_ip(request: Request) -> str:
    """접속 주소. 프록시 뒤(TRUST_PROXY_HEADERS)면 Cloudflare·Vercel이 넣어 준 헤더를 믿는다."""
    if get_settings().trust_proxy_headers:
        forwarded = request.headers.get("cf-connecting-ip") or request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        if forwarded:
            return forwarded
    return request.client.host if request.client else "unknown"


def _check_signup_limits(db: Session, ip: str, now: datetime) -> None:
    s = get_settings()
    if s.registration_per_ip_hour > 0:
        with _reg_lock:
            recent = [t for t in _reg_by_ip.get(ip, []) if now - t < _REG_WINDOW]
            _reg_by_ip[ip] = recent
            if len(recent) >= s.registration_per_ip_hour:
                raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "signup_rate_limited")
    if s.registration_daily_cap > 0:
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        today = db.scalar(select(func.count()).select_from(User).where(User.created_at >= start)) or 0
        if today >= s.registration_daily_cap:
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "signup_daily_cap")


def _record_signup(ip: str, now: datetime) -> None:
    with _reg_lock:
        _reg_by_ip.setdefault(ip, []).append(now)


@router.post("/register", response_model=TokenResponse, status_code=201)
def register(req: RegisterRequest, request: Request, response: Response, db: Session = Depends(get_db),
             user_agent: str = Header(default="")) -> TokenResponse:
    if not get_settings().password_auth_enabled():
        raise PASSWORD_DISABLED
    if not get_settings().registration_open:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "registration_closed")
    ip, now = client_ip(request), datetime.now(UTC)
    _check_signup_limits(db, ip, now)
    if db.scalar(select(User).where(User.email == req.email.lower())):
        raise HTTPException(status.HTTP_409_CONFLICT, "registration failed")
    user = User(
        email=req.email.lower(),
        password_hash=hash_password(req.password),
        display_name=req.display_name,
    )
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        # 동시 가입 경쟁: 위 존재 확인을 둘 다 통과한 경우 — 500이 아니라 409
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "registration failed") from None
    db.add(UserSettings(user_id=user.id))  # 기본 desired_retention=0.90
    if req.access_code:
        # 가입 화면에서 코드를 같이 넣었다 — 틀리면 계정도 만들지 않는다(같은 트랜잭션). 코드 없이 가입한 뒤 /auth/access/redeem도 된다
        try:
            access_agent.redeem(db, user, req.access_code, now=now)
        except access_agent.RedeemError:
            db.rollback()
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "invalid_access_code") from None
    _record_signup(ip, now)
    return _issue(db, response, user, None, user_agent)


# 로그인 실패 제한(프로세스 메모리) — 이메일 기준 15분에 8번, 주소(client_ip) 기준 15분에 40번.
# 이메일 기준만 있으면 한 주소가 이메일을 바꿔 가며 끝없이 맞춰 본다. 공개 시연 터널 뒤에서는 모든 요청이 같은 IP(127.0.0.1)로
# 보여 주소 기준이 모두에게 걸리므로 넉넉히 둔다(TRUST_PROXY_HEADERS면 실제 주소). 의 login_attempts 테이블(영구 기록)은
# 아직 — 이건 그 전의 최소 방어다(코드 리뷰 2026-10-12). 키가 끝없이 늘지 않게 _FAIL_MAX_KEYS에서 지난 기록을 버린다.
_FAIL_WINDOW = timedelta(minutes=15)
_FAIL_LIMIT = 8
_FAIL_LIMIT_IP = 40
_FAIL_MAX_KEYS = 10_000
_fails: dict[str, list[datetime]] = {}
_fails_lock = threading.Lock()
_dummy_hash: str | None = None


def _fail_keys(email: str, ip: str) -> list[tuple[str, int]]:
    # 주소가 루프백이면(터널·프록시 뒤인데 TRUST_PROXY_HEADERS가 꺼져 모두 127.0.0.1로 보일 때) 주소 기준은 뺀다 —
    # 남이 40번 틀리면 모든 사용자가 잠기는 길이 된다(커밋 전 검토 11-30). 이메일 기준은 그대로.
    keys = [(f"e:{email}", _FAIL_LIMIT)]
    if ip not in ("127.0.0.1", "::1", "localhost", "unknown", ""):
        keys.append((f"ip:{ip}", _FAIL_LIMIT_IP))
    return keys


def _too_many_fails(keys: list[tuple[str, int]], now: datetime) -> bool:
    with _fails_lock:
        blocked = False
        for key, limit in keys:
            recent = [t for t in _fails.get(key, []) if now - t < _FAIL_WINDOW]
            if recent:
                _fails[key] = recent
            else:
                _fails.pop(key, None)
            blocked = blocked or len(recent) >= limit
        return blocked


def _prune_fails(now: datetime) -> None:
    """_fails_lock 안에서 부른다. 창이 지난 키를 버리고, 그래도 꽉 찼으면 가장 오래전에 실패한 절반을 버린다."""
    for key in [k for k, ts in _fails.items() if not ts or now - ts[-1] >= _FAIL_WINDOW]:
        del _fails[key]
    if len(_fails) >= _FAIL_MAX_KEYS:
        for key in sorted(_fails, key=lambda k: _fails[k][-1])[: len(_fails) // 2]:
            del _fails[key]


def _record_fail(keys: list[tuple[str, int]], now: datetime) -> None:
    with _fails_lock:
        if len(_fails) >= _FAIL_MAX_KEYS:
            _prune_fails(now)
        for key, limit in keys:
            _fails[key] = [*_fails.get(key, []), now][-limit:]   # 상한만큼만 알면 된다


@router.post("/login", response_model=TokenResponse)
def login(req: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db),
          user_agent: str = Header(default="")) -> TokenResponse:
    global _dummy_hash
    if not get_settings().password_auth_enabled():
        raise PASSWORD_DISABLED
    email, now = req.email.lower(), datetime.now(UTC)
    keys = _fail_keys(email, client_ip(request))
    if _too_many_fails(keys, now):   # 이메일·주소 어느 쪽이든 같은 메시지 — 무엇에 걸렸는지 드러내지 않는다
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "로그인 시도가 너무 많습니다. 잠시 후 다시 시도해 주세요")
    user = db.scalar(select(User).where(User.email == email))
    # 비밀번호 없는 외부 인증 계정(password_hash NULL)은 비밀번호로 들어올 수 없다.
    # 계정이 없어도 같은 시간이 걸리게 가짜 해시로 한 번 검증한다(응답 시간으로 계정 존재를 알아내지 못하게)
    if user is None or not user.password_hash:
        _dummy_hash = _dummy_hash or hash_password(uuid.uuid4().hex)
        verify_password(req.password, _dummy_hash)
        _record_fail(keys, now)
        raise INVALID
    if not user.is_active or not verify_password(req.password, user.password_hash):
        _record_fail(keys, now)
        raise INVALID
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(req.password)  # 파라미터 상향 시 자동 업그레이드
    user.last_login_at = datetime.now(UTC)
    return _issue(db, response, user, None, user_agent)


@router.post("/refresh", response_model=TokenResponse)
def refresh(
    response: Response, db: Session = Depends(get_db),
    token: str | None = None, refresh_cookie: str | None = Cookie(default=None, alias=REFRESH_COOKIE),
    user_agent: str = Header(default=""),
) -> TokenResponse:
    """회전(rotation) + 재사용 탐지.

    이미 폐기된 토큰이 다시 제출되면 탈취로 간주하고 같은 family를 전부 폐기한다.
    이것이 refresh 토큰을 DB에 두는 이유다 — 순수 JWT로는 이 탐지가 불가능하다.

    쿠키(웹 프론트)와 쿼리 파라미터(curl/모바일) 둘 다 받는다 — 쿠키가 있으면 그걸 우선한다.
    """
    presented = refresh_cookie or token
    if not presented:
        raise INVALID
    now = datetime.now(UTC)
    # 행 잠금: 같은 토큰으로 동시에 두 번 refresh하면 둘 다 "미폐기"로 읽혀 재사용 탐지를 우회했다.
    # 잠그면 두 번째 요청은 첫 번째가 폐기한 뒤의 상태를 보고 재사용으로 판정된다.
    row = db.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(presented)).with_for_update()
    )
    if row is None or row.expires_at < now:
        raise INVALID
    if row.revoked_at is not None:
        db.query(RefreshToken).filter(
            RefreshToken.family_id == row.family_id, RefreshToken.revoked_at.is_(None)
        ).update({"revoked_at": now})
        db.commit()
        raise INVALID
    row.revoked_at = now
    user = db.get(User, row.user_id)
    if user is None or not user.is_active:
        raise INVALID
    return _issue(db, response, user, row.family_id, user_agent)


@router.post("/logout", status_code=204)
def logout(
    response: Response, db: Session = Depends(get_db),
    token: str | None = None, refresh_cookie: str | None = Cookie(default=None, alias=REFRESH_COOKIE),
) -> None:
    presented = refresh_cookie or token
    if presented:
        row = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(presented)))
        if row and row.revoked_at is None:
            row.revoked_at = datetime.now(UTC)
            db.commit()
    response.delete_cookie(REFRESH_COOKIE, path="/")  # set_cookie와 path가 같아야 실제로 지워진다


@router.delete("/me", status_code=204)
def delete_me(req: AccountDeleteIn, response: Response, db: Session = Depends(get_db), user: User = Depends(current_user)) -> None:
    """계정 직접 삭제(개인정보 보호법 제36조 — 사용자 피드백 없이). 이메일을 다시 써야 한다. 되돌릴 수 없다.
    이용 코드 게이트 밖(코드가 없는 계정도 지울 수 있어야 한다)."""
    try:
        account_agent.delete_account(db, user.id, req.confirm_email)
    except account_agent.WrongConfirm:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "이메일이 계정과 다릅니다") from None
    except account_agent.Busy:
        raise HTTPException(status.HTTP_409_CONFLICT, "처리 중인 자료가 있습니다 — 끝나거나 취소한 뒤에 지울 수 있습니다") from None
    response.delete_cookie(REFRESH_COOKIE, path="/")


def _user_out(db: Session, user: User, settings: UserSettings | None) -> UserOut:
    return UserOut(id=user.id, email=user.email, display_name=user.display_name,
                   locale=(settings.ui_locale if settings else "ko"), access=access_agent.status(db, user.id),
                   requested_plan=settings.requested_plan if settings else None,
                   is_admin=get_settings().is_admin(user.email))


@router.get("/me", response_model=UserOut)
def me(db: Session = Depends(get_db), user: User = Depends(current_user)) -> UserOut:
    return _user_out(db, user, db.get(UserSettings, user.id))


@router.patch("/settings", response_model=UserOut)
def update_settings(req: SettingsPatch, db: Session = Depends(get_db), user: User = Depends(current_user)) -> UserOut:
    """프로필 설정 — 화면 언어와 고른 요금제(결제 전 관심 표시). 설정 행이 없던 이전 계정은 여기서 만든다."""
    settings = db.get(UserSettings, user.id)
    if settings is None:
        settings = UserSettings(user_id=user.id)
        db.add(settings)
    if req.locale:
        settings.ui_locale = req.locale
    if req.requested_plan:
        settings.requested_plan = req.requested_plan
    db.commit()
    return _user_out(db, user, settings)


# --- 이용 코드 (alembic 0030) ----------------------------------------------------------------------

@router.get("/access", response_model=AccessOut)
def access_status(db: Session = Depends(get_db), user: User = Depends(current_user)) -> AccessOut:
    return access_agent.status(db, user.id)


@router.post("/access/redeem", response_model=AccessOut)
def access_redeem(req: AccessRedeemIn, db: Session = Depends(get_db), user: User = Depends(current_user)) -> AccessOut:
    """코드를 이 계정에 등록한다. 없는 코드·만료·폐기·소진은 모두 같은 400(추측에 단서를 주지 않는다)."""
    try:
        access_agent.redeem(db, user, req.code)
    except access_agent.RedeemError as exc:
        db.rollback()
        if exc.reason == "throttled":
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "access_code_throttled") from None
        if exc.reason == "already":
            return access_agent.status(db, user.id)     # 이미 넣은 코드 — 지금 상태를 그대로 알려 준다
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "invalid_access_code") from None
    db.commit()
    return access_agent.status(db, user.id)


# --- Google OIDC ------------------------------------------------------------------------

def _flow_token(flow: oidc.Flow, secret: str) -> str:
    return jwt.encode(
        {"s": flow.state, "n": flow.nonce, "v": flow.verifier, "p": flow.next_path,
         "exp": datetime.now(UTC) + FLOW_TTL, "typ": "oauth_flow"},
        secret, algorithm="HS256",
    )


def _read_flow(token: str | None, secret: str) -> oidc.Flow:
    if not token:
        raise oidc.OIDCError("missing flow cookie")
    try:
        c = jwt.decode(token, secret, algorithms=["HS256"])
    except jwt.PyJWTError as exc:
        raise oidc.OIDCError("bad flow cookie") from exc
    if c.get("typ") != "oauth_flow":
        raise oidc.OIDCError("bad flow cookie")
    return oidc.Flow(c["s"], c["n"], c["v"], oidc.safe_next(c.get("p")))


def _login_redirect(error: str) -> RedirectResponse:
    resp = RedirectResponse(f"{get_settings().frontend_url}/login?error={error}", status_code=303)
    resp.delete_cookie(FLOW_COOKIE, path="/auth/google")
    return resp


@router.get("/google/start")
def google_start(next: str = "/") -> RedirectResponse:  # 쿼리 이름이 계약(next)
    s = get_settings()
    if not s.google_auth_enabled():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "google auth not configured")
    flow = oidc.new_flow(next)
    resp = RedirectResponse(oidc.authorize_url(flow, s.google_client_id, s.google_redirect_uri), status_code=303)
    # 구글에서 돌아오는 요청은 최상위 GET 이동이라 SameSite=Lax 쿠키가 따라온다
    resp.set_cookie(
        FLOW_COOKIE, _flow_token(flow, s.jwt_secret), httponly=True, samesite="lax",
        secure=s.environment != "development", max_age=int(FLOW_TTL.total_seconds()), path="/auth/google",
    )
    return resp


def exchange_code(code: str, verifier: str) -> str:
    """인가 코드 → id_token. 테스트에서 가짜로 바꾼다(네트워크 없이)."""
    s = get_settings()
    r = httpx.post(oidc.TOKEN_URL, data={
        "code": code, "client_id": s.google_client_id, "client_secret": s.google_client_secret,
        "redirect_uri": s.google_redirect_uri, "grant_type": "authorization_code", "code_verifier": verifier,
    }, timeout=15)
    if r.status_code != 200:
        raise oidc.OIDCError(f"token endpoint {r.status_code}")
    token = r.json().get("id_token")
    if not token:
        raise oidc.OIDCError("no id_token")
    return token


def _user_for_identity(db: Session, ident: oidc.GoogleIdentity, ip: str = "unknown") -> User:
    """sub로 찾고, 없으면 같은 이메일 계정에 연결, 그것도 없으면 새로 만든다.

    이메일로 기존 계정에 **연결할 때는 그 계정의 비밀번호를 없애고 로그인 세션을 전부 끊는다** — 지금까지 가입 시
    이메일 인증을 하지 않았으므로, 남의 이메일로 비밀번호 계정을 미리 만들어 둔 사람이 연결 뒤에도 들어오는 것을 막는다.
    구글이 확인한 이메일(email_verified)만 연결에 쓴다(core/oidc.verify_id_token).
    """
    user = db.scalar(select(User).where(User.google_sub == ident.sub))
    if user is not None:
        return user
    user = db.scalar(select(User).where(User.email == ident.email))
    if user is not None:
        user.google_sub = ident.sub
        user.password_hash = None
        db.query(RefreshToken).filter(
            RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None)
        ).update({"revoked_at": datetime.now(UTC)})
        return user
    if not get_settings().registration_open:   # 공개 시연 — 처음 보는 구글 계정도 새로 만들지 않는다
        raise HTTPException(status.HTTP_403_FORBIDDEN, "registration_closed")
    try:
        _check_signup_limits(db, ip, datetime.now(UTC))
    except HTTPException:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "registration_closed") from None   # 로그인 화면의 같은 안내로
    _record_signup(ip, datetime.now(UTC))
    user = User(email=ident.email, google_sub=ident.sub, password_hash=None, display_name=ident.name)
    db.add(user)
    db.flush()
    db.add(UserSettings(user_id=user.id))
    return user


@router.get("/google/callback")
def google_callback(
    request: Request, db: Session = Depends(get_db), code: str | None = None, state: str | None = None,
    error: str | None = None, flow_cookie: str | None = Cookie(default=None, alias=FLOW_COOKIE),
    user_agent: str = Header(default=""),
) -> RedirectResponse:
    s = get_settings()
    if error or not code or not state:
        return _login_redirect("google_cancelled")
    try:
        flow = _read_flow(flow_cookie, s.jwt_secret)
        if state != flow.state:
            raise oidc.OIDCError("state mismatch")      # CSRF — 이 브라우저가 시작한 로그인이 아니다
        ident = oidc.verify_id_token(exchange_code(code, flow.verifier), client_id=s.google_client_id, nonce=flow.nonce)
    except (oidc.OIDCError, httpx.HTTPError):
        return _login_redirect("google_failed")
    try:
        user = _user_for_identity(db, ident, client_ip(request))
    except IntegrityError:
        db.rollback()
        return _login_redirect("google_failed")
    except HTTPException as exc:   # 가입이 닫혀 있으면 콜백 주소에 JSON 403 대신 로그인 화면으로(코드 리뷰 2026-10-12)
        if exc.detail == "registration_closed":
            return _login_redirect("registration_closed")
        raise
    if not user.is_active:
        return _login_redirect("google_failed")
    user.last_login_at = datetime.now(UTC)
    resp = RedirectResponse(f"{s.frontend_url}{flow.next_path}", status_code=303)
    _issue(db, resp, user, None, user_agent)       # refresh 쿠키를 심는다 — 프론트는 /auth/refresh로 access를 받는다
    resp.delete_cookie(FLOW_COOKIE, path="/auth/google")
    return resp


# --- 제3자 전송 동의 --------------------------------------------------------------------------

@router.get("/consents", response_model=list[ConsentOut])
def list_consents(db: Session = Depends(get_db), user: User = Depends(current_user)) -> list[ConsentOut]:
    """kind별 현재 상태 + 지금 받아야 하는 문구 버전(required_version)."""
    row = consent_agent.latest(db, user.id)
    s = get_settings()
    current = s.effective_consent_version()
    return [ConsentOut(
        kind=consent_agent.LLM_THIRD_PARTY, granted=bool(row and row.granted and row.version == current),
        version=row.version if row else None, required_version=current, local=s.ai_processing_local(),
        created_at=row.created_at if row else None,
    )]


@router.post("/consents", status_code=204)
def post_consent(req: ConsentIn, db: Session = Depends(get_db), user: User = Depends(current_user)) -> None:
    if req.kind != consent_agent.LLM_THIRD_PARTY:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "unknown consent kind")
    if req.granted and req.version != get_settings().effective_consent_version():
        raise HTTPException(status.HTTP_409_CONFLICT, "consent version is outdated")   # 옛 문구에 대한 동의는 받지 않는다
    consent_agent.record(db, user.id, req.kind, req.granted, req.version)
    db.commit()
