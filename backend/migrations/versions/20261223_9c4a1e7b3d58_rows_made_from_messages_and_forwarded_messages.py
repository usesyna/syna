"""Rows made from messages, and forwarded messages.

Revision ID: 9c4a1e7b3d58
Revises: 7e2b9d4c6a10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "9c4a1e7b3d58"
down_revision: str | Sequence[str] | None = "7e2b9d4c6a10"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("messages", sa.Column("forwarded_from_id", sa.Uuid(), nullable=True))
    op.add_column(
        "messages",
        sa.Column("forwarded", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.create_foreign_key(
        op.f("fk_messages_forwarded_from_id_messages"),
        "messages",
        "messages",
        ["forwarded_from_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(op.f("ix_messages_forwarded_from_id"), "messages", ["forwarded_from_id"])
    op.create_table(
        "message_rows",
        sa.Column("message_id", sa.Uuid(), nullable=False),
        sa.Column("row_id", sa.Uuid(), nullable=False),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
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
            name=op.f("fk_message_rows_message_id_messages"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["row_id"], ["pages.id"], name=op.f("fk_message_rows_row_id_pages"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_message_rows_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_message_rows")),
        sa.UniqueConstraint("message_id", "row_id", name=op.f("uq_message_rows_message_id_row_id")),
    )
    op.create_index(op.f("ix_message_rows_row_id"), "message_rows", ["row_id"])


def downgrade() -> None:
    op.drop_table("message_rows")
    op.drop_index(op.f("ix_messages_forwarded_from_id"), table_name="messages")
    op.drop_constraint(
        op.f("fk_messages_forwarded_from_id_messages"), "messages", type_="foreignkey"
    )
    op.drop_column("messages", "forwarded")
    op.drop_column("messages", "forwarded_from_id")
