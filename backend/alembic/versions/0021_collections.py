"""0021 자료 묶음(2026-10-25) — 과목·프로젝트처럼 연관된 자료를 폴더형으로 묶는다(자료 하나 = 묶음 하나).

- collections: 사용자의 묶음(이름·순서). 사용자를 지우면 같이 지운다.
- source_documents.collection_id: 묶음을 지우면 자료는 '미분류'(NULL)로 남는다 — 자료·카드·복습 기록은 지우지 않는다.

Revision ID: 0021
Revises: 0020
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "collections",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_collections_user_position", "collections", ["user_id", "position"])
    op.add_column("source_documents", sa.Column(
        "collection_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("collections.id", ondelete="SET NULL"), nullable=True,
    ))
    op.create_index("ix_source_documents_collection", "source_documents", ["collection_id"])


def downgrade() -> None:
    op.drop_index("ix_source_documents_collection", table_name="source_documents")
    op.drop_column("source_documents", "collection_id")
    op.drop_index("ix_collections_user_position", table_name="collections")
    op.drop_table("collections")
