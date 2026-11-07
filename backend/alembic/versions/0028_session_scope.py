"""0028 질문 세션의 자리(2026-11-01) — 로비·노트북·서재 대화를 나눠 다시 연다(새 화면에서 대화 내역이 안 보였다).

Revision ID: 0028
Revises: 0027
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("assistant_sessions", sa.Column("scope", sa.Text(), server_default="library", nullable=False))
    op.add_column("assistant_sessions", sa.Column("collection_id", postgresql.UUID(as_uuid=True),
                                                  sa.ForeignKey("collections.id", ondelete="SET NULL"), nullable=True))
    op.create_index("ix_assistant_sessions_user_scope", "assistant_sessions", ["user_id", "scope", "collection_id"])


def downgrade() -> None:
    op.drop_index("ix_assistant_sessions_user_scope", table_name="assistant_sessions")
    op.drop_column("assistant_sessions", "collection_id")
    op.drop_column("assistant_sessions", "scope")
