"""0025 스튜디오 퀴즈(2026-10-31) — 누르면 만드는 객관식 퀴즈. FSRS 카드와 따로(NotebookLM의 퀴즈·플래시카드 분리).

- quizzes: 노트북(묶음)마다 만든 퀴즈 한 벌.
- quiz_items: 문항(풀이 먼저 확정한 객관식, 근거 원자문서). reused_from = 지난 퀴즈에서 틀린 문항을 다시 쓴 것(생성 비용 0).
- quiz_attempts: 풀이 기록(문항별 고른 보기, -1 = 모르겠음).

Revision ID: 0025
Revises: 0024
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)


def _pk() -> sa.Column:
    return sa.Column("id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _user() -> sa.Column:
    return sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)


def upgrade() -> None:
    op.create_table(
        "quizzes", _pk(), _user(),
        sa.Column("collection_id", UUID, sa.ForeignKey("collections.id", ondelete="CASCADE"), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("focus", sa.Text(), server_default="all", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_quizzes_user_collection", "quizzes", ["user_id", "collection_id"])
    op.create_table(
        "quiz_items", _pk(),
        sa.Column("quiz_id", UUID, sa.ForeignKey("quizzes.id", ondelete="CASCADE"), nullable=False),
        _user(),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("atomic_id", UUID, sa.ForeignKey("atomic_documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("choices", postgresql.JSONB(), nullable=False),
        sa.Column("answer_index", sa.Integer(), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("reused_from", UUID, sa.ForeignKey("quiz_items.id", ondelete="SET NULL"), nullable=True),
    )
    op.create_index("ix_quiz_items_quiz", "quiz_items", ["quiz_id", "position"])
    op.create_table(
        "quiz_attempts", _pk(), _user(),
        sa.Column("quiz_id", UUID, sa.ForeignKey("quizzes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("answers", postgresql.JSONB(), nullable=False),
        sa.Column("correct", sa.Integer(), nullable=False),
        sa.Column("total", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_quiz_attempts_quiz", "quiz_attempts", ["quiz_id"])


def downgrade() -> None:
    op.drop_table("quiz_attempts")
    op.drop_table("quiz_items")
    op.drop_table("quizzes")
