"""bot deliveries remember the conversation their event comes from

Revision ID: c7b2e05d4a19
Revises: a4f1d93c5e27
Create Date: 2026-11-17 18:30:00.000000

Existing deliveries get none: they are sent or dropped as before.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c7b2e05d4a19"
down_revision: str | Sequence[str] | None = "a4f1d93c5e27"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("bot_deliveries", sa.Column("conversation_id", sa.Uuid(), nullable=True))


def downgrade() -> None:
    op.drop_column("bot_deliveries", "conversation_id")
