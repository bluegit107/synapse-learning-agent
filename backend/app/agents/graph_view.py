"""그래프 탐색 뷰 조회 조립 — DB 조회 + core 순수 함수 조합.

프론트엔드는 렌더링만 한다(계층 규칙: 그래프 지표 계산을 프론트에 두지 않는다).
그래서 노드 색(학습 상태)·선행 깊이(위→아래 배치)·교차 노드군 여부·클러스터 라벨을 전부
여기서 계산해 내려준다. R은 fsrs_service로만 계산한다 — SQL에 FSRS 수식을 넣지 않는다.

신선도가 다른 두 데이터가 섞인다는 점을 숨기지 않는다:
  - community/pagerank/degree = node_metrics 배치 캐시 → 응답에 computed_at
  - state/fragility = 조회 시점 계산(실시간) → 복습 직후 노드 색이 바로 바뀐다
"""
from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.agents.reviews import _scheduler_for_user
from app.core import learning_map
from app.core.cohort import NodeLearning, node_learning
from app.core.fsrs_service import CardState, retrievability
from app.core.node_quality import code_like
from app.core.ontology import part_of_categories, prerequisite_depth
from app.models import (
    AtomicDocument,
    ConceptCandidate,
    DocumentSkeleton,
    Mention,
    NodeMetric,
    Relation,
    SourceDocument,
)
from app.schemas import (
    ConceptLearningOut,
    GraphAtomicRef,
    GraphClusterOut,
    GraphEdge,
    GraphNeighborOut,
    GraphNode,
    GraphNodeDetailOut,
    GraphResponse,
    GraphSourceOut,
)

# 렌더링 임계(2,000노드). 기본 예산은 그보다 한참 아래로 둔다 — 라벨 문제의
# 근본 해법은 "노드를 덜 그리는 것"이다.
DEFAULT_BUDGET = 500
MAX_BUDGET = 2000
MAX_DEPTH = 3


@dataclass
class _Node:
    id: UUID
    name: str
    community: int
    degree: int
    pagerank: float
    learning: NodeLearning
    cluster_label: str | None = None    # 원문 목차 제목. None = 이전 지표(라벨을 멤버 이름으로 대신)
    category: str | None = None         # L0(원본 문서) 라벨


def _load_nodes(db: Session, user_id: UUID) -> dict[UUID, _Node]:
    rows = db.execute(
        text(
            "SELECT entity_id, entity_name, community, degree, pagerank, card_id, stability, "
            "difficulty, state, last_review, due FROM cohort_card_snapshot WHERE user_id = :user_id"
        ),
        {"user_id": str(user_id)},
    ).all()
    scheduler = _scheduler_for_user(db, user_id)
    now = datetime.now(UTC)
    meta: dict[UUID, tuple[str, int, int, float]] = {}
    # 카드별 (R, 도래, 안정도, 재학습 중) — 안정도·재학습은 fsrs 결과 그대로(성숙 판단)
    cards: dict[UUID, dict[UUID, tuple[float | None, bool, float | None, bool]]] = defaultdict(dict)
    for r in rows:
        meta[r.entity_id] = (r.entity_name, r.community, r.degree, r.pagerank)
        if r.card_id is None or r.card_id in cards[r.entity_id]:
            continue
        r_value = None
        if r.last_review:
            state = CardState(
                due=r.due, stability=r.stability, difficulty=r.difficulty,
                step=None, state=r.state, last_review=r.last_review,
            )
            r_value = retrievability(state, scheduler, now=now)
        cards[r.entity_id][r.card_id] = (
            r_value, r.due <= now, r.stability if r.last_review else None, r.last_review is not None and r.state == "relearning",
        )
    structure = {
        node_id: breakdown or {}
        for node_id, breakdown in db.execute(
            select(NodeMetric.node_id, NodeMetric.breakdown)
            .where(NodeMetric.user_id == user_id, NodeMetric.node_kind == "entity")
        ).all()
    }
    out: dict[UUID, _Node] = {}
    for entity_id, (name, community, degree, pagerank) in meta.items():
        per_card = list(cards[entity_id].values())
        learning = node_learning(
            [c[0] for c in per_card], [c[1] for c in per_card], degree,
            stabilities=[c[2] for c in per_card], lapsed=[c[3] for c in per_card],
        )
        b = structure.get(entity_id, {})
        out[entity_id] = _Node(
            entity_id, name, community, degree, pagerank, learning, b.get("cluster_label"), b.get("category"),
        )
    return out


