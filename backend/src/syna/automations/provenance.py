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

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, jobs
from syna.automations.actions import in_scope, page_scope
from syna.automations.engine import RUN_TASK, job_key
from syna.automations.models import AutomationPageBlock, AutomationRule
from syna.automations.origin import rule_writes
from syna.memory import service as memory
from syna.memory.models import MemoryItem, MemoryKind
from syna.pages import document
from syna.pages import service as pages
from syna.pages.models import Page
from syna.pages.realtime import STORED_CHANNEL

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
)


async def _page_rows(session: AsyncSession, items: list[MemoryItem]) -> dict[str, Page]:
    """The pages mirrored by the page items among ``items``: their own state is the current one."""
    ids = []
    for item in items:
        if item.kind is MemoryKind.PAGE and item.external_id:
            try:
                ids.append(uuid.UUID(item.external_id))
            except ValueError:
                continue
    if not ids:
        return {}
    found = await session.scalars(
        select(Page).where(Page.id.in_(ids)).execution_options(populate_existing=True)
    )
    return {str(page.id): page for page in found}


async def _still_in_scope(session: AsyncSession, binding: AutomationPageBlock, page: Page) -> bool:
    scope = await page_scope(session, page.workspace_id, page.project_id, page.level_rank, page.id)
    inputs = set(binding.input_ids)
    items = list(
        await session.scalars(
            select(MemoryItem)
            .where(MemoryItem.id.in_(inputs))
            .execution_options(populate_existing=True)
        )
    )
    if len(items) != len(inputs):
        return False  # Purged.
    mirrored = await _page_rows(session, items)
    for item in items:
        if not in_scope(item, scope):
            return False
        source_page = mirrored.get(item.external_id or "") if item.kind is MemoryKind.PAGE else None
        if source_page is not None and (
            source_page.trashed_at is not None
            or source_page.project_id not in scope.project_ids
            or source_page.level_rank > scope.level_rank
        ):
            return False
    return True


async def _blank(session: AsyncSession, binding: AutomationPageBlock) -> None:
    binding.input_ids = []
    binding.source_ids = []
    binding.content_hash = None
    binding.generated_at = None
    state = await session.scalar(
        select(Page.state).where(Page.id == binding.page_id).with_for_update()
    )
    if state:
        doc = document.load(state)
        if document.blank_living_blocks(doc, {str(binding.rule_id)}):
            text, snapshot = document.derive(doc)
            with rule_writes():
                await pages.store_content(
                    session,
                    binding.page_id,
                    state=doc.get_update(),
                    text=text,
                    snapshot=snapshot,
                    editor_id=None,
                )
            # Delivered at commit, to every process that may hold the page open.
            await session.execute(select(func.pg_notify(STORED_CHANNEL, str(binding.page_id))))
            # The mirror held the generated text (body, chunks, summary, derived facts): it
            # leaves the memory now, and the sync queued by the store writes what remains.
            await memory.remove_page_mirror(session, binding.page_id, purge=True)
    rule = await session.get(AutomationRule, binding.rule_id)
    if rule is not None:
        await jobs.enqueue(
            session,
            RUN_TASK,
            idempotency_key=job_key(rule, "manual"),
            rule_id=rule.id,
            trigger="manual",
            key=str(uuid.uuid4()),
        )
    await session.flush()


async def recheck(session: AsyncSession, bindings: list[AutomationPageBlock]) -> None:
    """Blank the blocks whose content came from something their page may no longer show."""
    for binding in bindings:
        if not binding.input_ids:
            continue
        page = await session.get(Page, binding.page_id, populate_existing=True)
        if page is None or await _still_in_scope(session, binding, page):
            continue
        await _blank(session, binding)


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
    await recheck(session, list(bindings))


async def on_scope_change(session: AsyncSession, event: events.Event) -> None:
    if event.workspace_id is None:
        return
    bindings = await session.scalars(
        select(AutomationPageBlock).where(
            AutomationPageBlock.workspace_id == event.workspace_id,
            func.cardinality(AutomationPageBlock.input_ids) > 0,
        )
    )
    await recheck(session, list(bindings))


events.subscribe(on_source_change, actions=SOURCE_EVENTS)
events.subscribe(on_scope_change, actions=SCOPE_EVENTS)
