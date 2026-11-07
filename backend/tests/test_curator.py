"""agents/curator.py — LLM 이진 판정이 llm_verdict만 채우고 status는 건드리지 않는지 확인한다.

Postgres가 떠 있어야 돈다. 연결 실패 시 자동 skip(tests/test_ingestion_pipeline.py와 동일 패턴).
"""
import uuid

import pytest

from app.agents import curator
from app.agents.curator import (
    MergeSuggestionNotFound,
    MergeSuggestionNotPending,
    review_pending_merges,
)
from app.core.llm import MockLLMProvider
from app.models import (
    AtomicDocument,
    Entity,
    Mention,
    MergeSuggestion,
    Relation,
    SourceDocument,
    User,
)
from app.schemas import MergeVerdictOut


def _make_user_with_suggestion(db, sim: float = 0.9) -> tuple[User, MergeSuggestion]:
    user = User(email=f"curator-test-{uuid.uuid4().hex[:8]}@example.com", password_hash="x")
    db.add(user)
    db.flush()
    a = Entity(user_id=user.id, name="FSRS", entity_type="concept", dense=[0.01] * 1024)
    b = Entity(user_id=user.id, name="FSRS 알고리즘", entity_type="concept", dense=[0.01] * 1024)
    db.add_all([a, b])
    db.flush()

    suggestion = MergeSuggestion(user_id=user.id, entity_a=a.id, entity_b=b.id, similarity=sim)
    db.add(suggestion)
    db.commit()
    return user, suggestion


def test_same_verdict_fills_llm_verdict_not_status(db):
    user, suggestion = _make_user_with_suggestion(db)
    llm = MockLLMProvider()
    llm.register("MergeVerdictOut", MergeVerdictOut(same_entity=True, reason="동의어"))

    summary = review_pending_merges(user.id, db=db, llm=llm)

    assert summary == {"reviewed": 1, "same": 1, "different": 0, "unsure": 0}
    db.refresh(suggestion)
    assert suggestion.llm_verdict == "same"
    assert suggestion.status == "pending"  #: 확정은 사람만 한다


def test_different_verdict_fills_llm_verdict(db):
    user, suggestion = _make_user_with_suggestion(db)
    llm = MockLLMProvider()
    llm.register("MergeVerdictOut", MergeVerdictOut(same_entity=False, reason="다른 개념"))

    summary = review_pending_merges(user.id, db=db, llm=llm)

    assert summary == {"reviewed": 1, "same": 0, "different": 1, "unsure": 0}
    db.refresh(suggestion)
    assert suggestion.llm_verdict == "different"
    assert suggestion.status == "pending"


def test_llm_failure_counts_as_unsure_and_leaves_verdict_null(db):
    user, suggestion = _make_user_with_suggestion(db)
    llm = MockLLMProvider()  # 아무 것도 등록 안 함 → StructuredOutputError

    summary = review_pending_merges(user.id, db=db, llm=llm)

    assert summary == {"reviewed": 1, "same": 0, "different": 0, "unsure": 1}
    db.refresh(suggestion)
    assert suggestion.llm_verdict is None


def test_already_verdicted_suggestion_is_not_reasked(db):
    user, suggestion = _make_user_with_suggestion(db)
    suggestion.llm_verdict = "same"
    db.commit()

    llm = MockLLMProvider()  # 아무 것도 등록 안 함 — 호출되면 바로 실패할 것
    summary = review_pending_merges(user.id, db=db, llm=llm)

    assert summary == {"reviewed": 0, "same": 0, "different": 0, "unsure": 0}
    assert llm.calls == []


def test_approved_or_rejected_suggestions_are_excluded(db):
    user, suggestion = _make_user_with_suggestion(db)
    suggestion.status = "approved"
    db.commit()

    llm = MockLLMProvider()
    summary = review_pending_merges(user.id, db=db, llm=llm)

    assert summary == {"reviewed": 0, "same": 0, "different": 0, "unsure": 0}


