"""index the attachments shown in pages as page references

A page refers to every attachment its content shows, like the whiteboards it
embeds. The references of the pages already stored are added from their
content, within the cap of references a page keeps.

Revision ID: e65ee18b7d27
Revises: 411b134a5ad6
Create Date: 2026-11-26 10:20:00.000000

"""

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


def _reference_targets(values: tuple[str, ...]) -> None:
    op.drop_constraint(op.f("ck_page_references_target_type"), "page_references", type_="check")
    listed = ", ".join(f"'{value}'" for value in values)
    op.create_check_constraint(
        op.f("ck_page_references_target_type"), "page_references", f"target_type IN ({listed})"
    )


def upgrade() -> None:
    _reference_targets(_TARGETS_AFTER)
    connection = op.get_bind()
    pages = sa.text("""
        SELECT p.id, p.content_json,
            (SELECT count(*) FROM page_references r WHERE r.page_id = p.id) AS stored
        FROM pages p WHERE p.content_json IS NOT NULL
    """)
    insert = sa.text("""
        INSERT INTO page_references (page_id, target_type, target_id)
        VALUES (:page_id, 'attachment', :target_id)
        ON CONFLICT DO NOTHING
    """)
    with connection.execute(pages.execution_options(yield_per=64)) as rows:
        for batch in rows.partitions(64):
            values = [
                {"page_id": row.id, "target_id": target_id}
                for row in batch
                for target_id in sorted(attachment_ids(row.content_json))[
                    : max(_MAX_REFERENCES - row.stored, 0)
                ]
            ]
            if values:
                connection.execute(insert, values)


def downgrade() -> None:
    op.execute("DELETE FROM page_references WHERE target_type = 'attachment'")
    _reference_targets(_TARGETS_BEFORE)
