"""workspace and project trash

Revision ID: 7db72e4f4efe
Revises: 30310051e284
Create Date: 2026-11-21 12:05:47.798436

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "7db72e4f4efe"
down_revision: str | Sequence[str] | None = "30310051e284"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("projects", sa.Column("trashed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "projects",
        sa.Column(
            "was_default_when_trashed",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.create_index(
        op.f("ix_projects_trashed_at"),
        "projects",
        ["trashed_at"],
        unique=False,
        postgresql_where=sa.text("trashed_at IS NOT NULL"),
    )
    op.add_column("workspaces", sa.Column("trashed_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index(
        op.f("ix_workspaces_trashed_at"),
        "workspaces",
        ["trashed_at"],
        unique=False,
        postgresql_where=sa.text("trashed_at IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_workspaces_trashed_at"),
        table_name="workspaces",
        postgresql_where=sa.text("trashed_at IS NOT NULL"),
    )
    op.drop_column("workspaces", "trashed_at")
    op.drop_index(
        op.f("ix_projects_trashed_at"),
        table_name="projects",
        postgresql_where=sa.text("trashed_at IS NOT NULL"),
    )
    op.drop_column("projects", "was_default_when_trashed")
    op.drop_column("projects", "trashed_at")
