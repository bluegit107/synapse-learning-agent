import pytest

"""처리 파이프라인의 골격 단계 — 성공하면 반영, 실패하면 False(호출자가 R2로 되돌아간다). Postgres 필요(없으면 skip)."""
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

from app.agents import ingestion
from app.core.llm import LLMResult, MockLLMProvider, Usage
from app.models import AtomicDocument, DocumentSkeleton, Entity, SourceDocument, User
from app.schemas import SkeletonConceptOut, SkeletonEdgesOut, SkeletonOut, SkeletonTopicOut

pytestmark = [pytest.mark.usefixtures("canned_map")]  # 캔드 골격(SkeletonOut)으로 반영·검수를 검증한다 — 맵-리듀스 자체는 test_concept_map


class CannedLLM:
    """MockLLMProvider가 아닌 가짜 — 실제 모델처럼 골격 단계를 탄다."""
    model = "canned"

    def __init__(self, fail: bool = False):
        self.fail = fail

    def structured(self, schema, *, system, user, schema_name=None, temperature=0.0, max_repair_attempts=1, check=None):
        if self.fail:
            raise RuntimeError("model down")
        parsed = SkeletonOut(summary="Semaphores.", topics=[SkeletonTopicOut(title="Sync", concepts=[
            SkeletonConceptOut(name="binary semaphore", definition="A binary semaphore guards a critical section.", evidence=[0])])]) \
            if schema is SkeletonOut else SkeletonEdgesOut()
        return LLMResult(parsed=parsed, usage=Usage(10, 5), model=self.model, attempts=1)


class SameVector:
    def embed(self, texts):
        return [[1.0] + [0.0] * 1023 for _ in texts]


def _doc(db):
    user = User(email=f"skelpipe-{uuid.uuid4().hex[:8]}@example.com", password_hash="x")
    db.add(user)
    db.flush()
    src = SourceDocument(user_id=user.id, filename="sync.md", file_type="md", content_hash=uuid.uuid4().hex,
                         storage_path="/nonexistent/sync.md", status="indexing", lang="en", progress={"concepts": 9})
    db.add(src)
    db.flush()
    db.add(AtomicDocument(user_id=user.id, source_id=src.id, title="Binary semaphore",
                          body_md="A binary semaphore starts at 1 and guards a critical section.", order_in_source=0))
    db.commit()
    return src


def test_skeleton_stage_applies_and_updates_concept_count(db):
    src = _doc(db)
    assert ingestion._skeleton_stage(db, src.id, CannedLLM(), SameVector()) is True
    db.expire_all()
    sk = db.get(DocumentSkeleton, src.id)
    assert sk is not None and sk.applied_at is not None
    src = db.get(SourceDocument, src.id)
    assert src.progress["skeleton"] == "done" and src.progress["concepts"] == 1


def test_skeleton_stage_failure_returns_false_for_fallback(db):
    src = _doc(db)
    assert ingestion._skeleton_stage(db, src.id, CannedLLM(fail=True), SameVector()) is False
    db.expire_all()
    assert db.get(SourceDocument, src.id).progress["skeleton"] == "failed"
    assert db.get(DocumentSkeleton, src.id) is None


def test_skeleton_is_skipped_in_mock_mode_and_with_fake_llm():
    on = SimpleNamespace(skeleton_stage=True, mock_mode=False)
    assert ingestion._skeleton_enabled(on, CannedLLM())
    assert not ingestion._skeleton_enabled(on, MockLLMProvider())
    assert not ingestion._skeleton_enabled(SimpleNamespace(skeleton_stage=True, mock_mode=True), CannedLLM())
    assert not ingestion._skeleton_enabled(SimpleNamespace(skeleton_stage=False, mock_mode=False), CannedLLM())


def test_skeleton_stage_reuses_same_name_entity_with_other_norm_key(db):
    """같은 이름·유형 노드가 다른 정규화 키로 이미 있어도 반영이 실패하지 않는다(uq_entity — OS 2장 실처리 2026-10-14)."""
    src = _doc(db)
    old = Entity(user_id=src.user_id, name="binary semaphore", entity_type="concept", norm_key="bin-sem-alias")
    db.add(old)
    db.commit()
    assert ingestion._skeleton_stage(db, src.id, CannedLLM(), SameVector()) is True
    db.expire_all()
    sk = db.get(DocumentSkeleton, src.id)
    assert sk.topics[0]["concepts"][0]["entity_id"] == str(old.id)


def test_node_communities_follow_skeleton_topics(db):
    """골격 문서의 노드군 = 학습 지도 주제 — 다른 주제의 개념이 같은 노드군으로 묶이지 않는다(노드군 복습 오류 2026-10-14)."""
    from app.agents.metrics import recompute_node_metrics
    from app.models import NodeMetric

    src = _doc(db)
    a = Entity(user_id=src.user_id, name="process", entity_type="concept", norm_key="process")
    b = Entity(user_id=src.user_id, name="convoy effect", entity_type="concept", norm_key="convoyeffect")
    db.add_all([a, b])
    db.flush()
    db.add(DocumentSkeleton(source_id=src.id, user_id=src.user_id, model="t", summary="s", applied_at=datetime.now(UTC), topics=[
        {"title": "Process", "concepts": [{"name": "process", "entity_id": str(a.id)}]},
        {"title": "Scheduling", "concepts": [{"name": "convoy effect", "entity_id": str(b.id)}]},
    ]))
    db.commit()
    recompute_node_metrics(db, src.user_id)
    rows = {m.node_id: m for m in db.query(NodeMetric).filter(NodeMetric.user_id == src.user_id)}
    assert rows[a.id].community != rows[b.id].community
    assert rows[b.id].breakdown["cluster_label"] == "Scheduling"
