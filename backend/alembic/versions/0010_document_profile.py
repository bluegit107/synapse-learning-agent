"""0010 자료 유형(학습 도메인 프로필) — 결정적 신호로 자동 판별, 사용자가 바꿀 수 있다.

Revision ID: 0010
Revises: 0009
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("source_documents", sa.Column("profile", sa.Text(), nullable=True))
    op.add_column("source_documents", sa.Column("profile_confidence", sa.Float(), nullable=True))
    op.add_column("source_documents", sa.Column("profile_source", sa.Text(), nullable=True))
    op.add_column("source_documents", sa.Column("profile_signals", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    for c in ("profile_signals", "profile_source", "profile_confidence", "profile"):
        op.drop_column("source_documents", c)
