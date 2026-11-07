"""업로드/인제스천 + 문서·원자문서 조회 ."""
import hashlib
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agents import concept_review, concepts, doc_delete, doc_map
from app.agents._shared import default_embedding_provider
from app.agents.pipeline import enqueue_continue, enqueue_upload, is_active
from app.agents.usage import UsageLimitError, ensure_budget
from app.api.deps import consented_user, current_user
from app.config import get_settings
from app.core.parsing import SUPPORTED_TYPES
from app.db import get_db
from app.models import (
    AtomicDocument,
    AtomicDocumentTag,
    Card,
    DocumentSection,
    Entity,
    Mention,
    SourceDocument,
    Tag,
    User,
)
from app.schemas import (
    AtomicCardOut,
    AtomicDetailOut,
    AtomicEntityOut,
    AtomicSummaryOut,
    ConceptCandidateOut,
    ConceptReviewAddRequest,
    ConceptReviewEditRequest,
    ConceptReviewLogOut,
    ConceptReviewOut,
    ConceptSuggestionOut,
    ConfirmRequest,
    DocumentMapOut,
    DocumentStructureOut,
    DocumentTextOut,
    ProfileRequest,
    PromoteRequest,
    SourceDocumentOut,
    UploadResponse,
)

router = APIRouter()
atomics_router = APIRouter()


# 업로드 상한. 교재 PDF 한 권 정도는 들어가고, 메모리에 통째로 읽어도 서버가 버티는 크기.
MAX_UPLOAD_BYTES = 20 * 1024 * 1024


@router.post("", response_model=UploadResponse)
def upload(
    file: UploadFile,
    db: Session = Depends(get_db),
    user: User = Depends(consented_user),
) -> UploadResponse:
    """멱등 업로드: 같은 내용은 두 번 인제스천하지 않는다(C8).

    동기 def로 둔다 — 핸들러 안의 DB 호출이 전부 동기라 async def면 이벤트 루프를 막는다(FastAPI가
    동기 핸들러는 스레드풀에서 돌린다). 같은 파일을 다시 올렸는데 이전 처리가 실패했거나(failed)
    멈춰 있으면(오래된 pending) 새로 처리한다 — 그렇지 않으면 사용자가 영영 복구할 방법이 없다.
    """
    settings = get_settings()
    filename = file.filename or "untitled"
    file_type = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if file_type not in SUPPORTED_TYPES:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            f"지원하지 않는 파일 형식입니다: .{file_type or '?'} (지원: {', '.join(sorted(SUPPORTED_TYPES))})",
        )
    raw = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "파일이 20MB를 넘습니다")
    if not raw:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "빈 파일입니다")
    digest = hashlib.sha256(raw).hexdigest()

    existing = db.scalar(
        select(SourceDocument).where(
            SourceDocument.user_id == user.id,
            SourceDocument.content_hash == digest,
        )
    )
    if existing:
        # 이 프로세스에서 처리 중이 아닌데 pending/indexing이면 멈춘 것(처리 스레드 예외 등) — 이어서 한다.
        # 기동 시 resume_unfinished가 재시작 케이스를 이미 처리하므로, 여기는 그 밖의 경우를 위한 수동 복구 경로다.
        if existing.status in ("failed", "cancelled") or (existing.status == "pending" and not is_active(existing.id)):
            # 구조 단계부터 다시 — 이미 기록된 청크(원자문서)는 progress로 건너뛰므로 비용을 다시 쓰지 않는다
            existing.status = "pending"
            existing.error = None
            db.commit()
            enqueue_upload(existing.id)
            return UploadResponse(source_id=existing.id, deduplicated=False, status=existing.status)
        if existing.status == "indexing" and not is_active(existing.id):
            # 심층 처리 도중 멈췄다 → 이어서(멱등: 끝난 청크·배치·카드는 건너뛴다)
            enqueue_continue(existing.id)
            return UploadResponse(source_id=existing.id, deduplicated=False, status=existing.status)
        return UploadResponse(source_id=existing.id, deduplicated=True, status=existing.status)

    dest = Path(settings.storage_dir) / digest
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(raw)

    doc = SourceDocument(
        user_id=user.id,
        filename=filename[:255],
        file_type=file_type,
        content_hash=digest,
        storage_path=str(dest),
    )
    db.add(doc)
    try:
        db.commit()
    except IntegrityError:
        # 같은 파일을 동시에 두 번 올리면 uq_source_user_hash에 걸린다 — 500 대신 먼저 들어간 행을 돌려준다(코드 리뷰 2026-10-12)
        db.rollback()
        first = db.scalar(select(SourceDocument).where(SourceDocument.user_id == user.id, SourceDocument.content_hash == digest))
        if first is None:
            raise
        return UploadResponse(source_id=first.id, deduplicated=True, status=first.status)

    # 작업 큐(요청 연결과 분리)로 넘긴다. process_upload는 자체 DB 세션을 연다 — 요청 스코프 세션(db)은
    # 응답 반환과 함께 닫히므로 재사용하면 안 된다.
    enqueue_upload(doc.id)
    return UploadResponse(source_id=doc.id, deduplicated=False, status=doc.status)


