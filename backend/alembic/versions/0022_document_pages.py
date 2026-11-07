"""0022 쪽 비전 전사 캐시(2026-10-28).

- document_pages: 쪽 진단(core/page_diagnosis)이 고른 쪽을 vision 역할로 다시 읽은 결과. (문서, 쪽)마다 한 행.
  문서를 지우면 같이 지운다. 다시 처리·재개해도 이미 읽은 쪽은 다시 부르지 않는다(과금 1회).

Revision ID: 0022
Revises: 0021
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "document_pages",
        sa.Column("source_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("source_documents.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("page", sa.Integer(), primary_key=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("text_md", sa.Text(), nullable=False),
        sa.Column("figures", postgresql.JSONB(), server_default="[]", nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("document_pages")
