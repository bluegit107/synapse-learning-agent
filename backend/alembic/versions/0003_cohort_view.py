"""0003 cohort_card_snapshot view

 — node_metrics(community/degree)와 fsrs_service(R)를 잇는 조인 뷰.
core/cohort.py가 이 뷰의 조회 결과를 소비한다. ORM 메타데이터로 표현되지 않는 뷰라 여기서
직접 만든다(0001의 tsv 생성 컬럼/HNSW 인덱스와 같은 패턴).

Revision ID: 0003
Revises: 0002
"""
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 원안은 마지막 컬럼을 c.user_id로 뒀는데, LEFT JOIN cards라 카드가 없는
    # 엔티티는 c.user_id가 NULL이 된다 — "카드 없는 엔티티도 코호트에 나와야 한다"는 그 문서
    # 자신의 설계 의도와 정면으로 어긋난다(WHERE user_id = :user_id로 필터링하면 다 빠진다).
    # e.user_id(항상 NOT NULL)를 쓰도록 고쳤다.
    op.execute("""
    CREATE VIEW cohort_card_snapshot AS
    SELECT
      nm.community,
      e.id            AS entity_id,
      e.name          AS entity_name,
      e.user_id       AS user_id,
      nm.degree,
      nm.pagerank,
      ad.id           AS atomic_id,
      c.id            AS card_id,
      c.stability, c.difficulty, c.state, c.last_review, c.due
    FROM node_metrics nm
    JOIN entities e            ON e.id = nm.node_id AND nm.node_kind = 'entity'
    LEFT JOIN mentions m       ON m.entity_id = e.id
    LEFT JOIN atomic_documents ad ON ad.id = m.atomic_id
    LEFT JOIN cards c          ON c.atomic_id = ad.id AND c.user_id = e.user_id
    """)


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS cohort_card_snapshot")