@router.get("", response_model=list[SourceDocumentOut])
def list_documents(db: Session = Depends(get_db), user: User = Depends(current_user)) -> list[SourceDocumentOut]:
    rows = db.execute(
        select(
            SourceDocument, func.count(AtomicDocument.id).label("atomic_count"),
        )
        .outerjoin(AtomicDocument, AtomicDocument.source_id == SourceDocument.id)
        .where(SourceDocument.user_id == user.id)
        .group_by(SourceDocument.id)
        .order_by(SourceDocument.created_at.desc())
    ).all()
    section_counts = dict(db.execute(
        select(DocumentSection.source_id, func.count()).where(DocumentSection.user_id == user.id)
        .group_by(DocumentSection.source_id)
    ).all())
    # 처리 중인 문서가 있을 때만 과거 속도를 한 번 조회해 남은 시간을 붙인다
    speed = concepts.processing_speed(db, user.id) if any(doc.status == "indexing" for doc, _ in rows) else None
    # "개념 N"은 처리 때 기록한 progress.concepts인데, 그 기록이 없는 자료(시드·옛 데이터)는 0으로 보였다 —
    # 학습 지도(doc_map)와 같은 기준(자료 원자문서가 언급하는 개념 수)으로 채운다
    mentioned = dict(db.execute(
        select(AtomicDocument.source_id, func.count(func.distinct(Mention.entity_id)))
        .join(Mention, Mention.atomic_id == AtomicDocument.id)
        .where(AtomicDocument.user_id == user.id).group_by(AtomicDocument.source_id)
    ).all())
    return [
        SourceDocumentOut(
            id=doc.id, filename=doc.filename, status=doc.status, lang=doc.lang,
            created_at=doc.created_at, atomic_count=count, error=doc.error,
            progress=_with_concepts(_progress(doc, speed), mentioned.get(doc.id, 0)), estimate=doc.estimate, warning=doc.warning,
            section_count=section_counts.get(doc.id, 0), promotion_threshold=doc.promotion_threshold,
            file_type=doc.file_type, page_count=doc.page_count,
            profile=doc.profile, profile_confidence=doc.profile_confidence, profile_source=doc.profile_source,
            collection_id=doc.collection_id, doc_profile=doc.doc_profile, week=doc.week, position=doc.position,
        )
        for doc, count in rows
    ]


@router.get("/{source_id}/structure", response_model=DocumentStructureOut)
def document_structure(
    source_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user),
) -> DocumentStructureOut:
    """업로드 직후(LLM 전)부터 보이는 목차 스켈레톤. 섹션별 원자문서·개념 수는 처리되는 대로 늘어난다."""
    try:
        return concepts.structure(db, user.id, source_id)
    except concepts.NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "document not found") from None


