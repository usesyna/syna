"""automation batch cursor

Revision ID: 8a1d5c7e2f90
Revises: 3f6c2a9e8b41
Create Date: 2026-11-17 19:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "8a1d5c7e2f90"
down_revision: str | Sequence[str] | None = "3f6c2a9e8b41"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Where the scheduled batches of an item rule stopped: the last item looked at.
    op.add_column(
        "automation_rules", sa.Column("batch_cursor_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("automation_rules", sa.Column("batch_cursor_id", sa.Uuid(), nullable=True))


def downgrade() -> None:
    op.drop_column("automation_rules", "batch_cursor_id")
    op.drop_column("automation_rules", "batch_cursor_at")
