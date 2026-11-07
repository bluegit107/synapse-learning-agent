"""언어 습득형 워크플로 추출·반영 — core/expressions(L1 프롬프트·L2 검증) + LLM 호출 + 저장.

extract: 원자문서 → L1(에이전트: 무엇이 익힐 표현인가·뜻) → L2(도구: 원문 글자 대조·잡음·중복·분량) → document_skeletons(mode=expressions)
apply:   이 문서는 그래프 노드로 보지 않는다 — 공통 단계(승격 게이트)가 이 문서에 걸어 둔 노드 연결·간선을 걷어 내고,
         이 문서에서만 쓰이던 노드는 지운다(다른 문서의 노드는 남는다). 원자문서·카드·FSRS는 그대로.
"""
from __future__ import annotations

import time
from datetime import UTC, datetime

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.agents import metrics
from app.agents._shared import llm_call_row, lock_user
from app.core.expressions import SYSTEM_PROMPT, ExpressionsOut, build_user_prompt, verify
from app.core.llm import LLMProvider
from app.core.skeleton import AtomItem
from app.models import AtomicDocument, DocumentSkeleton, Entity, Mention, Relation, SourceDocument

LEARNER_LANG = "ko"


def extract(db: Session, source_id, *, llm: LLMProvider) -> DocumentSkeleton:
    src = db.get(SourceDocument, source_id)
    if src is None:
        raise ValueError(f"source_document not found: {source_id}")
    atoms = list(db.scalars(select(AtomicDocument).where(AtomicDocument.source_id == src.id).order_by(AtomicDocument.order_in_source)))
    items = [AtomItem(i, a.title, a.body_md, a.page_start + 1 if a.page_start is not None else None, a.function_tag)
             for i, a in enumerate(atoms)]
    t0 = time.perf_counter()
    res = llm.structured(ExpressionsOut, system=SYSTEM_PROMPT, temperature=0.0,
                         user=build_user_prompt(src.filename, items, target_lang=src.lang, learner_lang=LEARNER_LANG))
    db.add(llm_call_row(user_id=src.user_id, agent="expressions", purpose="expressions", model=getattr(llm, "model", "unknown"),
                        usage=res.usage,
                        latency_ms=int((time.perf_counter() - t0) * 1000), attempts=res.attempts, ok=True, source_id=src.id))
    v = verify(res.parsed, items)

    row = db.get(DocumentSkeleton, src.id) or DocumentSkeleton(source_id=src.id, user_id=src.user_id)
    row.mode, row.model = "expressions", getattr(llm, "model", "?")
    row.summary, row.background, row.relations = v.summary, [], []
    row.topics = [{"title": u, "items": [
        {"text": it.text, "gloss": it.gloss, "kind": it.kind, "importance": it.importance, "example": it.example,
         "evidence_atomic_ids": [str(atoms[i].id) for i in it.evidence], "pages": it.pages}
        for it in v.items if it.unit == ui]} for ui, u in enumerate(v.units)]
    row.dropped = [list(d) for d in v.dropped]
    row.applied_at = None
    db.add(row)
    db.flush()
    return row


def apply(db: Session, sk: DocumentSkeleton) -> dict:
    """재실행해도 같은 결과. 반환: 개수 요약."""
    user_id = sk.user_id
    lock_user(db, user_id)   # 고아 노드 판정·삭제를 같은 사용자의 다른 문서 처리(승격 게이트)와 겹치지 않게(코드 리뷰 2026-10-12)
    atom_ids = set(db.scalars(select(AtomicDocument.id).where(AtomicDocument.source_id == sk.source_id)))
    before = set(db.scalars(select(Mention.entity_id).where(Mention.atomic_id.in_(atom_ids)).distinct()))
    db.execute(delete(Relation).where(Relation.user_id == user_id, Relation.evidence_atomic_id.in_(atom_ids)))
    db.execute(delete(Mention).where(Mention.atomic_id.in_(atom_ids)))
    db.flush()
    used = set(db.scalars(select(Mention.entity_id).where(Mention.entity_id.in_(before)).distinct()))
    orphans = [e for e in before if e not in used]
    if orphans:
        db.execute(update(Entity).where(Entity.canonical_id.in_(orphans)).values(canonical_id=None))
        db.execute(delete(Entity).where(Entity.id.in_(orphans)))
    n = sum(len(t["items"]) for t in sk.topics)
    sk.applied_at = datetime.now(UTC)
    src = db.get(SourceDocument, sk.source_id)
    if src is not None:   # 자료 목록의 "개념 N" 대신 표현 수(JSONB는 새 객체로)
        src.progress = {**(src.progress or {}), "concepts": 0, "expressions": n}
    db.flush()
    metrics.recompute_node_metrics(db, user_id)
    return {"expressions": n, "units": len(sk.topics), "removed_nodes": len(orphans)}
