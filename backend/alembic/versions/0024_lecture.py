"""0024 노트북 수업 화면(2026-10-31) — 녹음·전사 조각·원문 위 필기·쪽 메모, 자료 주차.

- recordings / transcript_segments: 노트북(묶음)마다 수업 녹음, 조각마다 전사 글(오디오 원본은 아직 저장하지 않는다).
- ink_pages: 사용자·자료·쪽마다 필기 획(JSON, 쪽 크기 기준 0~1 좌표). 원본 PDF는 바꾸지 않는다.
- page_notes: 쪽 위 메모(사용자 또는 녹음을 보고 도우미가 붙인 것).
- source_documents.week: 노트북 안 주차(선택).

Revision ID: 0024
Revises: 0023
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)


def _pk() -> sa.Column:
    return sa.Column("id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _user() -> sa.Column:
    return sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)


def upgrade() -> None:
    op.add_column("source_documents", sa.Column("week", sa.Integer(), nullable=True))
    op.create_table(
        "recordings", _pk(), _user(),
        sa.Column("collection_id", UUID, sa.ForeignKey("collections.id", ondelete="SET NULL"), nullable=True),
        sa.Column("source_id", UUID, sa.ForeignKey("source_documents.id", ondelete="SET NULL"), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default="recording", nullable=False),
        sa.Column("duration_ms", sa.Integer(), server_default="0", nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_recordings_user_collection", "recordings", ["user_id", "collection_id"])
    op.create_table(
        "transcript_segments", _pk(),
        sa.Column("recording_id", UUID, sa.ForeignKey("recordings.id", ondelete="CASCADE"), nullable=False),
        _user(),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("t_start_ms", sa.Integer(), nullable=False),
        sa.Column("t_end_ms", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("page", sa.Integer(), nullable=True),
        sa.UniqueConstraint("recording_id", "seq", name="uq_segment_recording_seq"),
    )
    op.create_table(
        "ink_pages",
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("source_id", UUID, sa.ForeignKey("source_documents.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("page", sa.Integer(), primary_key=True),
        sa.Column("strokes", postgresql.JSONB(), server_default="[]", nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_table(
        "page_notes", _pk(), _user(),
        sa.Column("source_id", UUID, sa.ForeignKey("source_documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("page", sa.Integer(), nullable=False),
        sa.Column("x", sa.Float(), nullable=False),
        sa.Column("y", sa.Float(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), server_default="user", nullable=False),
        sa.Column("recording_id", UUID, sa.ForeignKey("recordings.id", ondelete="SET NULL"), nullable=True),
        sa.Column("t_ms", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_page_notes_user_source_page", "page_notes", ["user_id", "source_id", "page"])


def downgrade() -> None:
    op.drop_index("ix_page_notes_user_source_page", table_name="page_notes")
    op.drop_table("page_notes")
    op.drop_table("ink_pages")
    op.drop_table("transcript_segments")
    op.drop_index("ix_recordings_user_collection", table_name="recordings")
    op.drop_table("recordings")
    op.drop_column("source_documents", "week")
