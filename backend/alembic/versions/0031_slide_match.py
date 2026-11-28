"""0031 슬라이드 맞추기(2026-11-21, DECISIONS 0053) — 녹음 조각이 가리키는 쪽을 말 내용으로 찾는다.

transcript_segments.source_id·page_by: 조각이 가리키는 자료와 그 쪽을 정한 근거(speech = 말로 찾음 · view = 보던 쪽).
이전 조각은 recordings.source_id의 보던 쪽이었다 — source_id는 녹음의 자료로 채우고 page_by는 view.
recordings.slide_state: 쪽 확률(core/slide_match) — {"source_id": …, "belief": [...]}.

Revision ID: 0031
Revises: 0030
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("transcript_segments", sa.Column(
        "source_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("source_documents.id", ondelete="SET NULL"), nullable=True))
    op.add_column("transcript_segments", sa.Column("page_by", sa.String(8), nullable=True))
    op.add_column("recordings", sa.Column("slide_state", postgresql.JSONB(), nullable=True))
    op.execute("""
        UPDATE transcript_segments t SET source_id = r.source_id, page_by = 'view'
        FROM recordings r WHERE r.id = t.recording_id AND t.page IS NOT NULL AND r.source_id IS NOT NULL
    """)


def downgrade() -> None:
    op.drop_column("recordings", "slide_state")
    op.drop_column("transcript_segments", "page_by")
    op.drop_column("transcript_segments", "source_id")
