"""학습 골격 추출·반영 — core/skeleton(S1 프롬프트·S2 검증) + LLM 호출 + 저장.

extract: 원자문서·저자 목차 → S1(개념) → S2 → 정의 인용 검증 → 관계(검증된 개념 번호로만) → document_skeletons
apply:   그 문서 원자문서에 걸린 노드 연결·간선을 골격 개념·관계로 바꾼다. 원자문서·카드·FSRS는 그대로 —
         학습 상태·원문 쪽 이동·복습은 근거 원자문서(mentions)로 이어진다. 다른 문서에 쓰이는 노드는 지우지 않는다.
"""
from __future__ import annotations

import logging
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.agents import metrics
from app.agents._shared import llm_call_row, lock_user
from app.agents.qa import _make_similarity_fn
from app.config import get_settings
from app.core import citation
from app.core import concept_map as cmap
from app.core.anchoring import heading_pages
from app.core.backmatter import strip_back_matter
from app.core.concept_review import ensure_ids
from app.core.doc_profile import brief
from app.core.lang import detect_language
from app.core.llm import LLMProvider, LLMTransportError, StructuredOutputError
from app.core.normalize import norm_key
from app.core.outline import restore_structure
from app.core.parsing import parse_source_detailed
from app.core.providers import EmbeddingProvider
from app.core.skeleton import (
    DROPPED_EDGE,
    RELATION_SYSTEM_PROMPT,
    SYSTEM_PROMPT,
    AtomIndex,
    AtomItem,
    OutlineItem,
    VerifiedConcept,
    VerifiedSkeleton,
    build_relation_prompt,
    build_user_prompt,
    relation_ids_problem,
    relaxed_edges,
    verify,
    verify_relations,
)
from app.core.structure import build_sections
from app.models import (
    AtomicDocument,
    DocumentSection,
    DocumentSkeleton,
    Entity,
    Mention,
    Relation,
    SourceDocument,
)
from app.schemas import SkeletonEdgesOut, SkeletonOut

log = logging.getLogger(__name__)

# 골격 개념 종류 → entities.entity_type(EntityType). 나머지는 concept
_ENTITY_TYPE = {"person": "person", "event": "event", "period": "event", "institution": "organization"}


def _outline(db: Session, src: SourceDocument) -> list[OutlineItem]:
    secs = list(db.scalars(select(DocumentSection).where(DocumentSection.source_id == src.id).order_by(DocumentSection.order_in_source)))
    if secs:
        return [OutlineItem(s.level, s.title, s.page + 1 if s.page is not None else None) for s in secs if s.level <= 3]
    # S0(본문 목차 복원)보다 먼저 처리된 문서 — 원본에서 prepare_document와 같은 순서로 목차만 다시 만든다(DB 쓰기 없음)
    try:
        parsed = parse_source_detailed(Path(src.storage_path).read_bytes(), src.file_type)
    except OSError:
        return []
    body, _ = restore_structure(strip_back_matter(parsed.text)[0])
    pages = heading_pages(parsed.text, parsed.page_spans)
    return [OutlineItem(s.level, s.title, pages[s.title] + 1 if s.title in pages else None)
            for s in build_sections(body) if s.path and s.level <= 3]


def _log_call(db: Session, src: SourceDocument, llm: LLMProvider, purpose: str, res, t0: float, error: str | None = None) -> None:
    db.add(llm_call_row(user_id=src.user_id, agent="skeleton", purpose=purpose, model=getattr(llm, "model", "unknown"),
                        usage=res.usage if res else None,
                        latency_ms=int((time.perf_counter() - t0) * 1000), attempts=res.attempts if res else 1,
                        ok=res is not None, error=error, source_id=src.id))


def check_definitions(vs: VerifiedSkeleton, atoms: list[AtomicDocument], embedder: EmbeddingProvider) -> list[bool | None]:
    """정의 문장 인용 검증. 근거 원자문서 본문과 같은 임베딩 모델로 다시 잰다(저장 벡터와 모델이 다를 수 있다).
    임베딩 서버가 실패하면 None — 검증하지 못한 정의는 화면에 보이지 않는다(조용히 통과시키지 않는다)."""
    retrieved = {atoms[i].id: atoms[i].body_md for c in vs.concepts for i in c.evidence}
    claims = [citation.Claim(c.definition, tuple(atoms[i].id for i in c.evidence)) for c in vs.concepts]
    try:
        res = citation.verify(claims, retrieved, similarity_fn=_make_similarity_fn(embedder), lang_fn=detect_language)
    except Exception as exc:  # noqa: BLE001 — 임베딩 서버 오류(로컬 메모리 부족 등)
        log.warning("skeleton definition check failed: %s", exc)
        return [None] * len(vs.concepts)
    return [ch.is_publishable for ch in res.claims]