def _load_relations(db: Session, user_id: UUID, *, relaxed: bool = True) -> list[tuple[UUID, UUID, str]]:
    """relaxed=False면 넓게 보기 간선(tier=relaxed)을 뺀다 — 이웃·선수 계산처럼 '사실' 관계만 써야 하는 곳."""
    q = select(Relation.subject_id, Relation.object_id, Relation.predicate).where(Relation.user_id == user_id)
    if not relaxed:
        q = q.where(Relation.tier.is_distinct_from("relaxed"))
    return [(a, b, p) for a, b, p in db.execute(q).all()]


def _computed_at(db: Session, user_id: UUID) -> datetime | None:
    return db.scalar(
        select(NodeMetric.computed_at)
        .where(NodeMetric.user_id == user_id, NodeMetric.node_kind == "entity")
        .order_by(NodeMetric.computed_at.desc()).limit(1)
    )


def _cluster_labels(nodes: dict[UUID, _Node]) -> dict[int, tuple[str, int]]:
    """community → (라벨, 크기). 라벨은 원문 목차 제목(metrics가 breakdown에 넣은 값).
    이전 지표(라벨 없음)는 PageRank 최상위 멤버 이름으로 대신한다 — 어느 쪽도 LLM을 쓰지 않는다."""
    best: dict[int, _Node] = {}
    size: dict[int, int] = defaultdict(int)
    for n in nodes.values():
        size[n.community] += 1
        cur = best.get(n.community)
        if cur is None or (n.pagerank, n.name) > (cur.pagerank, cur.name):
            best[n.community] = n
    return {c: (best[c].cluster_label or best[c].name, size[c]) for c in best}


# 노드군(커뮤니티)을 대분류로 쓰기 위한 최소 크기 — 두세 개짜리 군은 필터 목록만 길게 만든다
MIN_CLUSTER_CATEGORY = 5


def _category_label(n: _Node, cat_ids: dict, nodes: dict[UUID, _Node], labels: dict[int, tuple[str, int]]) -> str | None:
    """대분류 = 충분히 큰 포함(PART_OF) 트리의 루트, 없으면 노드군 이름("노드군 선택").

    예시 문서처럼 포함관계가 명시된 자료는 트리 루트("운영체제")가 좋은 대분류가 되지만, 실제 LLM 추출 결과
    (강의 PDF 11개)에서는 포함관계가 잘게 흩어져 루트 대분류가 1개밖에 안 나왔다 — 그때는 커뮤니티가 낫다.
    """
    if n.category:
        return n.category  # 원본 문서(L0) — 구조 우선 지표. 포함관계 추출 결과에 기대지 않는다
    root = cat_ids.get(n.id)
    if root is not None:
        return nodes[root].name
    label, size = labels.get(n.community, (None, 0))
    return label if size >= MIN_CLUSTER_CATEGORY else None


def _k_hop(anchor: UUID, relations: list[tuple[UUID, UUID, str]], depth: int) -> set[UUID]:
    adj: dict[UUID, set[UUID]] = defaultdict(set)
    for a, b, _ in relations:
        adj[a].add(b)
        adj[b].add(a)
    seen = {anchor}
    frontier = deque([(anchor, 0)])
    while frontier:
        cur, d = frontier.popleft()
        if d >= depth:
            continue
        for nxt in adj[cur]:
            if nxt not in seen:
                seen.add(nxt)
                frontier.append((nxt, d + 1))
    return seen


def _node_sources(
    db: Session, user_id: UUID, entity_ids: set[UUID],
) -> tuple[dict[UUID, set[UUID]], dict[UUID, str]]:
    if not entity_ids:
        return {}, {}
    rows = db.execute(
        select(Mention.entity_id, SourceDocument.id, SourceDocument.filename)
        .join(AtomicDocument, AtomicDocument.id == Mention.atomic_id)
        .join(SourceDocument, SourceDocument.id == AtomicDocument.source_id)
        .where(Mention.entity_id.in_(entity_ids), SourceDocument.user_id == user_id)
    ).all()
    by_node: dict[UUID, set[UUID]] = defaultdict(set)
    names: dict[UUID, str] = {}
    for entity_id, source_id, filename in rows:
        by_node[entity_id].add(source_id)
        names[source_id] = filename
    return by_node, names


