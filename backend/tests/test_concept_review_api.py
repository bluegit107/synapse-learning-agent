import pytest

"""개념 검수 API — 고치면 지도·그래프가 따라오고, 다시 반영·다시 처리해도 덮이지 않는다.
Postgres 필요(없으면 skip). LLM·임베딩은 가짜(과금 0)."""
import uuid
from datetime import UTC, datetime

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.agents import skeleton as skeleton_agent
from app.config import get_settings
from app.core.llm import MockLLMProvider
from app.main import app
from app.models import (
    AtomicDocument,
    Card,
    ConceptReview,
    DocumentSkeleton,
    Entity,
    Mention,
    Relation,
    SourceDocument,
    User,
)
from app.schemas import SkeletonConceptOut, SkeletonEdgeOut, SkeletonEdgesOut, SkeletonOut, SkeletonTopicOut

pytestmark = [pytest.mark.usefixtures("canned_map")]  # 캔드 골격(SkeletonOut)으로 반영·검수를 검증한다 — 맵-리듀스 자체는 test_concept_map


class SameVector:
    def embed(self, texts):
        return [[1.0] + [0.0] * 1023 for _ in texts]


def _register(db, client):
    email = f"review-{uuid.uuid4().hex[:8]}@example.com"
    tok = client.post("/auth/register", json={"email": email, "password": "correct horse battery"}).json()["access_token"]
    return db.query(User).filter_by(email=email).one(), {"Authorization": f"Bearer {tok}"}


def _setup(db, client):
    user, h = _register(db, client)
    src = SourceDocument(user_id=user.id, filename="procs.md", file_type="md", content_hash=uuid.uuid4().hex,
                         storage_path="/nonexistent/procs.md", status="ready", lang="en", profile="procedure")
    db.add(src)
    db.flush()
    bodies = ["A process is a running program with its own address space.",
              "fork creates a child process that is a copy of the parent process.",
              "A zombie process has exited but its parent has not called wait yet. The x axis shows time."]
    atoms = [AtomicDocument(user_id=user.id, source_id=src.id, title=f"A{i}", body_md=b, order_in_source=i, page_start=i)
             for i, b in enumerate(bodies)]
    db.add_all(atoms)
    db.flush()
    db.add(Card(user_id=user.id, atomic_id=atoms[2].id, card_type="recall", question="zombie?", answer="exited, not reaped",
                source_ids=[atoms[2].id], due=datetime.now(UTC)))
    db.commit()
    m = MockLLMProvider()
    m.register("SkeletonOut", SkeletonOut(summary="Processes.", background=[], topics=[
        SkeletonTopicOut(title="Process", concepts=[
            SkeletonConceptOut(name="process", definition="A process is a running program.", evidence=[0], kind="concept"),
            SkeletonConceptOut(name="x axis", definition="The x axis shows time.", evidence=[2], kind="concept")]),
        SkeletonTopicOut(title="Creation", concepts=[
            SkeletonConceptOut(name="fork", definition="fork creates a child process.", evidence=[1], kind="method")]),
    ]))
    m.register("SkeletonEdgesOut", SkeletonEdgesOut(relations=[SkeletonEdgeOut(source=2, predicate="REQUIRES", target=0)]))
    sk = skeleton_agent.extract(db, src.id, llm=m, embedder=SameVector())
    skeleton_agent.apply(db, sk, embedder=SameVector())
    db.commit()
    return user, src, atoms, h, m


def _cid(rv, name):
    return next(c["cid"] for t in rv["topics"] for c in t["concepts"] if c["name"] == name)


def _map_names(client, src, h):
    m = client.get(f"/documents/{src.id}/map", headers=h).json()
    return [[c["name"] for c in g["concepts"]] for g in m["groups"]], m


