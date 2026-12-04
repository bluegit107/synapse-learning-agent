"""언어 습득형 워크플로 — L1 표현·문형 추출(에이전트 프롬프트·스키마)과 L2 검증(결정적 도구). DB 없음.

개념형 자료의 학습 단위는 "개념과 관계"지만, 회화·어휘 교재의 학습 단위는 "써야 할 표현·문형과 그 예문"이다.
그래서 같은 업로드라도 라우터(core/workflows)가 이 워크플로를 고르면 그래프 노드 대신 단원별 표현 목록을 만든다.

L2는 L1을 믿지 않는다:
  - 표현(대상 언어)은 원문에 글자 그대로 있어야 한다 — 악센트·대소문자·구두점(¡¿…)만 접어서 비교.
    문형("¿Tiene un …? — Sí, tengo.")은 "…", "/", "—" 로 조각내어 조각의 대부분이(첫 조각 포함) 원문에 있어야 한다.
  - 한글이 섞인 표현, 낱글자 투성이(OCR 잡음·음성 표기)는 탈락. 뜻(gloss)이 비면 탈락.
  - 예문은 원문에 있을 때만 남긴다. 같은 표현은 하나로. 단원·전체 분량 상한.
  - 근거 원자문서는 모델이 고른 번호가 아니라 **표현이 실제로 나온 원자문서**로 다시 매긴다.
"""
from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, Field

from app.core.guard import DATA_RULE
from app.core.skeleton import LANG_NAMES, AtomItem

# --- L1: 에이전트(LLM) — 무엇이 학습할 표현인가, 뜻·용법 ----------------------------------------------------------

class ExpressionItemOut(BaseModel):
    text: str = Field(description="학습 대상 언어 표현·문형 그대로(원문 철자). 문형의 빈자리는 …")
    gloss: str = Field(description="학습자 언어로 뜻·쓰임(한 문장)")
    kind: Literal["expression", "pattern", "vocab"] = "expression"
    example: str | None = Field(default=None, description="원문에 있는 예문 그대로(없으면 null)")
    importance: Literal["core", "support"] = "core"
    evidence: list[int] = Field(default_factory=list, description="근거 원자문서 A번호")


class ExpressionUnitOut(BaseModel):
    title: str = Field(description="단원(학습 장면) 이름 — 학습자 언어")
    items: list[ExpressionItemOut]


class ExpressionsOut(BaseModel):
    summary: str = Field(description="이 자료가 가르치는 것 한 문장 — 학습자 언어")
    units: list[ExpressionUnitOut]


SYSTEM_PROMPT = """당신은 외국어 학습 자료(회화·어휘 교재) 한 편을 읽고 "학습자가 익혀서 써야 할 표현과 문형"을 단원별로 고르는 도구입니다.

규칙
1. 개념이나 문법 용어가 아니라 **실제로 말하고 쓸 표현**을 고릅니다: 인사·요청·질문과 대답 같은 표현(expression),
   빈자리를 바꿔 쓰는 문형(pattern, 빈자리는 …), 꼭 외울 단어 묶음(vocab).
2. text는 원문 철자 그대로 학습 대상 언어로 씁니다(번역·음성 표기 금지). 원문에 없는 표현을 만들지 않습니다.
3. gloss는 학습자 언어로 뜻과 쓰임을 한 문장으로. example은 원문에 있는 예문만 그대로(없으면 null).
4. 발음 기호·음성 표기·쪽 머리글·연습 지시문("Repeat", "Exercise")·영어 대역 문장은 표현이 아닙니다.
5. 단원은 학습 장면 순서대로(예: 인사 → 소개 → 교실 표현), 단원마다 핵심 표현을 먼저. importance는 꼭 익힐 것 core, 나머지 support.
6. evidence에는 그 표현이 나온 원자문서 A번호를 씁니다.
"""


