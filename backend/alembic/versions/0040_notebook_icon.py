"""0040 노트북 아이콘(2026-11-30) — 첫 글자 대신 라인 아이콘. 비우면(NULL) 화면이 이름 키워드로 고른다(코드 규칙, 비용 0),
사용자가 고르면 그 값을 저장한다. 값은 화면의 아이콘 이름(영문 소문자·줄표)만 받는다.

Revision ID: 0040
Revises: 0039
"""
import sqlalchemy as sa

from alembic import op

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("collections", sa.Column("icon", sa.String(32), nullable=True))


def downgrade() -> None:
    op.drop_column("collections", "icon")
