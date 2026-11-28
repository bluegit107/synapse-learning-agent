"""0035 모의고사(2026-11-28, 최종 개선 P0-3) — 족보(선택)·출제 경향 메모(선택)로 분석한 스타일대로 노트북 자료에서 만든 시험지.

족보 파일과 그 글은 저장하지 않는다(스타일 분석 결과만 style에). 문항은 근거 원자문서 하나, 서술형은 채점 기준(rubric).

Revision ID: 0035
Revises: 0034
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "mock_exams",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", pg.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("collection_id", pg.UUID(as_uuid=True), sa.ForeignKey("collections.id", ondelete="CASCADE"), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("style", pg.JSONB(), nullable=False, server_default="{}"),
        sa.Column("hint", sa.Text(), nullable=True),
        sa.Column("from_past", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("time_limit_min", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_mock_exams_user_collection", "mock_exams", ["user_id", "collection_id"])
    op.create_table(
        "mock_exam_items",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("exam_id", pg.UUID(as_uuid=True), sa.ForeignKey("mock_exams.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", pg.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(8), nullable=False),
        sa.Column("atomic_id", pg.UUID(as_uuid=True), sa.ForeignKey("atomic_documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("choices", pg.JSONB(), nullable=False, server_default="[]"),
        sa.Column("answer_index", sa.Integer(), nullable=True),
        sa.Column("answer", sa.Text(), nullable=False, server_default=""),
        sa.Column("accept", pg.JSONB(), nullable=False, server_default="[]"),
        sa.Column("rubric", pg.JSONB(), nullable=False, server_default="[]"),
        sa.Column("explanation", sa.Text(), nullable=False, server_default=""),
    )
    op.create_index("ix_mock_exam_items_exam", "mock_exam_items", ["exam_id", "position"])
    op.create_table(
        "mock_exam_attempts",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("exam_id", pg.UUID(as_uuid=True), sa.ForeignKey("mock_exams.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", pg.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("answers", pg.JSONB(), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("total", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_mock_exam_attempts_exam", "mock_exam_attempts", ["exam_id"])


def downgrade() -> None:
    op.drop_table("mock_exam_attempts")
    op.drop_table("mock_exam_items")
    op.drop_table("mock_exams")
