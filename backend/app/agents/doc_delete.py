"""자료 지우기(2026-10-25) — 원본 문서 하나와 거기서 나온 것 전부를 지운다.
원자문서·청크·목차·골격·검수 기록·카드·복습 기록은 외래 키 CASCADE로 함께 지워진다.
개념(엔티티)은 사용자 단위라 다른 자료도 쓸 수 있다 — 이 자료에서만 쓰이던 것만 지운다(agents/skeleton.apply와 같은 방식).
파일은 내용 해시로 저장되어 다른 사용자의 같은 파일과 공유될 수 있다 — 아무도 안 쓸 때만 지운다.
소유권: 남의 자료는 없는 것처럼(LookupError → 404). user_id는 API의 current_user에서만 온다."""
from __future__ import annotations

from pathlib import Path
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.agents.pipeline import is_active
from app.models import AtomicDocument, ConceptCandidate, Entity, Mention, NodeMetric, SourceDocument


class Busy(Exception):
    """처리 중인 자료 — 작업이 끝나거나 취소된 뒤에 지운다."""


def delete_document(db: Session, user_id: UUID, source_id: UUID) -> None:
    src = db.get(SourceDocument, source_id)
    if src is None or src.user_id != user_id:
        raise LookupError("document")
    if is_active(source_id):
        raise Busy("document is being processed")
    before = list(db.scalars(
        select(Mention.entity_id).join(AtomicDocument, AtomicDocument.id == Mention.atomic_id)
        .where(AtomicDocument.source_id == source_id).distinct()
    ))
    atom_ids = list(db.scalars(select(AtomicDocument.id).where(AtomicDocument.source_id == source_id)))
    path = src.storage_path
    db.delete(src)
    db.flush()
    used = set(db.scalars(select(Mention.entity_id).where(Mention.entity_id.in_(before)).distinct())) if before else set()
    orphans = [e for e in before if e not in used]
    if orphans:
        db.execute(update(Entity).where(Entity.canonical_id.in_(orphans)).values(canonical_id=None))
        db.execute(delete(Entity).where(Entity.id.in_(orphans)))
    # 개념 후보 집계(atomic_ids는 배열이라 외래 키가 없다) — 지운 원자문서를 빼 둔다. 남겨 두면 다음 자료의 승격 게이트가
    # 사라진 원자문서에 연결을 만들려다 처리 전체가 실패했다(2026-11-08, mentions 외래 키 위반)
    if atom_ids:
        gone_atoms = set(atom_ids)
        for c in db.scalars(select(ConceptCandidate).where(ConceptCandidate.user_id == user_id)):
            if c.atomic_ids and gone_atoms.intersection(c.atomic_ids):
                c.atomic_ids = [a for a in c.atomic_ids if a not in gone_atoms]
    # 그래프 지표 캐시(외래 키 없음) — 사라진 노드의 행을 치운다
    gone = orphans + atom_ids
    if gone:
        db.execute(delete(NodeMetric).where(NodeMetric.user_id == user_id, NodeMetric.node_id.in_(gone)))
    shared = db.scalar(select(SourceDocument.id).where(SourceDocument.storage_path == path).limit(1))
    db.commit()
    if path and shared is None:
        Path(path).unlink(missing_ok=True)
