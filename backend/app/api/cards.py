"""복습 큐와 채점. 스케줄링은 core/fsrs_service.py에 위임한다."""
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.agents import graph_view, review_hub, reviews
from app.api.deps import current_user
from app.db import get_db
from app.models import User
from app.schemas import (
    CardBatchRequest,
    CardDue,
    CardFeedbackIn,
    ConceptLearningOut,
    ReviewHubStatsOut,
    ReviewRequest,
    ReviewSessionOut,
    ScopedSessionIn,
)

router = APIRouter()


@router.get("/due", response_model=list[CardDue])
def due_cards(
    limit: int = Query(20, ge=1, le=500), db: Session = Depends(get_db), user: User = Depends(current_user),
) -> list[CardDue]:
    return reviews.due_cards(db, user.id, limit)


@router.post("/batch", response_model=list[CardDue])
def cards_batch(req: CardBatchRequest, db: Session = Depends(get_db), user: User = Depends(current_user)) -> list[CardDue]:
    """세션(코호트·고립)이 고른 카드들을 그 순서대로. /review?session=... 화면이 쓴다."""
    return reviews.cards_by_ids(db, user.id, req.ids)


@router.post("/concepts", response_model=list[ConceptLearningOut])
def card_concepts(req: CardBatchRequest, db: Session = Depends(get_db), user: User = Depends(current_user)) -> list[ConceptLearningOut]:
    """세션 카드들이 걸린 개념의 현재 학습 상태 — 세션 시작·끝에 한 번씩 불러 변화를 보여준다."""
    return graph_view.concepts_for_cards(db, user.id, req.ids)


@router.post("/{card_id}/review")
def review_card(
    card_id: UUID, req: ReviewRequest, db: Session = Depends(get_db), user: User = Depends(current_user),
) -> dict:
    try:
        return reviews.review_card(db, user.id, card_id, req.rating, req.latency_ms)
    except reviews.CardNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "card not found") from None


@router.post("/{card_id}/feedback", status_code=204)
def card_feedback(
    card_id: UUID, req: CardFeedbackIn, db: Session = Depends(get_db), user: User = Depends(current_user),
) -> Response:
    """카드 👍/👎. vote=null이면 지운다."""
    try:
        reviews.card_feedback(db, user.id, card_id, req.vote, req.reason)
    except reviews.CardNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "card not found") from None
    return Response(status_code=204)


@router.get("/stats/by-tag")
def stats_by_tag(db: Session = Depends(get_db), user: User = Depends(current_user)) -> list[dict]:
    return reviews.stats_by_tag(db, user.id)


@router.get("/stats/reviews", response_model=ReviewHubStatsOut)
def review_stats(
    days: int = Query(30, ge=7, le=365), tz: str = Query("Asia/Seoul", max_length=64),
    collection: UUID | None = None, source: UUID | None = None,
    db: Session = Depends(get_db), user: User = Depends(current_user),
) -> ReviewHubStatsOut:
    """복습 허브의 측정값 — 누적·기간 정답률, 날짜별 복습 수, 연속 일수, 카드 상태, 14일 예정, 문서별, 많이 틀린 개념."""
    return review_hub.review_stats(db, user.id, days=days, tz=tz, collection_id=collection, source_id=source)


@router.post("/sessions/scoped", response_model=ReviewSessionOut)
def session_scoped(req: ScopedSessionIn, db: Session = Depends(get_db), user: User = Depends(current_user)) -> ReviewSessionOut:
    """범위(개념·문서·단원·묶음)를 골라 여는 퀴즈 — 언제든 자유롭게. due_only면 그 범위의 오늘 복습만."""
    return review_hub.scoped_session(db, user.id, req)


@router.post("/sessions/from-cohort/{community}", response_model=ReviewSessionOut)
def session_from_cohort(
    community: int, db: Session = Depends(get_db), user: User = Depends(current_user),
) -> ReviewSessionOut:
    """노드군을 선택해 복습 세션을 연다 — 그래프 뷰의 진입점.

    일반 복습 큐(/cards/due)는 FSRS due 순서를 그대로 따르지만,
    이 세션은 사용자가 코호트를 **명시적으로 선택했을 때만** 취약도 순서를 쓴다
    (core.cohort.session_card_order). 두 경로를 섞지 않는다.
    """
    return reviews.session_from_cohort(db, user.id, community)


@router.post("/sessions/from-isolated", response_model=ReviewSessionOut)
def session_from_isolated(db: Session = Depends(get_db), user: User = Depends(current_user)) -> ReviewSessionOut:
    """고립 개념들로 세션 구성."""
    return reviews.session_from_isolated(db, user.id)


@router.get("/export/anki")
def export_anki(collection: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)) -> Response:
    """노트북 카드를 Anki 덱(.apkg)으로(11-30 스튜디오 비교 품질) — 근거 쪽은 뒷면에."""
    from urllib.parse import quote
    try:
        name, data, n = review_hub.to_apkg(db, user.id, collection)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "notebook not found") from None
    return Response(data, media_type="application/apkg",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}.apkg", "X-Card-Count": str(n)})
