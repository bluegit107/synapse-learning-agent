"""자료 유형 라우터 — 어떤 학습 구조 워크플로를 돌릴지 **코드가** 고른다(LLM 0원, 재현 가능).

자료 유형 판별(core/profiles.classify, 결정적)의 결과 → 워크플로 이름. 파이프라인 앞부분(파싱·원자 분해·카드)은 공통이고
학습 구조 단계만 갈라진다:
  concepts 개념 골격: S1 골격(에이전트) → S2 검증(도구) → 관계(에이전트) → 그래프·학습 지도
  expressions 언어 습득: L1 표현·문형(에이전트) → L2 원문 대조 검증(도구) → 단원별 표현 목록(그래프 노드 없음)
새 유형은 여기 한 줄과 워크플로 하나를 등록하는 것으로 붙는다(예: 역사 연표).
"""
from __future__ import annotations

from typing import Literal

Workflow = Literal["concepts", "expressions"]

ROUTES: dict[str, Workflow] = {   # 공부 방식(core/profiles v2, 11-28) → 워크플로
    "concept": "concepts",
    "procedure": "concepts",
    "memorize": "concepts",
    "language": "expressions",
}
DEFAULT: Workflow = "concepts"


def route(profile: str | None) -> Workflow:
    return ROUTES.get(profile or "", DEFAULT)
