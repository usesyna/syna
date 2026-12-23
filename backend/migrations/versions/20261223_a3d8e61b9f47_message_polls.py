"""Polls in conversations: the options on the message, and who chose what.

Revision ID: a3d8e61b9f47
Revises: f1a7c35e8d20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a3d8e61b9f47"
down_revision: str | Sequence[str] | None = "f1a7c35e8d20"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("messages", sa.Column("poll", postgresql.JSONB(), nullable=True))
    op.create_table(
        "message_votes",
        sa.Column("message_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("option", sa.Integer(), nullable=False),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["messages.id"],
            name=op.f("fk_message_votes_message_id_messages"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_message_votes_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_message_votes")),
        sa.UniqueConstraint(
            "message_id",
            "user_id",
            "option",
            name=op.f("uq_message_votes_message_id_user_id_option"),
        ),
    )


def downgrade() -> None:
    op.drop_table("message_votes")
    op.drop_column("messages", "poll")
