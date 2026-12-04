"""인증 API 통합 테스트 — Google 콜백(계정 생성·연결), 비밀번호 로그인 게이트, 제3자 전송 동의.

실제 Postgres가 있어야 돈다(없으면 skip). 구글 토큰 엔드포인트는 부르지 않는다 — exchange_code를 가짜로 바꾼다.
"""
import uuid
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from app.agents import assistant as assistant_agent
from app.api import auth as auth_api
from app.config import get_settings
from app.core.security import hash_password
from app.main import app
from app.models import RefreshToken, User
from tests.test_oidc import CID, _token


@pytest.fixture
def settings(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "google_client_id", CID)
    monkeypatch.setattr(s, "google_client_secret", "secret")
    monkeypatch.setattr(s, "frontend_url", "http://front.test")
    monkeypatch.setattr(s, "password_auth", "on")
    return s


@pytest.fixture
def client():
    return TestClient(app, base_url="http://localhost:8000")   # lifespan(재개 큐)은 돌리지 않는다


def _google_login(client, monkeypatch, *, email, sub, next_path="/graph", state_override=None, **claims):
    r = client.get("/auth/google/start", params={"next": next_path}, follow_redirects=False)
    assert r.status_code == 303
    q = parse_qs(urlparse(r.headers["location"]).query)
    monkeypatch.setattr(auth_api, "exchange_code",
                        lambda code, verifier: _token(sub=sub, email=email, nonce=q["nonce"][0], exp=4_000_000_000, **claims))
    return client.get("/auth/google/callback", params={"code": "c", "state": state_override or q["state"][0]},
                      follow_redirects=False)


def test_providers_reflect_settings(client, settings, monkeypatch):
    assert client.get("/auth/providers").json() == {"google": True, "password": True, "registration": True, "access_codes": False}
    monkeypatch.setattr(settings, "password_auth", "auto")
    monkeypatch.setattr(settings, "environment", "production")
    # 개발 환경 밖에서는 이용 코드 게이트가 켜진다(alembic 0030)
    assert client.get("/auth/providers").json() == {"google": True, "password": False, "registration": True, "access_codes": True}


def test_google_creates_user_and_redirects_with_refresh_cookie(db, client, settings, monkeypatch):
    email = f"g-{uuid.uuid4().hex[:8]}@example.com"
    r = _google_login(client, monkeypatch, email=email, sub=f"sub-{email}", next_path="/graph?node=1")
    assert r.status_code == 303 and r.headers["location"] == "http://front.test/graph?node=1"
    assert "refresh_token=" in r.headers.get("set-cookie", "")
    user = db.query(User).filter_by(email=email).one()
    assert user.google_sub == f"sub-{email}" and user.password_hash is None
    # 같은 계정으로 다시 로그인하면 새 계정을 만들지 않는다
    assert _google_login(client, monkeypatch, email=email, sub=f"sub-{email}").status_code == 303
    assert db.query(User).filter_by(email=email).count() == 1


def test_google_links_existing_email_and_kills_password_and_sessions(db, client, settings, monkeypatch):
    email = f"link-{uuid.uuid4().hex[:8]}@example.com"
    client.post("/auth/register", json={"email": email, "password": "correct horse battery"})
    assert _google_login(client, monkeypatch, email=email, sub="sub-link").status_code == 303
    db.expire_all()
    user = db.query(User).filter_by(email=email).one()
    assert user.google_sub == "sub-link" and user.password_hash is None
    # 가입 때 만든 refresh 세션은 끊겼다(콜백이 새로 준 것 하나만 살아 있다)
    assert db.query(RefreshToken).filter_by(user_id=user.id, revoked_at=None).count() == 1
    # 비밀번호로는 더 이상 못 들어온다
    assert client.post("/auth/login", json={"email": email, "password": "correct horse battery"}).status_code == 401


def test_google_rejects_bad_state_and_unverified_email(db, client, settings, monkeypatch):
    email = f"bad-{uuid.uuid4().hex[:8]}@example.com"
    r = _google_login(client, monkeypatch, email=email, sub="s1", state_override="forged")
    assert r.headers["location"] == "http://front.test/login?error=google_failed"
    r = _google_login(client, monkeypatch, email=email, sub="s1", email_verified=False)
    assert r.headers["location"] == "http://front.test/login?error=google_failed"
    assert db.query(User).filter_by(email=email).count() == 0


def test_google_callback_without_flow_cookie_fails(client, settings):
    r = client.get("/auth/google/callback", params={"code": "c", "state": "s"}, follow_redirects=False)
    assert r.headers["location"].endswith("/login?error=google_failed")


def test_password_auth_disabled_in_production(client, settings, monkeypatch):
    monkeypatch.setattr(settings, "password_auth", "auto")
    monkeypatch.setattr(settings, "environment", "production")
    assert client.post("/auth/login", json={"email": "a@example.com", "password": "whatever123"}).status_code == 403
    assert client.post("/auth/register", json={"email": "a@example.com", "password": "whatever123"}).status_code == 403


