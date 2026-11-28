"""0038 자료 유형을 공부 방식 4가지로(2026-11-28) — theory→concept, engineering·quantitative→procedure, history→memorize, language 그대로.

옛 하위 구분은 profile_signals.variant로 남긴다(개념 뽑기 프롬프트를 옛것 그대로 고르게 — core/skeleton.profile_module_key).

Revision ID: 0038
Revises: 0037
"""
from alembic import op

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None

_MAP = [("theory", "concept", None), ("engineering", "procedure", "code"), ("quantitative", "procedure", "math"),
        ("history", "memorize", "era")]


def upgrade() -> None:
    for old, new, variant in _MAP:
        if variant:
            op.execute(f"""UPDATE source_documents SET profile = '{new}',
                profile_signals = coalesce(profile_signals, '{{}}'::jsonb) || '{{"variant": "{variant}"}}'::jsonb
                WHERE profile = '{old}'""")
        else:
            op.execute(f"UPDATE source_documents SET profile = '{new}' WHERE profile = '{old}'")


def downgrade() -> None:
    op.execute("UPDATE source_documents SET profile = 'theory' WHERE profile = 'concept'")
    op.execute("""UPDATE source_documents SET profile = CASE WHEN profile_signals->>'variant' = 'code' THEN 'engineering' ELSE 'quantitative' END
        WHERE profile = 'procedure'""")
    op.execute("UPDATE source_documents SET profile = 'history' WHERE profile = 'memorize'")