def expression_budget(n_atoms: int) -> int:
    """표현 수 상한 — 개념 골격과 같은 이유(어휘는 글 길이보다 천천히 는다, √)로 3.5·√원자(5~60)."""
    return max(5, min(60, round(3.5 * math.sqrt(max(n_atoms, 1)))))


def _snip(text: str, n: int) -> str:
    s = re.sub(r"\s+", " ", text).strip()
    return s if len(s) <= n else s[:n].rstrip() + "…"


def build_user_prompt(filename: str, atoms: list[AtomItem], *, target_lang: str | None, learner_lang: str = "ko",
                      max_chars: int = 60_000) -> str:
    target = LANG_NAMES.get(target_lang or "", "원문 언어")
    learner = LANG_NAMES.get(learner_lang, "한국어")
    head = f"자료: {filename}\n학습 대상 언어: {target} · 학습자 언어: {learner}\n\n## 원자문서 목록\n"
    tail = (f"\n\n분량 기준: 원자문서 {len(atoms)}개 → 표현·문형 {expression_budget(len(atoms))}개 이하, 단원 3~8개.\n"
            f"text·example은 {target} 원문 그대로, summary·title·gloss는 {learner}로. 위 자료의 표현 목록을 JSON으로 만드세요.")
    for n in (500, 350, 250, 160, 100, 0):   # 언어 자료는 표현이 본문에 있어 개념 골격보다 본문을 길게 보여 준다
        body = "\n".join(f"[A{a.idx}]" + (f" p.{a.page}" if a.page else "") + f" {a.title}" + (f" — {_snip(a.body, n)}" if n else "")
                         for a in atoms)
        if len(head) + len(body) + len(tail) <= max_chars or n == 0:
            return head + body + tail
    return head + tail


# --- L2: 도구(코드) — 원문 대조 검증 -----------------------------------------------------------------------------

_HANGUL = re.compile(r"[가-힣]")
_SEP = re.compile(r"\s*(?:…|\.\.\.|/|—|–|=|\|)\s*")
_NONWORD = re.compile(r"[^\w\s]")


def fold(text: str) -> str:
    """대소문자·악센트·구두점(¡¿?!.,;:"'…)을 접고 공백 하나로. 한글은 NFC로 되돌린다(NFKD가 한글을 자모로 쪼갬)."""
    s = unicodedata.normalize("NFKD", text)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = unicodedata.normalize("NFC", s).lower()
    s = _NONWORD.sub(" ", s)
    return " " + " ".join(s.split()) + " "


def fragments(text: str) -> list[str]:
    """문형을 원문 대조 조각으로: "…", "/", "—" 기준으로 자르고, 접은 뒤 글자가 있는 조각만."""
    out = []
    for part in _SEP.split(text):
        f = fold(part).strip()
        if f and any(ch.isalpha() for ch in f):
            out.append(f)
    return out


def is_noise(text: str) -> bool:
    """한글 섞임·낱글자 투성이(OCR·음성 표기)·너무 짧음."""
    if _HANGUL.search(text):
        return True
    words = fold(text).split()
    if not words:
        return True
    singles = sum(1 for w in words if len(w) == 1 and w not in {"a", "y", "o", "e", "u"})
    return singles / len(words) > 0.3 or len("".join(words)) < 3


_LEAKED_FIELD = re.compile(r"[,;]?\s*['\"]?(?:example|importance|kind|evidence|text|gloss)['\"]?\s*[:=]", re.IGNORECASE)


def clean_gloss(gloss: str) -> str:
    """작은 모델이 구조화 출력에서 다른 필드를 뜻 문자열 안에 흘린다(실측: "…지내?', example: null, importance:") —
    필드 이름이 나오는 곳부터 잘라 낸다. 남는 게 없으면 빈 문자열(→ '뜻 없음'으로 탈락)."""
    m = _LEAKED_FIELD.search(gloss)
    return (gloss[: m.start()] if m else gloss).strip().rstrip(",;").strip()


