"""Messages: posting, threads, references, reactions, attachments, edits, deletion,
pins, saved messages and history.

Functions add and flush; the caller commits. Callers check that the person can
read the conversation first (``syna.messaging.access``): everyone who can read
can post. Every change emits its domain event and publishes to the realtime
stream as its last step.

Answers of the assistant
------------------------
An answer is shown only to a reader who can read now every item it was
written from (``AssistantRequest.item_ids``). To anyone else it is
**withheld**: the message is there with its author and time, ``withheld`` is
true with a reason, and its text and references are empty, on every path that
returns messages. Whoever serializes messages says for whom (a principal, or
:data:`EVERY_READER` for an event every current reader of the conversation
receives); full-text search leaves withheld answers out, since matching their
words would tell what they say.

References
----------
A body refers to things with ``[[user:<id>]]``, ``[[everyone]]`` (every member
of the conversation), ``[[here]]`` (the members present now),
``[[channel:<id>]]``, ``[[page:<id>]]`` and ``[[memory:<id>]]``. They are
stored with the message as data, ids only: whoever renders a message resolves
each reference with the access of the reader, so a message never carries the
name of a channel or the title of a page its readers may not see.
"""

import enum
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, NamedTuple

from fastapi import status
from sqlalchemy import (
    ColumnElement,
    Select,
    Uuid,
    and_,
    case,
    cast,
    delete,
    func,
    literal,
    or_,
    select,
    tuple_,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB, distinct_on, insert
from sqlalchemy.exc import InvalidRequestError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna import events, permissions, realtime
from syna.agents.models import Agent
from syna.auth.models import shown_name
from syna.blocks import service as blocks
from syna.databases.access import Reader as ContentReader
from syna.errors import ApiError
from syna.messaging import conversations, groups, notifications, throttle, unread
from syna.messaging.access import (
    ConversationAccess,
    deliverable_to_bots,
    deliverable_to_bots_clause,
    get_access,
    message_recipients,
    reaches_direct,
    readable_conversations,
    readable_ids,
    readers,
    readers_now,
    recipients,
    require_access,
    require_live_direct_participants,
    to_readers,
)
from syna.messaging.conversations import IN_TIMELINE, ROW_LOCK
from syna.messaging.integration_models import AssistantRequest, ConversationBot
from syna.messaging.models import (
    AGENT_SOURCE_PREFIX,
    SLACK_SOURCE,
    AuthorKind,
    Conversation,
    Message,
    MessageAttachment,
    MessageReaction,
    MessageReminder,
    MessageRevision,
    MessageRow,
    MessageVote,
    Notification,
    SavedMessage,
    ThreadFollower,
    from_slack,
)
from syna.messaging.references import (
    mentioned_users,
    page_ids,
    parse_mentions,
    unreadable_pages,
    without_broadcasts,
    without_pages,
)
from syna.messaging.schemas import (
    CallOut,
    ConversationFileOut,
    ConversationFilePage,
    ForwardedOut,
    IntegrationOut,
    LinkPreviewOut,
    MentionOut,
    MessageAttachmentOut,
    MessageButtonsOut,
    MessageCreate,
    MessageOut,
    MessagePage,
    PollOptionOut,
    PollOut,
    ReactionOut,
    RevisionOut,
    SavedMessageOut,
    SystemEventOut,
    ThreadOut,
    ThreadSummaryOut,
    ThreadSummaryPage,
)
from syna.pages.models import Page
from syna.permissions import Principal
from syna.security import attempt_digest
from syna.storage import service as storage
from syna.storage.models import Attachment
from syna.workspaces import hold, invited_mentions

# Different emoji on one message, and pinned messages in one conversation.
MAX_REACTIONS = 50
MAX_PINS = 100

# A deleted message stays visible only as the placeholder a thread hangs from.
VISIBLE_IN_HISTORY = or_(Message.deleted_at.is_(None), Message.reply_count > 0)


def _not_found() -> ApiError:
    return ApiError(status.HTTP_404_NOT_FOUND, "message.not_found", "Message not found")


def _empty() -> ApiError:
    return ApiError(
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "message.empty",
        "A message needs some text or a file",
    )


def _require_live(message: Message) -> None:
    if message.deleted_at is not None:
        raise _not_found()


async def share_conversation(session: AsyncSession, conversation_id: uuid.UUID) -> None:
    """Taken before the lock of a message, everywhere: the conversation, then its messages,
    the first one of a thread after the reply. Shared, so posts go on; who takes out many
    messages (``syna.messaging.expunge``) has the conversation alone, and waits before it
    holds any of them."""
    await session.execute(
        select(Conversation.id)
        .where(Conversation.id == conversation_id)
        .with_for_update(read=True, key_share=True)
    )


async def _lock(session: AsyncSession, message: Message) -> None:
    """Lock the message and read it again before checking or changing it.

    A deletion committed meanwhile is seen, so nothing publishes the text it
    removed.
    """
    await share_conversation(session, message.conversation_id)
    try:
        await session.refresh(message, with_for_update=ROW_LOCK)
    except InvalidRequestError:
        # Old messages are deleted with their row.
        raise _not_found() from None


def _require_writable(conversation: Conversation) -> None:
    if conversation.archived_at is not None:
        raise ApiError(
            status.HTTP_409_CONFLICT, "conversation.archived", "This conversation is archived"
        )


def _require_may_start(
    access: ConversationAccess, thread_root_id: uuid.UUID | None, *, broadcast: bool = False
) -> None:
    """In an announcement channel only its managers write in the main timeline."""
    in_thread = thread_root_id is not None and not broadcast
    if access.conversation.managers_post and not in_thread and not access.can_manage:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "conversation.managers_post",
            "Only the managers post in this channel: reply in a thread instead",
        )


# --- References -------------------------------------------------------------


