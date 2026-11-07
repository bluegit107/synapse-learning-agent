"""그래프 탐색 뷰의 순수 로직 — 노드 학습 상태와 선행 깊이."""
from app.core.cohort import node_learning
from app.core.ontology import prerequisite_depth


def test_isolated_wins_over_learning_state():
    assert node_learning([0.95], [False], degree=0).state == "isolated"
    assert node_learning([], [], degree=0).state == "isolated"


def test_no_cards_is_unlearned_with_null_fragility():
    nl = node_learning([], [], degree=2)
    assert nl.state == "unlearned"
    assert nl.fragility is None   # 0%나 100%로 표시하면 안 된다


def test_new_cards_are_due_with_max_fragility():
    nl = node_learning([None, None], [True, True], degree=1)
    assert nl.state == "due"
    assert nl.fragility == 1.0
    assert nl.due_card_count == 2


def test_weak_mastered_due():
    assert node_learning([0.4, 0.6], [False, False], degree=1).state == "weak"
    # 한 번 복습해 R이 높아도 안정도가 낮으면 아직 학습 중 — 성숙(안정도 ≥ 21일)해야 마스터
    assert node_learning([0.95, 0.9], [False, False], degree=1).state == "learning"
    assert node_learning([0.95, 0.9], [False, False], degree=1, stabilities=[3.0, 30.0]).state == "learning"
    assert node_learning([0.95, 0.9], [False, False], degree=1, stabilities=[25.0, 30.0]).state == "mastered"
    # 방금 틀려 재학습 중인 카드가 있으면 R이 높아도 취약
    assert node_learning([0.99, 0.9], [False, False], degree=1, stabilities=[0.1, 30.0], lapsed=[True, False]).state == "weak"
    assert node_learning([0.95, 0.9], [True, False], degree=1).state == "due"


def test_prerequisite_depth_chain_and_diamond():
    # 포워딩 → 데이터해저드 → 해저드 → 파이프라인, 스톨 → 해저드
    req = [("fwd", "dh"), ("dh", "hz"), ("hz", "pipe"), ("stall", "hz")]
    d = prerequisite_depth(["fwd", "dh", "hz", "pipe", "stall", "alone"], req)
    assert d == {"pipe": 0, "hz": 1, "dh": 2, "fwd": 3, "stall": 2, "alone": 0}


def test_prerequisite_depth_cycle_is_none_and_propagates():
    d = prerequisite_depth(["a", "b", "c", "x"], [("a", "b"), ("b", "a"), ("c", "a")])
    assert d["a"] is None and d["b"] is None and d["c"] is None
    assert d["x"] == 0


def test_prerequisite_depth_ignores_unknown_nodes_and_self_loops():
    d = prerequisite_depth(["a"], [("a", "zzz"), ("a", "a")])
    assert d == {"a": 0}


def test_part_of_categories_roots_and_community_inheritance():
    from app.core.ontology import part_of_categories
    part_of = [("proc", "os"), ("vm", "os"), ("paging", "vm"), ("hz", "pipe"), ("pipe", "ca")]
    community = {"proc": 1, "vm": 1, "paging": 1, "os": 1, "thread": 1,
                 "hz": 2, "pipe": 2, "ca": 2, "fwd": 2, "amdahl": 3}
    cats = part_of_categories(list(community), part_of, community)
    assert cats["paging"] == "os" and cats["os"] == "os"
    assert cats["hz"] == "ca"
    assert cats["thread"] == "os"      # 포함관계 없음 → 커뮤니티 다수 대분류
    assert cats["fwd"] == "ca"
    assert cats["amdahl"] is None      # 미분류


def test_part_of_categories_survives_cycle():
    from app.core.ontology import part_of_categories
    cats = part_of_categories(["a", "b"], [("a", "b"), ("b", "a")])
    assert set(cats) == {"a", "b"}


def test_small_part_of_tree_is_not_a_category():
    from app.core.ontology import part_of_categories
    part_of = [("proc", "os"), ("vm", "os"), ("lru", "repl")]
    community = {"proc": 1, "vm": 1, "os": 1, "lru": 1, "repl": 1}
    cats = part_of_categories(list(community), part_of, community)
    assert cats["lru"] == "os" and cats["repl"] == "os"


def test_cohort_dedupes_cards_mentioned_by_several_entities():
    from uuid import uuid4

    from app.core.cohort import CardSnapshot, EntityNode, build_cohorts, session_card_order
    e = [EntityNode(uuid4(), f"e{i}", 1, 1, 0.1) for i in range(3)]
    card, atomic = uuid4(), uuid4()
    # 카드 하나가 엔티티 3개에 걸려 스냅샷 3행으로 들어온다
    snaps = [CardSnapshot(card, atomic, x.entity_id, 1, 0.5) for x in e]
    cohort = build_cohorts(e, snaps)[0]
    assert cohort.card_ids == (card,)
    assert session_card_order(snaps) == [card]
