"""비용 계량(0.6) — 호출 행의 비용 계산과 사용자별 집계(GET /usage)."""
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.agents._shared import llm_call_row
from app.config import get_settings
from app.main import app
from app.models import LLMCall, SourceDocument, User


def test_cost_uses_price_table_and_skips_unknown_tokens(monkeypatch):
    monkeypatch.setattr(get_settings(), "llm_prices_json", "")
    row = llm_call_row(user_id=None, agent="qa", purpose="answer", model="anthropic/claude-sonnet-4.5",
                       prompt_tokens=1_000_000, completion_tokens=100_000)
    assert row.cost_usd == pytest.approx(3.0 + 1.5)            # $3/M 입력 + $15/M 출력
    failed = llm_call_row(user_id=None, agent="qa", purpose="answer", model="anthropic/claude-sonnet-4.5", ok=False)
    assert failed.cost_usd is None                              # 토큰을 모르면 0원이 아니라 '모름'


def test_local_role_is_free(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "llm_base_url_bulk", "http://h:11434/v1")
    monkeypatch.setattr(s, "llm_model_bulk", "qwen3.5:9b")
    row = llm_call_row(user_id=None, agent="ingestion", purpose="decompose", model="qwen3.5:9b",
                       prompt_tokens=5000, completion_tokens=5000)
    assert row.cost_usd == 0


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(get_settings(), "password_auth", "on")
    return TestClient(app)


def _login(client, db) -> tuple[dict, User]:
    email = f"usage-{uuid.uuid4().hex[:8]}@example.com"
    tok = client.post("/auth/register", json={"email": email, "password": "correct horse battery"}).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}, db.query(User).filter_by(email=email).one()


def test_usage_summary_aggregates_only_my_recent_calls(db, client):
    h, me = _login(client, db)
    _, other = _login(client, db)
    src = SourceDocument(user_id=me.id, filename="os-ch2.pdf", file_type="pdf", content_hash=uuid.uuid4().hex,
                         storage_path="/nonexistent", status="ready")
    db.add(src)
    db.flush()
    run = uuid.uuid4()
    now = datetime.now(UTC)

    def call(user, purpose, cost, **kw):
        db.add(LLMCall(user_id=user.id, agent="t", purpose=purpose, model="m", ok=True, prompt_tokens=10,
                       completion_tokens=5, cost_usd=Decimal(str(cost)) if cost is not None else None, **kw))

    call(me, "decompose", 0.25, source_id=src.id)
    call(me, "decompose", 0.25, source_id=src.id)
    call(me, "assistant_compose", 0.03, run_id=run)
    call(me, "assistant_step", 0.01, run_id=run)
    call(me, "rerank", None)                                            # 비용 모름
    call(me, "decompose", 9.0, created_at=now - timedelta(days=40))     # 기간 밖
    call(other, "decompose", 5.0)                                       # 남의 호출
    db.commit()

    out = client.get("/usage?days=30", headers=h).json()
    assert out["calls"] == 5 and out["unpriced_calls"] == 1
    assert out["cost_usd"] == pytest.approx(0.54)
    assert out["assistant_runs"] == 1
    purposes = {b["key"]: b for b in out["by_purpose"]}
    assert purposes["decompose"]["calls"] == 2 and purposes["decompose"]["cost_usd"] == pytest.approx(0.5)
    assert out["by_purpose"][0]["key"] == "decompose"                   # 비용 큰 순
    assert out["by_source"] == [{"source_id": str(src.id), "filename": "os-ch2.pdf", "calls": 2, "cost_usd": 0.5}]
    assert sum(d["calls"] for d in out["by_day"]) == 5
    assert client.get("/usage?days=0", headers=h).status_code == 422
