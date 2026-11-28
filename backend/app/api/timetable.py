"""수업 시간표 API(alembic 0036). 로직·소유권은 agents/timetable."""
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.agents import timetable
from app.api.deps import current_user
from app.db import get_db
from app.models import User
from app.schemas import ClassSlotIn, ClassSlotOut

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
