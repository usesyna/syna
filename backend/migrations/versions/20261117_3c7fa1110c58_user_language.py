"""user language

Revision ID: 3c7fa1110c58
Revises: b4c693b7cc6f
Create Date: 2026-11-17 01:31:56.709719

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "3c7fa1110c58"
down_revision: str | Sequence[str] | None = "b4c693b7cc6f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("language", sa.String(length=8), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "language")
