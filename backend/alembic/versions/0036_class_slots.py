"""0036 수업 시간표(2026-11-28, 로비 개편) — 요일·시각 → 노트북. 로비가 지금(또는 곧) 수업인 노트북을 맨 위에 띄운다.

Revision ID: 0036
Revises: 0035
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "class_slots",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", pg.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("collection_id", pg.UUID(as_uuid=True), sa.ForeignKey("collections.id", ondelete="CASCADE"), nullable=False),
        sa.Column("weekday", sa.SmallInteger(), nullable=False),
        sa.Column("start_time", sa.Time(), nullable=False),
        sa.Column("end_time", sa.Time(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("weekday BETWEEN 0 AND 6", name="ck_class_slots_weekday"),
        sa.CheckConstraint("start_time < end_time", name="ck_class_slots_order"),
    )
    op.create_index("ix_class_slots_user", "class_slots", ["user_id", "weekday"])


def downgrade() -> None:
    op.drop_table("class_slots")
