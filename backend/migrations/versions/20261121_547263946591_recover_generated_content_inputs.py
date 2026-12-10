"""recover generated content inputs

Revision ID: 547263946591
Revises: afa05deda3c9
Create Date: 2026-11-21 13:36:01.789965

"""

import dataclasses
import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.ext.asyncio import AsyncSession

revision: str = "547263946591"
down_revision: str | Sequence[str] | None = "afa05deda3c9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for table in ("ask_turns", "ask_proposals", "content_dependencies"):
        op.execute(f"""
            UPDATE {table} t SET provenance = (
                SELECT jsonb_agg(CASE WHEN entry->>'kind' = 'memory_item'
                        AND entry ? 'conversation_id'
                    THEN entry || '{{"kind":"message"}}'::jsonb ELSE entry END ORDER BY n)
                FROM jsonb_array_elements(t.provenance) WITH ORDINALITY AS p(entry,n)
            ) WHERE EXISTS (SELECT 1 FROM jsonb_array_elements(t.provenance) p
                            WHERE p->>'kind' = 'memory_item' AND p ? 'conversation_id')
        """)
    from syna.db import lend_current_schema

    with lend_current_schema(op.get_bind()):
        op.run_async(_recover)


async def _recover(connection):
    from syna.ask.provenance import InConversation, Place
    from syna.auth.principal import principal_of_user
    from syna.automations.models import AutomationPageBlock
    from syna.automations.provenance import recheck
    from syna.errors import ApiError
    from syna.pages import dependencies, privacy
    from syna.pages.models import Page

    async with AsyncSession(bind=connection, join_transaction_mode="create_savepoint") as session:
        blocks = list(
            await session.scalars(
                sa.select(AutomationPageBlock).where(
                    sa.func.cardinality(AutomationPageBlock.input_ids) > 0
                )
            )
        )
        for block in blocks:
            await dependencies.replace_block(session, block, block.input_ids)
        await recheck(session, blocks)

        posts = await session.execute(
            sa.text("""
            SELECT m.id, c.workspace_id, c.id AS channel_id, rule.owner_id AS author,
                ARRAY(SELECT DISTINCT (ref->>'id')::uuid FROM jsonb_array_elements(m.mentions) ref
                      WHERE ref->>'type' = 'memory') AS inputs
            FROM messages m JOIN conversations c ON c.id = m.conversation_id
            LEFT JOIN automation_rules rule ON m.integration->>'source' = 'automation:' || rule.id
            WHERE m.integration->>'source' LIKE 'automation:%' AND m.deleted_at IS NULL
            UNION ALL
            SELECT m.id, c.workspace_id, c.id, r.user_id, array_append(r.item_ids, r.message_id)
            FROM assistant_requests r JOIN messages m ON m.id = r.reply_id
            JOIN conversations c ON c.id = m.conversation_id
            WHERE r.outcome = 'answered' AND m.deleted_at IS NULL
        """)
        )
        pending = []
        for post in posts:
            dep = await dependencies.record(
                session, post.workspace_id, "message", post.id, post.inputs or []
            )
            pending.append((dep, post.author, InConversation(post.channel_id), []))

        # Only an explicit copy event identifies the source of a browser or MCP duplicate.
        copies = await session.execute(
            sa.text("""
            SELECT p.id, array_agg(DISTINCT (a.metadata->>'source_row_id')::uuid) AS inputs
            FROM pages p JOIN audit_events a ON a.target_id = p.id::text
            WHERE p.kind = 'row' AND a.metadata->>'source_row_id' IS NOT NULL
              AND (a.action = 'database_row.duplicate' OR
                   (a.action = 'mcp.write' AND a.metadata->>'tool' = 'duplicate_row'))
              AND NOT EXISTS (SELECT 1 FROM audiences au
                              WHERE au.id = p.audience_id AND au.closed_at IS NOT NULL)
            GROUP BY p.id ORDER BY min(p.created_at)
        """)
        )
        for copy in copies:
            page = await session.get_one(Page, copy.id)
            dep = await dependencies.record(
                session, page.workspace_id, "page", page.id, copy.inputs
            )
            pending.append(
                (
                    dep,
                    page.created_by_id,
                    Place(page.workspace_id, page.project_id, page.level_rank),
                    [page],
                )
            )
        await session.flush()
        pending.extend(await _recover_message_reads(session))
        for dep, author, placement, pages in pending:
            if dep is None or dep not in session or author is None:
                continue
            principal = await principal_of_user(session, author)
            try:
                await dependencies.check_records(session, principal, [dep], placement)
            except ApiError:
                await session.delete(dep)
                await session.flush()
                await privacy.withdraw_records(session, [dep], pages)
        await session.commit()


