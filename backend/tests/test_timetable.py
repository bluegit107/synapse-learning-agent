"""수업 시간표 — 본인 노트북만, 같은 요일 겹치는 시간 거부, 시작 < 끝."""
import uuid

from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app


def _h(client):
    email = f"tt-{uuid.uuid4().hex[:8]}@example.com"
    tok = client.post("/auth/register", json={"email": email, "password": "correct horse battery"}).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}


def test_slots_crud_overlap_and_ownership(db, monkeypatch):
    monkeypatch.setattr(get_settings(), "password_auth", "on")
    client = TestClient(app)
    h, h2 = _h(client), _h(client)
    col = client.post("/collections", json={"name": "딥러닝"}, headers=h).json()
    other = client.post("/collections", json={"name": "남의 것"}, headers=h2).json()

    r = client.post("/timetable", json={"collection_id": col["id"], "weekday": 1, "start": "10:30", "end": "11:45"}, headers=h)
    assert r.status_code == 201 and r.json()["start"] == "10:30"
    clash = {"collection_id": col["id"], "weekday": 1, "start": "11:00", "end": "12:00"}
    assert client.post("/timetable", json=clash, headers=h).status_code == 422          # 겹침
    assert client.post("/timetable", json={**clash, "weekday": 3}, headers=h).status_code == 201   # 다른 요일은 됨
    assert client.post("/timetable", json={**clash, "start": "12:00", "end": "11:00", "weekday": 4}, headers=h).status_code == 422
    assert client.post("/timetable", json={**clash, "start": "25:00"}, headers=h).status_code == 422
    assert client.post("/timetable", json={**clash, "collection_id": other["id"], "weekday": 5}, headers=h).status_code == 404

    slots = client.get("/timetable", headers=h).json()
    assert [(s["weekday"], s["start"]) for s in slots] == [(1, "10:30"), (3, "11:00")]
    assert client.get("/timetable", headers=h2).json() == []
    assert client.delete(f"/timetable/{slots[0]['id']}", headers=h2).status_code == 404
    assert client.delete(f"/timetable/{slots[0]['id']}", headers=h).status_code == 204
    assert len(client.get("/timetable", headers=h).json()) == 1
