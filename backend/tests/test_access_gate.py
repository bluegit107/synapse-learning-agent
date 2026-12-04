"""이용 코드 게이트(alembic 0030) — 계정은 누구나 만들지만 코드를 등록한 계정만 기능을 쓴다.

보는 것: 코드 형식(순수) · 게이트가 인증 라우터를 뺀 모든 경로에 걸려 있는가 · 등록 규칙(1회용·만료·폐기·동시 등록·
추측 제한) · 가입 상한 · 서비스 전체 하루 비용 상한.
"""
import re
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.agents import access
from app.api import auth as auth_api
from app.config import get_settings
from app.core import access_code
from app.main import app
from app.models import AccessCode, AccessGrant, LLMCall, User

# --- 코드 형식(DB 없음) ----------------------------------------------------------------------------


def test_code_format_and_normalize():
    raw = access_code.generate()
    assert raw.startswith("SYN-") and len(raw) == 18 and raw.count("-") == 3
    body = raw.replace("-", "")[3:]
    assert all(ch in access_code.ALPHABET for ch in body)
    # 소문자·공백·줄표 없음·접두어 없음 모두 같은 코드로 읽는다
    for variant in (raw.lower(), raw.replace("-", " "), body, f"  {raw}  ", body.lower()):
        assert access_code.normalize(variant) == body
    # 형식이 아니면 None — 헷갈리는 글자(0·O·1·I·L)는 알파벳에 없다
    for bad in ("", "SYN-1234", body[:-1] + "0", body + "A", "SYN-" + "O" * 12, "'; DROP TABLE users;--"):
        assert access_code.normalize(bad) is None
    assert len(access_code.digest(body)) == 64 and access_code.hint(body) == body[-4:]


def test_codes_are_unique_enough():
    assert len({access_code.generate() for _ in range(2000)}) == 2000


# --- 게이트와 등록(DB) -----------------------------------------------------------------------------


@pytest.fixture
def gate(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "password_auth", "on")
    monkeypatch.setattr(s, "access_gate", "on")
    monkeypatch.setattr(s, "registration_per_ip_hour", 0)
    monkeypatch.setattr(s, "registration_daily_cap", 0)
    access._fails.clear()
    auth_api._reg_by_ip.clear()
    return s


@pytest.fixture
def client():
    return TestClient(app, base_url="http://localhost:8000")


def _signup(client, **extra) -> tuple[str, dict]:
    email = f"a-{uuid.uuid4().hex[:10]}@example.com"
    r = client.post("/auth/register", json={"email": email, "password": "password-123", **extra})
    assert r.status_code == 201, r.text
    return email, {"Authorization": f"Bearer {r.json()['access_token']}"}


def _code(db, **kw) -> str:
    raw = access.create_codes(db, **kw)[0]
    db.commit()
    return raw


def test_every_router_except_auth_is_gated(db, client, gate):
    """새 라우터를 더하면서 dependencies=GATED를 빠뜨리면 여기서 잡힌다 — 코드 없는 계정이 기능을 부르는 길이 생기지 않게.
    라우트 객체를 훑지 않고 OpenAPI의 모든 경로를 실제로 부른다(FastAPI 0.162부터 app.routes가 포함 라우터 객체를 담아
    APIRoute만 고르던 예전 검사는 /health 두 개만 보고 늘 통과했다)."""
    open_paths = {"/health", "/health/deps"}
    _, h = _signup(client)
    checked, ungated = 0, []
    for path, ops in app.openapi()["paths"].items():
        if path.startswith("/auth/") or path in open_paths:
            continue
        url = re.sub(r"\{[^}]+\}", "00000000-0000-0000-0000-000000000000", path)
        for method in ops:
            r = client.request(method.upper(), url, headers=h)
            checked += 1
            if not (r.status_code == 403 and "access_required" in r.text):
                ungated.append((method.upper(), path, r.status_code))
    assert checked > 50, f"검사한 경로가 {checked}개뿐 — 경로 수집이 깨졌다"
    assert not ungated, f"게이트가 없는 경로: {ungated}"


def test_account_without_code_can_log_in_but_reach_nothing(db, client, gate):
    _, h = _signup(client)
    me = client.get("/auth/me", headers=h).json()
    assert me["access"] == {"required": True, "active": False, "plan": None, "expires_at": None}
    assert client.get("/auth/consents", headers=h).status_code == 200       # 인증 라우터는 열려 있다
    # 읽기·쓰기·과금 경로 모두 403 access_required — 로그인 없이 부르면 여전히 401
    for method, path in (("get", "/documents"), ("get", "/collections"), ("get", "/cards/due"), ("get", "/usage/limits"),
                         ("get", "/graph"), ("get", "/tasks"), ("post", "/assistant"), ("post", "/quizzes"),
                         ("post", "/recordings"), ("post", "/documents")):
        r = getattr(client, method)(path, headers=h)
        assert (r.status_code, r.json()["detail"]) == (403, "access_required"), (path, r.status_code, r.text)
        assert getattr(client, method)(path).status_code == 401


