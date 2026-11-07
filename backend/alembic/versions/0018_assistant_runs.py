"""0018 학습 도우미 실행 기록·질문 세션(시연 계획 ·B1) — 쓰이지 않던 agent_traces를 실행 단위 표로 바꾼다.

Revision ID: 0018
Revises: 0017
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 진단 에이전트용 걸음 표 — 한 번도 쓰이지 않았다(걸음은 tool_calls가 맡는다). 행이 있으면 지우지 않고 멈춘다
    op.execute("""
    DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM agent_traces LIMIT 1) THEN
        RAISE EXCEPTION 'agent_traces에 행이 있다 — 0018은 빈 표만 지운다';
      END IF;
    END $$;
    """)
    op.drop_table("agent_traces")
    op.create_table(
        "assistant_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_assistant_sessions_user_updated", "assistant_sessions", ["user_id", "updated_at"])
    op.create_table(
        "assistant_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("session_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("assistant_sessions.id", ondelete="CASCADE"),
                  nullable=True),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("answer", sa.Text(), nullable=True),
        sa.Column("grounded", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("stop_reason", sa.String(16), nullable=False),
        sa.Column("steps", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("llm_calls", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("completion_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cost_usd", sa.Float(), nullable=False, server_default="0"),
        sa.Column("models", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("evidence", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("rejected", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("response", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("latency_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_assistant_runs_user_created", "assistant_runs", ["user_id", "created_at"])
    op.create_index("ix_assistant_runs_session", "assistant_runs", ["session_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_assistant_runs_session", table_name="assistant_runs")
    op.drop_index("ix_assistant_runs_user_created", table_name="assistant_runs")
    op.drop_table("assistant_runs")
    op.drop_index("ix_assistant_sessions_user_updated", table_name="assistant_sessions")
    op.drop_table("assistant_sessions")
    op.execute("""
    CREATE TABLE agent_traces (
        id UUID NOT NULL,
        run_id UUID NOT NULL,
        user_id UUID NOT NULL,
        agent TEXT NOT NULL,
        step INTEGER NOT NULL,
        thought TEXT,
        action TEXT,
        action_input JSONB,
        observation JSONB,
        created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        PRIMARY KEY (id),
        FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
    )
    """)
    op.execute("CREATE INDEX ix_agent_traces_run_step ON agent_traces (run_id, step)")
    op.execute("CREATE INDEX ix_agent_traces_user_id ON agent_traces (user_id)")
