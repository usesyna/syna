"""What a message cites and links to, as the reader may see it.

A message refers to memory items (``[[memory:<id>]]``, the citations of the
assistant's answers among them), to pages (``[[page:<id>]]``, links to
Syna's own pages and databases) and to whiteboards (``[[whiteboard:<id>]]``,
links to them) by id only. Each reader resolves them with their own access,
like the references of a page. Unreadable pages are omitted. Unavailable memory
items and whiteboards have a placeholder, so an answer written for the
readers of a conversation reveals nothing to a reader who joined later and
cannot read a source.
"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.auth.models import User
from syna.memory import access as memory_access
from syna.memory.access import ReferenceState
from syna.memory.models import mirrored
from syna.memory.schemas import RelatedItem
from syna.messaging.access import readable_conversations
from syna.messaging.integration_schemas import MessageCitation, MessageReferences
from syna.messaging.models import Conversation, ConversationKind, Message
from syna.messaging.schemas import ReferenceKind, ReferenceOut
from syna.pages import references as page_references
from syna.permissions import Principal
from syna.workspaces import people as known_people


def _ids(message: Message, kind: str) -> list[uuid.UUID]:
    return [uuid.UUID(m["id"]) for m in message.mentions if m["type"] == kind and m.get("id")]


async def resolve(
    session: AsyncSession, principal: Principal, message: Message, *, workspace_id: uuid.UUID
) -> MessageReferences:
    """What the message refers to, for this reader; ``workspace_id`` is the one of its
    conversation: nothing of another workspace is resolved. An answer of the assistant
    withheld from the reader refers to nothing."""
    from syna.messaging.messages import withheld

    if await withheld(session, [message], principal):
        return MessageReferences(citations=[], pages=[], whiteboards=[])
    items = _ids(message, "memory")
    pages = _ids(message, "page")
    boards = _ids(message, "whiteboard")
    # What lives in another workspace than the conversation looks like what is out of reach.
    resolved = await memory_access.resolve_references(
        session, principal, items, workspace_id=workspace_id
    )
    citations = [
        MessageCitation(
            item_id=item_id,
            item=RelatedItem.of(resolved[item_id]),
            page_id=mirrored(resolved[item_id].item).page_id,
            whiteboard_id=mirrored(resolved[item_id].item).whiteboard_id,
        )
        for item_id in items
    ]
    return MessageReferences(
        citations=citations,
        pages=[
            page
            for page in await page_references.resolve_mentions(
                session, principal, pages, workspace_id=workspace_id
            )
            if page.state is ReferenceState.AVAILABLE
        ],
        whiteboards=await page_references.resolve_whiteboards(
            session, principal, boards, workspace_id=workspace_id
        ),
    )


@dataclass(frozen=True, slots=True)
class _Found:
    mentions: list[dict]
    workspace_id: uuid.UUID


def _placeholder(kind: ReferenceKind, target: uuid.UUID, state: ReferenceState) -> ReferenceOut:
    return ReferenceOut(type=kind, id=target, state=state)


async def resolve_many(
    session: AsyncSession, principal: Principal, message_ids: Iterable[uuid.UUID]
) -> list[ReferenceOut]:
    """The people, channels, pages, whiteboards and memory items a page of messages refers
    to, as the caller may see them: each once, in the order of the messages and of the text.

    Messages of conversations the caller cannot read are ignored, so what they refer
    to is not answered, and so are answers of the assistant withheld from the caller. A
    page the caller cannot open is omitted. A person who is no longer in the
    workspace and an item in the trash are
    ``removed``; whatever else the caller cannot reach, whether it exists or lives in
    another workspace, is ``restricted``. A database is a page of kind
    ``database``; a memory item that mirrors a whiteboard says so with ``whiteboard_id``.
    """
    ids = list(dict.fromkeys(message_ids))
    readable = readable_conversations(principal).with_only_columns(Conversation.id).subquery()
    rows = (
        await session.execute(
            select(Message, Conversation.workspace_id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(Message.id.in_(ids), Message.conversation_id.in_(select(readable.c.id)))
        )
    ).all()
    from syna.messaging.messages import withheld

    hidden = await withheld(session, [row[0] for row in rows], principal)
    found = {
        row[0].id: _Found(row[0].mentions, row.workspace_id)
        for row in rows
        if row[0].id not in hidden
    }
    wanted: dict[uuid.UUID, dict[tuple[str, uuid.UUID], None]] = {}
    for message_id in ids:
        row = found.get(message_id)
        for mention in row.mentions if row else []:
            if mention["type"] in _KINDS and mention.get("id"):
                key = (mention["type"], uuid.UUID(mention["id"]))
                wanted.setdefault(row.workspace_id, {})[key] = None
    answers: dict[tuple[uuid.UUID, str, uuid.UUID], ReferenceOut] = {}
    for workspace_id, keys in wanted.items():
        for kind, resolve in _RESOLVERS.items():
            targets = [target for found_kind, target in keys if found_kind == kind]
            if targets:
                for answer in await resolve(session, principal, workspace_id, targets):
                    answers[(workspace_id, kind, answer.id)] = answer
    result: dict[tuple[str, uuid.UUID], ReferenceOut] = {}
    for message_id in ids:
        row = found.get(message_id)
        for mention in row.mentions if row else []:
            if mention["type"] in _KINDS and mention.get("id"):
                key = (mention["type"], uuid.UUID(mention["id"]))
                answer = answers.get((row.workspace_id, *key))
                if answer is not None and (key not in result or not _is_placeholder(answer)):
                    result[key] = answer
    return list(result.values())


def _is_placeholder(answer: ReferenceOut) -> bool:
    return answer.state is not ReferenceState.AVAILABLE


async def _people(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID, user_ids: list[uuid.UUID]
) -> list[ReferenceOut]:
    from syna.messaging import conversations, guests

    present = await permissions.members_with_access(session, workspace_id, user_ids, guests=True)
    hidden: set[uuid.UUID] = set()
    if await guests.is_guest(session, workspace_id, principal.user_id):
        # A guest of this workspace (whatever they are elsewhere) sees only the people
        # they share a conversation with there.
        hidden = present - await conversations.shared_with(session, workspace_id, principal.user_id)
        present -= hidden
    elif (known := await known_people.seen(session, principal, workspace_id)) is not None:
        # An external person is not told that they exist.
        present &= known
    names = dict(
        (await session.execute(select(User.id, User.name).where(User.id.in_(present)))).all()
    )
    return [
        ReferenceOut(type="user", id=user_id, state=ReferenceState.AVAILABLE, title=names[user_id])
        if user_id in names
        else _placeholder(
            "user",
            user_id,
            ReferenceState.RESTRICTED if user_id in hidden else ReferenceState.REMOVED,
        )
        for user_id in user_ids
    ]


async def _channels(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID, ids: list[uuid.UUID]
) -> list[ReferenceOut]:
    rows = await session.scalars(
        readable_conversations(principal, workspace_id=workspace_id)
        .with_only_columns(Conversation)
        .where(Conversation.id.in_(ids), Conversation.kind == ConversationKind.CHANNEL)
    )
    readable = {conversation.id: conversation for conversation in rows}
    return [
        ReferenceOut(
            type="channel",
            id=channel_id,
            state=ReferenceState.AVAILABLE,
            title=readable[channel_id].name,
            kind="channel",
            level_rank=readable[channel_id].level_rank,
            project_id=readable[channel_id].project_id,
        )
        if channel_id in readable
        else _placeholder("channel", channel_id, ReferenceState.RESTRICTED)
        for channel_id in ids
    ]


async def _pages(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID, ids: list[uuid.UUID]
) -> list[ReferenceOut]:
    mentions = await page_references.resolve_mentions(
        session, principal, ids, workspace_id=workspace_id
    )
    return [
        ReferenceOut(
            type="page",
            id=mention.page_id,
            state=mention.state,
            title=mention.title,
            kind=mention.kind,
            level_rank=mention.level_rank,
            project_id=mention.project_id,
        )
        for mention in mentions
        if mention.state is ReferenceState.AVAILABLE
    ]


async def _items(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID, ids: list[uuid.UUID]
) -> list[ReferenceOut]:
    resolved = await memory_access.resolve_references(
        session, principal, ids, workspace_id=workspace_id
    )
    answers = []
    for item_id in ids:
        reference = RelatedItem.of(resolved[item_id])
        # Only for a reader of the item: what it mirrors is part of what it is.
        available = reference.state is ReferenceState.AVAILABLE
        source = mirrored(resolved[item_id].item if available else None)
        answers.append(
            ReferenceOut(
                type="memory",
                id=item_id,
                state=reference.state,
                title=reference.title,
                kind=reference.kind,
                level_rank=reference.level_rank,
                project_id=reference.project_id,
                page_id=source.page_id,
                whiteboard_id=source.whiteboard_id,
            )
        )
    return answers


async def _whiteboards(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID, ids: list[uuid.UUID]
) -> list[ReferenceOut]:
    boards = await page_references.resolve_whiteboards(
        session, principal, ids, workspace_id=workspace_id
    )
    return [
        ReferenceOut(
            type="whiteboard",
            id=board.whiteboard_id,
            state=board.state,
            title=board.title,
            icon=board.icon,
            kind="whiteboard" if board.state is ReferenceState.AVAILABLE else None,
            level_rank=board.level_rank,
            project_id=board.project_id,
        )
        for board in boards
    ]


_RESOLVERS = {
    "user": _people,
    "channel": _channels,
    "page": _pages,
    "whiteboard": _whiteboards,
    "memory": _items,
}
_KINDS = frozenset(_RESOLVERS)
