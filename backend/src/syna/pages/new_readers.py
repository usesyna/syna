"""What was written from other projects, when it is the readers who change.

A write derived from another project is placed only where everyone who reads it reads its
inputs too (``syna.ask.provenance``). A change of an input or of a project checks that again
(``syna.pages.privacy``, ``syna.automations.provenance``); this module does when a person
reads more, or other projects, than before: they join, are added to a project, are limited to
some, are given a higher clearance or another role, or come back.

Only someone limited to some projects can read a place and not an open project next to it: a
change of anybody else costs one query. For them, in the transaction of the change, one pass
over the records of the workspace finds what they read and was written from a project they do
not reach. Text is withdrawn as when its input is restricted. A whole page is not, people may
have written in it since: it is kept for its other readers, those who read all its inputs. Its
audience then follows the people: who later reads the page's place and all its inputs is in it.
"""

import uuid
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass

from sqlalchemy import Select, and_, delete, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna import events, permissions
from syna.audiences import service as audiences
from syna.audiences.models import Audience, AudienceMember
from syna.automations.models import AutomationPageBlock
from syna.comments.models import Comment, CommentThread
from syna.databases.models import Database
from syna.db import matches_ids
from syna.memory.models import MemoryItem, MemoryKind
from syna.messaging.integration_models import AssistantRequest
from syna.messaging.models import Conversation, Message
from syna.pages import privacy
from syna.pages.models import ContentDependency, Page
from syna.storage.models import Attachment
from syna.whiteboards.models import Whiteboard


@dataclass(frozen=True, slots=True)
class _Placed:
    project_id: uuid.UUID | None
    level_rank: int
    audience_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class _Written:
    """A record, or a block of a rule, with the content that shows it."""

    kind: str
    target_id: uuid.UUID
    host_id: uuid.UUID
    source_ids: list[uuid.UUID]
    record_id: uuid.UUID | None = None


async def recheck(
    session: AsyncSession, workspace_id: uuid.UUID, user_ids: Collection[uuid.UUID]
) -> None:
    """Take from these people what was written from a project they do not reach."""
    await _follow_people(session, workspace_id)
    reach: dict[uuid.UUID, dict[uuid.UUID, int]] = defaultdict(dict)
    for row in await session.execute(permissions.limited_reach(workspace_id, user_ids)):
        reach[row.user_id][row.project_id] = row.clearance_rank
    if not reach:
        return
    written = await _written(session, workspace_id)
    hosts = await _placed(session, {entry.host_id for entry in written})
    seen_by = await _limited_readers(session, reach, hosts)
    written = [entry for entry in written if seen_by.get(entry.host_id)]
    if not written:
        return
    sources = await _placed(session, {source for entry in written for source in entry.source_ids})
    checked = await _checked_when_read(session, written)
    records: list[uuid.UUID] = []
    blocks: list[uuid.UUID] = []
    pages: dict[uuid.UUID, set[uuid.UUID]] = {}
    for entry in written:
        projects = {
            sources[source].project_id
            for source in entry.source_ids
            if source in sources and source not in checked.get(entry.target_id, ())
        } - {None}
        if all(projects <= reach[user_id].keys() for user_id in seen_by[entry.host_id]):
            continue
        if entry.kind == "page":
            pages.setdefault(entry.target_id, set()).update(projects)
        elif entry.record_id is None:
            blocks.append(entry.target_id)
        else:
            records.append(entry.record_id)
    await _withdraw(session, records, blocks)
    for page_id in sorted(pages):
        await _keep_for_others(session, page_id, pages[page_id])


async def _written(session: AsyncSession, workspace_id: uuid.UUID) -> list[_Written]:
    records = await session.execute(
        select(
            ContentDependency.target_kind,
            ContentDependency.target_id,
            func.coalesce(
                AutomationPageBlock.page_id, CommentThread.target_id, ContentDependency.target_id
            ),
            ContentDependency.source_ids,
            ContentDependency.id,
        )
        .outerjoin(AutomationPageBlock, AutomationPageBlock.id == ContentDependency.target_id)
        .outerjoin(Comment, Comment.id == ContentDependency.target_id)
        .outerjoin(CommentThread, CommentThread.id == Comment.thread_id)
        .where(ContentDependency.workspace_id == workspace_id)
    )
    blocks = await session.execute(
        select(
            AutomationPageBlock.id, AutomationPageBlock.page_id, AutomationPageBlock.input_ids
        ).where(
            AutomationPageBlock.workspace_id == workspace_id,
            func.cardinality(AutomationPageBlock.input_ids) > 0,
        )
    )
    return [_Written(*row) for row in records] + [_Written("living_block", *row) for row in blocks]


