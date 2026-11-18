"""people: their profile photo

Revision ID: 5b7d2e91a4c3
Revises: c9271534e750
Create Date: 2026-11-18 23:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5b7d2e91a4c3"
down_revision: str | Sequence[str] | None = "c9271534e750"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("avatar_key", sa.String(length=200), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "avatar_key")
