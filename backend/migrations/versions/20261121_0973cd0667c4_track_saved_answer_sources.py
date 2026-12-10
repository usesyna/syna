"""track saved answer sources

Revision ID: 0973cd0667c4
Revises: 959dd1e16fe8
Create Date: 2026-11-21 12:21:30.666278

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0973cd0667c4"
down_revision: str | Sequence[str] | None = "959dd1e16fe8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "pages",
        sa.Column(
            "source_ids",
            postgresql.ARRAY(sa.UUID()),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
    )
    op.create_index(
        op.f("ix_pages_source_ids"), "pages", ["source_ids"], unique=False, postgresql_using="gin"
    )

    # Use the durable write record as well as the proposal. Deleting a conversation
    # cascades to its proposals, but must never release the resulting artifact.
    op.execute("""
        WITH writes AS (
            SELECT a.metadata->>'proposal_id' AS proposal,
                   jsonb_array_elements_text(CASE WHEN a.metadata->>'tool' = 'create_page'
                       THEN jsonb_build_array(a.target_id)
                       ELSE a.metadata->'row_ids' END)::uuid AS page
            FROM audit_events a WHERE a.action = 'assistant.write'
                AND a.metadata->>'tool' IN ('create_page', 'create_rows')
        )
        UPDATE pages SET source_ids = CASE WHEN p.id IS NULL THEN ARRAY[w.page]
            ELSE ARRAY(SELECT DISTINCT (s->>'id')::uuid FROM jsonb_array_elements(p.provenance) s)
            END
        FROM writes w LEFT JOIN ask_proposals p ON p.id::text = w.proposal
        WHERE pages.id = w.page
    """)
    from syna.db import lend_current_schema

    with lend_current_schema(op.get_bind()):
        op.run_async(_close_stale)


async def _close_stale(connection):
    from sqlalchemy.ext.asyncio import AsyncSession

    from syna.pages.models import Page
    from syna.pages.privacy import close_saved_pages

    # A missing proposal/source, or a restriction applied since the save,
    # leaves no reliable audience for the copied text.
    rows = await connection.execute(
        sa.text("""
        SELECT p.id FROM pages p WHERE EXISTS (
            SELECT 1 FROM unnest(p.source_ids) s(id)
            LEFT JOIN pages src ON src.id = s.id
            LEFT JOIN memory_items m ON m.id = s.id
            LEFT JOIN projects pr ON pr.id = coalesce(src.project_id, m.project_id)
            WHERE (pr.visibility = 'private' AND pr.id <> p.project_id)
               OR s.id = p.id OR src.audience_id IS NOT NULL OR m.audience_id IS NOT NULL
               OR src.trashed_at IS NOT NULL OR m.trashed_at IS NOT NULL
               OR greatest(src.level_rank, m.level_rank) > p.level_rank
               OR (src.id IS NULL AND m.id IS NULL)
        )
    """)
    )
    ids = list(rows.scalars())
    if ids:
        async with AsyncSession(
            bind=connection, join_transaction_mode="create_savepoint"
        ) as session:
            await close_saved_pages(
                session, list(await session.scalars(sa.select(Page).where(Page.id.in_(ids))))
            )
            await session.commit()


def downgrade() -> None:
    op.drop_index(op.f("ix_pages_source_ids"), table_name="pages", postgresql_using="gin")
    op.drop_column("pages", "source_ids")
