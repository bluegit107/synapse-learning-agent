"""복습 허브 — 측정 통계(GET /cards/stats/reviews)와 범위 퀴즈 세션(POST /cards/sessions/scoped). 남의 것은 빈 결과."""
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app
from app.models import AtomicDocument, Card, Collection, Entity, Mention, ReviewLog, SourceDocument, User


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(get_settings(), "password_auth", "on")
    return TestClient(app)


def _login(client, db) -> tuple[dict, User]:
    email = f"hub-{uuid.uuid4().hex[:8]}@example.com"
    tok = client.post("/auth/register", json={"email": email, "password": "correct horse battery"}).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}, db.query(User).filter_by(email=email).one()


def _library(db, me: User):
    """문서 둘(운영체제는 묶음 안) · 개념 둘 · 카드 셋(카드는 묻는 개념을 entity_id로 — 인덱스 카드는 개념 없음). 프로세스 카드는 어제·오늘 복습(한 번 틀림), 페이징은 새 카드."""
    now = datetime.now(UTC)
    col = Collection(user_id=me.id, name="OS", position=1)
    db.add(col)
    db.flush()
    os_doc = SourceDocument(user_id=me.id, filename="os.pdf", file_type="pdf", content_hash=uuid.uuid4().hex,
                            storage_path="/nonexistent", status="ready", collection_id=col.id)
    db_doc = SourceDocument(user_id=me.id, filename="db.pdf", file_type="pdf", content_hash=uuid.uuid4().hex,
                            storage_path="/nonexistent", status="ready")
    db.add_all([os_doc, db_doc])
    db.flush()
    a1, a2, a3 = (AtomicDocument(user_id=me.id, source_id=s.id, title=t, body_md=t, order_in_source=i)
                  for i, (s, t) in enumerate(((os_doc, "프로세스"), (os_doc, "페이징"), (db_doc, "인덱스"))))
    proc, paging = (Entity(user_id=me.id, name=f"{n}-{uuid.uuid4().hex[:4]}", entity_type="concept") for n in ("프로세스", "페이징"))
    db.add_all([a1, a2, a3, proc, paging])
    db.flush()
    db.add_all([Mention(atomic_id=a1.id, entity_id=proc.id), Mention(atomic_id=a2.id, entity_id=paging.id)])
    c1 = Card(user_id=me.id, atomic_id=a1.id, entity_id=proc.id, card_type="recall", question="q1", answer="a", source_ids=[a1.id],
              due=now - timedelta(hours=1), stability=2.0, difficulty=5.0, state="review", last_review=now - timedelta(days=1))
    c2 = Card(user_id=me.id, atomic_id=a2.id, entity_id=paging.id, card_type="recall", question="q2", answer="a", source_ids=[a2.id],
              due=now + timedelta(days=3))
    c3 = Card(user_id=me.id, atomic_id=a3.id, card_type="recall", question="q3", answer="a", source_ids=[a3.id],
              due=now + timedelta(days=30))
    db.add_all([c1, c2, c3])
    db.flush()
    db.add_all([ReviewLog(card_id=c1.id, user_id=me.id, rating=1, reviewed_at=now - timedelta(days=1)),
                ReviewLog(card_id=c1.id, user_id=me.id, rating=3, reviewed_at=now)])
    db.commit()
    return col, os_doc, db_doc, proc, paging, (c1, c2, c3)


def test_review_stats_are_measured_values(db, client):
    h, me = _login(client, db)
    col, os_doc, _, proc, _, _ = _library(db, me)

    s = client.get("/cards/stats/reviews?tz=UTC", headers=h).json()
    assert (s["total_reviews"], s["total_correct"], s["reviewed_today"]) == (2, 1, 1)
    assert s["streak"] == 2
    assert s["cards"]["total"] == 3 and s["cards"]["new"] == 2 and s["cards"]["due_now"] == 1
    assert len(s["daily"]) == 30 and s["daily"][-1]["total"] == 1
    assert len(s["forecast"]) == 14 and s["forecast"][0]["count"] == 1 and sum(f["count"] for f in s["forecast"]) == 2
    docs = {d["filename"]: d for d in s["documents"]}
    assert (docs["os.pdf"]["reviews"], docs["os.pdf"]["correct"], docs["os.pdf"]["total"]) == (2, 1, 2)
    assert docs["db.pdf"]["reviews"] == 0
    assert [(m["entity_id"], m["misses"], m["total"]) for m in s["missed"]] == [(str(proc.id), 1, 2)]

    scoped = client.get(f"/cards/stats/reviews?tz=UTC&collection={col.id}", headers=h).json()
    assert scoped["cards"]["total"] == 2 and [d["filename"] for d in scoped["documents"]] == ["os.pdf"]
    assert client.get(f"/cards/stats/reviews?source={os_doc.id}", headers=h).json()["total_reviews"] == 2


