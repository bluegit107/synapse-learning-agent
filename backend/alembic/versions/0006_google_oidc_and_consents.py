"""0006 외부 인증(Google OIDC) + 제3자 전송 동의 기록

- users.password_hash NULL 허용(비밀번호 없는 외부 인증 계정), users.google_sub(고유)
- consents(신규): 동의 이력 — 수정하지 않고 쌓는다

Revision ID: 0006
Revises: 0005
"""
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("users", "password_hash", existing_type=sa.Text, nullable=True)
    op.add_column("users", sa.Column("google_sub", sa.Text, nullable=True))
    op.create_index("ix_users_google_sub", "users", ["google_sub"], unique=True)

    op.create_table(
        "consents",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("granted", sa.Boolean, nullable=False),
        sa.Column("version", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_consents_user_kind_created", "consents", ["user_id", "kind", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_consents_user_kind_created", table_name="consents")
    op.drop_table("consents")
    op.drop_index("ix_users_google_sub", table_name="users")
    op.drop_column("users", "google_sub")
    # 외부 인증 계정(비밀번호 NULL)이 있으면 NOT NULL로 되돌릴 수 없다 — 사용할 수 없는 해시 자리값을 넣는다
    op.execute("UPDATE users SET password_hash = '!disabled' WHERE password_hash IS NULL")
    op.alter_column("users", "password_hash", existing_type=sa.Text, nullable=False)
