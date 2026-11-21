"""record inserted answers on pages

Revision ID: 2c47ac0d5b43
Revises: ee42eb066cd1
Create Date: 2026-11-21 15:06:10.973239

"""

import re
from collections import defaultdict
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine
from sqlalchemy.util import await_only

from syna.pages import document

revision: str = "2c47ac0d5b43"
down_revision: str | Sequence[str] | None = "ee42eb066cd1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_BLOCK_UUID = re.compile(rb"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


async def _mark_answer_states(connection: AsyncConnection) -> None:
    # Revisions only store Yjs state, including copies that once kept the original block id.
    recorded = defaultdict(set)
    for block_id, workspace_id in await connection.execute(
        sa.text("SELECT id::text AS block_id, workspace_id FROM page_answer_provenance")
    ):
        recorded[workspace_id].add(block_id)
    candidates = sa.text(
        """
        SELECT d.page_id, p.workspace_id, d.state
        FROM (
            SELECT id AS page_id, state FROM pages
            UNION ALL
            SELECT page_id, state FROM page_revisions
        ) d JOIN pages p ON p.id = d.page_id
        WHERE NOT p.has_inserted_answer AND d.state IS NOT NULL
          AND (position('writingAnswer'::bytea in d.state) > 0
               OR p.workspace_id IN (SELECT workspace_id FROM page_answer_provenance))
        """
    )
    marked = set()
    async with connection.stream(candidates) as rows:
        async for page_id, workspace_id, state in rows:
            if page_id in marked:
                continue
            ids = recorded.get(workspace_id, ())
            if b"writingAnswer" not in state and not any(
                match.group().decode("ascii") in ids for match in _BLOCK_UUID.finditer(state)
            ):
                continue
            if any(
                node["type"] == "writingAnswer"
                or (node["type"] == "blockContainer" and node.get("attrs", {}).get("id") in ids)
                for node in document.nodes(document.to_json(document.load(state)))
            ):
                marked.add(page_id)
    if marked:
        await connection.execute(
            sa.text("UPDATE pages SET has_inserted_answer = true WHERE id = ANY(:ids)"),
            {"ids": list(marked)},
        )


def upgrade() -> None:
    op.add_column(
        "pages",
        sa.Column(
            "has_inserted_answer", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        if_not_exists=True,
    )
    bind = op.get_bind()
    if sa.inspect(bind).has_table("page_writing_answers"):
        op.execute(
            """
            UPDATE pages SET has_inserted_answer = true
            WHERE id IN (SELECT page_id FROM page_writing_answers)
            """
        )
    op.execute(
        """
        UPDATE pages SET has_inserted_answer = true
        WHERE id IN (SELECT page_id FROM page_answer_provenance)
           OR content_json @? '$.** ? (@.type == "writingAnswer")'
           OR EXISTS (
               SELECT 1
               FROM audit_events e
               WHERE e.workspace_id = pages.workspace_id
                 AND e.action = 'page.insert_answer' AND e.outcome = 'success'
                 AND e.target_type = 'page' AND e.target_id = pages.id::text
           )
        """
    )
    # Prior copies kept the block id even when the originating page was purged.
    op.execute(
        """
        UPDATE pages SET has_inserted_answer = true
        WHERE NOT has_inserted_answer AND EXISTS (
            SELECT 1
            FROM jsonb_path_query(content_json, '$.** ? (@.type == "blockContainer")') AS block
            JOIN page_answer_provenance a ON a.workspace_id = pages.workspace_id
                 AND a.id::text = block #>> '{attrs,id}'
        )
        """
    )
    await_only(_mark_answer_states(AsyncConnection(AsyncEngine(bind.engine), bind)))
    op.drop_table("page_answer_provenance")


def downgrade() -> None:
    op.drop_column("pages", "has_inserted_answer")
    op.create_table(
        "page_answer_provenance",
        sa.Column(
            "id",
            sa.UUID(),
            server_default=sa.text("gen_random_uuid()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column("page_id", sa.UUID(), autoincrement=False, nullable=True),
        sa.Column("workspace_id", sa.UUID(), autoincrement=False, nullable=False),
        sa.Column("source_ids", postgresql.ARRAY(sa.UUID()), autoincrement=False, nullable=False),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["page_id"],
            ["pages.id"],
            name=op.f("fk_page_answer_provenance_page_id_pages"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_page_answer_provenance_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_page_answer_provenance")),
    )
    op.create_index(
        op.f("ix_page_answer_provenance_workspace_id"),
        "page_answer_provenance",
        ["workspace_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_page_answer_provenance_page_id"),
        "page_answer_provenance",
        ["page_id"],
        unique=False,
    )
