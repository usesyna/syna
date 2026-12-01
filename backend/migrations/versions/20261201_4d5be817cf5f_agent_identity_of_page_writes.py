"""Remember which agent wrote a page revision and the last change of a page.

Revision ID: 4d5be817cf5f
Revises: b4d81f2a6c07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "4d5be817cf5f"
down_revision: str | Sequence[str] | None = "b4d81f2a6c07"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("page_revisions", sa.Column("agent_token_id", sa.Uuid(), nullable=True))
    op.add_column("page_revisions", sa.Column("agent_client", sa.String(length=120), nullable=True))
    op.add_column(
        "pages",
        sa.Column("updated_by_agent", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    # The pages of the last week an agent changed last, as their latest agent revision tells:
    # its kind, client (from its label) and user, at the level it was kept at. No token then.
    op.execute(
        sa.text(
            r"""
            UPDATE pages SET updated_by_agent = writer.value
            FROM (
                SELECT DISTINCT ON (r.page_id)
                    r.page_id,
                    jsonb_build_object(
                        'agent', r.agent,
                        'token_id', NULL,
                        'client_name', CASE
                            WHEN r.label = 'Claude Code session note' THEN 'Claude Code'
                            WHEN r.agent = 'mcp' THEN NULLIF(
                                substring(
                                    r.label FROM '^Written by an agent through MCP \((.+)\)$'
                                ),
                                'unknown client'
                            )
                        END,
                        'user_id', r.created_by_id,
                        'level_rank', r.level_rank
                    ) AS value
                FROM page_revisions r
                JOIN pages p ON p.id = r.page_id
                WHERE r.agent IS NOT NULL
                    AND r.page_version = p.version
                    AND r.created_at >= p.updated_at
                    AND p.updated_at > now() - interval '7 days'
                ORDER BY r.page_id, r.created_at DESC
            ) AS writer
            WHERE pages.id = writer.page_id
            """
        )
    )


def downgrade() -> None:
    op.drop_column("pages", "updated_by_agent")
    op.drop_column("page_revisions", "agent_client")
    op.drop_column("page_revisions", "agent_token_id")