async def agents_in(
    session: AsyncSession, conversation: Conversation, user_ids: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """The accounts among ``user_ids`` of agents added to the conversation."""
    if not user_ids:
        return set()
    return set(
        await session.scalars(
            select(Agent.user_id)
            .join(ConversationBot, ConversationBot.bot_id == Agent.bot_id)
            .where(ConversationBot.conversation_id == conversation.id, Agent.user_id.in_(user_ids))
        )
    )


async def _mentions(
    session: AsyncSession, conversation: Conversation, body: str
) -> tuple[str, list[dict[str, Any]]]:
    """Parse the references, keeping the people only when they are in the workspace or invited
    to it. Links to Syna's own pages, memories and conversations are references too. Returns
    the body as well: it names the account of who accepted their invitation meanwhile."""
    from syna.messaging.previews import internal_references

    mentions = parse_mentions(body)
    mentions += [found for found in internal_references(body) if found not in mentions]
    mentioned_pages = {uuid.UUID(ref["id"]) for ref in mentions if ref["type"] == "page"}
    mentions += [
        {"type": "page", "id": str(page_id)} for page_id in sorted(page_ids(body) - mentioned_pages)
    ]
    people = await permissions.members_with_access(
        session, conversation.workspace_id, mentioned_users(mentions), guests=True
    )
    known = {
        *people,
        *await groups.names(session, conversation.workspace_id, mentions),
        # The agents of the conversation: mentioning one may start it (``syna.agents``).
        *await agents_in(session, conversation, mentioned_users(mentions)),
    }
    waiting, joined = await invited_mentions.settle(
        session, conversation.workspace_id, mentioned_users(mentions) - known
    )
    if joined:
        return await _mentions(session, conversation, invited_mentions.renamed(body, joined))
    for mention in mentions:
        if mention["type"] == "user" and uuid.UUID(mention["id"]) in waiting:
            mention["type"] = "invited"
    return body, [
        mention
        for mention in mentions
        if mention["type"] not in ("user", "group") or uuid.UUID(mention["id"]) in known
    ]


# --- Answers of the assistant ----------------------------------------------


class Audience(enum.Enum):
    """For whom messages are serialized when it is not one principal."""

    # Every person who reads the conversation now: an event of the stream.
    EVERY_READER = "every_reader"
    # The answer being posted, which its caller has just checked for the readers.
    CHECKED = "checked"


EVERY_READER = Audience.EVERY_READER
CHECKED = Audience.CHECKED
Reader = Principal | Audience

# Why an answer is withheld (``MessageOut.withheld_reason``).
SOURCES_UNAVAILABLE = "sources_unavailable"


def _readable_message_sources(principal: Principal):
    from syna.memory import access
    from syna.memory.models import MemoryItem

    scope = permissions.access_scope(principal).cte()
    return select(MemoryItem.id).join(scope, access.readable(principal, scope))


def answer_visible(principal: Principal, message=Message):
    """SQL counterpart of the source check, usable before ordering or counting messages."""
    sources = _readable_message_sources(principal)
    item = func.unnest(AssistantRequest.item_ids).table_valued("id").render_derived()
    hidden = (
        select(1)
        .select_from(item)
        .where(item.c.id.not_in(sources))
        .correlate(AssistantRequest)
        .exists()
    )
    recorded = (
        select(1)
        .where(
            AssistantRequest.reply_id == message.id,
            or_(
                AssistantRequest.outcome != "answered",
                and_(AssistantRequest.item_ids.is_not(None), ~hidden),
            ),
        )
        .correlate(message)
        .exists()
    )
    return or_(message.author_kind != AuthorKind.ASSISTANT, recorded)


def content_visible(principal: Principal, message=Message):
    """Visibility of derived messages when the result contains only counts."""
    inputs = message.integration["input_ids"]
    is_array = func.jsonb_typeof(inputs) == "array"
    items = (
        func.jsonb_array_elements_text(case((is_array, inputs))).table_valued("id").render_derived()
    )
    hidden = (
        select(1)
        .select_from(items)
        .where(cast(items.c.id, Uuid).not_in(_readable_message_sources(principal)))
        .correlate(message)
        .exists()
    )
    return and_(
        answer_visible(principal, message),
        or_(inputs.is_(None), and_(is_array, ~hidden)),
    )


def reminder_visible(principal: Principal):
    """A live target whose content and thread destination the reader may see."""
    root = aliased(Message)
    return and_(
        Message.deleted_at.is_(None),
        Message.author_kind != AuthorKind.SYSTEM,
        content_visible(principal),
        or_(
            Message.thread_root_id.is_(None),
            select(1)
            .where(
                root.id == Message.thread_root_id,
                root.conversation_id == Message.conversation_id,
                or_(root.deleted_at.is_not(None), content_visible(principal, root)),
            )
            .correlate(Message)
            .exists(),
        ),
    )


async def withheld(
    session: AsyncSession, messages: Sequence[Message], reader: Reader
) -> set[uuid.UUID]:
    """The derived messages that ``reader`` may not read now:
    those written from an item they cannot read, and those whose items were not recorded."""
    answers = [
        message
        for message in messages
        if message.author_kind is AuthorKind.ASSISTANT and message.deleted_at is None
    ]
    if reader is CHECKED:
        return set()
    if isinstance(reader, Principal):
        hidden = (
            set(
                await session.scalars(
                    select(Message.id).where(
                        Message.id.in_([message.id for message in answers]),
                        ~answer_visible(reader),
                    )
                )
            )
            if answers
            else set()
        )
        # Messages a rule wrote from items follow those items, as for answers.
        derived_inputs: dict[uuid.UUID, set[uuid.UUID]] = {}
        for message in messages:
            if message.deleted_at is not None or "input_ids" not in (message.integration or {}):
                continue
            ids = message.integration["input_ids"]
            if ids is None:
                hidden.add(message.id)
            else:
                derived_inputs[message.id] = {uuid.UUID(item_id) for item_id in ids}
        if derived_inputs:
            from syna.memory.access import ReferenceState, resolve_references

            references = await resolve_references(
                session, reader, set().union(*derived_inputs.values())
            )
            readable = {
                item_id
                for item_id, reference in references.items()
                if reference.state is ReferenceState.AVAILABLE
            }
            hidden |= {
                message_id for message_id, ids in derived_inputs.items() if not ids <= readable
            }
        return hidden
    rows = (
        (
            await session.execute(
                select(
                    AssistantRequest.reply_id, AssistantRequest.outcome, AssistantRequest.item_ids
                )
                .where(AssistantRequest.reply_id.in_([message.id for message in answers]))
                .execution_options(populate_existing=True)
            )
        ).all()
        if answers
        else []
    )
    found = {row.reply_id: row for row in rows}
    hidden: set[uuid.UUID] = set()
    inputs: dict[uuid.UUID, set[uuid.UUID]] = {}
    for message in messages:
        if message.deleted_at is not None or "input_ids" not in (message.integration or {}):
            continue
        ids = message.integration["input_ids"]
        if ids is None:
            hidden.add(message.id)
        else:
            inputs[message.id] = {uuid.UUID(item_id) for item_id in ids}
    for message in answers:
        row = found.get(message.id)
        if row is not None and row.outcome not in (None, "answered"):
            # A fixed reply: its only references are resolved per reader.
            continue
        if row is None or row.outcome is None or row.item_ids is None:
            hidden.add(message.id)
        else:
            inputs[message.id] = set(row.item_ids)
    if not inputs:
        return hidden
    by_conversation = {message.id: message.conversation_id for message in answers}
    for conversation_id in {by_conversation[message_id] for message_id in inputs}:
        conversation = await session.get_one(Conversation, conversation_id)
        mine = {m: ids for m, ids in inputs.items() if by_conversation[m] == conversation_id}
        readable = await readable_by_everyone(session, conversation, set().union(*mine.values()))
        hidden |= {message_id for message_id, ids in mine.items() if not ids <= readable}
    return hidden


async def of_agent(
    session: AsyncSession, agent_id: uuid.UUID, source_ids: Sequence[uuid.UUID]
) -> dict[str, Any]:
    """What a message an agent posts keeps (``Message.integration``): the agent, and the
    memory items it was written from, those mirroring the pages included, which
    :func:`withheld` checks for every reader. Like the posts of rules, it stays out of the
    memory and never goes to a bot."""
    from syna.memory import derivations
    from syna.memory.models import MemoryItem

    kept: dict[str, Any] = {"source": f"{AGENT_SOURCE_PREFIX}{agent_id}"}
    if source_ids:
        items = set(
            await session.scalars(select(MemoryItem.id).where(MemoryItem.id.in_(source_ids)))
        )
        items |= set((await derivations.mirror_ids(session, set(source_ids))).values())
        if items:
            kept["input_ids"] = [str(item_id) for item_id in sorted(items)]
    return kept


async def readable_by_everyone(
    session: AsyncSession,
    conversation: Conversation,
    item_ids: Collection[uuid.UUID],
    reader_ids: Collection[uuid.UUID] | None = None,
) -> set[uuid.UUID]:
    """The items every reader of the conversation (now, or ``reader_ids``) can read."""
    from syna.auth.principal import principal_of_user
    from syna.search.service import readable_now_shared

    if not item_ids:
        return set()
    if reader_ids is None:
        reader_ids = await readers_now(session, conversation)
    principals = [await principal_of_user(session, user_id) for user_id in sorted(reader_ids)]
    readable = await readable_now_shared(
        session,
        principals,
        item_ids,
        workspace_id=conversation.workspace_id,
        audience_id=conversation.limited_to,
    )
    return set(readable)


# --- Reading ----------------------------------------------------------------


async def require_message(
    session: AsyncSession, principal: Principal, message_id: uuid.UUID
) -> tuple[Message, ConversationAccess]:
    """A message of a conversation the caller can read; 404 otherwise (also for a bot and
    what is not for bots).

    The message is read with its conversation in one statement, both as they are then (a
    message already in the session is read again): where its text is kept is the place it
    was read at, which a change made right after cannot pair with older text."""
    found = (
        await session.execute(
            select(Message, Conversation)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(Message.id == message_id)
            .execution_options(populate_existing=True)
        )
    ).one_or_none()
    message = found.Message if found is not None else None
    access = await get_access(session, principal, message.conversation_id) if message else None
    if message is None or access is None:
        raise _not_found()
    if access.is_bot and not deliverable_to_bots(message):
        raise _not_found()
    return message, access


def _for(reader: Reader) -> list:
    """What of a conversation the reader may list: a bot, nothing from the memory."""
    if isinstance(reader, Principal) and reader.is_bot:
        return [deliverable_to_bots_clause()]
    return []


def message_out(
    message: Message,
    reactions: dict[str, list[uuid.UUID]] | None = None,
    attachments: Sequence[MessageAttachmentOut] = (),
    custom: dict[str, uuid.UUID] | None = None,
    *,
    hidden: bool = False,
    from_global: bool = False,
    row_ids: Sequence[uuid.UUID] = (),
    votes: Mapping[int, list[uuid.UUID]] | None = None,
) -> MessageOut:
    """``hidden``: an answer of the assistant withheld from the reader (:func:`withheld`)."""
    deleted = message.deleted_at is not None
    imported = from_slack(message.integration)
    # Who reacted in Slack and is not a member, by emoji.
    others = message.integration.get("reactions", {}) if imported and not deleted else {}
    reacted = {**{emoji: [] for emoji in others}, **(reactions or {})}
    return MessageOut(
        id=message.id,
        from_global=from_global,
        conversation_id=message.conversation_id,
        seq=message.seq,
        author_id=message.author_id,
        author_kind=message.author_kind,
        integration=(
            IntegrationOut(name=message.integration["name"], icon=message.integration["icon"])
            if message.integration and message.author_kind is AuthorKind.INTEGRATION
            else None
        ),
        imported_from=SLACK_SOURCE if imported else None,
        system=SystemEventOut.model_validate(message.system_event)
        if message.system_event and message.author_kind is AuthorKind.SYSTEM
        else None,
        call=CallOut(url=message.system_event["url"], host=message.system_event["host"])
        if message.system_event and message.author_kind is not AuthorKind.SYSTEM and not deleted
        else None,
        forwarded=ForwardedOut(
            message_id=message.forwarded_from_id,
            **message.forwarded | {"author_name": shown_name(message.forwarded["author_name"])},
        )
        if message.forwarded and not deleted
        else None,
        poll=PollOut(
            options=[
                PollOptionOut(text=text, user_ids=(votes or {}).get(option, []))
                for option, text in enumerate(message.poll["options"])
            ],
            multiple=message.poll["multiple"],
            closed_at=message.poll["closed_at"],
        )
        if message.poll and not deleted
        else None,
        buttons=MessageButtonsOut.model_validate(message.buttons)
        if message.buttons and not deleted
        else None,
        row_ids=[] if deleted else list(row_ids),
        body=None if deleted else "" if hidden else message.body,
        mentions=[]
        if hidden
        else [MentionOut.model_validate(mention) for mention in message.mentions],
        withheld=hidden,
        withheld_reason=SOURCES_UNAVAILABLE if hidden else None,
        thread_root_id=message.thread_root_id,
        broadcast=message.broadcast,
        reply_count=message.reply_count,
        reply_user_ids=message.reply_user_ids,
        last_reply_at=message.last_reply_at,
        reactions=[
            ReactionOut(
                emoji=emoji,
                count=len(user_ids) + len(others.get(emoji, ())),
                user_ids=user_ids,
                names=others.get(emoji, []),
                custom_emoji_id=(custom or {}).get(emoji),
            )
            for emoji, user_ids in reacted.items()
        ],
        attachments=list(attachments),
        link_previews=[
            LinkPreviewOut(
                url=entry["url"],
                title=entry.get("title"),
                description=entry.get("description"),
                site_name=entry.get("site_name"),
            )
            for entry in ([] if deleted or hidden else message.link_previews)
            if not entry.get("removed")
        ],
        created_at=message.created_at,
        edited_at=message.edited_at,
        deleted_at=message.deleted_at,
        pinned_at=message.pinned_at,
        pinned_by_id=message.pinned_by_id,
    )


async def merged_message_ids(
    session: AsyncSession, rows: Sequence[Message], principal: Principal
) -> set[uuid.UUID]:
    """Show merged provenance only once at least two sources are readable to this viewer."""
    # The old from_global marker depended on the sender's scope.
    posts = [
        row
        for row in rows
        if row.author_kind is AuthorKind.PERSON
        and row.deleted_at is None
        and row.thread_root_id is None
        and (row.integration or {}).get("posted_in_messages")
    ]
    if not posts or not reaches_direct(principal):
        return set()
    readable = (
        readable_ids(principal)
        .with_only_columns(Conversation.id, Conversation.direct_key, Conversation.created_at)
        .where(Conversation.direct_key.is_not(None))
        .cte()
    )
    keys = select(readable.c.direct_key).where(
        readable.c.id.in_({row.conversation_id for row in posts})
    )
    sources = await session.execute(
        select(readable).where(readable.c.direct_key.in_(keys)).order_by(readable.c.created_at)
    )
    key_by_id = {}
    first = set()
    merged_since = {}
    for source_id, key, created_at in sources:
        key_by_id[source_id] = key
        if key in first:
            merged_since.setdefault(key, created_at)
        first.add(key)
    return {
        row.id
        for row in posts
        if (since := merged_since.get(key_by_id.get(row.conversation_id))) is not None
        and row.created_at >= since
    }


async def _rows_of(
    session: AsyncSession, message_ids: Sequence[uuid.UUID], reader: Reader
) -> dict[uuid.UUID, list[uuid.UUID]]:
    """The rows made from each message, only those the person can read when there is one."""
    statement = (
        select(MessageRow.message_id, MessageRow.row_id)
        .join(Page, Page.id == MessageRow.row_id)
        .where(MessageRow.message_id.in_(message_ids), Page.trashed_at.is_(None))
        .order_by(MessageRow.created_at, MessageRow.id)
    )
    if isinstance(reader, Principal):
        if reader.is_bot:
            return {}
        statement = statement.where(
            ContentReader(reader).can_read(Page.project_id, Page.level_rank, Page.audience_id)
        )
    found: dict[uuid.UUID, list[uuid.UUID]] = {}
    for message_id, row_id in await session.execute(statement):
        found.setdefault(message_id, []).append(row_id)
    return found


async def serialize(
    session: AsyncSession, messages: Sequence[Message], reader: Reader
) -> list[MessageOut]:
    """The messages with their reactions and attachments, in the same order, as ``reader``
    may see them (answers of the assistant may be withheld)."""
    ids = [message.id for message in messages]
    hidden = await withheld(session, messages, reader)
    merged = (
        await merged_message_ids(session, messages, reader)
        if isinstance(reader, Principal)
        else set()
    )
    reactions: dict[uuid.UUID, dict[str, list[uuid.UUID]]] = {}
    custom: dict[uuid.UUID, dict[str, uuid.UUID]] = {}
    attachments: dict[uuid.UUID, list[MessageAttachmentOut]] = {}
    made: dict[uuid.UUID, list[uuid.UUID]] = {}
    if ids:
        for message_id, emoji, user_id, custom_id in await session.execute(
            select(
                MessageReaction.message_id,
                MessageReaction.emoji,
                MessageReaction.user_id,
                MessageReaction.custom_emoji_id,
            )
            .where(MessageReaction.message_id.in_(ids))
            .order_by(MessageReaction.created_at, MessageReaction.id)
        ):
            reactions.setdefault(message_id, {}).setdefault(emoji, []).append(user_id)
            if custom_id is not None:
                custom.setdefault(message_id, {})[emoji] = custom_id
        for row, attachment in await session.execute(
            select(MessageAttachment, Attachment)
            .join(Attachment, Attachment.id == MessageAttachment.attachment_id)
            .where(MessageAttachment.message_id.in_(ids), Attachment.trashed_at.is_(None))
            .order_by(MessageAttachment.position)
        ):
            shown = MessageAttachmentOut.model_validate(attachment).model_copy(
                update={"transcript": row.transcript, "transcript_state": row.transcript_state}
            )
            attachments.setdefault(row.message_id, []).append(shown)
        made = await _rows_of(session, ids, reader)
    votes: dict[uuid.UUID, dict[int, list[uuid.UUID]]] = {}
    if polls := [message.id for message in messages if message.poll]:
        for message_id, option, user_id in await session.execute(
            select(MessageVote.message_id, MessageVote.option, MessageVote.user_id)
            .where(MessageVote.message_id.in_(polls))
            .order_by(MessageVote.created_at, MessageVote.id)
        ):
            votes.setdefault(message_id, {}).setdefault(option, []).append(user_id)
    results = [
        message_out(
            message,
            reactions.get(message.id),
            attachments.get(message.id, ()),
            custom.get(message.id),
            hidden=message.id in hidden,
            from_global=message.id in merged,
            row_ids=made.get(message.id, ()),
            votes=votes.get(message.id),
        )
        for message in messages
    ]
    if isinstance(reader, Principal):
        hidden_pages = await unreadable_pages(
            session,
            reader,
            (result.body for result in results if result.body),
            mentioned=(
                mention.id
                for result in results
                for mention in result.mentions
                if mention.type == "page" and mention.id is not None
            ),
        )
        for result in results:
            if result.body:
                result.body = without_pages(result.body, hidden_pages)
            result.mentions = [
                mention
                for mention in result.mentions
                if mention.type != "page" or mention.id not in hidden_pages
            ]
    return results


async def serialize_one(session: AsyncSession, message: Message, reader: Reader) -> MessageOut:
    return (await serialize(session, [message], reader))[0]


async def get_message(session: AsyncSession, message: Message, reader: Reader) -> MessageOut:
    if message.deleted_at is not None and message.reply_count == 0:
        raise _not_found()
    return await serialize_one(session, message, reader)


# --- History ----------------------------------------------------------------


async def _window(
    session: AsyncSession,
    base: Select[tuple[Message]],
    *,
    before: int | None,
    after: int | None,
    around: int | None,
    limit: int,
) -> tuple[list[Message], bool, bool]:
    """A page of ``base`` in ascending ``seq`` order: ``(messages, has_older, has_newer)``.

    Every query walks an index on ``seq`` from the cursor, so a page costs the
    same at any depth of the history.
    """

    async def older(bound: int | None, count: int) -> tuple[list[Message], bool]:
        stmt = base.order_by(Message.seq.desc()).limit(count + 1)
        if bound is not None:
            stmt = stmt.where(Message.seq < bound)
        rows = list(await session.scalars(stmt))
        return rows[:count][::-1], len(rows) > count

    async def newer(bound: int, count: int) -> tuple[list[Message], bool]:
        stmt = base.where(Message.seq > bound).order_by(Message.seq).limit(count + 1)
        rows = list(await session.scalars(stmt))
        return rows[:count], len(rows) > count

    if around is not None:
        # The message itself, then half a page on each side.
        first, has_older = await older(around + 1, limit // 2 + 1)
        second, has_newer = await newer(around, limit - len(first))
        return first + second, has_older, has_newer
    if after is not None:
        rows, has_newer = await newer(after, limit)
        return rows, (await older(after + 1, 0))[1], has_newer
    rows, has_older = await older(before, limit)
    return rows, has_older, before is not None and (await newer(before - 1, 0))[1]


async def _anchor(
    session: AsyncSession, conversation: Conversation, message_id: uuid.UUID | None, *scope
) -> int | None:
    """The ``seq`` of the message a page is anchored to."""
    if message_id is None:
        return None
    seq = await session.scalar(
        select(Message.seq).where(
            Message.id == message_id, Message.conversation_id == conversation.id, *scope
        )
    )
    if seq is None:
        raise _not_found()
    return seq


async def history(
    session: AsyncSession,
    conversation: Conversation,
    reader: Reader,
    *,
    before: uuid.UUID | None = None,
    after: uuid.UUID | None = None,
    around: uuid.UUID | None = None,
    limit: int = 50,
    scope: tuple = (),
) -> MessagePage:
    """A page of the main timeline: the newest messages, or the ones before, after or
    around a message."""
    base = select(Message).where(
        Message.conversation_id == conversation.id,
        IN_TIMELINE,
        VISIBLE_IN_HISTORY,
        *_for(reader),
        *scope,
    )
    rows, has_older, has_newer = await _window(
        session,
        base,
        before=await _anchor(session, conversation, before, *scope),
        after=await _anchor(session, conversation, after, *scope),
        around=await _anchor(session, conversation, around, *scope),
        limit=limit,
    )
    return MessagePage(
        items=await serialize(session, rows, reader), has_older=has_older, has_newer=has_newer
    )


async def thread(
    session: AsyncSession,
    access: ConversationAccess,
    message: Message,
    reader: Reader,
    *,
    before: uuid.UUID | None = None,
    after: uuid.UUID | None = None,
    around: uuid.UUID | None = None,
    limit: int = 50,
) -> ThreadOut:
    """The first message of a thread and a page of its replies."""
    root = message
    if message.thread_root_id is not None:
        root = await session.get_one(Message, message.thread_root_id)
    if root.deleted_at is not None and root.reply_count == 0:
        raise _not_found()
    base = select(Message).where(
        Message.thread_root_id == root.id, Message.deleted_at.is_(None), *_for(reader)
    )
    centre = None
    if around is not None:
        visible = [content_visible(reader)] if isinstance(reader, Principal) else []
        centre = await _anchor(
            session,
            access.conversation,
            around,
            Message.thread_root_id == root.id,
            Message.deleted_at.is_(None),
            *_for(reader),
            *visible,
        )
    rows, has_older, has_newer = await _window(
        session,
        base,
        before=await _anchor(session, access.conversation, before),
        after=await _anchor(session, access.conversation, after),
        around=centre,
        limit=limit,
    )
    following = await session.scalar(
        select(ThreadFollower.following).where(
            ThreadFollower.root_id == root.id, ThreadFollower.user_id == access.user_id
        )
    )
    return ThreadOut(
        root=await serialize_one(session, root, reader),
        replies=await serialize(session, rows, reader),
        has_older=has_older,
        has_newer=has_newer,
        following=bool(following),
    )


async def list_my_threads(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    *,
    cursor: uuid.UUID | None,
    limit: int,
    places: dict[uuid.UUID, dict[str, Any]] | None = None,
    lookahead: bool = True,
    mentions: bool = True,
) -> ThreadSummaryPage:
    """The threads the caller follows, wrote or replied in (unless they stopped following
    it), with the latest activity first. Only conversations the caller can read now.
    Without ``mentions``, only those they wrote or replied in, or chose to follow: not those
    they follow because a reply mentioned them.

    ``places`` receives where the conversation of each thread was (workspace, project,
    level, audience, privacy), read with its first message in one statement. Without
    ``lookahead``, no thread past the page is read: a full page always offers a cursor,
    which may lead to an empty one."""
    me = principal.user_id
    extra = 1 if lookahead else 0
    readable = (
        readable_conversations(principal, workspace_id=workspace_id)
        .with_only_columns(Conversation.id)
        .subquery()
    )
    mine = aliased(ThreadFollower)
    wrote = or_(Message.author_id == me, Message.reply_user_ids.contains([me]))
    followed = mine.following.is_(True)
    if not mentions:
        followed = and_(followed, or_(mine.explicit.is_(True), wrote))
    stmt = (
        select(
            Message,
            mine.following,
            Conversation.workspace_id,
            Conversation.project_id,
            Conversation.level_rank,
            Conversation.audience_id,
            Conversation.is_private,
            Conversation.page_id,
        )
        .join(Conversation, Conversation.id == Message.conversation_id)
        .outerjoin(mine, and_(mine.root_id == Message.id, mine.user_id == me))
        .where(
            Message.conversation_id.in_(select(readable.c.id)),
            Message.thread_root_id.is_(None),
            Message.reply_count > 0,
            or_(followed, and_(mine.id.is_(None), wrote)),
        )
        .order_by(Message.last_reply_at.desc(), Message.id.desc())
        .limit(limit + extra)
    )
    if cursor is not None:
        after = (
            await session.execute(
                select(Message.last_reply_at, Message.id).where(
                    Message.id == cursor, Message.conversation_id.in_(select(readable.c.id))
                )
            )
        ).one_or_none()
        if after is None:
            raise _not_found()
        stmt = stmt.where(tuple_(Message.last_reply_at, Message.id) < tuple_(after[0], after[1]))
    rows = (await session.execute(stmt)).all()
    page = rows[:limit]
    if places is not None:
        for row in page:
            places[row[0].conversation_id] = {
                "workspace_id": row.workspace_id,
                "project_id": row.project_id,
                "level_rank": row.level_rank,
                "audience_id": row.audience_id,
                "is_private": row.is_private,
                "page_id": row.page_id,
            }
    root_ids = [row[0].id for row in page]
    last_replies: dict[uuid.UUID, Message] = {}
    unread: dict[uuid.UUID, int] = {}
    if root_ids:
        for reply in await session.scalars(
            select(Message)
            .ext(distinct_on(Message.thread_root_id))
            .where(Message.thread_root_id.in_(root_ids), Message.deleted_at.is_(None))
            .order_by(Message.thread_root_id, Message.seq.desc())
        ):
            last_replies[reply.thread_root_id] = reply
        unread = dict(
            (
                await session.execute(
                    select(Notification.thread_id, func.count())
                    .where(
                        Notification.user_id == me,
                        Notification.thread_id.in_(root_ids),
                        Notification.conversation_id.is_not(None),
                        Notification.read_at.is_(None),
                    )
                    .group_by(Notification.thread_id)
                )
            ).all()
        )
    shown = await serialize(
        session, [row[0] for row in page] + list(last_replies.values()), principal
    )
    outs = {message.id: message for message in shown}
    return ThreadSummaryPage(
        items=[
            ThreadSummaryOut(
                conversation_id=root.conversation_id,
                root=outs[root.id],
                reply_count=root.reply_count,
                last_reply_at=root.last_reply_at,
                last_reply=outs[last_replies[root.id].id] if root.id in last_replies else None,
                following=bool(following),
                unread_count=unread.get(root.id, 0),
            )
            for root, following, *_ in page
        ],
        next_cursor=page[-1][0].id if page and len(rows) >= limit + extra else None,
    )


# --- Events -----------------------------------------------------------------


async def _emit(
    session: AsyncSession,
    conversation: Conversation,
    message: Message,
    action: str,
    *,
    wakes_assistant: bool = False,
) -> None:
    """The domain event of a message: what a domain mirroring messages needs to place
    it (project and level, or the people of a private conversation). Not audited."""
    target = await conversations.conversation_placement(session, conversation)
    await events.emit(
        session,
        action,
        workspace_id=conversation.workspace_id,
        target_type="message",
        target_id=message.id,
        metadata={
            **target.metadata(),
            "seq": message.seq,
            "author_id": message.author_id,
            "thread_root_id": message.thread_root_id,
        },
        payload={"wakes_assistant": wakes_assistant},
        audit=False,
    )


async def _publish(
    session: AsyncSession,
    conversation: Conversation,
    type: str,
    data: dict[str, Any],
    *,
    subject: str | None = None,
    about: Message | None = None,
) -> None:
    """``about``: the message the event is about, which may not be for bots."""
    to = recipients(conversation) if about is None else message_recipients(conversation, about)
    await realtime.publish(session, type, data, to, subject=subject)


def _subject(message: Message) -> str:
    """Names the stored events that carry the text of a message."""
    return f"message:{message.id}"


async def _publish_message(
    session: AsyncSession,
    conversation: Conversation,
    type: str,
    message: Message,
    *,
    reader: Reader = EVERY_READER,
    to: Collection[uuid.UUID] | None = None,
) -> None:
    """``to``: only these people, while they read the conversation (an answer of the
    assistant goes to the readers it was checked for)."""
    data = {"message": await serialize_one(session, message, reader)}
    audience = (
        message_recipients(conversation, message) if to is None else to_readers(conversation, to)
    )
    if message.author_kind is AuthorKind.ASSISTANT or "input_ids" in (message.integration or {}):
        audience = realtime.Recipients(
            "derived_message",
            workspace_id=conversation.workspace_id,
            id=message.id,
            user_ids=audience.user_ids,
        )
    await realtime.publish(
        session,
        type,
        data,
        audience,
        subject=_subject(message),
    )


async def _derived_message_readers(
    session: AsyncSession, target: realtime.Recipients, user_ids: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """Recheck the sources when a stored message event is delivered or replayed."""
    message = await session.get(Message, target.id, populate_existing=True)
    if message is None or message.deleted_at is not None:
        return set()
    conversation = await session.get_one(
        Conversation, message.conversation_id, populate_existing=True
    )
    if target.user_ids:
        user_ids = set(user_ids) & set(target.user_ids)
    found = await readers(session, conversation, user_ids)
    return {
        user_id
        for user_id in found
        if not await withheld(
            session, [message], Principal(user_id=user_id, two_step_verified=True)
        )
    }


realtime.register_recipients("derived_message", _derived_message_readers)


async def publish_updated(
    session: AsyncSession, conversation: Conversation, message: Message
) -> None:
    """Tell the readers that something derived from a message changed (its previews)."""
    await _publish_message(session, conversation, "message.updated", message)


async def publish_update(
    session: AsyncSession, conversation: Conversation, message: Message
) -> None:
    """Tell the readers that what a message shows changed."""
    await _publish_message(session, conversation, "message.updated", message)


async def _publish_thread(session: AsyncSession, conversation: Conversation, root: Message) -> None:
    await _publish(
        session,
        conversation,
        "thread.updated",
        {
            "conversation_id": conversation.id,
            "root_id": root.id,
            "reply_count": root.reply_count,
            "reply_user_ids": root.reply_user_ids,
            "last_reply_at": root.last_reply_at,
        },
        about=root,
    )


# --- Posting ----------------------------------------------------------------


async def find_thread_root(
    session: AsyncSession, conversation: Conversation, message_id: uuid.UUID
) -> Message | None:
    """The first message of the thread a reply to ``message_id`` goes to; None when there is
    no thread to reply in (a deleted message without replies)."""
    root = await session.scalar(
        select(Message).where(Message.id == message_id, Message.conversation_id == conversation.id)
    )
    if root is not None and root.thread_root_id is not None:
        # Replying to a reply continues the same thread.
        root = await session.get(Message, root.thread_root_id)
    if root is None or (root.deleted_at is not None and root.reply_count == 0):
        return None
    return root


async def _thread_root(
    session: AsyncSession, conversation: Conversation, message_id: uuid.UUID
) -> Message:
    """Lock and return the first message of the thread a reply goes to."""
    root = await find_thread_root(session, conversation, message_id)
    if root is not None:
        await session.refresh(root, with_for_update=ROW_LOCK)
    # Read again once locked: a deletion that held the thread may have ended it meanwhile.
    if root is None or (root.deleted_at is not None and root.reply_count == 0):
        raise ApiError(status.HTTP_404_NOT_FOUND, "message.thread_not_found", "Thread not found")
    return root


async def _follow(session: AsyncSession, root_id: uuid.UUID, user_ids: set[uuid.UUID]) -> None:
    """Make these people followers of a thread unless they chose to stop following it."""
    if user_ids:
        await session.execute(
            insert(ThreadFollower)
            .values([{"root_id": root_id, "user_id": user_id} for user_id in user_ids])
            .on_conflict_do_nothing()
        )


async def _attach(
    session: AsyncSession,
    conversation: Conversation,
    message: Message,
    attachment_ids: Sequence[uuid.UUID],
) -> None:
    """Attach files the author uploaded to this conversation and has not posted yet."""
    if not attachment_ids:
        return
    pending = {
        row.attachment_id: row
        for row in await session.scalars(
            select(MessageAttachment)
            .join(Attachment, Attachment.id == MessageAttachment.attachment_id)
            .where(
                MessageAttachment.attachment_id.in_(attachment_ids),
                MessageAttachment.conversation_id == conversation.id,
                MessageAttachment.message_id.is_(None),
                Attachment.created_by_id == message.author_id,
                Attachment.trashed_at.is_(None),
            )
            .with_for_update(of=MessageAttachment)
        )
    }
    if len(pending) != len(set(attachment_ids)):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "message.invalid_attachments",
            "Every attachment must be a file you uploaded to this conversation and have "
            "not posted yet",
        )
    for position, attachment_id in enumerate(dict.fromkeys(attachment_ids)):
        pending[attachment_id].message_id = message.id
        pending[attachment_id].position = position
    await session.flush()
    from syna.messaging import voice

    await voice.request(session, message.id)


@dataclass(frozen=True, slots=True)
class Forwarded:
    """The original of a forwarded message and what of it is quoted (``Message.forwarded``)."""

    message_id: uuid.UUID
    quote: dict[str, Any]


class Attempt(NamedTuple):
    """The ``attempt_id`` a client chose for a message, and what it sent with it."""

    id: uuid.UUID
    digest: str


def attempt_of(payload: MessageCreate, destination: uuid.UUID | str) -> Attempt | None:
    if payload.attempt_id is None:
        return None
    return Attempt(
        payload.attempt_id,
        attempt_digest(
            payload.attempt_id,
            destination,
            payload.body,
            payload.thread_root_id,
            payload.broadcast,
            payload.attachment_ids,
            [button.model_dump(mode="json") for button in payload.buttons],
        ),
    )


async def create_message(
    session: AsyncSession,
    conversation: Conversation,
    author_id: uuid.UUID | None,
    *,
    body: str,
    thread_root_id: uuid.UUID | None = None,
    broadcast: bool = False,
    attachment_ids: Sequence[uuid.UUID] = (),
    author_kind: AuthorKind = AuthorKind.PERSON,
    integration: dict[str, Any] | None = None,
    wakes_assistant: bool = False,
    readers: Collection[uuid.UUID] | None = None,
    call: dict[str, str] | None = None,
    forwarded: Forwarded | None = None,
    poll: dict[str, Any] | None = None,
    buttons: dict[str, Any] | None = None,
    attempt: Attempt | None = None,
) -> Message:
    """Add a message to a conversation on behalf of ``author_id``.

    The caller has checked that the author can read the conversation.
    ``author_kind`` says who wrote it; integrations and the assistant have no
    ``author_id``. A mention of the assistant asks it only with
    ``wakes_assistant`` (``access.may_wake_assistant``). An answer of the
    assistant is posted by a caller who has just checked its sources for the
    current ``readers`` of the conversation, under the lock of the
    conversation: only they receive it over the stream. ``call``: the link of a call
    message (``syna.messaging.calls``), kept as data and never in the text.
    """
    _require_writable(conversation)
    body = body.strip()
    if author_kind is AuthorKind.BOT:
        # A bot mentions people, never everyone: nothing documents a broadcast from one.
        body = without_broadcasts(body)
    if not body and not attachment_ids and forwarded is None:
        raise _empty()
    # Posting locks the conversation: sequences follow the commit order.
    await session.refresh(conversation, with_for_update=ROW_LOCK)
    if author_kind is AuthorKind.PERSON:
        await require_live_direct_participants(session, conversation)
        await blocks.ensure_delivered(session, conversation, author_id)
    root = None
    if thread_root_id is not None:
        root = await _thread_root(session, conversation, thread_root_id)
    body, mentions = await _mentions(session, conversation, body)
    conversation.last_seq += 1
    message = Message(
        conversation_id=conversation.id,
        seq=conversation.last_seq,
        author_id=author_id,
        author_kind=author_kind,
        attempt_id=attempt.id if attempt else None,
        attempt_digest=attempt.digest if attempt else None,
        integration=integration,
        system_event={"event": "call.started", **call} if call else None,
        forwarded_from_id=forwarded.message_id if forwarded else None,
        forwarded=forwarded.quote if forwarded else None,
        poll=poll,
        buttons=buttons,
        body=body,
        mentions=mentions,
        thread_root_id=root.id if root is not None else None,
        broadcast=root is not None and broadcast,
        reply_user_ids=[],
    )
    session.add(message)
    await session.flush()
    if root is None or message.broadcast:
        conversation.last_message_at = message.created_at
    await _attach(session, conversation, message, attachment_ids)
    if root is not None:
        root.reply_count += 1
        root.last_reply_at = message.created_at
        if author_id is not None and author_id not in root.reply_user_ids:
            root.reply_user_ids = [*root.reply_user_ids, author_id]
        followers = {*mentioned_users(message.mentions)}
        if author_id is not None and author_kind is AuthorKind.PERSON:
            followers.add(author_id)
        if root.author_id is not None:
            followers.add(root.author_id)
        await _follow(session, root.id, followers)
    await session.flush()
    notified = await notifications.notify_message(session, conversation, message, root)
    # Before anything is published: the members are sent their unread counts soon.
    await unread.enqueue(session, conversation.id)

    await _emit(session, conversation, message, "message.create", wakes_assistant=wakes_assistant)
    await _publish_message(
        session, conversation, "message.created", message, reader=CHECKED, to=readers
    )
    if root is not None:
        await _publish_thread(session, conversation, root)
    await notifications.publish_notifications(session, notified)
    return message


async def earlier_attempt(
    session: AsyncSession, principal: Principal, attempt: Attempt | None
) -> Message | None:
    """The message the caller already posted with this attempt, if they can still read it;
    409 when they sent something else with it, or elsewhere. Two requests with the same one
    wait for each other until the transaction ends."""
    if attempt is None:
        return None
    key = f"message.attempt:{principal.user_id}:{attempt.id}"
    await session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0))))
    earlier = (
        await session.execute(
            select(Message.id, Message.attempt_digest).where(
                Message.author_id == principal.user_id, Message.attempt_id == attempt.id
            )
        )
    ).one_or_none()
    if earlier is None:
        return None
    if earlier.attempt_digest != attempt.digest:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "message.attempt_reused",
            "This attempt_id already posted another message",
        )
    return (await require_message(session, principal, earlier.id))[0]


