"""스튜디오 결과물 API(alembic 0037, -7). 로직·소유권은 agents/studio."""
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.agents import studio
from app.agents.usage import UsageLimitError
from app.api.deps import consented_user, current_user
from app.db import get_db
from app.models import User
from app.schemas import StudioDocIn, StudioDocOut

router = APIRouter()


def _nf() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, "not found")


@router.post("", response_model=StudioDocOut, status_code=201)
def create_doc(req: StudioDocIn, db: Session = Depends(get_db), user: User = Depends(consented_user)) -> StudioDocOut:
    try:
        return studio.create(db, user.id, req.collection_id, req.kind)
    except LookupError:
        raise _nf() from None
    except UsageLimitError as exc:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                            {"code": "usage_limit", "resets_at": exc.resets_at.isoformat() if exc.resets_at else None}) from None
    except ValueError:
        raise HTTPException(status.HTTP_409_CONFLICT, "no material") from None
    except RuntimeError:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "studio generation failed") from None


@router.get("", response_model=list[StudioDocOut])
def list_docs(collection: UUID = Query(...), db: Session = Depends(get_db), user: User = Depends(current_user)) -> list[StudioDocOut]:
    try:
        return studio.list_docs(db, user.id, collection)
    except LookupError:
        raise _nf() from None


@router.get("/{doc_id}", response_model=StudioDocOut)
def get_doc(doc_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)) -> StudioDocOut:
    try:
        return studio.get(db, user.id, doc_id)
    except LookupError:
        raise _nf() from None


@router.delete("/{doc_id}", status_code=204)
def delete_doc(doc_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)) -> Response:
    try:
        studio.delete(db, user.id, doc_id)
    except LookupError:
        raise _nf() from None
    return Response(status_code=204)
