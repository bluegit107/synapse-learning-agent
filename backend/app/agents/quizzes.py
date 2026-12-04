"""스튜디오 퀴즈(alembic 0025) — 누르면 만드는 객관식. FSRS 카드와 따로(NotebookLM의 퀴즈·플래시카드 분리).

만들기: 노트북의 원자문서를 고르게 골라 bulk LLM이 풀이 먼저 확정한 객관식을 만든다(core/quiz). 생성 전에 사용량 한도를 본다.
비용 줄이기: focus=weak면 지난 퀴즈에서 틀린 문항(모르겠음 포함)을 **그대로 다시 쓰고**(생성 0), 모자란 만큼만 그 주변 원문으로 새로 만든다.
다시 풀기·틀린 것만 다시는 같은 퀴즈를 다시 푸는 것이라 생성이 없다(화면).
"""
from __future__ import annotations

import time
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents._shared import default_embedding_provider, default_llm_provider, llm_call_row
from app.agents.cards import make_similarity_fn
from app.agents.usage import ensure_budget
from app.core import citation
from app.core import quiz as rules
from app.core.doc_profile import brief
from app.core.lang import detect_language
from app.core.llm import LLMProvider, StructuredOutputError
from app.core.providers import EmbeddingProvider
from app.models import AtomicDocument, Collection, Quiz, QuizAttempt, QuizItem, SourceDocument
from app.schemas import QuizAttemptOut, QuizGenOut, QuizItemOut, QuizOut

AGENT = "quizzes"
NEAR = 2          # 틀린 문항의 원자문서 앞뒤로 이만큼을 '관련 내용'으로 본다


def _own_collection(db: Session, user_id: UUID, collection_id: UUID) -> Collection:
    c = db.get(Collection, collection_id)
    if c is None or c.user_id != user_id:
        raise LookupError("collection")
    return c


def _own_quiz(db: Session, user_id: UUID, quiz_id: UUID) -> Quiz:
    q = db.get(Quiz, quiz_id)
    if q is None or q.user_id != user_id:
        raise LookupError("quiz")
    return q


def _atoms(db: Session, user_id: UUID, collection_id: UUID) -> tuple[list[rules.Atom], list[SourceDocument]]:
    """노트북 순서(주차 → 올린 순서 → 원문 순서)의 원자문서."""
    docs = list(db.scalars(select(SourceDocument).where(
        SourceDocument.user_id == user_id, SourceDocument.collection_id == collection_id, SourceDocument.status == "ready")))
    docs.sort(key=lambda d: (d.week is None, d.week or 0, d.created_at))
    rank = {d.id: i for i, d in enumerate(docs)}
    rows = db.scalars(select(AtomicDocument).where(AtomicDocument.user_id == user_id, AtomicDocument.source_id.in_(rank)))
    rows = sorted(rows, key=lambda a: (rank[a.source_id], a.order_in_source))
    return [rules.Atom(a.id, a.source_id, a.title, a.body_md, a.page_start + 1 if a.page_start is not None else None)
            for a in rows], docs


def _past(db: Session, user_id: UUID, collection_id: UUID) -> tuple[list[QuizItem], set[UUID]]:
    """이 노트북 지난 퀴즈에서 마지막으로 틀린(모르겠음 포함) 문항들과, 이미 문제로 쓴 원자문서."""
    items = list(db.scalars(select(QuizItem).join(Quiz, Quiz.id == QuizItem.quiz_id)
                            .where(Quiz.user_id == user_id, Quiz.collection_id == collection_id)))
    used = {it.atomic_id for it in items}
    by_id = {it.id: it for it in items}
    last: dict[UUID, int] = {}
    for at in db.scalars(select(QuizAttempt).join(Quiz, Quiz.id == QuizAttempt.quiz_id)
                         .where(Quiz.user_id == user_id, Quiz.collection_id == collection_id)
                         .order_by(QuizAttempt.created_at)):
        for a in at.answers:
            last[UUID(a["item_id"])] = a["choice"]
    wrong, seen = [], set()
    for iid, choice in last.items():
        it = by_id.get(iid)
        if it and choice != it.answer_index and it.atomic_id not in seen:   # 같은 원자문서는 한 번만
            wrong.append(it)
            seen.add(it.atomic_id)
    return wrong, used


