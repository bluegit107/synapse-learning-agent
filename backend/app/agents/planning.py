"""할 일·마일스톤·학습 보조 조회 조립. 계산은 core/planning, 여기서는 DB와 소유권만.

모든 조회·변경은 user_id로 한정한다. 연결 id(마일스톤·문서·개념)는 같은 사용자 것인지 확인한다 — 남의 문서 id를 걸어
제목을 알아내는 경로(IDOR)를 막는다.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import UTC, date, datetime, time
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agents import doc_map, graph_view, reviews
from app.core import cohort as cohort_core
from app.core import exam_plan, planning
from app.core.fsrs_service import CardState, retrievability
from app.models import (
    AtomicDocument,
    Card,
    Collection,
    Entity,
    Milestone,
    PlanSuggestion,
    SourceDocument,
    Task,
)
from app.schemas import (
    ForecastDayOut,
    LearningAssistOut,
    MilestoneIn,
    MilestoneOut,
    MilestonePatch,
    PlanOpOut,
    PlanSuggestionOut,
    ReadinessOut,
    TaskIn,
    TaskLinkOut,
    TaskOut,
    TaskPatch,
    WeakTopicOut,
)

DEFAULT_TZ = "Asia/Seoul"


class NotFound(LookupError):
    pass


class BadLink(ValueError):
    pass


class NotPending(ValueError):
    """이미 승인·무시된 제안 — 다시 결정할 수 없다."""


def local_today(tz: str) -> tuple[date, str]:
    try:
        zone = ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError):
        tz, zone = DEFAULT_TZ, ZoneInfo(DEFAULT_TZ)
    return datetime.now(zone).date(), tz


# --- 할 일 ------------------------------------------------------------------------------------------

def _check_links(db: Session, user_id: UUID, milestone_id, source_id, entity_id, collection_id=None) -> None:
    for model, value in ((Milestone, milestone_id), (SourceDocument, source_id), (Entity, entity_id),
                         (Collection, collection_id)):
        if value is None:
            continue
        row = db.get(model, value)
        if row is None or row.user_id != user_id:
            raise BadLink(f"{model.__tablename__} not found")


def _bottom_position(db: Session, user_id: UUID, status: str) -> float:
    top = db.scalar(select(func.max(Task.position)).where(Task.user_id == user_id, Task.status == status))
    return planning.position_between(top, None)


def _task_out(db: Session, t: Task, *, states: dict[UUID, str] | None = None, spawned: UUID | None = None) -> TaskOut:
    source = entity = None
    if t.source_id:
        doc = db.get(SourceDocument, t.source_id)
        if doc:
            source = TaskLinkOut(id=doc.id, name=doc.filename)
    if t.entity_id:
        ent = db.get(Entity, t.entity_id)
        if ent:
            entity = TaskLinkOut(id=ent.id, name=ent.name, state=(states or {}).get(ent.id))
    return TaskOut(
        id=t.id, title=t.title, notes=t.notes, status=t.status, priority=t.priority, start_date=t.start_date,
        due_date=t.due_date, due_time=t.due_time, position=t.position, tags=list(t.tags or []),
        checklist=list(t.checklist or []), recurrence=t.recurrence, milestone_id=t.milestone_id,
        collection_id=t.collection_id, source=source, entity=entity, completed_at=t.completed_at, created_at=t.created_at, spawned_id=spawned,
        origin=t.origin or "user",
    )


def _concept_states(db: Session, user_id: UUID, entity_ids: set[UUID]) -> dict[UUID, str]:
    """할 일에 걸린 개념의 현재 학습 상태(그래프 노드와 같은 계산). 걸린 개념이 없으면 그래프를 읽지 않는다."""
    if not entity_ids:
        return {}
    nodes = graph_view._load_nodes(db, user_id)
    return {e: nodes[e].learning.state for e in entity_ids if e in nodes}


def list_tasks(db: Session, user_id: UUID) -> list[TaskOut]:
    rows = db.scalars(select(Task).where(Task.user_id == user_id).order_by(Task.status, Task.position)).all()
    states = _concept_states(db, user_id, {t.entity_id for t in rows if t.entity_id})
    return [_task_out(db, t, states=states) for t in rows]


def create_task(db: Session, user_id: UUID, req: TaskIn) -> TaskOut:
    _check_links(db, user_id, req.milestone_id, req.source_id, req.entity_id, req.collection_id)
    t = Task(
        user_id=user_id, title=req.title.strip(), notes=req.notes, status=req.status, priority=req.priority,
        start_date=req.start_date, due_date=req.due_date, due_time=req.due_time,
        position=_bottom_position(db, user_id, req.status), tags=_clean_tags(req.tags),
        checklist=[c.model_dump() for c in req.checklist], recurrence=req.recurrence,
        milestone_id=req.milestone_id, source_id=req.source_id, entity_id=req.entity_id,
        collection_id=req.collection_id or _milestone_course(db, req.milestone_id),
        completed_at=datetime.now(UTC) if req.status == "done" else None,
    )
    db.add(t)
    db.flush()
    return _task_out(db, t, states=_concept_states(db, user_id, {t.entity_id} if t.entity_id else set()))


def _clean_tags(tags: list[str]) -> list[str]:
    out: list[str] = []
    for tag in tags:
        tag = tag.strip().lstrip("#")[:40]
        if tag and tag not in out:
            out.append(tag)
    return out


def _owned_task(db: Session, user_id: UUID, task_id: UUID) -> Task:
    t = db.get(Task, task_id)
    if t is None or t.user_id != user_id:
        raise NotFound("task not found")
    return t


def update_task(db: Session, user_id: UUID, task_id: UUID, req: TaskPatch) -> TaskOut:
    t = _owned_task(db, user_id, task_id)
    fields = req.model_fields_set
    _check_links(
        db, user_id,
        req.milestone_id if "milestone_id" in fields else None,
        req.source_id if "source_id" in fields else None,
        req.entity_id if "entity_id" in fields else None,
        req.collection_id if "collection_id" in fields else None,
    )
    was_done = t.status == "done"
    for name in ("title", "notes", "priority", "start_date", "due_date", "due_time", "recurrence",
                 "milestone_id", "source_id", "entity_id", "collection_id"):
        if name in fields:
            value = getattr(req, name)
            if name == "title" and value is None:
                continue   # 제목은 비울 수 없다
            if name == "priority" and value is None:
                value = 0
            setattr(t, name, value.strip() if name == "title" else value)
    if "tags" in fields:
        t.tags = _clean_tags(req.tags or [])
    if "checklist" in fields:
        t.checklist = [c.model_dump() for c in (req.checklist or [])]
    if "status" in fields and req.status and req.status != t.status:
        t.status = req.status
        if "position" not in fields:
            t.position = _bottom_position(db, user_id, req.status)   # 다른 칸으로 옮기면 그 칸 맨 아래
    if "position" in fields and req.position is not None:
        t.position = req.position

    spawned = None
    if t.status == "done" and not was_done:
        t.completed_at = datetime.now(UTC)
        spawned = _spawn_next(db, t)
    elif t.status != "done":
        t.completed_at = None
    db.flush()
    return _task_out(db, t, states=_concept_states(db, user_id, {t.entity_id} if t.entity_id else set()),
                     spawned=spawned)


def _spawn_next(db: Session, t: Task) -> UUID | None:
    """반복 할 일을 끝내면 다음 회차를 새 할 일로 만든다(Todoist식 — 끝낸 기록은 남는다). 마감일이 없으면 만들지 않는다."""
    if not t.recurrence or t.due_date is None:
        return None
    nxt_due = planning.next_occurrence(t.due_date, t.recurrence)
    shift = nxt_due - t.due_date
    nxt = Task(
        user_id=t.user_id, title=t.title, notes=t.notes, status="todo", priority=t.priority,
        start_date=t.start_date + shift if t.start_date else None, due_date=nxt_due, due_time=t.due_time,
        position=_bottom_position(db, t.user_id, "todo"), tags=list(t.tags or []),
        checklist=[{**c, "done": False} for c in (t.checklist or [])], recurrence=t.recurrence,
        milestone_id=t.milestone_id, source_id=t.source_id, entity_id=t.entity_id, collection_id=t.collection_id,
    )
    db.add(nxt)
    db.flush()
    t.recurrence = None   # 반복은 새 회차가 이어받는다 — 끝낸 것을 되돌려도 두 번 생기지 않게
    return nxt.id


def delete_task(db: Session, user_id: UUID, task_id: UUID) -> None:
    db.delete(_owned_task(db, user_id, task_id))


# --- 마일스톤 ---------------------------------------------------------------------------------------

def _hhmm(value: str | None) -> time | None:
    return time.fromisoformat(value) if value else None


def _owned_sources(db: Session, user_id: UUID, ids: list[UUID]) -> list[UUID]:
    if not ids:
        return []
    owned = set(db.scalars(select(SourceDocument.id).where(SourceDocument.id.in_(ids), SourceDocument.user_id == user_id)))
    if len(owned) != len(set(ids)):
        raise BadLink("source_documents not found")
    return list(dict.fromkeys(ids))


def _milestone_course(db: Session, milestone_id: UUID | None) -> UUID | None:
    """마일스톤에 거는 할 일은 과목을 따로 안 골라도 그 마일스톤의 과목을 따른다(과목별 묶음에서 빠지지 않게)."""
    if milestone_id is None:
        return None
    m = db.get(Milestone, milestone_id)
    return m.collection_id if m else None


def _owned_collection(db: Session, user_id: UUID, collection_id: UUID | None) -> UUID | None:
    if collection_id is None:
        return None
    col = db.get(Collection, collection_id)
    if col is None or col.user_id != user_id:
        raise BadLink("collections not found")
    return col.id


def _milestone_out(m: Milestone, counts: dict[UUID, tuple[int, int]]) -> MilestoneOut:
    total, done = counts.get(m.id, (0, 0))
    return MilestoneOut(id=m.id, title=m.title, kind=m.kind, date=m.date,
                        start_time=m.start_time.strftime("%H:%M") if m.start_time else None, notes=m.notes,
                        source_ids=list(m.source_ids or []), collection_id=m.collection_id,
                        task_total=total, task_done=done)


def _task_counts(db: Session, user_id: UUID) -> dict[UUID, tuple[int, int]]:
    rows = db.execute(
        select(Task.milestone_id, func.count(), func.count().filter(Task.status == "done"))
        .where(Task.user_id == user_id, Task.milestone_id.is_not(None)).group_by(Task.milestone_id)
    ).all()
    return {m: (total, done) for m, total, done in rows}


def list_milestones(db: Session, user_id: UUID) -> list[MilestoneOut]:
    rows = db.scalars(select(Milestone).where(Milestone.user_id == user_id).order_by(Milestone.date)).all()
    counts = _task_counts(db, user_id)
    return [_milestone_out(m, counts) for m in rows]


def create_milestone(db: Session, user_id: UUID, req: MilestoneIn) -> MilestoneOut:
    m = Milestone(user_id=user_id, title=req.title.strip(), kind=req.kind, date=req.date, notes=req.notes,
                  start_time=_hhmm(req.start_time), source_ids=_owned_sources(db, user_id, req.source_ids),
                  collection_id=_owned_collection(db, user_id, req.collection_id))
    db.add(m)
    db.flush()
    return _milestone_out(m, {})


def _owned_milestone(db: Session, user_id: UUID, milestone_id: UUID) -> Milestone:
    m = db.get(Milestone, milestone_id)
    if m is None or m.user_id != user_id:
        raise NotFound("milestone not found")
    return m


def update_milestone(db: Session, user_id: UUID, milestone_id: UUID, req: MilestonePatch) -> MilestoneOut:
    m = _owned_milestone(db, user_id, milestone_id)
    fields = req.model_fields_set
    if "title" in fields and req.title:
        m.title = req.title.strip()
    if "kind" in fields and req.kind:
        m.kind = req.kind
    if "date" in fields and req.date:
        m.date = req.date
    if "notes" in fields:
        m.notes = req.notes
    if "source_ids" in fields:
        m.source_ids = _owned_sources(db, user_id, req.source_ids or [])
    if "start_time" in fields:
        m.start_time = _hhmm(req.start_time)
    if "collection_id" in fields:
        m.collection_id = _owned_collection(db, user_id, req.collection_id)
    db.flush()
    return _milestone_out(m, _task_counts(db, user_id))


def delete_milestone(db: Session, user_id: UUID, milestone_id: UUID) -> None:
    db.delete(_owned_milestone(db, user_id, milestone_id))   # 걸린 할 일은 남는다(FK SET NULL)


# --- 학습 보조 --------------------------------------------------------------------------------------

def _cards_by_source(db: Session, user_id: UUID, source_ids: set[UUID]) -> dict[UUID, list[planning.CardLite]]:
    if not source_ids:
        return {}
    scheduler = reviews._scheduler_for_user(db, user_id)
    now = datetime.now(UTC)
    out: dict[UUID, list[planning.CardLite]] = defaultdict(list)
    for c, source_id in db.execute(
        select(Card, AtomicDocument.source_id)
        .join(AtomicDocument, AtomicDocument.id == Card.atomic_id)
        .where(Card.user_id == user_id, AtomicDocument.source_id.in_(source_ids))
    ).all():
        r = None
        if c.last_review:
            r = retrievability(
                CardState(due=c.due, stability=c.stability, difficulty=c.difficulty, step=None,
                          state=c.state, last_review=c.last_review),
                scheduler, now=now,
            )
        out[source_id].append(planning.CardLite(r, c.stability if c.last_review else None,
                                                c.state if c.last_review else None))
    return out


def learning_assist(db: Session, user_id: UUID, *, tz: str = DEFAULT_TZ, days: int = 21) -> LearningAssistOut:
    today, tz = local_today(tz)
    days = max(1, min(days, 120))
    dues = list(db.scalars(select(Card.due).where(Card.user_id == user_id)))
    forecast = planning.due_forecast(dues, today=today, days=days, tz=tz)

    upcoming = db.scalars(
        select(Milestone).where(Milestone.user_id == user_id, Milestone.date >= today)
        .order_by(Milestone.date).limit(8)
    ).all()
    by_source = _cards_by_source(db, user_id, {s for m in upcoming for s in (m.source_ids or [])})
    ready = []
    for m in upcoming:
        if not m.source_ids:
            continue
        r = planning.readiness([c for s in m.source_ids for c in by_source.get(s, [])], (m.date - today).days)
        ready.append(ReadinessOut(
            milestone_id=m.id, title=m.title, kind=m.kind, date=m.date, days_left=r.days_left, total=r.total,
            mature=r.mature, learning=r.learning, new=r.new, weak=r.weak, per_day=r.per_day,
        ))

    names = graph_view.structure_labels(db, user_id)
    cohorts = cohort_core.build_cohorts(reviews.entity_nodes(db, user_id), reviews.card_snapshots(db, user_id))
    weak = [
        WeakTopicOut(community=c.community, label=names.get(c.community, c.label),
                     weak_card_count=c.weak_card_count - c.new_card_count)
        for c in cohorts
        if c.kind is not cohort_core.CohortKind.ISOLATED and c.weak_card_count - c.new_card_count > 0
    ]
    weak.sort(key=lambda w: -w.weak_card_count)
    return LearningAssistOut(
        today=today, due_today=forecast[0][1] if forecast else 0,
        forecast=[ForecastDayOut(date=d, count=n) for d, n in forecast],
        milestones=ready, weak_topics=weak[:5],
    )


# --- 제안 큐(0040) — 에이전트는 적재만, 결정은 사용자 ------------------------------------

def _owned(db: Session, model, user_id: UUID, value) -> object | None:
    if not value:
        return None
    row = db.get(model, UUID(str(value)))
    return row if row is not None and row.user_id == user_id else None


def suggestion_out(db: Session, s: PlanSuggestion) -> PlanSuggestionOut:
    ops = []
    for o in s.ops or []:
        f = o.get("fields", {})
        doc = _owned(db, SourceDocument, s.user_id, f.get("source_id"))
        ent = _owned(db, Entity, s.user_id, f.get("entity_id"))
        ms = _owned(db, Milestone, s.user_id, f.get("milestone_id"))
        ops.append(PlanOpOut(
            op=o.get("op", "create"), target=o.get("target", "task"), title=f.get("title", ""),
            due_date=f.get("due_date"), notes=f.get("notes"),
            source=TaskLinkOut(id=doc.id, name=doc.filename) if doc else None,
            entity=TaskLinkOut(id=ent.id, name=ent.name) if ent else None,
            milestone=TaskLinkOut(id=ms.id, name=ms.title) if ms else None,
        ))
    task_ids = list(db.scalars(select(Task.id).where(Task.suggestion_id == s.id))) if s.status == "applied" else []
    return PlanSuggestionOut(id=s.id, kind=s.kind, status=s.status, ops=ops, reason=s.reason or {},
                             created_at=s.created_at, decided_at=s.decided_at, task_ids=task_ids)


def list_suggestions(db: Session, user_id: UUID, status: str | None = "pending") -> list[PlanSuggestionOut]:
    q = select(PlanSuggestion).where(PlanSuggestion.user_id == user_id)
    if status:
        q = q.where(PlanSuggestion.status == status)
    return [suggestion_out(db, s) for s in db.scalars(q.order_by(PlanSuggestion.created_at.desc()).limit(50))]


def _owned_suggestion(db: Session, user_id: UUID, suggestion_id: UUID) -> PlanSuggestion:
    s = db.get(PlanSuggestion, suggestion_id)
    if s is None or s.user_id != user_id:
        raise NotFound("suggestion not found")
    if s.status != "pending":
        raise NotPending(s.status)
    return s


def apply_suggestion(db: Session, user_id: UUID, suggestion_id: UUID) -> PlanSuggestionOut:
    """사용자가 승인 — 기존 할 일 생성 경로(create_task: 소유 검사·위치)를 그대로 탄다. 그사이 지워진 연결은 빼고 만든다
    (적용 시점에 다시 검증)."""
    s = _owned_suggestion(db, user_id, suggestion_id)
    for o in s.ops or []:
        if o.get("op") != "create" or o.get("target") != "task":
            continue
        f = o.get("fields", {})
        doc = _owned(db, SourceDocument, user_id, f.get("source_id"))
        ent = _owned(db, Entity, user_id, f.get("entity_id"))
        ms = _owned(db, Milestone, user_id, f.get("milestone_id"))
        out = create_task(db, user_id, TaskIn(
            title=f["title"], notes=f.get("notes"), due_date=f.get("due_date"),
            source_id=doc.id if doc else None, entity_id=ent.id if ent else None, milestone_id=ms.id if ms else None,
        ))
        t = db.get(Task, out.id)
        t.origin, t.suggestion_id = "agent", s.id
    s.status, s.decided_at = "applied", datetime.now(UTC)
    db.flush()
    return suggestion_out(db, s)


def dismiss_suggestion(db: Session, user_id: UUID, suggestion_id: UUID) -> PlanSuggestionOut:
    s = _owned_suggestion(db, user_id, suggestion_id)
    s.status, s.decided_at = "dismissed", datetime.now(UTC)
    db.flush()
    return suggestion_out(db, s)


# --- 시험 학습 계획(11-28, 최종 개선 P0-2) — 코드가 짜고(LLM 없음) 제안 큐에 넣는다. 할 일은 사용자가 승인해야 생긴다 ---

class NoScope(ValueError):
    pass


def _scope_units(db: Session, user_id: UUID, source_ids: list[UUID]) -> list[exam_plan.Unit]:
    """시험 범위 자료의 커리큘럼(노트북 커리큘럼과 같은 순서·같은 학습 지도) → 아직 익숙하지 않은 개념이 남은 단원들.
    앞 자료에서 나온 개념은 뒤 자료에서 다시 세지 않는다."""
    docs = db.scalars(select(SourceDocument).where(
        SourceDocument.user_id == user_id, SourceDocument.id.in_(source_ids), SourceDocument.status == "ready")).all()
    docs = sorted(docs, key=lambda d: (d.week is None, d.week or 0, d.position is None, d.position or 0, d.created_at))
    nodes = graph_view._load_nodes(db, user_id)
    seen: set[UUID] = set()
    units: list[exam_plan.Unit] = []

    def flat(cs):
        return [x for c in cs for x in (c, *flat(c.children))]

    for d in docs:
        m = doc_map.document_map(db, user_id, d.id, nodes=nodes)
        stem = d.filename.rsplit(".", 1)[0]
        for g in m.groups:
            cs = [c for c in flat(g.concepts) if c.id not in seen]
            seen.update(c.id for c in cs)
            left = [c for c in cs if c.state != "mastered"]
            label = g.label or "먼저 알아둘 개념"
            units.append(exam_plan.Unit(d.id, f"{stem} · {label}", tuple(c.id for c in left), tuple(c.name for c in left)))
    return units


def exam_plan_suggestion(db: Session, user_id: UUID, milestone_id: UUID, *, tz: str = DEFAULT_TZ) -> PlanSuggestionOut:
    """시험(마일스톤)까지 날짜별 공부 계획을 제안 하나로. 같은 시험의 앞선 대기 중 계획은 무시로 바꾼다(최신 하나만)."""
    ms = _owned_milestone(db, user_id, milestone_id)
    if not ms.source_ids:
        raise NoScope("시험 범위 자료가 없습니다")
    today, _tz = local_today(tz)
    days = exam_plan.plan(_scope_units(db, user_id, list(ms.source_ids)), today=today, exam=ms.date)
    ops = []
    for d in days:
        if d.review:
            title, notes, src = f"{ms.title} 총복습 — 약한 개념·모의고사", None, None
        else:
            title = f"{ms.title} 준비 — " + ", ".join(u.title.split(" · ", 1)[-1] for u in d.units)
            notes = "\n".join(f"{u.title}: {', '.join(u.concept_names)}" for u in d.units)
            src = str(d.units[0].source_id)
        ops.append({"op": "create", "target": "task", "fields": {
            "title": title[:200], "notes": notes, "due_date": d.day.isoformat(), "source_id": src, "milestone_id": str(ms.id)}})
    for old in db.scalars(select(PlanSuggestion).where(
            PlanSuggestion.user_id == user_id, PlanSuggestion.kind == "exam_plan", PlanSuggestion.status == "pending")):
        if (old.reason or {}).get("milestone_id") == str(ms.id):
            old.status, old.decided_at = "dismissed", datetime.now(UTC)
    concepts = sum(len(u.concept_ids) for d in days for u in d.units)
    s = PlanSuggestion(user_id=user_id, kind="exam_plan", ops=ops, reason={
        "milestone_id": str(ms.id), "days": len(days), "concepts": concepts, "exam_date": ms.date.isoformat()})
    db.add(s)
    db.flush()
    return suggestion_out(db, s)