def _map_reduce(db: Session, src: SourceDocument, llm: LLMProvider, atoms: list[AtomicDocument],
                items: list[AtomItem]) -> SkeletonOut:
    """개념 지도 맵-리듀스(core/concept_map). 절마다 원문 전문 + 지금까지의 개념 목록 → 개념, 끝에 목록만 보고 정리.
    맵은 차례로 부른다 — 다음 절이 앞 절의 개념을 알아야 같은 개념을 다시 만들지 않는다."""
    sec_title = {s.id: " > ".join(s.path[:2]) for s in db.scalars(select(DocumentSection).where(DocumentSection.source_id == src.id))}
    section_of = [sec_title.get(a.section_id, "") for a in atoms]
    doc_brief = brief(src.doc_profile)
    known: list[cmap.Known] = []
    for sec in cmap.sections(items, section_of):
        ids = {k.kid for k in known}
        t0 = time.perf_counter()
        try:
            res = llm.structured(cmap.SectionConceptsOut, system=cmap.MAP_SYSTEM_PROMPT, temperature=0.0,
                                 user=cmap.build_map_prompt(src.filename, src.profile, sec, items, known, lang=src.lang, brief=doc_brief),
                                 check=lambda out, sec=sec, ids=ids: cmap.map_problem(out, sec, ids))
        except LLMTransportError:
            raise    # 모델 서버에 닿지 못함 — 단계를 멈춘다(호출부가 예전 관계로 되돌린다)
        except StructuredOutputError as exc:
            # 고쳐 내게 해도 틀린 절 하나는 건너뛴다 — 그 절의 개념은 다른 절·리듀스가 받거나 빠진다(문서 전체를 버리지 않는다)
            _log_call(db, src, llm, "concept_map", None, t0, error=str(exc)[:500])
            continue
        _log_call(db, src, llm, "concept_map", res, t0)
        cmap.absorb(known, res.parsed, sec)
    if not known:
        # 개념이 하나도 없으면 실패로 올린다 — 빈 골격을 반영하면 이 문서의 노드(승격 게이트 결과)가 전부 지워진다.
        # 호출부(_skeleton_stage)가 예전 방식(공출현 관계)으로 되돌아간다
        raise StructuredOutputError("concept map found no concepts")
    outline = [s.title for s in db.scalars(select(DocumentSection).where(DocumentSection.source_id == src.id, DocumentSection.level <= 2)
                                           .order_by(DocumentSection.order_in_source))]
    t0 = time.perf_counter()
    red = llm.structured(cmap.ConceptReduceOut, system=cmap.REDUCE_SYSTEM_PROMPT, temperature=0.0,
                         user=cmap.build_reduce_prompt(src.filename, outline, known, len(items), lang=src.lang, brief=doc_brief),
                         check=lambda out: cmap.reduce_problem(out, known))
    _log_call(db, src, llm, "concept_reduce", red, t0)
    return cmap.assemble(red.parsed, known)