def test_consent_gate(db, client, settings, monkeypatch):
    # 게이트만 본다 — 질의 자체는 부르지 않는다(임베딩·LLM 호출 비용 0)
    from app.schemas import AssistantResponse

    monkeypatch.setattr(assistant_agent, "run", lambda *a, **k: AssistantResponse(answer="가짜", grounded=False))
    email = f"consent-{uuid.uuid4().hex[:8]}@example.com"
    tok = client.post("/auth/register", json={"email": email, "password": "correct horse battery"}).json()["access_token"]
    h = {"Authorization": f"Bearer {tok}"}
    assert client.post("/assistant", json={"question": "x"}, headers=h).json()["detail"] == "consent_required"
    [c] = client.get("/auth/consents", headers=h).json()
    assert c["granted"] is False and c["required_version"] == settings.consent_version
    # 옛 문구 버전에 대한 동의는 거절
    assert client.post("/auth/consents", json={"kind": "llm_third_party", "granted": True, "version": "old"},
                       headers=h).status_code == 409
    assert client.post("/auth/consents", json={"kind": "llm_third_party", "granted": True,
                                               "version": settings.consent_version}, headers=h).status_code == 204
    assert client.get("/auth/consents", headers=h).json()[0]["granted"] is True
    assert client.post("/assistant", json={"question": "x"}, headers=h).status_code == 200   # 게이트 통과 → 가짜 질의
    # 철회하면 다시 막힌다(append-only — 최신 행이 이긴다)
    client.post("/auth/consents", json={"kind": "llm_third_party", "granted": False,
                                        "version": settings.consent_version}, headers=h)
    assert client.post("/assistant", json={"question": "x"}, headers=h).status_code == 403


def test_consent_after_clock_skew_still_wins(db, client, settings):
    """시계가 한때 앞서 있어 '미래' 시각의 철회 행이 있어도, 새 동의가 현재 상태가 된다(2026-10-15 노트북 시계 9시간 오차)."""
    from datetime import UTC, datetime, timedelta

    from app.models import Consent
    email = f"skew-{uuid.uuid4().hex[:8]}@example.com"
    tok = client.post("/auth/register", json={"email": email, "password": "correct horse battery"}).json()["access_token"]
    h = {"Authorization": f"Bearer {tok}"}
    uid = db.query(User).filter(User.email == email).one().id
    db.add(Consent(user_id=uid, kind="llm_third_party", granted=False, version=settings.consent_version,
                   created_at=datetime.now(UTC) + timedelta(hours=9)))
    db.commit()
    assert client.post("/auth/consents", json={"kind": "llm_third_party", "granted": True,
                                               "version": settings.consent_version}, headers=h).status_code == 204
    assert client.get("/auth/consents", headers=h).json()[0]["granted"] is True


def test_pipeline_holds_document_without_consent(db, monkeypatch):
    """API 게이트 뒤에 동의를 철회했거나 재기동 재개일 때 — 심층 처리(외부 전송) 전에 확인 대기로 되돌린다."""
    from app.agents import pipeline
    from app.models import SourceDocument
    email = f"hold-{uuid.uuid4().hex[:8]}@example.com"
    user = User(email=email, password_hash=hash_password("x" * 12))
    db.add(user)
    db.flush()
    doc = SourceDocument(user_id=user.id, filename="x.md", file_type="md", content_hash=uuid.uuid4().hex,
                         storage_path="/dev/null", status="indexing")
    db.add(doc)
    db.commit()
    called = []
    monkeypatch.setattr(pipeline, "run_document", called.append)
    pipeline._continue_logged(doc.id)
    db.refresh(doc)
    assert called == [] and doc.status == "awaiting_confirmation"


def test_ui_locale_setting_roundtrip(db, client, settings):
    """화면 언어: 기본 ko, 프로필에서 en으로 바꾸면 /auth/me가 기억한다. 지원하지 않는 값은 422."""
    email = f"loc-{uuid.uuid4().hex[:8]}@example.com"
    tok = client.post("/auth/register", json={"email": email, "password": "correct horse battery"}).json()["access_token"]
    h = {"Authorization": f"Bearer {tok}"}
    assert client.get("/auth/me", headers=h).json()["locale"] == "ko"
    assert client.patch("/auth/settings", json={"locale": "en"}, headers=h).json()["locale"] == "en"
    assert client.get("/auth/me", headers=h).json()["locale"] == "en"
    assert client.patch("/auth/settings", json={"locale": "ja"}, headers=h).status_code == 422


