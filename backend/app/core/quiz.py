"""스튜디오 퀴즈 생성 규칙 — 순수 함수(프롬프트·문항 고르기·검사). DB·LLM 호출은 agents/quizzes.

문항 원칙: 풀이(explanation)를 먼저 써서 정답을 확정하고, 오답은 정답을 흔한 오개념 하나 방향으로 비튼다.
'모르겠음'은 화면이 늘 붙인다(데이터에는 없다). 원자문서 하나 = 문항 하나(근거).
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from app.core.guard import DATA_RULE
from app.schemas import QuizGenOut

BATCH = 10                 # LLM 1회에 만드는 문항 수
MIN_BODY = 120             # 이보다 짧은 원자문서(제목·목차 조각)는 문제로 쓰지 않는다
BODY_CHARS = 1200
CHOICES = 4

QUIZ_SYSTEM_PROMPT = (
    "너는 대학 강의 조교다. 아래 원문 조각 [A1], [A2] … 마다 객관식 문제를 하나씩 만든다.\n"
    "- 각 문제는 explanation(정답 근거 풀이, 원문에 기대어 1~2문장)을 먼저 쓰고, 그다음 question, choices(정확히 4개), "
    "answer_index(0~3), rationales, hint, ref(근거 조각 번호, 예: A3)를 쓴다.\n"
    "- rationales: choices와 같은 순서로 4개. 정답은 왜 맞는지, 오답은 어떤 오개념이라 왜 틀린지를 원문에 기대어 한 문장씩.\n"
    "- hint: 풀기 전에 보여 줄 실마리 한 문장 — 무엇을 떠올리면 되는지만, 정답 보기의 낱말을 그대로 쓰지 않는다.\n"
    "- 수식은 LaTeX로 $…$(한 줄) 안에 쓴다(예: $R \\approx UV^T$). 원문에 없는 기호를 만들지 않는다.\n"
    "- 외우기보다 이해를 묻는다(왜·무엇이 다른가·어떤 경우에). 원문에 없는 내용은 묻지 않는다.\n"
    "- question·choices에 조각 번호([A1])나 '원문'·'조각'이라는 말을 쓰지 않는다 — 학생은 조각을 보지 못한다. "
    "그림·표를 가리키지 말고 내용을 문장으로 묻는다.\n"
    "- 강의 정보(학교·과목 코드·교수·출처 표기·일정)는 묻지 않는다. 조각이 표지·목차뿐이면 그 조각의 주제 개념을 묻는다.\n"
    "- 오답은 정답 문장을 흔한 오개념 하나 방향으로 비틀어 만든다. 보기 길이·자세함을 비슷하게 — 정답만 길면 안 된다.\n"
    "- '모두 맞다'·'정답 없음' 보기는 쓰지 않는다. 정답 위치는 고르게 섞는다.\n"
    "- 원문의 언어로 쓴다. 한국어면 시험 문제 문체로 맞춤법을 지킨다(예: '…은 무엇인가?', '…로 옳은 것은?'). 조각마다 정확히 한 문제."
)


@dataclass(frozen=True)
class Atom:
    id: UUID
    source_id: UUID
    title: str
    body: str
    page: int | None = None


def spread(atoms: Sequence[Atom], n: int, used: set[UUID] = frozenset(), near: set[UUID] = frozenset()) -> list[Atom]:
    """노트북 순서대로 놓인 원자문서에서 n개를 고르게. near(틀린 문항 주변)를 먼저, 이미 문제로 쓴 것은 뒤로."""
    pool = [a for a in atoms if len(a.body) >= MIN_BODY]
    picked = [a for a in pool if a.id in near and a.id not in used][:n]
    taken = {p.id for p in picked}
    fresh = [a for a in pool if a.id not in used and a.id not in taken]
    again = [a for a in pool if a.id in used and a.id not in taken]   # 새 조각이 모자랄 때만 다시
    k = n - len(picked)
    if k > 0:
        if len(fresh) >= k:
            step = len(fresh) / k
            picked += [fresh[int(i * step)] for i in range(k)]
        else:
            picked += fresh
            m = n - len(picked)
            if m > 0 and again:
                step = len(again) / m
                picked += [again[int(i * step)] for i in range(min(m, len(again)))]
    return picked[:n]


def build_prompt(atoms: Sequence[Atom], brief: str = "") -> str:
    blocks = [f"[A{i}] {a.title}\n{a.body[:BODY_CHARS]}" for i, a in enumerate(atoms, 1)]
    head = f"{brief}\n\n" if brief else ""
    return f"{head}## 원문 조각\n" + "\n\n".join(blocks) + f"\n\n문제 {len(atoms)}개를 JSON으로 쓰세요."


QUIZ_MIN_BODY = 120


def quizable(a: Atom) -> bool:
    """문제로 낼 만한 조각인가 — 첫 쪽(강의 표지: 학교·교수·제목)과 글이 너무 짧은 조각(제목 장·목차 한 줄)은 뺀다."""
    return a.page != 1 and len(a.body.strip()) >= QUIZ_MIN_BODY


def problem(out: QuizGenOut, n: int, slack: int = 0) -> str | None:
    """구조화 출력 검사 — 문제가 있으면 모델에게 돌려줄 말. slack = 빠져도 되는 조각 수(마지막 시도에서만 —
    12-02 실측: gemini-3-flash-preview가 두 번 다 조각 하나를 빠뜨려 10문항 묶음이 통째로 버려졌다)."""
    if not out.items:
        return "items가 비었다."
    refs = {f"A{i}" for i in range(1, n + 1)}
    got = [it.ref.strip().strip("[]") for it in out.items]
    if len(set(got)) != len(got):
        return "같은 조각(ref)에 문제가 둘이다 — 조각마다 하나씩."
    if len(out.items) < n - slack:   # 5문항을 부탁했는데 4문항이 왔다(2026-11-01 실측) — 빠진 조각을 짚어 다시 쓰게 한다
        return f"조각마다 하나씩 {n}문제여야 한다 — 빠진 조각: {', '.join(sorted(refs - set(got)))}."
    for i, it in enumerate(out.items, 1):
        cs = [c.strip() for c in it.choices]
        if len(cs) != CHOICES or any(not c for c in cs) or len(set(cs)) != CHOICES:
            return f"{i}번 문제: choices는 서로 다른 4개여야 한다."
        if not 0 <= it.answer_index < CHOICES:
            return f"{i}번 문제: answer_index는 0~3."
        if it.ref.strip().strip("[]") not in refs:
            return f"{i}번 문제: ref는 {', '.join(sorted(refs))} 중 하나."
        if not it.question.strip() or not it.explanation.strip():
            return f"{i}번 문제: question·explanation을 비우지 마라."
        if len(it.rationales) != CHOICES or any(not r.strip() for r in it.rationales):
            return f"{i}번 문제: rationales는 보기마다 하나씩 정확히 4개."
        if not it.hint.strip():
            return f"{i}번 문제: hint를 비우지 마라."
        if any(_LEAK.search(t) for t in (it.question, *cs)):   # 12-02 실측: gemini-3-flash가 10문항 중 4문항에 '[]'·'원문 []'을 썼다
            return f"{i}번 문제: question·choices에 조각 번호나 '원문'·'조각'을 쓰지 말고 내용으로 물어라."
        if cs[it.answer_index] and cs[it.answer_index] in it.hint:
            return f"{i}번 문제: hint에 정답 보기를 그대로 쓰지 마라."
    return None


_LEAK = re.compile(r"\[A\d+\]|원문|조각")
_FIX = ((re.compile(r"입습니까"), "입니까"), (re.compile(r"습니까\?\?"), "습니까?"))


def tidy_korean(text: str) -> str:
    """모델이 가끔 내는 어미 오타만 고친다(실측: '무엇입습니까?'). 뜻은 건드리지 않는다."""
    for pat, rep in _FIX:
        text = pat.sub(rep, text)
    return text

# 믿을 수 없는 글 속 지시는 데이터(core/guard, 12-04)
QUIZ_SYSTEM_PROMPT = QUIZ_SYSTEM_PROMPT + DATA_RULE
