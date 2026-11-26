"""record the agent and upload batch of attachments

The access token and client of a file in memory come from its memory item. The
files of a project already stored are grouped into batches per uploader (the
token, else the person): a file uploaded within 90 seconds of the previous one
joins its batch, which gets a new id of its own. The rows are filled in committed
batches, one project at a time for the upload batches.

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


# The files of one project without a batch, in batches per uploader: a new batch where
# a file comes more than 90 seconds after the previous one of its uploader.
_GROUP_PROJECT = """
    WITH ordered AS (
        SELECT id, created_at,
            coalesce(created_by_token_id, created_by_id) AS uploader,
            lag(created_at) OVER (
                PARTITION BY coalesce(created_by_token_id, created_by_id)
                ORDER BY created_at, id
            ) AS previous
        FROM attachments
        WHERE project_id = :project_id AND upload_batch_id IS NULL
            AND purpose IN ('memory_file', 'page', 'import_asset')
    ), numbered AS (
        SELECT id, uploader, created_at,
            sum(
                CASE WHEN previous IS NULL OR created_at - previous > interval '90 seconds'
                THEN 1 ELSE 0 END
            ) OVER (PARTITION BY uploader ORDER BY created_at, id) AS batch
        FROM ordered
    ), batches AS (
        SELECT id, first_value(id) OVER (
            PARTITION BY uploader, batch ORDER BY created_at, id
        ) AS first_id
        FROM numbered
    ), ids AS (
        SELECT first_id, gen_random_uuid() AS batch_id FROM batches GROUP BY first_id
    )
    UPDATE attachments a SET upload_batch_id = ids.batch_id
    FROM batches JOIN ids USING (first_id)
    WHERE batches.id = a.id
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
        # One project at a time.
        connection = op.get_bind()
        projects = connection.execute(
            sa.text("""
                SELECT DISTINCT project_id FROM attachments
                WHERE upload_batch_id IS NULL AND project_id IS NOT NULL
                    AND purpose IN ('memory_file', 'page', 'import_asset')
            """)
        ).scalars()
        for project_id in projects.all():
            connection.execute(sa.text(_GROUP_PROJECT), {"project_id": project_id})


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
