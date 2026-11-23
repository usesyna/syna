"""enable full width pages by default

Revision ID: 937ea1df1995
Revises: b811a42e996e
Create Date: 2026-11-23 18:26:10.922692

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "937ea1df1995"
down_revision: str | Sequence[str] | None = "b811a42e996e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "workspaces",
        "default_full_width",
        existing_type=sa.BOOLEAN(),
        server_default=sa.text("true"),
        existing_nullable=False,
    )


def downgrade() -> None:
    op.alter_column(
        "workspaces",
        "default_full_width",
        existing_type=sa.BOOLEAN(),
        server_default=sa.text("false"),
        existing_nullable=False,
    )
