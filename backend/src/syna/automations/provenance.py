"""Generated text never outlives the access it was generated under.

A block written by a rule (a living block, a digest) keeps the ids of what its
content was generated from (``AutomationPageBlock.input_ids``). When one of
them leaves the scope of the page (raised above the page's level, trashed,
purged, moved to a narrower project or given a private audience), or when the
page itself is lowered or moved where its new readers may not read one of them,
the block is blanked in the transaction of that change: its content becomes a
placeholder, it waits as ``pending`` and a refresh of its rule is queued.

The blank is stored like any write of the page (``pages.store_content``), in
the same transaction, so nobody reads the page between the change and the
blank; rooms holding the page open merge it once the change is committed
(``syna_page_stored``). Revisions never serve a block's content
(``document.blank_living_blocks``). The page's memory mirror, which held the
text with its index, summary and derived facts, is purged in that transaction
too, as messaging does with deleted text; the mirror job writes what remains.
"""

import uuid

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import derived, events
from syna.automations import living
from syna.automations.actions import inputs_in_scope, page_scope
from syna.automations.engine import enqueue_run
from syna.automations.models import AutomationPageBlock, AutomationRule
from syna.automations.origin import rule_writes
from syna.db import matches_ids
from syna.memory import service as memory
from syna.memory.models import MemoryItem, MemoryKind
from syna.pages import dependencies, document
from syna.pages import service as pages
from syna.pages.models import Page
from syna.pages.realtime import STORED_CHANNEL
from syna.retention import copies

# A source item changed: the blocks generated from it are checked.
SOURCE_EVENTS = (
    "memory_item.update",
    "memory_item.trash",
    "memory_item.purge",
    "memory_item.raise_level",
    "memory_item.change_audience",
)
# A page (a block's page, or a page whose mirror is a source) or a project's readers changed:
# every block of the workspace is checked.
SCOPE_EVENTS = (
    "page.change_level",
    "page.move",
    "page.trash",
    "page.purge",
    "project.change_visibility",
    "project.merged_into",
    "project.purge",
)


async def _store(session: AsyncSession, page_id: uuid.UUID, doc: document.Doc) -> None:
    text, snapshot = document.derive(doc)
    with rule_writes():
        await pages.store_content(
            session, page_id, state=doc.get_update(), text=text, snapshot=snapshot, editor_id=None
        )
    # The page may be open elsewhere. Its old mirror and derived index leave at commit.
    await session.execute(select(func.pg_notify(STORED_CHANNEL, str(page_id))))


async def _place_allowed(session: AsyncSession, binding: AutomationPageBlock, page: Page) -> bool:
    """Whether the recorded provenance of the block may still be shown where it is."""
    if session.info.get("legacy_page_sources"):
        return True
    from syna.auth.principal import principal_of_user
    from syna.automations import envelope
    from syna.errors import ApiError

    rule = await session.get_one(AutomationRule, binding.rule_id)
    principal = envelope.limited(await principal_of_user(session, rule.owner_id), rule.envelope)
    try:
        await dependencies.check_place(
            session, principal, binding.id, page.workspace_id, page.project_id, page.level_rank
        )
    except ApiError:
        return False
    return True


async def _document(session: AsyncSession, page_id: uuid.UUID) -> document.Doc:
    return document.load(
        await session.scalar(select(Page.state).where(Page.id == page_id).with_for_update())
    )


async def blank(
    session: AsyncSession, binding: AutomationPageBlock, *, refresh: bool = True
) -> None:
    inputs = binding.input_ids
    await dependencies.replace_block(session, binding, ())
    binding.input_ids = []
    binding.source_ids = []
    binding.content_hash = None
    binding.generated_at = None
    binding.state = "pending"
    binding.suspended_content = None
    if session.info.get("preserve_page_documents"):
        from syna.pages import privacy

        # A legacy withdrawal can reach a live block through its source.
        # Preserve its document and restrict access to the host page.
        page = await session.get_one(Page, binding.page_id)
        await privacy.withdraw_records(session, [], [page])
        await dependencies.record(session, page.workspace_id, "page", page.id, inputs)
        return
    doc = await _document(session, binding.page_id)
    if document.blank_living_blocks(doc, {str(binding.rule_id)}):
        await copies.keep(session, binding.workspace_id, (Page, Page.id == binding.page_id))
        await _store(session, binding.page_id, doc)
        await memory.remove_page_mirror(
            session, binding.page_id, purge=True, reason="source_withdrawn"
        )
    rule = await session.get(AutomationRule, binding.rule_id) if refresh else None
    if rule is not None:
        await enqueue_run(session, rule, "manual", key=str(uuid.uuid4()))
    await session.flush()


