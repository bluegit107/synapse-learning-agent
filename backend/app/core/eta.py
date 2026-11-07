"""처리 남은 시간 추정("약 2분 남음") — 순수 함수. DB·시계 없음.

과거 처리 속도로 추정한다: 단계별 LLM 호출 1회의 평균 지연(llm_calls.latency_ms)과, 끝난 문서들에서 본
"청크 1개당 관계 배치·카드 수"(아직 승격 전이라 뒤 단계의 양을 모를 때 쓴다). 호출은 동시에 concurrency개씩 돈다.
추정치일 뿐이다 — 화면은 "약 N분"으로 반올림해 보여주고, 과거 기록이 없으면 기본값(강의 11개 실측, 2026-09-26)을 쓴다.
"""
from __future__ import annotations

from dataclasses import dataclass

# 강의 PDF 11개 재실측(synapse_e2e_v2)의 평균 — 기록이 없는 새 설치에서만 쓰인다
DEFAULT_SEC = {"decompose": 7.4, "relate": 7.0, "generate_card": 3.6}
DEFAULT_BATCHES_PER_CHUNK = 0.6
DEFAULT_CARDS_PER_CHUNK = 2.6


@dataclass(frozen=True)
class Speed:
    sec: dict[str, float]            # 단계 → 호출 1회 평균 초
    batches_per_chunk: float
    cards_per_chunk: float
    concurrency: int


@dataclass(frozen=True)
class Estimate:
    fraction: float                  # 0~1, 남은 일을 시간 가중으로 본 진행률
    eta_seconds: int


def estimate(
    *, chunks_total: int, chunks_done: int, batches_total: int, batches_done: int,
    cards_total: int, cards_done: int, speed: Speed,
) -> Estimate | None:
    if chunks_total <= 0:
        return None
    # 뒤 단계의 양은 승격이 끝나야 정해진다 — 그 전에는 과거 비율로 채운다
    batches = batches_total or round(chunks_total * speed.batches_per_chunk)
    cards = cards_total or round(chunks_total * speed.cards_per_chunk)
    work = [
        (chunks_total, min(chunks_done, chunks_total), speed.sec["decompose"]),
        (batches, min(batches_done, batches), speed.sec["relate"]),
        (cards, min(cards_done, cards), speed.sec["generate_card"]),
    ]
    total = sum(n * s for n, _, s in work)
    left = sum((n - d) * s for n, d, s in work)
    if total <= 0:
        return None
    return Estimate(fraction=round(1 - left / total, 3), eta_seconds=round(left / max(1, speed.concurrency)))
