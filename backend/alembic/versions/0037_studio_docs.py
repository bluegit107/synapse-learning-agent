"""0037 스튜디오 결과물(2026-11-28, -7) — 학습 가이드·브리핑·인포그래픽·오디오 개요·영상 개요. 화면 배치용 mock을 대체.

content = {sections: [{heading, lines: [{text, label?, speaker?, atomic_id?}]}], dropped: n} — 자료 문장은 인용 검증 통과분만.

Revision ID: 0037
Revises: 0036
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

from alembic import op

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "studio_docs",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", pg.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("collection_id", pg.UUID(as_uuid=True), sa.ForeignKey("collections.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("content", pg.JSONB(), nullable=False, server_default="{}"),
        sa.Column("model", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_studio_docs_user_collection", "studio_docs", ["user_id", "collection_id"])


def downgrade() -> None:
    op.drop_table("studio_docs")