def _node_atoms(db: Session, user_id: UUID, ids: set[UUID]) -> dict[UUID, set[UUID]]:
    """개념 → 언급한 원자문서 집합. 간선 support(함께 나온 횟수)와 노드 mention_count에 쓴다."""
    out: dict[UUID, set[UUID]] = defaultdict(set)
    if not ids:
        return out
    for atomic_id, entity_id in db.execute(
        select(Mention.atomic_id, Mention.entity_id)
        .join(AtomicDocument, AtomicDocument.id == Mention.atomic_id)
        .where(AtomicDocument.user_id == user_id, Mention.entity_id.in_(ids))
    ).all():
        out[entity_id].add(atomic_id)
    return out


def build_graph(
    db: Session, user_id: UUID, *, anchor: UUID | None = None, depth: int = 2, budget: int = DEFAULT_BUDGET,
) -> GraphResponse:
    budget = max(1, min(budget, MAX_BUDGET))
    depth = max(1, min(depth, MAX_DEPTH))
    nodes = _load_nodes(db, user_id)
    relations = [r for r in _load_relations(db, user_id) if r[0] in nodes and r[1] in nodes]
    labels = _cluster_labels(nodes)

    candidate_ids = set(nodes)
    if anchor is not None:
        candidate_ids = _k_hop(anchor, relations, depth) & candidate_ids if anchor in nodes else set()

    total = len(candidate_ids)
    sampled = total > budget
    if sampled:
        # 고립 노드는 자르지 않는다 — 고립 레인은 킬러 동선이다(절단 규칙).
        isolated = {i for i in candidate_ids if nodes[i].degree == 0}
        rest = sorted(candidate_ids - isolated, key=lambda i: nodes[i].pagerank, reverse=True)
        candidate_ids = isolated | set(rest[: max(0, budget - len(isolated))])

    kept_relations = [r for r in relations if r[0] in candidate_ids and r[1] in candidate_ids]
    # 대분류는 샘플링 전 전체 그래프 기준으로 정한다 — 예산 때문에 루트가 잘려도 분류는 유지되게.
    cat_ids = part_of_categories(
        list(nodes), [(a, b) for a, b, p in relations if p == "PART_OF"],
        {i: n.community for i, n in nodes.items()},
    )
    sources_by_node, source_names = _node_sources(db, user_id, candidate_ids)
    atoms_by_node = _node_atoms(db, user_id, candidate_ids)
    reasons = dict(db.execute(
        select(ConceptCandidate.entity_id, ConceptCandidate.promoted_reason)
        .where(ConceptCandidate.user_id == user_id, ConceptCandidate.entity_id.in_(candidate_ids))
    ).all()) if candidate_ids else {}
    confidence, tiers = {}, {}
    for a, b, p, c, tier in db.execute(
        select(Relation.subject_id, Relation.object_id, Relation.predicate, Relation.confidence, Relation.tier)
        .where(Relation.user_id == user_id)
    ).all():
        confidence[(a, b, p)], tiers[(a, b, p)] = c, tier
    # 선수 깊이는 사실 관계(엄격 간선·이전 파이프라인)만으로 — 넓게 보기 간선은 보기 보조다
    depths = prerequisite_depth(candidate_ids, [(a, b) for a, b, p in kept_relations
                                                if p == "REQUIRES" and tiers.get((a, b, p)) != "relaxed"])

    graph_nodes = [
        GraphNode(
            id=n.id, label=n.name, kind="entity", pagerank=n.pagerank, community=n.community,
            fragility=n.learning.fragility, degree=n.degree, state=n.learning.state,
            card_count=n.learning.card_count, prereq_depth=depths.get(n.id),
            category=_category_label(n, cat_ids, nodes, labels),
            source_ids=sorted(sources_by_node.get(n.id, ()), key=str),
            mention_count=len(atoms_by_node.get(n.id, ())), doc_count=len(sources_by_node.get(n.id, ())),
            promoted_reason=reasons.get(n.id), code_like=code_like(n.name),
        )
        for n in (nodes[i] for i in candidate_ids)
    ]
    graph_nodes.sort(key=lambda g: g.pagerank, reverse=True)
    edges = [
        GraphEdge(
            source=a, target=b, predicate=p, cross_cluster=nodes[a].community != nodes[b].community,
            confidence=confidence.get((a, b, p), 1.0),
            support=len(atoms_by_node.get(a, set()) & atoms_by_node.get(b, set())),
            tier=tiers.get((a, b, p)),
        )
        for a, b, p in kept_relations
    ]
    kept_communities = {nodes[i].community for i in candidate_ids}
    clusters = [
        GraphClusterOut(community=c, label=labels[c][0], size=labels[c][1])
        for c in sorted(kept_communities)
    ]
    cat_count: dict[str, int] = defaultdict(int)
    for g in graph_nodes:
        if g.category:
            cat_count[g.category] += 1
    return GraphResponse(
        nodes=graph_nodes, edges=edges, clusters=clusters, total_nodes=total,
        categories=sorted(cat_count, key=lambda c: (-cat_count[c], c)),
        sources=[GraphSourceOut(id=i, filename=f) for i, f in sorted(source_names.items(), key=lambda x: x[1])],
        sampled=sampled, budget=budget, computed_at=_computed_at(db, user_id),
    )


