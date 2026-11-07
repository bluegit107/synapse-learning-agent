"""노드군 계층화 — 그래프 뷰의 줌/워터마크 라벨/드릴다운이 전부 이것에 의존한다."""
from uuid import uuid4

import numpy as np
import pytest

from app.core.hierarchy import (
    build_tree,
    centroid,
    knn_edges,
    l2_normalize,
    nearest_member,
    nodes_at_zoom,
)


def make_corpus(groups: int = 3, per: int = 10, dim: int = 16, seed: int = 0):
    """서로 떨어진 군집 몇 개를 만든다."""
    rng = np.random.default_rng(seed)
    vecs, names, ids = [], [], []
    for g in range(groups):
        base = np.zeros(dim)
        base[g * 3 % dim] = 1.0
        for i in range(per):
            vecs.append(base + rng.normal(0, 0.08, dim))
            names.append(f"g{g}_개념{i}")
            ids.append(uuid4())
    return ids, names, l2_normalize(np.array(vecs))


def test_l2_normalize_preserves_direction():
    v = np.array([3.0, 4.0])
    out = l2_normalize(v)
    assert np.isclose(np.linalg.norm(out), 1.0)
    assert np.allclose(out, v / 5.0)


def test_l2_normalize_handles_zero_vector():
    """0벡터를 나누면 NaN이 나와 이후 전부 오염된다."""
    assert np.allclose(l2_normalize(np.zeros(4)), np.zeros(4))


def test_centroid_is_normalized():
    """산술 평균만 쓰면 노름이 줄어 왜곡된다 — 조사 문서의 지적."""
    vecs = l2_normalize(np.random.default_rng(1).normal(size=(5, 8)))
    assert np.isclose(np.linalg.norm(centroid(vecs)), 1.0)


def test_centroid_of_empty_raises():
    with pytest.raises(ValueError):
        centroid(np.empty((0, 4)))


def test_nearest_member_returns_real_name():
    """라벨은 항상 코퍼스에 실재하는 이름이어야 한다 — 환각 불가."""
    vecs = l2_normalize(np.array([[1.0, 0.0], [0.9, 0.1], [0.0, 1.0]]))
    label = nearest_member(centroid(vecs[:2]), vecs, ["CPU", "파이프라인", "손실회피"])
    assert label in {"CPU", "파이프라인"}


def test_knn_edges_excludes_self_loops():
    _, _, vecs = make_corpus(2, 5)
    assert all(a != b for a, b in knn_edges(vecs, k=3))


def test_knn_edges_are_undirected_and_deduped():
    _, _, vecs = make_corpus(2, 5)
    edges = knn_edges(vecs, k=3)
    assert all(a < b for a, b in edges)
    assert len(edges) == len(set(edges))


def test_knn_connects_within_group_not_across():
    """같은 군집끼리 먼저 연결되어야 임베딩 폴백이 의미가 있다."""
    _, _, vecs = make_corpus(groups=2, per=8)
    edges = knn_edges(vecs, k=3)
    same_group = sum(1 for a, b in edges if (a < 8) == (b < 8))
    assert same_group / len(edges) > 0.8


def test_tree_splits_distinct_groups():
    ids, names, vecs = make_corpus(groups=3, per=12)
    root = build_tree(ids, names, vecs, edges=[])   # 엣지 0개 = 콜드 스타트
    assert len(root.children) >= 2


def test_cold_start_uses_embedding_source():
    """관계 엣지가 없는 신규 사용자에게도 클러스터가 나와야 한다."""
    ids, names, vecs = make_corpus(3, 12)
    root = build_tree(ids, names, vecs, edges=[])
    assert all(c.source == "embedding" for c in root.children)


def test_tree_without_vectors_still_builds_from_edges():
    ids = [uuid4() for _ in range(20)]
    names = [f"n{i}" for i in range(20)]
    edges = [(i, i + 1) for i in range(9)] + [(i, i + 1) for i in range(10, 19)]
    root = build_tree(ids, names, None, edges)
    assert len(root.children) >= 2
    assert all(c.source == "graph" for c in root.children)


def test_cluster_ids_encode_path():
    ids, names, vecs = make_corpus(3, 14)
    root = build_tree(ids, names, vecs, [])
    for child in root.children:
        assert child.cluster_id.startswith("0.")
        for grand in child.children:
            assert grand.cluster_id.startswith(child.cluster_id + ".")


def test_members_are_partitioned_without_loss():
    """어떤 엔티티도 트리에서 누락되면 안 된다."""
    ids, names, vecs = make_corpus(3, 12)
    root = build_tree(ids, names, vecs, [])
    leaves = [n for n in root.walk() if n.is_leaf]
    collected = {m for leaf in leaves for m in leaf.member_ids}
    assert collected == set(ids)


