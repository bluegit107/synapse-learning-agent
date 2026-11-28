"""관리 화면(-8) — ADMIN_EMAILS만(나머지는 404), 읽기 전용, 이메일은 가린다."""
import uuid
from decimal import Decimal

from fastapi.testclient import TestClient

from app.agents.admin import mask_email
from app.config import get_settings
from app.main import app
from app.models import LLMCall, User


def _reg(client, email):
    tok = client.post("/auth/register", json={"email": email, "password": "correct horse battery"}).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}


def test_mask_email():
    assert mask_email("student@example.com") == "st*****@example.com"
    assert mask_email("ab@x.kr") == "ab*@x.kr"


def test_admin_only_and_masked(db, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "password_auth", "on")
    boss, other = f"boss-{uuid.uuid4().hex[:6]}@example.com", f"user-{uuid.uuid4().hex[:6]}@example.com"
    monkeypatch.setattr(s, "admin_emails", f" {boss.upper()} , someone@else.com")
    client = TestClient(app)
    hb, ho = _reg(client, boss), _reg(client, other)
    u = db.query(User).filter_by(email=other).one()
    db.add_all([
        LLMCall(user_id=u.id, agent="quizzes", purpose="quiz", model="m", ok=True, attempts=1, cost_usd=Decimal("0.0100")),
        LLMCall(user_id=u.id, agent="studio", purpose="studio_guide", model="m", ok=False, attempts=2, error="timeout " * 40),
    ])
    db.commit()

    assert client.get("/admin/overview", headers=ho).status_code == 404       # 개발자가 아니면 있는지도 모르게
    assert client.get("/auth/me", headers=ho).json()["is_admin"] is False
    assert client.get("/auth/me", headers=hb).json()["is_admin"] is True
    r = client.get("/admin/overview", headers=hb)
    assert r.status_code == 200
    o = r.json()
    assert o["users"]["total"] >= 2 and o["cost_today"] >= 0.01 and len(o["days"]) == 14
    assert {"key": "quizzes", "usd": 0.01, "calls": 1} in o["by_agent_today"]
    assert o["llm_failed_24h"] >= 1 and len(o["recent_failures"][0]["error"]) <= 160
    assert other not in r.text and mask_email(other) in r.text                # 이메일은 가린다
