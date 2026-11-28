"""복습 큐·채점·코호트 세션. 스케줄링 계산 자체는 core/fsrs_service.py에 전부 위임한다.

이 모듈은 "DB 행 ↔ CardState" 변환과 조회만 한다 — FSRS 수식은 절대 여기 두지 않는다.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import PurePath
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core import cohort
from app.core.fsrs_service import CardState, build_scheduler, retrievability
from app.core.fsrs_service import review as fsrs_review
from app.models import AtomicDocument, Card, Entity, NodeMetric, ReviewLog, SourceDocument, UserSettings
from app.schemas import CardDue, ReviewSessionOut


def _scheduler_for_user(db: Session, user_id: UUID, *, enable_fuzzing: bool = True):
    settings = db.get(UserSettings, user_id)
    if settings is None:
        return build_scheduler(enable_fuzzing=enable_fuzzing)
    parameters = tuple(settings.fsrs_parameters) if settings.fsrs_parameters else None
    return build_scheduler(settings.desired_retention, parameters, enable_fuzzing=enable_fuzzing)


def _state_from_card(card: Card) -> CardState:
    return CardState(
        due=card.due, stability=card.stability, difficulty=card.difficulty,
        step=card.step, state=card.state, last_review=card.last_review,
    )


def _card_rows():
    """카드 + 맥락(묻는 개념 이름, 개념이 없으면 근거 원자문서 제목) + 근거가 있는 곳(원본 문서·쪽·노트북) —
    복습 화면의 "근거 보기"가 노트북의 그 쪽을 연다."""
    return (
        select(Card, func.coalesce(Entity.name, AtomicDocument.title), AtomicDocument.source_id, AtomicDocument.page_start,
               SourceDocument.collection_id)
        .join(AtomicDocument, AtomicDocument.id == Card.atomic_id)
        .join(SourceDocument, SourceDocument.id == AtomicDocument.source_id)
        .outerjoin(Entity, Entity.id == Card.entity_id)
    )


def due_cards(db: Session, user_id: UUID, limit: int = 20) -> list[CardDue]:
    now = datetime.now(UTC)
    rows = db.execute(
        _card_rows()
        .where(Card.user_id == user_id, Card.due <= now)
        .order_by(Card.due).limit(limit)
    ).all()
    return _to_card_due(db, user_id, rows, now)


def cards_by_ids(db: Session, user_id: UUID, card_ids: list[UUID]) -> list[CardDue]:
    """코호트/고립 세션의 카드를 세션이 정한 순서 그대로 돌려준다(due 여부와 무관).

    세션 순서(core.cohort.session_card_order — 취약한 것부터)를 지키는 것이 이 경로의 핵심이다.
    남의 카드 id는 조용히 빠진다(user_id 필터).
    """
    if not card_ids:
        return []
    rows = db.execute(
        _card_rows()
        .where(Card.user_id == user_id, Card.id.in_(card_ids))
    ).all()
    order = {cid: i for i, cid in enumerate(card_ids)}
    rows = sorted(rows, key=lambda r: order[r[0].id])
    return _to_card_due(db, user_id, rows, datetime.now(UTC))


def _to_card_due(db: Session, user_id: UUID, rows, now: datetime) -> list[CardDue]:
    scheduler = _scheduler_for_user(db, user_id)
    # 미리보기는 퍼징 없이 — 퍼징을 켜면 버튼에 "16일"이라 쓰고 실제로는 20일로 잡힐 수 있다.
    preview = _scheduler_for_user(db, user_id, enable_fuzzing=False)
    out = []
    for c, title, source_id, page_start, collection_id in rows:
        state = _state_from_card(c)
        r = retrievability(state, scheduler, now=now) if c.last_review else None
        out.append(CardDue(
            id=c.id, question=c.question, answer=c.answer, card_type=c.card_type,
            distractors=c.distractors, due=c.due, retrievability=r,
            intervals=_preview_intervals(state, preview, now), context=title, source_id=source_id,
            page=page_start + 1 if page_start is not None else None, collection_id=collection_id,
            display_translation=c.display_translation,
            feedback={1: "up", -1: "down"}.get(c.feedback or 0),
        ))
    return out


def _preview_intervals(state: CardState, scheduler, now: datetime) -> dict[int, int]:
    """평가 버튼 4개 각각의 다음 간격(초) — Anki처럼 버튼에 표시한다.

    fsrs 라이브러리의 review를 그대로 호출해 due만 읽고 버린다(재구현·근사 없음, 저장 없음).
    """
    out: dict[int, int] = {}
    for rating in (1, 2, 3, 4):
        _new_state, next_due = fsrs_review(state, rating, scheduler, now=now)
        out[rating] = max(0, int((next_due - now).total_seconds()))
    return out


class CardNotFound(LookupError):
    pass


def card_feedback(db: Session, user_id: UUID, card_id: UUID, vote: str | None, reason: str | None) -> None:
    """카드 👍/👎 — 마지막 판단만 남긴다. 이유는 👎일 때만. 남의 카드는 없는 것처럼."""
    card = db.get(Card, card_id)
    if card is None or card.user_id != user_id:
        raise CardNotFound(str(card_id))
    card.feedback = {"up": 1, "down": -1}.get(vote or "")
    card.feedback_reason = reason if vote == "down" else None
    card.feedback_at = datetime.now(UTC) if vote else None
    db.commit()


def review_card(db: Session, user_id: UUID, card_id: UUID, rating: int, latency_ms: int | None) -> dict:
    # 행 잠금: 더블클릭 등으로 같은 카드 채점이 동시에 두 번 오면 둘 다 같은 이전 상태에서 계산해
    # ReviewLog가 겹친다(향후 FSRS 파라미터 최적화 데이터 오염). 두 번째 요청은 첫 번째 커밋 후 새 상태로 계산된다.
    card = db.scalar(select(Card).where(Card.id == card_id).with_for_update())
    if card is None or card.user_id != user_id:
        raise CardNotFound(str(card_id))

    scheduler = _scheduler_for_user(db, user_id)
    new_state, next_due = fsrs_review(_state_from_card(card), rating, scheduler)

    card.due = new_state.due
    card.stability = new_state.stability
    card.difficulty = new_state.difficulty
    card.step = new_state.step
    card.state = new_state.state
    card.last_review = new_state.last_review

    db.add(ReviewLog(card_id=card.id, user_id=user_id, rating=rating, latency_ms=latency_ms))
    db.commit()
    return {"next_due": next_due, "state": new_state.state}


def entity_nodes(db: Session, user_id: UUID) -> list[cohort.EntityNode]:
    rows = db.execute(
        text(
            "SELECT DISTINCT entity_id, entity_name, community, degree, pagerank "
            "FROM cohort_card_snapshot WHERE user_id = :user_id"
        ),
        {"user_id": str(user_id)},
    ).all()
    return [
        cohort.EntityNode(entity_id=r.entity_id, name=r.entity_name, community=r.community,
                           degree=r.degree, pagerank=r.pagerank)
        for r in rows
    ]


def card_snapshots(db: Session, user_id: UUID) -> list[cohort.CardSnapshot]:
    scheduler = _scheduler_for_user(db, user_id)
    now = datetime.now(UTC)
    rows = db.execute(
        text(
            "SELECT community, entity_id, atomic_id, card_id, stability, difficulty, state, "
            "last_review, due FROM cohort_card_snapshot WHERE user_id = :user_id AND card_id IS NOT NULL"
        ),
        {"user_id": str(user_id)},
    ).all()
    out = []
    for r in rows:
        state = CardState(
            due=r.due, stability=r.stability, difficulty=r.difficulty,
            step=None, state=r.state, last_review=r.last_review,
        )
        r_value = retrievability(state, scheduler, now=now) if r.last_review else None
        out.append(cohort.CardSnapshot(
            card_id=r.card_id, atomic_id=r.atomic_id, entity_id=r.entity_id,
            community=r.community, retrievability=r_value,
            stability=r.stability if r.last_review else None, fsrs_state=r.state if r.last_review else None,
        ))
    return out


def session_from_cohort(db: Session, user_id: UUID, community: int) -> ReviewSessionOut:
    cards = [c for c in card_snapshots(db, user_id) if c.community == community]
    cards = cohort.home_document_cards(cards, *_home_document(db, user_id, community, cards))
    card_ids = cohort.session_card_order(cards)
    return ReviewSessionOut(session_id=uuid.uuid4(), source="cohort", card_ids=card_ids)


def _home_document(db: Session, user_id: UUID, community: int, cards) -> tuple[dict[UUID, UUID], UUID | None]:
    """(원자문서 → 원본 문서, 노드군의 원본 문서). 노드군의 문서 = 멤버 개념들의 L0(구조 지표 category)와 파일 이름이 같은 문서.
    구조 지표가 없는 이전 데이터면 None(한정하지 않는다)."""
    atomic_ids = {c.atomic_id for c in cards}
    if not atomic_ids:
        return {}, None
    rows = db.execute(
        select(AtomicDocument.id, SourceDocument.id, SourceDocument.filename)
        .join(SourceDocument, SourceDocument.id == AtomicDocument.source_id)
        .where(AtomicDocument.id.in_(atomic_ids), AtomicDocument.user_id == user_id)
    ).all()
    source_of = {a: s for a, s, _ in rows}
    category = db.scalar(
        select(NodeMetric.breakdown["category"].astext)
        .where(NodeMetric.user_id == user_id, NodeMetric.node_kind == "entity", NodeMetric.community == community)
        .limit(1)
    )
    home = next((s for _, s, f in rows if category and PurePath(f).stem == category), None)
    return source_of, home


def session_from_isolated(db: Session, user_id: UUID) -> ReviewSessionOut:
    entities = cohort.isolated_nodes(entity_nodes(db, user_id))
    entity_ids = {e.entity_id for e in entities}
    cards = [c for c in card_snapshots(db, user_id) if c.entity_id in entity_ids]
    card_ids = cohort.session_card_order(cards)
    return ReviewSessionOut(session_id=uuid.uuid4(), source="isolated", card_ids=card_ids)


def stats_by_tag(db: Session, user_id: UUID) -> list[dict]:
    rows = db.execute(
        text(
            """
            SELECT t.name AS tag, count(*) AS total,
                   count(*) FILTER (WHERE rl.rating >= 3) AS correct
            FROM review_logs rl
            JOIN cards c ON c.id = rl.card_id
            JOIN atomic_document_tags adt ON adt.atomic_id = c.atomic_id
            JOIN tags t ON t.id = adt.tag_id
            WHERE rl.user_id = :user_id
            GROUP BY t.name
            ORDER BY total DESC
            """
        ),
        {"user_id": str(user_id)},
    ).all()
    return [
        {"tag": r.tag, "total": r.total, "correct": r.correct,
         "accuracy": (r.correct / r.total) if r.total else 0.0}
        for r in rows
    ]
