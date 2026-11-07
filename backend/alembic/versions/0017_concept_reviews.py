"""0017 개념 검수(시연 계획) — 사람이 고친 골격의 감사 기록 + 골격 덮어쓰기 방지 표시.

Revision ID: 0017
Revises: 0016
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("document_skeletons", sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "concept_reviews",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("source_documents.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("cid", sa.String(16), nullable=False),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("before", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("after", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_concept_reviews_source", "concept_reviews", ["source_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_concept_reviews_source", table_name="concept_reviews")
    op.drop_table("concept_reviews")
    op.drop_column("document_skeletons", "reviewed_at")
