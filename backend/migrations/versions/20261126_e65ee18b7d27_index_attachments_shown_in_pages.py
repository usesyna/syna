"""index the attachments shown in pages as page references

A page refers to every attachment its content shows, like the whiteboards it
embeds. The references of the pages already stored are added from their
content, within the cap of references a page keeps, a committed batch of pages
at a time. Writers older than this revision, still running while the upgrade rolls
out, neither add those references nor keep them when they sync a page: the worker
marks for sync, once the upgrade is rolled out, the pages that lack some
(``pages.reconcile_attachment_references``, asked for here).

Revision ID: e65ee18b7d27
Revises: 411b134a5ad6
Create Date: 2026-11-26 10:20:00.000000

"""

import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from syna.pages.document import attachment_ids

revision: str = "e65ee18b7d27"
down_revision: str | Sequence[str] | None = "411b134a5ad6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TARGETS_BEFORE = ("memory_item", "page", "whiteboard")
_TARGETS_AFTER = (*_TARGETS_BEFORE, "attachment")
# syna.pages.references.MAX_REFERENCES when this revision was written.
_MAX_REFERENCES = 1000


_PAGES_PER_BATCH = 64
# syna.pages.tasks.RECONCILE_KEY.
_RECONCILE = "pages.reconcile_attachment_references"


def _reference_targets(values: tuple[str, ...], *, validate: bool = True) -> None:
    op.execute(
        "ALTER TABLE page_references DROP CONSTRAINT IF EXISTS ck_page_references_target_type"
    )
    listed = ", ".join(f"'{value}'" for value in values)
    op.execute(
        "ALTER TABLE page_references ADD CONSTRAINT ck_page_references_target_type "
        f"CHECK (target_type IN ({listed})) NOT VALID"
    )
    if validate:
        op.execute("ALTER TABLE page_references VALIDATE CONSTRAINT ck_page_references_target_type")


def upgrade() -> None:
    # The wider check comes unchecked for a moment, then it is validated while pages are
    # written; the pages are read and their references added a batch at a time, each
    # batch committed on its own. It can all run again after a failure.
    _reference_targets(_TARGETS_AFTER, validate=False)
    with op.get_context().autocommit_block():
        op.execute("ALTER TABLE page_references VALIDATE CONSTRAINT ck_page_references_target_type")
        connection = op.get_bind()
        pages = sa.text("""
            SELECT p.id, p.version, p.content_json,
                (SELECT count(*) FROM page_references r WHERE r.page_id = p.id) AS stored
            FROM pages p WHERE p.content_json IS NOT NULL AND p.id > :after
            ORDER BY p.id LIMIT :limit
        """)
        # Not when the page changed since it was read: its sync adds them, or the
        # reconciliation once the upgrade is rolled out.
        insert = sa.text("""
            INSERT INTO page_references (page_id, target_type, target_id)
            SELECT :page_id, 'attachment', :target_id
            WHERE EXISTS (SELECT 1 FROM pages WHERE id = :page_id AND version = :version)
            ON CONFLICT DO NOTHING
        """)
        after = uuid.UUID(int=0)
        while batch := connection.execute(pages, {"after": after, "limit": _PAGES_PER_BATCH}).all():
            values = [
                {"page_id": row.id, "version": row.version, "target_id": target_id}
                for row in batch
                for target_id in sorted(attachment_ids(row.content_json))[
                    : max(_MAX_REFERENCES - row.stored, 0)
                ]
            ]
            if values:
                connection.execute(insert, values)
            after = batch[-1].id
    op.execute(f"""
        INSERT INTO instance_settings (key, value) VALUES ('{_RECONCILE}', 'true')
        ON CONFLICT (key) DO UPDATE SET updated_at = now()
    """)


def downgrade() -> None:
    op.execute(f"DELETE FROM instance_settings WHERE key = '{_RECONCILE}'")
    op.execute("DELETE FROM page_references WHERE target_type = 'attachment'")
    _reference_targets(_TARGETS_BEFORE)