async def _placed(session: AsyncSession, ids: Collection[uuid.UUID]) -> dict[uuid.UUID, _Placed]:
    """Where each content is, of any kind. What is gone was withdrawn when it went."""
    found: dict[uuid.UUID, _Placed] = {}
    if not ids:
        return found
    statements: list[Select] = [
        select(model.id, model.project_id, model.level_rank, model.audience_id)
        for model in (Page, MemoryItem, Attachment)
    ]
    statements.append(select(Whiteboard.id, Whiteboard.project_id, Whiteboard.level_rank))
    for stmt in statements:
        model_id = stmt.selected_columns[0]
        for content_id, project_id, level_rank, *audience in await session.execute(
            stmt.where(matches_ids(model_id, ids))
        ):
            found[content_id] = _Placed(project_id, level_rank or 0, *(audience or [None]))
    for content_id, conversation in await session.execute(
        select(Message.id, Conversation)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(matches_ids(Message.id, ids))
    ):
        found[content_id] = _Placed(
            conversation.project_id, conversation.level_rank or 0, conversation.limited_to
        )
    return found


async def _limited_readers(
    session: AsyncSession,
    reach: dict[uuid.UUID, dict[uuid.UUID, int]],
    hosts: dict[uuid.UUID, _Placed],
) -> dict[uuid.UUID, set[uuid.UUID]]:
    """Which of these people read each host. A direct conversation has only its audience."""
    members: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    audience_ids = {place.audience_id for place in hosts.values() if place.audience_id}
    if audience_ids:
        for audience_id, user_id in await session.execute(
            select(AudienceMember.audience_id, AudienceMember.user_id).where(
                matches_ids(AudienceMember.audience_id, audience_ids),
                matches_ids(AudienceMember.user_id, reach.keys()),
            )
        ):
            members[audience_id].add(user_id)
    return {
        host_id: {
            user_id
            for user_id, projects in reach.items()
            if (place.audience_id is None or user_id in members[place.audience_id])
            and (
                projects.get(place.project_id, -1) >= place.level_rank
                if place.project_id is not None
                else place.audience_id is not None
            )
        }
        for host_id, place in hosts.items()
    }


async def _checked_when_read(
    session: AsyncSession, written: Iterable[_Written]
) -> dict[uuid.UUID, set[uuid.UUID]]:
    """The inputs of a message that are checked for each reader (``messages.withheld``): it
    stays for who reads them. The page a mirror stands for counts as the mirror."""
    ids = [entry.target_id for entry in written if entry.kind == "message"]
    if not ids:
        return {}
    checked: dict[uuid.UUID, set[uuid.UUID]] = {}
    for message_id, integration in await session.execute(
        select(Message.id, Message.integration).where(matches_ids(Message.id, ids))
    ):
        checked[message_id] = {
            uuid.UUID(item_id) for item_id in (integration or {}).get("input_ids") or ()
        }
    for message_id, item_ids in await session.execute(
        select(AssistantRequest.reply_id, AssistantRequest.item_ids).where(
            matches_ids(AssistantRequest.reply_id, ids)
        )
    ):
        checked[message_id] |= set(item_ids or ())
    mirrored = dict(
        (
            await session.execute(
                select(MemoryItem.id, MemoryItem.external_id).where(
                    MemoryItem.kind == MemoryKind.PAGE,
                    matches_ids(MemoryItem.id, set().union(*checked.values())),
                )
            )
        ).all()
    )
    return {
        message_id: items | {uuid.UUID(mirrored[item]) for item in items if item in mirrored}
        for message_id, items in checked.items()
    }


async def _withdraw(
    session: AsyncSession, record_ids: list[uuid.UUID], block_ids: list[uuid.UUID]
) -> None:
    from syna.automations.provenance import blank

    if record_ids:
        records = await session.scalars(
            delete(ContentDependency)
            .where(matches_ids(ContentDependency.id, record_ids))
            .returning(ContentDependency)
        )
        await privacy.withdraw_records(session, records.all(), [])
    for block_id in sorted(set(block_ids)):
        block = await session.get(
            AutomationPageBlock, block_id, with_for_update=True, populate_existing=True
        )
        if block is not None and block.input_ids:
            await blank(session, block)


async def _readers(
    session: AsyncSession, page: Page, project_ids: set[uuid.UUID]
) -> set[uuid.UUID]:
    """Who reads the page's place and these projects at its level, whatever its audience."""
    wanted = {page.project_id, *project_ids}
    overview = permissions.workspace_access_overview(page.workspace_id).subquery()
    return set(
        await session.scalars(
            select(overview.c.user_id)
            .where(overview.c.project_id.in_(wanted), overview.c.clearance_rank >= page.level_rank)
            .group_by(overview.c.user_id)
            .having(func.count() == len(wanted))
        )
    )


def _restricted(*ids) -> Select:
    return select(Database.id).where(
        Database.id.in_(ids),
        or_(Database.restricted_by.is_not(None), Database.restricted_to.is_not(None)),
    )


