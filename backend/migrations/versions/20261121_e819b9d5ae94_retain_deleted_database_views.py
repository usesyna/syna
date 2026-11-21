"""retain deleted database views

Revision ID: e819b9d5ae94
Revises: 54e5d902b24c
Create Date: 2026-11-21 14:08:02.289858

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e819b9d5ae94"
down_revision: str | Sequence[str] | None = "54e5d902b24c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "database_views", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    # The previous schema would list these views as active.
    op.execute("DELETE FROM database_views WHERE deleted_at IS NOT NULL")
    op.drop_column("database_views", "deleted_at")
