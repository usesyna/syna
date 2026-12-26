"""How long the messages of a workspace or of a conversation are kept, and what a hold keeps.

Revision ID: c6f2d9a57b48
Revises: a4e8b1c93d27
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c6f2d9a57b48"
down_revision: str | Sequence[str] | None = "a4e8b1c93d27"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _flag(name: str, default: str) -> sa.Column:
    return sa.Column(name, sa.Boolean(), server_default=sa.text(default), nullable=False)


def _now(name: str) -> sa.Column:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.create_table(
        "message_retention",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=True),
        _flag("follows_workspace", "false"),
        sa.Column("days", sa.Integer(), nullable=True),
        _flag("keep_pinned", "true"),
        _flag("keep_saved", "true"),
        _flag("keep_used", "true"),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        _now("created_at"),
        _now("updated_at"),
        sa.CheckConstraint("days IS NULL OR days >= 30", name=op.f("ck_message_retention_days")),
        sa.CheckConstraint(
            "NOT follows_workspace OR (conversation_id IS NOT NULL AND days IS NULL)",
            name=op.f("ck_message_retention_follows"),
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["conversations.id"],
            name=op.f("fk_message_retention_conversation_id_conversations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_message_retention_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_message_retention")),
        sa.UniqueConstraint("conversation_id", name=op.f("uq_message_retention_conversation_id")),
    )
    op.create_index(
        "uq_message_retention_workspace",
        "message_retention",
        ["workspace_id"],
        unique=True,
        postgresql_where=sa.text("conversation_id IS NULL"),
    )
    op.create_table(
        "held_copies",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("table_name", sa.String(length=63), nullable=False),
        sa.Column("row_id", sa.Uuid(), nullable=False),
        sa.Column("content", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        _now("created_at"),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_held_copies_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_held_copies")),
    )
    op.create_index(op.f("ix_held_copies_workspace_id"), "held_copies", ["workspace_id"])


def downgrade() -> None:
    op.drop_table("held_copies")
    op.drop_table("message_retention")
