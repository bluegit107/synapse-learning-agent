"""노드군 계층화 — 평면 커뮤니티를 트리로.

## 왜 필요한가
`graph_metrics.compute()`의 Leiden은 **평면 파티션**만 준다. 커뮤니티 12개가 한 줄로 나열되면
사용자는 "어느 영역을 볼지"를 고를 수 없다. 그래프 뷰의 줌/접기, 배경 워터마크 라벨,
코호트 드릴다운이 전부 계층을 전제로 한다.

## 두 개의 신호를 쓴다
1. **그래프 구조** (relations) — 링크가 충분할 때 가장 정확하다
2. **임베딩 공간** (dense) — 링크가 0개여도 동작한다. **콜드 스타트에 결정적이다.**
   문서 3개를 막 올린 사용자에게는 관계 엣지가 거의 없어 Leiden이 쓸모없는 결과를 낸다.

임베딩 경로도 결국 Leiden으로 처리한다: 임베딩에서 kNN 그래프를 만들어 같은 기계에 넣는다.
별도 클러스터링 라이브러리(sklearn)를 의존성에 추가하지 않는 것이 목적이다(원칙).

## 라벨링은 LLM을 쓰지 않는다
클러스터 중심 벡터에 가장 가까운 **실제 멤버 이름**을 대표어로 쓴다.
- 비용 0, 지연 0
- 사용자 코퍼스에 실재하는 단어만 나오므로 **환각이 불가능하다** (I1의 정신과 같다)
- LLM 요약 라벨은 이후 선택적 고급 기능으로만 검토한다
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from uuid import UUID

import numpy as np

# 이보다 작은 클러스터는 더 쪼개지 않는다. 2~3개짜리를 계속 나누면 트리만 깊어진다.
MIN_SPLIT_SIZE = 8
MAX_DEPTH = 3
# 재귀 단계마다 resolution을 올려 더 잘게 쪼갠다. Leiden의 표준 사용법.
RESOLUTION_LADDER = (0.6, 1.0, 1.8)
# 엣지가 노드 수의 이 배수보다 적으면 그래프 구조를 믿지 않고 임베딩으로 간다.
SPARSE_EDGE_RATIO = 0.5
KNN_K = 10


@dataclass
class ClusterNode:
    """계층 트리의 한 노드. 리프는 실제 엔티티 집합, 내부 노드는 하위 클러스터를 가진다."""
    cluster_id: str                  # "0" / "0.2" / "0.2.1" — 경로가 곧 id
    depth: int
    label: str
    member_ids: tuple[UUID, ...]     # 이 서브트리에 속한 모든 엔티티
    centroid: np.ndarray | None = None
    children: list[ClusterNode] = field(default_factory=list)
    source: str = "graph"            # graph | embedding — 어느 신호로 쪼갰는지

    @property
    def size(self) -> int:
        return len(self.member_ids)

    @property
    def is_leaf(self) -> bool:
        return not self.children

    def walk(self):
        yield self
        for c in self.children:
            yield from c.walk()

    def find(self, cluster_id: str) -> ClusterNode | None:
        return next((n for n in self.walk() if n.cluster_id == cluster_id), None)


def l2_normalize(v: np.ndarray) -> np.ndarray:
    """코사인 유사도를 쓰므로 방향만 남긴다.

    산술 평균을 그냥 쓰면 노름이 줄어 왜곡된다(업로드하신 조사 문서의 지적 그대로).
    """
    norm = np.linalg.norm(v, axis=-1, keepdims=True)
    return np.divide(v, norm, out=np.zeros_like(v), where=norm > 1e-12)


def centroid(vectors: np.ndarray) -> np.ndarray:
    """클러스터 중심. 평균 후 정규화한다."""
    if len(vectors) == 0:
        raise ValueError("empty cluster has no centroid")
    return l2_normalize(vectors.mean(axis=0))


def nearest_member(center: np.ndarray, vectors: np.ndarray, names: Sequence[str]) -> str:
    """중심에 가장 가까운 실제 멤버 이름을 대표어로. LLM 없이 라벨을 얻는 방법.

    사용자 코퍼스에 실재하는 단어만 나오므로 환각이 불가능하다.
    """
    if len(vectors) == 0:
        return "(빈 클러스터)"
    sims = l2_normalize(vectors) @ center
    return names[int(np.argmax(sims))]


def knn_edges(vectors: np.ndarray, k: int = KNN_K) -> list[tuple[int, int]]:
    """임베딩에서 kNN 그래프를 만든다 — 관계 엣지가 없어도 클러스터링이 가능해진다.

    sklearn을 쓰지 않고 정규화 후 내적으로 처리한다(코사인 = 정규화 벡터의 내적).
    노드 수가 수만 개를 넘으면 청크 처리가 필요하지만, 개인 지식베이스 규모에서는 충분하다.
    """
    n = len(vectors)
    if n < 2:
        return []
    # k를 코퍼스 크기에 맞춘다. 고정 k는 작은 코퍼스에서 치명적이다 —
    # 노드 24개에 k=10이면 각 노드가 그래프의 40%와 연결되어 커뮤니티가 하나로 뭉개진다.
    # sqrt(n)은 그래프 클러스터링에서 흔히 쓰는 경험칙이다.
    k = max(2, min(k, int(n ** 0.5), n - 1))
    normed = l2_normalize(vectors)
    sims = normed @ normed.T
    np.fill_diagonal(sims, -np.inf)          # 자기 자신 제외
    neighbors = np.argpartition(-sims, kth=k - 1, axis=1)[:, :k]
    edges = {(min(i, int(j)), max(i, int(j))) for i, row in enumerate(neighbors) for j in row}
    return sorted(edges)


PartitionFn = Callable[[int, Sequence[tuple[int, int]], float], list[int]]
"""(노드수, 엣지, resolution) -> 각 노드의 커뮤니티 번호. 테스트에서 가짜를 주입한다."""


def leiden_partition(n: int, edges: Sequence[tuple[int, int]], resolution: float) -> list[int]:
    """기본 파티셔너. graph_metrics와 같은 이유로 Leiden을 쓴다(연결 끊긴 커뮤니티 방지)."""
    import igraph as ig
    import leidenalg as la

    g = ig.Graph(n=n, edges=list(edges), directed=False)
    part = la.find_partition(
        g, la.RBConfigurationVertexPartition, resolution_parameter=resolution, seed=42
    )
    return list(part.membership)


def build_tree(
    entity_ids: Sequence[UUID],
    names: Sequence[str],
    vectors: np.ndarray | None,
    edges: Sequence[tuple[int, int]],
    *,
    partition_fn: PartitionFn = leiden_partition,
    max_depth: int = MAX_DEPTH,
    min_split: int = MIN_SPLIT_SIZE,
) -> ClusterNode:
    """엔티티 집합을 계층 클러스터 트리로 만든다.

    Args:
        entity_ids / names: 병렬 배열. 인덱스가 곧 내부 노드 번호.
        vectors: (n, dim) 임베딩. None이면 그래프 구조만 쓴다.
        edges: (i, j) 인덱스 쌍. 관계 그래프.

    Returns:
        루트 ClusterNode. `walk()`로 순회하고 `find(id)`로 조회한다.
    """
    n = len(entity_ids)
    idx = list(range(n))
    root_label = nearest_member(centroid(vectors), vectors, names) if vectors is not None and n else "전체"
    root = ClusterNode(
        cluster_id="0",
        depth=0,
        label="전체" if n else "(비어 있음)",
        member_ids=tuple(entity_ids),
        centroid=centroid(vectors) if vectors is not None and n else None,
    )
    if n == 0:
        return root
    root.label = root_label if n < min_split else "전체"
    _split(root, idx, entity_ids, names, vectors, edges, 1, max_depth, min_split, partition_fn)
    return root


def _split(
    parent: ClusterNode,
    idx: list[int],
    entity_ids: Sequence[UUID],
    names: Sequence[str],
    vectors: np.ndarray | None,
    edges: Sequence[tuple[int, int]],
    depth: int,
    max_depth: int,
    min_split: int,
    partition_fn: PartitionFn,
) -> None:
    if depth > max_depth or len(idx) < min_split:
        return

    local = {g: i for i, g in enumerate(idx)}
    local_edges = [(local[a], local[b]) for a, b in edges if a in local and b in local]

    # 엣지가 너무 적으면 그래프 구조를 믿지 않는다. 콜드 스타트에서 이 분기가 항상 탄다.
    source = "graph"
    if vectors is not None and len(local_edges) < len(idx) * SPARSE_EDGE_RATIO:
        local_edges = knn_edges(vectors[idx])
        source = "embedding"

    if not local_edges:
        return

    resolution = RESOLUTION_LADDER[min(depth - 1, len(RESOLUTION_LADDER) - 1)]
    membership = partition_fn(len(idx), local_edges, resolution)

    groups: dict[int, list[int]] = {}
    for local_i, comm in enumerate(membership):
        groups.setdefault(comm, []).append(idx[local_i])

    # 전부 한 덩어리로 나왔으면 더 쪼갤 것이 없다. 무한 재귀 방지.
    if len(groups) <= 1:
        return

    for order, (_, members) in enumerate(sorted(groups.items(), key=lambda kv: -len(kv[1]))):
        child_vectors = vectors[members] if vectors is not None else None
        child_centroid = centroid(child_vectors) if child_vectors is not None else None
        label = (
            nearest_member(child_centroid, child_vectors, [names[m] for m in members])
            if child_centroid is not None
            else names[members[0]]
        )
        child = ClusterNode(
            cluster_id=f"{parent.cluster_id}.{order}",
            depth=depth,
            label=label,
            member_ids=tuple(entity_ids[m] for m in members),
            centroid=child_centroid,
            source=source,
        )
        parent.children.append(child)
        _split(
            child, members, entity_ids, names, vectors, edges,
            depth + 1, max_depth, min_split, partition_fn,
        )


def nodes_at_zoom(root: ClusterNode, budget: int) -> list[ClusterNode]:
    """렌더링 예산 안에서 보여줄 클러스터를 고른다 (Level of Detail).

    큰 클러스터부터 펼쳐서 예산을 채운다. 노드 2,000개를 한 번에 그리면 브라우저가 멈추므로
    , 그래프 뷰는 항상 이 함수를 거쳐 그릴 대상을 정한다.
    """
    if budget <= 0 or root.size == 0:
        return []
    # 루트에서 시작해 "펼쳐도 예산에 들어갈 때만" 펼친다.
    # 자식부터 시작하면 루트의 자식 수가 이미 예산을 넘는 경우 제한이 깨진다.
    frontier = [root]

    while True:
        expandable = [c for c in frontier if not c.is_leaf]
        if not expandable:
            break
        biggest = max(expandable, key=lambda c: c.size)
        if len(frontier) - 1 + len(biggest.children) > budget:
            break
        frontier.remove(biggest)
        frontier.extend(biggest.children)

    return sorted(frontier, key=lambda c: -c.size)


# --- 구조 우선 분할 --------------------------------------------------------
# 상위 계층은 원문 목차에서 온다: L0 = 원본 문서, L1 = 문서 안 최상위 제목. Leiden/kNN은 **같은 제목 섹션 안에서**
# 개념을 묶는 하위 레벨에만 쓴다. 전체 그래프에 Leiden을 돌려 상위 계층을 새로 만들던 방식은 라벨이 대표성이 없고
# ("val", "statement") 노드군이 81개로 잘게 쪼개졌다(PROBLEM_DEFINITION).

# 한 문서의 최상위 제목이 이보다 많으면(슬라이드 PDF는 페이지 제목이 곧 L1이라 40~60개) L1로 묶지 않고
# 문서 전체를 Leiden으로 나눈 뒤 각 묶음에 가장 많이 나온 제목을 라벨로 붙인다.
MAX_L1_GROUPS = 12
UNPLACED_LABEL = "미분류"


@dataclass(frozen=True)
class StructurePlacement:
    """개념 하나의 원문 위치. l0 = 주로 나오는 원본 문서 제목, l1 = 그 문서에서 주로 나오는 최상위 제목,
    headings = 그 개념이 나오는 원자문서들의 섹션 제목(중복 포함 — 라벨 투표용)."""
    l0: str
    l1: str | None
    headings: tuple[str, ...] = ()


@dataclass(frozen=True)
class StructureCluster:
    community: int
    label: str
    category: str
    path: tuple[str, ...]            # (l0,) 또는 (l0, l1) — 드릴다운 경로


# 내용을 말해 주지 않는 슬라이드·절 제목. 노드군 라벨로 뽑히면 "Examples" 같은 이름이 된다(점검, 강의 11개에서 21개짜리 군).
# 제목 전체가 이것뿐일 때만 거른다("Examples of Deadlock"은 통과)
_GENERIC_HEADING = re.compile(
    r"^(\(?\d+\)?[.)]?\s*)?(examples?|summary|today|outline|agenda|review|overview|introduction|q\s*&\s*a|questions?|recap"
    r"|요약|정리|예제|예시|목차|개요|질문)[\s:.]*$",
    re.IGNORECASE,
)


def _vote_label(members: Sequence[int], placements: Sequence[StructurePlacement], exclude: set[str]) -> str | None:
    from collections import Counter

    votes = Counter(h for m in members for h in placements[m].headings if h and h not in exclude)
    informative = Counter({h: n for h, n in votes.items() if not _GENERIC_HEADING.match(h.strip())})
    best = informative or votes   # 전부 일반 제목이면 그대로(라벨이 없는 것보다는 낫다)
    return best.most_common(1)[0][0] if best else None


def structure_partition(
    entity_ids: Sequence[UUID],
    names: Sequence[str],
    placements: Sequence[StructurePlacement],
    vectors: np.ndarray | None,
    edges: Sequence[tuple[int, int]],
    *,
    partition_fn: PartitionFn = leiden_partition,
    max_l1_groups: int = MAX_L1_GROUPS,
    min_split: int = MIN_SPLIT_SIZE,
) -> list[StructureCluster]:
    """개념마다 (노드군 번호, 노드군 라벨, 대분류)를 정한다. 반환 리스트는 entity_ids와 같은 순서."""
    from collections import defaultdict as _dd

    n = len(entity_ids)
    out: list[StructureCluster | None] = [None] * n
    by_l0: dict[str, list[int]] = _dd(list)
    for i, p in enumerate(placements):
        by_l0[p.l0 or UNPLACED_LABEL].append(i)

    next_id = 0
    for l0 in sorted(by_l0, key=lambda k: (k == UNPLACED_LABEL, k)):
        members = by_l0[l0]
        l1_values = {placements[i].l1 for i in members if placements[i].l1}
        groups: dict[str | None, list[int]] = _dd(list)
        if 0 < len(l1_values) <= max_l1_groups:
            for i in members:
                groups[placements[i].l1].append(i)
        else:
            groups[None] = members
        for l1, idx in sorted(groups.items(), key=lambda kv: (kv[0] is None, kv[0] or "")):
            leaves = _leaves_within(idx, entity_ids, names, vectors, edges, partition_fn, min_split)
            for leaf in leaves:
                label = _vote_label(leaf, placements, {l0}) or l1 or names[leaf[0]]
                cluster = StructureCluster(next_id, label, l0, (l0, l1) if l1 else (l0,))
                next_id += 1
                for i in leaf:
                    out[i] = cluster
    assert all(c is not None for c in out)  # 모든 개념은 정확히 한 L0 묶음에 들어간다
    return out  # type: ignore[return-value]


def _leaves_within(
    idx: list[int], entity_ids, names, vectors, edges, partition_fn, min_split,
) -> list[list[int]]:
    """같은 제목 섹션 안에서만 Leiden(엣지가 적으면 임베딩 kNN)으로 한 단계 나눈다."""
    if len(idx) < min_split:
        return [idx]
    local = {g: i for i, g in enumerate(idx)}
    local_edges = [(local[a], local[b]) for a, b in edges if a in local and b in local]
    sub = build_tree(
        [entity_ids[i] for i in idx], [names[i] for i in idx],
        vectors[idx] if vectors is not None else None, local_edges,
        partition_fn=partition_fn, max_depth=1, min_split=min_split,
    )
    if not sub.children:
        return [idx]
    pos = {entity_ids[i]: i for i in idx}
    return [[pos[e] for e in child.member_ids] for child in sub.children]
