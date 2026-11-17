"""strip channel names from the audit log

The events of channels carried the name of public channels (and of renamed
ones, also when the same change made them private). A name is content: the
audit log keeps the id only. The table is append-only; this one correction
lifts the trigger inside its own transaction.

Revision ID: 6de54ee98627
Revises: 57804b7f5f53
Create Date: 2026-11-17 10:18:39.571037

"""

from collections.abc import Sequence

from alembic import op

revision: str = "6de54ee98627"
down_revision: str | Sequence[str] | None = "57804b7f5f53"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE audit_events DISABLE TRIGGER audit_events_append_only")
    op.execute(
        "UPDATE audit_events SET metadata = metadata - 'name' "
        "WHERE target_type = 'conversation' AND metadata ? 'name'"
    )
    op.execute("ALTER TABLE audit_events ENABLE TRIGGER audit_events_append_only")


def downgrade() -> None:
    pass
