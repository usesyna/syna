"""Refresh search text from saved HTML sources.

Revision ID: f3ad86c225b7
Revises: f1b3280c4a6d
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from syna.files.extract import html_to_text
from syna.html_pages.document import decode

revision: str = "f3ad86c225b7"
down_revision: str | Sequence[str] | None = "f1b3280c4a6d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_HTML_MIRRORS = """
    SELECT m.id FROM memory_items m JOIN pages p ON m.external_id = CAST(p.id AS text)
    WHERE m.kind = 'page' AND p.kind = 'html'
"""


def upgrade() -> None:
    op.execute("LOCK TABLE pages IN SHARE ROW EXCLUSIVE MODE")
    connection = op.get_bind()
    sources = sa.text("SELECT id, state FROM pages WHERE kind = 'html'")
    refresh = sa.text("""
        UPDATE pages SET content_text = :body, memory_sync_requested_at = now()
        WHERE id = :id
    """)
    with connection.execute(sources.execution_options(yield_per=32)) as rows:
        for batch in rows.partitions(32):
            connection.execute(
                refresh,
                [
                    {"id": row.id, "body": html_to_text(decode(row.state)).replace("\0", "")}
                    for row in batch
                ],
            )

    # The mirror sweeper rebuilds the chunks and vectors from the updated page text.
    op.execute(f"DELETE FROM memory_chunks WHERE item_id IN ({_HTML_MIRRORS})")
    op.execute(f"DELETE FROM search_indexed_items WHERE item_id IN ({_HTML_MIRRORS})")
    op.execute(
        f"UPDATE memory_items SET body = '', summary = NULL, content_hash = '' "
        f"WHERE id IN ({_HTML_MIRRORS})"
    )


def downgrade() -> None:
    # The search text is derived from the unchanged source and can stay refreshed.
    pass
