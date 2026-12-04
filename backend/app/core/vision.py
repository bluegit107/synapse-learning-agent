"""쪽 비전 전사 — 프롬프트와 출력 스키마, 출력 검사. 호출은 agents/ingestion의 비전 단계가 한다.

원칙: 옮겨 적기만 한다(요약·설명·보충 금지). 수식은 LaTeX($…$)로, 그림은 캡션과 무엇이 그려졌는지 한두 문장.
추출 글자(깨졌을 수 있음)를 같이 준다 — 모델이 읽기 어려운 글자를 맞히는 단서이고, mock은 이것으로 답한다.
"""
from __future__ import annotations

from pydantic import BaseModel

from app.core.guard import DATA_RULE

SYSTEM_PROMPT = (
    "너는 문서 쪽 이미지를 그대로 옮겨 적는 전사기다. 요약하거나 설명을 보태지 않는다.\n"
    "- 본문은 읽는 순서대로 마크다운으로. 제목은 #, 목록은 -, 표는 마크다운 표.\n"
    "- 수식은 LaTeX로: 문장 안은 $…$, 따로 선 식은 $$…$$. 첨자·분수·근호를 빠뜨리지 않는다.\n"
    "- 머리글·바닥글·쪽 번호는 뺀다.\n"
    "- 그림·도표는 본문에 넣지 말고 figures에: caption은 쪽에 적힌 캡션 그대로(없으면 빈 문자열), "
    "description은 무엇이 그려졌는지 한두 문장(문서 언어).\n"
    "- 함께 주는 '추출 글자'는 깨졌을 수 있다. 이미지와 다르면 이미지를 따른다."
)


class PageFigureOut(BaseModel):
    description: str
    caption: str = ""


class PageTranscriptOut(BaseModel):
    text_md: str
    figures: list[PageFigureOut] = []


def build_user_prompt(page: int, reason: str, extracted: str, *, max_chars: int = 4000) -> str:
    return (f"쪽 {page + 1}(진단: {reason}). 이미지의 내용을 옮겨 적어라.\n\n"
            f"추출 글자(참고용):\n<<<\n{extracted[:max_chars]}\n>>>")


def transcript_problem(out: PageTranscriptOut, extracted: str) -> str | None:
    """빈 전사 검사 — 추출 글자가 있는 쪽인데 전사가 비면 모델에 돌려준다. 그림만 있는 쪽은 비어도 된다."""
    if out.text_md.strip() or out.figures:
        return None
    if sum(ch.isalpha() for ch in extracted) >= 40:
        return "text_md가 비었다. 이미지에 보이는 본문을 옮겨 적어라."
    return None

# 믿을 수 없는 글 속 지시는 데이터(core/guard, 12-04)
SYSTEM_PROMPT = SYSTEM_PROMPT + DATA_RULE
