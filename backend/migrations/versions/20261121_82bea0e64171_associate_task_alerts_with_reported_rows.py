"""associate task alerts with reported rows

Revision ID: 82bea0e64171
Revises: 65974e984b0c
Create Date: 2026-11-21 13:51:01.368635

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "82bea0e64171"
down_revision: str | Sequence[str] | None = "65974e984b0c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "claude_code_task_reports",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tracker_id", sa.Uuid(), nullable=False),
        sa.Column("row_ids", postgresql.ARRAY(sa.Uuid()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["tracker_id"],
            ["databases.id"],
            name=op.f("fk_claude_code_task_reports_tracker_id_databases"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_claude_code_task_reports")),
    )
    op.create_index(
        op.f("ix_claude_code_task_reports_tracker_id"),
        "claude_code_task_reports",
        ["tracker_id"],
        unique=False,
    )


def downgrade() -> None:
    op.execute(
        """
        UPDATE notifications n SET source_type = 'page', source_id = r.tracker_id
        FROM claude_code_task_reports r
        WHERE n.source_type = 'claude_code_task_report' AND n.source_id = r.id
        """
    )
    op.execute("DELETE FROM notifications WHERE source_type = 'claude_code_task_report'")
    op.execute(
        """
        DELETE FROM realtime_events
        WHERE recipients->>'kind' = 'notification_source:claude_code_task_report'
        """
    )
    op.drop_table("claude_code_task_reports")
