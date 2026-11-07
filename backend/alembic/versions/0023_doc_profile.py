"""0023 문서 프로필(2026-10-28).

- source_documents.doc_profile: 분야·수준·대상·가르치는 방식·용어집·학습 목표(JSON). LLM 1회(judge)로 만들고
  이후 분해·골격·관계·카드 프롬프트에 짧게 넣는다. 처리 전·옛 문서는 NULL(프롬프트가 예전과 같다).

Revision ID: 0023
Revises: 0022
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("source_documents", sa.Column("doc_profile", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("source_documents", "doc_profile")
