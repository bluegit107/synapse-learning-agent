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


def test_course_saves_atomically_creates_notebook_and_links_schedule(db, monkeypatch):
    """에브리타임식 수업(0039) — 노트북 새로 만들기·여러 칸 통째로 바꾸기·겹치면 아무것도 안 바뀜, 일정·할 일의 과목 연결."""
    monkeypatch.setattr(get_settings(), "password_auth", "on")
    client = TestClient(app)
    h, h2 = _h(client), _h(client)
    other = client.post("/collections", json={"name": "남의 것"}, headers=h2).json()

    os_course = {"name": "운영체제", "professor": "김교수",
                 "times": [{"weekday": 0, "start": "09:00", "end": "10:15", "location": "공학관 301"},
                           {"weekday": 2, "start": "09:00", "end": "10:15", "location": "공학관 301"}]}
    r = client.put("/timetable/courses", json=os_course, headers=h)
    assert r.status_code == 200 and len(r.json()) == 2 and r.json()[0]["professor"] == "김교수"
    nb = r.json()[0]["collection_id"]
    assert [c["name"] for c in client.get("/collections", headers=h).json()] == ["운영체제"]   # 노트북이 생겼다

    # 고치기 = 통째로 바꾸기(수요일 칸을 목요일로)
    moved = {"collection_id": nb, "professor": "김교수",
             "times": [{"weekday": 0, "start": "09:00", "end": "10:15"}, {"weekday": 3, "start": "13:00", "end": "14:15"}]}
    assert [s["weekday"] for s in client.put("/timetable/courses", json=moved, headers=h).json()] == [0, 3]

    # 다른 수업과 겹치면 422이고 노트북도 안 생긴다
    n_before = len(client.get("/collections", headers=h).json())
    clash = {"name": "알고리즘", "times": [{"weekday": 0, "start": "10:00", "end": "11:00"}]}
    assert client.put("/timetable/courses", json=clash, headers=h).status_code == 422
    assert len(client.get("/collections", headers=h).json()) == n_before
    self_clash = {"name": "알고리즘", "times": [{"weekday": 4, "start": "10:00", "end": "11:00"},
                                                {"weekday": 4, "start": "10:30", "end": "11:30"}]}
    assert client.put("/timetable/courses", json=self_clash, headers=h).status_code == 422
    assert client.put("/timetable/courses", json={**moved, "collection_id": other["id"]}, headers=h).status_code == 404

    # 시험·과제·스터디를 과목에 건다 — 마일스톤에 거는 할 일은 과목을 따른다
    ms = client.post("/milestones", json={"title": "중간고사", "kind": "exam", "date": "2026-12-10", "collection_id": nb},
                     headers=h).json()
    assert ms["collection_id"] == nb
    study = client.post("/milestones", json={"title": "스터디", "kind": "event", "date": "2026-12-03", "start_time": "19:00"},
                        headers=h).json()
    assert study["start_time"] == "19:00" and study["collection_id"] is None
    task = client.post("/tasks", json={"title": "3장 복습", "milestone_id": ms["id"]}, headers=h).json()
    assert task["collection_id"] == nb
    assert client.post("/milestones", json={"title": "x", "date": "2026-12-01", "collection_id": other["id"]},
                       headers=h).status_code in (404, 422)
    assert client.post("/tasks", json={"title": "x", "collection_id": other["id"]}, headers=h).status_code in (404, 422)

    # 시간표에서 빼도 노트북·일정은 남는다
    assert client.delete(f"/timetable/courses/{nb}", headers=h).status_code == 204
    assert client.get("/timetable", headers=h).json() == []
    assert any(c["id"] == nb for c in client.get("/collections", headers=h).json())
