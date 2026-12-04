"""노트북 수업 화면 API — 녹음·전사 조각·원문 위 필기·쪽 메모·자료 주차. 로직·소유권 확인은 agents/lecture."""
from uuid import UUID

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Response, UploadFile, status
from sqlalchemy.orm import Session

from app.agents import course_info, lecture
from app.agents.usage import UsageLimitError
from app.api.deps import consented_user, current_user
from app.db import get_db
from app.models import User
from app.schemas import (
    CourseItemOut,
    DocumentOrderIn,
    DocumentWeekIn,
    InkIn,
    InkOut,
    NoteSuggestIn,
    PageNoteIn,
    PageNoteOut,
    PageNotePatch,
    RecordingIn,
    RecordingOut,
    RecordingStopIn,
    SegmentOut,
    SegmentTranslateOut,
    TranscriptImportIn,
)

recordings_router = APIRouter()
ink_router = APIRouter()
notes_router = APIRouter()
documents_router = APIRouter()
course_router = APIRouter()
MAX_CHUNK_BYTES = 8_000_000     # 조각 하나(10~30초) 상한 — 브라우저가 보내는 webm/mp4


def _nf() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, "not found")


def _usage_limit(exc: UsageLimitError) -> HTTPException:
    return HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                         {"code": "usage_limit", "resets_at": exc.resets_at.isoformat() if exc.resets_at else None})


@recordings_router.post("", response_model=RecordingOut, status_code=201)
def start_recording(req: RecordingIn, db: Session = Depends(get_db), user: User = Depends(current_user)) -> RecordingOut:
    try:
        return lecture.start(db, user.id, req.collection_id, req.source_id, req.title)
    except LookupError:
        raise _nf() from None


@recordings_router.post("/import", response_model=RecordingOut, status_code=201)
def import_transcript(req: TranscriptImportIn, db: Session = Depends(get_db), user: User = Depends(current_user)) -> RecordingOut:
    try:
        out = lecture.import_transcript(db, user.id, req.collection_id, req.source_id, req.title, req.text)
        course_info.enqueue(user.id, out.id)   # 가져오기는 저장만 — 과금은 자동 추출 쪽에서 막는다(stop_recording 참고)
        return out
    except LookupError:
        raise _nf() from None
    except ValueError:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "empty transcript") from None


@recordings_router.get("", response_model=list[RecordingOut])
def list_recordings(collection: UUID = Query(...), db: Session = Depends(get_db), user: User = Depends(current_user)) -> list[RecordingOut]:
    try:
        return lecture.list_recordings(db, user.id, collection)
    except LookupError:
        raise _nf() from None


@recordings_router.get("/{recording_id}", response_model=RecordingOut)
def get_recording(recording_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)) -> RecordingOut:
    try:
        return lecture.get(db, user.id, recording_id)
    except LookupError:
        raise _nf() from None


@recordings_router.post("/{recording_id}/chunks", response_model=SegmentOut | None)
def add_chunk(recording_id: UUID, file: UploadFile, t_start_ms: int = Form(...), t_end_ms: int = Form(...),
              page: int | None = Form(None), source_id: UUID | None = Form(None), follow: bool = Form(False),
              db: Session = Depends(get_db), user: User = Depends(consented_user)) -> SegmentOut | None:
    # 동기 def — 전사(httpx.post, 1초 안팎)가 스레드 풀에서 돈다. async def였을 때는 녹음 중 15초마다 서버 전체가 멈췄다.
    audio = file.file.read(MAX_CHUNK_BYTES + 1)
    if len(audio) > MAX_CHUNK_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "chunk too large")
    try:
        return lecture.add_chunk(db, user.id, recording_id, audio, file.content_type or "audio/webm",
                                 t_start_ms=t_start_ms, t_end_ms=t_end_ms, page=page, source_id=source_id, follow=follow)
    except LookupError:
        raise _nf() from None
    except UsageLimitError as exc:
        raise _usage_limit(exc) from None


@recordings_router.post("/{recording_id}/stop", response_model=RecordingOut)
def stop_recording(recording_id: UUID, req: RecordingStopIn, db: Session = Depends(get_db),
                   user: User = Depends(current_user)) -> RecordingOut:
    try:
        out = lecture.stop(db, user.id, recording_id, req.duration_ms)
        # 멈춤 자체는 과금이 아니라 current_user — 한도라고 막으면 녹음이 '녹음 중'에 갇힌다.
        # 뒤의 자동 추출(bulk LLM)은 enqueue 쪽에서 동의·사용자 한도·서비스 하루 상한을 본다
        course_info.enqueue(user.id, recording_id)
        return out
    except LookupError:
        raise _nf() from None


