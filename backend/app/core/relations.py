"""승격 개념 간 관계 판정의 결정적 부분 — 쌍 선정·방향 가설·배치 구성·PART_OF 방향 검증(4단계).

이전에는 원자문서 하나를 LLM에 보내 그 안에서 개념과 관계를 한꺼번에 뽑았다. 선행관계는 보통 여러 장에 걸쳐
암묵적으로 존재해 한 조각 안에서는 거의 명시되지 않았고(REQUIRES 0.7%), 방향이 뒤집힌 PART_OF를 잡는 단계가
없었다. 지금은:
  1) 같은 원자문서에 함께 나오는 **승격 개념 쌍**만 후보로 삼고, 그 쌍이 함께 나오는 원자문서들을 모두 근거로 모은다.
  2) 문서 안 첫 등장 순서를 REQUIRES 방향의 기본 가설로 준다(먼저 소개된 쪽이 선행). LLM은 가설을 확인하거나
     관계 종류·방향을 보정만 한다 — 전면 추론이 아니라 판정이라 출력이 짧고, 근거 없는 관계를 만들 여지가 줄어든다.
  3) LLM이 낸 PART_OF 방향을 제목 계층(heading_path의 포함관계)과 대조한다. 제목끼리 중첩이 명확하면 자동으로
     뒤집고, 본문 분포만으로 어긋나면 검증 큐(direction_check='conflict')로 보낸다.

순수 함수만 둔다(DB·HTTP 없음). 관계 종류의 의미(subject → object):
  REQUIRES   subject를 이해하려면 object가 먼저 필요하다(object = 선행)
  PART_OF    subject는 object의 일부·구성요소다
  IS_A       subject는 object의 한 종류다(분류)
  SEQUENCE   subject 다음에 object가 온다(과정·단계·시간 순서)
  USED_FOR   subject는 object를 위해 쓰인다(용도)
  CONTRADICTS / RELATED_TO  대칭(대조·상충 / 단순 연관)
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations

from app.core.chunking import estimate_tokens

PREDICATES = ("REQUIRES", "PART_OF", "IS_A", "SEQUENCE", "USED_FOR", "CONTRADICTS", "RELATED_TO")
SYMMETRIC = frozenset({"CONTRADICTS", "RELATED_TO"})

MAX_EVIDENCE_PER_PAIR = 3
MAX_PAIRS_PER_BATCH = 30
MAX_BATCH_TOKENS = 3500
MAX_EVIDENCE_CHARS = 900          # 근거 원자문서 하나에서 보내는 최대 글자(긴 원자문서는 앞부분만)
# 한 원자문서에 승격 개념이 아주 많으면(요약 슬라이드) 쌍이 조합적으로 늘어난다 — 문서 내 등장 빈도 상위만 쓴다
MAX_CONCEPTS_PER_ATOM = 8
# 문서 하나에서 판정할 쌍 상한 = max(최소, 승격 개념 수 × 배수). 함께 나온 횟수가 많은 쌍부터.
PAIR_BUDGET_MIN = 60
PAIR_BUDGET_PER_CONCEPT = 4


@dataclass(frozen=True)
class ConceptOccurrence:
    key: str
    display: str
    atom_indices: tuple[int, ...]    # 문서 순서(order_in_source) 기준 정렬

    @property
    def first(self) -> int:
        return self.atom_indices[0]


@dataclass(frozen=True)
class Pair:
    """a가 문서에서 먼저 소개된 개념이다 → 기본 가설: "b REQUIRES a"."""
    a: str
    b: str
    evidence: tuple[int, ...]        # 둘이 함께 나오는 원자문서(앞에서부터 최대 MAX_EVIDENCE_PER_PAIR)
    together: int                    # 함께 나오는 원자문서 수(우선순위)


def cooccurring_pairs(concepts: list[ConceptOccurrence], budget: int | None = None) -> list[Pair]:
    by_key = {c.key: c for c in concepts}
    per_atom: dict[int, list[str]] = defaultdict(list)
    for c in concepts:
        for i in c.atom_indices:
            per_atom[i].append(c.key)
    shared: dict[tuple[str, str], list[int]] = defaultdict(list)
    for atom, keys in per_atom.items():
        if len(keys) > MAX_CONCEPTS_PER_ATOM:
            keys = sorted(keys, key=lambda k: (-len(by_key[k].atom_indices), k))[:MAX_CONCEPTS_PER_ATOM]
        for x, y in combinations(sorted(keys), 2):
            shared[(x, y)].append(atom)
    pairs: list[Pair] = []
    for (x, y), atoms in shared.items():
        cx, cy = by_key[x], by_key[y]
        a, b = (cx, cy) if (cx.first, cx.key) <= (cy.first, cy.key) else (cy, cx)
        atoms = sorted(atoms)
        pairs.append(Pair(a.key, b.key, tuple(atoms[:MAX_EVIDENCE_PER_PAIR]), len(atoms)))
    limit = budget if budget is not None else max(PAIR_BUDGET_MIN, PAIR_BUDGET_PER_CONCEPT * len(concepts))
    pairs.sort(key=lambda p: (-p.together, p.evidence[0], p.a, p.b))
    kept = pairs[:limit]
    # 배치 안에서 근거가 겹치도록 문서 순서로 다시 정렬한다(같은 슬라이드 근거를 한 번만 보낸다)
    return sorted(kept, key=lambda p: (p.evidence[0], p.a, p.b))


@dataclass(frozen=True)
class Batch:
    pairs: tuple[Pair, ...]
    evidence: tuple[int, ...]        # 이 배치가 보내는 원자문서들(중복 없음, 문서 순서)


def make_batches(pairs: list[Pair], atom_chars: dict[int, int]) -> list[Batch]:
    """쌍 수와 근거 토큰 예산 안에서 배치를 채운다. 근거를 공유하는 쌍이 같은 배치에 들어가 입력 토큰이 준다."""
    batches: list[Batch] = []
    cur: list[Pair] = []
    ev: list[int] = []

    def tokens_of(indices) -> int:
        return sum(estimate_tokens("x" * min(atom_chars.get(i, 0), MAX_EVIDENCE_CHARS)) for i in indices)

    for p in pairs:
        new_ev = [i for i in p.evidence if i not in ev]
        if cur and (len(cur) >= MAX_PAIRS_PER_BATCH or tokens_of(ev + new_ev) > MAX_BATCH_TOKENS):
            batches.append(Batch(tuple(cur), tuple(sorted(ev))))
            cur, ev, new_ev = [], [], list(p.evidence)
        cur.append(p)
        ev.extend(new_ev)
    if cur:
        batches.append(Batch(tuple(cur), tuple(sorted(ev))))
    return batches


def orient(pair: Pair, predicate: str, subject_is_a: bool) -> tuple[str, str]:
    """LLM 판정(관계 종류, 주어가 a인가) → (subject key, object key). 대칭 관계는 문서 순서(a→b)로 고정해 중복을 막는다."""
    if predicate in SYMMETRIC:
        return pair.a, pair.b
    return (pair.a, pair.b) if subject_is_a else (pair.b, pair.a)


# --- PART_OF 방향 검증 -----------------------------------------------------------

WEAK_CONTAINMENT_SHARE = 0.8


@dataclass(frozen=True)
class Placement:
    """개념의 문서 내 위치. heading_paths = 이 개념이 제목에 나오는 섹션 경로들, atom_paths = 이 개념이 나오는 원자문서들의 섹션 경로."""
    heading_paths: tuple[tuple[str, ...], ...]
    atom_paths: tuple[tuple[str, ...], ...]


def _under(path: tuple[str, ...], ancestor: tuple[str, ...], proper: bool) -> bool:
    if proper and len(path) <= len(ancestor):
        return False
    return path[: len(ancestor)] == ancestor


def _strongly_contains(outer: Placement, inner: Placement) -> bool:
    """inner의 제목이 outer의 제목 아래(하위 절)에 있다 — 저자가 목차로 명시한 포함관계."""
    return any(_under(ih, oh, proper=True) for oh in outer.heading_paths for ih in inner.heading_paths)


def _weakly_contains(outer: Placement, inner: Placement) -> bool:
    """inner가 나오는 원자문서의 대부분이 outer가 제목인 섹션 안에 있다."""
    if not outer.heading_paths or not inner.atom_paths:
        return False
    inside = sum(any(_under(p, oh, proper=False) for oh in outer.heading_paths) for p in inner.atom_paths)
    return inside / len(inner.atom_paths) >= WEAK_CONTAINMENT_SHARE


def check_part_of(child: Placement, parent: Placement) -> str:
    """"child PART_OF parent"를 제목 계층과 대조한다.
    consistent — 구조가 같은 방향을 지지 / flipped — 목차가 반대 방향을 명시(자동 반전 대상) /
    conflict — 본문 분포가 반대 방향을 시사(검증 큐) / unverified — 구조 신호 없음."""
    if _strongly_contains(parent, child) and not _strongly_contains(child, parent):
        return "consistent"
    if _strongly_contains(child, parent) and not _strongly_contains(parent, child):
        return "flipped"
    w_pc, w_cp = _weakly_contains(parent, child), _weakly_contains(child, parent)
    if w_pc and not w_cp:
        return "consistent"
    if w_cp and not w_pc:
        return "conflict"
    return "unverified"
