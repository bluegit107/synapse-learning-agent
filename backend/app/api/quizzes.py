"""스튜디오 퀴즈 API(alembic 0025). 로직·소유권 확인은 agents/quizzes."""
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.agents import quizzes
from app.agents.usage import UsageLimitError
from app.api.deps import consented_user, current_user
from app.db import get_db
from app.models import User
from app.schemas import QuizAttemptIn, QuizAttemptOut, QuizIn, QuizOut

router = APIRouter()


def _nf() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, "not found")


@router.post("", response_model=QuizOut, status_code=201)
def create_quiz(req: QuizIn, db: Session = Depends(get_db), user: User = Depends(consented_user)) -> QuizOut:
    try:
        return quizzes.create(db, user.id, req.collection_id, req.n, req.focus)
    except LookupError:
        raise _nf() from None
    except UsageLimitError as exc:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                            {"code": "usage_limit", "resets_at": exc.resets_at.isoformat() if exc.resets_at else None}) from None
    except ValueError:
        raise HTTPException(status.HTTP_409_CONFLICT, "no material") from None
    except RuntimeError:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "quiz generation failed") from None


@router.get("", response_model=list[QuizOut])
def list_quizzes(collection: UUID = Query(...), db: Session = Depends(get_db), user: User = Depends(current_user)) -> list[QuizOut]:
    try:
        return quizzes.list_quizzes(db, user.id, collection)
    except LookupError:
        raise _nf() from None


@router.get("/{quiz_id}", response_model=QuizOut)
def get_quiz(quiz_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)) -> QuizOut:
    try:
        return quizzes.get(db, user.id, quiz_id)
    except LookupError:
        raise _nf() from None


@router.post("/{quiz_id}/attempts", response_model=QuizAttemptOut, status_code=201)
def submit_attempt(quiz_id: UUID, req: QuizAttemptIn, db: Session = Depends(get_db),
                   user: User = Depends(current_user)) -> QuizAttemptOut:
    try:
        return quizzes.attempt(db, user.id, quiz_id, [(a.item_id, a.choice) for a in req.answers])
    except LookupError:
        raise _nf() from None
    except ValueError:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "no answers") from None


@router.delete("/{quiz_id}", status_code=204)
def delete_quiz(quiz_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)) -> Response:
    try:
        quizzes.delete(db, user.id, quiz_id)
    except LookupError:
        raise _nf() from None
    return Response(status_code=204)
