"""0016 조회 경로 인덱스 보강(코드 리뷰 2026-10-12).

Revision ID: 0016
Revises: 0015
"""
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

INDEXES = [
    ("ix_cards_atomic", "cards", ["atomic_id"]),
    ("ix_atomic_documents_source", "atomic_documents", ["source_id"]),
    ("ix_review_logs_card", "review_logs", ["card_id"]),
    ("ix_relations_evidence_atomic", "relations", ["evidence_atomic_id"]),
]


def upgrade() -> None:
    for name, table, cols in INDEXES:
        op.create_index(name, table, cols)


def downgrade() -> None:
    for name, table, _cols in reversed(INDEXES):
        op.drop_index(name, table_name=table)
