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


@router.get("/{doc_id}/docx")
def export_docx(doc_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)) -> Response:
    """Word 내보내기(11-30 스튜디오 비교 품질) — NotebookLM 보고서처럼 문서로 가져간다."""
    from urllib.parse import quote
    try:
        title, data = studio.to_docx(db, user.id, doc_id)
    except LookupError:
        raise _nf() from None
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(title)}.docx"})


@router.get("/{doc_id}/audio")
def get_audio(doc_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """오디오 개요 mp3(11-30) — 주인만."""
    from fastapi.responses import FileResponse
    try:
        path = studio.audio_file(db, user.id, doc_id)
    except LookupError:
        raise _nf() from None
    return FileResponse(path, media_type="audio/mpeg")


@router.get("/{doc_id}/slides/{n}")
def get_slide(doc_id: UUID, n: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """슬라이드 n장(SVG, 1부터) — 주인만."""
    from fastapi.responses import FileResponse
    try:
        path = studio.slide_svg(db, user.id, doc_id, n)
    except LookupError:
        raise _nf() from None
    return FileResponse(path, media_type="image/svg+xml")


@router.get("/{doc_id}/asset/{name}")
def get_asset(doc_id: UUID, name: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """내려받기 파일(deck.pdf · deck.pptx · video.mp4) — 주인만."""
    from fastapi.responses import FileResponse
    try:
        path, media = studio.asset(db, user.id, doc_id, name)
    except LookupError:
        raise _nf() from None
    return FileResponse(path, media_type=media)


@router.delete("/{doc_id}", status_code=204)
def delete_doc(doc_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)) -> Response:
    try:
        studio.delete(db, user.id, doc_id)
    except LookupError:
        raise _nf() from None
    return Response(status_code=204)
