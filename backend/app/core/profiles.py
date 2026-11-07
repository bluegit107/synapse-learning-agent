"""자료 유형(학습 도메인 프로필) 판별 v1 — 결정적 신호만, LLM 없음(2026-10-08).

근거: 지식 구조(Biglan hard/soft·pure/applied) × 지식 유형(Anderson·Krathwohl 사실/개념/절차).
분야 이름이 아니라 "어떻게 공부하는 자료인가"로 나눈다:
  theory       이론·개념형 — 생물·경제·사회과학(기전·원인-결과·비교)
  engineering  공학·절차형 — CS·공학(구성요소·절차·코드)
  quantitative 수리형 — 물리·수학(식·유도·적용 조건)
  history      역사·지리형 — 사건·시대·장소·인과
  language     언어 습득형 — 표현·어휘 암기(개념 그래프보다 어휘·문장 카드)
측정값과 임계값은 도메인 검증 문서 5종 + CS 강의로 정했다(2026-10-08 실측: 수식 밀도 양자 17.9 vs 다른 문서 ≤ 4,
코드 밀도 CS 0.55~5.4 vs 비CS 0, 외국어 표기 FSI 30 vs ≤ 0.05, 시대어 역사 2.45 vs ≤ 0.01). 틀리면 사용자가 바꾼다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

PROFILES = ("theory", "engineering", "quantitative", "history", "language")

_MATH = re.compile(r"[=∑∫∂ψφΨΦℏħ∇√≈≤≥±×÷∞αβγδεθλμνπρστωΩΔ]|\^|\b[a-zA-Z]_\{?\w|\bd[xyt]\b")
_CODE = re.compile(r"[{};]\s*$|\b(?:int|void|return|printf|include|def|while|for)\b\s*[\(\{]|->|==|\w\(\)|_\w+\(", re.MULTILINE)
_ERA = re.compile(r"B\.?C\.?E?\b|\bcentur(?:y|ies)\b|\bdynast(?:y|ies)\b|\bempires?\b|\bkings?\b|\bkingdoms?\b|기원전|왕조|세기", re.IGNORECASE)
_FOREIGN = re.compile(r"[áéíóúñ¿¡àèìòùâêîôûçäöüßœ]|[぀-ヿ]|[Ѐ-ӿ]")   # 라틴 악센트·가나·키릴

# 1,000자당 밀도 임계 — 각 프로필의 "확실" 기준(이 값의 2배면 확신 1.0)
THRESHOLDS = {"quantitative": 8.0, "engineering": 0.5, "history": 1.0, "language": 5.0}


@dataclass(frozen=True)
class ProfileResult:
    profile: str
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
        "foreign": round(len(_FOREIGN.findall(text)) / k, 2),
        "short_lines": round(sum(1 for ln in lines if len(ln.strip()) < 30) / max(1, len(lines)), 2),
        "chars": len(text),
    }


def classify(text: str) -> ProfileResult:
    s = signals(text)
    # 각 프로필 점수 = 밀도 / 임계(1이면 기준선). 언어형은 짧은 줄(어휘 목록·대화) 비율을 곱해 산문 속 외래어를 거른다
    score = {
        "quantitative": s["math"] / THRESHOLDS["quantitative"],
        # 코드가 있으면 수식 기호(=, ->)가 함께 늘어난다 — 공학형이 수리형을 가리지 않게 코드를 먼저 본다
        "engineering": s["code"] / THRESHOLDS["engineering"],
        "history": s["era"] / THRESHOLDS["history"],
        "language": s["foreign"] / THRESHOLDS["language"] * min(1.0, s["short_lines"] / 0.5),
    }
    ranked = sorted(score.items(), key=lambda kv: -kv[1])
    top, top_score = ranked[0]
    second = ranked[1][0] if ranked[1][1] >= 1.0 else None
    if top_score < 1.0:
        # 어느 신호도 기준선을 넘지 않으면 이론·개념형(기본) — 확신은 가장 가까운 신호와의 거리로
        return ProfileResult("theory", top if top_score >= 0.5 else None, round(1.0 - top_score / 2, 2), s)
    return ProfileResult(top, second, round(min(1.0, top_score / 2), 2), s)
