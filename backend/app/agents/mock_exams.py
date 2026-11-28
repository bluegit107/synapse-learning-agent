"""모의고사(alembic 0035, 최종 개선 P0-3) — 족보(선택)·출제 경향 메모(선택) → 스타일 → 노트북(또는 시험 범위) 자료로 시험지.

- 스타일 분석은 판단 모델 1회(족보·메모가 둘 다 없으면 호출 없이 기본 스타일). 족보 파일·글은 저장하지 않는다.
- 문항은 bulk 모델이 원문 조각마다 정해 준 유형으로(퀴즈와 같은 방식, 근거 = 원자문서 하나). 생성 전에 사용량 한도.
- 채점: 객관식·단답 일치는 코드가, 서술형과 단답 불일치는 학생이 모범답안·채점 기준을 보고 스스로(0~1).
"""
from __future__ import annotations

import time
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents._shared import default_llm_provider, llm_call_row
from app.agents.quizzes import _atoms, _own_collection
from app.agents.usage import ensure_budget
from app.core import mock_exam as rules
from app.core import quiz as quiz_rules
from app.core.doc_profile import brief
from app.core.llm import LLMProvider, StructuredOutputError
from app.models import AtomicDocument, Mention, MockExam, MockExamAttempt, MockExamItem
from app.schemas import (
    ExamStyleGen,
    MockAnswerResult,
    MockAttemptOut,
    MockExamItemOut,
    MockExamOut,
    MockGenOut,
)

AGENT = "mock_exams"


def _own(db: Session, user_id: UUID, exam_id: UUID) -> MockExam:
    e = db.get(MockExam, exam_id)
    if e is None or e.user_id != user_id:
        raise LookupError("mock exam")
    return e


def analyze_style(db: Session, user_id: UUID, hint: str | None, past_text: str | None,
                  *, llm: LLMProvider | None = None, profiles: list[str | None] = ()) -> ExamStyleGen:
    if not (hint or "").strip() and not (past_text or "").strip():
        return rules.default_style(list(profiles))   # 공부 방식별 기본(LLM 없음)
    llm = llm or default_llm_provider("judge")
    t0 = time.monotonic()
    try:
        res = llm.structured(ExamStyleGen, system=rules.STYLE_SYSTEM_PROMPT, user=rules.build_style_prompt(hint, past_text))
    except StructuredOutputError as exc:
        db.add(llm_call_row(user_id=user_id, agent=AGENT, purpose="exam_style", model=getattr(llm, "model", "?"),
                            latency_ms=int((time.monotonic() - t0) * 1000), ok=False, error=str(exc)[:500]))
        return rules.default_style(list(profiles))
    db.add(llm_call_row(user_id=user_id, agent=AGENT, purpose="exam_style", model=getattr(llm, "model", "?"), usage=res.usage,
                        latency_ms=int((time.monotonic() - t0) * 1000), attempts=res.attempts))
    s = res.parsed
    return s.model_copy(update={"tips": [t.strip() for t in s.tips if t.strip()][:4],
                                "emphasis": [w.strip() for w in s.emphasis if w.strip()][:6]})


