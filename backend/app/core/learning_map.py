"""문서별 학습 지도 — 저자 목차 대신 "무엇을 먼저 배울까" 순서로 개념을 엮는다. 순수 함수, LLM 없음.

- 묶음: 이 문서의 노드군(metrics가 목차 안에서 나눈 community, 같은 제목이면 하나로). 다른 문서의 노드군에 속한
  개념은 이 문서에서 거의 다루지 않을 때(언급 ≤ 2, 정의 없음)만 "먼저 알아둘 개념"으로 맨 앞에 모은다 — 이 문서가
  기대는 선수 지식이다. 이 문서에서도 비중 있게 다루면 같은 원자문서에 가장 많이 함께 나온 이 문서 묶음에 넣는다.
- 순서: 묶음 안은 REQUIRES 위상 정렬(object가 먼저, core/relations), 막히면(사이클) 문서 첫 등장 순.
  묶음끼리는 묶음 사이 REQUIRES 다수결 + 첫 등장 순.
- PART_OF: 같은 묶음 안에서 부모 아래로 접는다.
- 핵심 설명: '정의' 원자문서 → 없으면 처음 언급한 원자문서의 첫 1~2문장. 원자문서 id·쪽을 같이 돌려 원문으로 이어 준다.
"""
from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from uuid import UUID

from app.core.normalize import tokens

PRIOR_GROUP = -1          # "먼저 알아둘 개념" 묶음 키
PRIOR_MAX_MENTIONS = 2    # 다른 문서 개념이 이 문서에서 이 이하로만 언급되면 선수 지식으로 본다
EXPLANATION_MAX_CHARS = 240


@dataclass(frozen=True)
class ConceptIn:
    id: UUID
    name: str
    community: int
    local: bool               # 이 문서의 노드군인가
    group_label: str
    pagerank: float
    first_order: int          # 이 문서에서 처음 언급한 원자문서의 order_in_source
    state: str | None = None


@dataclass(frozen=True)
class AtomIn:
    id: UUID
    title: str
    body_md: str
    order: int
    function_tag: str | None
    page: int | None          # 0-기준


@dataclass
class ConceptNode:
    concept: ConceptIn
    explanation: str | None = None
    explanation_atom: AtomIn | None = None
    requires: list[UUID] = field(default_factory=list)   # 이 문서 안 선수 개념
    children: list[ConceptNode] = field(default_factory=list)


@dataclass
class Group:
    key: int
    label: str
    concepts: list[ConceptNode]


_SENTENCE_END = re.compile(r"(?<=[.!?。])\s+|(?<=다\.)\s*")
_MD_NOISE = re.compile(r"^\s*(?:[-*+]\s+|#{1,6}\s+|\d+[.)]\s+)", re.MULTILINE)


def first_sentences(body_md: str, n: int = 2, max_chars: int = EXPLANATION_MAX_CHARS) -> str:
    text = " ".join(_MD_NOISE.sub("", body_md).split())
    parts = [p.strip() for p in _SENTENCE_END.split(text) if p and p.strip()]
    out = ""
    for p in parts[:n]:
        nxt = f"{out} {p}".strip()
        if out and len(nxt) > max_chars:
            break
        out = nxt
    if len(out) > max_chars:
        out = out[: max_chars - 1].rstrip() + "…"
    return out


def pick_explanation(concept: ConceptIn, atoms: Sequence[AtomIn]) -> AtomIn | None:
    """개념을 직접 설명하는 원자문서를 고른다: 제목에 이름(3) + 첫 문장에 이름(2) + '정의' 유형(1), 동점이면 먼저 나온 것.
    이름이 안 나오는 '정의'는 다른 개념의 정의일 수 있어 점수가 낮다(실측: threads → sem_wait 정의)."""
    if not atoms:
        return None
    name = set(tokens(concept.name))

    def score(a: AtomIn) -> int:
        has = (lambda text: bool(name) and name <= set(tokens(text)))
        return 3 * has(a.title) + 2 * has(first_sentences(a.body_md, n=1)) + (a.function_tag == "definition")

    return max(sorted(atoms, key=lambda a: a.order), key=score)


def toposort(ids: list[UUID], before: dict[UUID, set[UUID]], rank: dict[UUID, tuple]) -> list[UUID]:
    """before[x] = x보다 먼저 와야 하는 것들. 막히면 rank가 가장 작은 것부터 풀어 사이클을 끊는다."""
    remaining = set(ids)
    pending = {x: {b for b in before.get(x, ()) if b in remaining and b != x} for x in ids}
    out: list[UUID] = []
    while remaining:
        ready = [x for x in remaining if not pending[x]]
        nxt = min(ready or remaining, key=lambda x: rank[x])
        out.append(nxt)
        remaining.discard(nxt)
        for x in remaining:
            pending[x].discard(nxt)
    return out