async def admit_post(
    session: AsyncSession, access: ConversationAccess, thread_root_id: uuid.UUID | None
) -> None:
    """What refuses a post, checked before anything that cannot be undone is done for it (a
    call creating a meeting at Google): the conversation is writable, the caller under their
    rate of messages (counted here), the participants of a direct conversation still there
    and the thread one of the conversation. Checked under the locks of posting (the
    conversation, then the thread), held until the transaction ends, so that archiving or
    deleting the thread waits for the post; :func:`post_message` with ``admitted`` checks
    them again under the same locks, without counting the message twice."""
    await session.refresh(access.conversation, with_for_update=ROW_LOCK)
    _require_writable(access.conversation)
    _require_may_start(access, thread_root_id)
    throttle.admit(throttle.posts, access.user_id)
    if not access.is_bot:
        await require_live_direct_participants(session, access.conversation)
        await blocks.ensure_delivered(session, access.conversation, access.user_id)
    if thread_root_id is not None:
        await _thread_root(session, access.conversation, thread_root_id)


async def post_message(
    session: AsyncSession,
    access: ConversationAccess,
    *,
    body: str,
    thread_root_id: uuid.UUID | None = None,
    broadcast: bool = False,
    attachment_ids: Sequence[uuid.UUID] = (),
    wakes_assistant: bool = False,
    call: dict[str, str] | None = None,
    posted_in_messages: bool = False,
    admitted: bool = False,
    forwarded: Forwarded | None = None,
    poll: dict[str, Any] | None = None,
    buttons: dict[str, Any] | None = None,
    attempt: Attempt | None = None,
    integration: dict[str, Any] | None = None,
) -> Message:
    """Post as the caller. Posting in a public channel joins it; a bot never joins.

    ``integration``: for a bot, what the message keeps (:func:`of_agent`).

    ``wakes_assistant``: the caller is a person at a browser session
    (``access.may_wake_assistant``). ``admitted``: :func:`admit_post` already counted it.
    """
    _require_writable(access.conversation)
    _require_may_start(access, thread_root_id, broadcast=broadcast)
    if not admitted:
        throttle.admit(throttle.posts, access.user_id)
    if access.is_bot:
        return await create_message(
            session,
            access.conversation,
            access.user_id,
            body=body,
            thread_root_id=thread_root_id,
            broadcast=broadcast,
            attachment_ids=attachment_ids,
            author_kind=AuthorKind.BOT,
            buttons=buttons,
            integration=integration,
            attempt=attempt,
        )
    joining = access.member is None
    # Announced after the message is written: nothing is published before the last write.
    access = await conversations.ensure_member(session, access, announce=False)
    message = await create_message(
        session,
        access.conversation,
        access.user_id,
        body=body,
        thread_root_id=thread_root_id,
        broadcast=broadcast,
        attachment_ids=attachment_ids,
        wakes_assistant=wakes_assistant,
        call=call,
        forwarded=forwarded,
        poll=poll,
        integration={"posted_in_messages": True} if posted_in_messages else None,
        attempt=attempt,
    )
    if joining and access.member is not None:
        await conversations.publish_member_added(session, access.conversation, access.member)
    return message


