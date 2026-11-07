"""학습 루프 통합 테스트 — 검색(dense/sparse/graph)·QA·카드생성·FSRS·코호트.

실제 Postgres가 있어야 돈다(HNSW/tsvector/재귀 CTE/뷰를 실제로 실행해야 검증 의미가 있다).
연결 실패 시 자동 skip — `make test`의 "DB 없이도 전체가 돈다" 원칙을 깨지 않는다.
LLM은 전부 MockLLMProvider, 임베딩은 결정적 가짜(SemanticFakeEmbedder) — 토큰·네트워크 없음.
"""
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.agents import curator, metrics, qa, reviews
from app.agents._retrieval import dense_search, fetch_bodies, graph_search, sparse_search
from app.core.llm import MockLLMProvider
from app.models import AtomicDocument, Card, Entity, MergeSuggestion, Relation, SourceDocument, User
from app.schemas import AnswerOut, ClaimOut, GeneratedCardDraft


class SemanticFakeEmbedder:
    """단어 겹침 기반의 결정적 가짜 임베딩 — 의미는 없지만 "관련 텍스트가 더 가깝다"는
    성질은 흉내낸다. bge-m3를 부르지 않고도 RRF/재랭킹 로직이 순서를 지키는지 확인할 수 있다."""

    DIM = 1024

    def embed(self, texts):
        return [self._vec(t) for t in texts]

    def _vec(self, text: str) -> list[float]:
        v = [0.0] * self.DIM
        for tok in text.lower().split():
            v[hash(tok) % self.DIM] += 1.0
        norm = sum(x * x for x in v) ** 0.5
        return [x / norm for x in v] if norm else v


def _make_user(db) -> User:
    user = User(email=f"loop-test-{uuid.uuid4().hex[:8]}@example.com", password_hash="x")
    db.add(user)
    db.flush()
    return user


def _make_source(db, user_id) -> SourceDocument:
    source = SourceDocument(
        user_id=user_id, filename="x.md", file_type="md",
        content_hash=uuid.uuid4().hex, storage_path="/dev/null", status="ready",
    )
    db.add(source)
    db.flush()
    return source


def _make_atomic(db, user_id, source_id, title, body, embedder) -> AtomicDocument:
    vec = embedder.embed([body])[0]
    atomic = AtomicDocument(
        user_id=user_id, source_id=source_id, title=title, body_md=body,
        order_in_source=0, dense=vec,
    )
    db.add(atomic)
    db.flush()
    return atomic


# --- 검색 3채널 ---------------------------------------------------------------------------


def test_dense_and_sparse_search_rank_relevant_doc_first(db):
    user = _make_user(db)
    source = _make_source(db, user.id)
    embedder = SemanticFakeEmbedder()
    relevant = _make_atomic(db, user.id, source.id, "FSRS", "FSRS는 간격 반복 스케줄링 알고리즘이다", embedder)
    _make_atomic(db, user.id, source.id, "커피", "커피는 카페인이 들어있는 음료다", embedder)
    db.commit()

    qvec = embedder.embed(["FSRS 스케줄링이 뭐야"])[0]
    dense_ids = dense_search(db, user.id, qvec, top_k=5)
    assert dense_ids[0] == relevant.id

    sparse_ids = sparse_search(db, user.id, "FSRS 스케줄링", top_k=5)
    assert relevant.id in sparse_ids


def test_graph_search_finds_2hop_neighbor_via_relation(db):
    user = _make_user(db)
    source = _make_source(db, user.id)
    embedder = SemanticFakeEmbedder()
    atomic = _make_atomic(db, user.id, source.id, "SRS", "간격 반복 시스템 설명", embedder)

    a = Entity(user_id=user.id, name="FSRS", entity_type="concept", dense=embedder.embed(["FSRS"])[0])
    b = Entity(user_id=user.id, name="SRS", entity_type="concept", dense=embedder.embed(["SRS"])[0])
    db.add_all([a, b])
    db.flush()
    db.add(Relation(user_id=user.id, subject_id=a.id, object_id=b.id, predicate="PART_OF", confidence=0.9))
    from app.models import Mention
    db.add(Mention(atomic_id=atomic.id, entity_id=b.id, confidence=1.0))
    db.commit()

    found = graph_search(db, user.id, "FSRS는 무엇의 일종인가", top_k=10)
    assert atomic.id in found


