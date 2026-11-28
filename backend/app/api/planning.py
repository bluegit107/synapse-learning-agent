"""할 일·마일스톤·학습 보조. 계산·소유권 확인은 agents/planning."""
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.agents import planning
from app.api.deps import current_user
from app.db import get_db
from app.models import User
from app.schemas import (
    LearningAssistOut,
    MilestoneIn,
    MilestoneOut,
    MilestonePatch,
    PlanSuggestionOut,
    TaskIn,
    TaskOut,
    TaskPatch,
)

tasks_router = APIRouter()
milestones_router = APIRouter()
planning_router = APIRouter()


def _bad_link(exc: planning.BadLink) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc))


@tasks_router.get("", response_model=list[TaskOut])
def list_tasks(db: Session = Depends(get_db), user: User = Depends(current_user)) -> list[TaskOut]:
    return planning.list_tasks(db, user.id)


@tasks_router.post("", response_model=TaskOut, status_code=201)
def create_task(req: TaskIn, db: Session = Depends(get_db), user: User = Depends(current_user)) -> TaskOut:
    try:
        out = planning.create_task(db, user.id, req)
    except planning.BadLink as exc:
        raise _bad_link(exc) from None
    db.commit()
    return out


@tasks_router.patch("/{task_id}", response_model=TaskOut)
def update_task(task_id: UUID, req: TaskPatch, db: Session = Depends(get_db), user: User = Depends(current_user)) -> TaskOut:
    try:
        out = planning.update_task(db, user.id, task_id, req)
    except planning.NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "task not found") from None
    except planning.BadLink as exc:
        raise _bad_link(exc) from None
    db.commit()
    return out


@tasks_router.delete("/{task_id}", status_code=204)
def delete_task(task_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)) -> None:
    try:
        planning.delete_task(db, user.id, task_id)
    except planning.NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "task not found") from None
    db.commit()


@milestones_router.get("", response_model=list[MilestoneOut])
def list_milestones(db: Session = Depends(get_db), user: User = Depends(current_user)) -> list[MilestoneOut]:
    return planning.list_milestones(db, user.id)


@milestones_router.post("", response_model=MilestoneOut, status_code=201)
def create_milestone(req: MilestoneIn, db: Session = Depends(get_db), user: User = Depends(current_user)) -> MilestoneOut:
    try:
        out = planning.create_milestone(db, user.id, req)
    except planning.BadLink as exc:
        raise _bad_link(exc) from None
    db.commit()
    return out


@milestones_router.patch("/{milestone_id}", response_model=MilestoneOut)
def update_milestone(
    milestone_id: UUID, req: MilestonePatch, db: Session = Depends(get_db), user: User = Depends(current_user),
) -> MilestoneOut:
    try:
        out = planning.update_milestone(db, user.id, milestone_id, req)
    except planning.NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "milestone not found") from None
    except planning.BadLink as exc:
        raise _bad_link(exc) from None
    db.commit()
    return out


@milestones_router.delete("/{milestone_id}", status_code=204)
def delete_milestone(milestone_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)) -> None:
    try:
        planning.delete_milestone(db, user.id, milestone_id)
    except planning.NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "milestone not found") from None
    db.commit()


@planning_router.get("/learning", response_model=LearningAssistOut)
def learning_assist(
    tz: str = Query(planning.DEFAULT_TZ, max_length=64, description="IANA 시간대(브라우저 Intl) — 오늘·날짜별 묶음 기준"),
    days: int = Query(21, ge=1, le=120),
    db: Session = Depends(get_db), user: User = Depends(current_user),
) -> LearningAssistOut:
    """학습 보조: 오늘 복습·날짜별 복습 예보·마일스톤(시험 범위) 준비도·취약 주제. 사용자의 할 일과 섞지 않는다."""
    return planning.learning_assist(db, user.id, tz=tz, days=days)


@planning_router.post("/milestones/{milestone_id}/plan", response_model=PlanSuggestionOut, status_code=201)
def exam_plan(
    milestone_id: UUID,
    tz: str = Query(planning.DEFAULT_TZ, max_length=64),
    db: Session = Depends(get_db), user: User = Depends(current_user),
) -> PlanSuggestionOut:
    """시험까지 날짜별 공부 계획을 **제안**으로(코드가 짬, LLM 없음 — P0-2). 할 일은 제안을 승인해야 생긴다."""
    try:
        out = planning.exam_plan_suggestion(db, user.id, milestone_id, tz=tz)
    except planning.NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "milestone not found") from None
    except planning.NoScope as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    db.commit()
    return out


# --- 제안 큐(0040) — 에이전트가 낸 제안을 사용자가 승인·무시한다(HITL). 승인만이 할 일을 만든다 ---------------

@planning_router.get("/suggestions", response_model=list[PlanSuggestionOut])
def list_suggestions(
    status_: str | None = Query("pending", alias="status", pattern="^(pending|applied|dismissed|expired)$"),
    db: Session = Depends(get_db), user: User = Depends(current_user),
) -> list[PlanSuggestionOut]:
    return planning.list_suggestions(db, user.id, status_)


def _decide(fn, suggestion_id: UUID, db: Session, user: User) -> PlanSuggestionOut:
    try:
        out = fn(db, user.id, suggestion_id)
    except planning.NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "suggestion not found") from None
    except planning.NotPending as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, f"이미 처리된 제안입니다({exc})") from None
    db.commit()
    return out


@planning_router.post("/suggestions/{suggestion_id}/apply", response_model=PlanSuggestionOut)
def apply_suggestion(suggestion_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)) -> PlanSuggestionOut:
    return _decide(planning.apply_suggestion, suggestion_id, db, user)


@planning_router.post("/suggestions/{suggestion_id}/dismiss", response_model=PlanSuggestionOut)
def dismiss_suggestion(suggestion_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)) -> PlanSuggestionOut:
    return _decide(planning.dismiss_suggestion, suggestion_id, db, user)
