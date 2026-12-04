"""0039 일정 탭(2026-11-30) — 시간표·일정·목표를 과목(노트북)으로 잇는다.

- class_slots: 강의실·교수(에브리타임식 시간표 칸 정보, 선택)
- milestones: collection_id(어느 과목의 시험·과제·목표인가) · start_time(스터디·동아리처럼 시각이 있는 일정)
- tasks: collection_id(마일스톤 없이 과목에 거는 공부·할 일)
과목 = 노트북(자료 묶음)이라 새 표는 만들지 않는다. 노트북을 지우면 연결만 풀린다(SET NULL) — 일정은 남는다.

Revision ID: 0039
Revises: 0038
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

from alembic import op

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("class_slots", sa.Column("location", sa.Text(), nullable=True))
    op.add_column("class_slots", sa.Column("professor", sa.Text(), nullable=True))
    op.add_column("milestones", sa.Column("collection_id", pg.UUID(as_uuid=True),
                                          sa.ForeignKey("collections.id", ondelete="SET NULL"), nullable=True))
    op.add_column("milestones", sa.Column("start_time", sa.Time(), nullable=True))
    op.add_column("tasks", sa.Column("collection_id", pg.UUID(as_uuid=True),
                                     sa.ForeignKey("collections.id", ondelete="SET NULL"), nullable=True))
    op.create_index("ix_milestones_collection", "milestones", ["collection_id"])
    op.create_index("ix_tasks_collection", "tasks", ["collection_id"])


def downgrade() -> None:
    op.drop_index("ix_tasks_collection", table_name="tasks")
    op.drop_index("ix_milestones_collection", table_name="milestones")
    op.drop_column("tasks", "collection_id")
    op.drop_column("milestones", "start_time")
    op.drop_column("milestones", "collection_id")
    op.drop_column("class_slots", "professor")
    op.drop_column("class_slots", "location")
