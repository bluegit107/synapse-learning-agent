"""복습 허브(2026-10-25) — 측정 통계와 범위 퀴즈 세션.

통계는 실제 복습 기록(review_logs)과 FSRS 상태·예정일만 쓴다. 예측 점수·확률은 만들지 않는다(측정값만 원칙).
범위 = 문서 ∧ 묶음 ∧ 개념(겹쳐 좁힌다). 모든 조회는 user_id로 거른다 — 남의 문서·묶음·개념 id를 넣으면 빈 결과.
FSRS 계산(retrievability)은 core/fsrs_service에, 상태 구분은 core.planning.card_bucket에 맡긴다."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import Select, func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from app.agents.planning import DEFAULT_TZ, local_today
from app.agents.reviews import _scheduler_for_user
from app.core import cohort, planning
from app.core.fsrs_service import CardState, retrievability
from app.models import AtomicDocument, Card, Entity, ReviewLog, SourceDocument
from app.schemas import (
    CardBucketsOut,
    DailyReviewsOut,
    DocumentReviewStatsOut,
    DueDayOut,
    MissedConceptOut,
    ReviewHubStatsOut,
    ReviewSessionOut,
    ScopedSessionIn,
)

FORECAST_DAYS = 14
MISSED_LIMIT = 8


def _scoped(q: Select, user_id: UUID, *, source_id: UUID | None, collection_id: UUID | None,
            entity_ids: list[UUID] | None) -> Select:
    """Card가 들어 있는 쿼리에 범위를 건다(원자문서 → 원본 문서 조인)."""
    q = (q.join(AtomicDocument, AtomicDocument.id == Card.atomic_id)
         .join(SourceDocument, SourceDocument.id == AtomicDocument.source_id)
         .where(Card.user_id == user_id, SourceDocument.user_id == user_id))
    if source_id is not None:
        q = q.where(SourceDocument.id == source_id)
    if collection_id is not None:
        q = q.where(SourceDocument.collection_id == collection_id)
    if entity_ids is not None:   # 카드가 묻는 개념(DECISIONS 0054) — 원자문서가 언급하는 개념이 아니다
        q = q.where(Card.entity_id.in_(entity_ids))
    return q


def _lite(c: Card, scheduler, now: datetime) -> planning.CardLite:
    if not c.last_review:
        return planning.CardLite(None, None, None)
    r = retrievability(CardState(due=c.due, stability=c.stability, difficulty=c.difficulty, step=None,
                                 state=c.state, last_review=c.last_review), scheduler, now=now)
    return planning.CardLite(r, c.stability, c.state)


def _bump(b: CardBucketsOut, bucket: str, due_now: bool) -> None:
    b.total += 1
    setattr(b, bucket, getattr(b, bucket) + 1)
    if due_now:
        b.due_now += 1


def review_stats(db: Session, user_id: UUID, *, days: int = 30, tz: str = DEFAULT_TZ,
                 collection_id: UUID | None = None, source_id: UUID | None = None) -> ReviewHubStatsOut:
    days = max(7, min(days, 365))
    today, tz = local_today(tz)
    zone = ZoneInfo(tz)
    now = datetime.now(UTC)
    scope = {"source_id": source_id, "collection_id": collection_id, "entity_ids": None}

    # 카드 상태 분포 — 전체와 문서별
    scheduler = _scheduler_for_user(db, user_id)
    rows = db.execute(_scoped(select(Card, SourceDocument.id, SourceDocument.filename, SourceDocument.collection_id),
                              user_id, **scope)).all()
    cards = CardBucketsOut()
    per_doc: dict[UUID, DocumentReviewStatsOut] = {}
    dues = []
    for c, sid, filename, cid in rows:
        bucket = planning.card_bucket(_lite(c, scheduler, now))
        due_now = c.due <= now
        _bump(cards, bucket, due_now)
        doc = per_doc.setdefault(sid, DocumentReviewStatsOut(source_id=sid, filename=filename, collection_id=cid))
        _bump(doc, bucket, due_now)
        dues.append(c.due)
        if c.feedback == 1:   # 카드 품질 측정값 — 사용자가 누른 👍/👎
            doc.thumbs_up += 1
        elif c.feedback == -1:
            doc.thumbs_down += 1
            if c.feedback_reason:
                doc.down_reasons[c.feedback_reason] = doc.down_reasons.get(c.feedback_reason, 0) + 1

    # 복습 기록 — 누적(문서별·전체)은 SQL로 세고, 기간 안은 현지 날짜로 묶는다
    logs = _scoped(select(ReviewLog.rating, ReviewLog.reviewed_at).select_from(ReviewLog).join(Card, Card.id == ReviewLog.card_id),
                   user_id, **scope).where(ReviewLog.user_id == user_id)
    by_doc = db.execute(
        _scoped(select(SourceDocument.id, func.count(), func.count().filter(ReviewLog.rating >= 3))
                .select_from(ReviewLog).join(Card, Card.id == ReviewLog.card_id), user_id, **scope)
        .where(ReviewLog.user_id == user_id).group_by(SourceDocument.id)
    ).all()
    total = correct = 0
    for sid, n, ok in by_doc:
        total, correct = total + n, correct + ok
        if sid in per_doc:
            per_doc[sid].reviews, per_doc[sid].correct = n, ok
    # 첫 시도 정답률 — 카드마다 처음 푼 판단만(다시 푼 것은 복습 효과라 문항 품질과 섞지 않는다)
    first = (select(ReviewLog.card_id, ReviewLog.rating).where(ReviewLog.user_id == user_id)
             .ext(distinct_on(ReviewLog.card_id)).order_by(ReviewLog.card_id, ReviewLog.reviewed_at).subquery())
    for sid, n, ok in db.execute(
        _scoped(select(SourceDocument.id, func.count(), func.count().filter(first.c.rating >= 3))
                .select_from(first).join(Card, Card.id == first.c.card_id), user_id, **scope).group_by(SourceDocument.id)
    ).all():
        if sid in per_doc:
            per_doc[sid].first_tries, per_doc[sid].first_correct = n, ok

    start = today - timedelta(days=days - 1)
    since = datetime.combine(start, datetime.min.time(), zone)
    daily = {start + timedelta(days=i): [0, 0] for i in range(days)}
    reviewed_days: set = set()
    # 연속 일수는 기간 밖까지 이어질 수 있다 — 최근 1년을 본다
    for rating, at in db.execute(logs.where(ReviewLog.reviewed_at >= since - timedelta(days=366))).all():
        d = at.astimezone(zone).date()
        reviewed_days.add(d)
        if d in daily:
            daily[d][0] += 1
            daily[d][1] += rating >= 3
    streak, d = 0, today if today in reviewed_days else today - timedelta(days=1)
    while d in reviewed_days:
        streak += 1
        d -= timedelta(days=1)

    # 기간 안 많이 틀린 개념 — '다시'(rating 1) 횟수
    missed_rows = db.execute(
        _scoped(select(Entity.id, Entity.name, func.count().filter(ReviewLog.rating == 1).label("misses"), func.count())
                .select_from(ReviewLog).join(Card, Card.id == ReviewLog.card_id), user_id, **scope)
        .join(Entity, Entity.id == Card.entity_id)
        .where(ReviewLog.user_id == user_id, ReviewLog.reviewed_at >= since, Entity.user_id == user_id)
        .group_by(Entity.id, Entity.name).having(func.count().filter(ReviewLog.rating == 1) > 0)
        .order_by(func.count().filter(ReviewLog.rating == 1).desc(), Entity.name).limit(MISSED_LIMIT)
    ).all()

    return ReviewHubStatsOut(
        days=days,
        total_reviews=total, total_correct=correct,
        period_reviews=sum(v[0] for v in daily.values()), period_correct=sum(v[1] for v in daily.values()),
        reviewed_today=daily[today][0], streak=streak,
        daily=[DailyReviewsOut(date=k, total=v[0], correct=v[1]) for k, v in sorted(daily.items())],
        cards=cards,
        forecast=[DueDayOut(date=k, count=v)
                  for k, v in planning.due_forecast(dues, today=today, days=FORECAST_DAYS, tz=tz)],
        documents=sorted(per_doc.values(), key=lambda x: x.filename),
        missed=[MissedConceptOut(entity_id=e, name=n, misses=m, total=t) for e, n, m, t in missed_rows],
    )


def scoped_session(db: Session, user_id: UUID, req: ScopedSessionIn) -> ReviewSessionOut:
    scope = {"source_id": req.source_id, "collection_id": req.collection_id, "entity_ids": req.entity_ids}
    now = datetime.now(UTC)
    if req.due_only:
        ids = list(db.scalars(_scoped(select(Card.id), user_id, **scope).where(Card.due <= now)
                              .order_by(Card.due).limit(req.limit)))
        return ReviewSessionOut(session_id=uuid.uuid4(), source="scoped", card_ids=ids)
    scheduler = _scheduler_for_user(db, user_id)
    snaps = []
    for c in db.scalars(_scoped(select(Card), user_id, **scope)).all():
        lite = _lite(c, scheduler, now)
        snaps.append(cohort.CardSnapshot(card_id=c.id, atomic_id=c.atomic_id, entity_id=c.entity_id or c.atomic_id, community=0,
                                         retrievability=lite.retrievability, stability=lite.stability,
                                         fsrs_state=lite.fsrs_state))
    return ReviewSessionOut(session_id=uuid.uuid4(), source="scoped",
                            card_ids=cohort.session_card_order(snaps)[: req.limit])



# Anki 내보내기(11-30, 스튜디오 비교 품질) — 노트북 카드를 .apkg 덱 하나로. genanki(MIT).
# 수식 $…$·$$…$$는 Anki MathJax 표기 \(…\)·\[…\]로 바꾸고, 뒷면에 근거(자료·쪽)를 붙인다. 객관식은 앞면에 보기를 같이 둔다.
_ANKI_MODEL_ID = 1_730_000_301   # 바꾸면 이미 가져간 덱과 노트 유형이 갈라진다 — 고정


def _anki_math(s: str) -> str:
    import re
    s = re.sub(r"\$\$([^$]+?)\$\$", r"\\[\1\\]", s)
    return re.sub(r"\$([^$\n]+?)\$", r"\\(\1\\)", s)


def to_apkg(db: Session, user_id: UUID, collection_id: UUID) -> tuple[str, bytes, int]:
    """(덱 이름, .apkg 바이트, 카드 수). 남의 노트북이면 LookupError."""
    import html
    import tempfile
    from pathlib import Path

    import genanki

    from app.models import Collection
    col = db.get(Collection, collection_id)
    if col is None or col.user_id != user_id:
        raise LookupError
    model = genanki.Model(_ANKI_MODEL_ID, "Synapse", fields=[{"name": "Front"}, {"name": "Back"}, {"name": "Source"}],
                          templates=[{"name": "Card", "qfmt": "{{Front}}",
                                      "afmt": "{{FrontSide}}<hr id=answer>{{Back}}<div style='margin-top:12px;font-size:12px;color:#888'>{{Source}}</div>"}])
    deck = genanki.Deck(collection_id.int % (1 << 31), f"Synapse::{col.name}")
    rows = db.execute(_scoped(select(Card, SourceDocument.filename, AtomicDocument.page_start), user_id,
                              source_id=None, collection_id=collection_id, entity_ids=None)
                      .order_by(SourceDocument.created_at, AtomicDocument.order_in_source, Card.created_at)).all()
    esc = lambda s: _anki_math(html.escape(s or ""))
    for card, filename, page in rows:
        front = esc(card.question)
        if card.card_type == "mcq":
            opts = sorted({card.answer, *map(str, card.distractors or [])})   # 정답 자리가 드러나지 않게 가나다순
            front += "<ol>" + "".join(f"<li>{esc(o)}</li>" for o in opts) + "</ol>"
        src = esc(filename) + (f" · p.{page}" if page else "")
        deck.add_note(genanki.Note(model=model, fields=[front, esc(card.answer), src], guid=genanki.guid_for(str(card.id)),
                                   tags=["synapse", card.card_type]))
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "deck.apkg"
        genanki.Package(deck).write_to_file(path)
        return col.name, path.read_bytes(), len(rows)