@recordings_router.post("/{recording_id}/segments/{seq}/translate", response_model=SegmentTranslateOut)
def translate_segment(recording_id: UUID, seq: int, db: Session = Depends(get_db), user: User = Depends(consented_user)) -> SegmentTranslateOut:
    """전사 조각 하나를 한국어로(12-03) — 누를 때만, 저장하지 않음."""
    try:
        return lecture.translate_segment(db, user.id, recording_id, seq)
    except LookupError:
        raise _nf() from None
    except UsageLimitError as exc:
        raise _usage_limit(exc) from None
    except RuntimeError:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "translate failed") from None


@recordings_router.post("/{recording_id}/course-info", response_model=list[CourseItemOut])
def extract_course_info(recording_id: UUID, db: Session = Depends(get_db), user: User = Depends(consented_user)) -> list[CourseItemOut]:
    """수업 정보 다시 뽑기(예전 녹음 채우기·실패했을 때). 이미 있는 항목은 고칠 뿐 겹치지 않는다."""
    try:
        return course_info.extract_recording(db, user.id, recording_id)
    except LookupError:
        raise _nf() from None
    except UsageLimitError as exc:
        raise _usage_limit(exc) from None


@course_router.get("", response_model=list[CourseItemOut])
def list_course_items(collection: UUID | None = Query(None), db: Session = Depends(get_db),
                      user: User = Depends(current_user)) -> list[CourseItemOut]:
    return course_info.list_items(db, user.id, collection)


@course_router.delete("/{item_id}", status_code=204)
def delete_course_item(item_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)) -> Response:
    try:
        course_info.delete_item(db, user.id, item_id)
    except LookupError:
        raise _nf() from None
    return Response(status_code=204)


@recordings_router.post("/{recording_id}/notes", response_model=PageNoteOut | None)
def suggest_note(recording_id: UUID, req: NoteSuggestIn, db: Session = Depends(get_db),
                 user: User = Depends(consented_user)) -> PageNoteOut | None:
    try:
        return lecture.suggest_note(db, user.id, recording_id, req.source_id, req.page, upto_seq=req.upto_seq, cue_seq=req.cue_seq)
    except LookupError:
        raise _nf() from None
    except UsageLimitError as exc:
        raise _usage_limit(exc) from None


@ink_router.get("/{source_id}/{page}", response_model=InkOut)
def get_ink(source_id: UUID, page: int, db: Session = Depends(get_db), user: User = Depends(current_user)) -> InkOut:
    try:
        return InkOut(page=page, strokes=lecture.get_ink(db, user.id, source_id, page))
    except LookupError:
        raise _nf() from None


@ink_router.put("/{source_id}/{page}", status_code=204)
def put_ink(source_id: UUID, page: int, req: InkIn, db: Session = Depends(get_db), user: User = Depends(current_user)) -> Response:
    try:
        lecture.put_ink(db, user.id, source_id, page, req.strokes)
    except LookupError:
        raise _nf() from None
    except ValueError:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "ink too large") from None
    return Response(status_code=204)


@notes_router.get("", response_model=list[PageNoteOut])
def list_notes(source: UUID = Query(...), page: int | None = Query(None), db: Session = Depends(get_db),
               user: User = Depends(current_user)) -> list[PageNoteOut]:
    try:
        return lecture.list_notes(db, user.id, source, page)
    except LookupError:
        raise _nf() from None


@notes_router.post("", response_model=PageNoteOut, status_code=201)
def add_note(req: PageNoteIn, db: Session = Depends(get_db), user: User = Depends(current_user)) -> PageNoteOut:
    try:
        return lecture.add_note(db, user.id, req.source_id, req.page, req.x, req.y, req.text)
    except LookupError:
        raise _nf() from None


@notes_router.patch("/{note_id}", response_model=PageNoteOut)
def update_note(note_id: UUID, req: PageNotePatch, db: Session = Depends(get_db), user: User = Depends(current_user)) -> PageNoteOut:
    try:
        return lecture.update_note(db, user.id, note_id, x=req.x, y=req.y, text=req.text)
    except LookupError:
        raise _nf() from None


@notes_router.delete("/{note_id}", status_code=204)
def delete_note(note_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)) -> Response:
    try:
        lecture.delete_note(db, user.id, note_id)
    except LookupError:
        raise _nf() from None
    return Response(status_code=204)


@documents_router.put("/order", status_code=204)
def set_order(req: DocumentOrderIn, db: Session = Depends(get_db), user: User = Depends(current_user)) -> Response:
    try:
        lecture.set_order(db, user.id, req.source_ids)
    except LookupError:
        raise _nf() from None
    return Response(status_code=204)


@documents_router.put("/{source_id}/week", status_code=204)
def set_week(source_id: UUID, req: DocumentWeekIn, db: Session = Depends(get_db), user: User = Depends(current_user)) -> Response:
    try:
        lecture.set_week(db, user.id, source_id, req.week)
    except LookupError:
        raise _nf() from None
    return Response(status_code=204)
