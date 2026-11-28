"""시험 학습 계획(P0-2) — 단원을 시험 전날까지 고르게, 마지막 날은 총복습, 순서는 커리큘럼 그대로. 순수 함수 + API(제안 → 승인 → 할 일)."""
import uuid
from datetime import date, timedelta

from fastapi.testclient import TestClient

from app.config import get_settings
from app.core.exam_plan import Unit, plan
from app.main import app
from app.models import AtomicDocument, Entity, Mention, SourceDocument, User

S = uuid.uuid4()
TODAY = date(2026, 12, 1)


def _u(name, n):
    return Unit(S, name, tuple(uuid.uuid4() for _ in range(n)), tuple(f"{name}{i}" for i in range(n)))


def test_units_spread_evenly_in_order_with_review_day_last():
    units = [_u("a", 4), _u("b", 4), _u("c", 4), _u("d", 4)]
    days = plan(units, today=TODAY, exam=TODAY + timedelta(days=5))   # 공부 4일 + 총복습 1일
    study = [d for d in days if not d.review]
    assert [[u.title for u in d.units] for d in study] == [["a"], ["b"], ["c"], ["d"]]
    assert [d.day for d in study] == [TODAY + timedelta(days=i) for i in range(4)]
    assert days[-1].review and days[-1].day == TODAY + timedelta(days=4)   # 시험 전날


def test_more_units_than_days_packs_by_concept_count_and_keeps_order():
    units = [_u("a", 1), _u("b", 1), _u("c", 6), _u("d", 1), _u("e", 1)]
    days = plan(units, today=TODAY, exam=TODAY + timedelta(days=3))     # 공부 2일
    study = [d for d in days if not d.review]
    assert [u.title for d in study for u in d.units] == ["a", "b", "c", "d", "e"]
    assert len(study) == 2 and all(d.units for d in study)


def test_mastered_units_are_skipped_and_short_time_drops_review_day():
    units = [_u("done", 0), _u("a", 3)]
    days = plan(units, today=TODAY, exam=TODAY + timedelta(days=1))     # 내일 시험 — 오늘 하루뿐, 총복습 없음
    assert len(days) == 1 and not days[0].review and [u.title for u in days[0].units] == ["a"]
    assert plan(units, today=TODAY, exam=TODAY) == []                     # 오늘·지난 시험은 계획 없음


def test_exam_plan_is_a_suggestion_until_applied(db, monkeypatch):
    monkeypatch.setattr(get_settings(), "password_auth", "on")
    client = TestClient(app)
    email = f"exam-{uuid.uuid4().hex[:8]}@example.com"
    tok = client.post("/auth/register", json={"email": email, "password": "correct horse battery"}).json()["access_token"]
    h = {"Authorization": f"Bearer {tok}"}
    me = db.query(User).filter_by(email=email).one()
    src = SourceDocument(user_id=me.id, filename="os.md", file_type="md", content_hash=uuid.uuid4().hex,
                         storage_path="/nonexistent", status="ready")
    db.add(src)
    db.flush()
    for i, name in enumerate(("세마포어", "뮤텍스")):
        e = Entity(user_id=me.id, name=name, entity_type="concept")
        a = AtomicDocument(user_id=me.id, source_id=src.id, title=name, body_md=f"{name}는 동기화 도구다.",
                           order_in_source=i, function_tag="definition", page_start=i)
        db.add_all([e, a])
        db.flush()
        db.add(Mention(atomic_id=a.id, entity_id=e.id))
    db.commit()

    exam = (date.today() + timedelta(days=4)).isoformat()
    no_scope = client.post("/milestones", json={"title": "퀴즈", "kind": "exam", "date": exam}, headers=h).json()
    assert client.post(f"/planning/milestones/{no_scope['id']}/plan", headers=h).status_code == 422
    ms = client.post("/milestones", json={"title": "중간고사", "kind": "exam", "date": exam, "source_ids": [str(src.id)]},
                     headers=h).json()
    r = client.post(f"/planning/milestones/{ms['id']}/plan", headers=h)
    assert r.status_code == 201
    s = r.json()
    assert s["kind"] == "exam_plan" and s["status"] == "pending" and s["reason"]["concepts"] == 2
    assert s["ops"][0]["title"].startswith("중간고사 준비") and s["ops"][-1]["title"].startswith("중간고사 총복습")
    assert client.get("/tasks", headers=h).json() == []                  # 승인 전에는 할 일이 없다

    again = client.post(f"/planning/milestones/{ms['id']}/plan", headers=h).json()   # 다시 짜면 앞 제안은 무시로
    pending = client.get("/planning/suggestions", headers=h).json()
    assert [p["id"] for p in pending] == [again["id"]]
    assert client.post(f"/planning/suggestions/{again['id']}/apply", headers=h).status_code == 200
    tasks = client.get("/tasks", headers=h).json()
    assert len(tasks) == len(again["ops"]) and all(t["milestone_id"] == ms["id"] for t in tasks)
    assert client.post(f"/planning/milestones/{uuid.uuid4()}/plan", headers=h).status_code == 404