# --- Editing and deleting ---------------------------------------------------


async def edit_message(
    session: AsyncSession, access: ConversationAccess, message: Message, body: str
) -> None:
    """Replace the text of the caller's own message, keeping the previous one as history."""
    conversation = access.conversation
    await require_live_direct_participants(session, conversation)
    await blocks.ensure_delivered(session, conversation, access.user_id)
    await _lock(session, message)
    _require_live(message)
    _require_writable(conversation)
    if message.author_id != access.user_id:
        raise ApiError(
            status.HTTP_403_FORBIDDEN, "message.not_author", "Only its author can edit a message"
        )
    if message.system_event is not None:
        raise ApiError(
            status.HTTP_409_CONFLICT, "message.not_editable", "A call message can't be edited"
        )
    if message.poll is not None:
        # Who voted answered the question as it was.
        raise ApiError(status.HTTP_409_CONFLICT, "poll.not_editable", "A poll can't be edited")
    body = body.strip()
    if message.author_kind is AuthorKind.BOT:
        body = without_broadcasts(body)
    if body == message.body:
        return
    body, mentions = await _mentions(session, conversation, body)
    if body == message.body:
        return
    if not body:
        has_files = await session.scalar(
            select(MessageAttachment.id).where(MessageAttachment.message_id == message.id).limit(1)
        )
        if has_files is None:
            raise _empty()
    session.add(
        MessageRevision(
            message_id=message.id,
            body=message.body,
            written_at=message.edited_at or message.created_at,
        )
    )
    already_mentioned = await notifications.mentioned_people(session, conversation, message)
    message.body = body
    message.mentions = mentions
    message.edited_at = datetime.now(UTC)
    # Previews of links the text no longer has go with the earlier text; new links get
    # theirs after the edit (``syna.messaging.previews``).
    from syna.messaging.previews import external_links

    kept = set(external_links(body))
    message.link_previews = [entry for entry in message.link_previews if entry["url"] in kept]
    await session.flush()
    notified = await notifications.notify_mentions(
        session,
        conversation,
        message,
        await notifications.mentioned_people(session, conversation, message) - already_mentioned,
    )

    await _emit(session, conversation, message, "message.update")
    # The earlier text is not replayed to a client that resumes: it gets the message as
    # it is now, also when it never received it.
    await realtime.forget(session, _subject(message))
    await _publish_message(session, conversation, "message.updated", message)
    await notifications.publish_notifications(session, notified)


