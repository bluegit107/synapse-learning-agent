"""개념 검수 — 사람이 골격 개념을 고치는 규칙. 골격 JSON(topics·relations)만 다루는 순수 함수, DB·LLM 없음.

골격 개념 dict에 붙는 필드: cid(안 바뀌는 번호) · origin(auto|user) · orig(처음 고치기 전 값) · removed · confirmed ·
user_definition(사용자가 쓴 설명). 입력을 고치지 않고 새 객체를 돌려준다(JSONB는 새 객체로 넣어야 저장된다).

채택률 = 자동 개념(origin=auto) 중 빼지도·이름을 고치지도·설명을 고치지도·옮기지도 않은 것 / 자동 개념 전체.
"확인함"은 바꾼 것이 아니다(그대로 둔 것에 들어간다) — 사람이 실제로 봤다는 표시만 남긴다.
"""
from __future__ import annotations

import copy
import re
import secrets
from dataclasses import dataclass

from app.core.normalize import norm_key

ACTIONS = ("rename", "define", "remove", "restore", "move", "confirm", "unconfirm")
MAX_NAME = 200
MAX_DEFINITION = 1000


class ReviewError(ValueError):
    """code: not_found | conflict | invalid — API가 404·409·422로 바꾼다."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def new_cid() -> str:
    return secrets.token_hex(4)


def ensure_ids(topics: list[dict]) -> list[dict]:
    """개념마다 cid를 붙인 새 topics. 이미 있으면 그대로(이름을 고쳐도 번호가 같다)."""
    out = copy.deepcopy(topics)
    seen: set[str] = set()
    for t in out:
        for c in t.get("concepts", []):
            if not c.get("cid") or c["cid"] in seen:
                c["cid"] = new_cid()
            seen.add(c["cid"])
    return out


def find(topics: list[dict], cid: str) -> tuple[int, int, dict]:
    for ti, t in enumerate(topics):
        for ci, c in enumerate(t.get("concepts", [])):
            if c.get("cid") == cid:
                return ti, ci, c
    raise ReviewError("not_found", "concept not found")


def _remember(c: dict, ti: int) -> None:
    """처음 고칠 때 원래 값을 남긴다 — 채택률은 이것과 지금 값을 비교한다."""
    if "orig" not in c:
        c["orig"] = {"name": c["name"], "definition": c.get("user_definition"), "topic": ti}


def shown_definition(c: dict) -> str | None:
    """지도에 보이는 설명 중 골격이 가진 것 — 사용자 설명 > 인용 검증을 통과한 모델 정의. 없으면 None(원자문서 문장으로 대체)."""
    if c.get("user_definition"):
        return c["user_definition"]
    return c.get("definition") if c.get("definition_ok") else None


def _key_taken(topics: list[dict], name: str, except_cid: str | None) -> bool:
    key = norm_key(name)
    return any(norm_key(c["name"]) == key for t in topics for c in t.get("concepts", []) if c.get("cid") != except_cid)


def _clean_name(name: str | None) -> str:
    name = (name or "").strip()
    if not name or len(name) > MAX_NAME:
        raise ReviewError("invalid", "name must be 1..200 characters")
    return name


def edit(topics: list[dict], relations: list[dict], cid: str, action: str, *, name: str | None = None,
         definition: str | None = None, topic: int | None = None) -> tuple[list[dict], list[dict], dict, dict]:
    """한 개념을 고친다. 반환: (새 topics, 새 relations, 전, 후) — 전·후는 감사 기록에 그대로 남는다."""
    if action not in ACTIONS:
        raise ReviewError("invalid", f"unknown action: {action}")
    topics, relations = ensure_ids(topics), copy.deepcopy(relations)
    ti, ci, c = find(topics, cid)
    if action == "rename":
        new = _clean_name(name)
        if new == c["name"]:
            raise ReviewError("invalid", "same name")
        if _key_taken(topics, new, cid):
            raise ReviewError("conflict", "another concept already has this name")
        _remember(c, ti)
        old = c["name"]
        for r in relations:   # 골격 관계는 이름으로 잇는다 — 같이 바꾼다
            if r.get("source") == old:
                r["source"] = new
            if r.get("target") == old:
                r["target"] = new
        aliases = [a for a in c.get("aliases", []) if norm_key(a) != norm_key(new)]
        if norm_key(old) != norm_key(new) and all(norm_key(a) != norm_key(old) for a in aliases):
            aliases.append(old)   # 옛 이름으로도 근거 원자문서를 찾게
        c["name"], c["aliases"] = new, aliases
        return topics, relations, {"name": old}, {"name": new}
    if action == "define":
        text = (definition or "").strip()
        if len(text) > MAX_DEFINITION:
            raise ReviewError("invalid", "definition too long")
        before = {"definition": shown_definition(c)}
        _remember(c, ti)
        if text:
            c["user_definition"] = text
        else:
            c.pop("user_definition", None)   # 비우면 모델 정의·원자문서 설명으로 돌아간다
        return topics, relations, before, {"definition": shown_definition(c)}
    if action in ("remove", "restore"):
        want = action == "remove"
        if bool(c.get("removed")) == want:
            raise ReviewError("invalid", "already " + ("removed" if want else "present"))
        _remember(c, ti)
        c["removed"] = want
        return topics, relations, {"removed": not want}, {"removed": want}
    if action == "move":
        if topic is None or not 0 <= topic < len(topics) or topic == ti:
            raise ReviewError("invalid", "bad topic")
        _remember(c, ti)
        topics[ti]["concepts"].pop(ci)
        topics[topic]["concepts"].append(c)
        return topics, relations, {"topic": ti}, {"topic": topic}
    want = action == "confirm"
    c["confirmed"] = want
    return topics, relations, {"confirmed": not want}, {"confirmed": want}


def add(topics: list[dict], *, name: str, definition: str | None, topic: int,
        evidence_atomic_ids: list[str]) -> tuple[list[dict], str, dict]:
    """사용자가 개념을 더한다. 근거 원자문서가 없으면 거절 — 문서에 없는 이름은 노드가 되지 않는다(S2와 같은 원칙)."""
    topics = ensure_ids(topics)
    name = _clean_name(name)
    if not 0 <= topic < len(topics):
        raise ReviewError("invalid", "bad topic")
    if _key_taken(topics, name, None):
        raise ReviewError("conflict", "another concept already has this name")
    if not evidence_atomic_ids:
        raise ReviewError("invalid", "name not found in this document")
    text = (definition or "").strip()
    if len(text) > MAX_DEFINITION:
        raise ReviewError("invalid", "definition too long")
    cid = new_cid()
    c = {"cid": cid, "name": name, "aliases": [], "kind": "concept", "importance": "core", "definition": "",
         "definition_ok": False, "evidence_atomic_ids": evidence_atomic_ids, "entity_id": None, "origin": "user"}
    if text:
        c["user_definition"] = text
    topics[topic]["concepts"].append(c)
    return topics, cid, {"name": name, "topic": topic, "definition": text or None}


def changes(c: dict, ti: int) -> list[str]:
    """이 개념에 사람이 바꾼 것 — added | removed | renamed | edited | moved. 비어 있으면 그대로 둔 것."""
    if c.get("origin") == "user":
        return ["added", *(["removed"] if c.get("removed") else [])]
    if c.get("removed"):
        return ["removed"]
    o = c.get("orig")
    if not o:
        return []
    out = []
    if o["name"] != c["name"]:
        out.append("renamed")
    if (o.get("definition") or None) != (c.get("user_definition") or None):
        out.append("edited")
    if o["topic"] != ti:
        out.append("moved")
    return out


@dataclass(frozen=True)
class Stats:
    total_auto: int      # 골격이 뽑은 개념 수(자동)
    kept: int            # 그대로 둔 자동 개념
    renamed: int
    edited: int
    moved: int
    removed: int         # 뺀 자동 개념
    added: int           # 사용자가 더한 개념(뺀 것 제외)
    confirmed: int       # "확인함"을 누른 개념(남아 있는 것)
    reviewed: int        # 사람이 본 자동 개념 = 확인함 + 바꾼 것

    @property
    def adoption(self) -> float | None:
        return None if self.total_auto == 0 else self.kept / self.total_auto

    def as_dict(self) -> dict:
        return {**self.__dict__, "adoption": self.adoption}


def stats(topics: list[dict]) -> Stats:
    n = {"total_auto": 0, "kept": 0, "renamed": 0, "edited": 0, "moved": 0, "removed": 0, "added": 0, "confirmed": 0, "reviewed": 0}
    for ti, t in enumerate(topics):
        for c in t.get("concepts", []):
            ch = changes(c, ti)
            if c.get("confirmed") and not c.get("removed"):
                n["confirmed"] += 1
            if "added" in ch:
                n["added"] += "removed" not in ch
                continue
            n["total_auto"] += 1
            if not ch:
                n["kept"] += 1
            for k in ch:
                n[k] += 1
            n["reviewed"] += bool(ch) or bool(c.get("confirmed"))
    return Stats(**n)


# ---------------------------------------------------------------------------------------------
# 개념 추가 후보(사용자 피드백 2026-10-14) — 골격이 보수적으로 고른 개념 밖에서, 이미 저장된 정보(승격 게이트 후보 집계)로
# "더할 만한 개념"을 순서대로 추천한다. LLM·임베딩 없음. 추가는 사람이 누를 때만(HITL) — 기존 add 경로를 그대로 쓴다.
# ---------------------------------------------------------------------------------------------
SUGGEST_MIN_ATOMS = 2          # 원자문서 하나에만 나온 말은 추천하지 않는다(지엽 — PROBLEM_DEFINITION)
SUGGEST_LIMIT = 15
_PAREN = re.compile(r"\s*\(([^)]*)\)\s*")


@dataclass(frozen=True)
class CandidateIn:
    """문서 하나로 좁힌 승격 게이트 후보. atoms = 이 문서 원자문서 번호(order 순)."""
    display: str
    atoms: tuple[int, ...]
    in_heading: bool


@dataclass(frozen=True)
class Suggestion:
    name: str
    score: float
    atom_count: int
    in_heading: bool
    definition_atoms: int
    topic: int
    evidence: tuple[int, ...]       # 근거 원자문서 번호(정의 문장 먼저)
    reason: str


def name_variants(name: str) -> set[str]:
    """한 이름이 가리키는 정규화 키들 — "Process Control Block (PCB)" → {전체, 'process control block', 'pcb'},
    "fork()" → 'fork', 복수형 s 제거. 이미 있는 개념과 같은 것을 후보에서 빼는 데 쓴다."""
    keys = {norm_key(name)}
    inner = _PAREN.findall(name)
    outer = _PAREN.sub(" ", name).strip()
    for s in [outer, *inner]:
        if s:
            k = norm_key(s)
            keys.add(k)
            if k.endswith("s") and len(k) > 3:
                keys.add(k[:-1])
    return {k for k in keys if k}


def _general_words() -> frozenset[str]:
    from app.core.candidates import _GENERAL
    return _GENERAL


def _singular(w: str) -> str:
    return w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w


def suggest(candidates: list[CandidateIn], topics: list[dict], atom_topic: dict[int, int], definition_atoms: set[int],
            *, limit: int = SUGGEST_LIMIT) -> list[Suggestion]:
    """추가 후보 순위. 점수 = 원자문서 수 + 제목에 나옴 4 + 정의 문장 원자문서 2씩(최대 3개).
    빼는 것: 이미 있는 개념(뺀 개념 포함 — 사람이 일부러 뺐다)과 이름·약어·괄호·복수 변형이 같은 것, 일반어·문장 조각·기호·코드
    (승격 게이트와 같은 거름 규칙), 원자문서 하나에만 나온 말."""
    from app.core.candidates import _acceptable_term  # 같은 거름 규칙을 쓴다(순환 import 방지로 함수 안에서)

    taken: set[str] = set()
    words_in_names: set[str] = set()     # 이미 있는 개념 이름 속 단어 — "CPU"는 "CPU Scheduling"의 일부라 따로 추천할 가치가 낮다
    for t in topics:
        for c in t.get("concepts", []):
            for n in [c.get("name", ""), *(c.get("aliases") or []), (c.get("orig") or {}).get("name") or ""]:
                if n:
                    taken |= name_variants(n)
                    words_in_names |= {_singular(w) for w in re.findall(r"[a-z0-9]+", n.lower())}
    out: list[Suggestion] = []
    seen: set[str] = set()
    for cand in candidates:
        keys = name_variants(cand.display)
        if keys & taken or keys & seen or not _acceptable_term(cand.display):
            continue
        atoms = tuple(sorted(set(cand.atoms)))
        if len(atoms) < SUGGEST_MIN_ATOMS:
            continue
        defs = [a for a in atoms if a in definition_atoms]
        score = len(atoms) + (4 if cand.in_heading else 0) + 2 * min(3, len(defs))
        words = re.findall(r"[a-z0-9]+", cand.display.lower())
        single = len(cand.display.split()) == 1
        if single and not cand.display.isupper():
            score *= 0.4       # 소문자 한 단어("file", "open", "mechanism")는 일반어일 가능성이 크다 — 빼지 않고 뒤로
        if words and all(_singular(w) in words_in_names for w in words):
            score *= 0.5       # 이미 있는 개념 이름의 일부("CPU", "queues")
        if not single and words[0] in _general_words():
            score *= 0.4       # "amount of time" — 일반어로 시작하는 구
        votes: dict[int, int] = {}
        for a in atoms:
            if a in atom_topic:
                votes[atom_topic[a]] = votes.get(atom_topic[a], 0) + 1
        topic = max(votes, key=lambda k: (votes[k], -k)) if votes else 0
        parts = [f"원자문서 {len(atoms)}개에 등장"]
        if not single:
            parts.append("여러 단어 용어")
        if cand.in_heading:
            parts.insert(0, "제목에 나옴")
        if defs:
            parts.append(f"정의 문장 {len(defs)}곳")
        out.append(Suggestion(cand.display, float(score), len(atoms), cand.in_heading, len(defs), topic,
                              tuple(defs + [a for a in atoms if a not in defs]), " · ".join(parts)))
        seen |= keys
    out.sort(key=lambda s: (-s.score, s.name.lower()))
    return out[:limit]
