"""Backfill the agent that created rows through create_rows, from the audit of the call.

Revision ID: 5c1f8a3d6e72
Revises: 3b9e5c7a1d24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5c1f8a3d6e72"
down_revision: str | Sequence[str] | None = "3b9e5c7a1d24"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # The level the row was created at is the one its page.create event recorded in the workspace
    # it is in now. Without it the level is not known and the agent stays hidden. A record from an
    # earlier version of this change, made at the level the row had by then, is replaced too.
    op.execute(
        sa.text(
            """
            UPDATE pages SET created_by_agent = jsonb_build_object(
                'agent', created.agent,
                'token_id', created.token_id,
                'client_name', created.client_name,
                'user_id', pages.created_by_id,
                'level_rank', created.level_rank
            )
            FROM (
                SELECT DISTINCT ON (row_id)
                    row_id::uuid AS row_id,
                    CASE WHEN e.action = 'assistant.write' THEN 'assistant' ELSE 'mcp' END AS agent,
                    e.metadata ->> 'token_id' AS token_id,
                    CASE WHEN e.action = 'assistant.write' THEN NULL
                        ELSE NULLIF(e.metadata ->> 'client_name', '') END AS client_name,
                    (
                        SELECT (c.metadata ->> 'level_rank')::int
                        FROM audit_events c JOIN pages p ON p.id = row_id::uuid
                        WHERE c.action = 'page.create' AND c.target_type = 'page'
                            AND c.target_id = row_id AND c.workspace_id = p.workspace_id
                            AND c.metadata ->> 'level_rank' ~ '^[0-9]{1,4}$'
                        ORDER BY c.created_at LIMIT 1
                    ) AS level_rank
                FROM audit_events e,
                    jsonb_array_elements_text(e.metadata -> 'row_ids') AS row_id
                WHERE e.action IN ('mcp.write', 'assistant.write')
                    AND e.metadata ->> 'tool' = 'create_rows'
                    AND jsonb_typeof(e.metadata -> 'row_ids') = 'array'
                ORDER BY row_id, e.created_at
            ) AS created
            WHERE pages.id = created.row_id
                AND pages.kind = 'row'
                AND pages.created_by_id IS NOT NULL
                AND created.level_rank IS NOT NULL
            """
        )
    )


def downgrade() -> None:
    # The column stays, as it was before: what was recorded is not taken back.
    pass
