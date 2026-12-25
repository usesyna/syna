"""People who reach only the projects they were added to.

Revision ID: c7a1e5f2048b
Revises: b27d4e91c605
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c7a1e5f2048b"
down_revision: str | Sequence[str] | None = "b27d4e91c605"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for table in ("workspace_members", "invites"):
        op.add_column(
            table,
            sa.Column("all_projects", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        )


def downgrade() -> None:
    # Older code would open every open project to the people limited to some: they lose their
    # access instead, and an owner gives it back.
    op.execute("UPDATE workspace_members SET status = 'suspended' WHERE NOT all_projects")
    op.execute("DELETE FROM invites WHERE NOT all_projects AND accepted_at IS NULL")
    for table in ("invites", "workspace_members"):
        op.drop_column(table, "all_projects")
