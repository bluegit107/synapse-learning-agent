"""원문 뷰어·학습 지도 API — 본인 문서만, 지도는 선수 순서·핵심 설명·원문 쪽. Postgres 필요(없으면 skip)."""
import uuid

from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app
from app.models import AtomicDocument, Entity, Mention, NodeMetric, Relation, SourceDocument, User


def _user(client, db, tag):
    email = f"{tag}-{uuid.uuid4().hex[:8]}@example.com"
    tok = client.post("/auth/register", json={"email": email, "password": "correct horse battery"}).json()["access_token"]
    return db.query(User).filter_by(email=email).one(), {"Authorization": f"Bearer {tok}"}


def test_file_text_and_map_are_owner_only_and_ordered(db, monkeypatch, tmp_path):
    monkeypatch.setattr(get_settings(), "password_auth", "on")
    client = TestClient(app)
    owner, h_owner = _user(client, db, "map")
    _, h_other = _user(client, db, "other")

    path = tmp_path / "notes.md"
    path.write_text("# 동기화\n세마포어는 정수 변수다.\n", encoding="utf-8")
    src = SourceDocument(user_id=owner.id, filename="sync-notes.md", file_type="md", content_hash=uuid.uuid4().hex,
                         storage_path=str(path), status="ready")
    db.add(src)
    db.flush()
    a_intro = AtomicDocument(user_id=owner.id, source_id=src.id, title="뮤텍스 사용", body_md="뮤텍스는 세마포어로 만든다.",
                             order_in_source=0, function_tag="example", page_start=0, anchor_text="뮤텍스")
    a_def = AtomicDocument(user_id=owner.id, source_id=src.id, title="세마포어 정의",
                           body_md="세마포어는 정수 변수다. P와 V로만 바꾼다. 나머지.", order_in_source=1000,
                           function_tag="definition", page_start=3, anchor_text="세마포어는 정수")
    sem = Entity(user_id=owner.id, name="세마포어", entity_type="concept")
    mutex = Entity(user_id=owner.id, name="뮤텍스", entity_type="concept")
    db.add_all([a_intro, a_def, sem, mutex])
    db.flush()
    db.add_all([
        Mention(atomic_id=a_intro.id, entity_id=mutex.id), Mention(atomic_id=a_intro.id, entity_id=sem.id),
        Mention(atomic_id=a_def.id, entity_id=sem.id),
        Relation(user_id=owner.id, subject_id=mutex.id, object_id=sem.id, predicate="REQUIRES"),
        *[NodeMetric(node_id=e.id, node_kind="entity", user_id=owner.id, pagerank=pr, community=1, degree=1,
                     breakdown={"cluster_label": "동기화", "cluster_path": ["sync-notes", "동기화"]})
          for e, pr in ((sem, 0.4), (mutex, 0.2))],
    ])
    db.commit()

    r = client.get(f"/documents/{src.id}/file", headers=h_owner)
    assert r.status_code == 200 and "세마포어" in r.content.decode()
    assert r.headers["content-disposition"].startswith("inline")
    for url in ("file", "text", "map"):
        assert client.get(f"/documents/{src.id}/{url}", headers=h_other).status_code == 404

    assert "# 동기화" in client.get(f"/documents/{src.id}/text", headers=h_owner).json()["text"]

    m = client.get(f"/documents/{src.id}/map", headers=h_owner).json()
    assert m["concept_count"] == 2 and m["top_concepts"][0]["name"] == "세마포어"
    group = m["groups"][0]
    assert group["label"] == "동기화" and not group["prior"]
    names = [c["name"] for c in group["concepts"]]
    assert names == ["세마포어", "뮤텍스"]          # 먼저 나온 뮤텍스보다 선수 개념이 앞
    s = group["concepts"][0]
    assert s["explanation"] == "세마포어는 정수 변수다. P와 V로만 바꾼다."
    assert s["page"] == 4 and s["anchor_text"] == "세마포어는 정수" and s["explanation_kind"] == "definition"
    assert group["concepts"][1]["requires"] == [str(sem.id)]

    loc = client.get(f"/atomics/{a_def.id}", headers=h_owner).json()   # 옛 주소를 원문 쪽으로 옮길 때 쓰는 위치
    assert loc["page"] == 4 and loc["source_id"] == str(src.id) and loc["anchor_text"] == "세마포어는 정수"
    assert client.get(f"/atomics/{a_def.id}", headers=h_other).status_code == 404


def test_notebook_curriculum_orders_ready_documents_by_week_and_is_owner_only(db, monkeypatch, tmp_path):
    """노트북 커리큘럼(11-28 P0-1): 처리된 자료만, 주차 → 끌어 정한 순서 → 올린 순서, 장마다 그 자료의 학습 지도. 남의 노트북은 404."""
    monkeypatch.setattr(get_settings(), "password_auth", "on")
    client = TestClient(app)
    owner, h_owner = _user(client, db, "cur")
    _, h_other = _user(client, db, "cur-other")
    col = client.post("/collections", json={"name": "운영체제"}, headers=h_owner).json()

    def doc(name, week, status="ready"):
        d = SourceDocument(user_id=owner.id, filename=name, file_type="md", content_hash=uuid.uuid4().hex,
                           storage_path="/nonexistent", status=status, week=week, collection_id=uuid.UUID(col["id"]))
        db.add(d)
        db.flush()
        return d

    w2, w1, busy = doc("w2.md", 2), doc("w1.md", 1), doc("busy.md", 1, status="processing")
    doc("loose.md", None)   # 주차 없는 자료는 맨 뒤
    sem = Entity(user_id=owner.id, name="세마포어", entity_type="concept")
    db.add(sem)
    db.flush()
    for d in (w1, w2):   # 같은 개념이 두 장에 — 화면이 뒤 장에서 '앞에서'로 접는다
        a = AtomicDocument(user_id=owner.id, source_id=d.id, title="세마포어", body_md="세마포어는 정수 변수다.",
                           order_in_source=0, function_tag="definition", page_start=0)
        db.add(a)
        db.flush()
        db.add(Mention(atomic_id=a.id, entity_id=sem.id))
    db.commit()

    r = client.get(f"/collections/{col['id']}/curriculum", headers=h_owner)
    assert r.status_code == 200
    chapters = r.json()["chapters"]
    assert [(c["week"], c["map"]["filename"]) for c in chapters] == [(1, "w1.md"), (2, "w2.md"), (None, "loose.md")]
    assert busy.filename not in {c["map"]["filename"] for c in chapters}
    assert [c["map"]["concept_count"] for c in chapters] == [1, 1, 0]
    assert client.get(f"/collections/{col['id']}/curriculum", headers=h_other).status_code == 404
