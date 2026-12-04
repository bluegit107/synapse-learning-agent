"""자료 묶음(alembic 0021). 로직·소유권 확인은 agents/collections."""
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.agents import collections, doc_map
from app.api.deps import current_user
from app.db import get_db
from app.models import User
from app.schemas import (
    CollectionIn,
    CollectionOut,
    CollectionPatch,
    DocumentCollectionIn,
    NotebookCurriculumOut,
)

router = APIRouter()


def _not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, "not found")


@router.get("", response_model=list[CollectionOut])
def list_collections(db: Session = Depends(get_db), user: User = Depends(current_user)) -> list[CollectionOut]:
    return collections.list_collections(db, user.id)


@router.post("", response_model=CollectionOut, status_code=201)
def create_collection(req: CollectionIn, db: Session = Depends(get_db), user: User = Depends(current_user)) -> CollectionOut:
    return collections.create(db, user.id, req.name)


@router.patch("/{collection_id}", response_model=CollectionOut)
def update_collection(collection_id: UUID, req: CollectionPatch, db: Session = Depends(get_db),
                      user: User = Depends(current_user)) -> CollectionOut:
    try:
        return collections.update(db, user.id, collection_id, name=req.name, position=req.position, icon=req.icon)
    except LookupError:
        raise _not_found() from None


@router.get("/{collection_id}/curriculum", response_model=NotebookCurriculumOut)
def curriculum(collection_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)) -> NotebookCurriculumOut:
    try:
        return doc_map.notebook_curriculum(db, user.id, collection_id)
    except doc_map.NotFound:
        raise _not_found() from None


@router.delete("/{collection_id}", status_code=204)
def delete_collection(collection_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)) -> Response:
    try:
        collections.delete(db, user.id, collection_id)
    except LookupError:
        raise _not_found() from None
    return Response(status_code=204)


# 자료를 묶음으로 옮기기 — /documents/{id}/collection (문서 라우터와 같은 접두사를 쓰려고 main.py에서 따로 붙인다)
documents_router = APIRouter()


@documents_router.put("/{source_id}/collection", status_code=204)
def move_document(source_id: UUID, req: DocumentCollectionIn, db: Session = Depends(get_db),
                  user: User = Depends(current_user)) -> Response:
    try:
        collections.move_document(db, user.id, source_id, req.collection_id)
    except LookupError:
        raise _not_found() from None
    return Response(status_code=204)
