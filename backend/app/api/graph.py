"""그래프 조회 + 노드군 진단.

이 라우터의 핵심은 subgraph()가 아니라 cohorts()다 — 사용자가 그래프에서
"이 노드군 복습 시작"으로 진입하는 경로이기 때문이다.

주의: 전체 그래프를 한 번에 내려주지 않는다(인지부하 + 렌더링 임계 2,000노드).
"""
from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents import explain, graph_view, reviews
from app.agents.usage import UsageLimitError
from app.api.deps import consented_user, current_user
from app.core import cohort as cohort_core
from app.db import get_db
from app.models import Mention, NodeMetric, User
from app.schemas import CohortOut, ConceptExplainOut, GraphNodeDetailOut, GraphResponse, IsolatedNodeOut

router = APIRouter()


@router.get("/cohorts", response_model=list[CohortOut])
def cohorts(
    kind: str | None = Query(None, description="weak | isolated | healthy"),
    limit: int = Query(20, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> list[CohortOut]:
    """취약·고립 노드군 목록. 우선순위 내림차순, 고립 코호트가 항상 앞.

    구현: cohort_card_snapshot 뷰 조회 → fsrs_service.retrievability로 R 계산
          → core.cohort.build_cohorts() → 직렬화.
    FSRS 수식을 SQL에 넣지 않는다. R은 항상 라이브러리가 계산한다.
    """
    entities = reviews.entity_nodes(db, user.id)
    cards = reviews.card_snapshots(db, user.id)
    built = cohort_core.build_cohorts(entities, cards)
    if kind:
        built = [c for c in built if c.kind.value == kind]
    computed_at = _latest_computed_at(db, user.id)
    names = graph_view.structure_labels(db, user.id)
    return [
        CohortOut(
            community=c.community, kind=c.kind.value, label=names.get(c.community, c.label), size=c.size,
            card_count=len(c.card_ids), avg_fragility=c.avg_fragility,
            weak_card_count=c.weak_card_count, isolated_count=c.isolated_count,
            priority=c.priority, computed_at=computed_at,
            new_card_count=c.new_card_count, learning_card_count=c.learning_card_count,
            mature_card_count=c.mature_card_count,
        )
        for c in built[:limit]
    ]


@router.get("/isolated", response_model=list[IsolatedNodeOut])
def isolated(
    limit: int = Query(50, ge=1, le=500), db: Session = Depends(get_db), user: User = Depends(current_user),
) -> list[IsolatedNodeOut]:
    """연결이 끊긴 개념. degree==0 필터 하나로 얻으므로 FSRS 데이터 없이도 동작한다."""
    entities = reviews.entity_nodes(db, user.id)
    nodes = cohort_core.isolated_nodes(entities)[:limit]
    atomic_ids_by_entity = _atomic_ids_by_entity(db, [n.entity_id for n in nodes])
    return [
        IsolatedNodeOut(
            entity_id=n.entity_id, name=n.name, pagerank=n.pagerank,
            atomic_ids=atomic_ids_by_entity.get(n.entity_id, []),
        )
        for n in nodes
    ]


@router.get("", response_model=GraphResponse)
def subgraph(
    anchor: UUID | None = None,
    depth: int = Query(2, ge=1, le=3),
    budget: int = Query(graph_view.DEFAULT_BUDGET, ge=1, le=graph_view.MAX_BUDGET),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> GraphResponse:
    """그래프 탐색 뷰. anchor가 없으면 전체, 있으면 k-hop 서브그래프.

    노드가 budget을 넘으면 PageRank 상위만 내려주고 sampled=true로 알린다.
    고립 노드는 예산과 무관하게 항상 포함된다 — 고립 레인은 자르지 않는다.
    """
    return graph_view.build_graph(db, user.id, anchor=anchor, depth=depth, budget=budget)


@router.get("/nodes/{entity_id}", response_model=GraphNodeDetailOut)
def node_detail(
    entity_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user),
) -> GraphNodeDetailOut:
    """노드 상세 패널 — 선행/후행/상하위/관련 + 원자문서. 선행이 더 취약하면 표시한다."""
    detail = graph_view.node_detail(db, user.id, entity_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="node not found")
    return detail


LANG = Query("ko", pattern="^[a-z]{2}$")


@router.get("/nodes/{entity_id}/explain", response_model=ConceptExplainOut | None)
def get_explanation(entity_id: UUID, lang: str = LANG, db: Session = Depends(get_db),
                    user: User = Depends(current_user)) -> ConceptExplainOut | None:
    """만들어 둔 쉬운 설명(없으면 null — 화면이 POST로 만든다)."""
    try:
        return explain.get(db, user.id, entity_id, lang)
    except LookupError:
        raise HTTPException(status_code=404, detail="node not found") from None


@router.post("/nodes/{entity_id}/explain", response_model=ConceptExplainOut)
def create_explanation(entity_id: UUID, lang: str = LANG, db: Session = Depends(get_db),
                       user: User = Depends(consented_user)) -> ConceptExplainOut:
    """쉬운 설명 만들기(개념을 처음 열 때, bulk 1회). 이미 있으면 그것을 돌려준다(생성 0)."""
    try:
        return explain.create(db, user.id, entity_id, lang)
    except LookupError:
        raise HTTPException(status_code=404, detail="node not found") from None
    except UsageLimitError as exc:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                            {"code": "usage_limit", "resets_at": exc.resets_at.isoformat() if exc.resets_at else None}) from None
    except ValueError:
        raise HTTPException(status.HTTP_409_CONFLICT, "no material") from None
    except RuntimeError:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "explain failed") from None


def _latest_computed_at(db: Session, user_id: UUID) -> datetime:
    row = db.scalar(
        select(NodeMetric.computed_at).where(NodeMetric.user_id == user_id, NodeMetric.node_kind == "entity")
        .order_by(NodeMetric.computed_at.desc()).limit(1)
    )
    return row or datetime.now(UTC)


def _atomic_ids_by_entity(db: Session, entity_ids: list[UUID]) -> dict[UUID, list[UUID]]:
    if not entity_ids:
        return {}
    rows = db.execute(select(Mention.entity_id, Mention.atomic_id).where(Mention.entity_id.in_(entity_ids))).all()
    out: dict[UUID, list[UUID]] = {}
    for entity_id, atomic_id in rows:
        out.setdefault(entity_id, []).append(atomic_id)
    return out

