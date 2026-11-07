"""그래프 지표 배치 재계산 — node_metrics 캐시 upsert.

크론이 없는 MVP라 "언제 재계산하는가"를 인제스천 단계 사이로 정했다(엔티티/관계가 바뀌는 유일한 시점).
사용자 그래프 전체를 매번 다시 계산한다(10^5 노드 규모까지 수 초).

노드군(community)·노드군 라벨·대분류는 **원문 구조**에서 온다: 개념이 주로 나오는 원본 문서(L0)와
그 문서의 최상위 제목(L1)으로 먼저 나누고, Leiden/kNN은 같은 제목 섹션 안에서만 하위 묶음을 만든다
(core/hierarchy.structure_partition). PageRank·degree는 이전과 같이 관계 그래프 전체에서 계산한다.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import PurePath
from uuid import UUID

import numpy as np
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.agents._shared import lock_user
from app.core.graph_metrics import compute
from app.core.hierarchy import StructureCluster, StructurePlacement, structure_partition
from app.models import (
    AtomicDocument,
    DocumentSection,
    DocumentSkeleton,
    Entity,
    Mention,
    NodeMetric,
    Relation,
    SourceDocument,
)


def recompute_node_metrics(db: Session, user_id: UUID) -> int:
    """사용자의 엔티티 그래프에 대해 PageRank/노드군을 다시 계산하고 upsert한다. 반환값은 upsert한 노드 수."""
    lock_user(db, user_id)  # 동시 재계산의 delete→insert PK 충돌 방지
    entity_rows = db.execute(select(Entity.id, Entity.name, Entity.dense).where(Entity.user_id == user_id)).all()
    if not entity_rows:
        return 0
    node_ids = [r.id for r in entity_rows]
    names = [r.name for r in entity_rows]
    index = {eid: i for i, eid in enumerate(node_ids)}

    rel_rows = db.execute(
        # 넓게 보기 간선(tier=relaxed)은 보기 보조 — 핵심도·연결 수·고립 판정에 넣지 않는다
        select(Relation.subject_id, Relation.object_id).where(Relation.user_id == user_id, Relation.tier.is_distinct_from("relaxed"))
    ).all()
    metrics = {m.node_id: m for m in compute(node_ids, [(a, b) for a, b in rel_rows])}

    placements = _placements(db, user_id, node_ids)
    vectors = None
    if all(r.dense is not None for r in entity_rows):
        vectors = np.array([list(r.dense) for r in entity_rows], dtype=float)
    edges = [(index[a], index[b]) for a, b in rel_rows if a in index and b in index and a != b]
    clusters = structure_partition(node_ids, names, [placements[e] for e in node_ids], vectors, edges)
    clusters = _skeleton_topics_first(db, user_id, node_ids, clusters)

    db.execute(delete(NodeMetric).where(NodeMetric.user_id == user_id, NodeMetric.node_kind == "entity"))
    for eid, cluster in zip(node_ids, clusters, strict=True):
        m = metrics[eid]
        breakdown = m.breakdown()
        breakdown.update(cluster_label=cluster.label, category=cluster.category, cluster_path=list(cluster.path))
        db.add(NodeMetric(
            node_id=eid, node_kind="entity", user_id=user_id,
            pagerank=m.pagerank, community=cluster.community, degree=m.degree, breakdown=breakdown,
        ))
    db.flush()
    return len(node_ids)


def _skeleton_topics_first(db: Session, user_id: UUID, node_ids: list[UUID],
                           clusters: list[StructureCluster]) -> list[StructureCluster]:
    """학습 골격이 있는 문서의 개념은 노드군 = 학습 지도의 주제로 맞춘다.

    골격 그래프는 간선이 적어(OS 2장: 개념 40 · 관계 12) Leiden이 노드군을 2개로만 나눴고, 'Convoy Effect'가
    'Process'와 같은 군(26개)에 들어가 "이 노드군 복습"이 프로세스 카드부터 내줬다(사용자 피드백 2026-10-14).
    지도·그래프 노드군 이름·노드군 복습이 같은 단위를 쓰게 한다. 골격이 없는 개념은 기존 구조 분할을 그대로 둔다.
    번호는 겹치지 않게 전부 다시 매긴다(노드군 번호는 응답마다 바뀌어도 되는 배치 캐시 값이다).
    """
    topic_of: dict[UUID, tuple[str, str]] = {}
    rows = db.execute(
        select(DocumentSkeleton.topics, DocumentSkeleton.mode, SourceDocument.filename)
        .join(SourceDocument, SourceDocument.id == DocumentSkeleton.source_id)
        .where(DocumentSkeleton.user_id == user_id, DocumentSkeleton.applied_at.is_not(None))
    ).all()
    for topics, mode, filename in rows:
        if mode != "concepts":
            continue
        for t in topics or []:
            for c in t.get("concepts", []):
                eid = c.get("entity_id")
                if eid and not c.get("removed"):
                    topic_of.setdefault(UUID(eid), (_doc_label(filename), t.get("title") or ""))
    if not topic_of:
        return clusters
    numbering: dict[tuple, int] = {}
    out = []
    for eid, cl in zip(node_ids, clusters, strict=True):
        if eid in topic_of:
            doc, title = topic_of[eid]
            key: tuple = ("topic", doc, title)
            label, category, path = title, doc, (doc, title)
        else:
            key, label, category, path = ("cluster", cl.community), cl.label, cl.category, cl.path
        out.append(StructureCluster(numbering.setdefault(key, len(numbering)), label, category, path))
    return out


def _placements(db: Session, user_id: UUID, entity_ids: list[UUID]) -> dict[UUID, StructurePlacement]:
    """개념 → (주로 나오는 원본 문서, 그 문서의 주된 최상위 제목, 나오는 섹션 제목들)."""
    rows = db.execute(
        select(Mention.entity_id, SourceDocument.id, SourceDocument.filename, DocumentSection.path)
        .join(AtomicDocument, AtomicDocument.id == Mention.atomic_id)
        .join(SourceDocument, SourceDocument.id == AtomicDocument.source_id)
        .outerjoin(DocumentSection, DocumentSection.id == AtomicDocument.section_id)
        .where(AtomicDocument.user_id == user_id)
    ).all()
    per_entity: dict[UUID, list[tuple[UUID, str, tuple[str, ...]]]] = defaultdict(list)
    for eid, sid, filename, path in rows:
        per_entity[eid].append((sid, _doc_label(filename), tuple(path or ())))
    out: dict[UUID, StructurePlacement] = {}
    for eid in entity_ids:
        hits = per_entity.get(eid, [])
        if not hits:
            out[eid] = StructurePlacement("", None)  # 이전 파이프라인에서 멘션 없이 남은 엔티티 → 미분류
            continue
        home_sid, _ = Counter((sid, label) for sid, label, _ in hits).most_common(1)[0][0]
        home = [(label, path) for sid, label, path in hits if sid == home_sid]
        l1_votes = Counter(path[0] for _, path in home if path)
        out[eid] = StructurePlacement(
            l0=home[0][0],
            l1=l1_votes.most_common(1)[0][0] if l1_votes else None,
            headings=tuple(path[-1] for _, path in home if path),
        )
    return out


def _doc_label(filename: str) -> str:
    """L0 라벨 = 파일 이름(확장자 제외). 파일 이름이 원문 제목에 가장 가깝고, 사용자가 올릴 때 보던 이름이다."""
    return PurePath(filename).stem or filename