def concept_review_counts(db: Session, user_id: UUID, entity_id: UUID) -> tuple[int, int]:
    """이 개념에 걸린 카드(원자문서가 개념을 언급)의 복습 기록 — (푼 횟수, 맞힌 횟수: 평가 3·4). 측정값만."""
    row = db.execute(text("""
        SELECT count(*), count(*) FILTER (WHERE rl.rating >= 3)
        FROM review_logs rl JOIN cards c ON c.id = rl.card_id
        WHERE rl.user_id = :uid
          AND EXISTS (SELECT 1 FROM mentions m WHERE m.atomic_id = c.atomic_id AND m.entity_id = :eid)
    """), {"uid": user_id, "eid": entity_id}).one()
    return int(row[0]), int(row[1])


def node_detail(db: Session, user_id: UUID, entity_id: UUID) -> GraphNodeDetailOut | None:
    nodes = _load_nodes(db, user_id)
    me = nodes.get(entity_id)
    if me is None:
        return None
    labels = _cluster_labels(nodes)

    def neighbor(other_id: UUID, *, compare: bool = False) -> GraphNeighborOut:
        o = nodes[other_id]
        weaker = (
            compare and o.learning.fragility is not None and me.learning.fragility is not None
            and o.learning.fragility > me.learning.fragility
        )
        return GraphNeighborOut(
            id=o.id, name=o.name, state=o.learning.state, fragility=o.learning.fragility,
            cross_cluster=o.community != me.community, weaker_than_self=weaker,
        )

    buckets: dict[str, list[GraphNeighborOut]] = defaultdict(list)
    for a, b, p in _load_relations(db, user_id, relaxed=False):
        if a not in nodes or b not in nodes or entity_id not in (a, b):
            continue
        outgoing = a == entity_id
        other = b if outgoing else a
        if p == "REQUIRES":
            key = "prerequisites" if outgoing else "dependents"
            buckets[key].append(neighbor(other, compare=outgoing))
        elif p == "PART_OF":
            buckets["parents" if outgoing else "children"].append(neighbor(other))
        elif p == "CONTRADICTS":
            buckets["contradicts"].append(neighbor(other))
        elif p == "IS_A":
            buckets["kinds" if outgoing else "instances"].append(neighbor(other))
        elif p == "SEQUENCE":
            buckets["next_steps" if outgoing else "prev_steps"].append(neighbor(other))
        elif p == "USED_FOR":
            buckets["used_for" if outgoing else "uses"].append(neighbor(other))
        else:
            buckets["related"].append(neighbor(other))

    # 같은 이웃이 한 목록에 두 번 들어오지 않게 한다 — A→B, B→A가 둘 다 RELATED_TO거나 같은 쌍에 관계가
    # 여러 번 있으면 중복됐고, 프론트 목록의 React key가 겹쳐 경고·렌더 누락이 났다(실데이터에서 재현).
    for key, items in buckets.items():
        unique: dict[UUID, GraphNeighborOut] = {}
        for item in items:
            unique.setdefault(item.id, item)
        buckets[key] = list(unique.values())

    atomics = db.execute(
        select(AtomicDocument.id, AtomicDocument.title, AtomicDocument.source_id, AtomicDocument.page_start,
               AtomicDocument.anchor_text, AtomicDocument.body_md, AtomicDocument.order_in_source,
               AtomicDocument.function_tag)
        .join(Mention, Mention.atomic_id == AtomicDocument.id)
        .where(Mention.entity_id == entity_id, AtomicDocument.user_id == user_id)
        .order_by(AtomicDocument.order_in_source)
    ).all()
    explain = learning_map.pick_explanation(
        learning_map.ConceptIn(me.id, me.name, me.community, True, "", me.pagerank, 0),
        [learning_map.AtomIn(a.id, a.title, a.body_md, a.order_in_source, a.function_tag, a.page_start) for a in atomics],
    )

    sources = list({a.source_id for a in atomics})
    verified = skeleton_definition(db, user_id, entity_id, sources)
    # 골격 개념인데 정의가 검증을 못 넘었으면 옛 경로(원자문서 첫 문장 — 슬라이드 조각)도 쓰지 않는다. 쉬운 설명이 채운다
    unverified = verified is None and skeleton_concept(db, user_id, entity_id, sources) is not None
    total, correct = concept_review_counts(db, user_id, entity_id)
    return GraphNodeDetailOut(
        id=me.id, name=me.name, community=me.community, cluster_label=labels[me.community][0],
        state=me.learning.state, fragility=me.learning.fragility, card_count=me.learning.card_count,
        due_card_count=me.learning.due_card_count, reviews_total=total, reviews_correct=correct,
        pagerank=me.pagerank, degree=me.degree,
        atomics=[
            GraphAtomicRef(id=a.id, title=a.title, source_id=a.source_id, anchor_text=a.anchor_text,
                           page=None if a.page_start is None else a.page_start + 1)
            for a in atomics
        ],
        explanation=verified[0] if verified else None if unverified or not explain else learning_map.first_sentences(explain.body_md),
        explanation_kind="definition" if verified else None if unverified or not explain else explain.function_tag,
        explanation_atomic_id=verified[1] if verified else None if unverified or not explain else explain.id,
        computed_at=_computed_at(db, user_id),
        **buckets,
    )


