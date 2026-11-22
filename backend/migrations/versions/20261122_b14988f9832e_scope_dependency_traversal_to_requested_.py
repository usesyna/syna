"""scope dependency traversal to requested rows

Revision ID: b14988f9832e
Revises: 293f75cd8af6
Create Date: 2026-11-22 11:42:52.213100

"""

import random
import time
from collections.abc import Callable, Sequence

from alembic import op
from psycopg.errors import LockNotAvailable
from sqlalchemy.exc import DBAPIError

revision: str = "b14988f9832e"
down_revision: str | Sequence[str] | None = "293f75cd8af6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LOCK_ATTEMPTS = 40
SET_LOCK_TIMEOUT = "SET LOCAL lock_timeout = '500ms'"


def _run_with_lock_retries(migrate: Callable[[], None]) -> None:
    context = op.get_context()
    if context.as_sql:
        op.execute(SET_LOCK_TIMEOUT)
        migrate()
        return

    connection = op.get_bind()
    attempts = 1 if context.opts.get("revision_applied") else LOCK_ATTEMPTS
    for attempt in range(1, attempts + 1):
        try:
            with connection.begin_nested():
                # On success the timeout also covers the revision stamp and later revisions.
                op.execute(SET_LOCK_TIMEOUT)
                migrate()
            return
        except DBAPIError as exc:
            if not isinstance(exc.orig, LockNotAvailable) or attempt == attempts:
                raise
            time.sleep(random.uniform(0.5, 2.0))


def upgrade() -> None:
    _run_with_lock_retries(_upgrade)


def downgrade() -> None:
    _run_with_lock_retries(_downgrade)


def _upgrade() -> None:
    # Keep the text comparison for legacy mirror IDs, including IDs that are not UUIDs.
    # Scalar lookups keep the recursive step keyed by the current item and its page.
    op.execute("""
        CREATE OR REPLACE FUNCTION memory_inputs_of(root uuid)
        RETURNS TABLE(input_id uuid, project_id uuid) LANGUAGE sql STABLE STRICT ROWS 8 AS $$
            WITH RECURSIVE inputs(id) AS (
                VALUES (root)
                UNION
                SELECT edge.id FROM inputs
                CROSS JOIN LATERAL (
                    SELECT unnest(snapshot.input_ids) FROM memory_item_inputs snapshot
                    WHERE snapshot.id = inputs.id
                    UNION ALL
                    SELECT unnest(block.input_ids) FROM automation_page_blocks block
                    WHERE block.page_id::text = (
                        SELECT mirror.external_id FROM memory_items mirror
                        WHERE mirror.id = inputs.id AND mirror.kind = 'page'
                    )
                    UNION ALL
                    SELECT evidence.source_id FROM memory_fact_evidence evidence
                    WHERE evidence.fact_id = inputs.id
                ) edge(id)
            )
            SELECT inputs.id, (SELECT source.project_id FROM memory_items source
                               WHERE source.id = inputs.id)
            FROM inputs WHERE inputs.id <> root
        $$
    """)
    # The page and rule keys come from the outer binding scan. Deduplicate within
    # each binding, which is unique by page and rule. The inner lookup must stay
    # correlated so the planner cannot expand the full memory dependency view.
    op.execute("""
        CREATE OR REPLACE VIEW block_input_dependencies AS
        SELECT block.page_id, block.rule_id, deps.input_id, deps.project_id
        FROM automation_page_blocks block
        CROSS JOIN LATERAL (
            SELECT direct.input_id, source.project_id
            FROM unnest(block.input_ids) direct(input_id)
            LEFT JOIN memory_items source ON source.id = direct.input_id
            UNION
            SELECT upstream.input_id, upstream.project_id
            FROM unnest(block.input_ids) direct(input_id)
            CROSS JOIN LATERAL (
                SELECT input_id, project_id FROM memory_input_dependencies
                WHERE item_id = direct.input_id
                OFFSET 0
            ) upstream
        ) deps
    """)


def _downgrade() -> None:
    op.execute("""
        CREATE OR REPLACE FUNCTION memory_inputs_of(root uuid)
        RETURNS TABLE(input_id uuid, project_id uuid) LANGUAGE sql STABLE STRICT ROWS 8 AS $$
            WITH RECURSIVE inputs(id) AS (
                VALUES (root)
                UNION
                SELECT edge.id FROM inputs
                CROSS JOIN LATERAL (
                    SELECT unnest(snapshot.input_ids) FROM memory_item_inputs snapshot
                    WHERE snapshot.id = inputs.id
                    UNION ALL
                    SELECT unnest(block.input_ids)
                    FROM memory_items mirror JOIN automation_page_blocks block
                      ON block.page_id::text = mirror.external_id
                    WHERE mirror.id = inputs.id AND mirror.kind = 'page'
                    UNION ALL
                    SELECT evidence.source_id FROM memory_fact_evidence evidence
                    WHERE evidence.fact_id = inputs.id
                ) edge(id)
            )
            SELECT inputs.id, source.project_id FROM inputs
            LEFT JOIN memory_items source ON source.id = inputs.id
            WHERE inputs.id <> root
        $$
    """)
    op.execute("""
        CREATE OR REPLACE VIEW block_input_dependencies AS
        WITH direct AS (
            SELECT page_id, rule_id, unnest(input_ids) AS input_id FROM automation_page_blocks
        )
        SELECT direct.*, source.project_id FROM direct
        LEFT JOIN memory_items source ON source.id = direct.input_id
        UNION
        SELECT direct.page_id, direct.rule_id, deps.input_id, deps.project_id
        FROM direct JOIN memory_input_dependencies deps ON deps.item_id = direct.input_id
    """)
