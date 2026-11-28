"""자료 유형 = 공부 방식(11-28 v2) — 결정적 신호만, LLM 없음.

분야 이름이 아니라 "어떻게 공부하는 자료인가"로 네 가지(옛 5종 theory·engineering·quantitative·history·language를 다시 묶음):
  concept    이해형 — 기전·원리·원인-결과·비교를 이해(생물·경제·사회과학, 개념 위주 CS)          ← 옛 theory
  procedure  풀이·절차형 — 식·유도·계산, 알고리즘·코드·절차를 따라가고 적용(물리·수학·시스템 프로그래밍) ← 옛 quantitative·engineering
  memorize   암기형 — 용어·구조·분류·연대를 정확히 기억(역사, 해부·약리 같은 의치학 기초)            ← 옛 history + 새 '용어' 신호
  language   언어형 — 표현·어휘를 외워 꺼내 씀(외국어)                                           ← 옛 language
variant는 같은 공부 방식 안에서 개념 뽑기 프롬프트를 고르는 하위 신호다(math|code, era|terms) — 옛 프롬프트를 그대로 쓰게 해
재분류가 처리 품질을 바꾸지 않는다(측정 없이 바꾸지 않는다).

임계값: 수식·코드·연대·외국어는 2026-10-08 실측(도메인 문서 5종 + CS 강의)에서 정한 값 그대로.
'용어' 신호(한글 용어 뒤 괄호 속 라틴 표기 — '하악골(mandible)')는 아직 실제 의치학 자료로 맞춰 보지 않았다(v1, 보정 대상).
틀리면 사용자가 바꾼다(자료 정보 · 학습 지도에서).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

PROFILES = ("concept", "procedure", "memorize", "language")
# 옛 이름 → 새 이름(alembic 0038이 저장된 값을 이렇게 바꿨다)
LEGACY = {"theory": ("concept", None), "engineering": ("procedure", "code"), "quantitative": ("procedure", "math"),
          "history": ("memorize", "era"), "language": ("language", None)}

_MATH = re.compile(r"[=∑∫∂ψφΨΦℏħ∇√≈≤≥±×÷∞αβγδεθλμνπρστωΩΔ]|\^|\b[a-zA-Z]_\{?\w|\bd[xyt]\b")
_CODE = re.compile(r"[{};]\s*$|\b(?:int|void|return|printf|include|def|while|for)\b\s*[\(\{]|->|==|\w\(\)|_\w+\(", re.MULTILINE)
_ERA = re.compile(r"B\.?C\.?E?\b|\bcentur(?:y|ies)\b|\bdynast(?:y|ies)\b|\bempires?\b|\bkings?\b|\bkingdoms?\b|기원전|왕조|세기", re.IGNORECASE)
_FOREIGN = re.compile(r"[áéíóúñ¿¡àèìòùâêîôûçäöüßœ]|[぀-ヿ]|[Ѐ-ӿ]")   # 라틴 악센트·가나·키릴
_TERM = re.compile(r"[가-힣]{2,}\s?\(\s?[A-Za-z][A-Za-z .,'-]{2,}\)")       # '하악골(mandible)' — 한글 용어 + 원어 병기

# 1,000자당 밀도 임계 — 각 신호의 "확실" 기준(이 값의 2배면 확신 1.0)
# code 0.5 → 1.0(11-28): 공부 방식으로는 코드가 조금 섞인 개념 강의(딥러닝 임베딩, 0.54)는 이해형이다. 시스템 프로그래밍 강의는 1.66 이상.
# 같은 로컬 자료로 고르고 잰 값이라(18/18) 새 자료로 다시 본다
THRESHOLDS = {"math": 8.0, "code": 1.0, "era": 1.0, "terms": 3.0, "language": 5.0}


@dataclass(frozen=True)
class ProfileResult:
    profile: str
    variant: str | None        # procedure: math|code · memorize: era|terms · 그 밖 None
    secondary: str | None
    confidence: float
    signals: dict[str, float]


def signals(text: str) -> dict[str, float]:
    k = max(1.0, len(text) / 1000)
    lines = [ln for ln in text.splitlines() if ln.strip()]
    return {
        "math": round(len(_MATH.findall(text)) / k, 2),
        "code": round(len(_CODE.findall(text)) / k, 2),
        "era": round(len(_ERA.findall(text)) / k, 2),
        "terms": round(len(_TERM.findall(text)) / k, 2),
        "foreign": round(len(_FOREIGN.findall(text)) / k, 2),
        "short_lines": round(sum(1 for ln in lines if len(ln.strip()) < 30) / max(1, len(lines)), 2),
        "chars": len(text),
    }


def classify(text: str) -> ProfileResult:
    s = signals(text)
    # 하위 신호 점수 = 밀도 / 임계(1이면 기준선). 코드가 있으면 수식 기호(=, ->)도 늘어난다 — 코드를 먼저 본다(옛 규칙 그대로)
    sub = {
        ("procedure", "math"): s["math"] / THRESHOLDS["math"],
        ("procedure", "code"): s["code"] / THRESHOLDS["code"],
        ("memorize", "era"): s["era"] / THRESHOLDS["era"],
        # 용어 병기는 강의 슬라이드(짧은 줄)에서 암기 자료의 신호 — 산문 속 원어 병기는 덜 센다
        ("memorize", "terms"): s["terms"] / THRESHOLDS["terms"] * min(1.0, s["short_lines"] / 0.5),
        ("language", None): s["foreign"] / THRESHOLDS["language"] * min(1.0, s["short_lines"] / 0.5),
    }
    ranked = sorted(sub.items(), key=lambda kv: -kv[1])
    (top, variant), top_score = ranked[0]
    second = next((p for (p, _v), sc in ranked[1:] if p != top and sc >= 1.0), None)
    if top_score < 1.0:
        # 어느 신호도 기준선을 넘지 않으면 이해형(기본) — 확신은 가장 가까운 신호와의 거리로
        return ProfileResult("concept", None, top if top_score >= 0.5 else None, round(1.0 - top_score / 2, 2), s)
    return ProfileResult(top, variant, second, round(min(1.0, top_score / 2), 2), s)


def variant_of(profile: str | None, signals_: dict | None) -> str | None:
    """저장된 신호로 하위 유형을 다시 고른다(사용자가 유형만 바꿨을 때도) — 프롬프트 고르기용."""
    sig = signals_ or {}
    if profile == "procedure":
        return "code" if sig.get("code", 0) / THRESHOLDS["code"] >= sig.get("math", 0) / THRESHOLDS["math"] else "math"
    if profile == "memorize":
        return "terms" if sig.get("terms", 0) / THRESHOLDS["terms"] > sig.get("era", 0) / THRESHOLDS["era"] else "era"
    return None
