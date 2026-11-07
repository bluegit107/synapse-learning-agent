"""노트북 단위 상황(새 구조) — 학습 도우미 도구와 로비가 같은 집계를 쓴다. 읽기만 한다(측정값만).

- notebooks(): 노트북마다 자료(처리 상태·주차) · 카드 상태 · 퀴즈(최근 점수) · 녹음 수
- quiz_results(): 최근 퀴즈 점수와 자주 틀린 문항(정답·근거 자료 쪽) — 약한 곳을 짚는 근거
- search_lecture(): 수업 녹음 전사에서 낱말로 찾기(시각·쪽·녹음 이름)
"""
from __future__ import annotations

import re
from collections import Counter
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.agents import review_hub
from app.models import (
    AtomicDocument,
    Collection,
    Quiz,
    QuizAttempt,
    QuizItem,
    Recording,
    SourceDocument,
    TranscriptSegment,
)

MAX_NOTEBOOKS = 12
MAX_MISSED = 8
MAX_HITS = 6


def _clock(ms: int) -> str:
    s = ms // 1000
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def find_notebook(db: Session, user_id: UUID, name: str) -> Collection | None:
    q = name.strip().lower()
    cols = list(db.scalars(select(Collection).where(Collection.user_id == user_id)))
    return next((c for c in cols if c.name.lower() == q), None) or next((c for c in cols if q in c.name.lower()), None)


def notebook_names(db: Session, user_id: UUID) -> list[str]:
    return list(db.scalars(select(Collection.name).where(Collection.user_id == user_id).order_by(Collection.position)))


def notebooks(db: Session, user_id: UUID, only: UUID | None = None) -> list[dict]:
    q = select(Collection).where(Collection.user_id == user_id).order_by(Collection.position)
    if only:
        q = q.where(Collection.id == only)
    out = []
    for c in list(db.scalars(q))[:MAX_NOTEBOOKS]:
        docs = list(db.scalars(select(SourceDocument).where(SourceDocument.user_id == user_id, SourceDocument.collection_id == c.id)
                               .order_by(SourceDocument.week.nulls_last(), SourceDocument.created_at)))
        cards = review_hub.review_stats(db, user_id, days=7, collection_id=c.id).cards
        quizzes = list(db.scalars(select(Quiz).where(Quiz.user_id == user_id, Quiz.collection_id == c.id).order_by(Quiz.created_at.desc())))
        last = None
        if quizzes:
            at = db.scalars(select(QuizAttempt).where(QuizAttempt.quiz_id.in_([x.id for x in quizzes]))
                            .order_by(QuizAttempt.created_at.desc())).first()
            if at:
                last = f"{at.correct}/{at.total} ({at.created_at.date().isoformat()})"
        recs = db.scalar(select(func.count()).select_from(Recording).where(Recording.user_id == user_id, Recording.collection_id == c.id))
        out.append({
            "notebook": c.name,
            "documents": [{"name": d.filename, **({"week": d.week} if d.week else {}),
                           **({"status": d.status} if d.status != "ready" else {})} for d in docs[:15]],
            "cards": {"total": cards.total, "due_now": cards.due_now, "weak": cards.weak, "learning": cards.learning,
                      "mature": cards.mature, "new": cards.new},
            "quizzes": len(quizzes), **({"last_quiz": last} if last else {}),
            "recordings": recs or 0,
        })
    return out


def quiz_results(db: Session, user_id: UUID, collection_id: UUID | None = None) -> dict:
    qs = select(Quiz).where(Quiz.user_id == user_id)
    if collection_id:
        qs = qs.where(Quiz.collection_id == collection_id)
    quizzes = list(db.scalars(qs.order_by(Quiz.created_at.desc()).limit(30)))
    if not quizzes:
        return {"quizzes": [], "missed": []}
    ids = [q.id for q in quizzes]
    attempts = list(db.scalars(select(QuizAttempt).where(QuizAttempt.quiz_id.in_(ids)).order_by(QuizAttempt.created_at)))
    items = {it.id: it for it in db.scalars(select(QuizItem).where(QuizItem.quiz_id.in_(ids)))}
    missed: Counter[UUID] = Counter()
    dont_know: Counter[UUID] = Counter()
    for at in attempts:
        for a in at.answers:
            it = items.get(UUID(a["item_id"]))
            if it and a["choice"] != it.answer_index:
                missed[it.atomic_id] += 1
                dont_know[it.atomic_id] += a["choice"] == -1
    by_atom = {}
    for it in items.values():
        by_atom.setdefault(it.atomic_id, it)
    atoms = {a.id: a for a in db.scalars(select(AtomicDocument).where(AtomicDocument.id.in_(list(missed))))} if missed else {}
    names = dict(db.execute(select(SourceDocument.id, SourceDocument.filename)
                            .where(SourceDocument.id.in_({a.source_id for a in atoms.values()}))).all()) if atoms else {}
    last_by_quiz: dict[UUID, QuizAttempt] = {at.quiz_id: at for at in attempts}
    return {
        "quizzes": [{"title": q.title, "date": q.created_at.date().isoformat(), "questions": len([i for i in items.values() if i.quiz_id == q.id]),
                     **({"last_score": f"{last_by_quiz[q.id].correct}/{last_by_quiz[q.id].total}"} if q.id in last_by_quiz else {"last_score": "안 풂"})}
                    for q in quizzes[:8]],
        "missed": [{"question": by_atom[aid].question, "answer": by_atom[aid].choices[by_atom[aid].answer_index],
                    "times_missed": n, **({"dont_know": dont_know[aid]} if dont_know[aid] else {}),
                    "topic": atoms[aid].title if aid in atoms else None,
                    "document": names.get(atoms[aid].source_id) if aid in atoms else None,
                    **({"page": atoms[aid].page_start + 1} if aid in atoms and atoms[aid].page_start is not None else {})}
                   for aid, n in missed.most_common(MAX_MISSED)],
    }


_WORD = re.compile(r"[0-9A-Za-z가-힣]{2,}")


def search_lecture(db: Session, user_id: UUID, query: str, collection_id: UUID | None = None) -> list[dict]:
    """전사 조각을 낱말로 찾는다 — 많이 맞은 조각부터. 임베딩 없이(전사는 실시간으로 쌓이고, 말투라 낱말 대조가 낫다)."""
    words = list(dict.fromkeys(w.lower() for w in _WORD.findall(query)))[:6]
    if not words:
        return []
    q = (select(TranscriptSegment, Recording.title, Recording.started_at)
         .join(Recording, Recording.id == TranscriptSegment.recording_id)
         .where(TranscriptSegment.user_id == user_id, or_(*[TranscriptSegment.text.ilike(f"%{w}%") for w in words])))
    if collection_id:
        q = q.where(Recording.collection_id == collection_id)
    rows = db.execute(q.limit(300)).all()
    scored = sorted(rows, key=lambda r: (-sum(w in r[0].text.lower() for w in words), -r[2].timestamp(), r[0].seq))
    out = []
    for seg, title, started in scored[:MAX_HITS]:
        text = seg.text
        hit = min((text.lower().find(w) for w in words if w in text.lower()), default=0)
        snippet = text[max(0, hit - 120): hit + 280].strip()
        out.append({"recording": title, "date": started.date().isoformat(), "at": _clock(seg.t_start_ms),
                    **({"page": seg.page} if seg.page else {}), "text": snippet})
    return out
