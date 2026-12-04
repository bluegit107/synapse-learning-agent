"""개념 지도 맵-리듀스(c) — 절마다 원문을 읽어 개념을 뽑고, 개념 목록만 보고 한 번에 묶는다.

예전 골격 S1은 문서 전체를 한 번에 보되 원자문서 앞부분(최대 220자)만 봤다 — 긴 문서일수록 정의가 잘려 개념이 얕았다.
여기서는:
  맵   절(약 5K 토큰)마다 원자문서 전문을 읽고 개념·정의·근거 원자문서를 낸다. **지금까지 뽑힌 개념 목록(K번호·이름·정의)**을
       함께 넣어, 같은 개념이면 새로 만들지 않고 same_as로 가리키게 한다(중복·이름 흔들림을 줄인다).
  리듀스 원문 없이 개념 목록만 보고(같은 개념 찾기에 치우치게) 남은 중복을 합치고, 3~7개 주제로 묶고, 핵심/보조를 정한다.
결과는 기존 골격 형식(SkeletonOut)이라 그 뒤(S2 근거 검증·정의 인용 검증·관계·반영·검수 탭)는 그대로다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel

from app.core.guard import DATA_RULE
from app.core.skeleton import (
    DEFAULT_PROFILE,
    LANG_NAMES,
    PROFILE_MODULES,
    AtomItem,
    concept_budget,
    norm,
)
from app.schemas import SkeletonConceptOut, SkeletonKind, SkeletonOut, SkeletonTopicOut

SECTION_CHARS = 11_000      # 맵 한 번에 읽는 원문 — ≈ 5K 토큰(CHARS_PER_TOKEN 2.2). 의 4~8K 토큰 아래쪽
KNOWN_LIMIT = 150           # 맵 프롬프트에 넣는 기존 개념 수 상한(뒤에 뽑힌 것부터 남긴다 — 가까운 절의 개념이 더 겹친다)
KNOWN_DEF_CHARS = 90

MAP_SYSTEM_PROMPT = """당신은 학습 자료의 한 절을 읽고 그 절이 가르치는 개념을 뽑는 도구입니다. 규칙:
1. 개념은 이 절이 정의·설명·유도하는 것입니다. 지나가며 쓰기만 하는 말·일반 학술어는 개념이 아닙니다.
2. name은 문서 표기 그대로(번역 금지), definition은 이 절의 문장에 근거한 한 문장(문서 언어). evidence는 그 개념이 나오는 원자문서 번호(A번호).
3. '이미 뽑힌 개념'에 같은 개념이 있으면 새 이름을 만들지 말고 same_as에 그 K번호를 쓰세요(표기·약어가 달라도 같은 것이면 같다).
4. importance: 이 절의 학습 목표에 해당하면 core, 보조 설명이면 support. kind는 개념 종류.
5. 절에 개념이 없으면 빈 목록을 냅니다."""

REDUCE_SYSTEM_PROMPT = """당신은 문서 전체에서 뽑힌 개념 목록(원문은 없음)을 정리하는 도구입니다. 규칙:
1. merges: 같은 개념을 가리키는 K번호들을 하나로 합칩니다(keep = 남길 것, drop = 합쳐 없앨 것). 다른 개념이면 합치지 않습니다.
2. topics: 가르치는 순서대로 3~7개 주제. 모든 K번호(합쳐 없앤 것 제외)는 정확히 한 주제에 들어갑니다. 저자 목차 제목이 맞으면 author_heading에.
3. support: 핵심이 아닌 보조 개념의 K번호. 핵심 개념 수는 '분량 기준'을 넘지 않게.
4. summary: 이 문서가 가르치는 것 한두 문장(문서 언어). background: 문서가 가정하고 가르치지 않는 배경 지식(노드가 아니다)."""


# --- 출력 스키마(필수 필드 먼저) --------------------------------------------------------------

class MappedConceptOut(BaseModel):
    name: str
    definition: str
    evidence: list[int]
    same_as: str = ""                      # 같은 기존 개념의 K번호(없으면 빈 문자열)
    aliases: list[str] = []
    kind: SkeletonKind = "concept"
    importance: Literal["core", "support"] = "core"


class SectionConceptsOut(BaseModel):
    concepts: list[MappedConceptOut] = []


class ReduceTopicOut(BaseModel):
    title: str
    concept_ids: list[str]
    author_heading: str | None = None


class ReduceMergeOut(BaseModel):
    keep: str
    drop: list[str]


class ConceptReduceOut(BaseModel):
    summary: str
    topics: list[ReduceTopicOut]
    merges: list[ReduceMergeOut] = []
    support: list[str] = []
    background: list[str] = []


# --- 절 나누기 ---------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Section:
    title: str
    atoms: tuple[int, ...]       # AtomItem.idx


def sections(atoms: list[AtomItem], section_of: list[str], *, max_chars: int | None = None) -> list[Section]:
    """문서 순서대로, 목차 절(section_of[i] = 원자문서 i의 절 제목)이 바뀌는 곳과 max_chars(기본 SECTION_CHARS)에서 끊는다.
    짧은 절은 다음 절과 이어 붙인다(호출 수를 줄인다) — 절 제목은 처음 것."""
    max_chars = max_chars or SECTION_CHARS
    out: list[Section] = []
    cur: list[int] = []
    size, title = 0, ""
    for a in atoms:
        n = len(a.title) + len(a.body) + 8
        new_title = section_of[a.idx] if a.idx < len(section_of) else ""
        if cur and (size + n > max_chars or (new_title != title and size >= max_chars // 3)):
            out.append(Section(title, tuple(cur)))
            cur, size = [], 0
        if not cur:
            title = new_title
        cur.append(a.idx)
        size += n
    if cur:
        out.append(Section(title, tuple(cur)))
    return out


# --- 맵 ---------------------------------------------------------------------------------------------

@dataclass
class Known:
    """맵이 쌓는 개념. kid = 'K번호'."""
    kid: str
    name: str
    definition: str
    kind: str
    importance: str
    aliases: list[str] = field(default_factory=list)
    evidence: list[int] = field(default_factory=list)
    section: str = ""


def build_map_prompt(filename: str, module_key: str | None, sec: Section, atoms: list[AtomItem], known: list[Known],
                     *, lang: str | None = None, brief: str = "") -> str:
    module = PROFILE_MODULES.get(module_key or "", PROFILE_MODULES[DEFAULT_PROFILE])   # 키 = skeleton.profile_module_key
    shown = known[-KNOWN_LIMIT:]
    known_lines = "\n".join(f"{k.kid} {k.name} — {k.definition[:KNOWN_DEF_CHARS]}" for k in shown) or "(아직 없음)"
    body = "\n\n".join(f"[A{atoms[i].idx}]" + (f" p.{atoms[i].page}" if atoms[i].page else "") + f" {atoms[i].title}\n{atoms[i].body}"
                       for i in sec.atoms)
    name = LANG_NAMES.get(lang or "")
    line = f"\n출력 언어: {name} — name·definition을 {name}로(번역 금지)." if name and lang != "ko" else ""
    return (f"문서: {filename}\n{module}\n\n## 이미 뽑힌 개념\n{known_lines}\n\n## 이 절: {sec.title or '(제목 없음)'}\n{body}\n"
            f"{line}\n이 절의 개념을 JSON으로 내세요.{brief}")


def map_problem(out: SectionConceptsOut, sec: Section, known_ids: set[str]) -> str | None:
    """번호 검사 — 이 절 밖의 A번호·없는 K번호는 모델에 돌려준다. 근거가 하나도 없는 개념도."""
    allowed = set(sec.atoms)
    bad = []
    for c in out.concepts:
        wrong = [i for i in c.evidence if i not in allowed]
        if wrong or not c.evidence:
            bad.append(f"{c.name}: evidence {c.evidence or '[]'}")
        if c.same_as and c.same_as not in known_ids:
            bad.append(f"{c.name}: same_as {c.same_as}")
    if not bad:
        return None
    return (f"evidence는 이 절의 A번호({', '.join(f'A{i}' for i in sec.atoms[:3])}…) 중 하나 이상, same_as는 '이미 뽑힌 개념'의 K번호여야 한다. "
            f"고칠 것: {'; '.join(bad[:10])}")


def absorb(known: list[Known], out: SectionConceptsOut, sec: Section) -> None:
    """맵 결과를 개념 목록에 합친다. same_as(또는 같은 이름)는 기존 개념에 근거·별칭을 더하고, 나머지는 새 K번호."""
    by_id = {k.kid: k for k in known}
    by_norm = {norm(n): k for k in known for n in [k.name, *k.aliases]}
    for c in out.concepts:
        target = by_id.get(c.same_as) or by_norm.get(norm(c.name))
        if target is not None:
            target.evidence = list(dict.fromkeys([*target.evidence, *c.evidence]))
            target.aliases = list(dict.fromkeys(a for a in [*target.aliases, *c.aliases, c.name] if norm(a) != norm(target.name)))
            if c.importance == "core":
                target.importance = "core"
            continue
        k = Known(f"K{len(known)}", c.name.strip(), c.definition.strip(), c.kind, c.importance,
                  [a for a in c.aliases if norm(a) != norm(c.name)], list(dict.fromkeys(c.evidence)), sec.title)
        known.append(k)
        by_id[k.kid] = k
        for n in [k.name, *k.aliases]:
            by_norm[norm(n)] = k


# --- 리듀스 -----------------------------------------------------------------------------------------

def build_reduce_prompt(filename: str, outline: list[str], known: list[Known], n_atoms: int, *, lang: str | None = None,
                        brief: str = "") -> str:
    lo, hi = concept_budget(n_atoms)
    toc = "\n".join(f"- {t}" for t in outline[:60]) or "(저자 목차 없음)"
    lines = "\n".join(f"{k.kid} {k.name}" + (f" = {', '.join(k.aliases[:3])}" if k.aliases else "")
                      + f" — {k.definition[:120]} 〔절: {k.section or '-'} · 원자문서 {len(k.evidence)}개 · {k.importance}〕"
                      for k in known)
    name = LANG_NAMES.get(lang or "")
    line = f"\n출력 언어: {name} — summary·title을 {name}로." if name and lang != "ko" else ""
    return (f"문서: {filename}\n\n## 저자 목차\n{toc}\n\n## 뽑힌 개념(문서 순서)\n{lines}\n{line}\n"
            f"분량 기준: 원자문서 {n_atoms}개 → 핵심 개념 {lo}~{hi}개(넘지 않음).\n위 개념들을 JSON으로 정리하세요.{brief}")


def reduce_problem(out: ConceptReduceOut, known: list[Known]) -> str | None:
    ids = {k.kid for k in known}
    dropped = {d for m in out.merges for d in m.drop}
    placed = [i for t in out.topics for i in t.concept_ids]
    unknown = sorted({i for i in [*placed, *dropped, *(m.keep for m in out.merges), *out.support] if i not in ids})
    if unknown:
        return f"목록에 없는 K번호: {', '.join(unknown[:10])}. 목록의 번호만 쓰세요."
    if not out.topics:
        return "topics가 비었다. 3~7개 주제로 묶어라."
    return None


def assemble(red: ConceptReduceOut, known: list[Known]) -> SkeletonOut:
    """리듀스 결과 + 맵 개념 → SkeletonOut. 합친 개념의 근거·별칭은 남는 쪽으로, 주제에 빠진 개념은 문서 순서상 바로 앞 개념의 주제로."""
    by_id = {k.kid: k for k in known}
    gone: dict[str, str] = {}
    for m in red.merges:
        keep = by_id.get(m.keep)
        if keep is None:
            continue
        for d in m.drop:
            if d in by_id and d != m.keep and d not in gone:
                lost = by_id[d]
                keep.evidence = list(dict.fromkeys([*keep.evidence, *lost.evidence]))
                keep.aliases = list(dict.fromkeys(a for a in [*keep.aliases, lost.name, *lost.aliases] if norm(a) != norm(keep.name)))
                gone[d] = m.keep
    support = set(red.support)
    topic_of: dict[str, int] = {}
    for ti, t in enumerate(red.topics):
        for kid in t.concept_ids:
            kid = gone.get(kid, kid)
            if kid in by_id and kid not in topic_of:
                topic_of[kid] = ti
    last = 0
    for k in known:                       # 빠진 개념 — 문서 순서상 앞 개념의 주제로(맨 앞이면 첫 주제)
        if k.kid in gone:
            continue
        last = topic_of.setdefault(k.kid, last)
    topics = [SkeletonTopicOut(title=t.title, author_heading=t.author_heading, concepts=[
        SkeletonConceptOut(name=k.name, definition=k.definition, aliases=k.aliases[:8], kind=k.kind,  # type: ignore[arg-type]
                           importance="support" if k.kid in support else k.importance,  # type: ignore[arg-type]
                           evidence=sorted(k.evidence))
        for k in known if topic_of.get(k.kid) == ti and k.kid not in gone])
        for ti, t in enumerate(red.topics)]
    return SkeletonOut(summary=red.summary, topics=[t for t in topics if t.concepts], background=red.background)


def estimate_tokens(body_chars: int, *, chars_per_token: float = 2.2) -> tuple[int, int]:
    """맵-리듀스 전체의 (입력, 출력) 토큰 어림 — 과금 전 추정용. 맵 한 번 = 절 원문 + 지시·기존 개념 목록(≈2,000),
    출력 ≈ 700. 리듀스 1회 ≈ 개념 목록(6,000) / 1,500."""
    n = max(1, -(-body_chars // SECTION_CHARS))
    return int(body_chars / chars_per_token) + n * 2000 + 6000, n * 700 + 1500

# 믿을 수 없는 글 속 지시는 데이터(core/guard, 12-04)
MAP_SYSTEM_PROMPT = MAP_SYSTEM_PROMPT + DATA_RULE
REDUCE_SYSTEM_PROMPT = REDUCE_SYSTEM_PROMPT + DATA_RULE
