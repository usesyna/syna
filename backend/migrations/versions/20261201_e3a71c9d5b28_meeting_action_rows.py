"""Remember which row each action item of a meeting became.

Revision ID: e3a71c9d5b28
Revises: b4d81f2a6c07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e3a71c9d5b28"
down_revision: str | Sequence[str] | None = "b4d81f2a6c07"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "meeting_action_rows",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("item_id", sa.Uuid(), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("row_id", sa.Uuid(), nullable=False),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_meeting_action_rows_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["memory_items.id"],
            name=op.f("fk_meeting_action_rows_item_id_memory_items"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["row_id"],
            ["pages.id"],
            name=op.f("fk_meeting_action_rows_row_id_pages"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_meeting_action_rows")),
        sa.UniqueConstraint(
            "item_id", "fingerprint", name=op.f("uq_meeting_action_rows_item_id_fingerprint")
        ),
    )
    op.create_index(
        op.f("ix_meeting_action_rows_item_id"), "meeting_action_rows", ["item_id"], unique=False
    )
    op.create_index(
        op.f("ix_meeting_action_rows_row_id"), "meeting_action_rows", ["row_id"], unique=False
    )


def downgrade() -> None:
    op.drop_table("meeting_action_rows")
