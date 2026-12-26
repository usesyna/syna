"""The library of GIFs of a workspace.

Revision ID: f5c7d2e91a40
Revises: e2a4b0d18c63
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f5c7d2e91a40"
down_revision: str | Sequence[str] | None = "e2a4b0d18c63"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "workspace_gifs",
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("attachment_id", sa.Uuid(), nullable=False),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["attachment_id"],
            ["attachments.id"],
            name=op.f("fk_workspace_gifs_attachment_id_attachments"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_workspace_gifs_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_workspace_gifs_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workspace_gifs")),
        sa.UniqueConstraint("attachment_id", name=op.f("uq_workspace_gifs_attachment_id")),
    )
    op.create_index(op.f("ix_workspace_gifs_workspace_id"), "workspace_gifs", ["workspace_id"])


def downgrade() -> None:
    op.drop_table("workspace_gifs")