def test_graph_search_empty_when_no_entity_anchored(db):
    user = _make_user(db)
    assert graph_search(db, user.id, "아무 상관없는 질문입니다", top_k=10) == []


def test_fetch_bodies_only_returns_requested_ids(db):
    user = _make_user(db)
    source = _make_source(db, user.id)
    embedder = SemanticFakeEmbedder()
    a = _make_atomic(db, user.id, source.id, "A", "본문 A", embedder)
    _make_atomic(db, user.id, source.id, "B", "본문 B", embedder)
    db.commit()

    bodies = fetch_bodies(db, [a.id])
    assert list(bodies.keys()) == [a.id]


# --- QA(검색+생성+검증) --------------------------------------------------------------------


def test_answer_returns_grounded_true_when_claim_cites_valid_id(db):
    user = _make_user(db)
    source = _make_source(db, user.id)
    embedder = SemanticFakeEmbedder()
    atomic = _make_atomic(db, user.id, source.id, "FSRS", "FSRS는 간격 반복 스케줄링 알고리즘이다", embedder)
    db.commit()

    llm = MockLLMProvider()
    llm.register("AnswerOut", AnswerOut(claims=[
        ClaimOut(text="FSRS는 간격 반복 스케줄링 알고리즘이다.", source_ids=[atomic.id]),
    ]))

    res = qa.answer("FSRS가 뭐야?", user.id, db=db, llm=llm, embedder=embedder)

    assert res.grounded is True
    assert res.citations == [atomic.id]
    assert res.rejected_count == 0
    # 문장별 인용: 문장 → 근거 번호, 근거 → 원자문서·원본 문서
    assert [c.source_ids for c in res.claims] == [[atomic.id]]
    assert [(s.id, s.title, s.source_filename) for s in res.sources] == [(atomic.id, "FSRS", "x.md")]


def test_answer_hallucinated_source_id_is_rejected_not_shown(db):
    user = _make_user(db)
    source = _make_source(db, user.id)
    embedder = SemanticFakeEmbedder()
    _make_atomic(db, user.id, source.id, "FSRS", "FSRS는 간격 반복 스케줄링 알고리즘이다", embedder)
    db.commit()

    fake_id = uuid.uuid4()
    llm = MockLLMProvider()
    llm.register("AnswerOut", AnswerOut(claims=[
        ClaimOut(text="지어낸 문장", source_ids=[fake_id]),
    ]))

    res = qa.answer("FSRS가 뭐야?", user.id, db=db, llm=llm, embedder=embedder)

    assert res.grounded is False
    assert res.answer == qa.NO_GROUNDING_MESSAGE
    assert res.citations == []


def test_answer_no_corpus_returns_not_grounded(db):
    user = _make_user(db)
    embedder = SemanticFakeEmbedder()
    llm = MockLLMProvider()
    res = qa.answer("아무 문서도 없는데 뭐가 답이야?", user.id, db=db, llm=llm, embedder=embedder)
    assert res.grounded is False
    assert res.answer == qa.NO_GROUNDING_MESSAGE


# --- 카드 생성 ------------------------------------------------------------------------------


def test_generate_card_persists_when_answer_matches_body(db):
    user = _make_user(db)
    source = _make_source(db, user.id)
    embedder = SemanticFakeEmbedder()
    atomic = _make_atomic(db, user.id, source.id, "FSRS", "FSRS는 간격 반복 스케줄링 알고리즘이다", embedder)
    db.commit()

    llm = MockLLMProvider()
    llm.register("GeneratedCardDraft", GeneratedCardDraft(
        type="recall", question="FSRS는 무엇의 일종인가?", answer="FSRS는 간격 반복 스케줄링 알고리즘이다",
    ))

    out = qa.generate_cards_for_atomic(atomic.id, user.id, db=db, llm=llm, embedder=embedder)

    assert len(out) == 1
    assert out[0].source_ids == [atomic.id]
    saved = db.query(Card).filter_by(atomic_id=atomic.id).all()
    assert len(saved) == 1
    assert saved[0].state == "learning"


