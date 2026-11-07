"""0029 개념의 쉬운 설명(2026-11-01) — 개념을 처음 열 때 화면 언어로 만들어 두고 다시 쓴다.

Revision ID: 0029
Revises: 0028
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "concept_explanations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("entity_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("entities.id", ondelete="CASCADE"), nullable=False),
        sa.Column("lang", sa.String(8), nullable=False),
        sa.Column("sentences", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("user_id", "entity_id", "lang", name="uq_concept_explanations_user_entity_lang"),
    )


def downgrade() -> None:
    op.drop_table("concept_explanations")
