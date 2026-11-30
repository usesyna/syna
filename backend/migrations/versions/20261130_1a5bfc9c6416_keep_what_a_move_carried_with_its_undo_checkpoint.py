"""keep what a move carried with its undo checkpoint

The files and memory items that go along with a page moved to another project
are kept with the checkpoint of the move, not in its undo token: the token
stays short however many there are.

Revision ID: 1a5bfc9c6416
Revises: e65ee18b7d27
Create Date: 2026-11-30 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "1a5bfc9c6416"
down_revision: str | Sequence[str] | None = "e65ee18b7d27"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "undo_checkpoints",
        sa.Column("carried", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("undo_checkpoints", "carried")
