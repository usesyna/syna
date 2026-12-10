"""recover legacy page dependencies and rebuild conversation transcripts

Revision ID: 4da178fc5270
Revises: 547263946591

"""

import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.ext.asyncio import AsyncSession

revision: str = "4da178fc5270"
down_revision: str | Sequence[str] | None = "547263946591"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    from syna.db import lend_current_schema

    with lend_current_schema(op.get_bind()):
        op.run_async(_recover)


async def _copy_sources(session, copy):
    return await session.execute(
        sa.text("""
        WITH RECURSIVE level_history AS (
            SELECT NOT EXISTS (
                SELECT 1 FROM audit_events a WHERE a.workspace_id = :workspace
                  AND a.action = 'page.change_level' AND a.created_at > :copied_at
            ) AS unchanged
        ), history AS (
            SELECT p.id, p.kind::text AS kind, p.trashed_at,
                   CASE WHEN (SELECT unchanged FROM level_history) THEN p.level_rank END
                     AS level_rank,
                   CASE WHEN NOT EXISTS (
                       SELECT 1 FROM audit_events a WHERE a.workspace_id = :workspace
                         AND a.target_id = p.id::text AND a.action = 'page.rename'
                         AND a.created_at > :copied_at
                   ) THEN p.title::text END AS title,
                   CASE WHEN move.id IS NULL THEN p.parent_id
                        ELSE (move.metadata->'from'->>'parent_id')::uuid END AS parent_id,
                   p.created_at = :stamp AS copied
            FROM pages p
            LEFT JOIN LATERAL (
                SELECT id, metadata FROM audit_events a
                WHERE a.workspace_id = :workspace AND a.target_id = p.id::text
                  AND a.action = 'page.move' AND a.created_at > :copied_at
                ORDER BY a.created_at, a.id LIMIT 1
            ) move ON true
            WHERE p.workspace_id = :workspace AND p.created_at <= :copied_at
            UNION ALL
            SELECT a.target_id::uuid, a.metadata->>'kind', NULL, NULL, NULL,
                   CASE WHEN move.id IS NULL THEN (a.metadata->>'parent_id')::uuid
                        ELSE (move.metadata->'to'->>'parent_id')::uuid END,
                   false
            FROM audit_events a
            LEFT JOIN LATERAL (
                SELECT id, metadata FROM audit_events moved
                WHERE moved.workspace_id = :workspace AND moved.target_id = a.target_id
                  AND moved.action = 'page.move' AND moved.created_at <= :copied_at
                ORDER BY moved.created_at DESC, moved.id DESC LIMIT 1
            ) move ON true
            WHERE a.workspace_id = :workspace AND a.action = 'page.create'
              AND a.created_at < :copied_at
              AND NOT EXISTS (SELECT 1 FROM pages p WHERE p.id = a.target_id::uuid)
              AND NOT EXISTS (
                  SELECT 1 FROM audit_events purged WHERE purged.workspace_id = :workspace
                    AND purged.target_id = a.target_id AND purged.action = 'page.purge'
                    AND purged.created_at < :copied_at
              )
        ), at_copy AS MATERIALIZED (
            SELECT p.*
            FROM history p
            WHERE p.copied OR p.id = :source OR (
                p.kind IN ('doc', 'database', 'row')
                AND (p.trashed_at IS NULL OR p.trashed_at > :copied_at)
                AND (
                    SELECT a.action FROM audit_events a
                    WHERE a.workspace_id = :workspace AND a.target_id = p.id::text
                      AND a.action IN ('page.trash', 'page.restore')
                      AND a.outcome = 'success' AND a.created_at <= :copied_at
                    ORDER BY a.created_at DESC, a.id DESC LIMIT 1
                ) IS DISTINCT FROM 'page.trash'
                AND (
                    SELECT a.metadata->>'private' FROM audit_events a
                    WHERE a.workspace_id = :workspace AND a.created_at <= :copied_at
                      AND a.outcome = 'success' AND a.metadata ? 'private'
                      AND (
                          (a.action = 'page.create' AND a.target_id = p.id::text)
                          OR (a.action = 'page.change_privacy' AND (
                              a.target_id = p.id::text OR a.metadata->'page_ids' ? p.id::text
                          ))
                      )
                    ORDER BY a.created_at DESC, a.id DESC LIMIT 1
                ) IS DISTINCT FROM 'true'
            )
        ), paths AS (
            SELECT id, copied, level_rank, ARRAY[]::text[] AS kinds, ARRAY[]::text[] AS titles,
                   ARRAY[id] AS ancestors
            FROM at_copy WHERE id IN (:source, :copy)
            UNION ALL
            SELECT p.id, p.copied, p.level_rank, parent.kinds || p.kind, parent.titles || p.title,
                   parent.ancestors || p.id
            FROM paths parent JOIN at_copy p ON p.parent_id = parent.id
            WHERE p.copied = parent.copied AND NOT p.id = ANY(parent.ancestors)
        )
        SELECT p.id,
               coalesce(
                   array_agg(source.id) FILTER (WHERE source.id IS NOT NULL),
                   ARRAY(SELECT id FROM paths WHERE NOT copied) || ARRAY[CAST(:source AS uuid)]
               ) AS inputs,
               count(source.id) = 0 AS unbounded
        FROM at_copy p
        LEFT JOIN paths copied ON copied.copied AND copied.id = p.id
        LEFT JOIN paths source ON NOT source.copied AND source.kinds = copied.kinds
          AND (source.level_rank = copied.level_rank
               OR source.level_rank IS NULL OR copied.level_rank IS NULL)
          AND NOT EXISTS (
              SELECT 1 FROM unnest(source.titles, copied.titles) AS t(source, copied)
              WHERE t.source <> t.copied
          )
        WHERE p.copied AND p.id <> :copy AND NOT EXISTS (
            SELECT 1 FROM content_dependencies d
            WHERE d.target_kind = 'page' AND d.target_id = p.id AND d.created_at = :stamp
        )
        GROUP BY p.id
        """),
        {
            "workspace": copy.workspace_id,
            "source": uuid.UUID(copy.source_id),
            "copy": copy.id,
            "stamp": copy.page_created_at,
            "copied_at": copy.created_at,
        },
    )


