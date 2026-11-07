"""개념 검수(시연 계획) — 사람이 골격 개념을 고치고, 고칠 때마다 그 문서의 노드·간선을 다시 반영한다.

규칙은 core/concept_review(순수 함수), 여기서는 소유권·잠금·감사 기록·반영만. LLM·임베딩 호출 없음(과금 0) —
이름을 고친 노드는 이름 벡터가 비어 있다(교차 언어 개념 찾기는 글자 일치로 먼저 찾으므로 시연 범위에서는 영향 없음).
"""
from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents import skeleton as skeleton_agent
from app.agents.doc_map import NotFound, owned_source
from app.core import concept_review as rules
from app.core.learning_map import first_sentences
from app.core.skeleton import AtomIndex, AtomItem
from app.models import AtomicDocument, ConceptCandidate, ConceptReview, DocumentSkeleton
from app.schemas import (
    ConceptReviewAddRequest,
    ConceptReviewEditRequest,
    ConceptReviewLogOut,
    ConceptReviewOut,
    ConceptSuggestionOut,
    ReviewConceptOut,
    ReviewStatsOut,
    ReviewTopicOut,
)

ReviewError = rules.ReviewError
__all__ = ["NotFound", "ReviewError", "add", "edit", "history", "review", "suggestions"]


def _skeleton(db: Session, user_id: UUID, source_id: UUID, *, lock: bool = False) -> DocumentSkeleton:
    owned_source(db, user_id, source_id)   # 남의 문서면 NotFound(404)
    q = select(DocumentSkeleton).where(DocumentSkeleton.source_id == source_id, DocumentSkeleton.user_id == user_id)
    sk = db.scalar(q.with_for_update() if lock else q)
    if sk is None or sk.applied_at is None:
        raise ReviewError("unavailable", "no applied learning skeleton for this document")
    if sk.mode != "concepts":
        raise ReviewError("unavailable", "concept review is only for concept maps")
    return sk


def _atoms(db: Session, source_id: UUID) -> list[AtomicDocument]:
    return list(db.scalars(select(AtomicDocument).where(AtomicDocument.source_id == source_id)
                           .order_by(AtomicDocument.order_in_source)))


def _out(sk: DocumentSkeleton, atoms: list[AtomicDocument]) -> ConceptReviewOut:
    by_id = {str(a.id): a for a in atoms}
    topics = []
    for ti, t in enumerate(sk.topics):
        cs = []
        for c in t.get("concepts", []):
            ev = next((by_id[a] for a in c.get("evidence_atomic_ids", []) if a in by_id), None)
            text, source = rules.shown_definition(c), "user" if c.get("user_definition") else "model"
            if text is None:
                text, source = (first_sentences(ev.body_md), "atom") if ev else (None, "none")
            orig = c.get("orig") or {}
            cs.append(ReviewConceptOut(
                cid=c.get("cid", ""), name=c["name"],
                original_name=orig.get("name") if orig.get("name") not in (None, c["name"]) else None,
                definition=text, definition_source=source, kind=c.get("kind"), importance=c.get("importance"),
                origin=c.get("origin", "auto"), removed=bool(c.get("removed")), confirmed=bool(c.get("confirmed")),
                changes=rules.changes(c, ti), entity_id=UUID(c["entity_id"]) if c.get("entity_id") else None,
                page=ev.page_start + 1 if ev is not None and ev.page_start is not None else None,
            ))
        topics.append(ReviewTopicOut(index=ti, title=t["title"], concepts=cs))
    return ConceptReviewOut(source_id=sk.source_id, reviewed_at=sk.reviewed_at, topics=topics,
                            stats=ReviewStatsOut(**rules.stats(sk.topics).as_dict()))


def review(db: Session, user_id: UUID, source_id: UUID) -> ConceptReviewOut:
    sk = _skeleton(db, user_id, source_id)
    if any(not c.get("cid") for t in sk.topics for c in t.get("concepts", [])):
        sk.topics = rules.ensure_ids(sk.topics)   # 이 기능 전에 반영된 골격 — 개념 번호만 붙인다(노드·간선은 그대로)
        db.commit()
    return _out(sk, _atoms(db, source_id))


