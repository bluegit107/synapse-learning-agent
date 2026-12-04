"""승인 큐 보조 에이전트. status를 절대 변경하지 않는다.

엔티티 병합 후보(merge_suggestions)는 ingestion.py가 임베딩 유사도만으로 이미 만들어뒀다
(core/resolve.py, 유사도 ≥ 0.85). 여기서는 그 후보에 LLM 이진 판정을 붙여 사용자가 승인
큐에서 더 빨리 결정할 수 있게 참고 정보(llm_verdict)만 채운다 — 확정은 여전히 사람이 한다.
"""
from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents._shared import default_llm_provider
from app.agents.metrics import recompute_node_metrics
from app.core.guard import DATA_RULE
from app.core.llm import LLMProvider, StructuredOutputError
from app.db import SessionLocal
from app.models import ConceptCandidate, Entity, Mention, MergeSuggestion, Relation
from app.schemas import MergeVerdictOut


class MergeSuggestionNotFound(LookupError):
    """존재하지 않거나 다른 사용자 소유의 제안 — IDOR 방지를 위해 404로만 노출한다(라우터에서 변환)."""


class MergeSuggestionNotPending(ValueError):
    def __init__(self, status: str):
        self.status = status
        super().__init__(f"merge suggestion is already {status}")

SYSTEM_PROMPT = """당신은 두 엔티티 이름이 같은 실세계 대상을 가리키는지 판정하는 도구입니다.
표기 차이(동의어, 줄임말, 다국어 번역, 오탈자)는 같은 대상으로 봅니다. 실제로 다른 대상이면
same_entity를 false로 하세요. reason에 판단 근거를 한 문장으로 남기세요."""


def _build_prompt(a: Entity, b: Entity) -> str:
    return f"엔티티 A: {a.name} ({a.entity_type})\n엔티티 B: {b.name} ({b.entity_type})\n같은 대상입니까?"


def review_pending_merges(
    user_id: UUID, limit: int = 50, *, db: Session | None = None, llm: LLMProvider | None = None,
) -> dict:
    """유사도 임계치를 넘긴 pending 항목 중 아직 llm_verdict가 없는 것만 판정한다.

    이미 llm_verdict가 채워진 항목은 다시 묻지 않는다 — 재실행해도 토큰을 또 쓰지 않게.
    반환은 {reviewed, same, different, unsure} 요약만(원문 없음, 5.2).
    """
    owns_db = db is None
    db = db or SessionLocal()
    llm = llm or default_llm_provider("bulk")
    try:
        pending = db.scalars(
            select(MergeSuggestion)
            .where(
                MergeSuggestion.user_id == user_id,
                MergeSuggestion.status == "pending",
                MergeSuggestion.llm_verdict.is_(None),
            )
            .limit(limit)
        ).all()

        same = different = unsure = 0
        for suggestion in pending:
            entity_a = db.get(Entity, suggestion.entity_a)
            entity_b = db.get(Entity, suggestion.entity_b)
            if entity_a is None or entity_b is None:
                unsure += 1
                continue
            try:
                result = llm.structured(
                    MergeVerdictOut, system=SYSTEM_PROMPT, user=_build_prompt(entity_a, entity_b),
                )
            except StructuredOutputError:
                unsure += 1
                continue
            if result.parsed.same_entity:
                suggestion.llm_verdict = "same"
                same += 1
            else:
                suggestion.llm_verdict = "different"
                different += 1

        db.commit()
        return {"reviewed": len(pending), "same": same, "different": different, "unsure": unsure}
    finally:
        if owns_db:
            db.close()


def list_pending_merges(user_id: UUID, db: Session, limit: int = 50) -> list[dict]:
    """승인 큐 목록. 화면에 바로 쓸 수 있게 엔티티 이름까지 펼쳐서 반환한다."""
    rows = db.scalars(
        select(MergeSuggestion)
        .where(MergeSuggestion.user_id == user_id, MergeSuggestion.status == "pending")
        .order_by(MergeSuggestion.similarity.desc())
        .limit(limit)
    ).all()
    out = []
    for r in rows:
        entity_a = db.get(Entity, r.entity_a)
        entity_b = db.get(Entity, r.entity_b)
        out.append({
            "id": r.id,
            "entity_a": {"id": r.entity_a, "name": entity_a.name if entity_a else None},
            "entity_b": {"id": r.entity_b, "name": entity_b.name if entity_b else None},
            "similarity": r.similarity,
            "llm_verdict": r.llm_verdict,
            "created_at": r.created_at,
        })
    return out


def _get_pending_suggestion(db: Session, suggestion_id: UUID, user_id: UUID) -> MergeSuggestion:
    suggestion = db.get(MergeSuggestion, suggestion_id)
    if suggestion is None or suggestion.user_id != user_id:
        raise MergeSuggestionNotFound(str(suggestion_id))
    if suggestion.status != "pending":
        raise MergeSuggestionNotPending(suggestion.status)
    return suggestion


def reject_merge(db: Session, suggestion_id: UUID, user_id: UUID) -> dict:
    suggestion = _get_pending_suggestion(db, suggestion_id, user_id)
    suggestion.status = "rejected"
    db.commit()
    return {"id": str(suggestion.id), "status": "rejected"}


