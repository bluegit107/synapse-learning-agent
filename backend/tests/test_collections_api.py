"""자료 묶음(alembic 0021) — 폴더형 CRUD, 자료 옮기기, 지우면 미분류, 남의 것은 404."""
import uuid

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app
from app.models import SourceDocument, User


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(get_settings(), "password_auth", "on")
    return TestClient(app)


def _login(client, db) -> tuple[dict, User]:
    email = f"col-{uuid.uuid4().hex[:8]}@example.com"
    tok = client.post("/auth/register", json={"email": email, "password": "correct horse battery"}).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}, db.query(User).filter_by(email=email).one()


def _consent(client, h: dict) -> None:
    """외부 AI 전송 동의 — 전사·메모·퀴즈 생성처럼 외부로 보내는 엔드포인트 테스트용."""
    ver = client.get("/auth/consents", headers=h).json()[0]["required_version"]
    client.post("/auth/consents", json={"kind": "llm_third_party", "granted": True, "version": ver}, headers=h)


def _doc(db, user: User, name: str) -> SourceDocument:
    d = SourceDocument(user_id=user.id, filename=name, file_type="pdf", content_hash=uuid.uuid4().hex,
                       storage_path="/nonexistent", status="ready")
    db.add(d)
    db.commit()
    return d


def test_collection_crud_and_moving_documents(db, client):
    h, me = _login(client, db)
    os_doc, la_doc = _doc(db, me, "os.pdf"), _doc(db, me, "la.pdf")

    os_col = client.post("/collections", json={"name": "  운영체제  "}, headers=h).json()
    math = client.post("/collections", json={"name": "선형대수"}, headers=h).json()
    assert os_col["name"] == "운영체제" and math["position"] > os_col["position"]

    assert client.put(f"/documents/{os_doc.id}/collection", json={"collection_id": os_col["id"]}, headers=h).status_code == 204
    assert client.put(f"/documents/{la_doc.id}/collection", json={"collection_id": math["id"]}, headers=h).status_code == 204
    listed = {c["name"]: c["doc_count"] for c in client.get("/collections", headers=h).json()}
    assert listed == {"운영체제": 1, "선형대수": 1}
    docs = {d["filename"]: d["collection_id"] for d in client.get("/documents", headers=h).json()}
    assert docs == {"os.pdf": os_col["id"], "la.pdf": math["id"]}

    renamed = client.patch(f"/collections/{math['id']}", json={"name": "수학", "position": 0}, headers=h).json()
    assert (renamed["name"], renamed["position"], renamed["doc_count"]) == ("수학", 0, 1)
    assert client.get("/collections", headers=h).json()[0]["name"] == "수학"     # 순서대로

    # 미분류로 꺼내기, 묶음 지우기 — 자료는 남는다
    assert client.put(f"/documents/{os_doc.id}/collection", json={"collection_id": None}, headers=h).status_code == 204
    assert client.delete(f"/collections/{math['id']}", headers=h).status_code == 204
    db.expire_all()
    assert db.get(SourceDocument, la_doc.id).collection_id is None
    assert [c["name"] for c in client.get("/collections", headers=h).json()] == ["운영체제"]


def test_collections_are_private(db, client):
    h, me = _login(client, db)
    h2, other = _login(client, db)
    mine = client.post("/collections", json={"name": "내 것"}, headers=h).json()
    their_doc = _doc(db, other, "their.pdf")
    my_doc = _doc(db, me, "mine.pdf")

    assert client.get("/collections", headers=h2).json() == []
    assert client.patch(f"/collections/{mine['id']}", json={"name": "x"}, headers=h2).status_code == 404
    assert client.delete(f"/collections/{mine['id']}", headers=h2).status_code == 404
    # 남의 자료를 내 묶음에 넣을 수 없고, 내 자료를 남의 묶음에 넣을 수도 없다
    assert client.put(f"/documents/{their_doc.id}/collection", json={"collection_id": mine["id"]}, headers=h).status_code == 404
    assert client.put(f"/documents/{my_doc.id}/collection", json={"collection_id": mine["id"]}, headers=h2).status_code == 404
    assert client.post("/collections", json={"name": ""}, headers=h).status_code == 422


