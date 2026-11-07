"""0012 간선 등급 — strict(골격 관계) | relaxed(넓게 보기 보조) | NULL(이전 파이프라인 간선).

Revision ID: 0012
Revises: 0011
"""
import sqlalchemy as sa

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("relations", sa.Column("tier", sa.String(8), nullable=True))


def downgrade() -> None:
    op.drop_column("relations", "tier")