async def _keep_for_others(
    session: AsyncSession, page_id: uuid.UUID, project_ids: set[uuid.UUID]
) -> None:
    """Keep a page, with what is in it, for those of its readers who read all its inputs.
    Its record stays, and is checked again when somebody else is to read it."""
    from syna.databases import row_access

    page = await session.get(Page, page_id, with_for_update=True, populate_existing=True)
    if page is None:
        return
    audience = await session.get(Audience, page.audience_id) if page.audience_id else None
    if audience is not None and audience.closed_at is not None:
        return
    readers = await _readers(session, page, project_ids)
    if audience is not None:
        members = await audiences.list_audience_members(session, audience.id)
        if members <= readers:
            return
        readers &= members
    # Who reads a restricted database, or its rows, is decided by its people and its values.
    # What is in a row, or in another page kept for some, is read by who reads that.
    if (
        not readers
        or (audience is not None and audience.row_id not in (None, page.id))
        or await session.scalar(_restricted(page.parent_id, page.id))
    ):
        await privacy.withdraw_records(session, [], [page])
        return
    kept = await session.scalar(select(Audience).where(Audience.row_id == page.id))
    if kept is not None:
        await audiences.set_audience_members(session, kept.id, readers)
    elif audience is not None:
        kept = await audiences.create_audience(
            session, page.workspace_id, readers, page_owner_id=audience.page_owner_id
        )
    else:
        kept = await audiences.create_audience(session, page.workspace_id, readers, row_id=page.id)
    inside = await row_access.carry(session, page, kept.id)
    await _settle_inside(session, [kept.id], {})
    # Whiteboards have no audience: those in the page stay open, beside it.
    await session.execute(
        update(Whiteboard)
        .where(matches_ids(Whiteboard.parent_page_id, inside))
        .values(parent_page_id=None)
    )
    await events.emit(
        session,
        "page.change_privacy",
        workspace_id=page.workspace_id,
        target_type="page",
        target_id=page.id,
        metadata={"private": True, "page_ids": inside},
        payload={"page_ids": inside},
    )


def _is_kept():
    """Whether ``Page`` is kept here for some readers, its ``Audience``. Who reads a database
    kept for chosen people, or the rows a property limits, is decided there."""
    own, around, record = aliased(Database), aliased(Database), aliased(ContentDependency)
    return and_(
        Audience.id == Page.audience_id,
        Audience.row_id == Page.id,
        Audience.closed_at.is_(None),
        exists().where(record.target_id == Page.id, record.target_kind == "page"),
        ~exists().where(own.id == Page.id, own.restricted_to.is_not(None)),
        ~exists().where(
            around.id == Page.parent_id,
            or_(around.restricted_by.is_not(None), around.restricted_to.is_not(None)),
        ),
    )


async def hold(session: AsyncSession, workspace_id: uuid.UUID) -> list[uuid.UUID]:
    """Lock the audiences of the pages kept for some readers, and return them. Whoever changes
    who reads several pages takes them first, before any page: the changes wait in line, and
    each reads what the one before saved."""
    await session.flush()
    return list(
        await session.scalars(
            select(Audience.id)
            .where(Audience.workspace_id == workspace_id, exists().where(_is_kept()))
            .order_by(Audience.id)
            .with_for_update(key_share=True)
        )
    )


async def _follow_people(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    """Give the pages kept for some readers, each with an audience of its own, those they have
    now, and take the others from what is in them."""
    held = await hold(session, workspace_id)
    if not held:
        return
    rows = (
        await session.execute(
            select(Page, ContentDependency.source_ids)
            .join(ContentDependency, ContentDependency.target_id == Page.id)
            .join(Audience, Audience.id == Page.audience_id)
            .where(
                ContentDependency.target_kind == "page", matches_ids(Audience.id, held), _is_kept()
            )
            .order_by(Page.id)
        )
    ).all()
    sources = await _placed(session, {source for _, ids in rows for source in ids})
    needed: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    pages = {page.id: page for page, _ in rows}
    for page, ids in rows:
        needed[page.id] |= {sources[source].project_id for source in ids if source in sources}
    readers = {
        page_id: await _readers(session, pages[page_id], project_ids - {None})
        for page_id, project_ids in needed.items()
    }
    await _settle_inside(session, held, readers)


async def _settle_inside(
    session: AsyncSession,
    audience_ids: Collection[uuid.UUID],
    readers: Mapping[uuid.UUID, set[uuid.UUID]],
) -> None:
    """Nobody reads what is in a kept page without reading the page. What was given to them
    there stays written, and counts again once they do. ``readers``: who may read each kept
    page, wherever it is; without, those it has."""
    from syna.databases import row_access

    for own in await row_access.inside(session, audience_ids):
        if own.limited_to:
            await row_access.sync_people(session, own.id)
            continue
        kept_id = await session.scalar(select(Audience.id).where(Audience.row_id == own.id))
        if kept_id is not None:
            people = readers.get(own.id)
            if people is None:
                people = await audiences.list_audience_members(session, kept_id)
            limit_id = await row_access.above(session, own.id)
            if limit_id is not None:
                people &= await audiences.list_audience_members(session, limit_id)
            await audiences.set_audience_members(session, kept_id, people)
        if own.limited_by:
            await row_access.sync(session, own.id, files=False)


async def _on_settled(session: AsyncSession, event: events.Event) -> None:
    if event.workspace_id is not None:
        await recheck(session, event.workspace_id, event.payload["access_user_ids"])


events.subscribe(_on_settled, actions=["access.settled"])
