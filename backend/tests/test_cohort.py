"""노드군 진단 — 킬러 기능의 회귀 테스트."""
from uuid import uuid4

import pytest

from app.core.cohort import (
    CardSnapshot,
    CohortKind,
    EntityNode,
    build_cohorts,
    isolated_nodes,
    session_card_order,
)


def ent(community, degree=2, pagerank=0.1, name="개념"):
    return EntityNode(uuid4(), name, community, degree, pagerank)


def card(community, r, entity_id=None):
    return CardSnapshot(uuid4(), uuid4(), entity_id or uuid4(), community, r)


def test_new_card_counts_as_maximally_fragile():
    """복습한 적 없는 카드를 '괜찮음'으로 치면 신규 개념이 영영 안 뜬다."""
    assert card(0, None).fragility == 1.0
    assert card(0, None).is_weak


def test_fragility_is_one_minus_retrievability():
    assert card(0, 0.9).fragility == pytest.approx(0.1)


def test_weak_cohort_ranks_above_healthy():
    entities = [ent(0) for _ in range(3)] + [ent(1) for _ in range(3)]
    cards = [card(0, 0.2) for _ in range(3)] + [card(1, 0.95) for _ in range(3)]
    cohorts = build_cohorts(entities, cards)
    assert cohorts[0].community == 0
    assert cohorts[0].kind is CohortKind.WEAK


def test_isolated_cohort_always_surfaces_even_below_min_size():
    """고립 노드는 커뮤니티가 작아도 노출된다 — 문제정의서가 지적한 '아무도 안 짚어주는' 항목."""
    entities = [ent(7, degree=0)]
    cohorts = build_cohorts(entities, [], min_size=3)
    assert len(cohorts) == 1
    assert cohorts[0].kind is CohortKind.ISOLATED


def test_isolated_cohort_sorted_first():
    entities = [ent(0) for _ in range(3)] + [ent(1, degree=0)]
    cards = [card(0, 0.1) for _ in range(3)]
    cohorts = build_cohorts(entities, cards)
    assert cohorts[0].kind is CohortKind.ISOLATED


def test_tiny_community_without_isolation_is_dropped():
    """1~2개짜리 커뮤니티를 다 올리면 목록이 노이즈가 된다."""
    assert build_cohorts([ent(0), ent(0)], [], min_size=3) == []


def test_cohort_with_no_cards_is_maximally_fragile():
    """카드가 없다 = 아직 학습 안 함. '건강함'으로 오분류하면 안 된다."""
    cohorts = build_cohorts([ent(0) for _ in range(3)], [])
    assert cohorts[0].avg_fragility == 1.0


def test_important_but_known_ranks_below_fragile_but_minor():
    """중요도가 취약도를 뒤집지 못해야 한다. PageRank는 종속 항이다."""
    known_important = [ent(0, pagerank=0.9) for _ in range(3)]
    fragile_minor = [ent(1, pagerank=0.01) for _ in range(3)]
    cards = [card(0, 0.98) for _ in range(3)] + [card(1, 0.1) for _ in range(3)]
    cohorts = build_cohorts(known_important + fragile_minor, cards)
    assert cohorts[0].community == 1


def test_pagerank_breaks_tie_between_equal_fragility():
    a = [ent(0, pagerank=0.5) for _ in range(3)]
    b = [ent(1, pagerank=0.01) for _ in range(3)]
    cards = [card(0, 0.3) for _ in range(3)] + [card(1, 0.3) for _ in range(3)]
    cohorts = build_cohorts(a + b, cards)
    assert cohorts[0].community == 0


def test_weak_card_count_uses_threshold():
    entities = [ent(0) for _ in range(3)]
    cards = [card(0, 0.9), card(0, 0.5), card(0, None)]
    cohorts = build_cohorts(entities, cards)
    assert cohorts[0].weak_card_count == 2


def test_isolated_nodes_sorted_by_importance():
    a, b = ent(0, degree=0, pagerank=0.1), ent(0, degree=0, pagerank=0.9)
    connected = ent(0, degree=5)
    result = isolated_nodes([a, b, connected])
    assert result == [b, a]


def test_session_orders_fragile_cards_first():
    c1, c2, c3 = card(0, 0.9), card(0, 0.1), card(0, None)
    order = session_card_order([c1, c2, c3])
    assert order[0] == c3.card_id   # 신규(가장 취약)
    assert order[-1] == c1.card_id  # 잘 아는 것


def test_label_truncates_long_cohorts():
    entities = [ent(0, pagerank=1.0 - i / 10, name=f"개념{i}") for i in range(6)]
    cohorts = build_cohorts(entities, [])
    assert "외 3개" in cohorts[0].label


def test_empty_input_is_safe():
    assert build_cohorts([], []) == []


def test_home_document_cards_keeps_only_cohort_document_and_falls_back():
    import uuid

    from app.core.cohort import CardSnapshot, home_document_cards
    home, other = uuid.uuid4(), uuid.uuid4()
    a_home, a_other = uuid.uuid4(), uuid.uuid4()
    mk = lambda a: CardSnapshot(card_id=uuid.uuid4(), atomic_id=a, entity_id=uuid.uuid4(), community=1, retrievability=None)
    cards = [mk(a_home), mk(a_other)]
    src = {a_home: home, a_other: other}
    assert [c.atomic_id for c in home_document_cards(cards, src, home)] == [a_home]   # 다른 강의 카드는 빠진다
    assert len(home_document_cards([mk(a_other)], src, home)) == 1                    # 한정하면 비면 전부
    assert len(home_document_cards(cards, src, None)) == 2                            # 구조 정보 없으면 그대로


def test_cohort_counts_new_learning_and_mature_cards():
    import uuid

    from app.core.cohort import CardSnapshot, EntityNode, build_cohorts
    ents = [EntityNode(uuid.uuid4(), f"e{i}", 1, 2, 0.1) for i in range(3)]
    mk = lambda r, st, fs: CardSnapshot(uuid.uuid4(), uuid.uuid4(), ents[0].entity_id, 1, r, st, fs)
    cards = [mk(None, None, None), mk(0.95, 4.0, "review"), mk(0.97, 40.0, "review"), mk(0.99, 0.2, "relearning")]
    [c] = build_cohorts(ents, cards)
    assert (c.new_card_count, c.learning_card_count, c.mature_card_count) == (1, 2, 1)
    assert c.weak_card_count == 2   # 새 카드 + 방금 틀린 카드(R 0.99라도)
