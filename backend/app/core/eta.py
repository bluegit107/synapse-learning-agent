"""처리 남은 시간 추정("약 2분 남음") — 순수 함수. DB·시계 없음.

과거 처리 속도로 추정한다: 개념 지도의 청크당 시간(llm_calls.latency_ms). 원문 나누기는 동시에 concurrency개씩 돌고,
개념 지도(맵-리듀스 + 관계 1회)는 차례로 돈다. 카드는 'ready' 뒤에 따로 만든다(DECISIONS 0054) — 남은 시간에 넣지 않는다.
추정치일 뿐이다 — 화면은 "약 N분"으로 반올림해 보여주고, 과거 기록이 없으면 기본값을 쓴다.
"""
from __future__ import annotations

from dataclasses import dataclass

# chunk = 원문 구간 원자문서 + 임베딩(LLM 없음) 청크 1개 초 — A/B 실측(11-16, 청크 35개 7~11초).
# map = 개념 지도의 청크 1개당 초(차례로 돈다) — 첫 실측 전 어림(청크 35개 강의 ≈ 3~4분). 기록이 생기면 agents/concepts.processing_speed가 바꾼다
DEFAULT_SEC = {"chunk": 0.3, "map": 6.0}


@dataclass(frozen=True)
class Speed:
    sec: dict[str, float]            # chunk = 청크 1개 초, map = 청크당 초
    concurrency: int


@dataclass(frozen=True)
class Estimate:
    fraction: float                  # 0~1, 남은 일을 시간 가중으로 본 진행률
    eta_seconds: int


def estimate(
    *, chunks_total: int, chunks_done: int, map_done: bool, speed: Speed, map_fraction: float = 0.0,
) -> Estimate | None:
    """map_fraction = 개념 지도 절 중 끝난 비율 — 지도가 가장 긴 단계라 절마다 진행이 보이게."""
    if chunks_total <= 0:
        return None
    conc = max(1, speed.concurrency)
    # (양, 끝난 양, 1개당 초, 동시 실행 수)
    work = [
        (chunks_total, min(chunks_done, chunks_total), speed.sec["chunk"], conc),
        (chunks_total, chunks_total if map_done else round(chunks_total * min(1.0, map_fraction)), speed.sec["map"], 1),
    ]
    total = sum(n * s / c for n, _, s, c in work)
    left = sum((n - d) * s / c for n, d, s, c in work)
    if total <= 0:
        return None
    return Estimate(fraction=round(1 - left / total, 3), eta_seconds=round(left))
