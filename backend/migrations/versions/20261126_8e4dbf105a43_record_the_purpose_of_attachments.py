"""record the purpose of attachments

What each attachment is for, from what points at it today: the original of a
file in memory, a page cover, a whiteboard image, an import archive or one of
its files, a file of another domain (no project); anything else was added to a
page from the editor.

Revision ID: 8e4dbf105a43
Revises: 88bc2982d9a8
Create Date: 2026-11-26 10:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "8e4dbf105a43"
down_revision: str | Sequence[str] | None = "88bc2982d9a8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PURPOSES = (
    "memory_file",
    "page",
    "import_asset",
    "cover",
    "whiteboard",
    "import_archive",
    "owned",
)
_LISTED = "purpose IN ('memory_file', 'page', 'import_asset')"


def upgrade() -> None:
    op.add_column(
        "attachments",
        sa.Column("purpose", sa.String(length=16), server_default="page", nullable=False),
    )
    op.execute("""
        UPDATE attachments SET purpose = 'memory_file'
        WHERE id IN (SELECT attachment_id FROM memory_files WHERE attachment_id IS NOT NULL)
    """)
    op.execute("""
        UPDATE attachments SET purpose = 'import_asset'
        WHERE id IN (SELECT attachment_id FROM import_assets)
    """)
    op.execute("""
        UPDATE attachments SET purpose = 'cover'
        WHERE id IN (SELECT cover_attachment_id FROM pages WHERE cover_attachment_id IS NOT NULL)
    """)
    op.execute("""
        UPDATE attachments SET purpose = 'whiteboard'
        WHERE id IN (SELECT attachment_id FROM whiteboard_images)
    """)
    op.execute("""
        UPDATE attachments SET purpose = 'import_archive'
        WHERE id IN (SELECT archive_id FROM imports WHERE archive_id IS NOT NULL)
    """)
    op.execute("UPDATE attachments SET purpose = 'owned' WHERE project_id IS NULL")
    op.alter_column("attachments", "purpose", server_default=None)
    listed = ", ".join(f"'{value}'" for value in _PURPOSES)
    op.create_check_constraint(
        op.f("ck_attachments_purpose"), "attachments", f"purpose IN ({listed})"
    )
    op.create_index(
        op.f("ix_attachments_project_id_purpose_created_at"),
        "attachments",
        ["project_id", "purpose", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_attachments_project_id_sha256"),
        "attachments",
        ["project_id", "sha256"],
        unique=False,
        postgresql_where=sa.text(f"trashed_at IS NULL AND {_LISTED}"),
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_attachments_project_id_sha256"),
        table_name="attachments",
        postgresql_where=sa.text(f"trashed_at IS NULL AND {_LISTED}"),
    )
    op.drop_index(op.f("ix_attachments_project_id_purpose_created_at"), table_name="attachments")
    op.drop_constraint(op.f("ck_attachments_purpose"), "attachments", type_="check")
    op.drop_column("attachments", "purpose")