async def _open_page(session, page_id):
    from syna.audiences.models import Audience
    from syna.pages.models import Page

    return await session.scalar(
        sa.select(Page)
        .outerjoin(Audience, Audience.id == Page.audience_id)
        .where(Page.id == page_id, Audience.closed_at.is_(None))
    )


async def _restrict_if_needed(session, page, inputs, actor_id, *, uncertain):
    from syna.ask.provenance import Place
    from syna.auth.principal import principal_of_user
    from syna.errors import ApiError
    from syna.pages import dependencies, privacy

    dep = await dependencies.record(session, page.workspace_id, "page", page.id, inputs)
    if not uncertain and dep is not None:
        principal = await principal_of_user(session, actor_id or uuid.UUID(int=0))
        try:
            await dependencies.check_records(
                session,
                principal,
                [dep],
                Place(page.workspace_id, page.project_id, page.level_rank),
            )
        except ApiError:
            pass
        else:
            return
    await privacy.withdraw_records(session, [], [page])


async def _recover_copies(session):
    copies = await session.execute(
        sa.text("""
        SELECT p.id, p.workspace_id, p.created_at AS page_created_at, a.created_at,
               a.actor_user_id, a.metadata->>'source_id' AS source_id
        FROM audit_events a JOIN pages p ON p.id::text = a.target_id
        WHERE a.action = 'page.duplicate' AND a.metadata @> '{"include_subpages": true}'
        ORDER BY a.created_at, a.id
        """)
    )
    for copy in copies:
        for match in await _copy_sources(session, copy):
            page = await _open_page(session, match.id)
            if page is not None:
                await _restrict_if_needed(
                    session, page, match.inputs, copy.actor_user_id, uncertain=match.unbounded
                )


async def _recover_detached_blocks(session):
    from syna.memory.models import MemoryItem, MemoryKind

    writes = await session.execute(
        sa.text("""
        SELECT (a.metadata->>'page_id')::uuid AS page_id,
               a.actor_user_id, run.created_at AS run_at,
               coalesce(r.input_ids, ARRAY(
                   SELECT input::uuid
                   FROM jsonb_array_elements_text(run.metadata->'input_ids') input
               )) AS inputs
        FROM audit_events a
        JOIN LATERAL (
            SELECT created_at, metadata FROM audit_events
            WHERE workspace_id = a.workspace_id AND target_id = a.target_id
              AND action = 'automation_rule.run' AND created_at <= a.created_at
              AND (metadata->>'written')::int > 0
            ORDER BY created_at DESC, id DESC LIMIT 1
        ) run ON true
        LEFT JOIN automation_runs r ON r.id::text = run.metadata->>'run_id'
        WHERE a.action = 'automation_rule.detach_block' AND NOT a.metadata ? 'page_ids'
          AND (run.metadata->>'read')::int IS DISTINCT FROM 0
        ORDER BY a.created_at, a.id
        """)
    )
    for write in writes:
        page = await _open_page(session, write.page_id)
        if page is None:
            continue
        inputs = write.inputs
        if not inputs:
            # The rule is gone and the audit could not identify its inputs. The
            # existing items from that time bound the known candidates, but some
            # may have since been purged or moved out of scope.
            inputs = list(
                await session.scalars(
                    sa.select(MemoryItem.id).where(
                        MemoryItem.workspace_id == page.workspace_id,
                        MemoryItem.created_at <= write.run_at,
                        MemoryItem.project_id.is_not(None),
                        ~sa.and_(
                            MemoryItem.kind == MemoryKind.PAGE,
                            MemoryItem.external_id.is_not_distinct_from(str(page.id)),
                        ),
                        sa.or_(
                            MemoryItem.trashed_at.is_(None), MemoryItem.trashed_at > write.run_at
                        ),
                    )
                )
            )
        await _restrict_if_needed(
            session, page, inputs, write.actor_user_id, uncertain=not write.inputs
        )


async def _rebuild_transcripts(session):
    from syna.memory import service as memory
    from syna.memory.models import MemoryItem
    from syna.messaging import mirror
    from syna.messaging.references import page_ids

    rows = await session.execute(
        sa.select(MemoryItem.id, MemoryItem.connection_id, MemoryItem.body).where(
            MemoryItem.source_type == mirror.SOURCE_TYPE,
            MemoryItem.connection_id.is_not(None),
            MemoryItem.body.is_not(None),
        )
    )
    conversations = set()
    for item_id, conversation_id, body in rows:
        if page_ids(body):
            await memory.purge_item(session, item_id, reason="source_withdrawn")
            conversations.add(conversation_id)
    await mirror.request_rebuild(session, sorted(conversations))


async def _recover(connection):
    async with AsyncSession(bind=connection, join_transaction_mode="create_savepoint") as session:
        session.info["preserve_page_documents"] = True
        await _recover_copies(session)
        await _recover_detached_blocks(session)
        await _rebuild_transcripts(session)
        await session.commit()


def downgrade() -> None:
    # Withdrawn access and purged transcripts cannot be restored.
    pass