def test_registration_closed_blocks_new_accounts_but_not_login(db, monkeypatch):
    """공개 시연: 회원가입을 닫으면 새 계정은 403, 이미 있는 계정은 로그인된다. 화면은 가입 링크를 숨긴다."""
    s = get_settings()
    monkeypatch.setattr(s, "password_auth", "on")
    client = TestClient(app)
    email = f"closed-{uuid.uuid4().hex[:8]}@example.com"
    assert client.post("/auth/register", json={"email": email, "password": "correct horse battery"}).status_code == 201
    monkeypatch.setattr(s, "registration_open", False)
    other = f"closed-{uuid.uuid4().hex[:8]}@example.com"
    r = client.post("/auth/register", json={"email": other, "password": "correct horse battery"})
    assert r.status_code == 403 and r.json()["detail"] == "registration_closed"
    assert client.post("/auth/login", json={"email": email, "password": "correct horse battery"}).status_code == 200
    assert client.get("/auth/providers").json()["registration"] is False


def test_login_failures_are_rate_limited_per_email(db, monkeypatch):
    """공개 시연 터널 뒤에서는 IP가 모두 같아 이메일 기준으로 센다 — 15분에 8번 실패하면 맞는 비밀번호도 429(코드 리뷰 2026-10-12)."""
    s = get_settings()
    monkeypatch.setattr(s, "password_auth", "on")
    monkeypatch.setattr(auth_api, "_fails", {})
    client = TestClient(app)
    email = f"limit-{uuid.uuid4().hex[:8]}@example.com"
    assert client.post("/auth/register", json={"email": email, "password": "correct horse battery"}).status_code == 201
    for _ in range(auth_api._FAIL_LIMIT):
        assert client.post("/auth/login", json={"email": email, "password": "wrong password!"}).status_code == 401
    assert client.post("/auth/login", json={"email": email, "password": "correct horse battery"}).status_code == 429
    ghost = f"ghost-{uuid.uuid4().hex[:8]}@example.com"            # 없는 계정도 같은 401(존재 여부를 드러내지 않음)
    assert client.post("/auth/login", json={"email": ghost, "password": "whatever"}).status_code == 401


def test_login_failures_are_rate_limited_per_ip(db, monkeypatch):
    """한 주소가 이메일을 바꿔 가며 맞춰 보는 것 — 주소 기준 상한에 닿으면 다른 이메일도 429, 메시지는 이메일 상한과 같다."""
    s = get_settings()
    monkeypatch.setattr(s, "password_auth", "on")
    monkeypatch.setattr(auth_api, "_fails", {})
    monkeypatch.setattr(auth_api, "_FAIL_LIMIT_IP", 3)
    client = TestClient(app)
    email = f"iplimit-{uuid.uuid4().hex[:8]}@example.com"
    assert client.post("/auth/register", json={"email": email, "password": "correct horse battery"}).status_code == 201
    for i in range(3):
        assert client.post("/auth/login", json={"email": f"spray{i}-{email}", "password": "wrong password!"}).status_code == 401
    r = client.post("/auth/login", json={"email": email, "password": "correct horse battery"})
    assert r.status_code == 429
    # 이메일 상한으로 막힌 응답과 똑같다(무엇에 걸렸는지 드러내지 않음)
    monkeypatch.setattr(auth_api, "_fails", {})
    monkeypatch.setattr(auth_api, "_FAIL_LIMIT_IP", 40)
    for _ in range(auth_api._FAIL_LIMIT):
        client.post("/auth/login", json={"email": email, "password": "wrong password!"})
    by_email = client.post("/auth/login", json={"email": email, "password": "correct horse battery"})
    assert by_email.status_code == 429 and by_email.json() == r.json()


def test_loopback_address_has_no_ip_limit():
    """프록시 헤더를 믿지 않는 터널 뒤에서는 모두 127.0.0.1 — 주소 기준을 걸면 남이 전원을 잠근다. 이메일 기준만."""
    assert [k for k, _ in auth_api._fail_keys("a@x.com", "127.0.0.1")] == ["e:a@x.com"]
    assert [k for k, _ in auth_api._fail_keys("a@x.com", "203.0.113.7")] == ["e:a@x.com", "ip:203.0.113.7"]


def test_login_fail_memory_is_bounded(monkeypatch):
    """실패 기록이 끝없이 늘지 않는다 — 꽉 차면 창이 지난 키를 버리고, 그래도 꽉 차면 오래된 절반을 버린다."""
    from datetime import timedelta

    now = auth_api.datetime.now(auth_api.UTC)
    old = now - timedelta(hours=1)
    monkeypatch.setattr(auth_api, "_FAIL_MAX_KEYS", 4)
    monkeypatch.setattr(auth_api, "_fails", {f"e:old{i}": [old] for i in range(4)})
    auth_api._record_fail([("e:new", 8)], now)
    assert set(auth_api._fails) == {"e:new"}
    monkeypatch.setattr(auth_api, "_fails", {f"e:live{i}": [now - timedelta(minutes=10 - i)] for i in range(4)})
    auth_api._record_fail([("e:new", 8)], now)
    assert set(auth_api._fails) == {"e:live2", "e:live3", "e:new"}
    for _ in range(20):
        auth_api._record_fail([("e:new", 8)], now)
    assert len(auth_api._fails["e:new"]) == 8
