"""add database view filter revision

Revision ID: 54e5d902b24c
Revises: bb184b383575
Create Date: 2026-11-21 13:49:58.836878

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "54e5d902b24c"
down_revision: str | Sequence[str] | None = "bb184b383575"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "database_views",
        sa.Column("filter_revision", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("database_views", "filter_revision")