def test_review_edits_flow_into_map_graph_and_stats(db, monkeypatch):
    monkeypatch.setattr(get_settings(), "password_auth", "on")
    client = TestClient(app)
    user, src, atoms, h, _ = _setup(db, client)

    rv = client.get(f"/documents/{src.id}/review", headers=h).json()
    assert rv["stats"]["total_auto"] == 3 and rv["stats"]["adoption"] == 1.0 and rv["reviewed_at"] is None

    # 빼기 → 지도·그래프에서 사라지고, 카드(학습 기록)는 남는다
    rv = client.patch(f"/documents/{src.id}/review/concepts/{_cid(rv, 'x axis')}", headers=h, json={"action": "remove"}).json()
    groups, _ = _map_names(client, src, h)
    assert groups == [["process"], ["fork"]]
    assert db.scalar(select(Entity.id).where(Entity.user_id == user.id, Entity.name == "x axis")) is None
    assert db.scalar(select(Card.id).where(Card.atomic_id == atoms[2].id)) is not None

    # 이름 고치기 → 골격 관계도 새 이름으로 이어진다
    rv = client.patch(f"/documents/{src.id}/review/concepts/{_cid(rv, 'fork')}", headers=h,
                      json={"action": "rename", "name": "fork()"}).json()
    db.expire_all()
    fork = db.scalar(select(Entity).where(Entity.user_id == user.id, Entity.name == "fork()"))
    proc = db.scalar(select(Entity).where(Entity.user_id == user.id, Entity.name == "process"))
    assert db.scalar(select(Relation.id).where(Relation.subject_id == fork.id, Relation.object_id == proc.id,
                                               Relation.predicate == "REQUIRES")) is not None
    assert db.scalar(select(Mention.atomic_id).where(Mention.entity_id == fork.id)) == atoms[1].id

    # 설명 고치기 → 지도가 사용자 설명을 먼저 보인다
    rv = client.patch(f"/documents/{src.id}/review/concepts/{_cid(rv, 'process')}", headers=h,
                      json={"action": "define", "definition": "실행 중인 프로그램"}).json()
    _, m = _map_names(client, src, h)
    pc = m["groups"][0]["concepts"][0]
    assert pc["explanation"] == "실행 중인 프로그램" and pc["explanation_kind"] == "user"
    # 개념 패널도 지도와 같은 문장(옛 경로는 원자문서 첫 문장 — 슬라이드 인용이 보였다)
    node = client.get(f"/graph/nodes/{pc['id']}", headers=h).json()
    assert node["explanation"] == "실행 중인 프로그램" and node["explanation_kind"] == "definition"

    # 옮기기·확인함·되살리기
    rv = client.patch(f"/documents/{src.id}/review/concepts/{_cid(rv, 'fork()')}", headers=h,
                      json={"action": "move", "topic": 0}).json()
    groups, _ = _map_names(client, src, h)
    assert groups == [["process", "fork()"]]
    rv = client.patch(f"/documents/{src.id}/review/concepts/{_cid(rv, 'x axis')}", headers=h, json={"action": "restore"}).json()
    s = rv["stats"]
    assert (s["total_auto"], s["kept"], s["renamed"], s["edited"], s["moved"], s["removed"]) == (3, 1, 1, 1, 1, 0)
    assert rv["reviewed_at"] is not None

    # 감사 기록
    hist = client.get(f"/documents/{src.id}/review/history", headers=h).json()
    assert [x["action"] for x in hist] == ["restore", "move", "define", "rename", "remove"]
    assert hist[3]["before"] == {"name": "fork"} and hist[3]["after"] == {"name": "fork()"}


def test_add_concept_needs_text_in_document(db, monkeypatch):
    monkeypatch.setattr(get_settings(), "password_auth", "on")
    client = TestClient(app)
    _user, src, _atoms, h, _ = _setup(db, client)
    r = client.post(f"/documents/{src.id}/review/concepts", headers=h, json={"name": "page table", "topic": 0})
    assert r.status_code == 422
    r = client.post(f"/documents/{src.id}/review/concepts", headers=h, json={"name": "zombie process", "topic": 1})
    assert r.status_code == 200 and r.json()["stats"]["added"] == 1
    groups, _ = _map_names(client, src, h)
    assert "zombie process" in groups[1]
    r = client.patch(f"/documents/{src.id}/review/concepts/{_cid(r.json(), 'fork')}", headers=h,
                     json={"action": "rename", "name": "Zombie Process"})
    assert r.status_code == 409


def test_reapply_and_reextract_respect_user_edits(db, monkeypatch):
    monkeypatch.setattr(get_settings(), "password_auth", "on")
    client = TestClient(app)
    _user, src, _atoms, h, llm = _setup(db, client)
    rv = client.get(f"/documents/{src.id}/review", headers=h).json()
    client.patch(f"/documents/{src.id}/review/concepts/{_cid(rv, 'x axis')}", headers=h, json={"action": "remove"})
    db.expire_all()

    # --reapply(LLM 없이 다시 반영) — 뺀 개념은 계속 빠져 있다
    sk = db.get(DocumentSkeleton, src.id)
    skeleton_agent.apply(db, sk)
    db.commit()
    assert _map_names(client, src, h)[0] == [["process"], ["fork"]]

    # 다시 처리(재추출) — 사람이 고친 골격은 다시 뽑지 않는다(LLM 호출 없음)
    calls = len(llm.calls)
    again = skeleton_agent.extract(db, src.id, llm=llm, embedder=SameVector())
    assert again.reviewed_at is not None
    assert any(c.get("removed") for t in again.topics for c in t["concepts"])
    assert len(llm.calls) == calls
    assert db.scalar(select(ConceptReview.id).where(ConceptReview.source_id == src.id)) is not None


