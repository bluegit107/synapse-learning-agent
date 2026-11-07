"""0020 사고 토큰 기록(0.7) — llm_calls.reasoning_tokens. completion_tokens에 이미 포함된 몫을 따로 남겨
사고가 켜져 과금되는지 데이터로 본다. 공급자가 알려 주지 않으면 비운다.

Revision ID: 0020
Revises: 0019
"""
import sqlalchemy as sa

from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("llm_calls", sa.Column("reasoning_tokens", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("llm_calls", "reasoning_tokens")
