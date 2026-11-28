"""강의 중 지금 말하는 슬라이드 찾기(2026-11-21, DECISIONS 0053). LLM 없음 — 계산만.

녹음 조각(15초)이 올 때마다 직전 조각과 합친 전사를 임베딩해 그 자료의 쪽마다 유사도(쪽에 걸친 원자문서 중 최대)를 받고,
'강의는 앞으로 나아간다'는 이동 모형으로 쪽 확률(belief)을 갱신한다(온라인 HMM 전방 필터 — 지금까지 들은 것만 쓴다).

확신이 충분할 때만 말로 찾은 쪽을 쓰고, 아니면 학생이 보던 쪽을 쓴다(정밀도 우선). 2026-11-21 실측(추천 시스템 2,
로컬 bge-m3, 손으로 확인한 표본 18개): 확신 0.8 이상이면 대부분 맞았고 0.6 미만은 대부분 틀렸다. 표본이 작다 — 실제 수업에서 더 본다.
"""
from __future__ import annotations

import math
from collections.abc import Sequence

STAY = 0.75        # 같은 쪽에 머무름
NEAR = 0.15        # 다음 1~3쪽
FAR = 0.07         # 그보다 앞쪽 어디든(절 건너뛰기)
# 나머지(0.03)는 뒤로 — 앞 슬라이드로 돌아가 다시 설명하는 일은 드물지만 있다
TAU = 0.02         # 유사도 차이를 확률로 바꾸는 온도 — 작을수록 한 조각에 크게 흔들린다(0.01·0.03보다 실측이 낫다)
CONFIDENT = 0.8    # 이 이상이면 말로 찾은 쪽을 쓴다


def step(belief: Sequence[float] | None, sims: Sequence[float]) -> list[float]:
    """이전 belief(없으면 고르게) → 이번 조각의 쪽별 유사도로 갱신한 belief. 길이는 쪽 수."""
    n = len(sims)
    if n == 0:
        return []
    prev = list(belief) if belief is not None and len(belief) == n else [1.0 / n] * n
    prior = [0.0] * n
    for i, b in enumerate(prev):
        if b < 1e-9:
            continue
        n_far = max(0, n - 1 - i - 3)
        for j in range(n):
            d = j - i
            if d == 0:
                w = STAY
            elif 0 < d <= 3:
                w = NEAR / 3
            elif d > 3:
                w = FAR / n_far
            else:
                w = (1 - STAY - NEAR - FAR) / i
            prior[j] += b * w
    top = max(sims)
    post = [p * math.exp((s - top) / TAU) for p, s in zip(prior, sims, strict=True)]
    z = sum(post) or 1.0
    return [p / z for p in post]


def decide(belief: Sequence[float], viewed_page: int | None) -> tuple[int | None, str | None]:
    """(쪽 1-기준, 근거) — 'speech'(말로 찾음) · 'view'(보던 쪽) · (None, None)(모름)."""
    if belief:
        best = max(range(len(belief)), key=lambda j: belief[j])
        if belief[best] >= CONFIDENT:
            return best + 1, "speech"
    if viewed_page:
        return viewed_page, "view"
    return None, None