def create(db: Session, user_id: UUID, collection_id: UUID, n: int, *, hint: str | None = None, past_text: str | None = None,
           source_ids: list[UUID] | None = None, time_limit_min: int | None = None,
           llm: LLMProvider | None = None, style_llm: LLMProvider | None = None) -> MockExamOut:
    col = _own_collection(db, user_id, collection_id)
    atoms, docs = _atoms(db, user_id, collection_id)
    if source_ids:
        scope = set(source_ids)
        atoms = [a for a in atoms if a.source_id in scope]
        docs = [d for d in docs if d.id in scope]
    if not atoms:
        raise ValueError("no material")
    ensure_budget(db, user_id)

    style = analyze_style(db, user_id, hint, past_text, llm=style_llm, profiles=[d.profile for d in docs])
    picked = quiz_rules.spread(atoms, n, near=rules.emphasis_atoms(atoms, style.emphasis, max(1, n // 2)))
    kinds_all = rules.assign_kinds(picked, rules.mix_counts(style, len(picked)))
    profile = brief(docs[0].doc_profile) if len(docs) == 1 else ""
    llm = llm or default_llm_provider("bulk")
    made: list[tuple[quiz_rules.Atom, object]] = []
    for k in range(0, len(picked), rules.BATCH):
        batch, kinds = picked[k:k + rules.BATCH], kinds_all[k:k + rules.BATCH]
        t0 = time.monotonic()
        try:
            res = llm.structured(MockGenOut, system=rules.GEN_SYSTEM_PROMPT, user=rules.build_gen_prompt(batch, kinds, style, profile),
                                 check=lambda o, kinds=kinds: rules.problem(o, kinds))
        except StructuredOutputError as exc:
            db.add(llm_call_row(user_id=user_id, agent=AGENT, purpose="mock_exam", model=getattr(llm, "model", "?"),
                                latency_ms=int((time.monotonic() - t0) * 1000), ok=False, error=str(exc)[:500]))
            continue
        db.add(llm_call_row(user_id=user_id, agent=AGENT, purpose="mock_exam", model=getattr(llm, "model", "?"), usage=res.usage,
                            latency_ms=int((time.monotonic() - t0) * 1000), attempts=res.attempts))
        for it in sorted(res.parsed.items, key=lambda x: int(x.ref.strip().strip("[]")[1:])):
            made.append((batch[int(it.ref.strip().strip("[]")[1:]) - 1], it))
    if not made:
        db.commit()
        raise RuntimeError("mock exam generation failed")

    e = MockExam(user_id=user_id, collection_id=col.id, title=f"{col.name} 모의고사", style=style.model_dump(),
                 hint=(hint or "").strip() or None, from_past=bool((past_text or "").strip()), time_limit_min=time_limit_min)
    db.add(e)
    db.flush()
    tidy = quiz_rules.tidy_korean
    for pos, (atom, it) in enumerate(made):
        db.add(MockExamItem(
            exam_id=e.id, user_id=user_id, position=pos, kind=it.kind, atomic_id=atom.id, question=tidy(it.question.strip()),
            choices=[tidy(c.strip()) for c in it.choices] if it.kind == "mcq" else [],
            answer_index=it.answer_index if it.kind == "mcq" else None, answer=it.answer.strip(),
            accept=[a.strip() for a in it.accept if a.strip()] if it.kind == "short" else [],
            rubric=[r.strip() for r in it.rubric if r.strip()] if it.kind == "essay" else [], explanation=tidy(it.explanation.strip()),
        ))
    db.commit()
    return get(db, user_id, e.id)


def _out(db: Session, e: MockExam, with_items: bool) -> MockExamOut:
    items = list(db.scalars(select(MockExamItem).where(MockExamItem.exam_id == e.id).order_by(MockExamItem.position)))
    attempts = list(db.scalars(select(MockExamAttempt).where(MockExamAttempt.exam_id == e.id).order_by(MockExamAttempt.created_at)))
    out = MockExamOut(id=e.id, collection_id=e.collection_id, title=e.title, style=e.style, hint=e.hint, from_past=e.from_past,
                      time_limit_min=e.time_limit_min, created_at=e.created_at, n=len(items), attempts=len(attempts),
                      last_score=attempts[-1].score if attempts else None)
    if with_items:
        ids = [it.atomic_id for it in items]
        atoms = {a.id: a for a in db.scalars(select(AtomicDocument).where(AtomicDocument.id.in_(ids)))}
        ents: dict[UUID, list[UUID]] = {}
        for aid, eid in db.execute(select(Mention.atomic_id, Mention.entity_id).where(Mention.atomic_id.in_(ids))).all():
            ents.setdefault(aid, []).append(eid)
        out.items = [MockExamItemOut(
            id=it.id, kind=it.kind, question=it.question, choices=it.choices, answer_index=it.answer_index, answer=it.answer,
            accept=it.accept, rubric=it.rubric, explanation=it.explanation, source_id=atoms[it.atomic_id].source_id,
            page=atoms[it.atomic_id].page_start + 1 if atoms[it.atomic_id].page_start is not None else None,
            entity_ids=ents.get(it.atomic_id, []),
        ) for it in items if it.atomic_id in atoms]
    return out


def get(db: Session, user_id: UUID, exam_id: UUID) -> MockExamOut:
    return _out(db, _own(db, user_id, exam_id), with_items=True)


def list_exams(db: Session, user_id: UUID, collection_id: UUID) -> list[MockExamOut]:
    _own_collection(db, user_id, collection_id)
    es = db.scalars(select(MockExam).where(MockExam.user_id == user_id, MockExam.collection_id == collection_id)
                    .order_by(MockExam.created_at.desc()))
    return [_out(db, e, with_items=False) for e in es]


def attempt(db: Session, user_id: UUID, exam_id: UUID, answers: list) -> MockAttemptOut:
    """채점 — 객관식은 보기, 단답은 표기 일치면 코드가 맞음(아니면 학생의 self_score), 서술형은 self_score(채점 기준 충족 비율)."""
    e = _own(db, user_id, exam_id)
    items = {it.id: it for it in db.scalars(select(MockExamItem).where(MockExamItem.exam_id == e.id))}
    rows, results = [], []
    for a in answers:
        it = items.get(a.item_id)
        if it is None:
            continue
        if it.kind == "mcq":
            score, auto = float(a.choice is not None and a.choice == it.answer_index), True
        elif it.kind == "short" and a.text and rules.short_correct(a.text, it.answer, it.accept):
            score, auto = 1.0, True
        else:
            score, auto = float(a.self_score or 0.0), False
        rows.append({"item_id": str(it.id), "choice": a.choice, "text": a.text, "score": score, "auto": auto})
        results.append(MockAnswerResult(item_id=it.id, score=score, auto=auto))
    if not rows:
        raise ValueError("no answers")
    total = sum(r.score for r in results)
    db.add(MockExamAttempt(user_id=user_id, exam_id=e.id, answers=rows, score=total, total=len(rows)))
    db.commit()
    return MockAttemptOut(score=total, total=len(rows), results=results)


def delete(db: Session, user_id: UUID, exam_id: UUID) -> None:
    db.delete(_own(db, user_id, exam_id))
    db.commit()
