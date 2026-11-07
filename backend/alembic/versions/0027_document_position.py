"""0027 노트북 안 자료 순서(2026-11-01) — 끌어서 정한 순서. 없으면 올린 순서.

Revision ID: 0027
Revises: 0026
"""
import sqlalchemy as sa

from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("source_documents", sa.Column("position", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("source_documents", "position")
