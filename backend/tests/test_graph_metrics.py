"""그래프 지표 성질 테스트. igraph/leidenalg 미설치 시 스킵."""
from uuid import uuid4

import pytest

pytest.importorskip("igraph")
pytest.importorskip("leidenalg")

from app.core.graph_metrics import compute


def test_hub_has_higher_pagerank_than_leaf():
    hub, a, b, c = uuid4(), uuid4(), uuid4(), uuid4()
    edges = [(a, hub), (b, hub), (c, hub)]
    metrics = {m.node_id: m for m in compute([hub, a, b, c], edges)}
    assert metrics[hub].pagerank > metrics[a].pagerank


def test_two_clusters_get_different_communities():
    n = [uuid4() for _ in range(6)]
    edges = [(n[0], n[1]), (n[1], n[2]), (n[2], n[0]), (n[3], n[4]), (n[4], n[5]), (n[5], n[3])]
    m = {x.node_id: x for x in compute(n, edges)}
    assert m[n[0]].community == m[n[1]].community
    assert m[n[0]].community != m[n[3]].community


def test_isolated_nodes_are_included():
    a, b, lonely = uuid4(), uuid4(), uuid4()
    result = compute([a, b, lonely], [(a, b)])
    assert len(result) == 3


def test_deterministic_with_fixed_seed():
    n = [uuid4() for _ in range(8)]
    edges = [(n[i], n[(i + 1) % 8]) for i in range(8)]
    first = {m.node_id: m.community for m in compute(n, edges, seed=7)}
    second = {m.node_id: m.community for m in compute(n, edges, seed=7)}
    assert first == second
