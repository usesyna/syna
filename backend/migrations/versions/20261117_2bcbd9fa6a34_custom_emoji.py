"""custom emoji

Revision ID: 2bcbd9fa6a34
Revises: e692f1f410de
Create Date: 2026-11-17 04:57:12.651122

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "2bcbd9fa6a34"
down_revision: str | Sequence[str] | None = "e692f1f410de"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "custom_emoji",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=48), nullable=False),
        sa.Column("attachment_id", sa.Uuid(), nullable=False),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["attachment_id"],
            ["attachments.id"],
            name=op.f("fk_custom_emoji_attachment_id_attachments"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_custom_emoji_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_custom_emoji_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_custom_emoji")),
        sa.UniqueConstraint("attachment_id", name=op.f("uq_custom_emoji_attachment_id")),
        sa.UniqueConstraint("workspace_id", "name", name=op.f("uq_custom_emoji_workspace_id_name")),
    )
    op.add_column("message_reactions", sa.Column("custom_emoji_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_message_reactions_custom_emoji_id_custom_emoji"),
        "message_reactions",
        "custom_emoji",
        ["custom_emoji_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_message_reactions_custom_emoji_id_custom_emoji"),
        "message_reactions",
        type_="foreignkey",
    )
    op.drop_column("message_reactions", "custom_emoji_id")
    op.drop_table("custom_emoji")