def test_generate_card_rejected_when_answer_unrelated_to_body(db):
    user = _make_user(db)
    source = _make_source(db, user.id)
    embedder = SemanticFakeEmbedder()
    atomic = _make_atomic(db, user.id, source.id, "FSRS", "FSRS는 간격 반복 스케줄링 알고리즘이다", embedder)
    db.commit()

    llm = MockLLMProvider()
    llm.register("GeneratedCardDraft", GeneratedCardDraft(
        type="recall", question="아무 관계 없는 질문", answer="완전히 다른 주제의 엉뚱한 답변 내용입니다",
    ))

    out = qa.generate_cards_for_atomic(atomic.id, user.id, db=db, llm=llm, embedder=embedder)

    assert out == []
    assert db.query(Card).filter_by(atomic_id=atomic.id).count() == 0


# --- FSRS 복습 ------------------------------------------------------------------------------


def test_due_cards_and_review_updates_due_date(db):
    user = _make_user(db)
    source = _make_source(db, user.id)
    atomic = _make_atomic(db, user.id, source.id, "t", "b", SemanticFakeEmbedder())
    past_due = datetime.now(UTC) - timedelta(days=1)
    card = Card(
        user_id=user.id, atomic_id=atomic.id, card_type="recall", question="q", answer="a",
        source_ids=[atomic.id], due=past_due, state="learning",
    )
    db.add(card)
    db.commit()

    due = reviews.due_cards(db, user.id)
    assert len(due) == 1
    assert due[0].id == card.id
    assert due[0].retrievability is None  # 복습한 적 없는 신규 카드

    result = reviews.review_card(db, user.id, card.id, rating=3, latency_ms=1200)
    db.refresh(card)
    assert card.state in ("learning", "review")
    assert card.due > past_due
    assert result["next_due"] == card.due


def test_review_wrong_user_raises_not_found(db):
    user = _make_user(db)
    other = _make_user(db)
    source = _make_source(db, user.id)
    atomic = _make_atomic(db, user.id, source.id, "t", "b", SemanticFakeEmbedder())
    card = Card(
        user_id=user.id, atomic_id=atomic.id, card_type="recall", question="q", answer="a",
        source_ids=[atomic.id], due=datetime.now(UTC), state="learning",
    )
    db.add(card)
    db.commit()

    with pytest.raises(reviews.CardNotFound):
        reviews.review_card(db, other.id, card.id, rating=3, latency_ms=None)


# --- 코호트/고립/통계 -------------------------------------------------------------------------


def test_cohort_and_isolated_after_metrics_recompute(db):
    user = _make_user(db)
    source = _make_source(db, user.id)
    embedder = SemanticFakeEmbedder()

    connected_atoms = [
        _make_atomic(db, user.id, source.id, f"c{i}", f"내용{i}", embedder) for i in range(3)
    ]
    isolated_atom = _make_atomic(db, user.id, source.id, "고립", "혼자인 개념", embedder)

    connected_entities = [
        Entity(user_id=user.id, name=f"개념{i}", entity_type="concept", dense=embedder.embed([f"개념{i}"])[0])
        for i in range(3)
    ]
    isolated_entity = Entity(
        user_id=user.id, name="고립개념", entity_type="concept", dense=embedder.embed(["고립개념"])[0],
    )
    db.add_all([*connected_entities, isolated_entity])
    db.flush()

    from app.models import Mention
    for e, a in zip(connected_entities, connected_atoms):
        db.add(Mention(atomic_id=a.id, entity_id=e.id, confidence=1.0))
    db.add(Mention(atomic_id=isolated_atom.id, entity_id=isolated_entity.id, confidence=1.0))
    db.add(Relation(
        user_id=user.id, subject_id=connected_entities[0].id, object_id=connected_entities[1].id,
        predicate="RELATED_TO", confidence=0.9,
    ))
    db.add(Relation(
        user_id=user.id, subject_id=connected_entities[1].id, object_id=connected_entities[2].id,
        predicate="RELATED_TO", confidence=0.9,
    ))
    db.commit()

    n = metrics.recompute_node_metrics(db, user.id)
    db.commit()
    assert n == 4

    isolated_nodes = reviews.entity_nodes(db, user.id)
    from app.core.cohort import isolated_nodes as pick_isolated
    isolated = pick_isolated(isolated_nodes)
    assert {e.entity_id for e in isolated} == {isolated_entity.id}

    session = reviews.session_from_isolated(db, user.id)
    assert session.source == "isolated"