# --- list_pending_merges / reject_merge / apply_merge -----------------------------------


def _make_atomic(db, user_id, source_id=None) -> AtomicDocument:
    if source_id is None:
        source = SourceDocument(
            user_id=user_id, filename="x.md", file_type="md",
            content_hash=uuid.uuid4().hex, storage_path="/dev/null", status="ready",
        )
        db.add(source)
        db.flush()
        source_id = source.id
    atomic = AtomicDocument(
        user_id=user_id, source_id=source_id, title="t", body_md="b", order_in_source=0,
    )
    db.add(atomic)
    db.flush()
    return atomic


def test_list_pending_merges_includes_entity_names(db):
    user, _suggestion = _make_user_with_suggestion(db)
    out = curator.list_pending_merges(user.id, db)
    assert len(out) == 1
    assert out[0]["entity_a"]["name"] == "FSRS"
    assert out[0]["entity_b"]["name"] == "FSRS 알고리즘"
    assert out[0]["similarity"] == 0.9


def test_reject_sets_status_only(db):
    user, suggestion = _make_user_with_suggestion(db)
    out = curator.reject_merge(db, suggestion.id, user.id)
    assert out["status"] == "rejected"
    db.refresh(suggestion)
    assert suggestion.status == "rejected"
    # 엔티티는 그대로 둘 다 살아있어야 한다
    assert db.get(Entity, suggestion.entity_a) is not None
    assert db.get(Entity, suggestion.entity_b) is not None


def test_reject_wrong_user_raises_not_found(db):
    _user, suggestion = _make_user_with_suggestion(db)
    other_user_id = uuid.uuid4()
    with pytest.raises(MergeSuggestionNotFound):
        curator.reject_merge(db, suggestion.id, other_user_id)


def test_reject_already_rejected_raises_conflict(db):
    user, suggestion = _make_user_with_suggestion(db)
    curator.reject_merge(db, suggestion.id, user.id)
    with pytest.raises(MergeSuggestionNotPending):
        curator.reject_merge(db, suggestion.id, user.id)


def test_apply_merge_moves_mentions_and_deletes_dropped_entity(db):
    user, suggestion = _make_user_with_suggestion(db)
    atomic = _make_atomic(db, user.id)
    db.add(Mention(atomic_id=atomic.id, entity_id=suggestion.entity_b, confidence=1.0))
    db.commit()

    out = curator.apply_merge(db, suggestion.id, user.id)

    assert out["status"] == "approved"
    assert out["merged_into"] == str(suggestion.entity_a)
    assert db.get(Entity, suggestion.entity_b) is None  # 흡수된 쪽은 삭제됨
    assert db.get(Entity, suggestion.entity_a) is not None

    mentions = db.query(Mention).filter_by(atomic_id=atomic.id).all()
    assert len(mentions) == 1
    assert mentions[0].entity_id == suggestion.entity_a  # entity_b → entity_a로 재배정됨


def test_apply_merge_drops_duplicate_mention_instead_of_colliding(db):
    """같은 원자문서가 entity_a와 entity_b를 둘 다 언급하고 있었다면, 병합 후에는
    entity_a 쪽 멘션 하나만 남아야 한다(PK 충돌을 피하려고 몰래 지우는 게 아니라 의도된 동작)."""
    user, suggestion = _make_user_with_suggestion(db)
    atomic = _make_atomic(db, user.id)
    db.add(Mention(atomic_id=atomic.id, entity_id=suggestion.entity_a, confidence=1.0))
    db.add(Mention(atomic_id=atomic.id, entity_id=suggestion.entity_b, confidence=0.8))
    db.commit()

    curator.apply_merge(db, suggestion.id, user.id)

    mentions = db.query(Mention).filter_by(atomic_id=atomic.id).all()
    assert len(mentions) == 1
    assert mentions[0].entity_id == suggestion.entity_a


