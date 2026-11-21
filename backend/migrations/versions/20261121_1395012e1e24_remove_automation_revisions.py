"""remove automation revisions

Revision ID: 1395012e1e24
Revises: 74b6ea38f0ea
Create Date: 2026-11-21 14:11:06.300813

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "1395012e1e24"
down_revision: str | Sequence[str] | None = "74b6ea38f0ea"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Preserve waiting jobs and the occurrence key used by existing runs.
    op.execute(r"""
        WITH locks AS (
            SELECT id, queueing_lock, status,
                regexp_replace(
                    queueing_lock, '^(automation:[^:]+:)[0-9]+:',
                    CASE WHEN split_part(queueing_lock, ':', 4) = 'continue'
                         THEN '\1schedule:' ELSE '\1' END
                ) AS canonical_lock
            FROM procrastinate_jobs
            WHERE task_name = 'automations.run_rule'
        ), ranked AS (
            SELECT id, canonical_lock,
                row_number() OVER (
                    PARTITION BY status, canonical_lock
                    ORDER BY queueing_lock IS DISTINCT FROM canonical_lock, id
                ) AS position
            FROM locks
        )
        UPDATE procrastinate_jobs AS job
        SET queueing_lock = ranked.canonical_lock,
            status = CASE
                WHEN job.status = 'todo' AND ranked.position > 1 THEN 'cancelled'
                ELSE job.status
            END
        FROM ranked
        WHERE job.id = ranked.id AND job.queueing_lock IS DISTINCT FROM ranked.canonical_lock
        """)
    op.execute("""
        UPDATE procrastinate_jobs
        SET args = CASE
            WHEN args->>'trigger' = 'schedule' AND args->>'key' IS NULL
                 AND args->>'scheduled_at' IS NOT NULL
            THEN jsonb_set(
                args - 'revision' - 'scheduled_at', '{key}',
                to_jsonb(regexp_replace(args->>'scheduled_at', 'Z$', '+00:00'))
            )
            ELSE args - 'revision' - 'scheduled_at'
        END
        WHERE task_name = 'automations.run_rule'
          AND (args ? 'revision' OR args ? 'scheduled_at')
        """)
    op.drop_column("automation_rules", "revision")
    op.drop_column("automation_runs", "scheduled_at")
    op.drop_column("automation_runs", "revision")


def downgrade() -> None:
    op.add_column("automation_runs", sa.Column("revision", sa.Integer(), nullable=True))
    op.add_column(
        "automation_runs", sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "automation_rules",
        sa.Column("revision", sa.Integer(), server_default=sa.text("1"), nullable=False),
    )
