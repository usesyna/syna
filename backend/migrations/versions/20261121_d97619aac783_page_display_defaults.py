"""page display defaults

Revision ID: d97619aac783
Revises: 30310051e284
Create Date: 2026-11-21 11:39:54.534396

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d97619aac783"
down_revision: str | Sequence[str] | None = "30310051e284"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "pages",
        "full_width",
        existing_type=sa.BOOLEAN(),
        nullable=True,
        server_default=None,
        existing_server_default=sa.text("false"),
    )
    op.alter_column(
        "pages",
        "show_subpages",
        existing_type=sa.BOOLEAN(),
        nullable=True,
        server_default=None,
        existing_server_default=sa.text("true"),
    )
    op.alter_column(
        "pages",
        "show_backlinks",
        existing_type=sa.BOOLEAN(),
        nullable=True,
        server_default=None,
        existing_server_default=sa.text("true"),
    )
    op.add_column("projects", sa.Column("default_full_width", sa.Boolean(), nullable=True))
    op.add_column("projects", sa.Column("default_show_subpages", sa.Boolean(), nullable=True))
    op.add_column("projects", sa.Column("default_show_backlinks", sa.Boolean(), nullable=True))
    op.add_column(
        "workspaces",
        sa.Column(
            "default_full_width", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
    )
    op.add_column(
        "workspaces",
        sa.Column(
            "default_show_subpages", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
    )
    op.add_column(
        "workspaces",
        sa.Column(
            "default_show_backlinks", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
    )
    op.execute("""
        UPDATE pages
        SET full_width = NULLIF(full_width, false),
            show_subpages = NULLIF(show_subpages, true),
            show_backlinks = NULLIF(show_backlinks, true)
    """)


def downgrade() -> None:
    op.execute("""
        UPDATE pages AS page
        SET full_width = COALESCE(page.full_width, project.default_full_width,
                                  workspace.default_full_width),
            show_subpages = COALESCE(page.show_subpages, project.default_show_subpages,
                                     workspace.default_show_subpages),
            show_backlinks = COALESCE(page.show_backlinks, project.default_show_backlinks,
                                      workspace.default_show_backlinks)
        FROM projects AS project
        JOIN workspaces AS workspace ON workspace.id = project.workspace_id
        WHERE project.id = page.project_id
          AND (page.full_width IS NULL OR page.show_subpages IS NULL OR page.show_backlinks IS NULL)
    """)
    op.drop_column("workspaces", "default_show_backlinks")
    op.drop_column("workspaces", "default_show_subpages")
    op.drop_column("workspaces", "default_full_width")
    op.drop_column("projects", "default_show_backlinks")
    op.drop_column("projects", "default_show_subpages")
    op.drop_column("projects", "default_full_width")
    op.alter_column(
        "pages",
        "show_backlinks",
        existing_type=sa.BOOLEAN(),
        nullable=False,
        server_default=sa.text("true"),
    )
    op.alter_column(
        "pages",
        "show_subpages",
        existing_type=sa.BOOLEAN(),
        nullable=False,
        server_default=sa.text("true"),
    )
    op.alter_column(
        "pages",
        "full_width",
        existing_type=sa.BOOLEAN(),
        nullable=False,
        server_default=sa.text("false"),
    )
