"""0007 할 일·마일스톤

- milestones(신규): 특정 날의 사건(시험·마감·발표·목표). source_ids = 연결 문서(시험 범위) → 학습 준비도
- tasks(신규): 칸반 상태·우선순위·시작/마감일·분수 인덱스 순서·태그·체크리스트·반복·마일스톤/문서/개념 연결

Revision ID: 0007
Revises: 0006
"""
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "milestones",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("kind", sa.String(16), nullable=False, server_default="event"),
        sa.Column("date", sa.Date, nullable=False),
        sa.Column("notes", sa.Text, nullable=True),
        sa.Column("source_ids", ARRAY(UUID(as_uuid=True)), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_milestones_user_date", "milestones", ["user_id", "date"])

    op.create_table(
        "tasks",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("notes", sa.Text, nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="todo"),
        sa.Column("priority", sa.SmallInteger, nullable=False, server_default="0"),
        sa.Column("start_date", sa.Date, nullable=True),
        sa.Column("due_date", sa.Date, nullable=True),
        sa.Column("due_time", sa.Time, nullable=True),
        sa.Column("position", sa.Float, nullable=False),
        sa.Column("tags", ARRAY(sa.Text), nullable=False, server_default="{}"),
        sa.Column("checklist", JSONB, nullable=False, server_default="[]"),
        sa.Column("recurrence", sa.String(16), nullable=True),
        sa.Column("milestone_id", UUID(as_uuid=True), sa.ForeignKey("milestones.id", ondelete="SET NULL"), nullable=True),
        sa.Column("source_id", UUID(as_uuid=True), sa.ForeignKey("source_documents.id", ondelete="SET NULL"), nullable=True),
        sa.Column("entity_id", UUID(as_uuid=True), sa.ForeignKey("entities.id", ondelete="SET NULL"), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_tasks_user_status_pos", "tasks", ["user_id", "status", "position"])
    op.create_index("ix_tasks_user_due", "tasks", ["user_id", "due_date"])


def downgrade() -> None:
    op.drop_index("ix_tasks_user_due", table_name="tasks")
    op.drop_index("ix_tasks_user_status_pos", table_name="tasks")
    op.drop_table("tasks")
    op.drop_index("ix_milestones_user_date", table_name="milestones")
    op.drop_table("milestones")
