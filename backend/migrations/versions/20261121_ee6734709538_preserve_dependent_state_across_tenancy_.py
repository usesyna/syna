"""preserve dependent state across tenancy trash

Revision ID: ee6734709538
Revises: 739c62549cdc
Create Date: 2026-11-21 12:58:23.488485

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

revision: str = "ee6734709538"
down_revision: str | Sequence[str] | None = "739c62549cdc"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


TRASHED = sa.text(
    "SELECT DISTINCT projects.workspace_id FROM projects "
    "JOIN workspaces ON workspaces.id = projects.workspace_id "
    "WHERE projects.trashed_at IS NOT NULL AND workspaces.trashed_at IS NULL"
)


async def _recheck_existing_trash(connection: AsyncConnection, workspaces: list) -> None:
    from syna.automations.provenance import recheck_workspace

    async with AsyncSession(bind=connection, join_transaction_mode="create_savepoint") as session:
        for workspace_id in workspaces:
            await recheck_workspace(session, workspace_id)
        await session.commit()


def upgrade() -> None:
    op.add_column(
        "automation_page_blocks",
        sa.Column(
            "suspended_content",
            postgresql.JSONB(none_as_null=True, astext_type=sa.Text()),
            nullable=True,
        ),
    )
    op.add_column("projects", sa.Column("trash_replacement_id", sa.Uuid(), nullable=True))
    # Older early exits from Ask could store a rewrite without its history sources.
    op.execute(
        "UPDATE ask_turns SET query = NULL WHERE query <> question AND cardinality(item_ids) = 0"
    )
    if not op.get_context().as_sql and (workspaces := list(op.get_bind().scalars(TRASHED))):
        from syna.db import lend_current_schema

        with lend_current_schema(op.get_bind()):
            op.run_async(_recheck_existing_trash, workspaces)


def downgrade() -> None:
    op.execute("LOCK TABLE workspaces, projects IN SHARE MODE")
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM workspaces WHERE trashed_at IS NOT NULL)
                OR EXISTS (SELECT FROM projects WHERE trashed_at IS NOT NULL) THEN
                RAISE EXCEPTION
                    'Restore or purge all workspace and project trash before downgrading';
            END IF;
        END
        $$;
        """
    )
    op.drop_column("projects", "trash_replacement_id")
    op.drop_column("automation_page_blocks", "suspended_content")