def test_stats_by_tag_computes_accuracy(db):
    user = _make_user(db)
    source = _make_source(db, user.id)
    atomic = _make_atomic(db, user.id, source.id, "t", "b", SemanticFakeEmbedder())
    from app.models import AtomicDocumentTag, Tag
    tag = Tag(user_id=user.id, name="fsrs")
    db.add(tag)
    db.flush()
    db.add(AtomicDocumentTag(atomic_id=atomic.id, tag_id=tag.id, confidence=1.0, approved=True))
    card = Card(
        user_id=user.id, atomic_id=atomic.id, card_type="recall", question="q", answer="a",
        source_ids=[atomic.id], due=datetime.now(UTC), state="learning",
    )
    db.add(card)
    db.commit()

    reviews.review_card(db, user.id, card.id, rating=3, latency_ms=None)  # 정답(>=3)
    reviews.review_card(db, user.id, card.id, rating=1, latency_ms=None)  # 오답

    stats = reviews.stats_by_tag(db, user.id)
    assert len(stats) == 1
    assert stats[0]["tag"] == "fsrs"
    assert stats[0]["total"] == 2
    assert stats[0]["correct"] == 1
    assert stats[0]["accuracy"] == 0.5


# --- 승인 큐 일괄 처리 -------------------------------------------------------------------------


def test_bulk_approve_merges_and_skips_invalid(db):
    user = _make_user(db)
    embedder = SemanticFakeEmbedder()
    a = Entity(user_id=user.id, name="FSRS", entity_type="concept", dense=embedder.embed(["FSRS"])[0])
    b = Entity(user_id=user.id, name="FSRS 알고리즘", entity_type="concept", dense=embedder.embed(["FSRS"])[0])
    db.add_all([a, b])
    db.flush()
    suggestion = MergeSuggestion(user_id=user.id, entity_a=a.id, entity_b=b.id, similarity=0.9)
    db.add(suggestion)
    db.commit()

    bogus_id = uuid.uuid4()
    result = curator.bulk_approve(db, [suggestion.id, bogus_id], user.id)

    assert result["approved"] == [str(suggestion.id)]
    assert result["skipped"] == [str(bogus_id)]
    assert db.get(Entity, b.id) is None


def test_answer_survives_reranker_failure_with_rrf_order(db):
    """재랭커는 선택 단계 — 모델명 오설정(OpenRouter 400) 같은 장애가 답변 전체를 500으로 죽이면 안 된다."""
    import httpx

    class BrokenReranker:
        model = "broken/reranker"

        def rerank(self, query, documents, top_n):
            raise httpx.HTTPStatusError("400", request=httpx.Request("POST", "http://x"), response=httpx.Response(400))

    user = _make_user(db)
    source = _make_source(db, user.id)
    embedder = SemanticFakeEmbedder()
    atomic = _make_atomic(db, user.id, source.id, "FSRS", "FSRS는 간격 반복 스케줄링 알고리즘이다", embedder)
    db.commit()
    llm = MockLLMProvider()
    llm.register("AnswerOut", AnswerOut(claims=[
        ClaimOut(text="FSRS는 간격 반복 스케줄링 알고리즘이다.", source_ids=[atomic.id]),
    ]))
    res = qa.answer("FSRS가 뭐야?", user.id, db=db, llm=llm, embedder=embedder, reranker=BrokenReranker())
    assert res.grounded is True


