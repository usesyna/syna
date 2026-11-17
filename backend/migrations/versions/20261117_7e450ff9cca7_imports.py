"""Imports: Notion and Obsidian archives imported into pages, and the attachments they stored.

Revision ID: 7e450ff9cca7
Revises: 7e84c14b68a3
Create Date: 2026-11-17 02:00:03.838411

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "7e450ff9cca7"
down_revision: str | Sequence[str] | None = "7e84c14b68a3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "imports",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column(
            "format",
            sa.Enum(
                "notion",
                "obsidian",
                name="format",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            nullable=False,
        ),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("archive_id", sa.Uuid(), nullable=True),
        sa.Column("parent_page_id", sa.Uuid(), nullable=True),
        sa.Column("level_rank", sa.Integer(), nullable=False),
        sa.Column(
            "state",
            sa.Enum(
                "analyzed",
                "queued",
                "running",
                "done",
                "failed",
                "undone",
                "cancelled",
                name="state",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            nullable=False,
        ),
        sa.Column(
            "state_changed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("analysis", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("progress", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("report", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("root_page_id", sa.Uuid(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["archive_id"],
            ["attachments.id"],
            name=op.f("fk_imports_archive_id_attachments"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_imports_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["parent_page_id"],
            ["pages.id"],
            name=op.f("fk_imports_parent_page_id_pages"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["root_page_id"],
            ["pages.id"],
            name=op.f("fk_imports_root_page_id_pages"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            name="fk_imports_project",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_imports")),
    )
    op.create_index(
        op.f("ix_imports_project_id_created_at"),
        "imports",
        ["project_id", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_imports_state_state_changed_at"),
        "imports",
        ["state", "state_changed_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_imports_workspace_id_sha256"), "imports", ["workspace_id", "sha256"], unique=False
    )
    op.create_table(
        "import_assets",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("import_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("page_id", sa.Uuid(), nullable=True),
        sa.Column("attachment_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["attachment_id"],
            ["attachments.id"],
            name=op.f("fk_import_assets_attachment_id_attachments"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["import_id"],
            ["imports.id"],
            name=op.f("fk_import_assets_import_id_imports"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["page_id"],
            ["pages.id"],
            name=op.f("fk_import_assets_page_id_pages"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_import_assets")),
        sa.UniqueConstraint("attachment_id", name=op.f("uq_import_assets_attachment_id")),
    )
    op.create_index(
        op.f("ix_import_assets_import_id"), "import_assets", ["import_id"], unique=False
    )
    op.create_index(op.f("ix_import_assets_page_id"), "import_assets", ["page_id"], unique=False)
    op.create_index(
        op.f("ix_import_assets_workspace_id"), "import_assets", ["workspace_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_import_assets_workspace_id"), table_name="import_assets")
    op.drop_index(op.f("ix_import_assets_page_id"), table_name="import_assets")
    op.drop_index(op.f("ix_import_assets_import_id"), table_name="import_assets")
    op.drop_table("import_assets")
    op.drop_index(op.f("ix_imports_workspace_id_sha256"), table_name="imports")
    op.drop_index(op.f("ix_imports_state_state_changed_at"), table_name="imports")
    op.drop_index(op.f("ix_imports_project_id_created_at"), table_name="imports")
    op.drop_table("imports")