_MEDIA = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "txt": "text/plain; charset=utf-8", "md": "text/markdown; charset=utf-8", "markdown": "text/markdown; charset=utf-8",
}


@router.get("/{source_id}/file")
def document_file(source_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)) -> FileResponse:
    """원본 파일(뷰어). 본인 문서만 — 남의 문서 id면 있는지조차 알려주지 않는다(404)."""
    try:
        path, source = doc_map.stored_file(db, user.id, source_id)
    except doc_map.NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "document not found") from None
    return FileResponse(
        path, media_type=_MEDIA.get(source.file_type, "application/octet-stream"),
        filename=source.filename, content_disposition_type="inline",
        headers={"Cache-Control": "private, max-age=3600"},
    )


@router.get("/{source_id}/text", response_model=DocumentTextOut)
def document_text(source_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)) -> DocumentTextOut:
    """PDF가 아닌 문서의 원문 보기 — 파싱한 마크다운(LLM 없음)."""
    try:
        return doc_map.document_text(db, user.id, source_id)
    except doc_map.NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "document not found") from None


@router.get("/{source_id}/map", response_model=DocumentMapOut)
def document_learning_map(
    source_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user),
) -> DocumentMapOut:
    """문서별 학습 지도 — 선수 순서로 엮은 개념 묶음 + 핵심 설명(원자문서 첫 문장) + 원문 쪽(LLM 없음)."""
    try:
        return doc_map.document_map(db, user.id, source_id)
    except doc_map.NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "document not found") from None


# --- 개념 검수 — 사람이 골격 개념을 고친다(HITL). LLM 없음 ---
_REVIEW_STATUS = {"not_found": status.HTTP_404_NOT_FOUND, "conflict": status.HTTP_409_CONFLICT,
                  "unavailable": status.HTTP_409_CONFLICT, "invalid": status.HTTP_422_UNPROCESSABLE_CONTENT}


def _review_call(fn, *args):
    try:
        return fn(*args)
    except doc_map.NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "document not found") from None
    except concept_review.ReviewError as exc:
        raise HTTPException(_REVIEW_STATUS.get(exc.code, status.HTTP_422_UNPROCESSABLE_CONTENT), str(exc)) from None


@router.get("/{source_id}/review", response_model=ConceptReviewOut)
def get_concept_review(source_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)) -> ConceptReviewOut:
    """검수 화면 — 골격 개념 전부(뺀 것 포함) + 채택률."""
    return _review_call(concept_review.review, db, user.id, source_id)


@router.patch("/{source_id}/review/concepts/{cid}", response_model=ConceptReviewOut)
def edit_concept(source_id: UUID, cid: str, req: ConceptReviewEditRequest, db: Session = Depends(get_db),
                 user: User = Depends(current_user)) -> ConceptReviewOut:
    """개념 하나 고치기 — 이름·설명·빼기/되살리기·묶음 옮기기·확인함. 고친 뒤 지도·그래프를 다시 반영한다."""
    return _review_call(concept_review.edit, db, user.id, source_id, cid, req)


@router.post("/{source_id}/review/concepts", response_model=ConceptReviewOut)
def add_concept(source_id: UUID, req: ConceptReviewAddRequest, db: Session = Depends(get_db),
                user: User = Depends(current_user)) -> ConceptReviewOut:
    """개념 더하기 — 문서에 그 이름이 나와야 한다(근거 원자문서가 없으면 422)."""
    return _review_call(concept_review.add, db, user.id, source_id, req)


@router.get("/{source_id}/review/suggestions", response_model=list[ConceptSuggestionOut])
def concept_review_suggestions(source_id: UUID, db: Session = Depends(get_db),
                               user: User = Depends(current_user)) -> list[ConceptSuggestionOut]:
    """개념 추가 후보 — 이미 저장된 후보 집계로 순위만 매긴다(LLM 0). 추가는 POST …/review/concepts."""
    return _review_call(concept_review.suggestions, db, user.id, source_id)


