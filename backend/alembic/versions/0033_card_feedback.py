"""0033 카드 👍/👎(2026-11-21) — 카드가 공부에 도움이 되는지 사용자가 한 번 눌러 남긴다.

cards.feedback = 1(👍) | -1(👎) | NULL, feedback_reason = 👎일 때 이유 하나(too_easy·too_hard·ambiguous·off_material).
카드마다 마지막 판단만 남긴다(다시 누르면 바뀐다). 문서별 품질 측정값(👎 비율·이유, 첫 시도 정답률)이 이것과 review_logs를 읽는다.

Revision ID: 0033
Revises: 0032
"""
import sqlalchemy as sa

from alembic import op

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("cards", sa.Column("feedback", sa.SmallInteger(), nullable=True))
    op.add_column("cards", sa.Column("feedback_reason", sa.String(16), nullable=True))
    op.add_column("cards", sa.Column("feedback_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("cards", "feedback_at")
    op.drop_column("cards", "feedback_reason")
    op.drop_column("cards", "feedback")