def build(
    concepts: Sequence[ConceptIn],
    relations: Iterable[tuple[UUID, UUID, str]],
    mentions: dict[UUID, list[AtomIn]],
    prior_label: str,
) -> list[Group]:
    by_id = {c.id: c for c in concepts}
    requires: dict[UUID, set[UUID]] = defaultdict(set)   # subject → 선수(object)
    parent_of: dict[UUID, UUID] = {}
    for s, o, pred in relations:
        if s not in by_id or o not in by_id or s == o:
            continue
        if pred == "REQUIRES":
            requires[s].add(o)
        elif pred == "PART_OF":
            parent_of.setdefault(s, o)

    # 같은 제목의 노드군은 하나로(Leiden이 한 목차 안을 여러 조각으로 나눌 때가 있다)
    label_key: dict[str, int] = {}
    for c in sorted(concepts, key=lambda c: c.first_order):
        if c.local:
            label_key.setdefault(c.group_label, c.community)
    atom_concepts: dict[UUID, set[UUID]] = defaultdict(set)
    for cid, atoms in mentions.items():
        for a in atoms:
            atom_concepts[a.id].add(cid)

    def home(c: ConceptIn) -> int:
        if c.local:
            return label_key[c.group_label]
        atoms = mentions.get(c.id, [])
        if len(atoms) <= PRIOR_MAX_MENTIONS and not any(a.function_tag == "definition" for a in atoms):
            return PRIOR_GROUP
        votes: dict[int, int] = defaultdict(int)
        for a in atoms:
            for other in atom_concepts[a.id]:
                o = by_id.get(other)
                if o is not None and o.local:
                    votes[label_key[o.group_label]] += 1
        return max(votes, key=lambda k: (votes[k], -k)) if votes else PRIOR_GROUP

    keys = {c.id: home(c) for c in concepts}

    def gkey(c: ConceptIn) -> int:
        return keys[c.id]

    members: dict[int, list[UUID]] = defaultdict(list)
    labels: dict[int, str] = {PRIOR_GROUP: prior_label}
    for c in concepts:
        members[gkey(c)].append(c.id)
    for label, k in label_key.items():
        labels[k] = label

    rank = {c.id: (c.first_order, -c.pagerank, c.name) for c in concepts}
    nodes: dict[UUID, ConceptNode] = {}
    for c in concepts:
        atom = pick_explanation(c, mentions.get(c.id, []))
        nodes[c.id] = ConceptNode(
            c, first_sentences(atom.body_md) if atom else None, atom,
            sorted(requires.get(c.id, ()), key=lambda x: rank[x]),
        )

    # 묶음 순서: 선수 지식 묶음이 맨 앞, 나머지는 묶음 사이 REQUIRES 다수결 + 첫 등장
    votes: dict[tuple[int, int], int] = defaultdict(int)
    for s, objs in requires.items():
        for o in objs:
            gs, go = gkey(by_id[s]), gkey(by_id[o])
            if gs != go:
                votes[(go, gs)] += 1   # go가 gs보다 먼저
    local_keys = [k for k in members if k != PRIOR_GROUP]
    gbefore = {k: {a for (a, b), n in votes.items() if b == k and a != PRIOR_GROUP and n > votes.get((k, a), 0)}
               for k in local_keys}
    grank = {k: (min(by_id[i].first_order for i in members[k]), labels[k]) for k in local_keys}
    order = ([PRIOR_GROUP] if PRIOR_GROUP in members else []) + toposort(local_keys, gbefore, grank)

    groups: list[Group] = []
    for k in order:
        ids = toposort(members[k], requires, rank)
        in_group = set(ids)
        top: list[ConceptNode] = []
        def nests(i: UUID, in_group: set[UUID] = in_group) -> bool:
            # 부모 사슬이 묶음 안에서 끝나야 접는다 — PART_OF 사이클이면 접지 않는다(노드가 사라지지 않게)
            seen, cur = {i}, parent_of.get(i)
            if cur not in in_group:
                return False
            while cur in in_group and cur in parent_of:
                if cur in seen:
                    return False
                seen.add(cur)
                cur = parent_of[cur]
            return cur not in seen

        for i in ids:
            if nests(i):
                nodes[parent_of[i]].children.append(nodes[i])
            else:
                top.append(nodes[i])
        groups.append(Group(k, labels[k], top))
    return groups