def apply_merge(db: Session, suggestion_id: UUID, user_id: UUID, *, recompute: bool = True) -> dict:
    """승인된 병합을 실제로 실행한다 — entity_b를 entity_a로 흡수한다.

    승인 시에만 엔티티를 실제로 합친다(자동 경로 없음). mentions/relations는 먼저
    entity_a로 옮기고(충돌하면 중복이므로 버림), 그다음 entity_b를 지운다 — 순서를 반대로
    하면 CASCADE가 mentions/relations를 먼저 날려버려 그래프 구조가 유실된다.
    """
    suggestion = _get_pending_suggestion(db, suggestion_id, user_id)
    keep_id, drop_id = suggestion.entity_a, suggestion.entity_b

    existing_mention_atomics = {
        m.atomic_id for m in db.scalars(select(Mention).where(Mention.entity_id == keep_id))
    }
    for m in db.scalars(select(Mention).where(Mention.entity_id == drop_id)).all():
        if m.atomic_id in existing_mention_atomics:
            db.delete(m)
        else:
            m.entity_id = keep_id
            existing_mention_atomics.add(m.atomic_id)

    existing_relation_keys = {
        (r.subject_id, r.object_id, r.predicate)
        for r in db.scalars(
            select(Relation).where((Relation.subject_id == keep_id) | (Relation.object_id == keep_id))
        )
    }
    touched = db.scalars(
        select(Relation).where((Relation.subject_id == drop_id) | (Relation.object_id == drop_id))
    ).all()
    for r in touched:
        new_subject = keep_id if r.subject_id == drop_id else r.subject_id
        new_object = keep_id if r.object_id == drop_id else r.object_id
        if new_subject == new_object:
            db.delete(r)  # 병합으로 자기참조가 되면 의미가 없다
            continue
        key = (new_subject, new_object, r.predicate)
        if key in existing_relation_keys:
            db.delete(r)  # entity_a 쪽에 이미 같은 관계가 있다 — 중복
        else:
            r.subject_id, r.object_id = new_subject, new_object
            existing_relation_keys.add(key)

    db.flush()

    # merge_suggestions.entity_a/entity_b는 ON DELETE CASCADE다 — entity_b를 지우면 이 제안
    # 자체가(그리고 entity_b를 걸고 있던 다른 제안들도) DB에서 함께 사라진다. 그래서 여기서
    # status를 "approved"로 갱신하지 않는다 — 곧 지워질 행을 UPDATE하면 StaleDataError가 나고,
    # 명시적으로 db.delete()해도 이미 사라진 행이라 0-rows 경고만 남는다. 승인 기록을 영구
    # 보존하려면 FK를 SET NULL로 바꾸는 스키마 변경(ADR)이 필요하다 — 지금은 "entity_b가
    # 더 이상 존재하지 않는다"는 사실 자체가 병합됐다는 증거다.
    suggestion_id_str = str(suggestion.id)
    # 흡수된 쪽 이름의 승격 후보도 살아남은 엔티티를 가리키게 — 안 하면 다음 업로드의 승격 게이트가 옛 이름으로 엔티티를
    # 새로 만들어 승인한 병합이 되돌아간다(코드 리뷰 2026-10-12)
    db.query(ConceptCandidate).filter(ConceptCandidate.user_id == user_id, ConceptCandidate.entity_id == drop_id)         .update({ConceptCandidate.entity_id: keep_id}, synchronize_session=False)
    db.query(Entity).filter(Entity.id == drop_id).delete()
    # 그래프 지표를 바로 다시 계산한다 — 안 하면 흡수된 엔티티의 node_metrics 행이 남고, 합쳐진 쪽의
    # degree가 옛값이라 "고립"으로 잘못 보이다가 다음 업로드 때에야 고쳐졌다. 일괄 승인은 끝에 한 번만(recompute=False).
    if recompute:
        recompute_node_metrics(db, user_id)
    db.commit()
    return {"id": suggestion_id_str, "status": "approved", "merged_into": str(keep_id), "removed": str(drop_id)}


def bulk_approve(db: Session, suggestion_ids: list[UUID], user_id: UUID) -> dict:
    """: 고신뢰 구간을 체크박스로 한꺼번에 승인한다.

    하나씩 apply_merge를 호출한다 — 병합 로직을 두 곳에 두지 않기 위해서다. 존재하지 않거나
    이미 처리된 항목은 조용히 건너뛰고 요약에 남긴다(하나 실패했다고 나머지를 막지 않는다).
    """
    approved, skipped = [], []
    for sid in suggestion_ids:
        try:
            apply_merge(db, sid, user_id, recompute=False)   # 건마다 그래프 전체 재계산하지 않는다(코드 리뷰 2026-10-12)
            approved.append(str(sid))
        except (MergeSuggestionNotFound, MergeSuggestionNotPending):
            skipped.append(str(sid))
    if approved:
        recompute_node_metrics(db, user_id)
        db.commit()
    return {"approved": approved, "skipped": skipped}

# 믿을 수 없는 글 속 지시는 데이터(core/guard, 12-04)
SYSTEM_PROMPT = SYSTEM_PROMPT + DATA_RULE
