"""자료 묶음(alembic 0021) — 폴더형: 자료 하나는 묶음 하나에만. 묶음을 지우면 자료는 미분류로 남는다.
소유권: 남의 묶음·자료는 없는 것처럼(LookupError → 404). user_id는 API의 current_user에서만 온다."""
from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Collection, SourceDocument
from app.schemas import CollectionOut


def _own(db: Session, user_id: UUID, collection_id: UUID) -> Collection:
    c = db.get(Collection, collection_id)
    if c is None or c.user_id != user_id:
        raise LookupError("collection")
    return c


def list_collections(db: Session, user_id: UUID) -> list[CollectionOut]:
    counts = dict(db.execute(
        select(SourceDocument.collection_id, func.count())
        .where(SourceDocument.user_id == user_id, SourceDocument.collection_id.is_not(None))
        .group_by(SourceDocument.collection_id)
    ).all())
    rows = db.scalars(
        select(Collection).where(Collection.user_id == user_id).order_by(Collection.position, Collection.created_at)
    ).all()
    return [CollectionOut(id=c.id, name=c.name, position=c.position, doc_count=counts.get(c.id, 0), icon=c.icon) for c in rows]


def create(db: Session, user_id: UUID, name: str) -> CollectionOut:
    last = db.scalar(select(func.max(Collection.position)).where(Collection.user_id == user_id))
    c = Collection(user_id=user_id, name=name.strip(), position=(last or 0) + 1)
    db.add(c)
    db.commit()
    return CollectionOut(id=c.id, name=c.name, position=c.position, doc_count=0)


def update(db: Session, user_id: UUID, collection_id: UUID, *, name: str | None, position: int | None,
           icon: str | None = None) -> CollectionOut:
    c = _own(db, user_id, collection_id)
    if name is not None:
        c.name = name.strip()
    if icon is not None:
        c.icon = icon or None   # ""면 자동(이름으로 고르기)으로
    if position is not None:
        c.position = position
    db.commit()
    n = db.scalar(select(func.count()).select_from(SourceDocument).where(SourceDocument.collection_id == c.id)) or 0
    return CollectionOut(id=c.id, name=c.name, position=c.position, doc_count=n, icon=c.icon)


def delete(db: Session, user_id: UUID, collection_id: UUID) -> None:
    db.delete(_own(db, user_id, collection_id))   # 자료는 FK SET NULL로 미분류가 된다
    db.commit()


def move_document(db: Session, user_id: UUID, source_id: UUID, collection_id: UUID | None) -> None:
    doc = db.get(SourceDocument, source_id)
    if doc is None or doc.user_id != user_id:
        raise LookupError("document")
    if collection_id is not None:
        _own(db, user_id, collection_id)
    doc.collection_id = collection_id
    db.commit()


def document_ids(db: Session, user_id: UUID, collection_id: UUID) -> list[UUID]:
    """묶음에 든 자료 id — 다른 화면(복습·통계·세션)이 묶음으로 거를 때 쓴다"""
    _own(db, user_id, collection_id)
    return list(db.scalars(
        select(SourceDocument.id).where(SourceDocument.user_id == user_id, SourceDocument.collection_id == collection_id)
    ))