async def recheck(
    session: AsyncSession, bindings: list[AutomationPageBlock], *, source_purged: bool = False
) -> None:
    """Blank the blocks whose content came from something their page may no longer show."""
    for binding in bindings:
        binding = await session.get(
            AutomationPageBlock, binding.id, with_for_update=True, populate_existing=True
        )
        if binding is None or not binding.input_ids:
            continue
        page = await session.get(Page, binding.page_id, populate_existing=True)
        if page is None:
            continue
        if source_purged:
            await blank(session, binding)
            continue
        place = (page.workspace_id, page.project_id, page.level_rank, page.id)
        retained = await page_scope(session, *place, include_trashed_projects=True)
        if not await inputs_in_scope(
            session, binding.input_ids, retained
        ) or not await _place_allowed(session, binding, page):
            await blank(session, binding)
        elif binding.suspended_content is not None:
            # Only installations upgraded from physical suspension have saved blocks.
            scope = await page_scope(session, *place)
            if await inputs_in_scope(session, binding.input_ids, scope):
                doc = await _document(session, page.id)
                content = binding.suspended_content
                binding.suspended_content = None
                if living.restore_content(doc, binding.rule_id, content):
                    await _store(session, page.id, doc)


async def purge_project_inputs(session: AsyncSession, project_id: uuid.UUID) -> None:
    inputs = derived.item_inputs
    derived_items = await session.execute(
        select(MemoryItem.id, MemoryItem.kind)
        .where(
            MemoryItem.project_id != project_id,
            MemoryItem.id.in_(select(inputs.c.item_id).where(inputs.c.project_id == project_id)),
        )
        .order_by(MemoryItem.kind, MemoryItem.id)
    )
    blocks = derived.block_inputs
    purged_rules = select(AutomationRule.id).where(AutomationRule.project_id == project_id)
    purged_inputs = select(blocks.c.rule_id).where(
        blocks.c.page_id == AutomationPageBlock.page_id,
        blocks.c.project_id == project_id,
    )
    bindings = list(
        await session.execute(
            select(AutomationPageBlock, AutomationPageBlock.rule_id.in_(purged_rules))
            .join(Page)
            .where(
                Page.project_id != project_id,
                or_(
                    AutomationPageBlock.rule_id.in_(purged_rules),
                    AutomationPageBlock.rule_id.in_(purged_inputs),
                ),
            )
            .order_by(Page.id, AutomationPageBlock.rule_id)
        )
    )
    for binding, rule_purged in bindings:
        if rule_purged or binding.input_ids:
            await blank(session, binding, refresh=not rule_purged)
    for item_id, kind in derived_items:
        if kind in (MemoryKind.FACT, MemoryKind.PAGE):
            await memory.purge_item(session, item_id, reason="source_project_purged")


async def on_source_change(session: AsyncSession, event: events.Event) -> None:
    if event.workspace_id is None or event.target_id is None:
        return
    item_id = uuid.UUID(str(event.target_id))
    bindings = await session.scalars(
        select(AutomationPageBlock).where(
            AutomationPageBlock.workspace_id == event.workspace_id,
            AutomationPageBlock.input_ids.contains([item_id]),
        )
    )
    await recheck(session, list(bindings), source_purged=event.action == "memory_item.purge")


async def on_privacy_change(session: AsyncSession, event: events.Event) -> None:
    """Pages closed together (a database and its rows): their mirrors have no event each."""
    if event.workspace_id is None or not event.metadata.get("private"):
        return
    mirrors = await session.scalars(
        select(MemoryItem.id).where(
            MemoryItem.kind == MemoryKind.PAGE,
            matches_ids(
                MemoryItem.external_id, [str(i) for i in event.payload.get("page_ids") or []]
            ),
        )
    )
    bindings = await session.scalars(
        select(AutomationPageBlock).where(
            AutomationPageBlock.workspace_id == event.workspace_id,
            AutomationPageBlock.input_ids.overlap(list(mirrors)),
        )
    )
    await recheck(session, list(bindings))


async def recheck_workspace(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    bindings = await session.scalars(
        select(AutomationPageBlock).where(
            AutomationPageBlock.workspace_id == workspace_id,
            func.cardinality(AutomationPageBlock.input_ids) > 0,
        )
    )
    await recheck(session, list(bindings))


async def on_scope_change(session: AsyncSession, event: events.Event) -> None:
    if event.action == "page.move" and session.info.get("project_merge"):
        return
    if event.workspace_id is not None:
        await recheck_workspace(session, event.workspace_id)


events.subscribe(on_source_change, actions=SOURCE_EVENTS)
events.subscribe(on_scope_change, actions=SCOPE_EVENTS)
events.subscribe(on_privacy_change, actions=["page.change_privacy"])


async def restore_legacy_blocks(session: AsyncSession, event: events.Event) -> None:
    bindings = await session.scalars(
        select(AutomationPageBlock).where(
            AutomationPageBlock.workspace_id == event.workspace_id,
            AutomationPageBlock.suspended_content.is_not(None),
        )
    )
    await recheck(session, list(bindings))


events.subscribe(restore_legacy_blocks, actions=("project.restore", "workspace.restore"))
