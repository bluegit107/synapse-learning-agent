"""엔티티 리졸루션 후보 생성 — 임베딩 유사도만 계산한다.

동일성 최종 판정은 LLM(agents/curator.py)이, 확정은 사용자가 한다 — 여기서는
"검토할 가치가 있는 후보 쌍"만 골라낸다. 순수 함수라 DB·HTTP를 모른다.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

SIMILARITY_THRESHOLD = 0.85  # — 미만은 병합 제안을 만들지 않는다(노이즈 큐 방지)


@dataclass(frozen=True)
class EntityVector:
    entity_id: UUID
    entity_type: str
    vector: Sequence[float]


@dataclass(frozen=True)
class MergeCandidate:
    entity_a: UUID
    entity_b: UUID
    similarity: float


def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = sum(x * x for x in a) ** 0.5
    norm_b = sum(y * y for y in b) ** 0.5
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def find_merge_candidates(
    new_entities: Sequence[EntityVector],
    candidate_pool: Sequence[EntityVector],
    threshold: float = SIMILARITY_THRESHOLD,
) -> list[MergeCandidate]:
    """`new_entities`(이번 인제스천에서 새로 만든/건드린 엔티티)를 `candidate_pool`(사용자의
    전체 엔티티, new_entities를 포함해도 된다)과 비교한다. new-vs-all만 본다 — old-vs-old는
    이전 인제스천에서 이미 비교됐다고 가정한다(호출자가 DB에 이미 있는 제안은 걸러낸다).

    같은 entity_type 안에서만 비교한다 — 인물과 개념은 이름이 같아도 다른 개체다.
    new_entities끼리의 쌍은 한 번만 센다(양방향 중복 방지).
    """
    seen: set[frozenset[str]] = set()
    out: list[MergeCandidate] = []
    for a in new_entities:
        for b in candidate_pool:
            if a.entity_id == b.entity_id or a.entity_type != b.entity_type:
                continue
            pair_key = frozenset({str(a.entity_id), str(b.entity_id)})
            if pair_key in seen:
                continue
            seen.add(pair_key)
            sim = cosine_similarity(a.vector, b.vector)
            if sim >= threshold:
                out.append(MergeCandidate(a.entity_id, b.entity_id, sim))
    return out
