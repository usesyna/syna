"""blank row mirrors awaiting rebuild

Revision ID: cd50edb7fdbf
Revises: dd9b668576ba
Create Date: 2026-11-17 10:12:01.051876

"""

from collections.abc import Sequence

from alembic import op

revision: str = "cd50edb7fdbf"
down_revision: str | Sequence[str] | None = "dd9b668576ba"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Mirrors of rows still marked for a rebuild (see 78915f9e409b): their text may
# hold titles and values of related rows that were raised since.
_MARKED = """
    SELECT m.id FROM memory_items m JOIN pages p ON m.external_id = CAST(p.id AS text)
    WHERE m.kind = 'page' AND p.kind = 'row' AND p.memory_sync_requested_at IS NOT NULL
"""


def upgrade() -> None:
    # Nothing of the old text stays readable or searchable until the sweeper of
    # the page mirrors writes it again: the body and the summary are emptied, the
    # chunks and their vectors removed, and the index entry dropped. The content
    # hash no text hashes to makes the next mirror, even with the same text as
    # before, a change that builds the chunks again.
    op.execute(f"DELETE FROM memory_chunks WHERE item_id IN ({_MARKED})")
    op.execute(f"DELETE FROM search_indexed_items WHERE item_id IN ({_MARKED})")
    op.execute(
        f"UPDATE memory_items SET body = '', summary = NULL, content_hash = '' "
        f"WHERE id IN ({_MARKED})"
    )


def downgrade() -> None:
    pass
