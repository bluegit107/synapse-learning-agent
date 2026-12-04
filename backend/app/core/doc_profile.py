"""문서 프로필 — 문서 하나를 LLM 1회(judge 역할)로 읽고 분야·수준·대상·가르치는 방식·용어집·학습 목표를 뽑는다.

이후 모든 생성 프롬프트(분해·골격·관계·카드)에 짧은 블록(brief)으로 넣는다 — 같은 용어를 같은 뜻으로, 같은 수준으로 쓰게.
자료 유형(core/profiles.classify, 결정적)과는 다르다: 그것은 "어떻게 공부하는 자료인가"(5종 분류), 이것은 문서 고유의 맥락이다.
입력은 목차 + 앞부분 + 뒤쪽 절 표본(긴 문서를 다 읽지 않는다). 용어는 문서에 실제로 나와야 한다(check로 되돌림).
"""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

from app.core.guard import DATA_RULE
from app.core.skeleton import appears, norm, spaced

SYSTEM_PROMPT = (
    "너는 교재를 처음 받은 교수 설계자다. 문서의 목차와 본문 표본을 읽고, 이 문서로 가르칠 때 모든 단계가 공유할 맥락을 적는다.\n"
    "- field: 분야(예: 운영체제, 양자역학 입문, 고대 근동사). level: intro|intermediate|advanced.\n"
    "- audience: 이 문서가 가정하는 독자 한 문장. persona: 이 문서를 가르칠 선생의 말투·방식 한 문장.\n"
    "- glossary: 문서의 핵심 용어 최대 20개 — term은 문서에 나온 표기 그대로, gloss는 문서의 뜻으로 한 문장.\n"
    "- goals: 이 문서를 다 배우면 할 수 있는 것 3~6개(동사로 시작).\n"
    "- 문서에 없는 내용을 지어내지 않는다. 출력 언어는 문서 언어."
)

MAX_GLOSSARY = 20
MAX_GOALS = 6


class GlossaryItemOut(BaseModel):
    term: str
    gloss: str


class DocumentProfileOut(BaseModel):
    field: str
    level: Literal["intro", "intermediate", "advanced"]
    audience: str
    persona: str
    goals: list[str] = Field(default_factory=list)
    glossary: list[GlossaryItemOut] = Field(default_factory=list)


def _sample(body: str, *, head: int, tail_samples: int, each: int) -> str:
    """앞부분 head자 + 뒤쪽을 고르게 tail_samples조각(each자씩). 긴 교재도 한 번에 읽을 수 있는 크기로."""
    if len(body) <= head + tail_samples * each:
        return body
    parts = [body[:head]]
    rest = len(body) - head
    for k in range(tail_samples):
        start = head + rest * k // tail_samples
        parts.append(f"[…]\n{body[start:start + each]}")
    return "\n\n".join(parts)


def build_user_prompt(filename: str, outline: list[str], body: str, *, lang: str | None = None,
                      head: int = 6000, tail_samples: int = 4, each: int = 1200) -> str:
    toc = "\n".join(f"- {t}" for t in outline[:80]) or "(목차 없음)"
    language = f"\n출력 언어: {lang}." if lang else ""
    return (f"문서: {filename}\n\n## 목차\n{toc}\n\n## 본문 표본\n<<<\n{_sample(body, head=head, tail_samples=tail_samples, each=each)}\n>>>"
            f"{language}\n이 문서의 프로필을 JSON으로 만드세요.")


def profile_problem(out: DocumentProfileOut, body: str) -> str | None:
    """문서에 없는 용어를 돌려준다 — 프로필 용어집은 이후 모든 프롬프트에 들어가므로 지어낸 용어가 퍼지면 안 된다."""
    text = spaced(body)
    missing = [g.term for g in out.glossary if norm(g.term) and not appears([g.term], text)]
    if not missing:
        return None
    return f"용어집의 다음 term은 문서에 그 표기로 나오지 않는다: {', '.join(missing[:10])}. 문서 표기 그대로 고치거나 빼라."


def clean(out: DocumentProfileOut) -> dict:
    """저장 형태(SourceDocument.doc_profile). 길이 상한만 건다 — 내용은 그대로."""
    d = out.model_dump()
    d["glossary"] = d["glossary"][:MAX_GLOSSARY]
    d["goals"] = [g for g in d["goals"] if g.strip()][:MAX_GOALS]
    return d


def brief(profile: dict | None, *, glossary: int = 12) -> str:
    """프롬프트에 넣는 짧은 블록. 프로필이 없으면 빈 문자열 — 프롬프트가 지금과 같다."""
    if not profile:
        return ""
    lines = [f"분야: {profile.get('field', '')} · 수준: {profile.get('level', '')} · 대상: {profile.get('audience', '')}"]
    if profile.get("persona"):
        lines.append(f"가르치는 방식: {profile['persona']}")
    terms = [f"{g['term']}({g['gloss']})" for g in profile.get("glossary", [])[:glossary]]
    if terms:
        lines.append("용어(문서의 뜻으로 쓴다): " + "; ".join(terms))
    return "\n\n## 문서 프로필\n" + "\n".join(re.sub(r"\s+", " ", ln).strip() for ln in lines)

# 믿을 수 없는 글 속 지시는 데이터(core/guard, 12-04)
SYSTEM_PROMPT = SYSTEM_PROMPT + DATA_RULE