def test_delete_document_removes_its_outputs_but_keeps_shared_concepts(db, client, tmp_path):
    """자료 지우기 — 원자문서·카드는 함께, 개념은 이 자료에서만 쓰이던 것만, 파일은 아무도 안 쓸 때만."""
    from datetime import UTC, datetime

    from app.models import AtomicDocument, Card, ConceptCandidate, Entity, Mention

    h, me = _login(client, db)
    f = tmp_path / "a.pdf"
    f.write_bytes(b"%PDF")
    a, b = _doc(db, me, "a.pdf"), _doc(db, me, "b.pdf")
    a.storage_path = str(f)
    atoms = [AtomicDocument(user_id=me.id, source_id=s.id, title=t, body_md=t, order_in_source=0) for s, t in ((a, "A"), (b, "B"))]
    only_a = Entity(user_id=me.id, name=f"only-{uuid.uuid4().hex[:6]}", entity_type="concept")
    shared = Entity(user_id=me.id, name=f"shared-{uuid.uuid4().hex[:6]}", entity_type="concept")
    db.add_all([*atoms, only_a, shared])
    db.flush()
    db.add_all([Mention(atomic_id=atoms[0].id, entity_id=only_a.id), Mention(atomic_id=atoms[0].id, entity_id=shared.id),
                Mention(atomic_id=atoms[1].id, entity_id=shared.id),
                Card(user_id=me.id, atomic_id=atoms[0].id, card_type="recall", question="q", answer="a",
                     source_ids=[atoms[0].id], due=datetime.now(UTC))])
    cand = ConceptCandidate(user_id=me.id, norm_key="shared", display="shared", atomic_ids=[atoms[0].id, atoms[1].id])
    db.add(cand)
    db.commit()
    ids = (a.id, atoms[0].id, only_a.id, shared.id, b.id)

    other, _ = _login(client, db)
    assert client.delete(f"/documents/{a.id}", headers=other).status_code == 404   # 남의 자료
    assert client.delete(f"/documents/{a.id}", headers=h).status_code == 204
    db.expire_all()
    assert db.get(SourceDocument, ids[0]) is None and db.get(AtomicDocument, ids[1]) is None
    assert db.query(Card).filter_by(atomic_id=ids[1]).count() == 0
    assert db.get(Entity, ids[2]) is None and db.get(Entity, ids[3]) is not None
    assert db.get(SourceDocument, ids[4]) is not None
    # 개념 후보 집계에서도 지운 원자문서가 빠진다 — 남으면 다음 자료 처리가 외래 키 위반으로 실패했다
    assert db.get(ConceptCandidate, cand.id).atomic_ids == [atoms[1].id]
    assert not f.exists()
    assert client.delete(f"/documents/{ids[0]}", headers=h).status_code == 404


def test_document_list_counts_concepts_without_progress_record(db, client):
    """'개념 N' — 처리 기록(progress.concepts)이 없는 자료(시드·옛 데이터)는 학습 지도와 같은 기준(언급 개념 수)으로."""
    from app.models import AtomicDocument, Entity, Mention

    h, me = _login(client, db)
    d = _doc(db, me, "seed.pdf")
    a = AtomicDocument(user_id=me.id, source_id=d.id, title="t", body_md="b", order_in_source=0)
    es = [Entity(user_id=me.id, name=f"c{i}-{uuid.uuid4().hex[:4]}", entity_type="concept") for i in range(3)]
    db.add_all([a, *es])
    db.flush()
    db.add_all([Mention(atomic_id=a.id, entity_id=e.id) for e in es])
    db.commit()
    [row] = [x for x in client.get("/documents", headers=h).json() if x["id"] == str(d.id)]
    assert row["progress"]["concepts"] == 3


def test_notebook_icon_set_and_reset(db, client):
    """노트북 아이콘(0040) — 고르면 저장, ""면 자동(None)으로, 아이콘 이름 꼴이 아니면 422."""
    h, _me = _login(client, db)
    nb = client.post("/collections", json={"name": "운영체제"}, headers=h).json()
    assert nb["icon"] is None
    assert client.patch(f"/collections/{nb['id']}", json={"icon": "cpu"}, headers=h).json()["icon"] == "cpu"
    assert client.get("/collections", headers=h).json()[0]["icon"] == "cpu"
    assert client.patch(f"/collections/{nb['id']}", json={"icon": "<svg>"}, headers=h).status_code == 422
    assert client.patch(f"/collections/{nb['id']}", json={"icon": ""}, headers=h).json()["icon"] is None
