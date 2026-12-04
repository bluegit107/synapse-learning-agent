"""모의고사 API(alembic 0035, P0-3). 로직·소유권 확인은 agents/mock_exams.

만들기는 multipart — 족보 파일(선택)은 글만 뽑아 스타일 분석에 쓰고 저장하지 않는다. 글이 거의 없으면(스캔본) 422.
"""
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile, status
from sqlalchemy.orm import Session

from app.agents import mock_exams, planning
from app.agents.usage import UsageLimitError
from app.api.deps import consented_user, current_user
from app.core.parsing import SUPPORTED_TYPES, parse_source
from app.db import get_db
from app.models import User
from app.schemas import MockAttemptIn, MockAttemptOut, MockExamOut

router = APIRouter()
PAST_MAX_BYTES = 10 * 1024 * 1024
PAST_MIN_CHARS = 100


def _nf() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, "not found")


def _past_text(file: UploadFile | None) -> str | None:
    if file is None or not file.filename:
        return None
    ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if ext not in SUPPORTED_TYPES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "족보는 PDF·DOCX·TXT·MD만 읽을 수 있습니다")
    content = file.file.read(PAST_MAX_BYTES + 1)
    if len(content) > PAST_MAX_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "족보 파일은 10MB까지입니다")
    try:
        text = parse_source(content, ext)
    except Exception:   # noqa: BLE001 — 깨진 파일은 읽지 못한 것으로
        text = ""
    if len(text.strip()) < PAST_MIN_CHARS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "족보에서 글자를 읽지 못했습니다(스캔본일 수 있습니다)")
    return text


@router.post("", response_model=MockExamOut, status_code=201)
def create_mock_exam(
    collection_id: UUID = Form(...),
    n: int = Form(15, ge=5, le=30),
    hint: str | None = Form(None, max_length=1000),
    milestone_id: UUID | None = Form(None),
    time_limit_min: int | None = Form(None, ge=5, le=240),
    file: UploadFile | None = File(None),
    db: Session = Depends(get_db), user: User = Depends(consented_user),
) -> MockExamOut:
    # 동기 def — 족보 파싱과 생성(judge·bulk 여러 번, 동기 httpx)이 스레드 풀에서 돈다.
    # async def였을 때는 만드는 수십 초 동안 서버 전체(녹음 조각 포함)가 멈췄다(--workers 1)
    past = _past_text(file)
    scope = None
    if milestone_id:
        try:
            scope = list(planning._owned_milestone(db, user.id, milestone_id).source_ids or []) or None
        except planning.NotFound:
            raise _nf() from None
    try:
        return mock_exams.create(db, user.id, collection_id, n, hint=hint, past_text=past, source_ids=scope,
                                 time_limit_min=time_limit_min)
    except LookupError:
        raise _nf() from None
    except UsageLimitError as exc:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                            {"code": "usage_limit", "resets_at": exc.resets_at.isoformat() if exc.resets_at else None}) from None
    except ValueError:
        raise HTTPException(status.HTTP_409_CONFLICT, "no material") from None
    except RuntimeError:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "mock exam generation failed") from None


@router.get("", response_model=list[MockExamOut])
def list_mock_exams(collection: UUID = Query(...), db: Session = Depends(get_db), user: User = Depends(current_user)) -> list[MockExamOut]:
    try:
        return mock_exams.list_exams(db, user.id, collection)
    except LookupError:
        raise _nf() from None


@router.get("/{exam_id}", response_model=MockExamOut)
def get_mock_exam(exam_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)) -> MockExamOut:
    try:
        return mock_exams.get(db, user.id, exam_id)
    except LookupError:
        raise _nf() from None


@router.post("/{exam_id}/attempts", response_model=MockAttemptOut, status_code=201)
def submit_attempt(exam_id: UUID, req: MockAttemptIn, db: Session = Depends(get_db),
                   user: User = Depends(current_user)) -> MockAttemptOut:
    try:
        return mock_exams.attempt(db, user.id, exam_id, req.answers)
    except LookupError:
        raise _nf() from None
    except ValueError:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "no answers") from None


@router.delete("/{exam_id}", status_code=204)
def delete_mock_exam(exam_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)) -> Response:
    try:
        mock_exams.delete(db, user.id, exam_id)
    except LookupError:
        raise _nf() from None
    return Response(status_code=204)