def test_node_detail_lists_each_neighbor_once(db):
    """A→B와 B→A가 둘 다 RELATED_TO면 '관련 개념'에 B가 두 번 나와 프론트 React key가 겹쳤다(실데이터 재현)."""
    from app.agents import graph_view
    from app.models import Mention

    user = _make_user(db)
    source = _make_source(db, user.id)
    embedder = SemanticFakeEmbedder()
    atom = _make_atomic(db, user.id, source.id, "t", "본문", embedder)
    a = Entity(user_id=user.id, name="process", entity_type="concept", dense=embedder.embed(["process"])[0])
    b = Entity(user_id=user.id, name="thread", entity_type="concept", dense=embedder.embed(["thread"])[0])
    db.add_all([a, b])
    db.flush()
    db.add_all([Mention(atomic_id=atom.id, entity_id=a.id, confidence=1.0),
                Mention(atomic_id=atom.id, entity_id=b.id, confidence=1.0)])
    db.add_all([
        Relation(user_id=user.id, subject_id=a.id, object_id=b.id, predicate="RELATED_TO", confidence=0.9),
        Relation(user_id=user.id, subject_id=b.id, object_id=a.id, predicate="RELATED_TO", confidence=0.9),
    ])
    db.commit()
    metrics.recompute_node_metrics(db, user.id)
    db.commit()
    detail = graph_view.node_detail(db, user.id, a.id)
    assert [n.id for n in detail.related] == [b.id]
    assert len(detail.atomics) == 1


def test_node_detail_reports_measured_review_counts(db):
    """개념 패널은 예측(회상 확률) 대신 실제 기록 — 이 개념 카드를 푼 횟수와 맞힌 횟수(평가 3·4). 남의 기록은 안 센다."""
    from app.agents import graph_view
    from app.models import Mention, ReviewLog

    user = _make_user(db)
    other = _make_user(db)
    source = _make_source(db, user.id)
    embedder = SemanticFakeEmbedder()
    atom = _make_atomic(db, user.id, source.id, "t", "본문", embedder)
    concept = Entity(user_id=user.id, name="문맥 교환", entity_type="concept", dense=embedder.embed(["문맥 교환"])[0])
    db.add(concept)
    db.flush()
    db.add(Mention(atomic_id=atom.id, entity_id=concept.id, confidence=1.0))
    card = Card(user_id=user.id, atomic_id=atom.id, card_type="recall", question="q", answer="a",
                source_ids=[atom.id], due=datetime.now(UTC), state="review")
    db.add(card)
    db.flush()
    for r in (1, 3, 4):
        db.add(ReviewLog(card_id=card.id, user_id=user.id, rating=r))
    db.add(ReviewLog(card_id=card.id, user_id=other.id, rating=4))
    db.commit()
    assert graph_view.concept_review_counts(db, user.id, concept.id) == (3, 2)


def test_concepts_for_cards_reports_learning_state_of_touched_concepts(db):
    """복습 세션 완료 화면의 전후 비교 — 세션 카드가 걸린 개념만, 그래프와 같은 상태 규칙."""
    from app.agents import graph_view
    from app.models import Mention
    user = _make_user(db)
    source = _make_source(db, user.id)
    embedder = SemanticFakeEmbedder()
    a1 = _make_atomic(db, user.id, source.id, "a1", "하나", embedder)
    a2 = _make_atomic(db, user.id, source.id, "a2", "둘", embedder)
    e1 = Entity(user_id=user.id, name="세션개념", entity_type="concept", dense=embedder.embed(["세션개념"])[0])
    e2 = Entity(user_id=user.id, name="딴개념", entity_type="concept", dense=embedder.embed(["딴개념"])[0])
    db.add_all([e1, e2])
    db.flush()
    db.add_all([Mention(atomic_id=a1.id, entity_id=e1.id, confidence=1.0), Mention(atomic_id=a2.id, entity_id=e2.id, confidence=1.0)])
    db.add(Relation(user_id=user.id, subject_id=e1.id, object_id=e2.id, predicate="RELATED_TO", confidence=0.9))
    c1 = Card(user_id=user.id, atomic_id=a1.id, card_type="recall", question="q", answer="a",
              source_ids=[a1.id], due=datetime.now(UTC), state="learning")
    c2 = Card(user_id=user.id, atomic_id=a2.id, card_type="recall", question="q", answer="a",
              source_ids=[a2.id], due=datetime.now(UTC), state="learning")
    db.add_all([c1, c2])
    db.commit()
    metrics.recompute_node_metrics(db, user.id)
    db.commit()

    out = graph_view.concepts_for_cards(db, user.id, [c1.id])
    assert [c.name for c in out] == ["세션개념"]
    assert out[0].state == "due" and out[0].card_count == 1    # 아직 복습 안 한 새 카드 → 복습 필요
    assert graph_view.concepts_for_cards(db, user.id, []) == []
