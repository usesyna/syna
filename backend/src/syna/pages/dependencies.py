"""Durable inputs of a content write. The writer holds the input grants until commit.

A record says what is withdrawn when an input is no longer read by as many: the whole of
what the write made (``page``, ``memory_item``, ``message``, ``whiteboard``), or only what
it added to something that was there already:

* ``page_blocks``: the blocks ``element_ids`` of a page; ``page_blocks_past`` when the page
  no longer holds them and its history does (:func:`set_aside`, :func:`take_up`).
* ``page_values``: the title of a page or the values of a row, each as :func:`value_mark`
  writes it: taken back only while it is still the one written. ``page_values_past`` when
  only the history of the page may still tell the title.
* ``comment``: one comment. The page or item it is on is not touched.
"""

import dataclasses
import hashlib
import itertools
import json
import uuid
from collections.abc import Collection, Mapping

from sqlalchemy import Select, and_, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.db import matches_ids
from syna.errors import ApiError
from syna.pages.models import ContentDependency, Page

BLOCKS = "page_blocks"
PAST_BLOCKS = "page_blocks_past"
VALUES = "page_values"
PAST_VALUES = "page_values_past"
PAST = (PAST_BLOCKS, PAST_VALUES)
COMMENT = "comment"
TITLE = "title"


def value_mark(key: str, value: object) -> str:
    """A title or a value as a record names it: which one, and what it was."""
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    return f"{key}:{hashlib.sha256(text.encode()).hexdigest()}"


def _comments_on(ids: Collection[uuid.UUID] | Select) -> Select:
    from syna.comments.models import Comment, CommentThread

    return (
        select(Comment.id)
        .join(CommentThread, CommentThread.id == Comment.thread_id)
        .where(CommentThread.target_id.in_(ids))
    )


def of_content(ids: Collection[uuid.UUID] | Select):
    """The records of what ``ids`` hold now, the comments on them included."""
    return and_(
        ContentDependency.target_kind.not_in(PAST),
        or_(
            ContentDependency.target_id.in_(ids),
            and_(
                ContentDependency.target_kind == COMMENT,
                ContentDependency.target_id.in_(_comments_on(ids)),
            ),
        ),
    )


async def inherited_inputs(session, target_ids, placement, *, by_target=None):
    from syna.ask.provenance import LOOKUP_BATCH, Provenance
    from syna.automations.models import AutomationPageBlock
    from syna.comments.models import Comment, CommentThread

    inherited = set()
    for batch in itertools.batched(target_ids, LOOKUP_BATCH):
        records = await session.execute(
            select(
                ContentDependency,
                func.coalesce(AutomationPageBlock.page_id, CommentThread.target_id),
            )
            .outerjoin(
                AutomationPageBlock,
                (ContentDependency.target_kind == "living_block")
                & (ContentDependency.target_id == AutomationPageBlock.id),
            )
            .outerjoin(
                Comment,
                (ContentDependency.target_kind == COMMENT)
                & (ContentDependency.target_id == Comment.id),
            )
            .outerjoin(CommentThread, CommentThread.id == Comment.thread_id)
            .where(of_content(batch) | AutomationPageBlock.page_id.in_(batch))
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
    session,
    workspace_id,
    kind,
    target_id,
    source_ids,
    *,
    provenance=(),
    elements=None,
    within: Collection[uuid.UUID] = (),
):
    """``within``: what the target is part of, which is never an input of it: it goes and
    comes back with it."""
    from syna.ask.provenance import Provenance

    inputs = set(source_ids) - {target_id, *within}
    if not inputs:
        return
    placement = Provenance.load(provenance)
    inputs.update(await inherited_inputs(session, inputs, placement))
    inputs -= {target_id, *within}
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
    """Whether the content itself has inputs, whatever is said in the comments on it."""
    return (
        select(ContentDependency.id)
        .where(
            ContentDependency.target_id == target_id, ContentDependency.target_kind.not_in(PAST)
        )
        .exists()
    )


def has_inputs_shown(target_id):
    """As :func:`has_inputs`, or the comments on it have some: who reads it reads them."""
    from syna.comments.models import Comment, CommentThread

    return (
        has_inputs(target_id)
        | select(ContentDependency.id)
        .join(Comment, Comment.id == ContentDependency.target_id)
        .join(CommentThread, CommentThread.id == Comment.thread_id)
        .where(ContentDependency.target_kind == COMMENT, CommentThread.target_id == target_id)
        .exists()
    )


async def block_ids(session: AsyncSession, page_id: uuid.UUID) -> set[str]:
    """The blocks of a page that have inputs of their own."""
    found = await session.scalars(
        select(ContentDependency.element_ids).where(
            ContentDependency.target_id == page_id, ContentDependency.target_kind == BLOCKS
        )
    )
    return {block_id for ids in found for block_id in ids or ()}


async def set_aside(session: AsyncSession, record_ids: Collection[uuid.UUID]) -> None:
    """The writes of these records were undone. The history of the page still holds the
    blocks and the title: they are taken out of it all the same when an input is withdrawn."""
    for kind, past in ((BLOCKS, PAST_BLOCKS), (VALUES, PAST_VALUES)):
        await session.execute(
            update(ContentDependency)
            .where(ContentDependency.id.in_(record_ids), ContentDependency.target_kind == kind)
            .values(target_kind=past)
        )
    await session.execute(
        delete(ContentDependency).where(
            ContentDependency.id.in_(record_ids), ContentDependency.target_kind == COMMENT
        )
    )


async def take_up(session: AsyncSession, page_id: uuid.UUID, block_ids: Collection[str]) -> None:
    """The page holds these blocks again, from a version of its history."""
    if block_ids:
        await session.execute(
            update(ContentDependency)
            .where(
                ContentDependency.target_id == page_id,
                ContentDependency.target_kind == PAST_BLOCKS,
                ContentDependency.element_ids.overlap(sorted(block_ids)),
            )
            .values(target_kind=BLOCKS)
        )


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
    records = list(await session.scalars(select(ContentDependency).where(of_content(ids))))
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
                model.project_id == project.id, has_inputs_shown(model.id)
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
