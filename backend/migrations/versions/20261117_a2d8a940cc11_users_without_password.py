"""users without password

Revision ID: a2d8a940cc11
Revises: a41d1c17b6f0
Create Date: 2026-11-17 02:16:41.116493

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a2d8a940cc11"
down_revision: str | Sequence[str] | None = "a41d1c17b6f0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("users", "password_hash", existing_type=sa.VARCHAR(length=255), nullable=True)


def downgrade() -> None:
    op.alter_column("users", "password_hash", existing_type=sa.VARCHAR(length=255), nullable=False)