def concepts_for_cards(db: Session, user_id: UUID, card_ids: list[UUID]) -> list[ConceptLearningOut]:
    """카드들이 걸린 개념의 현재 학습 상태(그래프 노드와 같은 규칙). 복습 세션 완료 화면의 전후 비교용 — 취약한 순."""
    if not card_ids:
        return []
    entity_ids = set(db.scalars(
        text("SELECT DISTINCT entity_id FROM cohort_card_snapshot WHERE user_id = :u AND card_id = ANY(:ids)"),
        {"u": str(user_id), "ids": [str(c) for c in card_ids]},
    ).all())
    nodes = _load_nodes(db, user_id)
    out = [
        ConceptLearningOut(id=n.id, name=n.name, state=n.learning.state, fragility=n.learning.fragility,
                           card_count=n.learning.card_count)
        for n in (nodes[e] for e in entity_ids if e in nodes)
    ]
    return sorted(out, key=lambda c: (-(c.fragility if c.fragility is not None else -1), c.name))


def structure_labels(db: Session, user_id: UUID) -> dict[int, str]:
    """노드군 → "문서 · 목차 제목"(구조 지표). 그래프 워터마크와 같은 이름을 주제 목록에도 쓴다.
    구조 지표가 없는 이전 데이터는 빠진다(호출자가 중요 개념 이름으로 대신한다)."""
    out: dict[int, str] = {}
    for community, breakdown in db.execute(
        select(NodeMetric.community, NodeMetric.breakdown)
        .where(NodeMetric.user_id == user_id, NodeMetric.node_kind == "entity")
    ).all():
        b = breakdown or {}
        if community in out or not b.get("cluster_label"):
            continue
        cat, label = b.get("category"), b["cluster_label"]
        out[community] = f"{cat} · {label}" if cat and cat != label else label
    return out


def skeleton_concept(db: Session, user_id: UUID, entity_id: UUID, source_ids: list[UUID]) -> dict | None:
    """그 개념의 골격 항목(이름·정의·definition_ok·user_definition·evidence_atomic_ids) — 골격이 없으면 None."""
    if not source_ids:
        return None
    eid = str(entity_id)
    for sk in db.execute(select(DocumentSkeleton).where(DocumentSkeleton.user_id == user_id,
                                                        DocumentSkeleton.source_id.in_(source_ids))).scalars():
        for t in sk.topics:
            for c in t.get("concepts", []):
                if c.get("entity_id") == eid:
                    return c
    return None


def skeleton_definition(db: Session, user_id: UUID, entity_id: UUID, source_ids: list[UUID]) -> tuple[str, UUID | None] | None:
    """개념 패널의 '핵심 설명' — 그 개념이 골격에 있으면 지도와 같은 문장(사용자 설명 > 인용 검증을 통과한 정의).
    없으면 None(옛 경로 — 원자문서 첫 문장). 패널이 지도와 다른 문장(슬라이드의 논문 인용)을 보이던 문제(2026-11-01)."""
    c = skeleton_concept(db, user_id, entity_id, source_ids)
    if c is None:
        return None
    atom = UUID(c["evidence_atomic_ids"][0]) if c.get("evidence_atomic_ids") else None
    if c.get("user_definition"):
        return c["user_definition"], atom
    if c.get("definition_ok"):
        return c["definition"], atom
    return None
