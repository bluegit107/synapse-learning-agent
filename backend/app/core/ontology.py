"""온톨로지 DAG 무결성 — 순수 함수.

카테고리는 트리가 아니라 DAG다(다중 부모 허용). DAG의 유일한 구조적 제약은 "사이클 없음"인데,
이것은 DB CHECK 제약으로 표현할 수 없다. 그래서 삽입 전에 여기서 검사한다.

사이클이 생기면 조상 조회가 무한 루프에 빠지고, 그래프 뷰의 접기/펼치기가 영구히 깨진다.
"""
from __future__ import annotations

import math
from collections import defaultdict, deque
from collections.abc import Hashable, Iterable
from typing import TypeVar

N = TypeVar("N", bound=Hashable)


def _children[N: Hashable](edges: Iterable[tuple[N, N]]) -> dict[N, list[N]]:
    out: dict[N, list[N]] = defaultdict(list)
    for parent, child in edges:
        out[parent].append(child)
    return out


def ancestors[N: Hashable](node: N, edges: Iterable[tuple[N, N]]) -> set[N]:
    """node의 모든 조상. 사이클이 있어도 방문 집합 때문에 종료된다."""
    parents: dict[N, list[N]] = defaultdict(list)
    for p, c in edges:
        parents[c].append(p)
    seen: set[N] = set()
    q = deque(parents.get(node, []))
    while q:
        cur = q.popleft()
        if cur in seen:
            continue
        seen.add(cur)
        q.extend(parents.get(cur, []))
    return seen


def would_create_cycle[N: Hashable](parent: N, child: N, edges: Iterable[tuple[N, N]]) -> bool:
    """(parent -> child) 엣지를 추가하면 사이클이 생기는가?

    자기 자신을 부모로 두는 경우와, child가 이미 parent의 조상인 경우 모두 사이클이다.
    """
    if parent == child:
        return True
    edge_list = list(edges)
    # child에서 출발해 자손을 따라가다 parent를 만나면, 새 엣지가 고리를 닫는다.
    kids = _children(edge_list)
    seen: set[N] = set()
    q = deque([child])
    while q:
        cur = q.popleft()
        if cur == parent:
            return True
        if cur in seen:
            continue
        seen.add(cur)
        q.extend(kids.get(cur, []))
    return False


def topological_order[N: Hashable](nodes: Iterable[N], edges: Iterable[tuple[N, N]]) -> list[N]:
    """위상 정렬. 사이클이 있으면 ValueError — 조용히 일부만 반환하지 않는다."""
    node_list = list(nodes)
    kids = _children(edges)
    indeg: dict[N, int] = {n: 0 for n in node_list}
    for children in kids.values():
        for c in children:
            if c in indeg:
                indeg[c] += 1
    q = deque([n for n in node_list if indeg[n] == 0])
    out: list[N] = []
    while q:
        cur = q.popleft()
        out.append(cur)
        for c in kids.get(cur, []):
            if c in indeg:
                indeg[c] -= 1
                if indeg[c] == 0:
                    q.append(c)
    if len(out) != len(node_list):
        raise ValueError("ontology graph contains a cycle")
    return out


def redundant_edges[N: Hashable](edges: Iterable[tuple[N, N]]) -> list[tuple[N, N]]:
    """전이 축약. (a, b)를 빼도 a에서 다른 길로 b에 닿으면 그 간선은 군더더기다 — 지울 간선 목록.

    뒤에 온 간선부터 하나씩 보며 지금 남은 간선만으로 판정한다. 그래서 순환이 있어도 도달 관계는 그대로 남고,
    앞에 온(호출부가 더 믿는) 간선이 살아남는다. 결과는 입력 순서. 자기 고리·중복 간선도 군더더기로 센다."""
    edge_list = list(edges)
    alive = [True] * len(edge_list)
    seen: set[tuple[N, N]] = set()
    for i, e in enumerate(edge_list):          # 같은 간선이 두 번이면 뒤의 것을 지운다
        if e in seen or e[0] == e[1]:
            alive[i] = False
        seen.add(e)

    def reachable(src: N, dst: N, skip: int) -> bool:
        kids = _children(e for j, e in enumerate(edge_list) if alive[j] and j != skip)
        stack, visited = [src], {src}
        while stack:
            for c in kids.get(stack.pop(), []):
                if c == dst:
                    return True
                if c not in visited:
                    visited.add(c)
                    stack.append(c)
        return False

    for i in range(len(edge_list) - 1, -1, -1):
        if alive[i] and reachable(*edge_list[i], skip=i):
            alive[i] = False
    return [e for i, e in enumerate(edge_list) if not alive[i]]


