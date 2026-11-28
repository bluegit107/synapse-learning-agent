"""0032 카드가 묻는 개념(2026-11-21, DECISIONS 0054) — cards.entity_id. 카드↔개념을 mentions(원자문서↔개념)로 잇지 않는다.

예전에는 카드를 원자문서마다 만들고 개념과는 mentions로만 이어서, 원자문서 하나가 개념 여럿을 언급하면 카드가 그 개념들에 다 걸리고
근거 원자문서에 카드가 없으면 개념이 '미학습'으로 남았다. 이제 카드는 개념마다 만들고(agents/cards) 그 개념을 직접 가리킨다.

- 기존 카드 채우기: 그 카드의 원자문서를 근거로 가진 지도 개념 중 근거 순위가 가장 앞인 것 → 없으면 mentions 중 첫 개념.
  둘 다 없으면 NULL(언어 표현 문서 카드). 복습 기록(FSRS)은 그대로다 — 카드 행을 지우지 않는다.
- 개념을 지우면 카드는 남고 entity_id만 비운다(SET NULL) — 개념 검수로 이름을 바꾸거나 뺄 때 복습 기록을 잃지 않게.
- cohort_card_snapshot 뷰: 개념 → 카드를 c.entity_id로(예전 개념 → mentions → 원자문서 → 카드).

Revision ID: 0032
Revises: 0031
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None

VIEW_BY_ENTITY = """
CREATE VIEW cohort_card_snapshot AS
SELECT
  nm.community,
  e.id            AS entity_id,
  e.name          AS entity_name,
  e.user_id       AS user_id,
  nm.degree,
  nm.pagerank,
  c.atomic_id     AS atomic_id,
  c.id            AS card_id,
  c.stability, c.difficulty, c.state, c.last_review, c.due
FROM node_metrics nm
JOIN entities e   ON e.id = nm.node_id AND nm.node_kind = 'entity'
LEFT JOIN cards c ON c.entity_id = e.id AND c.user_id = e.user_id
"""

VIEW_BY_MENTION = """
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
"""


def upgrade() -> None:
    op.add_column("cards", sa.Column("entity_id", postgresql.UUID(as_uuid=True),
                                     sa.ForeignKey("entities.id", ondelete="SET NULL"), nullable=True))
    op.create_index("ix_cards_entity", "cards", ["entity_id"])
    # 1) 지도 개념 중 이 카드의 원자문서를 근거로 가진 것, 근거 순위가 가장 앞인 것
    op.execute("""
    UPDATE cards c SET entity_id = x.eid FROM (
      SELECT DISTINCT ON (c2.id) c2.id AS cid, e.id AS eid
      FROM cards c2
      JOIN atomic_documents a ON a.id = c2.atomic_id
      JOIN document_skeletons k ON k.source_id = a.source_id AND k.mode = 'concepts'
      CROSS JOIN LATERAL jsonb_array_elements(k.topics) t
      CROSS JOIN LATERAL jsonb_array_elements(t->'concepts') con
      CROSS JOIN LATERAL jsonb_array_elements_text(con->'evidence_atomic_ids') WITH ORDINALITY ev(aid, pos)
      JOIN entities e ON e.id::text = con->>'entity_id' AND e.user_id = c2.user_id
      WHERE ev.aid = c2.atomic_id::text AND NOT coalesce((con->>'removed')::boolean, false)
      ORDER BY c2.id, ev.pos
    ) x WHERE c.id = x.cid
    """)
    # 2) 남은 카드는 mentions 중 첫 개념
    op.execute("""
    UPDATE cards c SET entity_id = (
      SELECT m.entity_id FROM mentions m JOIN entities e ON e.id = m.entity_id AND e.user_id = c.user_id
      WHERE m.atomic_id = c.atomic_id ORDER BY m.entity_id LIMIT 1)
    WHERE c.entity_id IS NULL
    """)
    op.execute("DROP VIEW IF EXISTS cohort_card_snapshot")
    op.execute(VIEW_BY_ENTITY)


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS cohort_card_snapshot")
    op.execute(VIEW_BY_MENTION)
    op.drop_index("ix_cards_entity", table_name="cards")
    op.drop_column("cards", "entity_id")
