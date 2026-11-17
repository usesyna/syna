"""audit events reject truncate

Revision ID: 033a1bc5a2ea
Revises: 0002
Create Date: 2026-11-17 01:13:37.896249

"""

from collections.abc import Sequence

from alembic import op

revision: str = "033a1bc5a2ea"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Row-level triggers do not fire on TRUNCATE: reject it with a statement-level one.
    op.execute(
        """
        CREATE TRIGGER audit_events_no_truncate
        BEFORE TRUNCATE ON audit_events
        FOR EACH STATEMENT EXECUTE FUNCTION audit_events_append_only()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER audit_events_no_truncate ON audit_events")
