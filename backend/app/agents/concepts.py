"""문서 구조·확인 단계·관계 방향 검증 큐 — API가 부르는 조회/액션.

api/는 인증·에러 변환만 한다(계층 규칙). 여기는 DB 조회 + core 순수 함수 조합.
"""
from __future__ import annotations

from collections import defaultdict
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core import eta
from app.models import (
    AtomicDocument,
    DocumentSection,
    Entity,
    LLMCall,
    Mention,
    Relation,
    SourceDocument,
)
from app.schemas import (
    DocumentStructureOut,
    RelationReviewOut,
    SectionNodeOut,
    SourceProgressOut,
)


class NotFound(LookupError):
    pass


class InvalidState(ValueError):
    pass


def progress_of(source: SourceDocument) -> SourceProgressOut:
    p = source.progress or {}
    return SourceProgressOut(
        stage=source.stage,
        chunks_total=int(p.get("chunks_total", 0)), chunks_done=len(p.get("chunks_done", [])),
        concepts=int(p.get("concepts", 0)),
        map_done=p.get("skeleton") == "done",
        cards_total=int(p.get("cards_total", 0)), cards_done=int(p.get("cards_done", 0)),
        sections_total=int(p.get("sections_total", 0)), sections_done=int(p.get("sections_done", 0)),
        concepts_found=int(p.get("concepts_found", 0)), recent_concepts=list(p.get("recent_concepts", [])),
        enrich=p.get("enrich"), explain_total=int(p.get("explain_total", 0)), explain_done=int(p.get("explain_done", 0)),
        spent_usd=float(p.get("spent_usd", 0.0)),
        pages_total=len(pages["vision"]) if (pages := p.get("pages") or {}).get("route") else 0,
        pages_done=int(p.get("pages_done", 0)),
    )


MAP_PURPOSES = ("concept_map", "concept_reduce", "skeleton", "skeleton_relations", "expressions")   # 개념 지도 단계의 호출(차례로 돈다)


def processing_speed(db: Session, user_id: UUID) -> eta.Speed:
    """과거 처리 속도 — 개념 지도는 호출 수가 아니라 문서 단위로: 끝난 문서들의 (지도 호출 지연 합 ÷ 청크 수). 없으면 기본값."""
    sec = dict(eta.DEFAULT_SEC)
    done = db.execute(
        select(SourceDocument.id, SourceDocument.progress).where(SourceDocument.user_id == user_id, SourceDocument.status == "ready")
        .order_by(SourceDocument.created_at.desc()).limit(20)
    ).all()
    mapped = dict(db.execute(
        select(LLMCall.source_id, func.sum(LLMCall.latency_ms))
        .where(LLMCall.source_id.in_([i for i, _p in done]), LLMCall.purpose.in_(MAP_PURPOSES), LLMCall.latency_ms.is_not(None))
        .group_by(LLMCall.source_id)
    ).all()) if done else {}
    map_chunks = sum(int((p or {}).get("chunks_total", 0)) for i, p in done if i in mapped)
    if map_chunks:
        sec["map"] = sum(mapped.values()) / 1000 / map_chunks
    from app.agents.ingestion import INGEST_CONCURRENCY  # 무거운 모듈 — 필요할 때만

    return eta.Speed(sec=sec, concurrency=INGEST_CONCURRENCY)


def with_estimate(progress: SourceProgressOut, speed: eta.Speed) -> SourceProgressOut:
    e = eta.estimate(
        chunks_total=progress.chunks_total, chunks_done=progress.chunks_done,
        map_done=progress.map_done, map_fraction=progress.sections_done / progress.sections_total if progress.sections_total else 0.0,
        speed=speed,
    )
    return progress.model_copy(update={"fraction": e.fraction, "eta_seconds": e.eta_seconds}) if e else progress


def _owned_source(db: Session, user_id: UUID, source_id: UUID) -> SourceDocument:
    source = db.get(SourceDocument, source_id)
    if source is None or source.user_id != user_id:
        raise NotFound("document not found")
    return source


