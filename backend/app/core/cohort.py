"""노드군 진단 — 취약 코호트·고립 노드 식별 (킬러 기능의 코어).

외부 검토가 지적한 최대 부채였다: graph_metrics가 community와 degree를 계산하고,
fsrs_service가 R을 계산하는데, **둘을 잇는 경로가 없었다.** 이 모듈이 그 경로다.

조인 경로 (SQL로도 명시):
    node_metrics.community → entities → mentions → atomic_documents → cards → review state
                                                                        ↓
                                                              fragility = 1 - R

왜 순수 함수인가: core 계층 규칙(DB/HTTP 미의존)을 지키면 DB 없이 테스트가 돌고,
에 가중치를 켜도 이 로직은 바뀌지 않는다. 호출자가 조인 결과를 넘겨주기만 하면 된다.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from uuid import UUID

# 카드의 회상확률이 이 값 미만이면 "취약"으로 센다.
# FSRS의 기본 목표 회상률(0.90)보다 낮게 잡는 이유: 목표에 약간 못 미친 것과
# 실제로 잊어버린 것을 구분해야 코호트 순위가 의미를 갖는다.
WEAK_CARD_THRESHOLD = 0.70

# 카드가 "익숙해졌다(mature)"고 보는 FSRS 안정도(일). Anki의 성숙 카드 기준(간격 21일 이상)과 같다 —.
# 복습 직후에는 R이 항상 1에 가까우므로 R만으로는 "한 번 봤다"와 "익혔다"를 구분할 수 없다(2026-09-30 사용자 피드백:
# 카드를 한 번 넘기면 바로 마스터가 된다). 안정도는 fsrs 라이브러리 결과를 그대로 쓴다.
MATURE_STABILITY_DAYS = 21.0

# 코호트로 제시할 최소 크기. 1~2개짜리 커뮤니티를 목록에 올리면 노이즈만 된다.
MIN_COHORT_SIZE = 3


class CohortKind(str, Enum):
    WEAK = "weak"          # 평균 취약도가 높은 노드군
    ISOLATED = "isolated"  # 그래프에서 끊긴 개념 (degree == 0)
    HEALTHY = "healthy"


@dataclass(frozen=True)
class CardSnapshot:
    """조인 결과 한 줄. retrievability는 호출자가 fsrs_service로 계산해 넣는다."""
    card_id: UUID
    atomic_id: UUID
    entity_id: UUID
    community: int
    retrievability: float | None  # None = 아직 복습한 적 없는 신규 카드
    stability: float | None = None      # FSRS 안정도(일) — fsrs 결과 그대로
    fsrs_state: str | None = None       # "learning" | "review" | "relearning"

    @property
    def fragility(self) -> float:
        """1 - R. 신규 카드는 '모르는 상태'로 보아 최대 취약도로 센다."""
        return 1.0 if self.retrievability is None else 1.0 - self.retrievability

    @property
    def is_lapsed(self) -> bool:
        """마지막에 틀려서(다시) FSRS가 재학습 중으로 돌린 카드. 복습 직후라 R이 높아도 모르는 것이다."""
        return self.fsrs_state == "relearning"

    @property
    def is_mature(self) -> bool:
        return (
            self.retrievability is not None and not self.is_lapsed
            and self.stability is not None and self.stability >= MATURE_STABILITY_DAYS
        )

    @property
    def is_weak(self) -> bool:
        return self.retrievability is None or self.is_lapsed or self.retrievability < WEAK_CARD_THRESHOLD


@dataclass(frozen=True)
class EntityNode:
    entity_id: UUID
    name: str
    community: int
    degree: int
    pagerank: float

    @property
    def is_isolated(self) -> bool:
        """연결이 끊긴 개념. 문제정의서의 '어느 노드가 고립되어 있는지 아무도 짚어주지 않는다'에 대응."""
        return self.degree == 0


@dataclass
class Cohort:
    """복습 세션의 진입 단위. 그래프 뷰에서 이걸 클릭하면 복습이 시작된다."""
    community: int
    kind: CohortKind
    label: str
    entity_ids: tuple[UUID, ...]
    card_ids: tuple[UUID, ...]
    avg_fragility: float
    weak_card_count: int
    isolated_count: int
    pagerank_sum: float = 0.0
    # 주제별 학습 진척(카드 단위): 새 카드 / 학습 중(복습했지만 아직 성숙 전) / 익숙함(성숙)
    new_card_count: int = 0
    learning_card_count: int = 0
    mature_card_count: int = 0

    @property
    def size(self) -> int:
        return len(self.entity_ids)

    @property
    def priority(self) -> float:
        """복습 우선순위. 취약도가 주(主), 중요도(PageRank)가 종(從).

        PageRank를 곱이 아니라 가중합의 작은 항으로 넣는 이유: 중요하지만 잘 아는 개념이
        취약하지만 주변적인 개념보다 앞서면 안 된다. 취약도가 0이면 우선순위도 0에 가까워야 한다.
        """
        if not self.card_ids:
            return 0.0
        return self.avg_fragility * (1.0 + 0.3 * min(self.pagerank_sum, 1.0))


def build_cohorts(
    entities: Sequence[EntityNode],
    cards: Sequence[CardSnapshot],
    *,
    min_size: int = MIN_COHORT_SIZE,
) -> list[Cohort]:
    """커뮤니티 단위로 취약도를 롤업해 복습 진입 후보를 만든다.

    Args:
        entities: node_metrics와 조인된 엔티티 노드들.
        cards: 커뮤니티까지 조인된 카드 스냅샷. 비어 있어도 된다(카드 없는 코호트 = 학습 미착수).

    Returns:
        우선순위 내림차순 코호트 목록. 고립 노드군은 별도 코호트로 항상 앞쪽에 포함된다.
    """
    by_community: dict[int, list[EntityNode]] = {}
    for e in entities:
        by_community.setdefault(e.community, []).append(e)

    # 스냅샷은 (엔티티, 카드) 단위라 한 카드가 같은 커뮤니티의 엔티티 k개를 언급하면 k번 들어온다.
    # 코호트 통계(card_count·avg_fragility·weak_card_count)는 카드 단위여야 하므로 (커뮤니티, 카드)로 중복 제거한다.
    cards_by_community: dict[int, list[CardSnapshot]] = {}
    seen: set[tuple[int, UUID]] = set()
    for c in cards:
        if (c.community, c.card_id) in seen:
            continue
        seen.add((c.community, c.card_id))
        cards_by_community.setdefault(c.community, []).append(c)

    cohorts: list[Cohort] = []
    for community, members in by_community.items():
        member_cards = cards_by_community.get(community, [])
        isolated = [m for m in members if m.is_isolated]

        # 고립 노드는 커뮤니티 크기와 무관하게 별도 코호트로 항상 노출한다.
        # 이게 MVP에 넣을 수 있는 이유: degree==0은 FSRS 데이터 없이도 즉시 계산된다.
        if len(members) < min_size and not isolated:
            continue

        avg_frag = (
            sum(c.fragility for c in member_cards) / len(member_cards) if member_cards else 1.0
        )
        weak = sum(1 for c in member_cards if c.is_weak)

        if isolated and len(isolated) == len(members):
            kind = CohortKind.ISOLATED
        elif avg_frag >= (1.0 - WEAK_CARD_THRESHOLD):
            kind = CohortKind.WEAK
        else:
            kind = CohortKind.HEALTHY

        cohorts.append(
            Cohort(
                community=community,
                kind=kind,
                label=_label(members),
                entity_ids=tuple(m.entity_id for m in members),
                card_ids=tuple(c.card_id for c in member_cards),
                avg_fragility=avg_frag,
                weak_card_count=weak,
                isolated_count=len(isolated),
                pagerank_sum=sum(m.pagerank for m in members),
                new_card_count=sum(1 for c in member_cards if c.retrievability is None),
                learning_card_count=sum(1 for c in member_cards if c.retrievability is not None and not c.is_mature),
                mature_card_count=sum(1 for c in member_cards if c.is_mature),
            )
        )

    cohorts.sort(key=lambda c: (c.kind is not CohortKind.ISOLATED, -c.priority))
    return cohorts


def isolated_nodes(entities: Iterable[EntityNode]) -> list[EntityNode]:
    """고립 개념 목록. 중요도 순으로 정렬해 '중요한데 끊긴 것'을 먼저 보여준다.

    MVP에 넣을 수 있는 가장 값싼 진단이다 — FSRS 데이터가 하나도 없어도 동작한다.
    """
    return sorted((e for e in entities if e.is_isolated), key=lambda e: -e.pagerank)


def home_document_cards(
    cards: Sequence[CardSnapshot], source_of: Mapping[UUID, UUID], home: UUID | None,
) -> list[CardSnapshot]:
    """노드군 복습은 그 노드군의 문서(L0) 카드로 한정한다 — 개념이 여러 강의에 걸치면(예: "process") 다른 강의의
    카드가 섞여, 강의 11개 실측에서 세션 카드의 42%가 다른 강의였다(점검). 한정하면 비는 경우엔 전부 쓴다.
    source_of = 원자문서 → 원본 문서, home = 노드군의 원본 문서(없으면 한정하지 않는다)."""
    if home is None:
        return list(cards)
    own = [c for c in cards if source_of.get(c.atomic_id) == home]
    return own or list(cards)


def session_card_order(cards: Sequence[CardSnapshot]) -> list[UUID]:
    """코호트 복습 세션의 카드 순서. 취약한 것부터.

    FSRS의 due 순서를 무시하는 것이 아니라, **사용자가 코호트를 명시적으로 선택한 경우에만**
    적용되는 별도 세션이다. 일반 복습 큐는 fsrs_service의 due 순서를 그대로 따른다.
    """
    # 같은 카드가 여러 엔티티 행으로 들어와도 세션에는 한 번만 — 중복되면 한 세션에서 같은 카드를
    # 여러 번 채점해 FSRS 상태가 연달아 갱신된다.
    out: list[UUID] = []
    seen: set[UUID] = set()
    for c in sorted(cards, key=lambda c: -c.fragility):
        if c.card_id not in seen:
            seen.add(c.card_id)
            out.append(c.card_id)
    return out


def _label(members: Sequence[EntityNode]) -> str:
    """코호트 이름 = 가장 중요한 노드 이름들. LLM 요약은 까지 쓰지 않는다(비용)."""
    top = sorted(members, key=lambda m: -m.pagerank)[:3]
    names = ", ".join(m.name for m in top)
    return f"{names} 외 {len(members) - len(top)}개" if len(members) > 3 else names


# --- 노드 단위 학습 상태 ---------------------
NodeState = str  # weak | due | learning | mastered | unlearned | isolated


@dataclass(frozen=True)
class NodeLearning:
    state: NodeState
    fragility: float | None   # None = 카드 없음(미학습). 0%/100%로 표시하면 안 된다
    card_count: int
    due_card_count: int
    mature_card_count: int = 0


def node_learning(
    retrievabilities: Sequence[float | None], due_flags: Sequence[bool], degree: int,
    *, stabilities: Sequence[float | None] | None = None, lapsed: Sequence[bool] | None = None,
) -> NodeLearning:
    """엔티티 1개에 연결된 카드들 → 그래프 노드 색을 정하는 학습 상태.

    - 고립(degree==0)이 최우선이다 — "연결이 끊긴 것"은 취약과 다른 문제라 색도 다르다
    - 카드가 없으면 unlearned(fragility=None)
    - 복습한 카드가 하나도 없으면 due — 신규 카드는 곧바로 복습 대상이다
    - 마지막에 틀린(재학습 중) 카드가 있거나 복습한 카드들의 평균 R이 WEAK_CARD_THRESHOLD 미만이면 weak
    - 복습 도래 카드가 있으면 due
    - 모든 카드가 성숙(안정도 ≥ MATURE_STABILITY_DAYS)해야 mastered, 아니면 learning(학습 중) —.
      이전에는 한 번 복습하면 R≈1이라 바로 mastered가 됐다.
    stabilities/lapsed를 주지 않으면(이전 호출) 성숙 판단을 할 수 없으므로 복습한 카드는 learning으로 본다.
    fragility는 신규 카드를 1.0으로 센 mean(1-R) — CardSnapshot.fragility와 같은 규칙.
    """
    n = len(retrievabilities)
    due_count = sum(1 for d in due_flags if d)
    if n == 0:
        state = "isolated" if degree == 0 else "unlearned"
        return NodeLearning(state, None, 0, 0)
    stabilities = list(stabilities) if stabilities is not None else [None] * n
    lapsed = list(lapsed) if lapsed is not None else [False] * n
    fragility = sum(1.0 if r is None else 1.0 - r for r in retrievabilities) / n
    reviewed = [r for r in retrievabilities if r is not None]
    mature = sum(
        1 for r, st, lp in zip(retrievabilities, stabilities, lapsed, strict=True)
        if r is not None and not lp and st is not None and st >= MATURE_STABILITY_DAYS
    )
    if degree == 0:
        state = "isolated"
    elif not reviewed:
        state = "due"
    elif any(lapsed) or sum(reviewed) / len(reviewed) < WEAK_CARD_THRESHOLD:
        state = "weak"
    elif due_count:
        state = "due"
    elif mature == n:
        state = "mastered"
    else:
        state = "learning"
    return NodeLearning(state, fragility, n, due_count, mature)
