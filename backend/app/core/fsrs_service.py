"""FSRS-6 스케줄링 래퍼 — 불변식.

규칙:
  - 간격 계산은 `fsrs` 라이브러리(py-fsrs) 결과를 그대로 사용한다. 재구현/근사 금지.
  - retrievability는 **저장하지 않는다**. 경과시간의 함수이므로 조회 시점에 계산한다.
    (FSRS-6부터 Card.get_retrievability()가 제거되고 Scheduler.get_card_retrievability(card)로 바뀐 이유)
  - 파라미터를 수동 튜닝하는 코드/UI를 만들지 않는다. 사용자가 조절하는 것은 desired_retention 하나뿐이다.

DB 매핑은 의 cards 테이블을 따른다.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from fsrs import Card, Rating, Scheduler

# 사용자가 조절 가능한 유일한 값. 허용 범위는 FSRS 권고를 따른다.
DEFAULT_DESIRED_RETENTION = 0.90
MIN_DESIRED_RETENTION = 0.70
MAX_DESIRED_RETENTION = 0.97

# 개인화 파라미터 재최적화를 시도할 최소 리뷰 수. 미만이면 커뮤니티 기본 파라미터를 쓴다.
OPTIMIZER_MIN_REVIEWS = 400


@dataclass
class CardState:
    """DB에 실제로 저장되는 FSRS 상태. retrievability는 의도적으로 없다."""
    due: datetime
    stability: float | None
    difficulty: float | None
    step: int | None
    state: str          # "learning" | "review" | "relearning"
    last_review: datetime | None

    @classmethod
    def new(cls) -> CardState:
        return cls.from_lib(Card())

    @classmethod
    def from_lib(cls, card: Card) -> CardState:
        return cls(
            due=card.due,
            stability=card.stability,
            difficulty=card.difficulty,
            step=card.step,
            state=card.state.name.lower(),
            last_review=card.last_review,
        )

    def to_lib(self) -> Card:
        """py-fsrs의 직렬화 계약(to_dict/from_dict)을 사용해 버전 호환을 라이브러리에 위임한다."""
        return Card.from_dict(
            {
                "due": self.due.isoformat(),
                "stability": self.stability,
                "difficulty": self.difficulty,
                "step": self.step,
                "state": _STATE_TO_INT[self.state],
                "last_review": self.last_review.isoformat() if self.last_review else None,
                "card_id": 0,
            }
        )


_STATE_TO_INT = {"learning": 1, "review": 2, "relearning": 3}


def build_scheduler(
    desired_retention: float = DEFAULT_DESIRED_RETENTION,
    parameters: tuple[float, ...] | None = None,
    *,
    enable_fuzzing: bool = True,
) -> Scheduler:
    """사용자별 스케줄러. parameters가 None이면 커뮤니티 기본 21개 파라미터가 쓰인다.

    enable_fuzzing=False는 평가 버튼의 "다음 간격" 미리보기 전용이다 — 라이브러리 자체 옵션이라
    재구현이 아니다. 실제 채점은 항상 기본값(퍼징 켬)으로 한다: 같은 날 만든 카드들이 같은
    날 몰려 돌아오는 걸 막는 것이 퍼징의 목적이라 끌 이유가 없다.
    """
    if not MIN_DESIRED_RETENTION <= desired_retention <= MAX_DESIRED_RETENTION:
        raise ValueError(
            f"desired_retention must be in [{MIN_DESIRED_RETENTION}, {MAX_DESIRED_RETENTION}]"
        )
    kwargs: dict = {"desired_retention": desired_retention, "enable_fuzzing": enable_fuzzing}
    if parameters is not None:
        if len(parameters) != 21:
            raise ValueError("FSRS-6 expects exactly 21 parameters")
        kwargs["parameters"] = parameters
    return Scheduler(**kwargs)


def review(
    state: CardState,
    rating: int,
    scheduler: Scheduler,
    *,
    now: datetime | None = None,
) -> tuple[CardState, datetime]:
    """카드를 채점하고 다음 상태 + 다음 due를 반환한다.

    Args:
        rating: 1=Again 2=Hard 3=Good 4=Easy
    """
    if rating not in (1, 2, 3, 4):
        raise ValueError("rating must be 1..4 (Again/Hard/Good/Easy)")
    review_time = now or datetime.now(UTC)
    updated, _log = scheduler.review_card(
        state.to_lib(), Rating(rating), review_datetime=review_time
    )
    new_state = CardState.from_lib(updated)
    return new_state, new_state.due


def retrievability(state: CardState, scheduler: Scheduler, *, now: datetime | None = None) -> float:
    """현재 회상 확률 R. 저장하지 않고 필요할 때마다 계산한다.

    그래프 노드의 '취약도' 색상과 선행지식 게이팅(Phase 2)이 이 값을 소비한다.
    """
    return scheduler.get_card_retrievability(
        state.to_lib(), current_datetime=now or datetime.now(UTC)
    )
