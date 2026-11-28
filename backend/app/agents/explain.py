"""개념의 쉬운 설명(지연 생성, alembic 0029) — 개념을 처음 열 때 한 번 만들고 다시 쓴다.

근거: 골격 개념이면 그 근거 원자문서(최대 3), 아니면 이름이 나오는 원자문서 중 설명에 가까운 것부터. 선수 개념 이름도 준다.
bulk 모델 1회(출력 검사 → 고쳐 쓰기 1번). doc 문장은 인용 검증을 통과한 것만 남기고, general은 번호·숫자 금지·최대 2문장.
생성 전에 사용량 한도를 본다. 프롬프트·검사는 core/explain.
"""
from __future__ import annotations

import time
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agents import graph_view
from app.agents._shared import default_embedding_provider, default_llm_provider, llm_call_row
from app.agents.cards import make_similarity_fn as _make_similarity_fn
from app.agents.usage import ensure_budget
from app.core import citation, learning_map
from app.core import explain as rules
from app.core.doc_profile import brief
from app.core.lang import detect_language
from app.core.llm import LLMProvider, StructuredOutputError
from app.models import AtomicDocument, ConceptExplanation, Entity, Mention, Relation, SourceDocument
from app.schemas import ConceptExplainGen, ConceptExplainOut, ExplainSentenceOut

AGENT = "explain"
MAX_EVIDENCE = 3


def _out(row: ConceptExplanation, atoms: dict[UUID, AtomicDocument]) -> ConceptExplainOut:
    sents = []
    for s in row.sentences:
        aid = UUID(s["atomic_id"]) if s.get("atomic_id") else None
        a = atoms.get(aid) if aid else None
        sents.append(ExplainSentenceOut(kind=s["kind"], text=s["text"], atomic_id=aid, source_id=a.source_id if a else None,
                                        page=a.page_start + 1 if a and a.page_start is not None else None))
    return ConceptExplainOut(entity_id=row.entity_id, lang=row.lang, sentences=sents, created_at=row.created_at)


def _atoms_of(db: Session, row: ConceptExplanation) -> dict[UUID, AtomicDocument]:
    ids = [UUID(s["atomic_id"]) for s in row.sentences if s.get("atomic_id")]
    return {a.id: a for a in db.scalars(select(AtomicDocument).where(AtomicDocument.id.in_(ids)))} if ids else {}


def _own_entity(db: Session, user_id: UUID, entity_id: UUID) -> Entity:
    e = db.get(Entity, entity_id)
    if e is None or e.user_id != user_id:
        raise LookupError("entity")
    return e


def get(db: Session, user_id: UUID, entity_id: UUID, lang: str) -> ConceptExplainOut | None:
    _own_entity(db, user_id, entity_id)
    row = db.scalar(select(ConceptExplanation).where(ConceptExplanation.user_id == user_id,
                                                     ConceptExplanation.entity_id == entity_id, ConceptExplanation.lang == lang))
    return _out(row, _atoms_of(db, row)) if row else None


def _evidence(db: Session, user_id: UUID, e: Entity) -> tuple[list[AtomicDocument], str | None]:
    """(근거 원자문서, 검증된 정의). 골격 근거가 먼저, 모자라면 이름이 나오는 원자문서 중 설명에 가까운 순서."""
    atoms = list(db.scalars(select(AtomicDocument).join(Mention, Mention.atomic_id == AtomicDocument.id)
                            .where(Mention.entity_id == e.id, AtomicDocument.user_id == user_id)
                            .order_by(AtomicDocument.order_in_source)))
    by_id = {a.id: a for a in atoms}
    sk = graph_view.skeleton_concept(db, user_id, e.id, list({a.source_id for a in atoms}))
    picked: list[AtomicDocument] = []
    definition = None
    if sk:
        picked = [by_id[UUID(x)] for x in sk.get("evidence_atomic_ids", []) if UUID(x) in by_id]
        definition = sk.get("user_definition") or (sk["definition"] if sk.get("definition_ok") else None)
    rest = [a for a in atoms if a not in picked]
    best = learning_map.pick_explanation(   # 이름이 제목·첫 문장에 나오는 원자문서가 앞
        learning_map.ConceptIn(e.id, e.name, 0, True, "", 0.0, 0),
        [learning_map.AtomIn(a.id, a.title, a.body_md, a.order_in_source, a.function_tag, a.page_start) for a in rest])
    if best:
        rest.sort(key=lambda a: a.id != best.id)
    return (picked + rest)[:MAX_EVIDENCE], definition


def create(db: Session, user_id: UUID, entity_id: UUID, lang: str, *, llm: LLMProvider | None = None,
           embedder=None) -> ConceptExplainOut:
    e = _own_entity(db, user_id, entity_id)
    have = get(db, user_id, entity_id, lang)
    if have:
        return have
    ev, definition = _evidence(db, user_id, e)
    if not ev:
        raise ValueError("no evidence")
    ensure_budget(db, user_id)
    prereqs = list(db.scalars(select(Entity.name).join(Relation, Relation.object_id == Entity.id).where(
        Relation.user_id == user_id, Relation.subject_id == e.id, Relation.predicate == "REQUIRES",
        Relation.tier.is_distinct_from("relaxed")).limit(3)))
    src = db.get(SourceDocument, ev[0].source_id)
    llm = llm or default_llm_provider("bulk")
    prompt = rules.build_prompt(e.name, definition, [rules.Evidence(a.id, a.title, a.body_md) for a in ev], prereqs,
                                lang=lang, brief=brief(src.doc_profile) if src else "")
    t0 = time.monotonic()
    try:
        res = llm.structured(ConceptExplainGen, system=rules.SYSTEM_PROMPT, user=prompt,
                             check=lambda out: rules.problem(out, len(ev)), max_tokens=rules.MAX_OUTPUT_TOKENS)
    except StructuredOutputError as exc:
        db.add(llm_call_row(user_id=user_id, agent=AGENT, purpose="concept_explain", model=getattr(llm, "model", "?"),
                            latency_ms=int((time.monotonic() - t0) * 1000), ok=False, error=str(exc)[:500],
                            source_id=src.id if src else None))
        db.commit()
        raise RuntimeError("explain failed") from exc
    db.add(llm_call_row(user_id=user_id, agent=AGENT, purpose="concept_explain", model=getattr(llm, "model", "?"),
                        usage=res.usage, latency_ms=int((time.monotonic() - t0) * 1000), source_id=src.id if src else None))
    docs, general, _dropped = rules.tidy(res.parsed)
    claims = [citation.Claim(text, tuple(ev[r - 1].id for r in refs if 1 <= r <= len(ev))) for text, refs in docs]
    verified = citation.verify(claims, {a.id: a.body_md for a in ev},
                               similarity_fn=_make_similarity_fn(embedder or default_embedding_provider()), lang_fn=detect_language)
    sentences = [{"kind": "doc", "text": c.claim.text, "atomic_id": str(c.claim.source_ids[0])}
                 for c in verified.claims if c.is_publishable and c.claim.source_ids]
    sentences += [{"kind": "general", "text": g} for g in general]
    row = ConceptExplanation(user_id=user_id, entity_id=e.id, lang=lang, sentences=sentences, model=getattr(llm, "model", "?"))
    db.add(row)
    try:
        db.commit()
    except IntegrityError:          # 같은 개념을 두 번 동시에 열었다 — 먼저 만든 것을 쓴다
        db.rollback()
        return get(db, user_id, entity_id, lang)  # type: ignore[return-value]
    return _out(row, {a.id: a for a in ev})
