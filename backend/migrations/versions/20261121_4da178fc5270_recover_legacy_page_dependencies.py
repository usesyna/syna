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
    op.run_async(_recover)


async def _copy_sources(session, copy):
    return await session.execute(
        sa.text("""
        WITH RECURSIVE
        at_copy AS MATERIALIZED (
            SELECT p.id, p.kind::text AS kind,
                   CASE WHEN NOT EXISTS (
                       SELECT 1 FROM audit_events a WHERE a.workspace_id = :workspace
                         AND a.target_id = p.id::text AND a.action = 'page.rename'
                         AND a.created_at > :copied_at
                   ) THEN p.title::text END AS title,
                   CASE WHEN move.id IS NULL THEN p.parent_id
                        ELSE (move.metadata->'from'->>'parent_id')::uuid END AS parent_id,
                   p.created_at = :stamp AS copied, false AS missing
            FROM pages p
            LEFT JOIN LATERAL (
                SELECT id, metadata FROM audit_events a
                WHERE a.workspace_id = :workspace AND a.target_id = p.id::text
                  AND a.action = 'page.move' AND a.created_at > :copied_at
                ORDER BY a.created_at, a.id LIMIT 1
            ) move ON true
            WHERE p.workspace_id = :workspace AND p.created_at <= :stamp
            UNION ALL
            SELECT a.target_id::uuid, a.metadata->>'kind', NULL,
                   CASE WHEN move.id IS NULL THEN (a.metadata->>'parent_id')::uuid
                        ELSE (move.metadata->'to'->>'parent_id')::uuid END,
                   false, true
            FROM audit_events a
            LEFT JOIN LATERAL (
                SELECT id, metadata FROM audit_events moved
                WHERE moved.workspace_id = :workspace AND moved.target_id = a.target_id
                  AND moved.action = 'page.move' AND moved.created_at <= :copied_at
                ORDER BY moved.created_at DESC, moved.id DESC LIMIT 1
            ) move ON true
            WHERE a.workspace_id = :workspace AND a.action = 'page.create'
              AND a.created_at < :stamp
              AND NOT EXISTS (SELECT 1 FROM pages p WHERE p.id = a.target_id::uuid)
              AND NOT EXISTS (
                  SELECT 1 FROM audit_events purged WHERE purged.workspace_id = :workspace
                    AND purged.target_id = a.target_id AND purged.action = 'page.purge'
                    AND purged.created_at < :stamp
              )
        ), paths AS (
            SELECT id, copied, ARRAY[]::text[] AS kinds, ARRAY[]::text[] AS titles,
                   ARRAY[id] AS ancestors, missing
            FROM at_copy WHERE id IN (:source, :copy)
            UNION ALL
            SELECT p.id, p.copied, parent.kinds || p.kind, parent.titles || p.title,
                   parent.ancestors || p.id, parent.missing OR p.missing
            FROM paths parent JOIN at_copy p ON p.parent_id = parent.id
            WHERE p.copied = parent.copied AND NOT p.id = ANY(parent.ancestors)
        )
        SELECT p.id, array_agg(source.id) FILTER (WHERE source.id IS NOT NULL) AS inputs,
               coalesce(bool_or(source.missing), true) AS unbounded
        FROM at_copy p
        LEFT JOIN paths copied ON copied.copied AND copied.id = p.id
        LEFT JOIN paths source ON NOT source.copied AND source.kinds = copied.kinds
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


async def _recover_copies(session):
    from syna.ask.provenance import Place
    from syna.auth.principal import principal_of_user
    from syna.errors import ApiError
    from syna.pages import dependencies, privacy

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
            if page is None:
                continue
            if match.unbounded:
                await privacy.withdraw_records(session, [], [page])
                continue
            dep = await dependencies.record(
                session, page.workspace_id, "page", page.id, match.inputs
            )
            principal = await principal_of_user(session, copy.actor_user_id or uuid.UUID(int=0))
            try:
                await dependencies.check_records(
                    session,
                    principal,
                    [dep],
                    Place(page.workspace_id, page.project_id, page.level_rank),
                )
            except ApiError:
                await session.flush()
                await session.delete(dep)
                await privacy.withdraw_records(session, [], [page])


async def _blank_detached(session, page, write):
    from pycrdt import XmlFragment

    from syna import events
    from syna.automations.living import find_block
    from syna.automations.origin import rule_writes
    from syna.exports.models import Export
    from syna.memory import service as memory
    from syna.pages import document, privacy, service
    from syna.pages.models import Page, PageRevision
    from syna.pages.realtime import STORED_CHANNEL

    # Detaching preserved the ids of the generated child blocks. A retained
    # snapshot after the final write can locate them without guessing from text.
    history = sa.select(PageRevision.state).where(PageRevision.page_id == page.id)
    ids = set()
    for state in await session.scalars(
        history.where(PageRevision.created_at >= write.run_at).order_by(PageRevision.created_at)
    ):
        block = find_block(document.load(state), uuid.UUID(write.rule_id))
        if block is not None:
            ids.update(
                container.attributes["id"]
                for _, _, container in document.block_containers(block.parent, into_living=True)
            )
            if ids:
                break

    empty = document.from_text("\n")

    def blank(state):
        doc = document.load(state)
        if document.blank_living_blocks(doc, {write.rule_id}):
            return doc
        fragment = doc.get(document.FRAGMENT, type=XmlFragment)
        blocks = [
            container
            for _, _, container in document.block_containers(fragment)
            if container.attributes.get("id") in ids
        ]
        if len(blocks) == len(ids) and blocks:
            with doc.transaction():
                for block in blocks:
                    del block.children[:]
                    document.append_nodes(block, empty["content"][0]["content"][0]["content"])
        else:
            # The audit trail bounds the host page but may not locate a detached block.
            document.replace_content(doc, empty)
        return doc

    state = await session.scalar(sa.select(Page.state).where(Page.id == page.id))
    if state is None:
        return
    doc = blank(state)
    text, snapshot = document.derive(doc)
    with rule_writes():
        await service.store_content(
            session, page.id, state=doc.get_update(), text=text, snapshot=snapshot, editor_id=None
        )
    # The replaced state may itself have just become an automatic revision.
    revisions = await session.execute(
        sa.select(PageRevision.id, PageRevision.state).where(
            PageRevision.page_id == page.id, PageRevision.created_at >= write.detached_at
        )
    )
    for revision_id, old in revisions:
        await session.execute(
            sa.update(PageRevision)
            .where(PageRevision.id == revision_id)
            .values(state=blank(old).get_update())
        )
    await memory.remove_page_mirror(session, page.id, purge=True, reason="source_withdrawn")
    await session.execute(
        sa.update(Export)
        .where(
            Export.workspace_id == page.workspace_id,
            Export.contents.contains({"page_ids": [str(page.id)]}),
        )
        .values(contents=sa.null())
    )
    await session.execute(sa.select(sa.func.pg_notify(STORED_CHANNEL, str(page.id))))
    event = await events.emit(
        session,
        "page.withdraw_detached_block",
        workspace_id=page.workspace_id,
        target_type="page",
        target_id=page.id,
        metadata={"rule_id": write.rule_id},
    )
    await privacy.withdraw_derived(session, event)


async def _recover_detached_blocks(session):
    from syna.ask.provenance import Place
    from syna.auth.principal import principal_of_user
    from syna.errors import ApiError
    from syna.pages import dependencies

    writes = await session.execute(
        sa.text("""
        SELECT a.target_id AS rule_id, (a.metadata->>'page_id')::uuid AS page_id,
               a.actor_user_id, a.created_at AS detached_at, run.created_at AS run_at,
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
        dep = await dependencies.record(session, page.workspace_id, "page", page.id, write.inputs)
        if dep is not None:
            principal = await principal_of_user(session, write.actor_user_id or uuid.UUID(int=0))
            try:
                await dependencies.check_records(
                    session,
                    principal,
                    [dep],
                    Place(page.workspace_id, page.project_id, page.level_rank),
                )
            except ApiError:
                await session.flush()
                await session.delete(dep)
            else:
                continue
        await _blank_detached(session, page, write)


async def _rebuild_transcripts(session):
    from syna.memory import service as memory
    from syna.memory.models import MemoryItem
    from syna.messaging import mirror
    from syna.messaging.references import page_ids

    rows = await session.execute(
        sa.select(MemoryItem.connection_id, MemoryItem.body).where(
            MemoryItem.source_type == mirror.SOURCE_TYPE
        )
    )
    conversations = sorted({cid for cid, body in rows if cid and body and page_ids(body)})
    for conversation_id in conversations:
        # The old body, search chunks, and facts must leave before the job runs.
        await memory.purge_connection_items(session, conversation_id)
    await mirror.request_rebuild(session, conversations)


async def _recover(connection):
    async with AsyncSession(bind=connection, join_transaction_mode="create_savepoint") as session:
        await _recover_copies(session)
        await _recover_detached_blocks(session)
        await _rebuild_transcripts(session)
        await session.commit()


def downgrade() -> None:
    # Withdrawn text and its index cannot be restored. The dependency table is unchanged.
    pass
