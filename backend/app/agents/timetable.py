"""수업 시간표(alembic 0036, 로비 개편) — 요일·시각 → 노트북. 지금 수업인지는 화면(브라우저 시각)이 정한다."""
from __future__ import annotations

from datetime import time
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ClassSlot, Collection
from app.schemas import ClassSlotIn, ClassSlotOut


class BadSlot(ValueError):
    pass


def _out(s: ClassSlot) -> ClassSlotOut:
    return ClassSlotOut(id=s.id, collection_id=s.collection_id, weekday=s.weekday,
                        start=s.start_time.strftime("%H:%M"), end=s.end_time.strftime("%H:%M"))


def list_slots(db: Session, user_id: UUID) -> list[ClassSlotOut]:
    rows = db.scalars(select(ClassSlot).where(ClassSlot.user_id == user_id).order_by(ClassSlot.weekday, ClassSlot.start_time))
    return [_out(s) for s in rows]


def create(db: Session, user_id: UUID, req: ClassSlotIn) -> ClassSlotOut:
    col = db.get(Collection, req.collection_id)
    if col is None or col.user_id != user_id:
        raise LookupError("collection")
    start, end = time.fromisoformat(req.start), time.fromisoformat(req.end)
    if start >= end:
        raise BadSlot("끝 시각이 시작보다 늦어야 합니다")
    clash = db.scalars(select(ClassSlot).where(ClassSlot.user_id == user_id, ClassSlot.weekday == req.weekday,
                                               ClassSlot.start_time < end, ClassSlot.end_time > start)).first()
    if clash is not None:
        raise BadSlot("같은 시간에 다른 수업이 있습니다")
    s = ClassSlot(user_id=user_id, collection_id=col.id, weekday=req.weekday, start_time=start, end_time=end)
    db.add(s)
    db.commit()
    return _out(s)


def delete(db: Session, user_id: UUID, slot_id: UUID) -> None:
    s = db.get(ClassSlot, slot_id)
    if s is None or s.user_id != user_id:
        raise LookupError("slot")
    db.delete(s)
    db.commit()
