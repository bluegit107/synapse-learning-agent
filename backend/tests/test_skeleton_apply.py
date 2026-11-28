import pytest

"""학습 골격 추출·반영·지도(~S4) — Postgres 필요(없으면 skip). LLM·임베딩은 가짜(과금 0)."""
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.agents import skeleton as skeleton_agent
from app.config import get_settings
from app.core.llm import MockLLMProvider
from app.main import app
from app.models import AtomicDocument, DocumentSkeleton, Entity, Mention, Relation, SourceDocument, User
from app.schemas import SkeletonConceptOut, SkeletonEdgeOut, SkeletonEdgesOut, SkeletonOut, SkeletonTopicOut

pytestmark = [pytest.mark.usefixtures("canned_map")]  # 캔드 골격(SkeletonOut)으로 반영·검수를 검증한다 — 맵-리듀스 자체는 test_concept_map


class SameVector:
    """모든 문장에 같은 벡터 — 정의 인용 검증이 통과한다(유사도 1.0)."""
    def embed(self, texts):
        return [[1.0] + [0.0] * 1023 for _ in texts]


class Broken:
    def embed(self, texts):
        raise RuntimeError("embedding server 500")


def _setup(db, client):
    email = f"skel-{uuid.uuid4().hex[:8]}@example.com"
    tok = client.post("/auth/register", json={"email": email, "password": "correct horse battery"}).json()["access_token"]
    user = db.query(User).filter_by(email=email).one()
    src = SourceDocument(user_id=user.id, filename="wells.md", file_type="md", content_hash=uuid.uuid4().hex,
                         storage_path="/nonexistent/wells.md", status="ready", lang="en", profile="procedure")
    other = SourceDocument(user_id=user.id, filename="other.md", file_type="md", content_hash=uuid.uuid4().hex,
                           storage_path="/nonexistent/other.md", status="ready", lang="en")
    db.add_all([src, other])
    db.flush()
    bodies = ["Energy E appears everywhere in these notes.",
              "The infinite square well confines a particle between hard walls.",
              "Unlike the infinite square well, the finite square well has a finite number of bound states."]
    atoms = [AtomicDocument(user_id=user.id, source_id=src.id, title=f"A{i}", body_md=b, order_in_source=i, page_start=i)
             for i, b in enumerate(bodies)]
    other_atom = AtomicDocument(user_id=user.id, source_id=other.id, title="O", body_md="Energy E again.", order_in_source=0)
    generic = Entity(user_id=user.id, name="energy E", entity_type="concept")
    shared = Entity(user_id=user.id, name="bound state", entity_type="concept")
    db.add_all([*atoms, other_atom, generic, shared])
    db.flush()
    db.add_all([Mention(atomic_id=atoms[0].id, entity_id=generic.id), Mention(atomic_id=atoms[2].id, entity_id=shared.id),
                Mention(atomic_id=other_atom.id, entity_id=shared.id),
                Relation(user_id=user.id, subject_id=generic.id, object_id=shared.id, predicate="RELATED_TO",
                         evidence_atomic_id=atoms[2].id)])
    db.commit()
    return user, src, atoms, generic, shared, {"Authorization": f"Bearer {tok}"}


def _llm():
    m = MockLLMProvider()
    m.register("SkeletonOut", SkeletonOut(summary="Bound states in square wells.", background=["calculus"], topics=[
        SkeletonTopicOut(title="Infinite well", concepts=[
            SkeletonConceptOut(name="infinite square well", definition="The infinite square well confines a particle.",
                               evidence=[1], kind="model")]),
        SkeletonTopicOut(title="Finite well", concepts=[
            SkeletonConceptOut(name="finite square well", definition="The finite square well has finitely many bound states.",
                               evidence=[2], kind="model"),
            SkeletonConceptOut(name="tunneling probability", definition="invented", evidence=[2])]),   # 문서에 없다 → S2가 버린다
    ]))
    m.register("SkeletonEdgesOut", SkeletonEdgesOut(relations=[SkeletonEdgeOut(source=1, predicate="USED_FOR", target=0)]))
    return m


def test_extract_apply_replaces_nodes_and_map_follows_skeleton(db, monkeypatch):
    monkeypatch.setattr(get_settings(), "password_auth", "on")
    client = TestClient(app)
    user, src, atoms, generic, shared, h = _setup(db, client)

    sk = skeleton_agent.extract(db, src.id, llm=_llm(), embedder=SameVector())
    assert [c["name"] for t in sk.topics for c in t["concepts"]] == ["infinite square well", "finite square well"]
    assert ["tunneling probability", "문서에 이름이 없음"] in sk.dropped
    assert all(c["definition_ok"] for t in sk.topics for c in t["concepts"])
    summary = skeleton_agent.apply(db, sk, embedder=SameVector())
    db.commit()
    assert summary["concepts"] == 2 and summary["edges"] == 1

    # 이 문서에서만 쓰이던 일반어 노드는 지워지고, 다른 문서에도 있는 노드는 남는다
    assert db.get(Entity, generic.id) is None
    assert db.get(Entity, shared.id) is not None
    names = set(db.scalars(select(Entity.name).join(Mention, Mention.entity_id == Entity.id)
                           .where(Mention.atomic_id.in_([a.id for a in atoms]))))
    assert names == {"infinite square well", "finite square well"}
    tiers = set(db.execute(select(Relation.predicate, Relation.tier).where(Relation.user_id == user.id)).all())
    assert ("USED_FOR", "strict") in tiers
    assert ("RELATED_TO", None) not in tiers                         # 이전 파이프라인의 공출현 RELATED_TO는 사라진다
    assert all(t in ("strict", "relaxed") for _, t in tiers)

    m = client.get(f"/documents/{src.id}/map", headers=h).json()
    assert m["skeleton"] and m["summary"] == "Bound states in square wells." and m["background"] == ["calculus"]
    assert [g["label"] for g in m["groups"]] == ["Infinite well", "Finite well"]   # 주제 = 가르치는 순서
    c = m["groups"][1]["concepts"][0]
    assert c["explanation"] == "The finite square well has finitely many bound states." and c["page"] == 3
    assert c["importance"] == "core" and c["kind"] == "model"

    # 재실행해도 같은 결과(멱등)
    skeleton_agent.apply(db, db.get(DocumentSkeleton, src.id))
    db.commit()
    assert db.scalar(select(Relation.id).where(Relation.user_id == user.id, Relation.predicate == "USED_FOR")) is not None


def test_unverified_definitions_are_not_shown(db, monkeypatch):
    """임베딩 서버가 실패하면 정의를 검증하지 못한 것 — 지도는 설명 칸을 비우고 근거 쪽만 남긴다(2026-11-01:
    대신 보이던 원자문서 첫 문장이 슬라이드 조각이었다)."""
    monkeypatch.setattr(get_settings(), "password_auth", "on")
    client = TestClient(app)
    _, src, _, _, _, h = _setup(db, client)
    sk = skeleton_agent.extract(db, src.id, llm=_llm(), embedder=Broken())
    assert all(c["definition_ok"] is None for t in sk.topics for c in t["concepts"])
    skeleton_agent.apply(db, sk)
    db.commit()
    c = client.get(f"/documents/{src.id}/map", headers=h).json()["groups"][0]["concepts"][0]
    assert c["explanation"] is None and c["page"] is not None
