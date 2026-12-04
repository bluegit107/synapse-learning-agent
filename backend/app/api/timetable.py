"""수업 시간표 API(alembic 0036, 0039 일정 탭). 로직·소유권은 agents/timetable.

칸 단위(POST ""·DELETE /{slot_id})와 에브리타임식 수업 단위(PUT /courses·DELETE /courses/{collection_id}).
"""
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.agents import timetable
from app.api.deps import current_user
from app.db import get_db
from app.models import User
from app.schemas import ClassSlotIn, ClassSlotOut, CourseIn

router = APIRouter()


@router.get("", response_model=list[ClassSlotOut])
def list_slots(db: Session = Depends(get_db), user: User = Depends(current_user)) -> list[ClassSlotOut]:
    return timetable.list_slots(db, user.id)


@router.post("", response_model=ClassSlotOut, status_code=201)
def create_slot(req: ClassSlotIn, db: Session = Depends(get_db), user: User = Depends(current_user)) -> ClassSlotOut:
    try:
        return timetable.create(db, user.id, req)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not found") from None
    except timetable.BadSlot as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None


@router.delete("/{slot_id}", status_code=204)
def delete_slot(slot_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)) -> Response:
    try:
        timetable.delete(db, user.id, slot_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not found") from None
    return Response(status_code=204)


@router.put("/courses", response_model=list[ClassSlotOut])
def save_course(req: CourseIn, db: Session = Depends(get_db), user: User = Depends(current_user)) -> list[ClassSlotOut]:
    """수업 등록·고치기 — 그 노트북의 칸을 통째로 바꾼다. collection_id가 없으면 name으로 노트북을 만든다."""
    try:
        return timetable.save_course(db, user.id, req)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not found") from None
    except timetable.BadSlot as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None


@router.delete("/courses/{collection_id}", status_code=204)
def delete_course(collection_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)) -> Response:
    try:
        timetable.delete_course(db, user.id, collection_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not found") from None
    return Response(status_code=204)
