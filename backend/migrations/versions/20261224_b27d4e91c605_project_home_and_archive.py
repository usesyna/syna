"""The page a project opens on, and projects put away.

Revision ID: b27d4e91c605
Revises: fa1c7d5b28e6
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b27d4e91c605"
down_revision: str | Sequence[str] | None = "fa1c7d5b28e6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("projects", sa.Column("home_page_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_projects_home_page_id_pages"),
        "projects",
        "pages",
        ["home_page_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        op.f("ix_projects_home_page_id"),
        "projects",
        ["home_page_id"],
        postgresql_where=sa.text("home_page_id IS NOT NULL"),
    )
    op.add_column("projects", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("projects", "archived_at")
    op.drop_index(op.f("ix_projects_home_page_id"), table_name="projects")
    op.drop_constraint(op.f("fk_projects_home_page_id_pages"), "projects", type_="foreignkey")
    op.drop_column("projects", "home_page_id")