async def _recover_message_reads(session):
    """Recover only messages explicitly identified by a stored read."""
    from syna.ask.models import AskProposal, AskTurn
    from syna.ask.provenance import InConversation, Place, Provenance, SourceKind, readable_by_id
    from syna.auth.principal import principal_of_user
    from syna.automations.models import AutomationPageBlock
    from syna.memory.models import MemoryItem
    from syna.messaging.models import Message
    from syna.pages import dependencies
    from syna.pages.models import ContentDependency, Page
    from syna.whiteboards.models import Whiteboard

    targets = {
        "page": Page,
        "message": Message,
        "whiteboard": Whiteboard,
        "memory_item": MemoryItem,
    }
    pending = []
    for model in (ContentDependency, AskTurn, AskProposal):
        old = sa.select(model).where(model.provenance.contains([{"kind": "conversation"}]))
        for row in await session.scalars(old.order_by(model.created_at, model.id)):
            provenance = Provenance.load(row.provenance)
            conversations = {
                s.id: s for s in provenance.sources.values() if s.kind is SourceKind.CONVERSATION
            }
            for source in provenance.sources.values():
                if source.kind is SourceKind.MESSAGE:
                    conversations.pop(source.conversation_id, None)
            if not conversations:
                continue
            explicit = {source.id for source in provenance.sources.values()}
            if isinstance(row, ContentDependency):
                explicit.update(row.source_ids)
            if isinstance(row, AskTurn):
                explicit.update(row.item_ids)
                explicit.update(
                    uuid.UUID(item["id"])
                    for step in row.steps
                    for item in step.get("items", ())
                    if item.get("kind") == "message"
                )
            messages = await session.execute(
                sa.select(Message.id, Message.conversation_id).where(
                    Message.conversation_id.in_(conversations), Message.id.in_(explicit)
                )
            )
            inputs = set()
            for message_id, conversation_id in messages:
                if isinstance(row, ContentDependency) and row.target_id == message_id:
                    continue
                provenance.note(
                    dataclasses.replace(
                        conversations[conversation_id],
                        kind=SourceKind.MESSAGE,
                        id=message_id,
                        conversation_id=conversation_id,
                    )
                )
                inputs.add(message_id)
            if not inputs:
                continue
            inherited = await dependencies.inherited_inputs(session, inputs, provenance)
            if isinstance(row, AskProposal):
                principal = await principal_of_user(session, row.user_id)
                current = await readable_by_id(session, principal, inherited)
                provenance.add(*current.values())
                if inherited - current.keys():
                    # The earlier placement cannot be reconstructed for this proposal.
                    provenance.note(
                        dataclasses.replace(next(iter(conversations.values())), id=uuid.UUID(int=0))
                    )
            inputs.update(inherited)
            row.provenance = provenance.dump()
            if isinstance(row, AskTurn):
                row.item_ids = sorted(set(row.item_ids) | inputs)
            if isinstance(row, ContentDependency):
                row.source_ids = sorted((set(row.source_ids) | inputs) - {row.target_id})
                if row.target_kind == "living_block":
                    binding = await session.get(AutomationPageBlock, row.target_id)
                    if binding:
                        page = await session.get_one(Page, binding.page_id)
                        pending.append(
                            (
                                row,
                                page.created_by_id,
                                Place(page.workspace_id, page.project_id, page.level_rank),
                                [],
                            )
                        )
                    continue
                target = await session.get(targets[row.target_kind], row.target_id)
                if target is None:
                    continue
                if isinstance(target, Message):
                    pending.append(
                        (row, target.author_id, InConversation(target.conversation_id), [])
                    )
                else:
                    author = (
                        target.created_by_user_id
                        if isinstance(target, MemoryItem)
                        else target.created_by_id
                    )
                    pending.append(
                        (
                            row,
                            author,
                            Place(target.workspace_id, target.project_id, target.level_rank),
                            [target] if isinstance(target, Page) else [],
                        )
                    )
    return pending


def downgrade() -> None:
    # Earlier versions do not know message sources. Keep their ids unavailable to
    # those versions, including in proposals, until message-aware reads are restored.
    for table in ("ask_turns", "ask_proposals", "content_dependencies"):
        op.execute(f"""
            UPDATE {table} t SET provenance = (
                SELECT jsonb_agg(CASE WHEN entry->>'kind' = 'message'
                    THEN entry || '{{"kind":"memory_item"}}'::jsonb ELSE entry END ORDER BY n)
                FROM jsonb_array_elements(t.provenance) WITH ORDINALITY AS p(entry,n)
            ) WHERE provenance @> '[{{"kind":"message"}}]'::jsonb
        """)
