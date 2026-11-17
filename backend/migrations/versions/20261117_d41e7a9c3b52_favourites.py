"""Favourites: the shortcuts each member keeps in their sidebar.

Revision ID: d41e7a9c3b52
Revises: 8c66c0f66f69
Create Date: 2026-11-17 20:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d41e7a9c3b52"
down_revision: str | Sequence[str] | None = "8c66c0f66f69"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TARGETS = (
    ("project_id", "projects"),
    ("page_id", "pages"),
    ("whiteboard_id", "whiteboards"),
    ("conversation_id", "conversations"),
)


def upgrade() -> None:
    op.create_table(
        "favourites",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        *(sa.Column(column, sa.Uuid(), nullable=True) for column, _ in TARGETS),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "num_nonnulls(project_id, page_id, whiteboard_id, conversation_id) = 1",
            name=op.f("ck_favourites_one_target"),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "user_id"],
            ["workspace_members.workspace_id", "workspace_members.user_id"],
            name="fk_favourites_workspace_member",
            ondelete="CASCADE",
        ),
        *(
            sa.ForeignKeyConstraint(
                [column],
                [f"{table}.id"],
                name=op.f(f"fk_favourites_{column}_{table}"),
                ondelete="CASCADE",
            )
            for column, table in TARGETS
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_favourites")),
        *(
            sa.UniqueConstraint(
                "workspace_id",
                "user_id",
                column,
                name=op.f(f"uq_favourites_workspace_id_user_id_{column}"),
            )
            for column, _ in TARGETS
        ),
    )
    for column, _ in TARGETS:
        op.create_index(op.f(f"ix_favourites_{column}"), "favourites", [column], unique=False)


def downgrade() -> None:
    op.drop_table("favourites")
