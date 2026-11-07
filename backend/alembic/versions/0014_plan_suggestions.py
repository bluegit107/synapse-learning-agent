"""0014 제안 큐(0040) — 에이전트는 제안만, 확정은 사람. 할 일에 출처(origin·suggestion_id).

Revision ID: 0014
Revises: 0013
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "plan_suggestions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("ops", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("reason", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("citations", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_plan_suggestions_user_status", "plan_suggestions", ["user_id", "status"])
    op.add_column("tasks", sa.Column("origin", sa.String(8), nullable=False, server_default="user"))
    op.add_column("tasks", sa.Column("suggestion_id", postgresql.UUID(as_uuid=True),
                                     sa.ForeignKey("plan_suggestions.id", ondelete="SET NULL"), nullable=True))


def downgrade() -> None:
    op.drop_column("tasks", "suggestion_id")
    op.drop_column("tasks", "origin")
    op.drop_index("ix_plan_suggestions_user_status", table_name="plan_suggestions")
    op.drop_table("plan_suggestions")
