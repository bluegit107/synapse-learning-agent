"""개념의 쉬운 설명(지연 생성, alembic 0029) — 프롬프트·출력 검사. 순수 함수(LLM·DB 없음).

개념을 처음 열 때 bulk 모델이 화면 언어(기본 한국어)로 3~6문장을 쓴다:
- doc: 자료가 말하는 것 — [S#] 근거 번호 필수, 인용 검증은 agents/explain이 한다(원문이 영어면 근거 확인만).
- general: 자료 밖 비유·쉬운 예·배경 — 번호·숫자 금지, 최대 2문장(core.tools.clean_general 규칙).
원어 용어는 처음 나올 때 괄호로 함께 쓴다(시험·원문은 영어 용어라서).
"""
from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from app.core.concept_map import LANG_NAMES
from app.core.guard import DATA_RULE
from app.core.tools import clean_general
from app.schemas import ConceptExplainGen

MAX_SENTENCES = 6
MAX_OUTPUT_TOKENS = 1500    # 보통 300~700토큰 — 같은 말을 되풀이하는 폭주 출력을 막는다(2026-11-21 실측 4만 토큰)
MAX_GENERAL = 2
BODY_CHARS = 1200

SYSTEM_PROMPT = """당신은 대학 강의 자료의 개념 하나를 처음 배우는 학생에게 쉽게 풀어 주는 조교입니다. 규칙:

1. 3~6문장. 문장마다 kind를 먼저 정합니다.
   - doc: 아래 자료(S번호)가 실제로 말하는 내용. refs에 근거 S번호를 하나 이상. 자료에 없는 내용을 doc으로 쓰지 않습니다.
   - general: 자료 밖의 쉬운 비유·일상 예·배경 설명. refs는 비웁니다. 최대 2문장, 숫자·고유명사·연도를 단정하지 않습니다.
2. 첫 문장은 "이 개념이 무엇인지"를 한 문장으로(doc). 다음으로 왜 필요한지·어떻게 쓰이는지. general은 이해를 돕는 데만.
3. 쉬운 말로. 전문 용어는 처음 나올 때 원어를 괄호로 함께 씁니다(예: 음수 샘플링(negative sampling)).
4. 수식은 말로 풀어 씁니다. 자료의 표·인용·저자 이름·논문 제목은 옮기지 않습니다.
5. text에는 S번호·대괄호를 쓰지 않습니다(번호는 refs에만).
"""


@dataclass
class Evidence:
    atomic_id: UUID
    title: str
    body: str


def build_prompt(name: str, definition: str | None, evidence: list[Evidence], prereqs: list[str], *,
                 lang: str = "ko", brief: str = "") -> str:
    lines = [f"## 개념: {name}"]
    if definition:
        lines.append(f"자료 기준 정의(검증됨): {definition}")
    if prereqs:
        lines.append(f"먼저 배운 개념: {', '.join(prereqs)}")
    lines.append("\n## 자료")
    for i, e in enumerate(evidence, 1):
        lines.append(f"[S{i}] {e.title}\n{' '.join(e.body.split())[:BODY_CHARS]}")
    out_lang = LANG_NAMES.get(lang, lang)
    return "\n".join(lines) + f"\n\n출력 언어: {out_lang}.{brief}"


def problem(out: ConceptExplainGen, n_evidence: int) -> str | None:
    """모델에게 돌려줄 오류 문장 — 고쳐 쓰게 한다. 통과하면 None."""
    if not out.sentences:
        return "문장이 없다 — 3~6문장."
    if len(out.sentences) > MAX_SENTENCES:
        return f"문장이 {len(out.sentences)}개 — {MAX_SENTENCES}개 이하로."
    docs = [s for s in out.sentences if s.kind == "doc"]
    if not docs:
        return "doc 문장이 없다 — 자료가 말하는 것을 [S#]과 함께 적어도 한 문장."
    bad = [s.text[:30] for s in docs if not s.refs or any(not 1 <= r <= n_evidence for r in s.refs)]
    if bad:
        return f"doc 문장의 refs는 S1~S{n_evidence} 중 하나 이상이어야 한다 — 고칠 문장: {' / '.join(bad)}"
    if any(s.refs for s in out.sentences if s.kind == "general"):
        return "general 문장은 refs를 비운다(자료 밖 설명이다)."
    return None


def tidy(out: ConceptExplainGen) -> tuple[list[tuple[str, list[int]]], list[str], list[tuple[str, str]]]:
    """(doc 문장과 근거 번호, general 문장, 버린 것과 이유). general은 번호·숫자 금지·최대 MAX_GENERAL개."""
    docs = [(s.text.strip(), s.refs) for s in out.sentences if s.kind == "doc" and s.text.strip()]
    general, dropped = clean_general([s.text for s in out.sentences if s.kind == "general"], 0)
    keep = general[:MAX_GENERAL]
    dropped += [(g, "general_cap") for g in general[MAX_GENERAL:]]
    return docs, keep, dropped

# 믿을 수 없는 글 속 지시는 데이터(core/guard, 12-04)
SYSTEM_PROMPT = SYSTEM_PROMPT + DATA_RULE