def test_review_is_owner_only(db, monkeypatch):
    monkeypatch.setattr(get_settings(), "password_auth", "on")
    client = TestClient(app)
    _user, src, _atoms, h, _ = _setup(db, client)
    rv = client.get(f"/documents/{src.id}/review", headers=h).json()
    _, other = _register(db, client)
    assert client.get(f"/documents/{src.id}/review", headers=other).status_code == 404
    assert client.patch(f"/documents/{src.id}/review/concepts/{_cid(rv, 'fork')}", headers=other,
                        json={"action": "remove"}).status_code == 404
    assert client.get(f"/documents/{src.id}/review/history", headers=other).status_code == 404
    assert client.patch(f"/documents/{src.id}/review/concepts/nope", headers=h, json={"action": "confirm"}).status_code == 404


def test_unverified_definition_leaves_map_explanation_empty(db, monkeypatch):
    """인용 검증을 못 넘은 정의는 설명 칸을 비운다 — 예전엔 근거 원자문서 첫 문장(슬라이드 조각)을 대신 보였다. 근거 쪽은 남는다."""
    monkeypatch.setattr(get_settings(), "password_auth", "on")
    client = TestClient(app)
    _, src, _, h, _ = _setup(db, client)
    sk = db.get(DocumentSkeleton, src.id)
    sk.topics = [{**t, "concepts": [{**c, "definition_ok": c["name"] != "fork"} for c in t["concepts"]]} for t in sk.topics]
    db.commit()
    _, m = _map_names(client, src, h)
    by = {c["name"]: c for g in m["groups"] for c in g["concepts"]}
    assert by["fork"]["explanation"] is None and by["fork"]["page"] is not None
    assert by["process"]["explanation"] == "A process is a running program."
    node = client.get(f"/graph/nodes/{by['fork']['id']}", headers=h).json()
    assert node["explanation"] is None   # 검증 못 한 정의도, 슬라이드 첫 문장도 패널에 나오지 않는다


def test_relink_reruns_only_relations(db, monkeypatch):
    """관계 단계만 다시(개념·정의 그대로, 판단 1회) — 관계 규칙을 고친 뒤 전체 재처리 없이 다시 잰다. 개념 쪽 '버린 것'은 남는다."""
    monkeypatch.setattr(get_settings(), "password_auth", "on")
    client = TestClient(app)
    user, src, _, _h, _ = _setup(db, client)
    before = db.get(DocumentSkeleton, src.id)
    names = [c["name"] for t in before.topics for c in t["concepts"]]
    concept_drops = [d for d in before.dropped if " -" not in d[0]]
    m = MockLLMProvider()
    # C0 process · C1 x axis · C2 fork — fork가 process를 먼저 알아야 한다(이름이 근거 안에 있다)
    m.register("SkeletonEdgesOut", SkeletonEdgesOut(relations=[SkeletonEdgeOut(source=2, predicate="REQUIRES", target=0),
                                                               SkeletonEdgeOut(source=2, predicate="REQUIRES", target=1)]))
    sk = skeleton_agent.relink(db, src.id, rel_llm=m)
    db.commit()
    assert [c["name"] for t in sk.topics for c in t["concepts"]] == names and len(m.calls) == 1
    assert [(r["source"], r["target"]) for r in sk.relations] == [("fork", "process")]
    assert ["fork -REQUIRES-> x axis", "선수 개념이 앞에 나오지 않음"] in sk.dropped   # x axis는 fork보다 뒤에서야 나온다
    assert all(d in sk.dropped for d in concept_drops)
    fork = db.scalar(select(Entity).where(Entity.user_id == user.id, Entity.name == "fork"))
    assert db.scalar(select(Relation.id).where(Relation.subject_id == fork.id, Relation.predicate == "REQUIRES")) is not None


def test_concepts_in_a_unit_follow_prerequisites(db, monkeypatch):
    """단원 안은 선수 개념이 먼저(위상 정렬) — 문서 순서로 두면 '먼저: X'의 X가 뒤에 나왔다. 선수가 없으면 문서 순서 그대로."""
    monkeypatch.setattr(get_settings(), "password_auth", "on")
    client = TestClient(app)
    _, src, _, h, _ = _setup(db, client)
    sk = db.get(DocumentSkeleton, src.id)
    flat = [c for t in sk.topics for c in t["concepts"]]
    by = {c["name"]: c for c in flat}
    sk.topics = [{**sk.topics[0], "concepts": [by["fork"], by["x axis"], by["process"]]}]   # fork가 선수(process)보다 앞
    db.commit()
    groups, _ = _map_names(client, src, h)
    assert groups == [["x axis", "process", "fork"]]
