"""audiences, token option and memory audience

Revision ID: memory_audiences
Revises: memory
Create Date: 2026-11-17 01:15:14.551645

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "memory_audiences"
down_revision: str | Sequence[str] | None = "memory"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "audiences",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_audiences_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audiences")),
        sa.UniqueConstraint("workspace_id", "id", name=op.f("uq_audiences_workspace_id_id")),
    )
    op.create_table(
        "audience_members",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("audience_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "audience_id"],
            ["audiences.workspace_id", "audiences.id"],
            name="fk_audience_members_audience",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "user_id"],
            ["workspace_members.workspace_id", "workspace_members.user_id"],
            name="fk_audience_members_workspace_member",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audience_members")),
        sa.UniqueConstraint(
            "audience_id", "user_id", name=op.f("uq_audience_members_audience_id_user_id")
        ),
    )
    op.create_index(
        op.f("ix_audience_members_user_id_audience_id"),
        "audience_members",
        ["user_id", "audience_id"],
        unique=False,
    )
    op.add_column("memory_items", sa.Column("audience_id", sa.Uuid(), nullable=True))
    op.create_index(
        "ix_memory_items_audience_id",
        "memory_items",
        ["audience_id"],
        unique=False,
        postgresql_where=sa.text("audience_id IS NOT NULL"),
    )
    op.create_foreign_key(
        "fk_memory_items_audience",
        "memory_items",
        "audiences",
        ["workspace_id", "audience_id"],
        ["workspace_id", "id"],
    )
    op.add_column(
        "personal_access_tokens",
        sa.Column(
            "include_conversations", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
    )


def downgrade() -> None:
    op.drop_column("personal_access_tokens", "include_conversations")
    op.drop_constraint("fk_memory_items_audience", "memory_items", type_="foreignkey")
    op.drop_index(
        "ix_memory_items_audience_id",
        table_name="memory_items",
        postgresql_where=sa.text("audience_id IS NOT NULL"),
    )
    op.drop_column("memory_items", "audience_id")
    op.drop_index(op.f("ix_audience_members_user_id_audience_id"), table_name="audience_members")
    op.drop_table("audience_members")
    op.drop_table("audiences")
