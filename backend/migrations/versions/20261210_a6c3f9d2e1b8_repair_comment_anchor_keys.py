"""repair comment anchors stored under a key the editor cannot read

Revision ID: a6c3f9d2e1b8
Revises: 4d8e2a6c1f93
Create Date: 2026-12-10 10:00:00.000000

"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from syna.config import get_settings
from syna.pages import document

revision: str = "a6c3f9d2e1b8"
down_revision: str | Sequence[str] | None = "4d8e2a6c1f93"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The keys the earlier server wrote: 16 hexadecimal digits after the two dashes.
_LEGACY = "encode(state, 'escape') ~ 'commentAnchor--[0-9a-f]{16}'"


log = logging.getLogger(__name__)


def upgrade() -> None:
    if op.get_context().as_sql:
        # The pages to repair are found in the database, which a script cannot do: it stops
        # where there is something to repair, so that the revision is not recorded as applied.
        op.execute(
            "DO $$ BEGIN IF EXISTS (SELECT 1 FROM pages WHERE " + _LEGACY + ") OR EXISTS ("
            "SELECT 1 FROM page_revisions WHERE " + _LEGACY + ") THEN RAISE EXCEPTION "
            "'Comment anchors need repairing: run this revision online'; END IF; END $$"
        )
        return
    bind = op.get_bind()
    limit = get_settings().realtime_max_document_bytes
    pages = sa.table(
        "pages",
        sa.column("id", sa.UUID()),
        sa.column("state", sa.LargeBinary()),
        sa.column("content_text", sa.Text()),
        sa.column("content_json", postgresql.JSONB()),
        sa.column("version", sa.Integer()),
    )
    revisions = sa.table(
        "page_revisions", sa.column("id", sa.UUID()), sa.column("state", sa.LargeBinary())
    )
    for table in (pages, revisions):
        ids = bind.execute(sa.select(table.c.id).where(sa.text(_LEGACY))).scalars().all()
        for row_id in ids:
            # One row at a time, locked: a save in between cannot be overwritten.
            state = bind.execute(
                sa.select(table.c.state).where(table.c.id == row_id).with_for_update()
            ).scalar_one_or_none()
            if state is None:
                # Purged since it was listed: nothing left to repair.
                continue
            doc = document.load(state)
            if not document.repair_anchor_keys(doc):
                continue
            repaired = doc.get_update()
            if len(repaired) > limit:
                # Past the size the server accepts: leave it as it was, and say which.
                log.warning(
                    "Comment anchors of %s %s not repaired: the result would exceed %s bytes",
                    table.name,
                    row_id,
                    limit,
                )
                continue
            values: dict[str, object] = {"state": repaired}
            if table is pages:
                text, snapshot = document.derive(doc)
                values |= {
                    "content_text": text,
                    "content_json": snapshot,
                    "version": pages.c.version + 1,
                }
            bind.execute(table.update().where(table.c.id == row_id).values(**values))


def downgrade() -> None:
    # The anchors stay under the key the editor reads.
    pass