def test_children_members_sum_to_parent():
    ids, names, vecs = make_corpus(3, 12)
    root = build_tree(ids, names, vecs, [])
    for node in root.walk():
        if node.children:
            assert sum(c.size for c in node.children) == node.size


def test_depth_is_capped():
    ids, names, vecs = make_corpus(6, 20)
    root = build_tree(ids, names, vecs, [], max_depth=2)
    assert max(n.depth for n in root.walk()) <= 2


def test_small_cluster_is_not_split():
    ids, names, vecs = make_corpus(1, 5)
    root = build_tree(ids, names, vecs, [], min_split=8)
    assert root.is_leaf


def test_empty_corpus_is_safe():
    root = build_tree([], [], None, [])
    assert root.size == 0 and root.is_leaf


def test_zoom_respects_budget():
    ids, names, vecs = make_corpus(5, 20)
    root = build_tree(ids, names, vecs, [])
    assert len(nodes_at_zoom(root, budget=4)) <= 4


def test_zoom_expands_largest_first():
    ids, names, vecs = make_corpus(4, 20)
    root = build_tree(ids, names, vecs, [])
    shown = nodes_at_zoom(root, budget=50)
    assert shown == sorted(shown, key=lambda c: -c.size)


def test_zoom_zero_budget_returns_nothing():
    ids, names, vecs = make_corpus(2, 10)
    assert nodes_at_zoom(build_tree(ids, names, vecs, []), budget=0) == []


def test_find_by_cluster_id():
    ids, names, vecs = make_corpus(3, 14)
    root = build_tree(ids, names, vecs, [])
    target = root.children[0]
    assert root.find(target.cluster_id) is target
    assert root.find("9.9.9") is None


def test_zoom_never_exceeds_budget_even_when_root_fanout_is_large():
    """루트의 자식 수가 예산을 넘는 경우에도 제한이 지켜져야 한다(회귀)."""
    ids, names, vecs = make_corpus(8, 20)
    root = build_tree(ids, names, vecs, [])
    for budget in (1, 2, 3, 5, 7):
        assert len(nodes_at_zoom(root, budget)) <= budget


def test_zoom_budget_one_returns_root():
    ids, names, vecs = make_corpus(4, 20)
    root = build_tree(ids, names, vecs, [])
    assert nodes_at_zoom(root, 1) == [root]


def test_zoom_covers_all_members_at_every_budget():
    """어떤 줌 레벨에서도 전체 엔티티가 빠짐없이 표현되어야 한다."""
    ids, names, vecs = make_corpus(4, 15)
    root = build_tree(ids, names, vecs, [])
    for budget in (1, 3, 6, 20):
        shown = nodes_at_zoom(root, budget)
        covered = {m for c in shown for m in c.member_ids}
        assert covered == set(ids)


def test_knn_k_adapts_to_small_corpus():
    """고정 k는 작은 코퍼스에서 그래프를 과연결시켜 클러스터를 하나로 뭉갠다(회귀)."""
    _, _, vecs = make_corpus(groups=3, per=8)   # n=24
    degree = {}
    for a, b in knn_edges(vecs, k=10):
        degree[a] = degree.get(a, 0) + 1
        degree[b] = degree.get(b, 0) + 1
    # sqrt(24)≈4 이므로 평균 차수가 노드 수의 절반에 근접하면 안 된다
    assert max(degree.values()) < len(vecs) / 2


def test_distinct_domains_stay_separate():
    """직교하는 3개 도메인이 3개 클러스터로 나뉘어야 한다."""
    ids, names, vecs = make_corpus(groups=3, per=10)
    root = build_tree(ids, names, vecs, [], min_split=6)
    top = [c for c in root.children]
    assert len(top) >= 3


def test_vote_label_skips_generic_headings():
    from app.core.hierarchy import StructurePlacement, _vote_label
    p = [
        StructurePlacement("강의", None, ("Examples", "Examples", "Thread-Safe Functions")),
        StructurePlacement("강의", None, ("Examples", "Thread-Safe Functions")),
        StructurePlacement("강의", None, ("Examples of Deadlock",)),
    ]
    assert _vote_label([0, 1], p, {"강의"}) == "Thread-Safe Functions"   # "Examples"(3표)보다 내용 있는 제목
    assert _vote_label([2], p, {"강의"}) == "Examples of Deadlock"       # 제목 일부가 Examples인 것은 통과
    only = [StructurePlacement("강의", None, ("Summary",))]
    assert _vote_label([0], only, {"강의"}) == "Summary"                 # 전부 일반 제목이면 그대로