async def list_revisions(
    session: AsyncSession, message: Message, reader: Principal
) -> list[RevisionOut]:
    """The previous texts of a message, oldest first."""
    _require_live(message)
    rows = list(
        await session.scalars(
            select(MessageRevision)
            .where(MessageRevision.message_id == message.id)
            .order_by(MessageRevision.created_at, MessageRevision.id)
        )
    )
    hidden = await unreadable_pages(session, reader, (row.body for row in rows))
    return [
        RevisionOut(body=without_pages(row.body, hidden), written_at=row.written_at) for row in rows
    ]


async def delete_message(
    session: AsyncSession, access: ConversationAccess, message: Message
) -> None:
    """Delete a message: its author, or a manager of the channel.

    The content goes (text, history, reactions, files); the row stays, shown as
    a placeholder only while a thread hangs from it.
    """
    conversation = access.conversation
    await require_live_direct_participants(session, conversation)
    await _lock(session, message)
    _require_live(message)
    if message.author_id != access.user_id and not access.can_manage:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "message.delete_not_allowed",
            "Only its author or a channel manager can delete a message",
        )
    await hold.ensure_not_held(session, conversation.workspace_id)
    await remove_content(session, conversation, message)


async def forget_quotes(session: AsyncSession, message_ids: Collection[uuid.UUID]) -> None:
    """The quotes of these messages in other conversations lose their text, there and in the
    events and deliveries kept of them."""
    quoting = await session.scalars(
        update(Message)
        .where(Message.forwarded_from_id.in_(message_ids))
        .values(forwarded=Message.forwarded.op("||")(literal({"body": None}, JSONB)))
        .returning(Message.id)
        .execution_options(synchronize_session=False)
    )
    ids = [id for id in quoting if id not in message_ids]
    if not ids:
        return
    await realtime.forget(session, *(f"message:{id}" for id in ids))
    quotes = await session.scalars(
        select(Message)
        .where(Message.id.in_(ids), Message.deleted_at.is_(None))
        .execution_options(populate_existing=True)
    )
    for quote in quotes.all():
        conversation = await session.get_one(Conversation, quote.conversation_id)
        await publish_update(session, conversation, quote)


