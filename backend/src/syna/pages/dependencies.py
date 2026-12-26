"""Durable inputs of a content write. The writer holds the input grants until commit."""

import dataclasses
import itertools
import uuid
from collections.abc import Collection, Mapping

from sqlalchemy import Select, delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.db import matches_ids
from syna.errors import ApiError
from syna.pages.models import ContentDependency, Page


async def inherited_inputs(session, target_ids, placement, *, by_target=None):
    from syna.ask.provenance import LOOKUP_BATCH, Provenance
    from syna.automations.models import AutomationPageBlock

    inherited = set()
    for batch in itertools.batched(target_ids, LOOKUP_BATCH):
        records = await session.execute(
            select(ContentDependency, AutomationPageBlock.page_id)
            .outerjoin(
                AutomationPageBlock,
                (ContentDependency.target_kind == "living_block")
                & (ContentDependency.target_id == AutomationPageBlock.id),
            )
            .where(ContentDependency.target_id.in_(batch) | AutomationPageBlock.page_id.in_(batch))
        )
        for dep, host_id in records:
            inherited.update(dep.source_ids)
            if by_target is not None:
                by_target.setdefault(host_id or dep.target_id, set()).update(dep.source_ids)
            for source in Provenance.load(dep.provenance).sources.values():
                placement.note(source)
    return inherited


async def replace_block(session, binding, inputs, *, provenance=()):
    if session.info.get("legacy_page_sources"):
        return
    await session.execute(
        delete(ContentDependency).where(
            ContentDependency.target_kind == "living_block",
            ContentDependency.target_id == binding.id,
        )
    )
    await record(
        session, binding.workspace_id, "living_block", binding.id, inputs, provenance=provenance
    )


async def record(
    session, workspace_id, kind, target_id, source_ids, *, provenance=(), elements=None
):
    from syna.ask.provenance import Provenance

    inputs = set(source_ids) - {target_id}
    if not inputs:
        return
    placement = Provenance.load(provenance)
    inputs.update(await inherited_inputs(session, inputs, placement))
    inputs.discard(target_id)
    dep = ContentDependency(
        workspace_id=workspace_id,
        target_kind=kind,
        target_id=target_id,
        source_ids=sorted(inputs),
        provenance=placement.dump(),
        element_ids=elements,
    )
    session.add(dep)
    return dep


async def with_inputs(session: AsyncSession, ids: Collection[uuid.UUID]) -> set[uuid.UUID]:
    """Which of these were made from something else: the others have nothing to check."""
    return set(
        await session.scalars(
            select(ContentDependency.target_id).where(matches_ids(ContentDependency.target_id, ids))
        )
    )


def has_inputs(target_id):
    return select(ContentDependency.id).where(ContentDependency.target_id == target_id).exists()


async def inherit(
    session: AsyncSession,
    source: Page,
    target_id: uuid.UUID,
    *,
    kind: str = "page",
    elements: list[str] | None = None,
):
    """A copy depends on its original and retains all restrictions of the copied text.

    A whole page by default. With ``kind`` ``page_blocks``, only the blocks ``elements``
    of the page ``target_id`` were copied: a withdrawal of the original takes them out of
    the page and of its revisions, and leaves the rest of the page as it is."""
    from syna.ask.provenance import Provenance, marked
    from syna.workspaces.models import Project, ProjectVisibility

    provenance = Provenance()
    provenance.add(source)
    private = await session.scalars(
        select(Project.id).where(
            Project.id == source.project_id, Project.visibility == ProjectVisibility.PRIVATE
        )
    )
    await record(
        session,
        source.workspace_id,
        kind,
        target_id,
        [source.id],
        provenance=marked(provenance, list(private)).dump(),
        elements=elements,
    )


async def check_place(
    session,
    principal,
    target_id,
    workspace_id,
    project_id,
    level,
    *,
    arriving: Mapping[uuid.UUID, int] | None = None,
):
    """``arriving`` are inputs that go to ``project_id`` too, each at its level there: they
    are judged where they will be, not where they are."""
    from syna.ask.provenance import Place

    await check(
        session, principal, [target_id], Place(workspace_id, project_id, level), arriving=arriving
    )


async def check(
    session,
    principal,
    ids: Collection[uuid.UUID] | Select,
    placement,
    *,
    arriving: Mapping[uuid.UUID, int] | None = None,
):
    records = list(
        await session.scalars(select(ContentDependency).where(ContentDependency.target_id.in_(ids)))
    )
    await check_records(session, principal, records, placement, arriving=arriving)


async def check_records(
    session, principal, records, placement, *, arriving: Mapping[uuid.UUID, int] | None = None
):
    from syna.ask.provenance import Provenance, check_target, readable_by_id

    if not records:
        return
    inputs = {source for dep in records for source in dep.source_ids}
    current = await readable_by_id(session, principal, inputs)
    provenance = Provenance()
    for dep in records:
        for source in Provenance.load(dep.provenance).sources.values():
            if source.id in inputs:
                provenance.note(source)
    present = Provenance()
    present.add(*current.values())
    for key, source in list(present.sources.items()):
        if arriving and source.id in arriving:
            present.sources[key] = dataclasses.replace(
                source, project_id=placement.project_id, level_rank=arriving[source.id]
            )
    if (
        set(current) != inputs
        or await check_target(session, principal, present, placement, arriving=arriving)
        or await check_target(session, principal, provenance, placement, arriving=arriving)
    ):
        raise ApiError(409, "content.source_audience", "This audience cannot read every source")


async def check_project(session, principal, project):
    from syna.ask.provenance import InConversation
    from syna.memory.models import MemoryItem
    from syna.messaging.models import Conversation, Message
    from syna.whiteboards.models import Whiteboard

    for model in (Page, MemoryItem, Whiteboard):
        rows = await session.execute(
            select(model.id, model.level_rank).where(
                model.project_id == project.id, has_inputs(model.id)
            )
        )
        for target_id, level in rows:
            await check_place(
                session, principal, target_id, project.workspace_id, project.id, level
            )
    messages = await session.execute(
        select(Message.id, Message.conversation_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(
            Conversation.project_id == project.id,
            Message.deleted_at.is_(None),
            has_inputs(Message.id),
        )
    )
    for message_id, conversation_id in messages:
        await check(session, principal, [message_id], InConversation(conversation_id))