@router.get("/{source_id}/review/history", response_model=list[ConceptReviewLogOut])
def concept_review_history(source_id: UUID, db: Session = Depends(get_db),
                           user: User = Depends(current_user)) -> list[ConceptReviewLogOut]:
    """검수 기록(감사 추적) — 최근 것부터 100건."""
    return _review_call(concept_review.history, db, user.id, source_id)


@router.patch("/{source_id}/profile")
def set_document_profile(
    source_id: UUID, req: ProfileRequest, db: Session = Depends(get_db), user: User = Depends(current_user),
) -> dict:
    """자료 유형을 사용자가 고친다 — 이후 판별이 덮어쓰지 않는다. 비용 없음."""
    try:
        source = doc_map.owned_source(db, user.id, source_id)
    except doc_map.NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "document not found") from None
    source.profile, source.profile_confidence, source.profile_source = req.profile, 1.0, "user"
    db.commit()
    return {"profile": source.profile, "profile_source": "user"}


@router.post("/{source_id}/confirm", response_model=SourceDocumentOut)
def confirm_document(
    source_id: UUID, req: ConfirmRequest, db: Session = Depends(get_db), user: User = Depends(consented_user),
) -> SourceDocumentOut:
    """과금 전 확인 → 심층 처리 시작. 승격 임계치 변경·핵심 개념 수동 지정을 함께 받는다.
    사용량 한도에 이미 닿았으면 시작하지 않는다 — 실측(2026-11-01)에서 처리는 한도를 보지 않아 창을 넘겼다."""
    try:
        ensure_budget(db, user.id)
    except UsageLimitError as exc:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                            {"code": "usage_limit", "resets_at": exc.resets_at.isoformat() if exc.resets_at else None}) from None
    try:
        doc = concepts.confirm(db, user.id, source_id, req.promotion_threshold, req.pinned_concepts)
    except concepts.NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "document not found") from None
    except concepts.InvalidState as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    db.commit()
    enqueue_continue(doc.id)
    return _doc_out(db, doc)


@router.post("/{source_id}/cancel", response_model=SourceDocumentOut)
def cancel_document(
    source_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user),
) -> SourceDocumentOut:
    try:
        doc = concepts.cancel(db, user.id, source_id)
    except concepts.NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "document not found") from None
    except concepts.InvalidState as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    db.commit()
    return _doc_out(db, doc)


@router.delete("/{source_id}", status_code=204)
def delete_document(source_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)) -> Response:
    """자료와 거기서 나온 원자문서·카드·복습 기록·이 자료에만 있던 개념을 지운다(되돌릴 수 없다)."""
    try:
        doc_delete.delete_document(db, user.id, source_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "document not found") from None
    except doc_delete.Busy as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    return Response(status_code=204)


@router.get("/{source_id}/concepts", response_model=list[ConceptCandidateOut])
def document_concepts(
    source_id: UUID,
    promoted: bool | None = None,
    limit: int = Query(100, ge=1, le=1000),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> list[ConceptCandidateOut]:
    """이 문서의 후보 개념(승격 여부·빈도·제목 등장). promoted=false로 수동 지정할 후보를 고른다."""
    try:
        return concepts.candidates(db, user.id, source_id, promoted=promoted, limit=limit)
    except concepts.NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "document not found") from None


@router.post("/concepts/promote")
def promote_concept(req: PromoteRequest, db: Session = Depends(get_db), user: User = Depends(consented_user)) -> dict:
    """후보를 핵심 개념으로 수동 지정(즉시 승격). 대상 아님 — 병합·링크가 아니라 새 노드 생성이다."""
    try:
        entity = concepts.promote_now(db, user.id, req.norm_key, default_embedding_provider().embed)
    except concepts.NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "concept candidate not found") from None
    db.commit()
    return {"entity_id": str(entity.id), "name": entity.name}