def test_redeem_unlocks_and_single_use_code_serves_one_account(db, client, gate):
    raw = _code(db, note="테스트", grant_days=30)
    _, h1 = _signup(client)
    r = client.post("/auth/access/redeem", json={"code": raw.lower().replace("-", " ")}, headers=h1)
    assert r.status_code == 200 and r.json()["active"] and r.json()["plan"] == "beta"
    expires = datetime.fromisoformat(r.json()["expires_at"])
    assert timedelta(days=29, hours=23) < expires - datetime.now(UTC) <= timedelta(days=30)
    assert client.get("/documents", headers=h1).status_code == 200
    assert client.get("/auth/me", headers=h1).json()["access"]["active"] is True
    # 같은 계정이 다시 넣으면 그대로(오류 아님), 다른 계정은 못 쓴다
    assert client.post("/auth/access/redeem", json={"code": raw}, headers=h1).json()["active"] is True
    _, h2 = _signup(client)
    r = client.post("/auth/access/redeem", json={"code": raw}, headers=h2)
    assert (r.status_code, r.json()["detail"]) == (400, "invalid_access_code")
    assert client.get("/documents", headers=h2).status_code == 403
    assert db.query(AccessCode).one().used_count == 1 and db.query(AccessGrant).count() == 1


def test_multi_use_code_stops_at_max_uses(db, client, gate):
    raw = _code(db, max_uses=2)
    results = []
    for _ in range(3):
        _, h = _signup(client)
        results.append(client.post("/auth/access/redeem", json={"code": raw}, headers=h).status_code)
    assert results == [200, 200, 400]


def test_expired_revoked_and_unknown_codes_look_the_same(db, client, gate):
    expired = _code(db, valid_days=1)
    db.query(AccessCode).update({"expires_at": datetime.now(UTC) - timedelta(minutes=1)})
    db.commit()
    revoked = _code(db)
    assert access.revoke_code(db, access_code.hint(access_code.normalize(revoked))) == 1
    db.commit()
    _, h = _signup(client)
    for code in (expired, revoked, access_code.generate(), "not-a-code"):
        r = client.post("/auth/access/redeem", json={"code": code}, headers=h)
        assert (r.status_code, r.json()["detail"]) == (400, "invalid_access_code")
    assert client.get("/auth/access", headers=h).json()["active"] is False


def test_guessing_is_throttled_per_account(db, client, gate):
    good = _code(db)
    _, h = _signup(client)
    for _ in range(access._FAIL_LIMIT):
        assert client.post("/auth/access/redeem", json={"code": access_code.generate()}, headers=h).status_code == 400
    # 한도에 닿으면 맞는 코드도 잠시 받지 않는다 — 다른 계정은 영향 없다
    r = client.post("/auth/access/redeem", json={"code": good}, headers=h)
    assert (r.status_code, r.json()["detail"]) == (429, "access_code_throttled")
    _, h2 = _signup(client)
    assert client.post("/auth/access/redeem", json={"code": good}, headers=h2).status_code == 200


def test_grant_expiry_and_revocation_lock_the_account_again(db, client, gate):
    raw = _code(db, grant_days=1)
    email, h = _signup(client)
    assert client.post("/auth/access/redeem", json={"code": raw}, headers=h).status_code == 200
    db.query(AccessGrant).update({"expires_at": datetime.now(UTC) - timedelta(seconds=1)})
    db.commit()
    assert client.get("/documents", headers=h).status_code == 403
    assert client.get("/auth/me", headers=h).json()["access"]["active"] is False
    # 개발자가 직접 준 권한 → 다시 열림 → 끊으면 다시 잠김(계정·데이터는 그대로)
    access.grant_user(db, email)
    db.commit()
    assert client.get("/documents", headers=h).status_code == 200
    assert access.revoke_user(db, email) == 2   # 만료된 코드 권한 + 관리자 권한
    db.commit()
    assert client.get("/documents", headers=h).status_code == 403
    assert db.query(User).filter_by(email=email).count() == 1


def test_revoking_a_code_with_grants_cuts_everyone_who_used_it(db, client, gate):
    raw = _code(db, max_uses=3)
    headers = []
    for _ in range(2):
        _, h = _signup(client)
        assert client.post("/auth/access/redeem", json={"code": raw}, headers=h).status_code == 200
        headers.append(h)
    code_id = str(db.query(AccessCode).one().id)
    assert access.revoke_code(db, code_id, with_grants=True) == 1
    db.commit()
    assert [client.get("/documents", headers=h).status_code for h in headers] == [403, 403]


