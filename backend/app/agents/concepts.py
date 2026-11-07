"""문서 구조·핵심 개념 후보·확인 단계·관계 방향 검증 큐 — API가 부르는 조회/액션.

api/는 인증·에러 변환만 한다(계층 규칙). 여기는 DB 조회 + core 순수 함수 조합.
"""
from __future__ import annotations

from collections import defaultdict
from uuid import UUID

from sqlalchemy import func, select, true
from sqlalchemy.orm import Session

from app.agents._shared import lock_user
from app.core import eta
from app.core.normalize import norm_key
from app.models import (
    AtomicDocument,
    ConceptCandidate,
    DocumentSection,
    Entity,
    LLMCall,
    Mention,
    Relation,
    SourceDocument,
)
from app.schemas import (
    ConceptCandidateOut,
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
        relation_batches_total=int(p.get("relation_batches_total", 0)),
        relation_batches_done=int(p.get("relation_batches_done", 0)),
        cards_total=int(p.get("cards_total", 0)), cards_done=int(p.get("cards_done", 0)),
        spent_usd=float(p.get("spent_usd", 0.0)),
        pages_total=len(pages["vision"]) if (pages := p.get("pages") or {}).get("route") else 0,
        pages_done=int(p.get("pages_done", 0)),
    )


def processing_speed(db: Session, user_id: UUID) -> eta.Speed:
    """과거 처리 속도 — 이 사용자의 최근 호출 지연(없으면 전체, 그것도 없으면 기본값)과 끝난 문서의 청크당 비율."""
    sec = dict(eta.DEFAULT_SEC)
    for scope in (LLMCall.user_id == user_id, true()):
        recent = (
            select(LLMCall.purpose, LLMCall.latency_ms)
            .where(scope, LLMCall.ok.is_(True), LLMCall.latency_ms.is_not(None), LLMCall.purpose.in_(tuple(sec)))
            .order_by(LLMCall.created_at.desc()).limit(600).subquery()
        )
        rows = db.execute(select(recent.c.purpose, func.avg(recent.c.latency_ms)).group_by(recent.c.purpose)).all()
        if rows:
            sec.update({purpose: float(ms) / 1000 for purpose, ms in rows})
            break
    done = db.scalars(
        select(SourceDocument.progress).where(SourceDocument.user_id == user_id, SourceDocument.status == "ready")
        .order_by(SourceDocument.created_at.desc()).limit(20)
    ).all()
    chunks = sum(int((p or {}).get("chunks_total", 0)) for p in done)
    batches = sum(int((p or {}).get("relation_batches_total", 0)) for p in done)
    cards = sum(int((p or {}).get("cards_total", 0)) for p in done)
    from app.agents.ingestion import INGEST_CONCURRENCY  # 무거운 모듈 — 필요할 때만

    return eta.Speed(
        sec=sec,
        batches_per_chunk=batches / chunks if chunks else eta.DEFAULT_BATCHES_PER_CHUNK,
        cards_per_chunk=cards / chunks if chunks else eta.DEFAULT_CARDS_PER_CHUNK,
        concurrency=INGEST_CONCURRENCY,
    )


def with_estimate(progress: SourceProgressOut, speed: eta.Speed) -> SourceProgressOut:
    e = eta.estimate(
        chunks_total=progress.chunks_total, chunks_done=progress.chunks_done,
        batches_total=progress.relation_batches_total, batches_done=progress.relation_batches_done,
        cards_total=progress.cards_total, cards_done=progress.cards_done, speed=speed,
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


def candidates(db: Session, user_id: UUID, source_id: UUID, *, promoted: bool | None, limit: int) -> list[ConceptCandidateOut]:
    """이 문서에 나오는 후보 개념. promoted=False면 승격 안 된 것만(수동 지정 후보를 고르는 화면용), 빈도순."""
    _owned_source(db, user_id, source_id)
    atom_ids = set(db.scalars(select(AtomicDocument.id).where(AtomicDocument.source_id == source_id)))
    q = select(ConceptCandidate).where(ConceptCandidate.user_id == user_id)
    if promoted is True:
        q = q.where(ConceptCandidate.entity_id.is_not(None))
    elif promoted is False:
        q = q.where(ConceptCandidate.entity_id.is_(None))
    rows = [c for c in db.scalars(q) if atom_ids.intersection(c.atomic_ids)]
    rows.sort(key=lambda c: (-len(c.atomic_ids), c.display))
    return [
        ConceptCandidateOut(
            norm_key=c.norm_key, display=c.display, doc_freq=len(c.atomic_ids), in_heading=c.in_heading,
            promoted=c.entity_id is not None, promoted_reason=c.promoted_reason, pinned=c.pinned,
        )
        for c in rows[:limit]
    ]


def pin(db: Session, user_id: UUID, names: list[str]) -> int:
    """확인 단계의 수동 지정 — 다음 게이트에서 빈도와 무관하게 승격된다. 없던 용어면 후보 행을 만든다."""
    n = 0
    for name in names:
        key = norm_key(name)
        if not key:
            continue
        row = db.scalar(select(ConceptCandidate).where(ConceptCandidate.user_id == user_id, ConceptCandidate.norm_key == key))
        if row is None:
            row = ConceptCandidate(user_id=user_id, norm_key=key, display=name.strip(), atomic_ids=[])
            db.add(row)
        row.pinned = True
        n += 1
    return n


def promote_now(db: Session, user_id: UUID, key: str, embed_fn) -> Entity:
    """이미 처리된 문서의 후보를 즉시 승격(사용자 수동 지정). 엔티티 + 그 후보가 나오는 모든 원자문서 멘션.
    관계는 다음 문서 처리 때 쌍 판정 대상이 된다 — 여기서 LLM을 부르지 않는다."""
    lock_user(db, user_id)
    row = db.scalar(select(ConceptCandidate).where(ConceptCandidate.user_id == user_id, ConceptCandidate.norm_key == key))
    if row is None:
        raise NotFound("concept candidate not found")
    row.pinned = True
    entity = db.get(Entity, row.entity_id) if row.entity_id else None
    if entity is None:
        entity = db.scalar(select(Entity).where(Entity.user_id == user_id, Entity.norm_key == key))
    if entity is None:
        entity = Entity(user_id=user_id, name=row.display, entity_type="concept", norm_key=key,
                        dense=embed_fn([row.display])[0])
        db.add(entity)
        db.flush()
    row.entity_id, row.promoted_reason = entity.id, row.promoted_reason or "user"
    have = set(db.scalars(select(Mention.atomic_id).where(Mention.entity_id == entity.id)))
    valid = set(db.scalars(select(AtomicDocument.id).where(AtomicDocument.id.in_(row.atomic_ids)))) if row.atomic_ids else set()
    for atomic_id in valid - have:
        db.add(Mention(atomic_id=atomic_id, entity_id=entity.id, confidence=1.0))
    db.flush()
    return entity


def confirm(db: Session, user_id: UUID, source_id: UUID, threshold: int | None, pinned: list[str]) -> SourceDocument:
    source = _owned_source(db, user_id, source_id)
    if source.status != "awaiting_confirmation":
        raise InvalidState(f"확인 대기 상태가 아닙니다: {source.status}")
    if threshold is not None:
        source.promotion_threshold = threshold
        # 사용자가 직접 정한 임계치는 작은 코퍼스 보정(promotion.effective_threshold)을 적용하지 않는다
        source.estimate = {**(source.estimate or {}), "user_threshold": True}
    pin(db, user_id, pinned)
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
