"""restore indexed children of writing answers

Revision ID: c3439d323acf
Revises: dd473e739dcf, 0973cd0667c4, b85f571b1a78
Create Date: 2026-11-21 13:43:55.693981

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

from syna.pages import document

revision: str = "c3439d323acf"
down_revision: str | Sequence[str] | None = ("dd473e739dcf", "0973cd0667c4", "b85f571b1a78")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    connection = op.get_bind()
    pages = sa.text("""
        SELECT id, state, content_text, content_json FROM pages
        WHERE state IS NOT NULL AND id IN (SELECT page_id FROM page_writing_answers)
        ORDER BY id FOR NO KEY UPDATE
    """).execution_options(yield_per=32)
    repair = sa.text("""
        UPDATE pages SET content_text = :plain, content_json = :snapshot,
                         memory_sync_requested_at = now()
        WHERE id = :id
    """).bindparams(sa.bindparam("snapshot", type_=JSONB))
    for page in connection.execute(pages):
        plain, snapshot = document.derive(document.load(page.state))
        if snapshot is not None and (plain != page.content_text or snapshot != page.content_json):
            connection.execute(repair, {"plain": plain, "snapshot": snapshot, "id": page.id})


def downgrade() -> None:
    # The cached text and references remain valid when running the previous version.
    pass
