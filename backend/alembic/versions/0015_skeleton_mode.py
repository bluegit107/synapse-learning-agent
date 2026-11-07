"""0015 학습 구조 모드 — document_skeletons.mode: concepts | expressions(언어 습득형 워크플로).

Revision ID: 0015
Revises: 0014
"""
import sqlalchemy as sa

from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("document_skeletons", sa.Column("mode", sa.String(16), nullable=False, server_default="concepts"))


def downgrade() -> None:
    op.drop_column("document_skeletons", "mode")
