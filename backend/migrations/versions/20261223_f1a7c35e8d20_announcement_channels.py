"""Announcement channels and the welcome of a channel.

Revision ID: f1a7c35e8d20
Revises: b4d9f0c27a61
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f1a7c35e8d20"
down_revision: str | Sequence[str] | None = "b4d9f0c27a61"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "conversations",
        sa.Column("managers_post", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column(
        "conversations", sa.Column("welcome", sa.Text(), server_default="", nullable=False)
    )
    op.add_column(
        "conversation_members",
        sa.Column("welcome_pending", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("conversation_members", "welcome_pending")
    op.drop_column("conversations", "welcome")
    op.drop_column("conversations", "managers_post")
