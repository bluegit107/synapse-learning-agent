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


@pytest.mark.db
def test_judge_questions_switch_to_light_model_after_cap_in_window(db, client, monkeypatch):
    """질문은 5시간 창마다 판단 모델 답 n번, 그 뒤 가벼운 모델. 판단 모델로 답한 실행만 센다(로비·가벼운 모델 제외)."""
    from app.agents import usage
    s = get_settings()
    monkeypatch.setattr(s, "usage_judge_questions", 2)
    _h, me = _login(client, db)
    now = datetime.now(UTC)

    def compose(model, at):
        db.add(LLMCall(user_id=me.id, agent="t", purpose="assistant_compose", model=model, ok=True, run_id=uuid.uuid4(),
                       cost_usd=Decimal("0.01"), created_at=at))

    compose(s.llm_model_judge, now - timedelta(hours=7))      # 지난 창 — 세지 않는다
    compose(s.llm_model_judge, now - timedelta(hours=1))
    compose(s.llm_model_bulk, now - timedelta(minutes=50))    # 가벼운 모델로 답한 질문 — 세지 않는다
    db.commit()
    assert usage.judge_questions(db, me.id)[0] == 1 and usage.question_model(db, me.id)[0] is False
    compose(s.llm_model_judge, now - timedelta(minutes=10))
    db.commit()
    light, reset = usage.question_model(db, me.id)
    assert light and reset is not None and reset > now
    lim = usage.limits(db, me.id)
    assert lim.judge_questions_used == 2 and lim.judge_questions_cap == 2
    monkeypatch.setattr(s, "usage_limits", False)
    assert usage.question_model(db, me.id)[0] is False


@pytest.mark.db
def test_assistant_is_blocked_at_limit_and_passes_light_flag(db, client, monkeypatch):
    from app.agents import assistant
    from app.schemas import AssistantResponse
    from tests.test_collections_api import _consent
    s = get_settings()
    monkeypatch.setattr(s, "usage_judge_questions", 1)
    seen = {}

    def fake_run(question, user_id, **kw):
        seen.update(kw)
        return AssistantResponse(answer="a", grounded=False, light_model=kw.get("light", False))

    monkeypatch.setattr(assistant, "run", fake_run)
    h, me = _login(client, db)
    _consent(client, h)
    assert client.post("/assistant", json={"question": "q"}, headers=h).json()["light_model"] is False
    db.add(LLMCall(user_id=me.id, agent="t", purpose="assistant_compose", model=s.llm_model_judge, ok=True, run_id=uuid.uuid4(),
                   cost_usd=Decimal("0.01")))
    db.commit()
    assert client.post("/assistant", json={"question": "q"}, headers=h).json()["light_model"] is True
    assert seen["light"] and seen["light_resets_at"] is not None
    db.add(LLMCall(user_id=me.id, agent="x", purpose="x", model="m", ok=True, cost_usd=s.usage_window_usd))
    db.commit()
    for path in ("/assistant", "/assistant/stream"):
        r = client.post(path, json={"question": "q"}, headers=h)
        assert r.status_code == 429 and r.json()["detail"]["code"] == "usage_limit"
