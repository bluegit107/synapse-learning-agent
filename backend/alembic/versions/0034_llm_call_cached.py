"""0034 캐시 읽기 토큰 기록(2026-11-21) — llm_calls.cached_tokens. prompt_tokens에 이미 포함된 몫 중 프롬프트 캐시에서 읽은 것.

비용(cost_usd)은 여전히 전부 정가로 센다(사용량 한도가 넉넉한 쪽) — 이 수는 실제 청구를 따로 셈하기 위한 관찰용
(구조 비교 벤치에서 정가 기준 차이가 실제 청구와 다를 수 있어서, talks/week16). 공급자가 알려 주지 않으면 비운다.

Revision ID: 0034
Revises: 0033
"""
import sqlalchemy as sa

from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("llm_calls", sa.Column("cached_tokens", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("llm_calls", "cached_tokens")
