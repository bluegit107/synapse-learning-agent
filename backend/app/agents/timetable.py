"""수업 시간표(alembic 0036 · 0039 일정 탭) — 요일·시각 → 노트북. 지금 수업인지는 화면(브라우저 시각)이 정한다.

0039부터 에브리타임식 '수업' 단위로도 다룬다: 수업 = 노트북 하나 + 요일·시각 여러 칸(강의실·교수는 칸마다 저장).
학교 개설 과목 목록은 받지 않는다 — 학생이 직접 등록한다. 노트북이 없으면 수업 이름으로 새로 만든다(과목 = 노트북).
"""
from __future__ import annotations

from datetime import time
from uuid import UUID

from sqlalchemy import delete as sa_delete
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import ClassSlot, Collection
from app.schemas import ClassSlotIn, ClassSlotOut, ClassTimeIn, CourseIn


class BadSlot(ValueError):
    pass


def _out(s: ClassSlot) -> ClassSlotOut:
    return ClassSlotOut(id=s.id, collection_id=s.collection_id, weekday=s.weekday,
                        start=s.start_time.strftime("%H:%M"), end=s.end_time.strftime("%H:%M"),
                        location=s.location, professor=s.professor)


def _clean(value: str | None) -> str | None:
    return value.strip() or None if value else None


def _span(start: str, end: str) -> tuple[time, time]:
    a, b = time.fromisoformat(start), time.fromisoformat(end)
    if a >= b:
        raise BadSlot("끝 시각이 시작보다 늦어야 합니다")
    return a, b


def _own_collection(db: Session, user_id: UUID, collection_id: UUID) -> Collection:
    col = db.get(Collection, collection_id)
    if col is None or col.user_id != user_id:
        raise LookupError("collection")
    return col


def _check_clash(db: Session, user_id: UUID, weekday: int, start: time, end: time, *, ignore_collection: UUID | None = None) -> None:
    q = select(ClassSlot).where(ClassSlot.user_id == user_id, ClassSlot.weekday == weekday,
                                ClassSlot.start_time < end, ClassSlot.end_time > start)
    if ignore_collection is not None:
        q = q.where(ClassSlot.collection_id != ignore_collection)
    if db.scalars(q).first() is not None:
        raise BadSlot("같은 시간에 다른 수업이 있습니다")


def list_slots(db: Session, user_id: UUID) -> list[ClassSlotOut]:
    rows = db.scalars(select(ClassSlot).where(ClassSlot.user_id == user_id).order_by(ClassSlot.weekday, ClassSlot.start_time))
    return [_out(s) for s in rows]


def create(db: Session, user_id: UUID, req: ClassSlotIn) -> ClassSlotOut:
    col = _own_collection(db, user_id, req.collection_id)
    start, end = _span(req.start, req.end)
    _check_clash(db, user_id, req.weekday, start, end)
    s = ClassSlot(user_id=user_id, collection_id=col.id, weekday=req.weekday, start_time=start, end_time=end,
                  location=_clean(req.location), professor=_clean(req.professor))
    db.add(s)
    db.commit()
    return _out(s)


def _times(times: list[ClassTimeIn]) -> list[tuple[ClassTimeIn, time, time]]:
    """요청 안의 칸끼리도 겹치면 안 된다(월 9:00–10:15를 두 번 넣는 실수)."""
    spans = [(t, *_span(t.start, t.end)) for t in times]
    for i, (a, a0, a1) in enumerate(spans):
        for b, b0, b1 in spans[i + 1:]:
            if a.weekday == b.weekday and a0 < b1 and b0 < a1:
                raise BadSlot("입력한 시간끼리 겹칩니다")
    return spans


def save_course(db: Session, user_id: UUID, req: CourseIn) -> list[ClassSlotOut]:
    """수업 하나를 등록하거나 고친다 — 그 노트북의 칸을 요청한 칸으로 통째로 바꾼다(한 트랜잭션, 겹치면 아무것도 안 바뀐다).
    collection_id가 없으면 name으로 노트북을 새로 만든다."""
    spans = _times(req.times)
    col = _own_collection(db, user_id, req.collection_id) if req.collection_id is not None else None
    name = _clean(req.name)
    if col is None and not name:
        raise BadSlot("수업 이름이 필요합니다")
    for t, start, end in spans:   # 노트북을 새로 만들기 전에 검사 — 겹치면 빈 노트북이 남지 않게
        _check_clash(db, user_id, t.weekday, start, end, ignore_collection=col.id if col else None)
    if col is None:
        last = db.scalar(select(func.max(Collection.position)).where(Collection.user_id == user_id))
        col = Collection(user_id=user_id, name=name, position=(last or 0) + 1)
        db.add(col)
        db.flush()
    db.execute(sa_delete(ClassSlot).where(ClassSlot.user_id == user_id, ClassSlot.collection_id == col.id))
    professor = _clean(req.professor)
    rows = [ClassSlot(user_id=user_id, collection_id=col.id, weekday=t.weekday, start_time=start, end_time=end,
                      location=_clean(t.location), professor=professor) for t, start, end in spans]
    db.add_all(rows)
    db.commit()
    return [_out(s) for s in sorted(rows, key=lambda s: (s.weekday, s.start_time))]


def delete_course(db: Session, user_id: UUID, collection_id: UUID) -> None:
    """시간표에서 수업만 뺀다 — 노트북과 자료는 그대로."""
    _own_collection(db, user_id, collection_id)
    db.execute(sa_delete(ClassSlot).where(ClassSlot.user_id == user_id, ClassSlot.collection_id == collection_id))
    db.commit()


def delete(db: Session, user_id: UUID, slot_id: UUID) -> None:
    s = db.get(ClassSlot, slot_id)
    if s is None or s.user_id != user_id:
        raise LookupError("slot")
    db.delete(s)
    db.commit()
