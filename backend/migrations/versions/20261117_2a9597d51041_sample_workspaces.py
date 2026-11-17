"""sample workspaces

Revision ID: 2a9597d51041
Revises: a9314cfc920b
Create Date: 2026-11-17 02:52:25.777882

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "2a9597d51041"
down_revision: str | Sequence[str] | None = "a9314cfc920b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "workspaces",
        sa.Column("is_sample", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.create_table(
        "sample_workspaces",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("created_by_id", sa.Uuid(), nullable=False),
        sa.Column(
            "origin",
            sa.Enum(
                "onboarding",
                "demo",
                name="origin",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            nullable=False,
        ),
        sa.Column("language", sa.String(length=8), nullable=False),
        sa.Column(
            "state",
            sa.Enum(
                "creating",
                "ready",
                "failed",
                name="state",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            server_default="creating",
            nullable=False,
        ),
        sa.Column("steps_done", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("steps_total", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_sample_workspaces_created_by_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_sample_workspaces_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sample_workspaces")),
        sa.UniqueConstraint("created_by_id", name=op.f("uq_sample_workspaces_created_by_id")),
        sa.UniqueConstraint("workspace_id", name=op.f("uq_sample_workspaces_workspace_id")),
    )


def downgrade() -> None:
    op.drop_table("sample_workspaces")
    op.drop_column("workspaces", "is_sample")
