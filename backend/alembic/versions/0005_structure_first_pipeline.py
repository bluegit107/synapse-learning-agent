"""0005 구조 우선 + 승격 게이트 파이프라인 (~0027)

- source_documents: stage/progress/estimate/warning/promotion_threshold
- document_sections(신규): 원문 목차 = 계층 L1/L2
- atomic_documents: section_id, function_tag
- concept_candidates(신규): 후보 개념 집계와 승격 결과
- entities.norm_key (+ 기존 행 백필), relations.direction_check, cards.display_translation

Revision ID: 0005
Revises: 0004
"""
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("source_documents", sa.Column("stage", sa.String(16), nullable=True))
    op.add_column("source_documents", sa.Column("progress", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")))
    op.add_column("source_documents", sa.Column("estimate", JSONB, nullable=True))
    op.add_column("source_documents", sa.Column("warning", sa.Text, nullable=True))
    op.add_column("source_documents", sa.Column("promotion_threshold", sa.Integer, nullable=True))
    # status 길이 16은 awaiting_confirmation(21자)을 못 담는다
    op.alter_column("source_documents", "status", type_=sa.String(32))

    op.create_table(
        "document_sections",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source_id", UUID(as_uuid=True), sa.ForeignKey("source_documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("parent_id", UUID(as_uuid=True), sa.ForeignKey("document_sections.id", ondelete="CASCADE"), nullable=True),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("level", sa.SmallInteger, nullable=False),
        sa.Column("order_in_source", sa.Integer, nullable=False),
        sa.Column("path", ARRAY(sa.Text), nullable=False),
        sa.UniqueConstraint("source_id", "order_in_source", name="uq_section_source_order"),
    )
    op.create_index("ix_sections_user_source", "document_sections", ["user_id", "source_id"])

    op.add_column("atomic_documents", sa.Column(
        "section_id", UUID(as_uuid=True), sa.ForeignKey("document_sections.id", ondelete="SET NULL"), nullable=True,
    ))
    op.add_column("atomic_documents", sa.Column("function_tag", sa.String(16), nullable=True))

    op.add_column("entities", sa.Column("norm_key", sa.Text, nullable=True))
    op.create_index("ix_entities_user_norm", "entities", ["user_id", "norm_key"])

    op.create_table(
        "concept_candidates",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("norm_key", sa.Text, nullable=False),
        sa.Column("display", sa.Text, nullable=False),
        sa.Column("atomic_ids", ARRAY(UUID(as_uuid=True)), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("in_heading", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("pinned", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("entity_id", UUID(as_uuid=True), sa.ForeignKey("entities.id", ondelete="SET NULL"), nullable=True),
        sa.Column("promoted_reason", sa.String(16), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("user_id", "norm_key", name="uq_candidate_user_key"),
    )
    op.create_index("ix_concept_candidates_user_id", "concept_candidates", ["user_id"])

    op.add_column("relations", sa.Column("direction_check", sa.String(16), nullable=True))
    op.add_column("cards", sa.Column("display_translation", JSONB, nullable=True))

    # 기존 엔티티의 정규화 키 백필 — 새 승격 개념이 표기만 다른 기존 엔티티를 찾을 수 있게.
    # 앱 코드의 규칙(core/normalize)을 그대로 써야 키가 일치한다.
    from app.core.normalize import norm_key

    conn = op.get_bind()
    rows = conn.execute(sa.text("SELECT id, name FROM entities")).all()
    for entity_id, name in rows:
        conn.execute(sa.text("UPDATE entities SET norm_key = :k WHERE id = :i"), {"k": norm_key(name), "i": entity_id})


def downgrade() -> None:
    op.drop_column("cards", "display_translation")
    op.drop_column("relations", "direction_check")
    op.drop_index("ix_concept_candidates_user_id", table_name="concept_candidates")
    op.drop_table("concept_candidates")
    op.drop_index("ix_entities_user_norm", table_name="entities")
    op.drop_column("entities", "norm_key")
    op.drop_column("atomic_documents", "function_tag")
    op.drop_column("atomic_documents", "section_id")
    op.drop_index("ix_sections_user_source", table_name="document_sections")
    op.drop_table("document_sections")
    op.alter_column("source_documents", "status", type_=sa.String(16))
    for col in ("promotion_threshold", "warning", "estimate", "progress", "stage"):
        op.drop_column("source_documents", col)
