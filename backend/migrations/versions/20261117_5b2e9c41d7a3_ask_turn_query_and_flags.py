"""ask turn query and flags

Revision ID: 5b2e9c41d7a3
Revises: bc8d34457dba
Create Date: 2026-11-17 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5b2e9c41d7a3"
down_revision: str | Sequence[str] | None = "bc8d34457dba"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("ask_turns", sa.Column("query", sa.Text(), nullable=True))
    op.add_column(
        "ask_turns",
        sa.Column(
            "logged_unanswered", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
    )
    op.add_column(
        "ask_turns",
        sa.Column("stopped", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("ask_turns", "stopped")
    op.drop_column("ask_turns", "logged_unanswered")
    op.drop_column("ask_turns", "query")