def test_apply_merge_reassigns_relation_and_drops_self_reference(db):
    """entity_b RELATED_TO entity_a 였던 관계는 병합 후 자기참조(entity_a RELATED_TO entity_a)가
    되므로 삭제돼야 한다."""
    user, suggestion = _make_user_with_suggestion(db)
    db.add(Relation(
        user_id=user.id, subject_id=suggestion.entity_b, object_id=suggestion.entity_a,
        predicate="RELATED_TO", confidence=0.7,
    ))
    db.commit()

    curator.apply_merge(db, suggestion.id, user.id)

    relations = db.query(Relation).filter_by(user_id=user.id).all()
    assert relations == []


def test_apply_merge_drops_duplicate_relation_after_reassignment(db):
    user, suggestion = _make_user_with_suggestion(db)
    other = Entity(user_id=user.id, name="Anki", entity_type="concept", dense=[0.02] * 1024)
    db.add(other)
    db.flush()
    # entity_a와 entity_b 둘 다 이미 같은 (predicate, other) 관계를 갖고 있다 — 병합하면 중복
    db.add(Relation(
        user_id=user.id, subject_id=suggestion.entity_a, object_id=other.id,
        predicate="RELATED_TO", confidence=0.9,
    ))
    db.add(Relation(
        user_id=user.id, subject_id=suggestion.entity_b, object_id=other.id,
        predicate="RELATED_TO", confidence=0.6,
    ))
    db.commit()

    curator.apply_merge(db, suggestion.id, user.id)

    relations = db.query(Relation).filter_by(user_id=user.id).all()
    assert len(relations) == 1
    assert relations[0].subject_id == suggestion.entity_a
    assert relations[0].object_id == other.id


def test_apply_merge_cascades_other_pending_suggestions_referencing_dropped_entity(db):
    """entity_b가 다른 병합 제안에도 걸려 있었다면, entity_b 삭제 시 그 제안도 FK CASCADE로 없어진다."""
    user, suggestion = _make_user_with_suggestion(db)
    third = Entity(user_id=user.id, name="SM-2", entity_type="concept", dense=[0.03] * 1024)
    db.add(third)
    db.flush()
    other_suggestion = MergeSuggestion(
        user_id=user.id, entity_a=suggestion.entity_b, entity_b=third.id, similarity=0.86,
    )
    db.add(other_suggestion)
    db.commit()
    other_id = other_suggestion.id

    curator.apply_merge(db, suggestion.id, user.id)

    # CASCADE로 DB에서 사라진 행은 세션의 identity map이 모른다(SQLAlchemy가 직접 낸 DELETE가
    # 아니라 Postgres가 트리거한 연쇄 삭제라서) — expire_all()로 강제로 다시 읽게 한다.
    db.expire_all()
    assert db.get(MergeSuggestion, other_id) is None


def test_apply_merge_on_nonexistent_suggestion_raises_not_found(db):
    user = User(email=f"curator-test-{uuid.uuid4().hex[:8]}@example.com", password_hash="x")
    db.add(user)
    db.flush()
    db.commit()
    with pytest.raises(MergeSuggestionNotFound):
        curator.apply_merge(db, uuid.uuid4(), user.id)


def test_apply_merge_repoints_concept_candidate_so_next_upload_keeps_merge(db):
    """흡수된 이름의 승격 후보가 살아남은 엔티티를 가리켜야 다음 업로드의 승격 게이트가 옛 이름으로 다시 만들지 않는다."""
    from app.models import ConceptCandidate

    user, suggestion = _make_user_with_suggestion(db)
    cand = ConceptCandidate(user_id=user.id, norm_key=f"dropped-{uuid.uuid4().hex[:6]}", display="dropped",
                            atomic_ids=[], entity_id=suggestion.entity_b)
    db.add(cand)
    db.commit()
    curator.apply_merge(db, suggestion.id, user.id)
    db.refresh(cand)
    assert cand.entity_id == suggestion.entity_a
