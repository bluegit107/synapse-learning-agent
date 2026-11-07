"""0019 호출 비용 계량(0.6) — llm_calls에 호출 시점 비용과 어느 문서·질문 실행의 호출인지 남긴다.

- cost_usd: 기록할 때의 단가표(Settings.llm_prices)로 계산한 값. 단가가 나중에 바뀌어도 그때의 비용이 남는다.
  토큰을 모르는 호출(실패·재랭커·웹 검색)은 비운다. 이 마이그레이션 전 행은 비워 둔다(소급 계산하지 않는다).
- source_id: 문서 처리 중의 호출. 문서를 지워도 비용 기록은 남게 SET NULL.
- run_id: 학습 도우미 실행(assistant_runs.id) 중의 호출. 외래 키를 걸지 않는다 — 실행 행은 실행이 끝날 때 쓰이고
  그 저장이 실패해도 답은 나가므로(agents/run_log.save), 호출 행이 먼저 커밋되거나 실행 행이 없을 수 있다.

Revision ID: 0019
Revises: 0018
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("llm_calls", sa.Column("cost_usd", sa.Numeric(12, 6), nullable=True))
    op.add_column("llm_calls", sa.Column(
        "source_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("source_documents.id", ondelete="SET NULL"), nullable=True,
    ))
    op.add_column("llm_calls", sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_index("ix_llm_calls_source", "llm_calls", ["source_id"])
    op.create_index("ix_llm_calls_run", "llm_calls", ["run_id"])


def downgrade() -> None:
    op.drop_index("ix_llm_calls_run", table_name="llm_calls")
    op.drop_index("ix_llm_calls_source", table_name="llm_calls")
    op.drop_column("llm_calls", "run_id")
    op.drop_column("llm_calls", "source_id")
    op.drop_column("llm_calls", "cost_usd")