def test_register_with_code_is_atomic(db, client, gate):
    raw = _code(db)
    _, h = _signup(client, access_code=raw)
    assert client.get("/auth/me", headers=h).json()["access"]["active"] is True
    # 틀린 코드를 넣고 가입하면 계정도 만들지 않는다(같은 이메일로 다시 가입할 수 있다)
    email = f"b-{uuid.uuid4().hex[:10]}@example.com"
    r = client.post("/auth/register", json={"email": email, "password": "password-123", "access_code": raw})
    assert (r.status_code, r.json()["detail"]) == (400, "invalid_access_code")
    assert db.query(User).filter_by(email=email).count() == 0
    assert client.post("/auth/register", json={"email": email, "password": "password-123"}).status_code == 201


def test_gate_off_in_development_by_default(db, client, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "password_auth", "on")
    assert s.access_gate == "auto" and s.environment == "development" and not s.access_gate_enabled()
    _, h = _signup(client)
    assert client.get("/documents", headers=h).status_code == 200
    assert client.get("/auth/me", headers=h).json()["access"] == {"required": False, "active": True, "plan": None, "expires_at": None}
    monkeypatch.setattr(s, "environment", "production")
    assert s.access_gate_enabled() and client.get("/auth/providers").json()["access_codes"] is True


def test_requested_plan_roundtrip(db, client, gate):
    _, h = _signup(client)
    assert client.get("/auth/me", headers=h).json()["requested_plan"] is None
    assert client.patch("/auth/settings", json={"requested_plan": "plus"}, headers=h).json()["requested_plan"] == "plus"
    assert client.patch("/auth/settings", json={"requested_plan": "enterprise"}, headers=h).status_code == 422
    assert client.get("/auth/me", headers=h).json()["requested_plan"] == "plus"


# --- 가입 상한 --------------------------------------------------------------------------------------


def test_signup_is_limited_per_ip_and_per_day(db, client, gate, monkeypatch):
    monkeypatch.setattr(gate, "registration_per_ip_hour", 2)
    monkeypatch.setattr(gate, "trust_proxy_headers", True)

    def register(ip):
        return client.post("/auth/register", headers={"CF-Connecting-IP": ip},
                           json={"email": f"c-{uuid.uuid4().hex[:10]}@example.com", "password": "password-123"})

    assert [register("203.0.113.7").status_code for _ in range(3)] == [201, 201, 429]
    assert register("203.0.113.8").status_code == 201                    # 다른 주소는 된다
    monkeypatch.setattr(gate, "registration_daily_cap", 3)               # 오늘 이미 3개
    r = register("203.0.113.9")
    assert (r.status_code, r.json()["detail"]) == (429, "signup_daily_cap")


def test_proxy_headers_are_ignored_unless_trusted(db, client, gate, monkeypatch):
    monkeypatch.setattr(gate, "registration_per_ip_hour", 1)
    # 믿지 않는 환경에서는 헤더를 바꿔도 같은 접속 주소로 센다 — 헤더를 꾸며 제한을 피하지 못한다
    codes = [client.post("/auth/register", headers={"CF-Connecting-IP": f"198.51.100.{i}"},
                         json={"email": f"d-{uuid.uuid4().hex[:10]}@example.com", "password": "password-123"}).status_code
             for i in range(2)]
    assert codes == [201, 429]


# --- 서비스 전체 하루 비용 상한 ---------------------------------------------------------------------


def test_service_daily_budget_blocks_paid_paths_only(db, client, gate, monkeypatch):
    raw = _code(db)
    email, h = _signup(client, access_code=raw)
    version = gate.effective_consent_version()
    assert client.post("/auth/consents", json={"kind": "llm_third_party", "granted": True, "version": version}, headers=h).status_code == 204
    user = db.query(User).filter_by(email=email).one()
    db.add(LLMCall(user_id=user.id, agent="qa", purpose="assistant_step", model="m", cost_usd=Decimal("0.60"), ok=True))
    db.commit()
    monkeypatch.setattr(gate, "global_daily_usd", 0.5)
    r = client.post("/quizzes", json={"collection_id": str(uuid.uuid4()), "n": 5}, headers=h)
    assert r.status_code == 429 and r.json()["detail"]["code"] == "service_budget"
    assert client.get("/documents", headers=h).status_code == 200          # 열람은 된다
    monkeypatch.setattr(gate, "global_daily_usd", 5.0)
    assert client.post("/quizzes", json={"collection_id": str(uuid.uuid4()), "n": 5}, headers=h).status_code != 429


def test_health_deps_is_closed_outside_development(monkeypatch):
    """운영에서는 키 설정 여부를 바깥에 보이지 않는다(11-25) — /health는 그대로."""
    client = TestClient(app)
    s = get_settings()
    monkeypatch.setattr(s, "environment", "production")
    assert client.get("/health/deps").status_code == 404
    assert client.get("/health").status_code == 200
    monkeypatch.setattr(s, "environment", "development")
    assert client.get("/health/deps").status_code == 200
