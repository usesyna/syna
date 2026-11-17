"""messaging: conversations option of access tokens

Revision ID: 4e79746e2a12
Revises: 0033ee04dff0
Create Date: 2026-11-17 01:41:51.373832

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "4e79746e2a12"
down_revision: str | Sequence[str] | None = "0033ee04dff0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "personal_access_tokens",
        sa.Column("conversations", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("personal_access_tokens", "conversations")
