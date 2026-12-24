"""Where the pages of rows show their properties, chosen at every level.

Revision ID: fa1c7d5b28e6
Revises: e9b6c03a4bf5
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "fa1c7d5b28e6"
down_revision: str | Sequence[str] | None = "e9b6c03a4bf5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_COLUMNS = (
    ("workspaces", "default_page_layout"),
    ("projects", "default_page_layout"),
    ("pages", "page_layout"),
)


def upgrade() -> None:
    for table, column in _COLUMNS:
        op.add_column(table, sa.Column(column, sa.String(length=16), nullable=True))
        op.create_check_constraint(
            op.f(f"ck_{table}_{column}"), table, f"{column} IN ('stacked', 'panel', 'tabs')"
        )
    op.alter_column("databases", "page_layout", nullable=True, server_default=None)
    # It was the value of who never chose: they follow the project from now on. Who went
    # back to it on purpose left a trace, and keeps it.
    op.execute(
        """
        UPDATE databases SET page_layout = NULL
        WHERE page_layout = 'stacked' AND NOT EXISTS (
            SELECT FROM audit_events
            WHERE audit_events.target_id = databases.id::text
              AND audit_events.action = 'database.update'
              AND audit_events.metadata -> 'changed' ? 'page_layout')
        """
    )


def downgrade() -> None:
    op.execute("UPDATE databases SET page_layout = 'stacked' WHERE page_layout IS NULL")
    op.alter_column("databases", "page_layout", nullable=False, server_default="stacked")
    for table, column in reversed(_COLUMNS):
        op.drop_constraint(op.f(f"ck_{table}_{column}"), table, type_="check")
        op.drop_column(table, column)
