"""0026 수업 정보(2026-10-31) — 녹음·공지에서 뽑은 과제·시험·공지·교수님 팁·일정 변경. 원문 개념 설명과 따로 관리한다.

로비 도우미는 자료 원문 대신 이것(과 일정·복습·퀴즈 기록)을 본다. 같은 과제가 다시 언급되면 새 항목이 아니라 같은 항목을 고치고
history에 이전 내용을 남긴다. 근거 말(quote)은 녹음에 있는 말이어야 한다(lecture.quote_in).

Revision ID: 0026
Revises: 0025
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "course_items",
        sa.Column("id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("collection_id", UUID, sa.ForeignKey("collections.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("detail", sa.Text(), server_default="", nullable=False),
        sa.Column("due_text", sa.Text(), nullable=True),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("quote", sa.Text(), nullable=False),
        sa.Column("origin", sa.Text(), server_default="recording", nullable=False),
        sa.Column("recording_id", UUID, sa.ForeignKey("recordings.id", ondelete="SET NULL"), nullable=True),
        sa.Column("t_ms", sa.Integer(), nullable=True),
        sa.Column("page", sa.Integer(), nullable=True),
        sa.Column("said_on", sa.Date(), nullable=True),
        sa.Column("history", postgresql.JSONB(), server_default="[]", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_course_items_user_collection", "course_items", ["user_id", "collection_id"])
    op.add_column("recordings", sa.Column("course_info_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("recordings", "course_info_at")
    op.drop_table("course_items")
