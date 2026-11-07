"""원자 문서 분해 — 프롬프트와 순서 부여만 담당한다(순수, DB·HTTP 없음).

스키마 자체는 `app/schemas.py`의 `AtomicOut`/`AtomicDecomposeOut`이다 — I1이 정한 대로
LLM 구조화 출력 스키마는 전부 schemas.py에 모아둔다. 여기서는 그 스키마를 쓰는 프롬프트와
후처리(토큰 예산 판정, 순서 부여)만 둔다.

실제 LLM 호출은 `agents/ingestion.py`가 `core/llm.py`를 통해 한다 — 계층 규칙상
LLM 호출은 agents/에서만 하고 core/는 순수 알고리즘만 둔다(core/llm.py 자체는 I7이 정한
유일한 예외 게이트웨이).

근거: (인지부하 — 한 화면 한 개념).
절차·금지사항 원문: .claude/skills/atomic-decomposition/SKILL.md
"""
from __future__ import annotations

import re

from app.core.chunking import CHARS_PER_TOKEN
from app.schemas import AtomicOut

MAX_ATOM_TOKENS = 300


SYSTEM_PROMPT = """당신은 학습 자료를 원자 단위 개념 문서로 재작성하는 도구입니다. 규칙:

1. 입력 청크가 여러 개념을 담고 있으면 개념별로 분리하세요.
2. 각 원자 문서는 title(개념명, 5~10단어)과 body_md(1~3문단, 자기완결적 설명)로 구성됩니다.
3. 사실·수치·정의는 원문 표현을 그대로 보존하세요. 문장 연결과 독립성만 개선합니다.
4. 하나의 원자 문서가 너무 길어지면(대략 300토큰 이상) 더 작은 개념으로 쪼개세요.
5. 원문에 없는 내용을 추론해서 채우지 마세요. 이 단계의 환각은 이후 모든 인용 검증을 무의미하게
   만듭니다 — 검색된 문서 자체가 오염되면 인용 검증이 그 오염을 잡아낼 수 없습니다.
6. 요약하지 마세요. 분해이지 압축이 아닙니다.
7. 각 원자 문서에 tag_candidates(핵심 키워드 0~5개)를 붙이세요.
8. **원문 언어를 그대로 쓰세요. 번역하지 마세요.** 원문이 영어면 title·body_md·tag_candidates도
   영어로 씁니다(이 지시문이 한국어여도). 번역하면 원문과 대조하는 인용 검증이 무너집니다.
9. 각 원자 문서에 function_tag를 하나 붙이세요 — 그 문서가 하는 일:
   definition(정의) | mechanism(작동 원리·과정 설명) | taxonomy(분류·종류) | contrast(비교·차이) |
   principle(원칙·규칙·정리) | procedure(절차·단계·사용법) | example(예제·사례) | fact(그 밖의 사실)
10. 학습 내용이 아닌 메타 정보는 원자 문서로 만들지 마세요: 강사·연락처·이메일·과목 코드·학교명,
   목차·"Today"·"Agenda"처럼 앞으로 다룰 주제를 나열만 하는 슬라이드, 저작권·출처 표기.
   청크 전체가 이런 내용뿐이면 atoms를 빈 배열로 반환하세요.
"""


_HANGUL = re.compile(r"[\uac00-\ud7a3]")


def build_user_prompt(chunk_text: str, heading_path: tuple[str, ...] = (), brief: str = "") -> str:
    context = " > ".join(heading_path) if heading_path else "(제목 없음)"
    # 한글이 한 글자도 없는 청크는 출력 언어를 명시한다 — 규칙 8(번역 금지)만으로는 순수 영어 강의 청크의
    # 약 4%가 한국어로 번역됐다(실측). 한영 혼용 청크는 원문 그대로 두라는 규칙 8에 맡긴다.
    language = "" if _HANGUL.search(chunk_text) else "\n출력 언어: English — title·body_md·tag_candidates를 영어로."
    return f"상위 제목 경로: {context}\n\n---\n{chunk_text}\n---\n{language}\n위 청크를 원자 문서로 분해하세요.{brief}"


def approx_tokens(text: str) -> int:
    return int(len(text) / CHARS_PER_TOKEN)


def exceeds_token_budget(atom: AtomicOut) -> bool:
    """육안 검수(품질 게이트)에서 우선 확인할 후보를 골라내는 용도."""
    return approx_tokens(atom.body_md) > MAX_ATOM_TOKENS


def assign_order(atoms: list[AtomicOut], start: int = 0) -> list[tuple[int, AtomicOut]]:
    """청크 안 순서를 매긴다. 여러 청크를 이어붙일 때 `start`로 오프셋을 준다."""
    return [(start + i, atom) for i, atom in enumerate(atoms)]
