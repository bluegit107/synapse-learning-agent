"""Reciprocal Rank Fusion — dense/sparse/graph 결과 결합.

왜 RRF인가:
    dense 코사인 유사도(0~1)와 sparse 어휘 가중치 합(범위 비고정)은 스케일이 다르다.
    가중합을 쓰려면 정규화 파라미터를 튜닝해야 하고, 코퍼스가 바뀌면 다시 튜닝해야 한다.
    RRF는 점수를 버리고 **순위만** 쓰므로 파라미터가 k 하나뿐이고 코퍼스 변화에 강건하다.
    검색 결과 융합에서 오래 검증된 기본값이며, 여기서는 세 번째 채널(그래프 이웃)도 같은 방식으로 섞는다.
"""

from __future__ import annotations

from collections.abc import Hashable, Sequence
from typing import TypeVar

T = TypeVar("T", bound=Hashable)

RRF_K = 60  # 표준 기본값. 낮추면 상위 순위 가중이 커진다. 변경 시 eval로 근거를 남길 것.


def reciprocal_rank_fusion[T: Hashable](
    ranked_lists: Sequence[Sequence[T]],
    *,
    k: int = RRF_K,
    weights: Sequence[float] | None = None,
    top_n: int | None = None,
) -> list[tuple[T, float]]:
    """여러 순위 리스트를 하나로 융합한다.

    Args:
        ranked_lists: 각 채널의 결과 id 리스트(점수 내림차순 정렬 상태).
        weights: 채널별 가중치. None이면 균등. 예: dense/sparse는 1.0, 그래프 이웃은 0.5.
        top_n: 상위 N개만 반환.

    Returns:
        (id, rrf_score) 내림차순 리스트.
    """
    if weights is None:
        weights = [1.0] * len(ranked_lists)
    if len(weights) != len(ranked_lists):
        raise ValueError("weights length must match ranked_lists length")

    scores: dict[T, float] = {}
    for channel, weight in zip(ranked_lists, weights):
        for rank, item in enumerate(channel, start=1):
            scores[item] = scores.get(item, 0.0) + weight / (k + rank)

    ordered = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    return ordered[:top_n] if top_n else ordered
