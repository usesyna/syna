"""record content dependencies

Revision ID: afa05deda3c9
Revises: 2c47ac0d5b43, cd19b27b57d2
Create Date: 2026-11-21 13:00:05.358252

"""

import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "afa05deda3c9"
down_revision: str | Sequence[str] | None = ("2c47ac0d5b43", "cd19b27b57d2")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "content_dependencies",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("target_id", sa.Uuid(), nullable=False),
        sa.Column("target_kind", sa.String(length=24), nullable=False),
        sa.Column("source_ids", postgresql.ARRAY(sa.UUID()), nullable=False),
        sa.Column(
            "provenance",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
        sa.Column("element_ids", postgresql.ARRAY(sa.Text()), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_content_dependencies_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_content_dependencies")),
    )
    op.create_index(
        op.f("ix_content_dependencies_source_ids"),
        "content_dependencies",
        ["source_ids"],
        unique=False,
        postgresql_using="gin",
    )
    op.create_index(
        op.f("ix_content_dependencies_target_id"),
        "content_dependencies",
        ["target_id"],
        unique=False,
    )
    op.execute("""
        INSERT INTO content_dependencies(workspace_id, target_kind, target_id, source_ids)
        SELECT workspace_id, 'page', id, source_ids FROM pages WHERE cardinality(source_ids) > 0
    """)
    from syna.db import lend_current_schema

    with lend_current_schema(op.get_bind()):
        op.run_async(_recover_writes)
    # Earlier rendered images and archives do not identify the generated content they contain.
    op.execute(
        "UPDATE whiteboards SET preview = NULL, preview_type = NULL WHERE preview IS NOT NULL"
    )
    op.execute("""
        UPDATE exports e SET contents = NULL WHERE e.contents IS NOT NULL AND EXISTS (
            SELECT 1 FROM audit_events a WHERE a.workspace_id = e.workspace_id
            AND (a.action IN ('assistant.write', 'page.change_privacy')
                 OR a.target_type = 'automation_rule')
        )
    """)
    op.execute("""
        UPDATE pages child SET parent_id = NULL FROM pages parent
        JOIN audiences a ON a.id = parent.audience_id
        WHERE child.parent_id = parent.id AND child.audience_id IS DISTINCT FROM parent.audience_id
          AND a.closed_at IS NOT NULL AND child.kind <> 'row'
    """)
    op.execute("""
        UPDATE whiteboards b SET parent_page_id = NULL FROM pages p
        JOIN audiences a ON a.id = p.audience_id AND a.closed_at IS NOT NULL
        WHERE b.parent_page_id = p.id
    """)


async def _copy_sources(session, write, source_id, copy_id):
    """Match unique paths of kinds and titles in the two trees at duplication."""
    rows = await session.execute(
        sa.text("""
        WITH RECURSIVE copy_stamp AS (
            SELECT created_at FROM pages WHERE id = :copy_id
        ), at_copy AS MATERIALIZED (
            SELECT p.id, p.kind, p.title, p.created_at,
                   CASE WHEN move.target_id IS NULL THEN p.parent_id
                        ELSE (move.metadata->'from'->>'parent_id')::uuid END AS parent_id,
                   NOT EXISTS (
                       SELECT 1 FROM audit_events rename
                       WHERE rename.workspace_id = p.workspace_id
                         AND rename.target_id = p.id::text AND rename.action = 'page.rename'
                         AND rename.created_at > :created_at
                   ) AS title_known
            FROM pages p
            LEFT JOIN LATERAL (
                SELECT target_id, metadata FROM audit_events a
                WHERE a.workspace_id = p.workspace_id AND a.target_id = p.id::text
                  AND a.action = 'page.move' AND a.created_at > :created_at
                ORDER BY a.created_at, a.id LIMIT 1
            ) move ON true
            WHERE p.workspace_id = :workspace_id AND p.created_at <= :created_at
        ), paths AS (
            SELECT id, id = :copy_id AS copied, ARRAY[]::text[] AS path, true AS verified
            FROM at_copy WHERE id IN (:source_id, :copy_id)
            UNION ALL
            SELECT p.id, parent.copied, parent.path || ARRAY[p.kind::text, p.title],
                   parent.verified AND p.title_known
            FROM paths parent JOIN at_copy p ON p.parent_id = parent.id
            WHERE (p.created_at = (SELECT created_at FROM copy_stamp)) = parent.copied
        ), unique_paths AS (
            SELECT path, copied, (array_agg(id))[1] AS id
            FROM paths GROUP BY path, copied HAVING count(*) = 1 AND bool_and(verified)
        )
        SELECT copy.id, coalesce(source.id, :source_id)
        FROM paths copy
        LEFT JOIN unique_paths matched ON matched.copied AND matched.id = copy.id
        LEFT JOIN unique_paths source ON NOT source.copied AND source.path = matched.path
        WHERE copy.copied
    """),
        {
            "workspace_id": write.workspace_id,
            "created_at": write.created_at,
            "source_id": source_id,
            "copy_id": copy_id,
        },
    )
    return dict(rows.all())


async def _recover_writes(connection):
    from sqlalchemy.ext.asyncio import AsyncSession

    from syna.ask.provenance import InConversation, Place
    from syna.audiences.models import Audience
    from syna.auth.principal import principal_of_user
    from syna.errors import ApiError
    from syna.memory.models import MemoryItem
    from syna.messaging.models import Message
    from syna.pages import dependencies, privacy
    from syna.pages.models import ContentDependency, Page
    from syna.whiteboards.models import Whiteboard

    # An audit entry survives its proposal. Without the proposal or previously recorded
    # inputs, that write must be withdrawn. The proposal id cannot resolve as a source.
    writes = await connection.execute(
        sa.text("""
        SELECT a.id, a.actor_user_id, a.target_id, a.target_type, a.metadata,
               p.provenance, p.result, a.workspace_id, a.action, a.created_at,
               CASE WHEN a.action = 'automation_rule.detach_block' THEN (
                   SELECT r.input_ids FROM automation_runs r
                   WHERE r.rule_id::text = a.target_id AND r.written_count > 0
                     AND r.finished_at <= a.created_at
                   ORDER BY r.finished_at DESC LIMIT 1
               ) END AS block_inputs
        FROM audit_events a LEFT JOIN ask_proposals p ON p.id::text = a.metadata->>'proposal_id'
        WHERE a.action IN ('page.duplicate', 'automation_rule.detach_block')
            OR (a.action = 'mcp.write' AND a.metadata->>'tool' = 'duplicate_row')
            OR (a.action = 'assistant.write' AND a.metadata->>'tool' IN (
                'create_page', 'update_page', 'create_rows', 'update_row', 'add_fact',
                'create_note', 'post_message', 'create_whiteboard',
                'add_whiteboard_diagram', 'add_whiteboard_elements'
            ))
        ORDER BY a.created_at, a.id
    """)
    )
    types = {"page": Page, "memory_item": MemoryItem, "whiteboard": Whiteboard, "message": Message}
    pending = []
    async with AsyncSession(bind=connection, join_transaction_mode="create_savepoint") as session:
        for write in writes:
            data = write.metadata
            kind = {"database_row": "page", "database": "page", "conversation": "message"}.get(
                write.target_type, write.target_type
            )
            ids = data.get("row_ids") or [data.get("message_id", write.target_id)]
            provenance = write.provenance or []
            inputs = [uuid.UUID(src["id"]) for src in provenance]
            copy_sources = {}
            if write.action == "page.duplicate" or data.get("tool") == "duplicate_row":
                inputs = [uuid.UUID(data.get("source_id") or data["source_row_id"])]
                if data.get("include_subpages"):
                    copy_sources = await _copy_sources(
                        session, write, inputs[0], uuid.UUID(write.target_id)
                    )
                    ids = list(copy_sources) or ids
            elif write.action == "automation_rule.detach_block":
                kind, ids = "page", [data["page_id"]]
                inputs = write.block_inputs
                if not inputs:
                    continue
            elif write.provenance is None:
                inputs = None
            if inputs == [] or data.get("elements") == 0:
                continue
            for value in ids:
                target = await session.get(types[kind], uuid.UUID(str(value)))
                if target is None:
                    continue
                if kind == "page" and target.audience_id:
                    audience = await session.get(Audience, target.audience_id)
                    if audience.closed_at:
                        continue
                if kind == "message" and target.deleted_at:
                    continue
                sources = [copy_sources[target.id]] if target.id in copy_sources else inputs
                if sources is None:
                    sources = (target.source_ids if kind == "page" else []) or [write.id]
                elements = None
                if data.get("tool") in ("add_whiteboard_elements", "add_whiteboard_diagram"):
                    scene = await session.scalar(
                        sa.select(Whiteboard.content_json).where(Whiteboard.id == target.id)
                    )
                    drawing = (scene or {}).get("elements", [])
                    created = {
                        e["id"] for e in (write.result or {}).get("created", []) if "id" in e
                    }
                    # Older diagram results omit node ids. Cover the existing scene in that case.
                    elements = [
                        e["id"]
                        for e in drawing
                        if not created or e["id"] in created or e.get("containerId") in created
                    ]
                dep = await dependencies.record(
                    session,
                    write.workspace_id,
                    kind,
                    target.id,
                    sources,
                    provenance=provenance,
                    elements=elements,
                )
                if dep is not None:
                    placement = (
                        InConversation(target.conversation_id)
                        if kind == "message"
                        else Place(target.workspace_id, target.project_id, target.level_rank)
                    )
                    pending.append((dep, placement, write.actor_user_id))
        await session.flush()
        for dep, placement, author in pending:
            # Closing an earlier copy can already have consumed this dependency.
            if not await session.scalar(
                sa.select(ContentDependency.id).where(ContentDependency.id == dep.id)
            ):
                continue
            principal = await principal_of_user(session, author or uuid.UUID(int=0))
            try:
                await dependencies.check_records(session, principal, [dep], placement)
            except ApiError:
                await session.delete(dep)
                await session.flush()
                pages = []
                if dep.target_kind == "page":
                    pages = [await session.get_one(Page, dep.target_id)]
                await privacy.withdraw_records(session, [dep], pages)
        await session.commit()


def downgrade() -> None:
    op.execute("""
        UPDATE pages SET source_ids = deps.ids FROM (
            SELECT target_id, array_agg(DISTINCT source_id) AS ids FROM content_dependencies
            CROSS JOIN LATERAL unnest(source_ids) AS source_id WHERE target_kind = 'page'
            GROUP BY target_id
        ) deps WHERE pages.id = deps.target_id
    """)
    op.drop_index(op.f("ix_content_dependencies_target_id"), table_name="content_dependencies")
    op.drop_index(
        op.f("ix_content_dependencies_source_ids"),
        table_name="content_dependencies",
        postgresql_using="gin",
    )
    op.drop_table("content_dependencies")
