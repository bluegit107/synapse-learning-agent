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
    "google/gemini-2.5-flash": (0.30, 2.50),        # 2026-12-02 OpenRouter에서 내려감 — 옛 기록 단가로 남긴다
    "google/gemini-3-flash-preview": (0.50, 3.00),
    "anthropic/claude-sonnet-4.5": (3.0, 15.0),
    "anthropic/claude-haiku-4.5": (1.0, 5.0),     # 개념 지도 모델 A/B 후보(11-28) — Anthropic 공시 단가
    "bge-m3": (0.01, 0.0),
    "baai/bge-m3": (0.01, 0.0),
}
FALLBACK_PRICE = (1.0, 5.0)  # 단가표에 없는 모델은 보수적으로(비싸게) 본다
# 원자문서 1개가 덮는 원문 글자 수 — 실측: CS 강의 222자, 조밀한 전공 문서 330~430자(2026-10-07).
# 작을수록 보수적(원자문서·관계 쌍을 많이 잡는다). 과금 전 추정에서 원자문서 수를 글자 수로 센다.
CHARS_PER_ATOM = 300

# 2026-09-25 실측 평균(강의 PDF 11개, llm_calls) — 과거 기록이 없을 때만 쓴다. (평균 입력, 평균 출력) 토큰
DEFAULT_TOKENS: dict[str, tuple[int, int]] = {
    "generate_card": (520, 260),  # 언어 표현 카드 1장(원자문서 1개) — 번역 레이어 출력 포함
    # 개념 1개의 카드 호출(core 2·support 1장) — 2026-11-21 A/B 실측 입력 1,060 / 출력 213(번역 없이). 번역을 받으면 출력이 대략 두 배
    "concept_cards": (1100, 420),
    "concept_explain": (1100, 360),   # 개념 1개의 쉬운 설명(core/explain) — 2026-11-21 A/B 실측 평균
    "vision_page": (1800, 900),
    "doc_profile": (4500, 900),
    "quiz_item": (700, 260),      # 스튜디오 퀴즈 1문항(원문 조각 + 프롬프트 몫 / 풀이·문제·보기 4개) — 첫 실측 전 가정
    "skeleton_relations": (5000, 1500),   # 개념 목록 → 관계 1회(judge) # 목차 + 본문 표본(앞 6,000자 + 뒤 4조각) / 프로필 JSON — 문서당 1회(judge) # 쪽 그림 1장(긴 변 1600px) + 프롬프트·추출 글자 / 쪽 전사 — 첫 실측 전 가정
}
EMBED_TOKENS_PER_ATOM = 250
# 실측 비율(원자문서 718 / 섹션 461 / 청크 143)
DEFAULT_ATOMS_PER_SECTION = 1.56
# 개념 지도 개념 수 어림 — 실측(강의·도메인 문서 5개, 2026-11-16): 원자문서 160~424개에 개념 22~35개.
# 개념 수는 원자문서 수에 거의 비례하지 않는다(지도는 문서 전체를 몇십 개 개념으로 묶는다) → 10 + 원자문서/16, 상한 45
CONCEPTS_BASE, ATOMS_PER_EXTRA_CONCEPT, MAX_CONCEPTS = 10, 16, 45
# 개념 하나의 카드 수 평균 — core 2·support 1, 실측(A/B 2026-11-21) 통과·중복 거름 뒤 1.5~1.7
CARDS_PER_CONCEPT = 1.6


@dataclass(frozen=True)
class UnitCosts:
    """호출 1회당 추정 비용(USD). card = 개념 1개의 카드 호출, explain = 개념 1개의 쉬운 설명."""
    card: float
    embed_atom: float
    explain: float = 0.0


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
        card=call_cost(h["concept_cards"], cheap_model, prices),
        explain=call_cost(h["concept_explain"], cheap_model, prices),
        embed_atom=call_cost((EMBED_TOKENS_PER_ATOM * 2, 0), embed_model, prices),  # 본문 1회 + 카드 답 검증 1회
    )


def estimate_concepts(atoms: int) -> int:
    return max(1, min(atoms, MAX_CONCEPTS, round(CONCEPTS_BASE + atoms / ATOMS_PER_EXTRA_CONCEPT)))


@dataclass
class CostPlan:
    chunks: int
    atoms: int
    concepts: int          # 개념 지도 개념 수 어림
    cards: int             # 카드 수 어림(개념 × 1.6) — 카드는 첫 처리('ready') 뒤에 만든다(DECISIONS 0054)
    usd: float
    breakdown: dict[str, float] = field(default_factory=dict)
    fits_cap: bool = True

    def as_dict(self) -> dict:
        return {
            "chunks": self.chunks, "atoms": self.atoms, "concepts": self.concepts, "cards": self.cards,
            "usd": round(self.usd, 4), "breakdown": {k: round(v, 4) for k, v in self.breakdown.items()},
            "fits_cap": self.fits_cap,
        }


def plan(chunks: int, atoms: int, unit: UnitCosts, cap_usd: float | None) -> CostPlan:
    """카드·설명·임베딩 몫(개념마다 카드 1회 + 설명 1회 — 둘 다 'ready' 뒤에 만든다). 개념 지도·문서 프로필·쪽 비전 몫은
    호출자가 더한다(judge·vision 단가가 따로다). 넘으면 확인을 받는다(맞출 손잡이가 없다)."""
    concepts = estimate_concepts(atoms)
    breakdown = {"cards": concepts * unit.card, "explain": concepts * unit.explain, "embed": atoms * unit.embed_atom}   # 원자문서는 원문 구간이라 LLM 몫이 없다
    usd = sum(breakdown.values())
    return CostPlan(chunks, atoms, concepts, round(concepts * CARDS_PER_CONCEPT), usd, breakdown, cap_usd is None or usd <= cap_usd)
