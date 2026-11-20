"""ask proposals

Revision ID: 3e054016eaa6
Revises: d31c95caaf1b
Create Date: 2026-11-20 13:38:17.310004

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "3e054016eaa6"
down_revision: str | Sequence[str] | None = "d31c95caaf1b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ask_proposals",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("turn_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("tool", sa.String(length=64), nullable=False),
        sa.Column("arguments", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("preview", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("provenance", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("level_floor", sa.Integer(), nullable=True),
        sa.Column(
            "status", sa.String(length=16), server_default=sa.text("'pending'"), nullable=False
        ),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'applying', 'applied', 'discarded', 'expired', 'stale', "
            "'failed')",
            name=op.f("ck_ask_proposals_status"),
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["ask_conversations.id"],
            name=op.f("fk_ask_proposals_conversation_id_ask_conversations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_ask_proposals_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_ask_proposals_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ask_proposals")),
    )
    op.create_index(
        op.f("ix_ask_proposals_conversation_id_created_at"),
        "ask_proposals",
        ["conversation_id", "created_at"],
        unique=False,
    )
    op.create_index(op.f("ix_ask_proposals_turn_id"), "ask_proposals", ["turn_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_ask_proposals_turn_id"), table_name="ask_proposals")
    op.drop_index(op.f("ix_ask_proposals_conversation_id_created_at"), table_name="ask_proposals")
    op.drop_table("ask_proposals")
