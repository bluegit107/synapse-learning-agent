"""0041 퀴즈 해설 확장(2026-11-30, 스튜디오 비교 품질 — docs/plans/studio-parity.md) — 보기마다 맞고 틀린 이유, 풀기 전 힌트.
예전 문항은 비어 있다(화면은 정답 풀이만 보인다).

Revision ID: 0041
Revises: 0040
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

from alembic import op

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("quiz_items", sa.Column("hint", sa.Text(), nullable=True))
    op.add_column("quiz_items", sa.Column("rationales", pg.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("quiz_items", "rationales")
    op.drop_column("quiz_items", "hint")