async def remove_content(
    session: AsyncSession, conversation: Conversation, message: Message
) -> None:
    """Remove the locked message and its history from every delivery surface."""
    root = None
    if message.thread_root_id is not None:
        root = await session.get_one(Message, message.thread_root_id, with_for_update=ROW_LOCK)
    message.deleted_at = datetime.now(UTC)
    message.body = ""
    message.mentions = []
    message.link_previews = []
    message.forwarded = None
    message.forwarded_from_id = None
    message.poll = None
    message.buttons = None
    if message.author_kind is not AuthorKind.SYSTEM:
        # The link of a call goes with the text.
        message.system_event = None
    if message.integration and "reactions" in message.integration:
        message.integration = {k: v for k, v in message.integration.items() if k != "reactions"}
    message.pinned_at = None
    message.pinned_by_id = None
    await session.flush()
    for table in (
        MessageRevision,
        MessageReaction,
        MessageVote,
        Notification,
        SavedMessage,
        MessageReminder,
    ):
        await session.execute(delete(table).where(table.message_id == message.id))
    await notifications.forget_reminder(session, conversation.id, message.id)
    await forget_quotes(session, [message.id])
    # The files are hidden at once and deleted by the blob store, blob first.
    files = await session.scalars(
        select(MessageAttachment.attachment_id).where(MessageAttachment.message_id == message.id)
    )
    await storage.purge_attachments(session, list(files))
    if root is not None:
        replies = (
            await session.execute(
                select(Message.author_id, Message.created_at)
                .where(Message.thread_root_id == root.id, Message.deleted_at.is_(None))
                .order_by(Message.seq)
            )
        ).all()
        root.reply_count = len(replies)
        root.reply_user_ids = list(dict.fromkeys(row[0] for row in replies if row[0] is not None))
        root.last_reply_at = replies[-1][1] if replies else None
        await session.flush()

    await _emit(session, conversation, message, "message.delete")
    # Its text is not replayed to a client that resumes either.
    await realtime.forget(session, _subject(message))
    await _publish(
        session,
        conversation,
        "message.deleted",
        {
            "conversation_id": conversation.id,
            "message_id": message.id,
            "seq": message.seq,
            "thread_root_id": message.thread_root_id,
        },
        about=message,
    )
    if root is not None:
        await _publish_thread(session, conversation, root)


