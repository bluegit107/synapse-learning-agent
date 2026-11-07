"""0011 학습 골격 — 문서를 한 번 전체로 읽고 세운 가르치는 구조. 문서당 한 행.

Revision ID: 0011
Revises: 0010
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "document_skeletons",
        sa.Column("source_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("source_documents.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("background", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("topics", postgresql.JSONB(), nullable=False),
        sa.Column("relations", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("dropped", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_document_skeletons_user", "document_skeletons", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_document_skeletons_user", table_name="document_skeletons")
    op.drop_table("document_skeletons")
