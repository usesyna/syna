"""The limits of the access token that wrote an automation rule through the agent server.

A change of them changes who the rule runs as, like a change of its owner: it moves the
definition revision on, so runs, drafts and deliveries prepared before are dropped.

Revision ID: 1a02958a6c46
Revises: c189450b7bcc
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "1a02958a6c46"
down_revision: str | Sequence[str] | None = "c189450b7bcc"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _bump(columns: str) -> str:
    return f"""
        CREATE OR REPLACE FUNCTION bump_automation_definition_revision() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF ({", ".join(f"NEW.{column}" for column in columns.split())})
                IS DISTINCT FROM
               ({", ".join(f"OLD.{column}" for column in columns.split())})
            THEN
                NEW.definition_revision := OLD.definition_revision + 1;
                NEW.deadline_cursor_id := NULL;
                NEW.deadline_window_at := NULL;
                NEW.deadline_checked_at := NULL;
            END IF;
            RETURN NEW;
        END;
        $$
    """


_BEFORE = "trigger conditions action owner_id project_id enabled"


def upgrade() -> None:
    op.add_column(
        "automation_rules",
        sa.Column("envelope", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.execute(_bump(f"{_BEFORE} envelope"))


def downgrade() -> None:
    # The previous release would run them with their owner's full access: they wait for a
    # person to resume them there.
    op.execute("""
        UPDATE automation_rules
        SET paused_at = now(),
            pause_code = 'owner_lost_access',
            pause_reason = 'This rule was limited to the access token of an agent: a person '
                || 'resumes it to run it with its owner''s access.'
        WHERE envelope IS NOT NULL AND paused_at IS NULL
    """)
    op.execute(_bump(_BEFORE))
    op.drop_column("automation_rules", "envelope")
