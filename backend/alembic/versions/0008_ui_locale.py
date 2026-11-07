"""0008 화면 언어 — user_settings.ui_locale(ko|en). 프로필에서 바꾸고 기기를 바꿔도 따라간다.

Revision ID: 0008
Revises: 0007
"""
import sqlalchemy as sa

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("user_settings", sa.Column("ui_locale", sa.String(8), nullable=False, server_default="ko"))


def downgrade() -> None:
    op.drop_column("user_settings", "ui_locale")
