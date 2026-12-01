"""where the routing log filed each item

The routing log keeps the workspace and project each item was filed in when it
arrived, which a later move does not change. Rows logged before stay without
them, as do those whose workspace or project is removed later.

Revision ID: 06f09ba87f04
Revises: 979d4db19ff1
Create Date: 2026-12-01 16:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "06f09ba87f04"
down_revision: str | Sequence[str] | None = "979d4db19ff1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "connection_routed_items",
        sa.Column(
            "workspace_id",
            sa.Uuid(),
            sa.ForeignKey(
                "workspaces.id",
                name="fk_connection_routed_items_workspace_id_workspaces",
                ondelete="SET NULL",
            ),
            nullable=True,
        ),
    )
    op.add_column(
        "connection_routed_items",
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey(
                "projects.id",
                name="fk_connection_routed_items_project_id_projects",
                ondelete="SET NULL",
            ),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("connection_routed_items", "project_id")
    op.drop_column("connection_routed_items", "workspace_id")
