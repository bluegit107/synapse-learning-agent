"""노드·간선 품질 신호(2026-10-07, 그래프 품질 디버깅) — 판정이 아니라 측정값. 임계값은 개발자가 디버그 패널에서 고른다.

- code_like: 코드 식별자처럼 생긴 이름(밑줄·경로·괄호·%레지스터·camelCase·확장자). 컴퓨터공학 자료에서 지엽적 노드가 많은 원인 측정용.
- support: 간선 양 끝 개념이 같은 원자문서에 함께 나온 횟수 — LLM 확신도와 별개인, 원문에 근거한 연결 강도.
"""
from __future__ import annotations

import re

_CODE = re.compile(
    r"[_%#$<>{}\[\]\\]"             # 밑줄·레지스터·괄호류
    r"|^/\w|\w/\w+/"                   # 경로(/bin/kill, a/b/c) — "I/O"는 개념이라 빼낸다
    r"|\(\)"                          # 함수 호출 모양
    r"|\.(c|h|py|js|ts|java|cpp|sh|txt)\b"  # 파일 확장자
    r"|^-{1,2}\w"                     # 명령 옵션
    r"|[a-z][A-Z]"                    # camelCase
    r"|^\w+\.\w+$"                    # a.b 꼴
)


def code_like(name: str) -> bool:
    return bool(_CODE.search(name.strip()))
