"""Reminders of the dates written in pages.

Revision ID: e7b3c91d4f26
Revises: c5e8a2f17b40
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e7b3c91d4f26"
down_revision: str | Sequence[str] | None = "c5e8a2f17b40"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "page_date_reminders",
        sa.Column("page_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["page_id"],
            ["pages.id"],
            name=op.f("fk_page_date_reminders_page_id_pages"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_page_date_reminders_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_page_date_reminders")),
        sa.UniqueConstraint(
            "page_id",
            "user_id",
            "due_at",
            name=op.f("uq_page_date_reminders_page_id_user_id_due_at"),
        ),
    )
    op.create_index(op.f("ix_page_date_reminders_due_at"), "page_date_reminders", ["due_at"])
    op.create_index(op.f("ix_page_date_reminders_user_id"), "page_date_reminders", ["user_id"])


def downgrade() -> None:
    op.drop_table("page_date_reminders")
