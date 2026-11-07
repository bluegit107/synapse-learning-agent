"""0009 원문 쪽 앵커 — 원자문서·목차 → 원본 PDF 쪽. 원문 뷰어가 그 쪽으로 데려간다.

기존 문서는 당시 devtools/backfill_anchors.py(지금은 삭제, git 기록)가 저장된 파일을 다시 파싱해 채웠다(LLM 없음).

Revision ID: 0009
Revises: 0008
"""
import sqlalchemy as sa

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("source_documents", sa.Column("page_count", sa.Integer(), nullable=True))
    op.add_column("atomic_documents", sa.Column("page_start", sa.Integer(), nullable=True))
    op.add_column("atomic_documents", sa.Column("page_end", sa.Integer(), nullable=True))
    op.add_column("atomic_documents", sa.Column("anchor_text", sa.Text(), nullable=True))
    op.add_column("document_sections", sa.Column("page", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("document_sections", "page")
    op.drop_column("atomic_documents", "anchor_text")
    op.drop_column("atomic_documents", "page_end")
    op.drop_column("atomic_documents", "page_start")
    op.drop_column("source_documents", "page_count")
