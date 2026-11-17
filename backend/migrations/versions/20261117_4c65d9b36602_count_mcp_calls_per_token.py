"""count mcp calls per token

Revision ID: 4c65d9b36602
Revises: a9314cfc920b
Create Date: 2026-11-17 02:46:58.550980

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "4c65d9b36602"
down_revision: str | Sequence[str] | None = "a9314cfc920b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "personal_access_tokens",
        sa.Column("mcp_calls", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("personal_access_tokens", "mcp_calls")
