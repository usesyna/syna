"""pages show subpages and backlinks

Revision ID: caf19fd5405e
Revises: 9bd7c62e7f68
Create Date: 2026-11-20 20:47:20.577093

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "caf19fd5405e"
down_revision: str | Sequence[str] | None = "9bd7c62e7f68"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "pages",
        sa.Column("show_subpages", sa.Boolean(), server_default=sa.text("true"), nullable=False),
    )
    op.add_column(
        "pages",
        sa.Column("show_backlinks", sa.Boolean(), server_default=sa.text("true"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("pages", "show_backlinks")
    op.drop_column("pages", "show_subpages")