def _grounded(made: list[tuple[rules.Atom, object]], embedder: EmbeddingProvider | None) -> list[tuple[rules.Atom, object]]:
    """정답 풀이를 근거 원자문서와 대조(core/citation) — 원문이 받쳐 주지 않는 문항은 버린다(스튜디오 문서와 같은 검사)."""
    if not made:
        return made
    claims = [citation.Claim(it.explanation.strip(), (atom.id,)) for atom, it in made]
    verified = citation.verify(claims, {atom.id: atom.body for atom, _ in made},
                               similarity_fn=make_similarity_fn(embedder or default_embedding_provider()), lang_fn=detect_language)
    ok = {(c.claim.text, c.claim.source_ids) for c in verified.claims if c.is_publishable}
    return [(atom, it) for atom, it in made if (it.explanation.strip(), (atom.id,)) in ok]


def create(db: Session, user_id: UUID, collection_id: UUID, n: int, focus: str, *, llm: LLMProvider | None = None,
           embedder: EmbeddingProvider | None = None) -> QuizOut:
    col = _own_collection(db, user_id, collection_id)
    atoms, docs = _atoms(db, user_id, collection_id)
    atoms = [a for a in atoms if rules.quizable(a)] or atoms   # 표지·짧은 조각은 문제감이 아니다(12-04 리허설: "이 강의의 주제는?")
    if not atoms:
        raise ValueError("no material")
    wrong, used = _past(db, user_id, collection_id)
    reuse = wrong[:n] if focus == "weak" else []
    near: set[UUID] = set()
    if focus == "weak":
        pos = {a.id: i for i, a in enumerate(atoms)}
        for it in wrong:
            i = pos.get(it.atomic_id)
            if i is not None:
                near |= {atoms[j].id for j in range(max(0, i - NEAR), min(len(atoms), i + NEAR + 1))}
    fresh = rules.spread(atoms, n - len(reuse), used=used | {it.atomic_id for it in reuse}, near=near)
    if fresh:
        ensure_budget(db, user_id)

    profile = brief(docs[0].doc_profile) if len(docs) == 1 else ""
    llm = llm or default_llm_provider("bulk")
    made: list[tuple[rules.Atom, object]] = []
    for k in range(0, len(fresh), rules.BATCH):
        batch = fresh[k:k + rules.BATCH]
        m = len(batch)
        t0 = time.monotonic()
        tries = [0]

        def check(o, m=m, tries=tries):
            # 첫 시도는 조각마다 하나씩 엄격히, 다시 쓴 뒤에는 조각 하나·둘이 빠져도 받는다(나머지 문항까지 버리지 않게)
            tries[0] += 1
            return rules.problem(o, m, slack=0 if tries[0] == 1 else max(1, m // 5))
        try:
            res = llm.structured(QuizGenOut, system=rules.QUIZ_SYSTEM_PROMPT, user=rules.build_prompt(batch, profile), check=check)
        except StructuredOutputError as exc:
            db.add(llm_call_row(user_id=user_id, agent=AGENT, purpose="quiz", model=getattr(llm, "model", "?"),
                                latency_ms=int((time.monotonic() - t0) * 1000), ok=False, error=str(exc)[:500]))
            continue
        db.add(llm_call_row(user_id=user_id, agent=AGENT, purpose="quiz", model=getattr(llm, "model", "?"), usage=res.usage,
                            latency_ms=int((time.monotonic() - t0) * 1000), attempts=res.attempts))
        taken: set[str] = set()
        for it in res.parsed.items:
            ref = it.ref.strip().strip("[]")
            if ref in taken:
                continue
            taken.add(ref)
            made.append((batch[int(ref[1:]) - 1], it))
    made = _grounded(made, embedder)
    if not made and not reuse:
        db.commit()
        raise RuntimeError("quiz generation failed")

    q = Quiz(user_id=user_id, collection_id=col.id, title=f"{col.name} 퀴즈" if focus == "all" else f"{col.name} 다시 보기",
             focus=focus)
    db.add(q)
    db.flush()
    pos = 0
    for old in reuse:
        db.add(QuizItem(quiz_id=q.id, user_id=user_id, position=pos, atomic_id=old.atomic_id, question=old.question,
                        choices=old.choices, answer_index=old.answer_index, explanation=old.explanation, hint=old.hint,
                        rationales=old.rationales, reused_from=old.id))
        pos += 1
    for atom, it in made:
        db.add(QuizItem(quiz_id=q.id, user_id=user_id, position=pos, atomic_id=atom.id, question=rules.tidy_korean(it.question.strip()),
                        choices=[rules.tidy_korean(c.strip()) for c in it.choices], answer_index=it.answer_index,
                        explanation=rules.tidy_korean(it.explanation.strip()), hint=rules.tidy_korean(it.hint.strip()),
                        rationales=[rules.tidy_korean(r.strip()) for r in it.rationales]))
        pos += 1
    db.commit()
    return get(db, user_id, q.id)


def _out(db: Session, q: Quiz, with_items: bool) -> QuizOut:
    items = list(db.scalars(select(QuizItem).where(QuizItem.quiz_id == q.id).order_by(QuizItem.position)))
    attempts = list(db.scalars(select(QuizAttempt).where(QuizAttempt.quiz_id == q.id).order_by(QuizAttempt.created_at)))
    last = attempts[-1] if attempts else None
    out = QuizOut(id=q.id, collection_id=q.collection_id, title=q.title, focus=q.focus, created_at=q.created_at, n=len(items),
                  reused=sum(it.reused_from is not None for it in items), attempts=len(attempts),
                  last_correct=last.correct if last else None, last_total=last.total if last else None)
    if with_items:
        atoms = {a.id: a for a in db.scalars(select(AtomicDocument).where(AtomicDocument.id.in_([it.atomic_id for it in items])))}
        out.items = [QuizItemOut(id=it.id, question=it.question, choices=it.choices, answer_index=it.answer_index,
                                 explanation=it.explanation, rationales=list(it.rationales or []), hint=it.hint,
                                 source_id=atoms[it.atomic_id].source_id,
                                 page=atoms[it.atomic_id].page_start + 1 if atoms[it.atomic_id].page_start is not None else None,
                                 reused=it.reused_from is not None)
                     for it in items if it.atomic_id in atoms]
    return out


def get(db: Session, user_id: UUID, quiz_id: UUID) -> QuizOut:
    return _out(db, _own_quiz(db, user_id, quiz_id), with_items=True)


def list_quizzes(db: Session, user_id: UUID, collection_id: UUID) -> list[QuizOut]:
    _own_collection(db, user_id, collection_id)
    qs = db.scalars(select(Quiz).where(Quiz.user_id == user_id, Quiz.collection_id == collection_id)
                    .order_by(Quiz.created_at.desc()))
    return [_out(db, q, with_items=False) for q in qs]


def attempt(db: Session, user_id: UUID, quiz_id: UUID, answers: list[tuple[UUID, int]]) -> QuizAttemptOut:
    """풀이 기록 — 일부 문항만(틀린 것만 다시) 풀어도 된다. 이 퀴즈의 문항이 아닌 것은 버린다."""
    q = _own_quiz(db, user_id, quiz_id)
    key = {it.id: it.answer_index for it in db.scalars(select(QuizItem).where(QuizItem.quiz_id == q.id))}
    rows = [{"item_id": str(i), "choice": c} for i, c in answers if i in key]
    if not rows:
        raise ValueError("no answers")
    correct = sum(key[UUID(r["item_id"])] == r["choice"] for r in rows)
    db.add(QuizAttempt(user_id=user_id, quiz_id=q.id, answers=rows, correct=correct, total=len(rows)))
    db.commit()
    return QuizAttemptOut(correct=correct, total=len(rows))


def delete(db: Session, user_id: UUID, quiz_id: UUID) -> None:
    db.delete(_own_quiz(db, user_id, quiz_id))
    db.commit()