def test_scoped_sessions_and_privacy(db, client):
    h, me = _login(client, db)
    col, os_doc, db_doc, proc, paging, (c1, c2, c3) = _library(db, me)

    def ids(body, headers=h):
        r = client.post("/cards/sessions/scoped", json=body, headers=headers)
        assert r.status_code == 200 and r.json()["source"] == "scoped"
        return r.json()["card_ids"]

    assert set(ids({})) == {str(c1.id), str(c2.id), str(c3.id)}
    assert set(ids({"source_id": str(os_doc.id)})) == {str(c1.id), str(c2.id)}
    assert ids({"collection_id": str(col.id), "entity_ids": [str(paging.id)]}) == [str(c2.id)]   # 문서 ∧ 단원 개념
    assert ids({"entity_ids": [str(proc.id)]}) == [str(c1.id)]
    assert ids({"due_only": True}) == [str(c1.id)]
    assert ids({"source_id": str(db_doc.id), "due_only": True}) == []

    other, _ = _login(client, db)
    assert ids({"source_id": str(os_doc.id)}, other) == []
    assert ids({"entity_ids": [str(proc.id)]}, other) == []
    s = client.get(f"/cards/stats/reviews?collection={col.id}", headers=other).json()
    assert s["total_reviews"] == 0 and s["cards"]["total"] == 0 and s["missed"] == []


def test_card_feedback_and_quality_measures(db, client):
    """카드 👍/👎 — 마지막 판단만 남고, 문서별 측정값(👍/👎·👎 이유·첫 시도 정답률)으로 모인다."""
    h, me = _login(client, db)
    _, _, _, _, _, (c1, c2, _) = _library(db, me)
    other_h, _ = _login(client, db)
    assert client.post(f"/cards/{c1.id}/feedback", json={"vote": "up"}, headers=other_h).status_code == 404   # 남의 카드
    assert client.post(f"/cards/{c1.id}/feedback", json={"vote": "up"}, headers=h).status_code == 204
    assert client.post(f"/cards/{c2.id}/feedback", json={"vote": "down", "reason": "ambiguous"}, headers=h).status_code == 204
    assert client.post(f"/cards/{c2.id}/feedback", json={"vote": "down", "reason": "nonsense"}, headers=h).status_code == 422
    docs = {d["filename"]: d for d in client.get("/cards/stats/reviews?tz=UTC", headers=h).json()["documents"]}
    os_doc = docs["os.pdf"]
    assert (os_doc["thumbs_up"], os_doc["thumbs_down"], os_doc["down_reasons"]) == (1, 1, {"ambiguous": 1})
    assert (os_doc["first_tries"], os_doc["first_correct"]) == (1, 0)   # c1은 처음에 '다시'(1)를 눌렀다 — 다시 푼 3은 세지 않는다
    due = {c["id"]: c for c in client.get("/cards/due", headers=h).json()}
    assert due[str(c1.id)]["feedback"] == "up"
    client.post(f"/cards/{c2.id}/feedback", json={"vote": None}, headers=h)   # 지우기
    db.expire_all()
    assert db.get(type(c2), c2.id).feedback is None and db.get(type(c2), c2.id).feedback_reason is None


def test_anki_export_is_owner_only_and_scoped(db, client):
    """Anki 내보내기(11-30) — 그 노트북 카드만 덱에, 수식은 MathJax 표기로, 남의 노트북은 404."""
    import sqlite3
    import tempfile
    import zipfile
    from io import BytesIO
    from pathlib import Path
    h, me = _login(client, db)
    col, _, _, _, _, (c1, _, _) = _library(db, me)
    c1.question = "$x^2$의 도함수는?"
    db.commit()
    r = client.get(f"/cards/export/anki?collection={col.id}", headers=h)
    assert r.status_code == 200 and r.headers["x-card-count"] == "2"
    with zipfile.ZipFile(BytesIO(r.content)) as z, tempfile.TemporaryDirectory() as d:
        z.extract("collection.anki2", d)
        flds = [row[0] for row in sqlite3.connect(Path(d) / "collection.anki2").execute("select flds from notes")]
    assert len(flds) == 2 and any(r"\(x^2\)" in f for f in flds) and all("os.pdf" in f for f in flds)
    h2, _ = _login(client, db)
    assert client.get(f"/cards/export/anki?collection={col.id}", headers=h2).status_code == 404
