"""Exports without the partial flag: whether content was left out is not said.

Revision ID: ae421bb99f0d
Revises: 47d9acce408a
Create Date: 2026-11-17 05:22:36.546796

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "ae421bb99f0d"
down_revision: str | Sequence[str] | None = "47d9acce408a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_column("exports", "partial")


def downgrade() -> None:
    op.add_column(
        "exports",
        sa.Column("partial", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
