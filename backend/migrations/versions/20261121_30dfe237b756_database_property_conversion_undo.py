"""database property conversion undo

Revision ID: 30dfe237b756
Revises: 87f0cb94663c
Create Date: 2026-11-21 12:22:24.575858

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "30dfe237b756"
down_revision: str | Sequence[str] | None = "87f0cb94663c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "databases",
        sa.Column("conversion_undo", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("databases", "conversion_undo")
