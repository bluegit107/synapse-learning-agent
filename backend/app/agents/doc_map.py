"""문서별 학습 지도·원문 보기 조립. 계산은 core/learning_map, 여기서는 DB 읽기와 소유권만. LLM 없음.

학습 상태는 그래프 노드와 같은 계산(graph_view._load_nodes — FSRS 결과 그대로)을 쓴다.
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents import graph_view
from app.core import learning_map
from app.core.parsing import parse_source
from app.core.workflows import route as route_workflow
from app.models import (
    AtomicDocument,
    Collection,
    DocumentSkeleton,
    Entity,
    Mention,
    NodeMetric,
    Relation,
    SourceDocument,
)
from app.schemas import (
    CurriculumChapterOut,
    DocumentMapOut,
    DocumentTextOut,
    MapConceptOut,
    MapExpressionOut,
    MapExpressionUnitOut,
    MapGroupOut,
    MapTopConceptOut,
    NotebookCurriculumOut,
)

TOP_CONCEPTS = 6


class NotFound(LookupError):
    pass


def owned_source(db: Session, user_id: UUID, source_id: UUID) -> SourceDocument:
    source = db.get(SourceDocument, source_id)
    if source is None or source.user_id != user_id:
        raise NotFound(source_id)
    return source


def stored_file(db: Session, user_id: UUID, source_id: UUID) -> tuple[Path, SourceDocument]:
    source = owned_source(db, user_id, source_id)
    path = Path(source.storage_path)
    if not path.is_file():
        raise NotFound(source_id)
    return path, source


def document_text(db: Session, user_id: UUID, source_id: UUID) -> DocumentTextOut:
    path, source = stored_file(db, user_id, source_id)
    return DocumentTextOut(
        source_id=source.id, filename=source.filename, file_type=source.file_type,
        text=parse_source(path.read_bytes(), source.file_type),
    )


def _page1(p: int | None) -> int | None:
    return None if p is None else p + 1


def notebook_curriculum(db: Session, user_id: UUID, collection_id: UUID) -> NotebookCurriculumOut:
    """노트북 전체 커리큘럼 — 처리된 자료를 노트북 순서(주차 → 끌어 정한 순서 → 올린 순서)로, 장마다 그 자료의 학습 지도.
    학습 상태(FSRS)는 한 번만 읽는다(자료마다 다시 읽지 않게). LLM 없음."""
    col = db.get(Collection, collection_id)
    if col is None or col.user_id != user_id:
        raise NotFound("collection")
    docs = db.scalars(select(SourceDocument).where(
        SourceDocument.user_id == user_id, SourceDocument.collection_id == collection_id, SourceDocument.status == "ready",
    )).all()
    docs = sorted(docs, key=lambda d: (d.week is None, d.week or 0, d.position is None, d.position or 0, d.created_at))
    nodes = graph_view._load_nodes(db, user_id)
    return NotebookCurriculumOut(collection_id=collection_id, chapters=[
        CurriculumChapterOut(week=d.week, map=document_map(db, user_id, d.id, nodes=nodes)) for d in docs
    ])


def document_map(db: Session, user_id: UUID, source_id: UUID, *, nodes: dict | None = None) -> DocumentMapOut:
    source = owned_source(db, user_id, source_id)
    atoms = {
        a.id: a for a in db.scalars(
            select(AtomicDocument).where(AtomicDocument.source_id == source.id, AtomicDocument.user_id == user_id)
        )
    }
    base = DocumentMapOut(
        source_id=source.id, filename=source.filename, file_type=source.file_type, status=source.status,
        page_count=source.page_count, warning=source.warning, concept_count=0,
        profile=source.profile, profile_source=source.profile_source,
    )
    base.workflow = route_workflow(source.profile)
    if not atoms:
        return base
    sk = db.get(DocumentSkeleton, source.id)
    if sk is not None and sk.applied_at is not None and sk.user_id == user_id:
        if sk.mode == "expressions":
            return _expression_map(base, sk, atoms)
        return _skeleton_map(db, user_id, base, sk, atoms, nodes)

    mentioned: dict[UUID, list[learning_map.AtomIn]] = defaultdict(list)
    for atomic_id, entity_id in db.execute(
        select(Mention.atomic_id, Mention.entity_id).where(Mention.atomic_id.in_(atoms))
    ).all():
        a = atoms[atomic_id]
        mentioned[entity_id].append(
            learning_map.AtomIn(a.id, a.title, a.body_md, a.order_in_source, a.function_tag, a.page_start)
        )
    if not mentioned:
        return base

    names = dict(db.execute(select(Entity.id, Entity.name).where(Entity.id.in_(mentioned))).all())
    metrics = {
        node_id: (community, pagerank, breakdown or {})
        for node_id, community, pagerank, breakdown in db.execute(
            select(NodeMetric.node_id, NodeMetric.community, NodeMetric.pagerank, NodeMetric.breakdown)
            .where(NodeMetric.user_id == user_id, NodeMetric.node_kind == "entity", NodeMetric.node_id.in_(mentioned))
        ).all()
    }
    nodes = nodes if nodes is not None else graph_view._load_nodes(db, user_id)
    stem = source.filename.rsplit(".", 1)[0]

    concepts: list[learning_map.ConceptIn] = []
    for eid, ms in mentioned.items():
        if eid not in names:
            continue
        community, pagerank, breakdown = metrics.get(eid, (-2, 0.0, {}))
        path = breakdown.get("cluster_path") or []
        concepts.append(learning_map.ConceptIn(
            id=eid, name=names[eid], community=community,
            # 다른 문서의 노드군에 속한 개념 = 이 문서가 기대는 선수 지식
            local=not path or path[0] == stem,
            group_label=breakdown.get("cluster_label") or stem,
            pagerank=pagerank, first_order=min(m.order for m in ms),
            state=nodes[eid].learning.state if eid in nodes else None,
        ))
    ids = [c.id for c in concepts]
    relations = db.execute(
        select(Relation.subject_id, Relation.object_id, Relation.predicate).where(
            Relation.user_id == user_id, Relation.predicate.in_(("REQUIRES", "PART_OF")),
            Relation.subject_id.in_(ids), Relation.object_id.in_(ids),
        )
    ).all()
    groups = learning_map.build(concepts, [tuple(r) for r in relations], mentioned, prior_label="")

    def out(n: learning_map.ConceptNode) -> MapConceptOut:
        a = n.explanation_atom
        anchor = atoms[a.id].anchor_text if a else None
        return MapConceptOut(
            id=n.concept.id, name=n.concept.name, state=n.concept.state, explanation=n.explanation,
            explanation_kind=a.function_tag if a else None, atomic_id=a.id if a else None,
            page=_page1(a.page) if a else None, anchor_text=anchor, requires=n.requires,
            children=[out(c) for c in n.children],
        )

    top = sorted((c for c in concepts if c.local), key=lambda c: -c.pagerank)[:TOP_CONCEPTS]
    return base.model_copy(update={
        "concept_count": len(concepts),
        "top_concepts": [MapTopConceptOut(id=c.id, name=c.name) for c in top],
        "groups": [
            MapGroupOut(key=g.key, label=g.label, prior=g.key == learning_map.PRIOR_GROUP,
                        concepts=[out(n) for n in g.concepts])
            for g in groups
        ],
    })


def _skeleton_map(db: Session, user_id: UUID, base: DocumentMapOut, sk: DocumentSkeleton,
                  atoms: dict[UUID, AtomicDocument], nodes: dict | None = None) -> DocumentMapOut:
    """골격 지도: 주제 = 묶음(가르치는 순서), 개념 = 골격 개념. 설명은 인용 검증을 통과한 정의(또는 사용자가 쓴 설명)만 —
    통과하지 못했거나 검증하지 못한 정의는 보이지 않는다(LLM 문장을 검증 없이 보이지 않는다). 근거 쪽은 남는다."""
    nodes = nodes if nodes is not None else graph_view._load_nodes(db, user_id)
    ids = {c["name"]: UUID(c["entity_id"]) for t in sk.topics for c in t["concepts"] if c.get("entity_id")}
    requires: dict[UUID, list[UUID]] = defaultdict(list)
    for r in sk.relations:
        if r["predicate"] == "REQUIRES" and r.get("tier", "strict") == "strict" and r["source"] in ids and r["target"] in ids:
            requires[ids[r["source"]]].append(ids[r["target"]])

    def concept(c: dict) -> MapConceptOut | None:
        eid = ids.get(c["name"])
        if eid is None:
            return None
        ev = [atoms[UUID(a)] for a in c["evidence_atomic_ids"] if UUID(a) in atoms]
        a = ev[0] if ev else None
        if c.get("user_definition"):   # 사용자가 쓴 설명(개념 검수) — 사용자 문장이라 인용 검증 대상 아님
            text, kind = c["user_definition"], "user"
        elif c.get("definition_ok"):
            text, kind = c["definition"], "definition"
        else:
            # 검증 못 한 정의는 설명 칸을 비운다 — 슬라이드 첫 문장(표·인용·제목 조각)이 설명처럼 보였다(2026-11-01 실측).
            # 근거 쪽(page)은 그대로 — 원문으로 바로 간다. 쉬운 한국어 설명은 개념을 열 때 따로 만든다.
            text, kind = None, None
        return MapConceptOut(
            id=eid, name=c["name"], state=nodes[eid].learning.state if eid in nodes else None,
            explanation=text, explanation_kind=kind, atomic_id=a.id if a else None,
            page=_page1(a.page_start) if a else None, anchor_text=a.anchor_text if a else None,
            requires=requires.get(eid, []), importance=c.get("importance"), kind=c.get("kind"),
        )

    groups = []
    for i, t in enumerate(sk.topics):
        cs = [m for m in (concept(c) for c in t["concepts"]) if m is not None]
        # 단원 안은 선수 먼저(위상 정렬, 동률은 문서 순서) — 'Latent Factor Models'가 선수 'Implicit Feedback'보다 앞에 보였다
        rank = {c.id: (n,) for n, c in enumerate(cs)}
        order = learning_map.toposort(list(rank), {c.id: set(c.requires) for c in cs}, rank)
        cs = sorted(cs, key=lambda c: order.index(c.id))
        if cs:
            groups.append(MapGroupOut(key=i, label=t["title"], concepts=cs))
    core = [c for g in groups for c in g.concepts if c.importance == "core"]
    return base.model_copy(update={
        "concept_count": sum(len(g.concepts) for g in groups),
        "top_concepts": [MapTopConceptOut(id=c.id, name=c.name) for c in core[:TOP_CONCEPTS]],
        "groups": groups, "skeleton": True, "summary": sk.summary, "background": list(sk.background),
    })


def _expression_map(base: DocumentMapOut, sk: DocumentSkeleton, atoms: dict[UUID, AtomicDocument]) -> DocumentMapOut:
    """언어 습득형 학습 지도: 단원 → 표현(원문 대조 통과) · 뜻(모델) · 예문 · 원문 쪽. 그래프 노드가 없다."""
    units = []
    for t in sk.topics:
        items = []
        for it in t.get("items", []):
            ev = [atoms[UUID(a)] for a in it.get("evidence_atomic_ids", []) if UUID(a) in atoms]
            a = ev[0] if ev else None
            items.append(MapExpressionOut(
                text=it["text"], gloss=it["gloss"], kind=it.get("kind", "expression"), importance=it.get("importance", "core"),
                example=it.get("example"), atomic_id=a.id if a else None,
                page=_page1(a.page_start) if a else None, anchor_text=a.anchor_text if a else None,
            ))
        if items:
            units.append(MapExpressionUnitOut(title=t["title"], items=items))
    return base.model_copy(update={"mode": "expressions", "summary": sk.summary, "skeleton": True,
                                   "expressions": units, "concept_count": 0})