def prerequisite_depth[N: Hashable](nodes: Iterable[N], requires: Iterable[tuple[N, N]]) -> dict[N, int | None]:
    """선행관계 깊이. `requires`는 (후행, 선행) 쌍 — "A REQUIRES B"면 (A, B).

    선행이 없는 노드는 0, 그 외는 1 + max(선행들의 깊이). 그래프 뷰가 "위에 있는 것을 먼저
    배운다"는 위→아래 배치에 쓴다. 사이클에 걸리거나 사이클을 거쳐 도달하는
    노드는 None — 정렬이 성립하지 않으므로 그 노드는 화살표만으로 표현한다(같은 절).
    """
    node_list = list(nodes)
    node_set = set(node_list)
    prereqs: dict[N, list[N]] = {n: [] for n in node_list}
    for after, before in requires:
        if after in node_set and before in node_set and after != before:
            prereqs[after].append(before)

    depth: dict[N, int | None] = {}
    visiting: set[N] = set()

    def visit(n: N) -> int | None:
        if n in depth:
            return depth[n]
        if n in visiting:
            return None
        visiting.add(n)
        best = 0
        for p in prereqs[n]:
            d = visit(p)
            if d is None:
                best = -1
                break
            best = max(best, d + 1)
        visiting.discard(n)
        depth[n] = None if best < 0 else best
        return depth[n]

    for n in node_list:
        visit(n)
    return depth


MIN_CATEGORY_SIZE = 3  # 루트 포함 이 수 미만인 포함 트리는 대분류로 올리지 않는다(예: 'LRU ⊂ 페이지 교체')
# 그래프가 클수록 대분류 문턱도 올린다 — 실제 강의 11개(엔티티 2,500)에서 고정 문턱 3이면 대분류가 64개가 되어
# 필터로 쓸 수 없었다. 전체 노드의 2%(최소 MIN_CATEGORY_SIZE)를 넘는 포함 트리만 대분류로 인정한다.
CATEGORY_SHARE = 0.02


def part_of_categories[N: Hashable](
    nodes: Iterable[N], part_of: Iterable[tuple[N, N]], community: dict[N, int] | None = None,
) -> dict[N, N | None]:
    """노드 → 대분류(포함관계 최상위 조상). `part_of`는 (하위, 상위) 쌍 — "A PART_OF B"면 (A, B).

    그래프 뷰의 "대분류 필터"(예: 운영체제·컴퓨터구조·자료구조)에 쓴다.
      1) 상위를 따라 올라가 더 이상 상위가 없는 조상(루트)을 찾는다. 루트가 여럿이면 하위 노드가
         가장 많은 루트, 동률이면 먼저 나온 루트. 자기 자신이 루트이고 하위가 있으면 자기 자신.
      2) 멤버가 MIN_CATEGORY_SIZE 미만인 작은 트리는 대분류가 아니라 세부 주제로 보고 풀어준다.
         포함관계에 안 걸린 노드와 함께 같은 커뮤니티에서 가장 많은 대분류를 물려받는다.
      3) 그래도 없으면 None(미분류). 사이클이 있어도 방문 집합으로 끊는다.
    """
    node_list = list(nodes)
    node_set = set(node_list)
    parents: dict[N, list[N]] = defaultdict(list)
    has_child: set[N] = set()
    for child, parent in part_of:
        if child in node_set and parent in node_set and child != parent:
            parents[child].append(parent)
            has_child.add(parent)

    def roots_of(n: N) -> list[N]:
        seen = {n}
        stack = [n]
        roots: list[N] = []
        while stack:
            cur = stack.pop()
            ups = [p for p in parents.get(cur, []) if p not in seen]
            if not parents.get(cur):
                roots.append(cur)
            for p in ups:
                seen.add(p)
                stack.append(p)
        return roots

    descendants: dict[N, int] = defaultdict(int)
    raw: dict[N, N | None] = {}
    for n in node_list:
        if not parents.get(n) and n not in has_child:
            raw[n] = None
            continue
        rs = roots_of(n)
        raw[n] = rs[0] if rs else None
        for r in rs:
            descendants[r] += 1
    for n in node_list:
        if raw[n] is not None and parents.get(n):
            rs = roots_of(n)
            raw[n] = max(rs, key=lambda r: (descendants[r], -rs.index(r)))

    size: dict[N, int] = defaultdict(int)
    for cat in raw.values():
        if cat is not None:
            size[cat] += 1
    min_size = max(MIN_CATEGORY_SIZE, math.ceil(CATEGORY_SHARE * len(node_list)))
    for n in node_list:
        if raw[n] is not None and size[raw[n]] < min_size:
            raw[n] = None

    if community:
        votes: dict[int, dict[N, int]] = defaultdict(lambda: defaultdict(int))
        for n, cat in raw.items():
            if cat is not None and n in community:
                votes[community[n]][cat] += 1
        for n in node_list:
            if raw[n] is None and n in community and votes.get(community[n]):
                v = votes[community[n]]
                raw[n] = max(v, key=lambda c: v[c])
    return raw
