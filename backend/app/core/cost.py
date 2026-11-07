"""문서당 비용 추정과 상한 — 과금 전에 사용자에게 보여줄 숫자(PROBLEM_DEFINITION /P10).

추정 = 호출 수(구조에서 계산) × 호출당 비용(llm_calls의 과거 처리 실측 평균 토큰 × 모델 단가).
과거 기록이 없으면(첫 사용자) 2026-09-25 실측 평균을 기본값으로 쓴다. 이 값은 "대략 얼마"를 알려주는 용도이지
청구 금액이 아니다 — UI에도 추정치로 표시한다.

순수 함수만 둔다. 과거 평균 조회는 agents/가 하고 여기에는 숫자로 넘긴다.
"""
from __future__ import annotations

from dataclasses import dataclass, field

# USD / 1M 토큰 (입력, 출력). OpenRouter 표시가 기준 — 바뀔 수 있어 설정(LLM_PRICES_JSON)으로 덮어쓸 수 있다.
DEFAULT_PRICES: dict[str, tuple[float, float]] = {
    "google/gemini-2.5-flash": (0.30, 2.50),
    "anthropic/claude-sonnet-4.5": (3.0, 15.0),
    "bge-m3": (0.01, 0.0),
    "baai/bge-m3": (0.01, 0.0),
}
FALLBACK_PRICE = (1.0, 5.0)  # 단가표에 없는 모델은 보수적으로(비싸게) 본다
# 원자문서 1개가 덮는 원문 글자 수 — 실측: CS 강의 222자, 조밀한 전공 문서 330~430자(2026-10-07).
# 작을수록 보수적(원자문서·관계 쌍을 많이 잡는다). 과금 전 추정에서 원자문서 수를 글자 수로 센다.
CHARS_PER_ATOM = 300

# 2026-09-25 실측 평균(강의 PDF 11개, llm_calls) — 과거 기록이 없을 때만 쓴다. (평균 입력, 평균 출력) 토큰
DEFAULT_TOKENS: dict[str, tuple[int, int]] = {
    "decompose": (836, 676),
    "relate": (2600, 700),        # 새 호출 종류 — 첫 실측 전까지는 분해 호출 3배 규모로 가정
    "generate_card": (520, 260),  # 번역 레이어 출력만큼 기존 437/108보다 크게 잡는다
    "vision_page": (1800, 900),
    "doc_profile": (4500, 900),
    "quiz_item": (700, 260),      # 스튜디오 퀴즈 1문항(원문 조각 + 프롬프트 몫 / 풀이·문제·보기 4개) — 첫 실측 전 가정
    "skeleton_relations": (5000, 1500),   # 개념 목록 → 관계 1회(judge) # 목차 + 본문 표본(앞 6,000자 + 뒤 4조각) / 프로필 JSON — 문서당 1회(judge) # 쪽 그림 1장(긴 변 1600px) + 프롬프트·추출 글자 / 쪽 전사 — 첫 실측 전 가정
}
EMBED_TOKENS_PER_ATOM = 250
# 실측 비율(원자문서 718 / 섹션 461 / 청크 143)
DEFAULT_ATOMS_PER_SECTION = 1.56
# 배치당 쌍 수 상한은 30이지만 근거 토큰 상한(3,500) 때문에 실제로는 평균 약 15쌍이 들어간다(도메인 문서 4개 실측 10~26)
PAIRS_PER_BATCH = 15


@dataclass(frozen=True)
class UnitCosts:
    """호출 1회당 추정 비용(USD)."""
    decompose: float
    relate: float
    card: float
    embed_atom: float


def call_cost(tokens: tuple[float, float], model: str, prices: dict[str, tuple[float, float]] | None = None) -> float:
    p_in, p_out = (prices or DEFAULT_PRICES).get(model, FALLBACK_PRICE)
    return (tokens[0] * p_in + tokens[1] * p_out) / 1_000_000


def unit_costs(
    cheap_model: str,
    embed_model: str,
    history: dict[str, tuple[float, float]] | None = None,
    prices: dict[str, tuple[float, float]] | None = None,
) -> UnitCosts:
    """history: purpose → (평균 입력 토큰, 평균 출력 토큰). 없는 purpose는 DEFAULT_TOKENS."""
    h = {**DEFAULT_TOKENS, **(history or {})}
    return UnitCosts(
        decompose=call_cost(h["decompose"], cheap_model, prices),
        relate=call_cost(h["relate"], cheap_model, prices),
        card=call_cost(h["generate_card"], cheap_model, prices),
        embed_atom=call_cost((EMBED_TOKENS_PER_ATOM * 2, 0), embed_model, prices),  # 본문 1회 + 카드 답 검증 1회
    )


@dataclass(frozen=True)
class GateOutcome:
    """임계치 하나에서의 승격 결과 규모 — 비용은 이것에 비례한다."""
    promoted: int
    card_atoms: int       # 승격 개념이 하나라도 나오는 원자문서 수(= 카드 생성 대상)
    pairs: int            # 같은 원자문서에 함께 나오는 승격 개념 쌍 수(= 관계 판정 대상)


@dataclass
class CostPlan:
    threshold: int
    chunks: int
    atoms: int
    promoted: int
    card_atoms: int
    relation_batches: int
    usd: float
    breakdown: dict[str, float] = field(default_factory=dict)
    raised_from: int | None = None     # 상한 때문에 임계치를 올렸으면 원래 값
    fits_cap: bool = True

    def as_dict(self) -> dict:
        return {
            "threshold": self.threshold, "chunks": self.chunks, "atoms": self.atoms, "promoted": self.promoted,
            "card_atoms": self.card_atoms, "relation_batches": self.relation_batches,
            "usd": round(self.usd, 4), "breakdown": {k: round(v, 4) for k, v in self.breakdown.items()},
            "raised_from": self.raised_from, "fits_cap": self.fits_cap,
        }


def plan(chunks: int, atoms: int, gate: GateOutcome, unit: UnitCosts, threshold: int) -> CostPlan:
    batches = -(-gate.pairs // PAIRS_PER_BATCH) if gate.pairs else 0
    breakdown = {
        "decompose": chunks * unit.decompose,
        "relate": batches * unit.relate,
        "cards": gate.card_atoms * unit.card,
        "embed": atoms * unit.embed_atom,
    }
    return CostPlan(threshold, chunks, atoms, gate.promoted, gate.card_atoms, batches, sum(breakdown.values()), breakdown)


def fit_to_cap(
    chunks: int, atoms: int, curve: dict[int, GateOutcome], unit: UnitCosts, threshold: int, cap_usd: float | None,
) -> CostPlan:
    """임계치 threshold에서 추정하고, 상한을 넘으면 넘지 않는 가장 낮은 임계치로 올린다.
    어떤 임계치로도 못 맞추면(분해 비용만으로 초과 등) 가장 높은 임계치의 계획을 fits_cap=False로 돌려준다 —
    그때는 호출자가 사용자에게 재확인을 받아야 한다."""
    base = plan(chunks, atoms, curve.get(threshold, GateOutcome(0, 0, 0)), unit, threshold)
    if cap_usd is None or base.usd <= cap_usd:
        return base
    for t in sorted(k for k in curve if k > threshold):
        p = plan(chunks, atoms, curve[t], unit, t)
        if p.usd <= cap_usd:
            p.raised_from = threshold
            return p
    highest = max(curve) if curve else threshold
    p = plan(chunks, atoms, curve.get(highest, GateOutcome(0, 0, 0)), unit, highest)
    p.raised_from = threshold if highest != threshold else None
    p.fits_cap = False
    return p
