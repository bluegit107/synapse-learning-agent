"""할 일·마일스톤·학습 보조 API. Postgres 필요(없으면 skip). LLM·외부 호출 없음."""
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app
from app.models import AtomicDocument, Card, SourceDocument, User


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(get_settings(), "password_auth", "on")
    return TestClient(app)


def _login(client, db) -> tuple[dict, User]:
    email = f"plan-{uuid.uuid4().hex[:8]}@example.com"
    tok = client.post("/auth/register", json={"email": email, "password": "correct horse battery"}).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}, db.query(User).filter_by(email=email).one()


def test_task_crud_ordering_and_status_moves(db, client):
    h, _ = _login(client, db)
    a = client.post("/tasks", json={"title": "  세마포어 정리 ", "priority": 4, "tags": ["#운영체제", "운영체제"]}, headers=h).json()
    b = client.post("/tasks", json={"title": "과제 2", "due_date": "2026-10-10"}, headers=h).json()
    assert a["title"] == "세마포어 정리" and a["tags"] == ["운영체제"] and a["status"] == "todo"
    assert b["position"] > a["position"]                               # 새 할 일은 칸 맨 아래
    moved = client.patch(f"/tasks/{a['id']}", json={"status": "doing"}, headers=h).json()
    assert moved["status"] == "doing"
    done = client.patch(f"/tasks/{a['id']}", json={"status": "done"}, headers=h).json()
    assert done["completed_at"] is not None
    reopened = client.patch(f"/tasks/{a['id']}", json={"status": "todo", "position": b["position"] - 1}, headers=h).json()
    assert reopened["completed_at"] is None and reopened["position"] == b["position"] - 1
    cleared = client.patch(f"/tasks/{b['id']}", json={"due_date": None}, headers=h).json()
    assert cleared["due_date"] is None                                  # None을 보내면 비운다
    assert client.delete(f"/tasks/{b['id']}", headers=h).status_code == 204
    assert [t["id"] for t in client.get("/tasks", headers=h).json()] == [a["id"]]


def test_completing_recurring_task_spawns_next_once(db, client):
    h, _ = _login(client, db)
    t = client.post("/tasks", json={"title": "주간 복습", "due_date": "2026-10-02", "start_date": "2026-09-30",
                                    "recurrence": "weekly", "checklist": [{"text": "노트", "done": True}]}, headers=h).json()
    done = client.patch(f"/tasks/{t['id']}", json={"status": "done"}, headers=h).json()
    assert done["spawned_id"] and done["recurrence"] is None
    tasks = {x["id"]: x for x in client.get("/tasks", headers=h).json()}
    nxt = tasks[done["spawned_id"]]
    assert (nxt["due_date"], nxt["start_date"], nxt["status"]) == ("2026-10-09", "2026-10-07", "todo")
    assert nxt["recurrence"] == "weekly" and nxt["checklist"] == [{"text": "노트", "done": False}]
    # 되돌렸다가 다시 끝내도 두 번째 회차가 또 생기지 않는다
    client.patch(f"/tasks/{t['id']}", json={"status": "todo"}, headers=h)
    again = client.patch(f"/tasks/{t['id']}", json={"status": "done"}, headers=h).json()
    assert again["spawned_id"] is None and len(client.get("/tasks", headers=h).json()) == 2


def test_cannot_touch_or_link_other_users_data(db, client):
    h1, u1 = _login(client, db)
    h2, _ = _login(client, db)
    doc = SourceDocument(user_id=u1.id, filename="mine.md", file_type="md", content_hash=uuid.uuid4().hex,
                         storage_path="/dev/null", status="ready")
    db.add(doc)
    db.commit()
    t = client.post("/tasks", json={"title": "x", "source_id": str(doc.id)}, headers=h1).json()
    assert t["source"]["name"] == "mine.md"
    assert client.post("/tasks", json={"title": "y", "source_id": str(doc.id)}, headers=h2).status_code == 422
    assert client.patch(f"/tasks/{t['id']}", json={"title": "hack"}, headers=h2).status_code == 404
    assert client.delete(f"/tasks/{t['id']}", headers=h2).status_code == 404
    assert client.post("/milestones", json={"title": "시험", "date": "2026-10-20", "source_ids": [str(doc.id)]},
                       headers=h2).status_code == 422


def test_learning_assist_forecast_and_milestone_readiness(db, client):
    h, user = _login(client, db)
    doc = SourceDocument(user_id=user.id, filename="os.md", file_type="md", content_hash=uuid.uuid4().hex,
                         storage_path="/dev/null", status="ready")
    db.add(doc)
    db.flush()
    atom = AtomicDocument(user_id=user.id, source_id=doc.id, title="t", body_md="b", order_in_source=0)
    db.add(atom)
    db.flush()
    now = datetime.now(UTC)
    for due, last, stab, state in [(now - timedelta(days=1), None, None, "learning"),          # 새 카드, 지난 도래 → 오늘
                                   (now + timedelta(days=40), now, 30.0, "review")]:            # 익숙함
        db.add(Card(user_id=user.id, atomic_id=atom.id, card_type="recall", question="q", answer="a",
                    source_ids=[atom.id], due=due, last_review=last, stability=stab, difficulty=5.0 if last else None,
                    state=state))
    db.commit()
    exam = (datetime.now(UTC).date() + timedelta(days=5)).isoformat()   # 시간대 경계에서도 미래(4~5일 뒤)
    m = client.post("/milestones", json={"title": "중간고사", "kind": "exam", "date": exam, "source_ids": [str(doc.id)]},
                    headers=h).json()
    client.post("/tasks", json={"title": "범위 정리", "milestone_id": m["id"], "status": "done"}, headers=h)
    la = client.get("/planning/learning", params={"tz": "Asia/Seoul", "days": 7}, headers=h).json()
    assert la["due_today"] >= 1 and len(la["forecast"]) == 7
    [r] = la["milestones"]
    assert (r["total"], r["mature"], r["new"]) == (2, 1, 1) and r["per_day"] == 1
    [ms] = client.get("/milestones", headers=h).json()
    assert (ms["task_total"], ms["task_done"]) == (1, 1)
    assert client.get("/planning/learning", params={"tz": "Not/AZone"}, headers=h).status_code == 200   # 잘못된 시간대는 기본값