# --- Reactions --------------------------------------------------------------


async def set_reaction(
    session: AsyncSession,
    access: ConversationAccess,
    message: Message,
    emoji: str,
    *,
    present: bool,
) -> None:
    """Add or remove the caller's reaction. Doing it twice changes nothing."""
    conversation = access.conversation
    await require_live_direct_participants(session, conversation)
    _require_live(message)
    _require_writable(conversation)
    mine = (MessageReaction.message_id == message.id, MessageReaction.user_id == access.user_id)
    custom_emoji_id = None
    if present:
        await blocks.ensure_delivered(session, conversation, access.user_id)
        from syna.messaging import emoji as custom_emoji

        # A ``:name:`` must be a custom emoji of the workspace.
        custom_emoji_id = await custom_emoji.reaction_emoji(
            session, conversation.workspace_id, emoji
        )
        used = set(
            await session.scalars(
                select(MessageReaction.emoji)
                .where(MessageReaction.message_id == message.id)
                .distinct()
            )
        )
        if emoji not in used and len(used) >= MAX_REACTIONS:
            raise ApiError(
                status.HTTP_409_CONFLICT,
                "message.too_many_reactions",
                "This message has too many different reactions",
                params={"max": MAX_REACTIONS},
            )
        changed = await session.scalar(
            insert(MessageReaction)
            .values(
                message_id=message.id,
                user_id=access.user_id,
                emoji=emoji,
                custom_emoji_id=custom_emoji_id,
            )
            .on_conflict_do_nothing()
            .returning(MessageReaction.id)
        )
    else:
        changed = await session.scalar(
            delete(MessageReaction)
            .where(*mine, MessageReaction.emoji == emoji)
            .returning(MessageReaction.id)
        )
    if changed is not None:
        await _publish(
            session,
            conversation,
            "reaction.added" if present else "reaction.removed",
            {
                "conversation_id": conversation.id,
                "message_id": message.id,
                "emoji": emoji,
                "custom_emoji_id": custom_emoji_id,
                "user_id": access.user_id,
            },
            about=message,
        )


# --- Polls ------------------------------------------------------------------


async def post_poll(
    session: AsyncSession,
    access: ConversationAccess,
    *,
    question: str,
    options: Sequence[str],
    multiple: bool = False,
    thread_root_id: uuid.UUID | None = None,
) -> Message:
    return await post_message(
        session,
        access,
        body=question,
        thread_root_id=thread_root_id,
        poll={"options": list(options), "multiple": multiple, "closed_at": None},
    )


async def lock_for_answer(
    session: AsyncSession, access: ConversationAccess, message: Message
) -> None:
    """Lock a message somebody answers in place, in a poll or with a button: still there, in
    a conversation that can be written in."""
    await require_live_direct_participants(session, access.conversation)
    await _lock(session, message)
    _require_live(message)
    _require_writable(access.conversation)


async def _open_poll(
    session: AsyncSession, access: ConversationAccess, message: Message
) -> dict[str, Any]:
    """The poll of a message, under its lock: votes and closing follow one another."""
    await lock_for_answer(session, access, message)
    if message.poll is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "poll.not_found", "This message is not a poll")
    if message.poll["closed_at"] is not None:
        raise ApiError(status.HTTP_409_CONFLICT, "poll.closed", "This poll is closed")
    return message.poll


