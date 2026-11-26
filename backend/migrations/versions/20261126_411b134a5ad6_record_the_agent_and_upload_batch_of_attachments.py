"""record the agent and upload batch of attachments

The access token and client of a file in memory come from its memory item, filled
in committed batches. The files already stored keep no upload batch: the files of a
project group the ones of an uploader without a batch they chose as they read them
(``syna.files.library``), so nothing needs to be written for them, and a file a
writer older than the columns stores meanwhile groups the same way.

Revision ID: 411b134a5ad6
Revises: 8e4dbf105a43
Create Date: 2026-11-26 10:10:00.000000

"""

import uuid
from collections.abc import Callable, Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "411b134a5ad6"
down_revision: str | Sequence[str] | None = "8e4dbf105a43"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_ROWS_PER_BATCH = 5000


def _copy_agents(after: str, limit: str) -> str:
    return f"""
        UPDATE attachments a
        SET created_by_token_id = mi.created_by_token_id, client_name = mi.client_name
        FROM memory_files mf JOIN memory_items mi ON mi.id = mf.item_id
        WHERE mf.attachment_id = a.id AND a.id IN (
            SELECT mf.attachment_id FROM memory_files mf
            JOIN memory_items mi ON mi.id = mf.item_id
            WHERE mf.attachment_id > '{after}'
                AND (mi.created_by_token_id IS NOT NULL OR mi.client_name IS NOT NULL)
            ORDER BY mf.attachment_id LIMIT {limit}
        )
        RETURNING a.id
    """


def upgrade() -> None:
    # Every step can run again after a failure, and none holds a lock on the table for
    # longer than a moment: the columns come empty (the flag with its constant default),
    # then they are filled in committed batches.
    op.execute("ALTER TABLE attachments ADD COLUMN IF NOT EXISTS created_by_token_id UUID")
    op.execute("ALTER TABLE attachments ADD COLUMN IF NOT EXISTS client_name VARCHAR(120)")
    op.execute("ALTER TABLE attachments ADD COLUMN IF NOT EXISTS upload_batch_id UUID")
    op.execute(
        "ALTER TABLE attachments "
        "ADD COLUMN IF NOT EXISTS upload_batch_chosen BOOLEAN NOT NULL DEFAULT false"
    )
    with op.get_context().autocommit_block():
        _in_batches(_copy_agents)


def _in_batches(statement: Callable[[str, str], str]) -> None:
    """Run an update over the rows after an id, a batch at a time in id order, each batch
    committed on its own (in an autocommit block), until it returns no id."""
    after = str(uuid.UUID(int=0))
    connection = op.get_bind()
    while (
        ids := connection.execute(sa.text(statement(after, str(_ROWS_PER_BATCH)))).scalars().all()
    ):
        after = str(max(ids))


def downgrade() -> None:
    op.drop_column("attachments", "upload_batch_chosen")
    op.drop_column("attachments", "upload_batch_id")
    op.drop_column("attachments", "client_name")
    op.drop_column("attachments", "created_by_token_id")
