"""그래프 중요도·커뮤니티 계산 — 인메모리(igraph), 결과만 DB 캐시.

왜 그래프DB가 아닌가:
    이 계산은 배치이고 전역이다. 10^5 노드 / 10^6 엣지 규모에서 igraph의 PageRank와 Leiden은
    수 초 안에 끝난다. 별도 그래프DB를 두는 비용(운영·동기화·일관성)이 이득보다 크다.
    엣지 테이블에서 읽어와 계산하고 node_metrics 테이블에 upsert하는 것으로 충분하다.

왜 Louvain이 아니라 Leiden인가:
    Louvain은 내부적으로 연결이 끊긴 커뮤니티를 생성할 수 있다(Traag et al. 2019).
    그래프 뷰에서 "한 주제 묶음"이 시각적으로 쪼개져 보이면 UX가 곧바로 무너지므로 Leiden을 쓴다.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from uuid import UUID

import igraph as ig
import leidenalg as la

# 중요도 가중치. MVP는 PageRank만 쓰지만, Phase 2에서 취약도(1-R)와 열람빈도를 같은 식에 더한다.
# breakdown을 JSONB로 보존하는 이유가 이것이다 — 가중치를 바꿔도 재계산 없이 재조합 가능.
WEIGHTS = {"pagerank": 1.0, "fragility": 0.0, "recency": 0.0}


@dataclass(frozen=True)
class NodeMetric:
    node_id: UUID
    pagerank: float
    community: int
    degree: int

    def importance(self, weights: dict[str, float] = WEIGHTS, fragility: float = 0.0) -> float:
        return weights["pagerank"] * self.pagerank + weights["fragility"] * fragility

    def breakdown(self, fragility: float = 0.0) -> dict:
        return {"pagerank": self.pagerank, "fragility": fragility, "degree": self.degree}


def compute(
    node_ids: Sequence[UUID],
    edges: Iterable[tuple[UUID, UUID]],
    *,
    resolution: float = 1.0,
    seed: int = 42,
) -> list[NodeMetric]:
    """엣지 목록으로부터 PageRank와 Leiden 커뮤니티를 계산한다.

    Args:
        node_ids: 고립 노드를 포함한 전체 노드. 순서가 곧 내부 인덱스가 된다.
        edges: (from, to) 쌍. 방향은 보존하되 커뮤니티 탐지는 무방향으로 수행한다.
        resolution: 클수록 커뮤니티가 잘게 쪼개진다. UI의 '묶기 강도' 슬라이더에 대응.
        seed: Leiden은 확률적이므로 시드를 고정해 세션 간 결과를 재현 가능하게 한다.
    """
    index = {nid: i for i, nid in enumerate(node_ids)}
    edge_list = [(index[a], index[b]) for a, b in edges if a in index and b in index]

    g = ig.Graph(n=len(node_ids), edges=edge_list, directed=True)
    pr = g.pagerank(damping=0.85)
    degrees = g.degree()

    undirected = g.as_undirected(mode="collapse")
    partition = la.find_partition(
        undirected,
        la.RBConfigurationVertexPartition,
        resolution_parameter=resolution,
        seed=seed,
    )
    membership = partition.membership

    return [
        NodeMetric(node_id=nid, pagerank=pr[i], community=membership[i], degree=degrees[i])
        for nid, i in index.items()
    ]
