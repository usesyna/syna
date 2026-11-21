"""record meeting automation tasks

Revision ID: 1d07eef55eca
Revises: c1779e13dc46
Create Date: 2026-11-21 14:26:20.778128

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "1d07eef55eca"
down_revision: str | Sequence[str] | None = "c1779e13dc46"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "automation_meeting_tasks",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("meeting_row_id", sa.Uuid(), nullable=False),
        sa.Column("action_block_id", sa.Text(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["meeting_row_id"],
            ["pages.id"],
            name=op.f("fk_automation_meeting_tasks_meeting_row_id_pages"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["pages.id"],
            name=op.f("fk_automation_meeting_tasks_task_id_pages"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_automation_meeting_tasks")),
        sa.UniqueConstraint(
            "meeting_row_id",
            "action_block_id",
            name=op.f("uq_automation_meeting_tasks_meeting_row_id_action_block_id"),
        ),
    )
    op.create_index(
        op.f("ix_automation_meeting_tasks_task_id"),
        "automation_meeting_tasks",
        ["task_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_automation_meeting_tasks_task_id"), table_name="automation_meeting_tasks"
    )
    op.drop_table("automation_meeting_tasks")