@dataclass
class VerifiedItem:
    text: str
    gloss: str
    kind: str
    importance: str
    example: str | None
    unit: int
    evidence: list[int]            # 실제로 나온 원자문서 idx(모델 번호 우선, 없으면 찾은 곳)
    pages: list[int] = field(default_factory=list)


@dataclass
class VerifiedExpressions:
    summary: str
    units: list[str]
    items: list[VerifiedItem]
    dropped: list[tuple[str, str]]   # (표현, 이유)


def _found_in(frags: list[str], atoms_folded: list[str]) -> tuple[list[int], float]:
    """조각마다 나온 원자문서. 반환: (첫 조각이 나온 원자문서들, 조각 적중률)."""
    if not frags:
        return [], 0.0
    hits = [[i for i, a in enumerate(atoms_folded) if f" {frag} " in a] for frag in frags]
    rate = sum(1 for h in hits if h) / len(frags)
    return hits[0], rate


def verify(out: ExpressionsOut, atoms: list[AtomItem], *, max_units: int = 8, max_per_unit: int | None = None,
           min_fragment_rate: float = 0.6) -> VerifiedExpressions:
    atoms_folded = [fold(a.title + " " + a.body) for a in atoms]
    budget = expression_budget(len(atoms))
    # 단원당 상한 = 전체 예산의 40%(최소 12). 고정 12였을 때 모델이 단원을 4개만 만들면 전체 예산(44)이 남았는데도
    # 실제 표현("¿Dónde está el baño?")이 단원 상한에 잘렸다(시제품 2026-10-12: 분량 상한 탈락 12개). 한 단원 쏠림만 막는다.
    if max_per_unit is None:
        max_per_unit = max(12, math.ceil(budget * 0.4))
    items: list[VerifiedItem] = []
    dropped: list[tuple[str, str]] = []
    seen: set[str] = set()
    units: list[str] = []
    for unit in out.units:
        if len(units) >= max_units:
            dropped += [(it.text, "단원 상한") for it in unit.items]
            continue
        kept_here = 0
        ui = len(units)
        units.append(unit.title.strip() or f"단원 {ui + 1}")
        # core 먼저 — 상한에 걸릴 때 support부터 덜어낸다
        for it in sorted(unit.items, key=lambda x: x.importance != "core"):
            it = it.model_copy(update={"gloss": clean_gloss(it.gloss)})
            key = fold(it.text).strip()
            if is_noise(it.text):
                dropped.append((it.text, "잡음·한글 섞임"))
            elif key in seen:
                dropped.append((it.text, "중복"))
            elif not it.gloss.strip():
                dropped.append((it.text, "뜻 없음"))
            else:
                first, rate = _found_in(fragments(it.text), atoms_folded)
                if not first or rate < min_fragment_rate:
                    dropped.append((it.text, "원문에 없음"))
                elif kept_here >= max_per_unit or len(items) >= budget:
                    dropped.append((it.text, "분량 상한"))
                else:
                    claimed = [i for i in it.evidence if i in first]
                    ev = claimed or first[:3]
                    example = it.example if it.example and _found_in(fragments(it.example), atoms_folded)[1] >= 0.8 else None
                    items.append(VerifiedItem(it.text.strip(), it.gloss.strip(), it.kind, it.importance, example, ui, ev,
                                              sorted({atoms[i].page for i in ev if atoms[i].page})))
                    seen.add(key)
                    kept_here += 1
    # 표현이 하나도 안 남은 단원은 뺀다(번호를 다시 매긴다)
    used = sorted({it.unit for it in items})
    remap = {u: n for n, u in enumerate(used)}
    for it in items:
        it.unit = remap[it.unit]
    return VerifiedExpressions(out.summary.strip(), [units[u] for u in used], items, dropped)

# 믿을 수 없는 글 속 지시는 데이터(core/guard, 12-04)
SYSTEM_PROMPT = SYSTEM_PROMPT + DATA_RULE