def extract(db: Session, source_id: UUID, *, llm: LLMProvider, rel_llm: LLMProvider | None = None,
            embedder: EmbeddingProvider, max_chars: int = 60_000) -> DocumentSkeleton:
    src = db.get(SourceDocument, source_id)
    if src is None:
        raise ValueError(f"source_document not found: {source_id}")
    existing = db.get(DocumentSkeleton, src.id)
    if existing is not None and existing.reviewed_at is not None:
        # 사람이 고친 골격 — 다시 뽑아 조용히 덮지 않는다. 호출자는 이것을 그대로 반영한다
        log.info("skeleton for %s was reviewed by the user — not re-extracting", src.id)
        return existing
    atoms = list(db.scalars(select(AtomicDocument).where(AtomicDocument.source_id == src.id).order_by(AtomicDocument.order_in_source)))
    items = [AtomItem(i, a.title, a.body_md, a.page_start + 1 if a.page_start is not None else None, a.function_tag)
             for i, a in enumerate(atoms)]
    rel_llm = rel_llm or llm

    if get_settings().ingest_concepts == "map":
        sk_out = _map_reduce(db, src, llm, atoms, items)
    else:   # 예전 S1 — 원자문서 앞부분만 보고 한 번에
        t0 = time.perf_counter()
        prompt = build_user_prompt(src.filename, src.profile, _outline(db, src), items, lang=src.lang, max_chars=max_chars,
                                   brief=brief(src.doc_profile))
        res = llm.structured(SkeletonOut, system=SYSTEM_PROMPT, user=prompt, temperature=0.0)
        _log_call(db, src, llm, "skeleton", res, t0)
        sk_out = res.parsed
    vs = verify(sk_out, items)
    ok = check_definitions(vs, atoms, embedder)

    t1 = time.perf_counter()
    er = rel_llm.structured(SkeletonEdgesOut, system=RELATION_SYSTEM_PROMPT,
                            user=build_relation_prompt(vs, items, lang=src.lang, brief=brief(src.doc_profile)), temperature=0.0,
                            check=lambda out: relation_ids_problem(out, len(vs.concepts)))
    _log_call(db, src, rel_llm, "skeleton_relations", er, t1)
    verify_relations(er.parsed, vs, items)

    ids = [str(a.id) for a in atoms]
    row = db.get(DocumentSkeleton, src.id) or DocumentSkeleton(source_id=src.id, user_id=src.user_id)
    row.model = getattr(llm, "model", "?") + ("" if rel_llm is llm else f" / {getattr(rel_llm, 'model', '?')}")
    row.summary, row.background = vs.summary, vs.background
    row.topics = [{"title": t, "author_heading": h, "concepts": [
        {"name": c.name, "aliases": c.aliases, "kind": c.kind, "importance": c.importance, "definition": c.definition,
         "definition_ok": ok[n], "evidence_atomic_ids": [ids[i] for i in c.evidence], "entity_id": None}
        for n, c in enumerate(vs.concepts) if c.topic == ti]}
        for ti, (t, h) in enumerate(zip(vs.topics, vs.author_headings, strict=True))]
    row.topics = ensure_ids(row.topics)   # 개념 번호(cid) — 사람이 고쳐도 같은 개념을 가리킨다
    row.relations = [{"source": r.source, "predicate": r.predicate, "target": r.target, "reason": r.reason,
                      "evidence_atomic_ids": [ids[i] for i in r.evidence]} for r in vs.relations]
    row.dropped = [list(d) for d in vs.dropped]
    row.applied_at = None
    db.add(row)
    db.flush()
    return row


def relink(db: Session, source_id: UUID, *, rel_llm: LLMProvider) -> DocumentSkeleton:
    """관계 단계만 다시(개념·정의·근거는 그대로) — 관계 프롬프트·검증 규칙을 고친 뒤 판단 1회로 다시 잰다(전체 재처리의 수십 분의 일).
    사람이 고친 골격은 건드리지 않는다. 버린 것 목록에서 관계 항목만 새것으로 바꾸고 apply로 노드·간선을 다시 만든다."""
    src = db.get(SourceDocument, source_id)
    row = db.get(DocumentSkeleton, source_id)
    if src is None or row is None:
        raise ValueError(f"skeleton not found: {source_id}")
    if row.reviewed_at is not None:
        return row
    atoms = list(db.scalars(select(AtomicDocument).where(AtomicDocument.source_id == src.id).order_by(AtomicDocument.order_in_source)))
    items = [AtomItem(i, a.title, a.body_md, a.page_start + 1 if a.page_start is not None else None, a.function_tag)
             for i, a in enumerate(atoms)]
    pos = {str(a.id): i for i, a in enumerate(atoms)}
    concepts = [VerifiedConcept(ti, c["name"], c.get("aliases", []), c.get("kind", "concept"), c.get("importance", "core"),
                                c.get("definition", ""), [pos[a] for a in c["evidence_atomic_ids"] if a in pos])
                for ti, t in enumerate(row.topics) for c in t["concepts"] if not c.get("removed")]
    vs = VerifiedSkeleton(row.summary, row.background, [t["title"] for t in row.topics],
                          [t.get("author_heading") for t in row.topics], concepts, [])
    t1 = time.perf_counter()
    er = rel_llm.structured(SkeletonEdgesOut, system=RELATION_SYSTEM_PROMPT,
                            user=build_relation_prompt(vs, items, lang=src.lang, brief=brief(src.doc_profile)), temperature=0.0,
                            check=lambda out: relation_ids_problem(out, len(vs.concepts)))
    _log_call(db, src, rel_llm, "skeleton_relations", er, t1)
    verify_relations(er.parsed, vs, items)
    ids = [str(a.id) for a in atoms]
    row.relations = [{"source": r.source, "predicate": r.predicate, "target": r.target, "reason": r.reason,
                      "evidence_atomic_ids": [ids[i] for i in r.evidence]} for r in vs.relations]
    row.dropped = [d for d in row.dropped if not DROPPED_EDGE.match(str(d[0]))] + [list(d) for d in vs.dropped]
    apply(db, row)
    return row


