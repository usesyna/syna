"""record the purpose of attachments

What each attachment is for, from what points at it today: the original of a
file in memory, a page cover, a whiteboard image, an import archive or one of
its files, a file of another domain (no project); anything else was added to a
page from the editor. The rows are filled in committed batches and the indexes
built concurrently, so reads and writes of attachments go on meanwhile.

Revision ID: 8e4dbf105a43
Revises: 88bc2982d9a8
Create Date: 2026-11-26 10:00:00.000000

"""

import uuid
from collections.abc import Callable, Sequence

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
_ROWS_PER_BATCH = 5000
# From what points at the attachment; the first that matches wins.
_PURPOSE_OF = """
    CASE
        WHEN project_id IS NULL THEN 'owned'
        WHEN id IN (SELECT archive_id FROM imports WHERE archive_id IS NOT NULL)
            THEN 'import_archive'
        WHEN id IN (SELECT attachment_id FROM whiteboard_images) THEN 'whiteboard'
        WHEN id IN (SELECT cover_attachment_id FROM pages WHERE cover_attachment_id IS NOT NULL)
            THEN 'cover'
        WHEN id IN (SELECT attachment_id FROM import_assets) THEN 'import_asset'
        WHEN id IN (SELECT attachment_id FROM memory_files WHERE attachment_id IS NOT NULL)
            THEN 'memory_file'
        ELSE 'page'
    END
"""


def _fill_purposes(after: str, limit: str) -> str:
    return f"""
        UPDATE attachments SET purpose = {_PURPOSE_OF}
        WHERE id IN (
            SELECT id FROM attachments WHERE purpose IS NULL AND id > '{after}'
            ORDER BY id LIMIT {limit}
        )
        RETURNING id
    """


def _in_batches(statement: Callable[[str, str], str]) -> None:
    """Run an update over the rows after an id, a batch at a time in id order, each batch
    committed on its own (in an autocommit block), until it returns no id."""
    after = str(uuid.UUID(int=0))
    connection = op.get_bind()
    while (
        ids := connection.execute(sa.text(statement(after, str(_ROWS_PER_BATCH)))).scalars().all()
    ):
        after = str(max(ids))


def upgrade() -> None:
    # Every step can run again after a failure, and none holds a lock on the table for
    # longer than a moment. The column comes empty and unchecked: writers older than it
    # leave it empty, and the batches fill it.
    op.execute("ALTER TABLE attachments ADD COLUMN IF NOT EXISTS purpose VARCHAR(16)")
    listed = ", ".join(f"'{value}'" for value in _PURPOSES)
    op.execute("ALTER TABLE attachments DROP CONSTRAINT IF EXISTS ck_attachments_purpose")
    op.execute(
        "ALTER TABLE attachments ADD CONSTRAINT ck_attachments_purpose "
        f"CHECK (purpose IN ({listed})) NOT VALID"
    )
    with op.get_context().autocommit_block():
        _in_batches(_fill_purposes)
        op.execute("ALTER TABLE attachments VALIDATE CONSTRAINT ck_attachments_purpose")
        # From here the writers older than the column store files added to pages (what
        # they store most), and the rows they stored before get theirs.
        op.execute("ALTER TABLE attachments ALTER COLUMN purpose SET DEFAULT 'page'")
        _in_batches(_fill_purposes)
        # Required: a valid check spares the scan under the lock of SET NOT NULL.
        op.execute("ALTER TABLE attachments DROP CONSTRAINT IF EXISTS ck_attachments_purpose_set")
        op.execute(
            "ALTER TABLE attachments ADD CONSTRAINT ck_attachments_purpose_set "
            "CHECK (purpose IS NOT NULL) NOT VALID"
        )
        op.execute("ALTER TABLE attachments VALIDATE CONSTRAINT ck_attachments_purpose_set")
        op.execute("ALTER TABLE attachments ALTER COLUMN purpose SET NOT NULL")
        op.execute("ALTER TABLE attachments DROP CONSTRAINT ck_attachments_purpose_set")
        _create_index_concurrently(
            "ix_attachments_project_id_purpose_created_at", ["project_id", "purpose", "created_at"]
        )
        _create_index_concurrently(
            "ix_attachments_project_id_sha256",
            ["project_id", "sha256"],
            where=f"trashed_at IS NULL AND {_LISTED}",
        )


def _create_index_concurrently(name: str, columns: list[str], *, where: str | None = None) -> None:
    # An index a failed build left invalid is built again.
    op.drop_index(name, table_name="attachments", postgresql_concurrently=True, if_exists=True)
    op.create_index(
        name,
        "attachments",
        columns,
        unique=False,
        postgresql_concurrently=True,
        postgresql_where=sa.text(where) if where else None,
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
