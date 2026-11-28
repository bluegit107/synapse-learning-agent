"""0030 이용 코드(2026-11-15) — 계정은 누구나 만들고, 기능은 코드를 등록한 계정만 쓴다.

access_codes(개발자가 발급, 해시만 저장) · access_grants(계정의 이용 권한) · user_settings.requested_plan(고른 요금제).
이 마이그레이션 전에 있던 계정에는 기한 없는 권한(source=legacy)을 준다 — 쓰던 계정이 잠기지 않게.

Revision ID: 0030
Revises: 0029
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "access_codes",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("code_hash", sa.CHAR(64), nullable=False, unique=True),
        sa.Column("hint", sa.String(8), nullable=False),
        sa.Column("plan", sa.String(16), nullable=False, server_default="beta"),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("max_uses", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("used_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("grant_days", sa.Integer(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("max_uses >= 1 AND used_count >= 0 AND used_count <= max_uses", name="ck_access_codes_uses"),
    )
    op.create_table(
        "access_grants",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("code_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("access_codes.id", ondelete="SET NULL"), nullable=True),
        sa.Column("plan", sa.String(16), nullable=False),
        sa.Column("source", sa.String(16), nullable=False, server_default="code"),
        sa.Column("granted_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("user_id", "code_id", name="uq_access_grants_user_code"),
    )
    op.create_index("ix_access_grants_user", "access_grants", ["user_id"])
    op.add_column("user_settings", sa.Column("requested_plan", sa.String(16), nullable=True))
    op.execute(
        "INSERT INTO access_grants (id, user_id, plan, source) "
        "SELECT gen_random_uuid(), id, 'beta', 'legacy' FROM users"
    )


def downgrade() -> None:
    op.drop_column("user_settings", "requested_plan")
    op.drop_index("ix_access_grants_user", table_name="access_grants")
    op.drop_table("access_grants")
    op.drop_table("access_codes")
