"""scheduled messages remember the access token that scheduled them

Revision ID: a4f1d93c5e27
Revises: 6d0c2a7e91b3
Create Date: 2026-11-17 18:20:00.000000

Existing rows get no token: they are sent for their author as before.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a4f1d93c5e27"
down_revision: str | Sequence[str] | None = "6d0c2a7e91b3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("scheduled_messages", sa.Column("token_id", sa.Uuid(), nullable=True))
    op.create_index(
        op.f("ix_scheduled_messages_token_id"), "scheduled_messages", ["token_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_scheduled_messages_token_id"), table_name="scheduled_messages")
    op.drop_column("scheduled_messages", "token_id")
