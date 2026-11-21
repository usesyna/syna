"""approve claude code terminal exchanges

Revision ID: 7f4734daeed5
Revises: c23409fa3197
Create Date: 2026-11-21 12:36:58.928009

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "7f4734daeed5"
down_revision: str | Sequence[str] | None = "c23409fa3197"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "claude_code_installs", sa.Column("terminal_challenge", sa.String(length=64), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("claude_code_installs", "terminal_challenge")