async def vote(
    session: AsyncSession, access: ConversationAccess, message: Message, options: Collection[int]
) -> None:
    """Replace what the caller chose in a poll. No option takes the vote back."""
    poll = await _open_poll(session, access, message)
    chosen = set(options)
    if not chosen <= set(range(len(poll["options"]))) or (len(chosen) > 1 and not poll["multiple"]):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "poll.invalid_choice",
            "Choose among the options of the poll, only one unless it allows several",
        )
    mine = (MessageVote.message_id == message.id, MessageVote.user_id == access.user_id)
    before = set(await session.scalars(select(MessageVote.option).where(*mine)))
    if chosen == before:
        return
    if gone := before - chosen:
        await session.execute(delete(MessageVote).where(*mine, MessageVote.option.in_(gone)))
    session.add_all(
        MessageVote(message_id=message.id, user_id=access.user_id, option=option)
        for option in sorted(chosen - before)
    )
    await session.flush()
    await publish_update(session, access.conversation, message)


async def close_poll(session: AsyncSession, access: ConversationAccess, message: Message) -> None:
    """No more votes: its author, or a manager of the channel."""
    poll = await _open_poll(session, access, message)
    if message.author_id != access.user_id and not access.can_manage:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "poll.close_not_allowed",
            "Only its author or a channel manager can close a poll",
        )
    message.poll = {**poll, "closed_at": datetime.now(UTC).isoformat()}
    await session.flush()
    await publish_update(session, access.conversation, message)


# --- Pins -------------------------------------------------------------------


async def set_pinned(
    session: AsyncSession, access: ConversationAccess, message: Message, pinned: bool
) -> None:
    conversation = access.conversation
    await require_live_direct_participants(session, conversation)
    await _lock(session, message)
    _require_live(message)
    _require_writable(conversation)
    if (message.pinned_at is not None) == pinned:
        return
    if pinned:
        count = await session.scalar(
            select(func.count())
            .select_from(Message)
            .where(Message.conversation_id == conversation.id, Message.pinned_at.is_not(None))
        )
        if (count or 0) >= MAX_PINS:
            raise ApiError(
                status.HTTP_409_CONFLICT,
                "conversation.too_many_pins",
                "This conversation has too many pinned messages",
                params={"max": MAX_PINS},
            )
    message.pinned_at = datetime.now(UTC) if pinned else None
    message.pinned_by_id = access.user_id if pinned else None
    await session.flush()
    await _publish_message(session, conversation, "message.updated", message)


async def list_pins(
    session: AsyncSession, conversation: Conversation, reader: Reader
) -> list[MessageOut]:
    """The pinned messages of a conversation, the most recently pinned first."""
    rows = await session.scalars(
        select(Message)
        .where(
            Message.conversation_id == conversation.id,
            Message.pinned_at.is_not(None),
            *_for(reader),
        )
        .order_by(Message.pinned_at.desc())
    )
    return await serialize(session, list(rows), reader)


# --- Saved messages and followed threads ------------------------------------


async def set_saved(
    session: AsyncSession, access: ConversationAccess, message: Message, saved: bool
) -> None:
    """Save a message for later, or forget it. Only the caller ever sees their saved list."""
    _require_live(message)
    if saved:
        # Held until the end: a message that expires meanwhile waits, and is then kept.
        there = await session.scalar(
            select(Message.id)
            .where(Message.id == message.id, Message.deleted_at.is_(None))
            .with_for_update(read=True, key_share=True)
        )
        if there is None:
            raise _not_found()
        await session.execute(
            insert(SavedMessage)
            .values(user_id=access.user_id, message_id=message.id)
            .on_conflict_do_nothing()
        )
    else:
        await session.execute(
            delete(SavedMessage).where(
                SavedMessage.user_id == access.user_id, SavedMessage.message_id == message.id
            )
        )


async def list_saved(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    *,
    limit: int,
    offset: int,
) -> list[SavedMessageOut]:
    """The caller's saved messages they can still read, the most recently saved first."""
    readable = (
        readable_conversations(principal, workspace_id=workspace_id)
        .with_only_columns(Conversation.id)
        .subquery()
    )
    rows = (
        await session.execute(
            select(Message, SavedMessage.created_at)
            .join(SavedMessage, SavedMessage.message_id == Message.id)
            .where(
                SavedMessage.user_id == principal.user_id,
                Message.conversation_id.in_(select(readable.c.id)),
                Message.deleted_at.is_(None),
            )
            .order_by(SavedMessage.created_at.desc(), SavedMessage.id)
            .limit(limit)
            .offset(offset)
        )
    ).all()
    outs = await serialize(session, [row[0] for row in rows], principal)
    return [
        SavedMessageOut(message=out, saved_at=row[1]) for out, row in zip(outs, rows, strict=True)
    ]


async def set_following(
    session: AsyncSession, access: ConversationAccess, message: Message, following: bool
) -> None:
    """Follow the thread of a message (be notified of its replies), or stop."""
    root_id = message.thread_root_id or message.id
    await session.execute(
        insert(ThreadFollower)
        .values(root_id=root_id, user_id=access.user_id, following=following, explicit=following)
        .on_conflict_do_update(
            index_elements=[ThreadFollower.root_id, ThreadFollower.user_id],
            set_={"following": following, "explicit": following},
        )
    )


# --- Attachments ------------------------------------------------------------


async def upload_attachment(
    session: AsyncSession,
    principal: Principal,
    conversation_id: uuid.UUID,
    upload: storage.Readable,
    *,
    file_name: str | None,
    content_type: str | None,
) -> Attachment:
    """Store a file for a message the caller is about to post in the conversation.

    The file belongs to the conversation, not to a project: it is read only
    through :func:`get_attachment`, by whoever can read the conversation at
    that moment.
    """
    # Serialize with a project transfer before resolving the channel's workspace and access.
    await session.execute(
        select(Conversation.id)
        .where(Conversation.id == conversation_id)
        .with_for_update(read=True, key_share=True)
    )
    access = await require_access(session, principal, conversation_id)
    conversation = access.conversation
    await require_live_direct_participants(session, conversation)
    _require_writable(conversation)
    attachment = await storage.create_owned_attachment(
        session,
        upload,
        workspace_id=conversation.workspace_id,
        user_id=access.user_id,
        file_name=file_name,
        content_type=content_type,
    )
    session.add(MessageAttachment(conversation_id=conversation.id, attachment_id=attachment.id))
    await session.flush()
    return attachment


async def list_files(
    session: AsyncSession,
    conversation: Conversation,
    principal: Principal,
    *,
    limit: int = 50,
    offset: int = 0,
) -> ConversationFilePage:
    """The files posted in a conversation, in its timeline and in its threads, newest first."""
    rows = (
        await session.execute(
            select(Message, Attachment, MessageAttachment)
            .join(MessageAttachment, MessageAttachment.message_id == Message.id)
            .join(Attachment, Attachment.id == MessageAttachment.attachment_id)
            .where(
                Message.conversation_id == conversation.id,
                Message.deleted_at.is_(None),
                Attachment.trashed_at.is_(None),
                content_visible(principal),
                *_for(principal),
            )
            .order_by(Message.seq.desc(), MessageAttachment.position)
            .limit(limit + 1)
            .offset(offset)
        )
    ).all()
    return ConversationFilePage(
        items=[
            ConversationFileOut(
                file=MessageAttachmentOut(
                    id=attachment.id,
                    file_name=attachment.file_name,
                    content_type=attachment.content_type,
                    size_bytes=attachment.size_bytes,
                    transcript=posted.transcript,
                    transcript_state=posted.transcript_state,
                ),
                message_id=message.id,
                thread_root_id=message.thread_root_id,
                author_id=message.author_id,
                created_at=message.created_at,
            )
            for message, attachment, posted in rows[:limit]
        ],
        has_more=len(rows) > limit,
    )


def attachment_visible(user_id: uuid.UUID) -> ColumnElement[bool]:
    """A conversation member can read posted files and their own uploads."""
    return or_(MessageAttachment.message_id.is_not(None), Attachment.created_by_id == user_id)


async def get_attachment(
    session: AsyncSession, access: ConversationAccess, attachment_id: uuid.UUID
) -> Attachment:
    """A file of a conversation the caller can read. Until it is posted, only for its uploader."""
    attachment = await session.scalar(
        select(Attachment)
        .join(MessageAttachment, MessageAttachment.attachment_id == Attachment.id)
        .where(
            Attachment.id == attachment_id,
            Attachment.trashed_at.is_(None),
            MessageAttachment.conversation_id == access.conversation.id,
            attachment_visible(access.user_id),
        )
    )
    if attachment is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "attachment.not_found", "Attachment not found")
    return attachment