def apply(db: Session, sk: DocumentSkeleton, *, embedder: EmbeddingProvider | None = None) -> dict:
    """골격을 노드·간선에 반영한다. 반환: 개수 요약. 재실행해도 같은 결과(이 문서의 연결을 먼저 지우고 다시 만든다)."""
    user_id = sk.user_id
    lock_user(db, user_id)   # 고아 노드 판정·삭제를 같은 사용자의 다른 문서 처리(승격 게이트)와 겹치지 않게(코드 리뷰 2026-10-12)
    atom_ids = set(db.scalars(select(AtomicDocument.id).where(AtomicDocument.source_id == sk.source_id)))
    before = set(db.scalars(select(Mention.entity_id).where(Mention.atomic_id.in_(atom_ids)).distinct()))
    db.execute(delete(Relation).where(Relation.user_id == user_id, Relation.evidence_atomic_id.in_(atom_ids)))
    db.execute(delete(Mention).where(Mention.atomic_id.in_(atom_ids)))
    db.flush()

    # 근거 원자문서를 다시 매긴다(정의하는 곳을 앞으로, 저장된 근거는 힌트) — 반영 규칙이 바뀌어도 LLM 없이 고쳐진다
    atoms = list(db.scalars(select(AtomicDocument).where(AtomicDocument.source_id == sk.source_id).order_by(AtomicDocument.order_in_source)))
    pos = {str(a.id): i for i, a in enumerate(atoms)}
    index = AtomIndex([AtomItem(i, a.title, a.body_md, None, a.function_tag) for i, a in enumerate(atoms)])
    by_norm = {k: e for e in db.scalars(select(Entity).where(Entity.user_id == user_id)) for k in [e.norm_key or norm_key(e.name)]}
    entity_of: dict[str, Entity] = {}
    topics = ensure_ids(sk.topics)   # JSONB는 새 객체로 다시 넣어야 저장된다. 개념 번호(cid)가 없으면 붙인다
    new_names: list[Entity] = []
    for t in topics:
        for c in t["concepts"]:
            if c.get("removed"):   # 사용자가 뺀 개념 — 노드·간선을 만들지 않는다. 원자문서·카드·FSRS는 그대로
                c["entity_id"] = None
                continue
            ranked = index.rank_evidence([c["name"], *c.get("aliases", [])], [pos[a] for a in c["evidence_atomic_ids"] if a in pos])
            if ranked:
                c["evidence_atomic_ids"] = [str(atoms[i].id) for i in ranked]
            key = norm_key(c["name"])
            e = by_norm.get(key)
            if e is not None and e.name != c["name"] and db.scalar(select(Mention.atomic_id).where(Mention.entity_id == e.id)
                                                                   .limit(1)) is None \
                    and db.scalar(select(Entity.id).where(Entity.user_id == user_id, Entity.name == c["name"],
                                                          Entity.entity_type == e.entity_type)) is None:
                e.name = c["name"]   # 표기만 다른 이름(예: 검수에서 fork → fork()) — 다른 문서가 안 쓰는 노드면 골격 표기를 따른다
            if e is None:
                # 같은 이름·유형의 노드가 다른 정규화 키로 이미 있으면(승격 게이트의 약어 병합 등) 그 노드를 쓴다 — 새로 만들면
                # uq_entity 위반으로 골격 반영 전체가 실패하고 공출현 관계로 되돌아갔다(OS 2장 실처리 2026-10-14)
                e = db.scalar(select(Entity).where(Entity.user_id == user_id, Entity.name == c["name"],
                                                   Entity.entity_type == _ENTITY_TYPE.get(c["kind"], "concept")))
                if e is not None:
                    by_norm[key] = e
            if e is None:
                e = Entity(user_id=user_id, name=c["name"], entity_type=_ENTITY_TYPE.get(c["kind"], "concept"), norm_key=key,
                           lang=None)
                db.add(e)
                db.flush()
                by_norm[key] = e
                new_names.append(e)
            c["entity_id"] = str(e.id)
            entity_of[c["name"]] = e
            for aid in c["evidence_atomic_ids"]:
                if UUID(aid) in atom_ids:
                    db.merge(Mention(atomic_id=UUID(aid), entity_id=e.id, confidence=1.0))
    if embedder is not None and new_names:
        try:  # 새 노드의 이름 벡터(병합 후보·검색용). 실패해도 반영은 계속한다
            for e, v in zip(new_names, embedder.embed([e.name for e in new_names]), strict=True):
                e.dense = v
        except Exception as exc:  # noqa: BLE001
            log.warning("skeleton entity embedding failed: %s", exc)
    edges = relaxed = 0

    def insert(sid: UUID, oid: UUID, predicate: str, ev: UUID | None, tier: str) -> bool:
        if sid == oid or db.scalar(select(Relation.id).where(Relation.subject_id == sid, Relation.object_id == oid,
                                                             Relation.predicate == predicate)):
            return False
        db.add(Relation(user_id=user_id, subject_id=sid, object_id=oid, predicate=predicate, confidence=1.0, evidence_atomic_id=ev,
                        direction_check="unverified" if predicate == "PART_OF" else None, tier=tier))
        return True

    for r in sk.relations:
        s, o = entity_of.get(r["source"]), entity_of.get(r["target"])
        if s is not None and o is not None:
            ev = next((UUID(a) for a in r["evidence_atomic_ids"] if UUID(a) in atom_ids), None)
            edges += insert(s.id, o.id, r["predicate"], ev, "strict")
    # 넓게 보기 간선(보기 보조) — 저장된 골격과 원자문서로 계산한다(LLM 다시 부르지 않음)
    items = [AtomItem(i, a.title, a.body_md) for i, a in enumerate(atoms)]
    concepts = [(c["name"], c.get("aliases", [])) for t in topics for c in t["concepts"] if not c.get("removed")]
    strict = [(r["source"], r["target"]) for r in sk.relations if r["source"] in entity_of and r["target"] in entity_of]
    for r in relaxed_edges(concepts, strict, [tuple(d) for d in sk.dropped], items):
        s, o = entity_of.get(r.source), entity_of.get(r.target)
        if s is not None and o is not None:
            relaxed += insert(s.id, o.id, r.predicate, atoms[r.evidence[0]].id if r.evidence else None, "relaxed")
    db.flush()
    # 이 문서에서만 쓰이던 옛 노드(이제 어느 원자문서에도 없는 것)를 지운다 — 다른 문서의 노드는 남는다
    used = set(db.scalars(select(Mention.entity_id).where(Mention.entity_id.in_(before)).distinct()))
    orphans = [e for e in before if e not in used]
    if orphans:
        db.execute(update(Entity).where(Entity.canonical_id.in_(orphans)).values(canonical_id=None))
        db.execute(delete(Entity).where(Entity.id.in_(orphans)))
    sk.topics = topics
    sk.applied_at = datetime.now(UTC)
    src = db.get(SourceDocument, sk.source_id)
    if src is not None:   # 자료 목록의 "개념 N"은 처리 때 기록한 progress.concepts를 보인다 — 골격 개념 수로 바꾼다(JSONB는 새 객체로)
        src.progress = {**(src.progress or {}), "concepts": len(entity_of)}
    db.flush()
    metrics.recompute_node_metrics(db, user_id)
    return {"concepts": len(entity_of), "edges": edges, "relaxed_edges": relaxed, "removed_nodes": len(orphans),
            "new_nodes": len(new_names)}