def _doc_out(db: Session, doc: SourceDocument) -> SourceDocumentOut:
    count = db.scalar(select(func.count()).select_from(AtomicDocument).where(AtomicDocument.source_id == doc.id)) or 0
    sections = db.scalar(select(func.count()).select_from(DocumentSection).where(DocumentSection.source_id == doc.id)) or 0
    return SourceDocumentOut(
        id=doc.id, filename=doc.filename, status=doc.status, lang=doc.lang, created_at=doc.created_at,
        atomic_count=count, error=doc.error,
        progress=_progress(doc, concepts.processing_speed(db, doc.user_id) if doc.status == "indexing" else None),
        estimate=doc.estimate, warning=doc.warning, section_count=sections, promotion_threshold=doc.promotion_threshold,
        doc_profile=doc.doc_profile, collection_id=doc.collection_id, week=doc.week, position=doc.position,
    )


def _with_concepts(p, mentioned: int):
    return p if p.concepts else p.model_copy(update={"concepts": mentioned})


def _progress(doc: SourceDocument, speed):
    p = concepts.progress_of(doc)
    return concepts.with_estimate(p, speed) if speed is not None and doc.status == "indexing" else p


@router.get("/{source_id}/atomics", response_model=list[AtomicSummaryOut])
def list_atomics(
    source_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user),
) -> list[AtomicSummaryOut]:
    source = db.get(SourceDocument, source_id)
    if source is None or source.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "document not found")

    atomics = db.scalars(
        select(AtomicDocument).where(AtomicDocument.source_id == source_id)
        .order_by(AtomicDocument.order_in_source)
    ).all()
    tag_rows = db.execute(
        select(AtomicDocumentTag.atomic_id, Tag.name)
        .join(Tag, Tag.id == AtomicDocumentTag.tag_id)
        .where(AtomicDocumentTag.atomic_id.in_([a.id for a in atomics]))
    ).all() if atomics else []
    tags_by_atomic: dict[UUID, list[str]] = {}
    for atomic_id, tag_name in tag_rows:
        tags_by_atomic.setdefault(atomic_id, []).append(tag_name)

    return [
        AtomicSummaryOut(
            id=a.id, title=a.title, body_md=a.body_md, order_in_source=a.order_in_source,
            tags=tags_by_atomic.get(a.id, []), page=None if a.page_start is None else a.page_start + 1,
        )
        for a in atomics
    ]


@atomics_router.get("/{atomic_id}", response_model=AtomicDetailOut)
def get_atomic(
    atomic_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user),
) -> AtomicDetailOut:
    atomic = db.get(AtomicDocument, atomic_id)
    if atomic is None or atomic.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "atomic document not found")

    tag_names = [
        row[0] for row in db.execute(
            select(Tag.name).join(AtomicDocumentTag, AtomicDocumentTag.tag_id == Tag.id)
            .where(AtomicDocumentTag.atomic_id == atomic_id)
        ).all()
    ]
    entities = db.execute(
        select(Entity).join(Mention, Mention.entity_id == Entity.id).where(Mention.atomic_id == atomic_id)
    ).scalars().all()
    cards = db.scalars(select(Card).where(Card.atomic_id == atomic_id)).all()
    source = db.get(SourceDocument, atomic.source_id)
    section = db.get(DocumentSection, atomic.section_id) if atomic.section_id else None

    return AtomicDetailOut(
        source_id=atomic.source_id, source_filename=source.filename if source else None,
        section_path=list(section.path) if section else [],
        page=None if atomic.page_start is None else atomic.page_start + 1, anchor_text=atomic.anchor_text,
        id=atomic.id, title=atomic.title, body_md=atomic.body_md, tags=tag_names,
        entities=[AtomicEntityOut(id=e.id, name=e.name, entity_type=e.entity_type) for e in entities],
        cards=[
            AtomicCardOut(id=c.id, card_type=c.card_type, question=c.question, due=c.due, state=c.state)
            for c in cards
        ],
    )
