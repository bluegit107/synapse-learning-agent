"""승인 큐. LLM 판정은 llm_verdict에만, status는 여기(사용자 액션)서만 바뀐다.

실제 비즈니스 로직은 agents/curator.py에 있다 — 여기는 인증·에러 변환만 한다(계층 규칙).
"""
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.agents import concepts, curator
from app.api.deps import current_user
from app.db import get_db
from app.models import User
from app.schemas import BulkApproveRequest, RelationResolveRequest, RelationReviewOut

router = APIRouter()


@router.get("/merges")
def list_merges(
    limit: int = Query(50, ge=1, le=500), db: Session = Depends(get_db), user: User = Depends(current_user),
) -> list[dict]:
    return curator.list_pending_merges(user.id, db, limit=limit)


@router.post("/merges/{sid}/approve")
def approve_merge(sid: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict:
    try:
        return curator.apply_merge(db, sid, user.id)
    except curator.MergeSuggestionNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "merge suggestion not found") from None
    except curator.MergeSuggestionNotPending as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None


@router.post("/merges/{sid}/reject")
def reject_merge(sid: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict:
    try:
        return curator.reject_merge(db, sid, user.id)
    except curator.MergeSuggestionNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "merge suggestion not found") from None
    except curator.MergeSuggestionNotPending as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None


@router.post("/merges/bulk-approve")
def bulk_approve(
    req: BulkApproveRequest, db: Session = Depends(get_db), user: User = Depends(current_user),
) -> dict:
    """: 고신뢰 구간 일괄 승인. 개별 실패는 skipped에 담고 계속 진행한다."""
    return curator.bulk_approve(db, req.ids, user.id)


@router.get("/links")
def list_links(db: Session = Depends(get_db), user: User = Depends(current_user)) -> list[dict]:
    """위키링크 후보 생성은 이번 스코프에서 뺐다(잘라낼 순서 1번 —
    "하이라이트 UI → 텍스트 목록으로 대체"와 같은 결의 단순화). 계약은 지키되 항상 빈 목록."""
    return []


@router.get("/relations", response_model=list[RelationReviewOut])
def list_relation_reviews(
    limit: int = Query(100, ge=1, le=500), db: Session = Depends(get_db), user: User = Depends(current_user),
) -> list[RelationReviewOut]:
    """PART_OF 방향 검증 큐 — 제목 계층이 추출 방향과 반대를 시사한 관계. 목차가 명시적으로 반대면
    이미 자동으로 뒤집혔고(direction_check=flipped), 여기에는 본문 분포로만 어긋난 것이 온다."""
    return concepts.relation_reviews(db, user.id, limit)


@router.post("/relations/{rid}")
def resolve_relation_review(
    rid: UUID, req: RelationResolveRequest, db: Session = Depends(get_db), user: User = Depends(current_user),
) -> dict:
    try:
        out = concepts.resolve_relation(db, user.id, rid, req.action)
    except concepts.NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "relation not found") from None
    db.commit()
    return out
