"""0002 observability tables + lang columns

: llm_calls/agent_traces를 관측성 목적으로 지금 만든다
— 나중에 추가하면 그 이전 구간의 비교 데이터가 없다. lang 컬럼은 언어 감지 스텝의
저장소이며, 신뢰도가 낮으면 NULL로 남겨 언어 무관 경로(dense만)로 처리한다.

DDL은 app/models.py 메타데이터에서 생성했으므로 ORM과 어긋나지 않는다. 검증: tests/test_models_ddl.py

Revision ID: 0002
Revises: 0001
"""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    CREATE TABLE llm_calls (
    	id UUID NOT NULL,
    	user_id UUID,
    	agent TEXT NOT NULL,
    	purpose TEXT NOT NULL,
    	model TEXT NOT NULL,
    	prompt_version TEXT,
    	prompt_tokens INTEGER,
    	completion_tokens INTEGER,
    	latency_ms INTEGER,
    	attempts INTEGER NOT NULL,
    	ok BOOLEAN NOT NULL,
    	error TEXT,
    	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    	PRIMARY KEY (id),
    	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE SET NULL
    )
    """)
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
    op.execute("CREATE INDEX ix_llm_calls_user_created ON llm_calls (user_id, created_at)")
    op.execute("CREATE INDEX ix_llm_calls_agent_purpose_created ON llm_calls (agent, purpose, created_at)")
    op.execute("CREATE INDEX ix_agent_traces_run_step ON agent_traces (run_id, step)")
    op.execute("CREATE INDEX ix_agent_traces_user_id ON agent_traces (user_id)")

    # 다국어: 문서/엔티티 언어 저장
    op.execute("ALTER TABLE source_documents ADD COLUMN lang CHAR(2)")
    op.execute("ALTER TABLE atomic_documents ADD COLUMN lang CHAR(2)")
    op.execute("ALTER TABLE entities ADD COLUMN lang CHAR(2)")
    op.execute("ALTER TABLE entities ADD COLUMN canonical_id UUID REFERENCES entities(id)")


def downgrade() -> None:
    op.execute("ALTER TABLE entities DROP COLUMN canonical_id")
    op.execute("ALTER TABLE entities DROP COLUMN lang")
    op.execute("ALTER TABLE atomic_documents DROP COLUMN lang")
    op.execute("ALTER TABLE source_documents DROP COLUMN lang")
    op.execute("DROP TABLE IF EXISTS agent_traces CASCADE")
    op.execute("DROP TABLE IF EXISTS llm_calls CASCADE")