def structure(db: Session, user_id: UUID, source_id: UUID) -> DocumentStructureOut:
    """목차 트리 + 섹션별 원자문서·개념 수(처리되는 대로 채워진다)."""
    source = _owned_source(db, user_id, source_id)
    sections = db.scalars(
        select(DocumentSection).where(DocumentSection.source_id == source_id).order_by(DocumentSection.order_in_source)
    ).all()
    atom_counts = dict(db.execute(
        select(AtomicDocument.section_id, func.count()).where(AtomicDocument.source_id == source_id)
        .group_by(AtomicDocument.section_id)
    ).all())
    concept_counts = dict(db.execute(
        select(AtomicDocument.section_id, func.count(func.distinct(Mention.entity_id)))
        .join(Mention, Mention.atomic_id == AtomicDocument.id)
        .where(AtomicDocument.source_id == source_id).group_by(AtomicDocument.section_id)
    ).all())
    nodes = {
        s.id: SectionNodeOut(
            id=s.id, title=s.title, level=s.level, order=s.order_in_source,
            atomic_count=atom_counts.get(s.id, 0), concept_count=concept_counts.get(s.id, 0),
            page=None if s.page is None else s.page + 1,
        )
        for s in sections
    }
    roots: list[SectionNodeOut] = []
    for s in sections:
        parent = nodes.get(s.parent_id) if s.parent_id else None
        (parent.children if parent else roots).append(nodes[s.id])
    return DocumentStructureOut(
        source_id=source.id, filename=source.filename, status=source.status,
        progress=progress_of(source), sections=roots,
    )


def confirm(db: Session, user_id: UUID, source_id: UUID) -> SourceDocument:
    source = _owned_source(db, user_id, source_id)
    if source.status != "awaiting_confirmation":
        raise InvalidState(f"확인 대기 상태가 아닙니다: {source.status}")
    if source.warning == "over_cap":
        source.warning = "over_cap_confirmed"   # 사용자가 상한 초과(추정)를 알고도 계속하기로 했다
    elif source.warning == "cost_cap_reached":
        source.warning = "cost_cap_confirmed"   # 처리 중 실제 비용이 상한에 닿은 뒤 계속 — 이 문서는 상한 없이 끝까지
    source.status = "indexing"
    return source


def cancel(db: Session, user_id: UUID, source_id: UUID) -> SourceDocument:
    """처리 취소. 진행 중인 작업은 다음 청크·배치 경계에서 멈춘다. 이미 기록된 원자문서는 남는다(검색 대상)."""
    source = _owned_source(db, user_id, source_id)
    if source.status not in ("pending", "awaiting_confirmation", "indexing"):
        raise InvalidState(f"취소할 수 없는 상태입니다: {source.status}")
    source.status = "cancelled"
    return source


# --- 관계 방향 검증 큐 (PART_OF) -----------------------------------------------------------

def relation_reviews(db: Session, user_id: UUID, limit: int) -> list[RelationReviewOut]:
    rows = db.execute(
        select(Relation).where(Relation.user_id == user_id, Relation.direction_check == "conflict").limit(limit)
    ).scalars().all()
    names = dict(db.execute(
        select(Entity.id, Entity.name).where(Entity.id.in_({r.subject_id for r in rows} | {r.object_id for r in rows}))
    ).all()) if rows else {}
    return [
        RelationReviewOut(
            id=r.id, subject_id=r.subject_id, subject=names.get(r.subject_id, "?"), object_id=r.object_id,
            object=names.get(r.object_id, "?"), predicate=r.predicate, direction_check=r.direction_check,
            evidence_atomic_id=r.evidence_atomic_id,
        )
        for r in rows
    ]


def resolve_relation(db: Session, user_id: UUID, relation_id: UUID, action: str) -> dict:
    rel = db.get(Relation, relation_id)
    if rel is None or rel.user_id != user_id:
        raise NotFound("relation not found")
    if action == "delete":
        db.delete(rel)
        return {"id": str(relation_id), "action": "deleted"}
    if action == "flip":
        dup = db.scalar(select(Relation).where(
            Relation.subject_id == rel.object_id, Relation.object_id == rel.subject_id, Relation.predicate == rel.predicate,
        ))
        if dup is not None:  # 반대 방향이 이미 있으면 이 행이 중복이다
            db.delete(rel)
            return {"id": str(relation_id), "action": "deleted_duplicate"}
        rel.subject_id, rel.object_id = rel.object_id, rel.subject_id
    rel.direction_check = "consistent" if action == "keep" else "flipped"
    return {"id": str(relation_id), "action": action}


def review_count(db: Session, user_id: UUID) -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for check, n in db.execute(
        select(Relation.direction_check, func.count()).where(Relation.user_id == user_id, Relation.direction_check.is_not(None))
        .group_by(Relation.direction_check)
    ).all():
        counts[check] = n
    return dict(counts)