def _commit(db: Session, user_id: UUID, sk: DocumentSkeleton, cid: str, action: str, before: dict, after: dict) -> ConceptReviewOut:
    sk.reviewed_at = sk.reviewed_at or datetime.now(UTC)
    db.add(ConceptReview(user_id=user_id, source_id=sk.source_id, cid=cid, action=action, before=before, after=after))
    skeleton_agent.apply(db, sk)   # 지도·그래프가 같은 골격을 보게 — 이 문서의 노드·간선을 다시 만든다(원자문서·카드·FSRS는 그대로)
    db.commit()
    return _out(sk, _atoms(db, sk.source_id))


def edit(db: Session, user_id: UUID, source_id: UUID, cid: str, req: ConceptReviewEditRequest) -> ConceptReviewOut:
    sk = _skeleton(db, user_id, source_id, lock=True)
    topics, relations, before, after = rules.edit(sk.topics, sk.relations, cid, req.action, name=req.name,
                                                  definition=req.definition, topic=req.topic)
    sk.topics, sk.relations = topics, relations
    return _commit(db, user_id, sk, cid, req.action, before, after)


def add(db: Session, user_id: UUID, source_id: UUID, req: ConceptReviewAddRequest) -> ConceptReviewOut:
    sk = _skeleton(db, user_id, source_id, lock=True)
    atoms = _atoms(db, source_id)
    index = AtomIndex([AtomItem(i, a.title, a.body_md, None, a.function_tag) for i, a in enumerate(atoms)])
    evidence = [str(atoms[i].id) for i in index.rank_evidence([req.name.strip()], [])]
    topics, cid, after = rules.add(sk.topics, name=req.name, definition=req.definition, topic=req.topic,
                                   evidence_atomic_ids=evidence)
    sk.topics = topics
    return _commit(db, user_id, sk, cid, "add", {}, after)


def history(db: Session, user_id: UUID, source_id: UUID, limit: int = 100) -> list[ConceptReviewLogOut]:
    owned_source(db, user_id, source_id)
    rows = db.scalars(select(ConceptReview).where(ConceptReview.source_id == source_id, ConceptReview.user_id == user_id)
                      .order_by(ConceptReview.created_at.desc()).limit(limit))
    return [ConceptReviewLogOut(id=r.id, cid=r.cid, action=r.action, before=r.before, after=r.after, created_at=r.created_at)
            for r in rows]


def suggestions(db: Session, user_id: UUID, source_id: UUID) -> list[ConceptSuggestionOut]:
    """개념 추가 후보(core/concept_review.suggest) — 승격 게이트가 남긴 후보 집계(concept_candidates)를 이 문서로 좁혀 순위를 매긴다."""
    sk = _skeleton(db, user_id, source_id)
    atoms = _atoms(db, source_id)
    pos = {a.id: i for i, a in enumerate(atoms)}
    rows = db.scalars(select(ConceptCandidate).where(ConceptCandidate.user_id == user_id)).all()   # 사용자 단위 표 — 이 문서 것만 남긴다
    cands = [rules.CandidateIn(r.display, mine, r.in_heading) for r in rows
             if (mine := tuple(pos[a] for a in r.atomic_ids if a in pos))]
    by_str = {str(a.id): i for i, a in enumerate(atoms)}
    atom_topic = {by_str[a]: ti for ti, t in enumerate(sk.topics) for c in t.get("concepts", [])
                  for a in c.get("evidence_atomic_ids", []) if a in by_str}
    defs = {i for i, a in enumerate(atoms) if a.function_tag == "definition"}
    out = []
    for sug in rules.suggest(cands, sk.topics, atom_topic, defs):
        ev = atoms[sug.evidence[0]]
        out.append(ConceptSuggestionOut(
            name=sug.name, reason=sug.reason, score=sug.score, atom_count=sug.atom_count, in_heading=sug.in_heading,
            topic=sug.topic, topic_title=sk.topics[sug.topic]["title"] if sug.topic < len(sk.topics) else "",
            atomic_id=ev.id, page=ev.page_start + 1 if ev.page_start is not None else None,
        ))
    return out
