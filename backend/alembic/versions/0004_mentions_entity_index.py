"""0004 mentions.entity_id index

세션 종료 전 기술 리뷰에서 발견: mentions의 PK는 (atomic_id, entity_id) 복합키뿐이라
entity_id만으로 찾는 조회(엔티티 → 언급된 원자문서)는 이 인덱스를 효율적으로 못 쓴다.
그런데 정확히 이 방향의 조회가 이미 두 군데서 매번 일어난다:

  - cohort_card_snapshot 뷰: LEFT JOIN mentions m ON m.entity_id = e.id
  - agents/_retrieval.graph_search: 2-hop CTE 결과(엔티티) → 언급된 원자문서

그래프 시각화(전체 탐색 뷰)도 같은 방향(엔티티 → 원자문서) 순회를 훨씬 큰 규모로
반복하게 되므로, 지금 인덱스를 안 넣어두면 그때 가서 병목이 된다. 지금은 데이터가 작아
체감이 안 될 뿐이다.

Revision ID: 0004
Revises: 0003
"""
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE INDEX ix_mentions_entity_id ON mentions (entity_id)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_mentions_entity_id")
