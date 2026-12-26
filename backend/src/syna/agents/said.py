"""The messages behind an item of the memory, for a run that read it.

An item of ``messaging.mirror`` is only where some messages are now: somebody replies, and they
go to another item while the first is deleted. A run holds the messages themselves instead, as
when it reads the conversation: it goes on, and what it wrote stays, until one of them is
deleted or can no longer be read.
"""

import dataclasses
import uuid
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.ask.conversations import tool_source
from syna.ask.provenance import Provenance, Source, SourceKind, readable_rows
from syna.ask.service import AskSource
from syna.db import matches_ids
from syna.memory.content import HELD_MESSAGES
from syna.memory.models import MemoryItem
from syna.messaging.mirror import SOURCE_TYPE, mirrored
from syna.messaging.models import Conversation, Message
from syna.permissions import Principal

# Messages a run holds this way: past them the items stay as they are.
MAX_MESSAGES = 5000


# The clock of who wrote an item, and the time it took to save it, are not those of the run.
MARGIN = timedelta(minutes=1)


def _read_in(item, since: datetime) -> list[uuid.UUID] | None:
    """The messages an item was made from since the run began: those in it, and those that
    left it meanwhile. None for an item that does not say."""
    held = item.meta.get(HELD_MESSAGES)
    if held is None:
        return None
    left = [key for key, at in held["left"].items() if datetime.fromisoformat(at) >= since - MARGIN]
    return [uuid.UUID(key) for key in (*held["ids"], *left)]


def _of(external_id: str):
    """The messages an item that does not say may hold. Of a day also those with replies: they
    may have left it since it was read."""
    kind, _, name = external_id.partition(":")
    if kind == "thread":
        root_id = uuid.UUID(name)
        return or_(Message.id == root_id, Message.thread_root_id == root_id)
    start = datetime.combine(date.fromisoformat(name), time(), UTC)
    return (
        Message.thread_root_id.is_(None)
        & (Message.created_at >= start)
        & (Message.created_at < start + timedelta(days=1))
    )


async def hold_messages(
    session: AsyncSession,
    principal: Principal,
    held: Provenance,
    sources: list[AskSource],
    read_at: dict[uuid.UUID, datetime | None],
    since: datetime,
) -> None:
    """Hold in ``held``, and cite in ``sources``, messages and their conversation in place of
    the items they were read in since ``since``. ``read_at``: when each was last edited, as it
    was read."""
    ids = [row_id for kind, row_id in held.sources if kind is SourceKind.ITEM]
    if not ids:
        return
    items = (
        await session.execute(
            select(
                MemoryItem.id, MemoryItem.connection_id, MemoryItem.external_id, MemoryItem.meta
            ).where(matches_ids(MemoryItem.id, ids), MemoryItem.source_type == SOURCE_TYPE)
        )
    ).all()
    for item in items:
        wanted = _read_in(item, since)
        found = {
            row.id: row.edited_at
            for row in await session.execute(
                select(Message.id, Message.edited_at)
                .where(
                    Message.conversation_id == item.connection_id,
                    mirrored(),
                    _of(item.external_id) if wanted is None else matches_ids(Message.id, wanted),
                )
                .limit(MAX_MESSAGES + 1)
            )
        }
        if len(read_at.keys() | set(wanted or found)) > MAX_MESSAGES:
            continue
        if gone := set(wanted or ()) - found.keys():
            # Deleted since it was read, and it had left the item (``edited_since``).
            read_at.update(dict.fromkeys(gone, None))
            continue
        if not found:
            continue
        rows = await readable_rows(session, principal, {SourceKind.MESSAGE: found})
        conversation = await session.get(Conversation, item.connection_id)
        # Editing or deleting a message deletes its item at once: while it is there, these are
        # the messages that were read.
        there = await session.scalar(select(MemoryItem.id).where(MemoryItem.id == item.id))
        if len(rows) != len(found) or conversation is None or there is None:
            continue
        read = held.sources.pop((SourceKind.ITEM, item.id))
        for row in rows:
            assert isinstance(row, Source)
            levels = [rank for rank in (read.level_rank, row.level_rank) if rank is not None]
            held.note(
                dataclasses.replace(
                    row,
                    level_rank=max(levels, default=None),
                    audience_id=read.audience_id or row.audience_id,
                    project_private=read.project_private,
                )
            )
        for message_id, edited_at in found.items():
            read_at.setdefault(message_id, edited_at)
        for index, source in enumerate(sources):
            if source.passage.item_id == item.id:
                passage = tool_source(conversation, source.passage.text)
                sources[index] = dataclasses.replace(source, passage=passage)


async def edited_since(session: AsyncSession, read_at: dict[uuid.UUID, datetime | None]) -> bool:
    """Whether what a run read in one of these messages is no longer what it says."""
    if not read_at:
        return False
    rows = await session.execute(
        select(Message.id, Message.edited_at).where(
            matches_ids(Message.id, list(read_at)), Message.deleted_at.is_(None)
        )
    )
    return {row.id: row.edited_at for row in rows} != read_at
