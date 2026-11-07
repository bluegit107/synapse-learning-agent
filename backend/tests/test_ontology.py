"""온톨로지 DAG 무결성. 사이클은 조상 조회를 무한 루프로 만들고 그래프 UI를 영구히 깨뜨린다."""
import pytest

from app.core.ontology import ancestors, redundant_edges, topological_order, would_create_cycle

# 수학 → 머신러닝, 컴퓨터과학 → 머신러닝 (다중 부모 = DAG의 존재 이유)
EDGES = [("math", "ml"), ("cs", "ml"), ("ml", "deep_learning")]


def test_multiple_parents_allowed():
    assert ancestors("ml", EDGES) == {"math", "cs"}


def test_transitive_ancestors():
    assert ancestors("deep_learning", EDGES) == {"ml", "math", "cs"}


def test_self_parent_is_cycle():
    assert would_create_cycle("ml", "ml", EDGES)


def test_back_edge_detected():
    """deep_learning을 math의 부모로 만들면 math→ml→deep_learning→math 고리가 닫힌다."""
    assert would_create_cycle("deep_learning", "math", EDGES)


def test_safe_edge_allowed():
    assert not would_create_cycle("ml", "reinforcement_learning", EDGES)


def test_new_parent_for_existing_node_allowed():
    """기존 노드에 부모를 하나 더 붙이는 것은 DAG에서 정상이다."""
    assert not would_create_cycle("statistics", "ml", EDGES)


def test_topological_order_respects_edges():
    order = topological_order(["math", "cs", "ml", "deep_learning"], EDGES)
    assert order.index("math") < order.index("ml") < order.index("deep_learning")


def test_topological_order_raises_on_cycle():
    with pytest.raises(ValueError):
        topological_order(["a", "b"], [("a", "b"), ("b", "a")])


def test_redundant_edges_drops_shortcuts_keeps_reachability():
    # a→b→c가 있으면 a→c는 군더더기. a→d는 다른 길이 없어 남는다
    edges = [("a", "b"), ("b", "c"), ("a", "c"), ("a", "d"), ("a", "b")]
    assert redundant_edges(edges) == [("a", "c"), ("a", "b")]


def test_redundant_edges_on_cycle_keeps_earlier_edges():
    # 순환이어도 도달 관계는 그대로 — 뒤에 온 간선부터 지운다
    edges = [("a", "b"), ("b", "c"), ("c", "a"), ("a", "c")]
    gone = redundant_edges(edges)
    assert gone == [("a", "c")]
    assert redundant_edges([("x", "x")]) == [("x", "x")]
