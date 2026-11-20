"""page revisions: written by an agent

Revision ID: d0a76d5ca684
Revises: bf7d47830d26
Create Date: 2026-11-20 12:42:53.598966

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d0a76d5ca684"
down_revision: str | Sequence[str] | None = "bf7d47830d26"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "page_revisions",
        sa.Column(
            "agent",
            sa.Enum(
                "mcp",
                "assistant",
                name="agent",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("page_revisions", "agent")
