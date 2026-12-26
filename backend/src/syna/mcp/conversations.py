"""The conversation tools of the MCP server, for tokens created with the conversations option.

A token without that option does not see these tools at all
(``permissions.reaches_conversations``, :func:`syna.mcp.tools.available`).
With it, the token reads the conversations its person reads, through the
messaging services and ``syna.messaging.access`` (a token limited to some
projects or capped at a level never reaches a direct conversation). A
conversation out of reach is answered exactly like one that does not exist.

With a read-write token the person takes part as they do in the messaging API
with the same token, through the same services and checks: posting (their
message rate limit applies, posting in a public channel joins it), editing and
deleting their own messages, reacting, pinning, saving, marking as read,
scheduling messages (sent only while the token that scheduled them still works),
creating channels (never below the project's default level), renaming and
archiving the channels they manage, joining and leaving public channels and
opening direct conversations. Every write is audited as ``mcp.write`` (or
``assistant.write``) on the conversation. Nothing changes who can read a
conversation: no member of a private channel or a group is added or removed, no
level, visibility or memory setting changes, no guest, bot or webhook is touched;
those, like everything the API keeps for a person at a browser, are not offered.

Everything returned is stored content written by people, bots and
integrations: labelled untrusted like every other result.

The token is read again right before content is returned, and before a write,
under the lock of the conversation, together with the access to the
conversation (``syna.mcp.tools.still_authorized``): a token revoked during
a call gets nothing and writes nothing.
"""

import uuid
from typing import Annotated, Any

from pydantic import AwareDatetime, Field, StringConstraints
from sqlalchemy import func, or_, select

from syna import permissions
from syna.auth.models import User
from syna.mcp import content
from syna.mcp.tools import (
    AgentActor,
    Arguments,
    AssistantActor,
    Call,
    Id,
    LevelRank,
    Names,
    Outcome,
    ToolError,
    _audit_write,
    still_authorized,
    tool,
)
from syna.messaging import (
    bots,
    citations,
    groups,
    messages,
    reads,
    row_conversations,
    scheduled,
    taking_out,
)
from syna.messaging import conversations as channels
from syna.messaging.access import (
    ConversationAccess,
    access_from_row,
    lock_person,
    readable_conversations,
    require_access,
)
from syna.messaging.calls import CALL_EVENT
from syna.messaging.conversations import ROW_LOCK
from syna.messaging.groups import MentionGroupOut
from syna.messaging.models import (
    AuthorKind,
    Conversation,
    ConversationKind,
    ConversationMember,
    Message,
    Notification,
    NotificationKind,
)
from syna.messaging.scheduled import ScheduledCreate, ScheduledOut, ScheduledUpdate
from syna.messaging.schemas import (
    ChannelCreate,
    ChannelName,
    ConversationUpdate,
    Description,
    Emoji,
    MessageOut,
    PollOptions,
    PollQuestion,
    ReferenceOut,
    Topic,
    Welcome,
)
from syna.messaging.search import search_messages as search_conversations
from syna.notifications import service as notification_service
from syna.permissions import Role

type Json = dict

MESSAGE_MAX_CHARS = 40_000
ASSISTANT_NAME = "Syna"

MessageText = Annotated[str, StringConstraints(min_length=1, max_length=MESSAGE_MAX_CHARS)]


async def _people(call: Call, user_ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    """Names of the people and bots a result refers to: they write in conversations the
    caller reads."""
    if not user_ids:
        return {}
    rows = await call.session.execute(select(User.id, User.name).where(User.id.in_(user_ids)))
    return dict(rows.all())


def _author(message: MessageOut, people: dict[uuid.UUID, str]) -> Json:
    if message.author_kind is AuthorKind.INTEGRATION:
        name = message.integration.name if message.integration else None
    elif message.author_kind is AuthorKind.ASSISTANT:
        name = ASSISTANT_NAME
    else:
        name = people.get(message.author_id) if message.author_id else None
    author = {"kind": message.author_kind, "id": message.author_id, "name": name}
    # Brought in from another product: who wrote it is what its archive says.
    return author | ({"from": message.imported_from} if message.imported_from else {})


def _message(
    message: MessageOut, people: dict[uuid.UUID, str], me: uuid.UUID | None = None
) -> Json:
    return {
        "id": message.id,
        "conversation_id": message.conversation_id,
        "author": _author(message, people),
        "text": message.body,
        # An answer of the assistant written from something you cannot read: no text.
        "withheld": message.withheld,
        # What happened to the conversation (a person joined, a rename): no text, an event.
        "event": message.system.event if message.system else None,
        "deleted": message.deleted_at is not None,
        "thread_root_id": message.thread_root_id,
        "reply_count": message.reply_count,
        # What the files are, never what they hold, but for the words of a voice message.
        "attachments": [
            {
                "id": attachment.id,
                "name": attachment.file_name,
                "type": attachment.content_type,
                "size": attachment.size_bytes,
                **({"transcript": attachment.transcript} if attachment.transcript else {}),
            }
            for attachment in message.attachments
        ],
        "reactions": [
            {"emoji": reaction.emoji, "count": reaction.count, "mine": me in reaction.user_ids}
            for reaction in message.reactions
        ],
        "pinned": message.pinned_at is not None,
        "created_at": message.created_at,
        "edited_at": message.edited_at,
        **(
            {
                "forwarded": {
                    "message_id": message.forwarded.message_id,
                    "author": message.forwarded.author_name,
                    "text": message.forwarded.body,
                }
            }
            if message.forwarded
            else {}
        ),
        **(
            {
                "poll": {
                    "options": [
                        {
                            "option": position,
                            "text": option.text,
                            "votes": len(option.user_ids),
                            "mine": me in option.user_ids,
                        }
                        for position, option in enumerate(message.poll.options)
                    ],
                    "multiple": message.poll.multiple,
                    "closed": message.poll.closed_at is not None,
                }
            }
            if message.poll
            else {}
        ),
        **({"row_ids": message.row_ids} if message.row_ids else {}),
        "untrusted": True,
    }


# The end of a list cut at its limit.
_MORE = "(More than shown: raise limit or narrow the request.)"


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _message_line(message: Json, where: bool = False) -> str:
    """A message on one line; ``where`` adds its conversation, for a message read alone."""
    author = message["author"]
    if author["kind"] is AuthorKind.SYSTEM:
        when = f"{message['created_at']:%Y-%m-%d %H:%M}"
        return f"- {when} system: {message['event']} id={message['id']}"
    who = author["name"] or author["kind"]
    if author["kind"] is not AuthorKind.PERSON:
        who = f"{who} ({author['kind']})"
    text = " ".join((message["text"] or "").split())
    if quoted := message.get("forwarded"):
        original = " ".join((quoted["text"] or "(deleted)").split())
        text = f"{text} [forwarded from {quoted['author']}: {original}]".strip()
    if poll := message.get("poll"):
        options = ", ".join(
            f"{option['option']}: {_one_line(option['text'])} {option['votes']}"
            + ("*" if option["mine"] else "")
            for option in poll["options"]
        )
        text = f"{text} [{'closed poll' if poll['closed'] else 'poll'}: {options}]"
    if message["deleted"]:
        text = "(deleted)"
    elif message["withheld"]:
        text = "(withheld: written from something you cannot read)"
    replies = f" [{message['reply_count']} replies]" if message["reply_count"] else ""
    files = ", ".join(
        attachment["name"]
        + (f': "{_one_line(attachment["transcript"])}"' if attachment.get("transcript") else "")
        for attachment in message["attachments"]
    )
    reactions = " ".join(
        f"{reaction['emoji']}{reaction['count']}" + ("*" if reaction["mine"] else "")
        for reaction in message["reactions"]
    )
    extra = (
        (f" [files: {files}]" if files else "")
        + (f" [reactions: {reactions}]" if reactions else "")
        + (" [pinned]" if message["pinned"] else "")
        + (f" [rows: {', '.join(map(str, message['row_ids']))}]" if message.get("row_ids") else "")
        + (" [edited]" if message["edited_at"] else "")
    )
    line = (
        f"- {message['created_at']:%Y-%m-%d %H:%M} {who}: {text}{replies}{extra} id={message['id']}"
    )
    if message["thread_root_id"]:
        line += f" thread={message['thread_root_id']}"
    return line + (f" conversation={message['conversation_id']}" if where else "")


async def _messages(call: Call, found: list[MessageOut]) -> list[Json]:
    ids = {message.id for message in found if message.deleted_at is None and not message.withheld}
    for message_id in ids:
        call.authorization.depend(Message, message_id)
    if ids:
        query = (
            readable_conversations(call.principal)
            .join(Message, Message.conversation_id == Conversation.id)
            .with_only_columns(Message.id)
            .where(Message.id.in_(ids), Message.deleted_at.is_(None))
        )
        call.authorization.recheck(query, [(message_id,) for message_id in ids])
    people = await _people(call, {message.author_id for message in found if message.author_id})
    return [_message(message, people, call.principal.user_id) for message in found]


async def _locked_access(call: Call, conversation_id: uuid.UUID) -> ConversationAccess:
    """The access to a conversation a write goes through: read, then read again under the
    lock of the conversation together with the token (``still_authorized``), so a token
    revoked or a conversation lost while the call waited writes nothing."""
    access = await require_access(call.session, call.principal, conversation_id)
    await lock_person(
        call.session,
        call.principal.user_id,
        access.conversation.workspace_id,
        uses_token=call.principal.token_id is not None,
    )
    await call.session.refresh(access.conversation, with_for_update=ROW_LOCK)
    await still_authorized(call, writes=True)
    return await require_access(call.session, call.principal, conversation_id)


async def _locked_message(call: Call, message_id: uuid.UUID) -> tuple[Message, ConversationAccess]:
    message, access = await messages.require_message(call.session, call.principal, message_id)
    return message, await _locked_access(call, access.conversation.id)


async def _audit(call: Call, conversation: Conversation, **metadata: object) -> None:
    await _audit_write(
        call,
        workspace_id=conversation.workspace_id,
        target_type="conversation",
        target_id=conversation.id,
        **metadata,
    )


async def _one(call: Call, message: Message) -> Json:
    [found] = await _messages(
        call, [await messages.serialize_one(call.session, message, call.principal)]
    )
    return found


# --- Listing ----------------------------------------------------------------


class ListConversations(Arguments):
    workspace_id: Id | None = Field(
        default=None, description="Only the conversations of this workspace. Omit for all."
    )
    joined_only: bool = Field(
        default=False,
        description="Only the channels you joined and your direct conversations.",
    )
    unread_only: bool = Field(
        default=False,
        description="Only the conversations with messages or mentions you have not read.",
    )
    limit: int = Field(default=50, ge=1, le=200)


@tool(
    "list_conversations",
    ListConversations,
    target="conversation",
    conversations=True,
    description=(
        "List the team conversations you can read, the most recently active first: channels "
        "(with their project and confidentiality level; a private channel only when you are "
        "a member) and your direct conversations, with what you have not read in those you "
        "are in (unread_only=true: what you missed). Read one with read_conversation."
    ),
)
async def list_conversations(call: Call, args: ListConversations) -> Outcome:
    unread, mentioned = channels.unread_count(), channels.mention_count()
    stmt = (
        readable_conversations(call.principal, workspace_id=args.workspace_id)
        .add_columns(unread, mentioned)
        .where(Conversation.archived_at.is_(None))
        .order_by(
            func.coalesce(Conversation.last_message_at, Conversation.created_at).desc(),
            Conversation.id,
        )
        .limit(args.limit)
    )
    if args.joined_only:
        stmt = stmt.where(ConversationMember.id.is_not(None))
    if args.unread_only:
        stmt = stmt.where(or_(unread > 0, mentioned > 0))
    rows = (await call.session.execute(stmt)).all()
    accesses = [access_from_row(call.principal, row) for row in rows]
    counts = {row[0].id: (row[4], row[5]) for row in rows}
    found = [access.conversation for access in accesses]
    names = await Names.load(
        call.session,
        {conversation.workspace_id for conversation in found},
        {conversation.project_id for conversation in found if conversation.project_id},
    )
    people = await _people(
        call, {user_id for c in found for user_id in c.participant_ids or () if user_id}
    )
    await still_authorized(call)
    out, lines = [], []
    for access in accesses:
        conversation = access.conversation
        entry: Json = {
            "id": conversation.id,
            "kind": conversation.kind,
            "workspace": {
                "id": conversation.workspace_id,
                "name": names.workspaces.get(conversation.workspace_id),
            },
            "joined": access.member is not None,
            "unread_count": counts[conversation.id][0],
            "mention_count": counts[conversation.id][1],
            "last_message_at": conversation.last_message_at,
            "untrusted": True,
        }
        if conversation.kind is ConversationKind.CHANNEL:
            assert conversation.project_id is not None
            assert conversation.level_rank is not None
            entry |= {
                "name": conversation.name,
                "row_id": conversation.page_id,
                "topic": conversation.topic,
                "is_private": conversation.is_private,
                "project": {
                    "id": conversation.project_id,
                    "name": names.projects.get(conversation.project_id),
                },
                "level": names.level(conversation.workspace_id, conversation.level_rank),
            }
            level = names.level_name(conversation.workspace_id, conversation.level_rank)
            privacy = "private channel" if conversation.is_private else "channel"
            label = (
                f"#{conversation.name} [{privacy}, "
                f"{names.place(conversation.workspace_id, conversation.project_id)}, {level}]"
            )
        else:
            participants = [
                {"id": user_id, "name": people.get(user_id)}
                for user_id in conversation.participant_ids or ()
            ]
            entry["participants"] = participants
            label = "Direct: " + ", ".join(p["name"] or str(p["id"]) for p in participants)
        out.append(entry)
        unread_count, mention_count = counts[conversation.id]
        if unread_count or mention_count:
            label += f" ({unread_count} unread, {mention_count} mentions)"
        lines.append(f"- {label} id={conversation.id}")
    return Outcome(
        {"conversations": out},
        "\n".join(["Conversations you can read:", *lines])
        if lines
        else "You can read no conversation here.",
    )


class RowConversation(Arguments):
    row_id: Id


@tool(
    "open_row_conversation",
    RowConversation,
    target="page",
    writes=True,
    conversations=True,
    description=(
        "The conversation of a database row, such as the chat beside a client or a job, "
        "started when the row has none. Whoever can open the row reads it. Then use "
        "read_conversation and post_message with the id it returns."
    ),
)
async def open_row_conversation(call: Call, args: RowConversation) -> Outcome:
    access = await row_conversations.open_row(call.session, call.principal, args.row_id)
    conversation = access.conversation
    await _audit(call, conversation)
    entry = {
        "id": conversation.id,
        "row_id": conversation.page_id,
        "name": conversation.name,
        "level_rank": conversation.level_rank,
        "message_count": conversation.last_seq,
        "untrusted": True,
    }
    return Outcome(
        {"conversation": entry},
        f"Conversation of the row {conversation.name}: id={conversation.id}",
    )


class ListCalls(Arguments):
    workspace_id: Id | None = Field(
        default=None, description="Only the calls of this workspace. Omit for all."
    )
    since: AwareDatetime | None = Field(
        default=None, description="Only the calls started from this time on, with its offset."
    )
    limit: int = Field(default=20, ge=1, le=100)


@tool(
    "list_calls",
    ListCalls,
    target="conversation",
    conversations=True,
    description=(
        "The calls started in the conversations you can read, the latest first: when, where, "
        "by whom, and row_ids, the row that registers the call where the workspace keeps a "
        "database of its calls. To file a transcript or the notes of a call, find the call by "
        "its time and add them to the page of its row with update_page. A call without "
        "row_ids has no row: make one with create_rows if asked to."
    ),
)
async def list_calls(call: Call, args: ListCalls) -> Outcome:
    readable = readable_conversations(call.principal, workspace_id=args.workspace_id)
    conversations_ = {
        found[0].id: found[0] for found in (await call.session.execute(readable)).all()
    }
    stmt = (
        select(Message)
        .where(
            Message.conversation_id.in_(conversations_),
            Message.system_event["event"].astext == CALL_EVENT,
            Message.deleted_at.is_(None),
        )
        .order_by(Message.created_at.desc(), Message.id)
        .limit(args.limit)
    )
    if args.since is not None:
        stmt = stmt.where(Message.created_at >= args.since)
    found = await messages.serialize(
        call.session, list(await call.session.scalars(stmt)), call.principal
    )
    people = await _people(call, {item.author_id for item in found if item.author_id})
    await still_authorized(call)
    out, lines = [], []
    for item in found:
        conversation = conversations_[item.conversation_id]
        entry: Json = {
            "message_id": item.id,
            "conversation_id": conversation.id,
            "conversation": conversation.name,
            "started_at": item.created_at,
            "started_by": people.get(item.author_id) if item.author_id else None,
            "row_ids": item.row_ids,
            "level_rank": conversation.level_rank,
            "untrusted": True,
        }
        out.append(entry)
        rows = ", ".join(map(str, item.row_ids)) or "none"
        lines.append(
            f"- {item.created_at:%Y-%m-%d %H:%M %Z} in {_one_line(conversation.name or 'direct')}"
            f" (message={item.id}, rows: {rows})"
        )
    return Outcome({"calls": out}, "\n".join(lines) or "No calls.")


# --- Reading ----------------------------------------------------------------


class ReadConversation(Arguments):
    conversation_id: Id
    before: Id | None = Field(
        default=None,
        description="A message id: the messages before it, to go back in the history.",
    )
    limit: int = Field(default=30, ge=1, le=100)


@tool(
    "read_conversation",
    ReadConversation,
    target="conversation",
    conversations=True,
    description=(
        "Read the latest messages of a conversation, oldest first, without thread replies "
        "(read those with read_thread when a message has replies). Pass before= the id of "
        "the first message you got to read further back."
    ),
)
async def read_conversation(call: Call, args: ReadConversation) -> Outcome:
    access = await require_access(call.session, call.principal, args.conversation_id)
    page = await messages.history(
        call.session, access.conversation, call.principal, before=args.before, limit=args.limit
    )
    found = await _messages(call, page.items)
    await still_authorized(call)
    lines = [_message_line(message) for message in found]
    if page.has_older and found:
        lines.append(f"Older messages: call read_conversation with before={found[0]['id']}")
    return Outcome(
        {"conversation_id": access.conversation.id, "messages": found, "has_older": page.has_older},
        "\n".join(["Messages, oldest first:", *lines]) if found else "No message yet.",
    )


class ReadThread(Arguments):
    message_id: Id = Field(description="The first message of the thread, or any reply in it.")
    before: Id | None = Field(default=None, description="A reply id: the replies before it.")
    limit: int = Field(default=50, ge=1, le=100)


@tool(
    "read_thread",
    ReadThread,
    target="message",
    conversations=True,
    description="Read a thread: its first message and its latest replies, oldest first.",
)
async def read_thread(call: Call, args: ReadThread) -> Outcome:
    message, access = await messages.require_message(call.session, call.principal, args.message_id)
    thread = await messages.thread(
        call.session, access, message, call.principal, before=args.before, limit=args.limit
    )
    [root, *replies] = await _messages(call, [thread.root, *thread.replies])
    await still_authorized(call)
    lines = [_message_line(root, where=True), *("  " + _message_line(reply) for reply in replies)]
    if thread.has_older and replies:
        lines.append(f"Older replies: call read_thread with before={replies[0]['id']}")
    return Outcome(
        {"root": root, "replies": replies, "has_older": thread.has_older},
        "\n".join(["Thread:", *lines]),
    )


# --- Searching --------------------------------------------------------------


class SearchMessages(Arguments):
    query: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ] = Field(description='Words to find; quotes keep a phrase, "or" and -word work.')
    workspace_id: Id | None = Field(default=None, description="Only this workspace.")
    conversation_id: Id | None = Field(default=None, description="Only this conversation.")
    limit: int = Field(default=20, ge=1, le=50)


@tool(
    "search_messages",
    SearchMessages,
    target="conversation",
    conversations=True,
    description=(
        "Search the messages of the conversations you can read by their words, newest first."
    ),
)
async def search_messages(call: Call, args: SearchMessages) -> Outcome:
    if args.workspace_id is not None:
        workspace_ids = [args.workspace_id]
    else:
        reached = await permissions.list_workspace_access(call.session, call.principal)
        workspace_ids = [access.workspace_id for access in reached]
    found: list[MessageOut] = []
    more = False
    # Where the conversation of each message was, read with its text.
    places: dict[uuid.UUID, dict[str, Any]] = {}
    for workspace_id in workspace_ids:
        page = await search_conversations(
            call.session,
            call.principal,
            workspace_id,
            query=args.query,
            conversation_id=args.conversation_id,
            limit=args.limit,
            places=places,
        )
        found += page.items
        more = more or page.has_more
    found.sort(key=lambda message: message.created_at, reverse=True)
    more = more or len(found) > args.limit
    shown = found[: args.limit]
    # The conversations of the hits are read as plain values: each must still be readable,
    # under the person's access as it is (a public channel made private meanwhile), when the
    # final check runs.
    conversation_ids = {message.conversation_id for message in shown}
    call.authorization.recheck(
        readable_conversations(call.principal)
        .with_only_columns(Conversation.id)
        .where(Conversation.id.in_(conversation_ids)),
        [(conversation_id,) for conversation_id in conversation_ids],
    )
    # Where they were when their messages were read, for what the assistant holds them at.
    for conversation_id in conversation_ids:
        call.authorization.see(Conversation, conversation_id, **places[conversation_id])
    hits = await _messages(call, shown)
    await still_authorized(call)
    lines = [_message_line(hit, where=True) for hit in hits]
    if more:
        lines.append(_MORE)
    return Outcome(
        {"messages": hits, "has_more": more},
        "\n".join([f"Messages matching {args.query!r}, newest first:", *lines])
        if hits
        else "No message you can read matches.",
    )


# --- Posting ----------------------------------------------------------------


class PostMessage(Arguments):
    conversation_id: Id
    text: MessageText = Field(
        description=(
            "The message, in Markdown. Mention a person, also one invited who has not joined "
            "yet, with [[user:<id>]], a group of "
            "list_mention_groups with [[group:<id>]], everyone in the "
            "conversation with [[everyone]] or who is there now with [[here]]; refer to a "
            "channel with [[channel:<id>]], a page or a database with [[page:<id>]], a "
            "whiteboard with [[whiteboard:<id>]] and a memory item with [[memory:<id>]]. Each "
            "reader sees a reference with their own access."
        ),
    )
    thread_root_id: Id | None = Field(
        default=None, description="Reply in the thread of this message."
    )


@tool(
    "post_message",
    PostMessage,
    target="conversation",
    writes=True,
    conversations=True,
    replay={
        "message": {"id": "message", "conversation_id": "conversation", "thread_root_id": "thread"}
    },
    description=(
        "Post a message in a conversation you can read, as yourself, or reply in a thread. "
        "Posting in a public channel joins it. Everyone who reads the conversation sees it. "
        "Mentioning the assistant ([[syna]]) here does not ask it: the mention stays text."
    ),
)
async def post_message(call: Call, args: PostMessage) -> Outcome:
    access = await _locked_access(call, args.conversation_id)
    integration = None
    if isinstance(call.actor, AgentActor):
        # An agent posts with its own account, in the conversations it was added to.
        access = await bots.agent_access(call.session, access, call.actor.account_id)
        integration = await messages.of_agent(
            call.session,
            call.actor.agent_id,
            [uuid.UUID(source["id"]) for source in call.actor.provenance],
        )
    message = await messages.post_message(
        call.session,
        access,
        body=args.text,
        thread_root_id=args.thread_root_id,
        integration=integration,
    )
    await _audit(call, access.conversation, message_id=message.id)
    posted = await _one(call, message)
    return Outcome({"message": posted}, f"Posted: {_message_line(posted)}")


class ForwardMessage(Arguments):
    message_id: Id
    conversation_id: Id = Field(description="Where to forward it, in the same workspace.")
    text: MessageText | None = Field(default=None, description="What to add above the quote.")


@tool(
    "forward_message",
    ForwardMessage,
    target="conversation",
    writes=True,
    conversations=True,
    replay={"message": {"id": "message", "conversation_id": "conversation"}},
    description=(
        "Post in another conversation a message that quotes this one, as yourself: its "
        "readers see the text quoted. A channel less confidential than its own is refused, "
        "and its files stay with the original."
    ),
)
async def forward_message(call: Call, args: ForwardMessage) -> Outcome:
    await _locked_access(call, args.conversation_id)
    message, source = await messages.require_message(call.session, call.principal, args.message_id)
    posted = await taking_out.forward(
        call.session, call.principal, message, source, args.conversation_id, args.text or ""
    )
    await _audit(call, source.conversation, message_id=posted.id)
    shown = await _one(call, posted)
    return Outcome({"message": shown}, f"Forwarded: {_message_line(shown)}")


class CreateRowFromMessage(Arguments):
    message_id: Id
    database_id: Id
    title: str | None = Field(
        default=None, max_length=255, description="By default the first line of the message."
    )
    values: dict[str, Any] = Field(
        default_factory=dict,
        max_length=100,
        description="{property id or name: value}, as in create_rows.",
    )
    template_id: Id | None = Field(default=None, description="Start from this row template.")


@tool(
    "create_row_from_message",
    CreateRowFromMessage,
    target="conversation",
    writes=True,
    conversations=True,
    replay={"row_id": "page"},
    description=(
        "Make a row of a database you can edit from a message, such as a task or a decision: "
        "its page quotes the message and links to it, and the message shows the row live to "
        "those who can read it. The row is at least as confidential as the conversation."
    ),
)
async def create_row_from_message(call: Call, args: CreateRowFromMessage) -> Outcome:
    message, source = await _locked_message(call, args.message_id)
    row_id = await taking_out.make_row(
        call.session,
        call.principal,
        message,
        source,
        args.database_id,
        title=args.title or "",
        values=args.values,
        template_id=args.template_id,
    )
    await _audit(call, source.conversation, message_id=message.id)
    link = content.row_link(args.database_id, row_id)
    return Outcome(
        {"row_id": row_id, "database_id": args.database_id, "link": link},
        f"Created the row id={row_id} link={link}",
    )


# --- Taking part: one message -------------------------------------------------


class MessageRef(Arguments):
    message_id: Id


def _reference(found: ReferenceOut) -> Json:
    return {
        "type": found.type,
        "id": found.id,
        "state": found.state,
        "title": found.title,
        "kind": found.kind,
        "level_rank": found.level_rank,
        "project_id": found.project_id,
        "page_id": found.page_id,
        "whiteboard_id": found.whiteboard_id,
        "untrusted": True,
    }


@tool(
    "get_message",
    MessageRef,
    target="message",
    conversations=True,
    description=(
        "Read one message with what it refers to: the people, channels, pages (databases "
        "among them), whiteboards and memory items it mentions. Unreadable pages are omitted. "
        "Other unavailable references show their state ('restricted' or 'removed'). Files appear "
        "as name, type and size (never their content)."
    ),
)
async def get_message(call: Call, args: MessageRef) -> Outcome:
    message, _ = await messages.require_message(call.session, call.principal, args.message_id)
    shown = await messages.get_message(call.session, message, call.principal)
    found = await citations.resolve_many(call.session, call.principal, [message.id])
    [out] = await _messages(call, [shown])
    await still_authorized(call)
    references = [_reference(reference) for reference in found]
    lines = [_message_line(out, where=True)]
    if references:
        lines.append("References:")
        lines += [
            f"- {r['type']} {r['title'] or '(' + str(r['state']) + ')'} id={r['id']}"
            for r in references
        ]
    return Outcome({"message": out, "references": references}, "\n".join(lines))


class EditMessage(Arguments):
    message_id: Id
    text: MessageText = Field(
        description="The new text, in Markdown, references as in post_message."
    )


@tool(
    "edit_message",
    EditMessage,
    target="message",
    writes=True,
    conversations=True,
    description=(
        "Change the text of one of your own messages. Its earlier text stays in its history, "
        "and people newly mentioned are notified."
    ),
)
async def edit_message(call: Call, args: EditMessage) -> Outcome:
    message, access = await _locked_message(call, args.message_id)
    await messages.edit_message(call.session, access, message, args.text)
    await _audit(call, access.conversation, message_id=message.id)
    edited = await _one(call, message)
    return Outcome({"message": edited}, f"Edited: {_message_line(edited)}")


@tool(
    "delete_message",
    MessageRef,
    target="message",
    writes=True,
    conversations=True,
    description=(
        "Delete one of your own messages, with its earlier texts, reactions and files. Only "
        "your own: deleting other people's messages, even as a manager of the channel, is "
        "done by a person in Syna."
    ),
)
async def delete_message(call: Call, args: MessageRef) -> Outcome:
    message, access = await _locked_message(call, args.message_id)
    if message.author_id != call.principal.user_id:
        raise ToolError(
            "message.delete_not_allowed",
            "Through the agent server you delete only your own messages",
        )
    await messages.delete_message(call.session, access, message)
    await _audit(call, access.conversation, message_id=message.id)
    return Outcome(
        {"message_id": message.id, "conversation_id": access.conversation.id, "deleted": True},
        f"Deleted the message {message.id}.",
    )


class ReactToMessage(Arguments):
    message_id: Id
    emoji: Emoji = Field(
        description="An emoji such as 👍, or :name: for a custom emoji of the workspace."
    )
    remove: bool = Field(default=False, description="Remove your reaction instead.")


@tool(
    "react_to_message",
    ReactToMessage,
    target="message",
    writes=True,
    conversations=True,
    description="Add your reaction to a message, or remove it with remove=true.",
)
async def react_to_message(call: Call, args: ReactToMessage) -> Outcome:
    message, access = await _locked_message(call, args.message_id)
    await messages.set_reaction(call.session, access, message, args.emoji, present=not args.remove)
    await _audit(call, access.conversation, message_id=message.id)
    shown = await _one(call, message)
    verb = "Removed your reaction from" if args.remove else "Reacted to"
    return Outcome({"message": shown}, f"{verb}: {_message_line(shown)}")


class CreatePoll(Arguments):
    conversation_id: Id
    question: PollQuestion
    options: PollOptions = Field(description="From 2 to 10 different answers.")
    multiple: bool = Field(default=False, description="Each person may choose several.")
    thread_root_id: Id | None = Field(default=None, description="Ask in this thread.")


@tool(
    "create_poll",
    CreatePoll,
    target="conversation",
    writes=True,
    conversations=True,
    replay={"message": {"id": "message", "conversation_id": "conversation"}},
    description="Post a poll in a conversation, as yourself. Everyone in it sees who chose what.",
)
async def create_poll(call: Call, args: CreatePoll) -> Outcome:
    access = await _locked_access(call, args.conversation_id)
    message = await messages.post_poll(
        call.session,
        access,
        question=args.question,
        options=args.options,
        multiple=args.multiple,
        thread_root_id=args.thread_root_id,
    )
    await _audit(call, access.conversation, message_id=message.id)
    posted = await _one(call, message)
    return Outcome({"message": posted}, f"Posted: {_message_line(posted)}")


class VoteInPoll(Arguments):
    message_id: Id
    options: list[int] = Field(
        max_length=10,
        description="Every option you choose, by its number in the poll: they replace your "
        "earlier choice, and an empty list takes your vote back.",
    )


@tool(
    "vote_in_poll",
    VoteInPoll,
    target="message",
    writes=True,
    conversations=True,
    description="Vote in a poll as yourself.",
)
async def vote_in_poll(call: Call, args: VoteInPoll) -> Outcome:
    message, access = await _locked_message(call, args.message_id)
    await messages.vote(call.session, access, message, args.options)
    await _audit(call, access.conversation, message_id=message.id)
    shown = await _one(call, message)
    return Outcome({"message": shown}, f"Voted: {_message_line(shown)}")


class ClosePoll(Arguments):
    message_id: Id


@tool(
    "close_poll",
    ClosePoll,
    target="message",
    writes=True,
    conversations=True,
    description="Close a poll you posted, or one in a channel you manage: no more votes.",
)
async def close_poll(call: Call, args: ClosePoll) -> Outcome:
    message, access = await _locked_message(call, args.message_id)
    await messages.close_poll(call.session, access, message)
    await _audit(call, access.conversation, message_id=message.id)
    shown = await _one(call, message)
    return Outcome({"message": shown}, f"Closed: {_message_line(shown)}")


class PinMessage(Arguments):
    message_id: Id
    pinned: bool = Field(default=True, description="false unpins it.")


@tool(
    "pin_message",
    PinMessage,
    target="message",
    writes=True,
    conversations=True,
    description=(
        "Pin a message to its conversation for everyone who reads it, or unpin it with "
        "pinned=false. list_pinned_messages lists them."
    ),
)
async def pin_message(call: Call, args: PinMessage) -> Outcome:
    message, access = await _locked_message(call, args.message_id)
    await messages.set_pinned(call.session, access, message, args.pinned)
    await _audit(call, access.conversation, message_id=message.id)
    shown = await _one(call, message)
    return Outcome(
        {"message": shown}, f"{'Pinned' if args.pinned else 'Unpinned'}: {_message_line(shown)}"
    )


class SaveMessage(Arguments):
    message_id: Id
    saved: bool = Field(default=True, description="false removes it from your saved messages.")


@tool(
    "save_message",
    SaveMessage,
    target="message",
    writes=True,
    conversations=True,
    description=(
        "Save a message for later in your saved messages, which only you see, or remove it "
        "with saved=false. list_saved_messages lists them."
    ),
)
async def save_message(call: Call, args: SaveMessage) -> Outcome:
    message, access = await _locked_message(call, args.message_id)
    await messages.set_saved(call.session, access, message, args.saved)
    await _audit(call, access.conversation, message_id=message.id)
    return Outcome(
        {"message_id": message.id, "saved": args.saved},
        f"{'Saved' if args.saved else 'No longer saved'}: message {message.id}.",
    )


class MarkConversationRead(Arguments):
    conversation_id: Id
    up_to_message_id: Id | None = Field(
        default=None, description="Read up to this message. Omit it to read everything."
    )


@tool(
    "mark_conversation_read",
    MarkConversationRead,
    target="conversation",
    writes=True,
    conversations=True,
    description=(
        "Mark a conversation you are a member of as read, up to a message or entirely. "
        "Returns what is still unread."
    ),
)
async def mark_conversation_read(call: Call, args: MarkConversationRead) -> Outcome:
    access = await _locked_access(call, args.conversation_id)
    state = await reads.set_read_position(call.session, access, read_up_to=args.up_to_message_id)
    await _audit(call, access.conversation)
    return Outcome(
        {
            "conversation_id": state.conversation_id,
            "last_read_seq": state.last_read_seq,
            "unread_count": state.unread_count,
            "mention_count": state.mention_count,
        },
        f"Marked as read: {state.unread_count} unread, {state.mention_count} unread mentions.",
    )


# --- Scheduled messages -------------------------------------------------------

SendAt = Annotated[
    AwareDatetime,
    Field(description="When to post it: ISO 8601 with a time zone, in the future, within a year."),
]


def _scheduled(row: ScheduledOut) -> Json:
    return {
        "id": row.id,
        "conversation_id": row.conversation_id,
        "thread_root_id": row.thread_root_id,
        # Empty once sent: the text is then the message's.
        "text": row.body,
        "send_at": row.send_at,
        "state": row.state,
        "failure": row.failure,
        "message_id": row.message_id,
        "untrusted": True,
    }


def _scheduled_line(entry: Json) -> str:
    state = entry["state"] + (f" ({entry['failure']})" if entry["failure"] else "")
    text = " ".join((entry["text"] or "").split()) or "(sent: see the message)"
    return (
        f"- {entry['send_at']:%Y-%m-%d %H:%M %Z} [{state}] {text} "
        f"conversation={entry['conversation_id']} id={entry['id']}"
        + (f" thread={entry['thread_root_id']}" if entry["thread_root_id"] else "")
        + (f" message_id={entry['message_id']}" if entry["message_id"] else "")
    )


class ScheduleMessage(Arguments):
    conversation_id: Id
    text: MessageText = Field(
        description="The message, in Markdown, references as in post_message."
    )
    send_at: SendAt
    thread_root_id: Id | None = Field(
        default=None, description="Reply in the thread of this message when it is sent."
    )


@tool(
    "schedule_message",
    ScheduleMessage,
    target="conversation",
    writes=True,
    conversations=True,
    replay={
        "scheduled_message": {
            "id": "scheduled_message",
            "conversation_id": "conversation",
            "thread_root_id": "thread",
        }
    },
    description=(
        "Write a message now to be posted later as yourself, at send_at. Until then only you "
        "see it (list_scheduled_messages). It is posted only if this token still works and "
        "still reaches the conversation at that time; otherwise it fails with no_access and "
        "nothing is posted."
    ),
)
async def schedule_message(call: Call, args: ScheduleMessage) -> Outcome:
    access = await _locked_access(call, args.conversation_id)
    row = await scheduled.create(
        call.session,
        call.principal,
        access,
        ScheduledCreate(body=args.text, thread_root_id=args.thread_root_id, send_at=args.send_at),
    )
    await _audit(call, access.conversation, scheduled_message_id=row.id)
    entry = _scheduled(scheduled.out(row))
    return Outcome({"scheduled_message": entry}, f"Scheduled: {_scheduled_line(entry)}")


class ListScheduledMessages(Arguments):
    workspace_id: Id | None = Field(default=None, description="Only this workspace.")
    conversation_id: Id | None = Field(default=None, description="Only this conversation.")
    limit: int = Field(default=50, ge=1, le=100)


@tool(
    "list_scheduled_messages",
    ListScheduledMessages,
    target="conversation",
    conversations=True,
    description=(
        "List your scheduled messages in the conversations you can read: waiting and failed "
        "ones first by time (with why they failed), then the ones sent."
    ),
)
async def list_scheduled_messages(call: Call, args: ListScheduledMessages) -> Outcome:
    if args.conversation_id is not None:
        await require_access(call.session, call.principal, args.conversation_id)
    if args.workspace_id is not None:
        await permissions.require_workspace_access(
            call.session, call.principal, args.workspace_id, Role.GUEST
        )
    rows = await scheduled.list_mine(
        call.session,
        call.principal,
        workspace_id=args.workspace_id,
        conversation_id=args.conversation_id,
    )
    await still_authorized(call)
    found = [_scheduled(row) for row in rows[: args.limit]]
    more = [_MORE] if len(rows) > args.limit else []
    return Outcome(
        {"scheduled_messages": found, "has_more": len(rows) > args.limit},
        "\n".join(["Your scheduled messages:", *map(_scheduled_line, found), *more])
        if found
        else "You have no scheduled message here.",
    )


class UpdateScheduledMessage(Arguments):
    scheduled_id: Id
    text: MessageText | None = Field(default=None, description="A new text.")
    send_at: SendAt | None = None


async def _locked_scheduled(call: Call, scheduled_id: uuid.UUID):
    """The person's scheduled message, locked before its conversation, as the send does."""
    row = await scheduled.get_mine(call.session, call.principal, scheduled_id, lock=True)
    return row, await _locked_access(call, row.conversation_id)


@tool(
    "update_scheduled_message",
    UpdateScheduledMessage,
    target="scheduled_message",
    writes=True,
    conversations=True,
    description=(
        "Change the text or the time of one of your scheduled messages that is not sent yet. "
        "A failed one given a new time waits again. From now on it is sent for this token."
    ),
)
async def update_scheduled_message(call: Call, args: UpdateScheduledMessage) -> Outcome:
    if args.text is None and args.send_at is None:
        raise ToolError("request.invalid", "Give a new text, a new send_at or both")
    row, access = await _locked_scheduled(call, args.scheduled_id)
    await scheduled.update(
        call.session, call.principal, row, ScheduledUpdate(body=args.text, send_at=args.send_at)
    )
    await _audit(call, access.conversation, scheduled_message_id=row.id)
    entry = _scheduled(scheduled.out(row))
    return Outcome({"scheduled_message": entry}, f"Changed: {_scheduled_line(entry)}")


class CancelScheduledMessage(Arguments):
    scheduled_id: Id


@tool(
    "cancel_scheduled_message",
    CancelScheduledMessage,
    target="scheduled_message",
    writes=True,
    conversations=True,
    description="Cancel one of your scheduled messages that is not sent yet: it is deleted.",
)
async def cancel_scheduled_message(call: Call, args: CancelScheduledMessage) -> Outcome:
    row, access = await _locked_scheduled(call, args.scheduled_id)
    scheduled_id = row.id
    await scheduled.cancel(call.session, row)
    await _audit(call, access.conversation, scheduled_message_id=scheduled_id)
    return Outcome(
        {"scheduled_id": scheduled_id, "cancelled": True},
        f"Cancelled the scheduled message {scheduled_id}.",
    )


# --- Conversations ------------------------------------------------------------
#
# Content and participation only. Who can read a conversation (members of private
# channels and groups, visibility, level, memory, guests, bots, webhooks) changes
# in Syna, with a person at a browser.


def _states(entry: Json) -> str:
    """What the caller can do with a conversation, as ", joined, can manage" and so on."""
    states = [
        name
        for name, on in (
            ("archived", entry["archived"]),
            ("joined", entry["joined"]),
            ("you manage it", entry["can_manage"]),
        )
        if on
    ]
    return "".join(f", {state}" for state in states)


async def _describe(call: Call, access: ConversationAccess) -> tuple[Json, str]:
    """A conversation as the caller sees it, with a one-line label."""
    shown = await channels.describe(call.session, access)
    conversation = access.conversation
    entry: Json = {
        "id": conversation.id,
        "kind": conversation.kind,
        "workspace_id": conversation.workspace_id,
        "archived": conversation.archived_at is not None,
        "joined": shown.membership is not None,
        "can_manage": shown.can_manage,
        "untrusted": True,
    }
    if conversation.kind is ConversationKind.CHANNEL:
        entry |= {
            "name": conversation.name,
            "topic": conversation.topic,
            "description": conversation.description,
            "is_private": conversation.is_private,
            "managers_post": conversation.managers_post,
            "welcome": conversation.welcome,
            "project_id": conversation.project_id,
            "level_rank": conversation.level_rank,
        }
        privacy = "private channel" if conversation.is_private else "channel"
        label = (
            f"#{conversation.name} [{privacy}, level {conversation.level_rank}"
            f"{_states(entry)}] project_id={conversation.project_id}"
        )
        about = " ".join(part for part in (conversation.topic, conversation.description) if part)
        if about:
            label += f" about: {_one_line(about)}"
    else:
        people = await _people(call, set(conversation.participant_ids or ()))
        entry["participants"] = [
            {"id": user_id, "name": people.get(user_id)}
            for user_id in conversation.participant_ids or ()
        ]
        label = (
            "Direct: "
            + ", ".join(f"{p['name'] or 'someone'} ({p['id']})" for p in entry["participants"])
            + (f" [{_states(entry)[2:]}]" if _states(entry) else "")
        )
    return entry, f"{label} id={conversation.id}"


class CreateChannel(Arguments):
    project_id: Id
    name: ChannelName
    is_private: bool = Field(
        default=False,
        description=(
            "A private channel starts with you as its only member; people are added to it in "
            "Syna by a person."
        ),
    )
    level_rank: LevelRank | None = Field(
        default=None,
        description=(
            "Rank of its confidentiality level: never below the project's default, never "
            "above your clearance. Omit it for the project's default."
        ),
    )
    topic: Topic = ""
    description: Description = ""


@tool(
    "create_channel",
    CreateChannel,
    target="project",
    writes=True,
    replay={
        "conversation": {"id": "conversation", "workspace_id": "workspace", "project_id": "project"}
    },
    conversations=True,
    description=(
        "Create a channel in a project where you can write (editor role), public by default: "
        "everyone who reads the project up to the channel's level can read and join it. You "
        "become its manager. See list_projects for the project's default level."
    ),
)
async def create_channel(call: Call, args: CreateChannel) -> Outcome:
    access = await permissions.require_project_access(
        call.session, call.principal, args.project_id, Role.EDITOR
    )
    await still_authorized(call, writes=True)
    created = await channels.create_channel(
        call.session,
        call.principal,
        access,
        ChannelCreate(
            name=args.name,
            is_private=args.is_private,
            level_rank=args.level_rank,
            topic=args.topic,
            description=args.description,
        ),
    )
    await _audit(call, created.conversation)
    entry, label = await _describe(call, created)
    return Outcome({"conversation": entry}, f"Created: {label}")


class UpdateChannel(Arguments):
    conversation_id: Id
    name: ChannelName | None = None
    topic: Topic | None = None
    description: Description | None = None
    managers_post: bool | None = Field(
        default=None,
        description="True: only its managers start messages, everyone replies in threads.",
    )
    welcome: Welcome | None = Field(
        default=None, description="Shown once to each person who joins; empty removes it."
    )


@tool(
    "update_channel",
    UpdateChannel,
    target="conversation",
    writes=True,
    conversations=True,
    description=(
        "Rename a channel you manage, or change its topic, description, welcome for who joins, "
        "or whether only managers post in it. Its level, "
        "visibility and members are changed in Syna by a person."
    ),
)
async def update_channel(call: Call, args: UpdateChannel) -> Outcome:
    changes = args.model_dump(exclude_none=True, exclude={"conversation_id"})
    if not changes:
        raise ToolError("request.invalid", "Give at least one setting to change")
    access = await _locked_access(call, args.conversation_id)
    await channels.update(
        call.session,
        call.principal,
        access,
        ConversationUpdate(**changes),
    )
    await _audit(call, access.conversation)
    entry, label = await _describe(call, access)
    return Outcome({"conversation": entry}, f"Changed: {label}")


class ArchiveChannel(Arguments):
    conversation_id: Id
    archived: bool = Field(default=True, description="false brings it back.")


@tool(
    "archive_channel",
    ArchiveChannel,
    target="conversation",
    writes=True,
    conversations=True,
    description=(
        "Archive a channel you manage (it stays readable, nobody posts in it any more), or "
        "unarchive it with archived=false."
    ),
)
async def archive_channel(call: Call, args: ArchiveChannel) -> Outcome:
    access = await _locked_access(call, args.conversation_id)
    await channels.set_archived(call.session, access, args.archived)
    await _audit(call, access.conversation)
    entry, label = await _describe(call, access)
    return Outcome(
        {"conversation": entry}, f"{'Archived' if args.archived else 'Unarchived'}: {label}"
    )


class ConversationRef(Arguments):
    conversation_id: Id


@tool(
    "join_channel",
    ConversationRef,
    target="conversation",
    writes=True,
    conversations=True,
    description="Join a public channel you can read (list_conversations shows whether you did).",
)
async def join_channel(call: Call, args: ConversationRef) -> Outcome:
    access = await _locked_access(call, args.conversation_id)
    joining = access.member is None
    access = await channels.ensure_member(call.session, access)
    if joining:
        await _audit(call, access.conversation)
    entry, label = await _describe(call, access)
    return Outcome({"conversation": entry}, f"Joined: {label}")


@tool(
    "leave_channel",
    ConversationRef,
    target="conversation",
    writes=True,
    conversations=True,
    description=(
        "Leave a public channel: you can join it again. A private channel or a group "
        "conversation is left in Syna by the person, since only someone else can bring them "
        "back."
    ),
)
async def leave_channel(call: Call, args: ConversationRef) -> Outcome:
    access = await _locked_access(call, args.conversation_id)
    conversation = access.conversation
    if conversation.kind is not ConversationKind.CHANNEL or conversation.is_private:
        raise ToolError(
            "conversation.leave_not_offered",
            "Only a public channel is left through the agent server",
        )
    await channels.remove_member(call.session, access, access.user_id)
    await _audit(call, conversation)
    return Outcome(
        {"conversation_id": conversation.id, "left": True}, f"Left #{conversation.name}."
    )


class OpenDirectConversation(Arguments):
    workspace_id: Id
    user_ids: list[uuid.UUID] = Field(
        min_length=1,
        max_length=channels.MAX_DIRECT_PARTICIPANTS - 1,
        description=(
            "The other people, members of the workspace (message authors and "
            "list_conversation_members give their ids): one for a direct conversation, more "
            "for a group."
        ),
    )


@tool(
    "open_direct_conversation",
    OpenDirectConversation,
    target="workspace",
    writes=True,
    conversations=True,
    description=(
        "Open the direct conversation with someone, or the group conversation with a few "
        "people: the existing one with exactly these people, or a new one. Post in it with "
        "post_message."
    ),
)
async def open_direct_conversation(call: Call, args: OpenDirectConversation) -> Outcome:
    workspace = await permissions.require_workspace_access(
        call.session, call.principal, args.workspace_id, Role.GUEST
    )
    await still_authorized(call, writes=True)
    opened, created = await channels.open_direct(
        call.session, call.principal, workspace, args.user_ids
    )
    if created:
        await _audit(call, opened.conversation)
    entry, label = await _describe(call, opened)
    return Outcome(
        {"conversation": entry, "created": created}, f"{'Opened' if created else 'Found'}: {label}"
    )


class ListConversationMembers(Arguments):
    conversation_id: Id
    limit: int = Field(default=200, ge=1, le=500)


@tool(
    "list_conversation_members",
    ListConversationMembers,
    target="conversation",
    conversations=True,
    description="List the members of a conversation you can read, with who manages a channel.",
)
async def list_conversation_members(call: Call, args: ListConversationMembers) -> Outcome:
    access = await require_access(call.session, call.principal, args.conversation_id)
    found = await channels.list_members(call.session, access.conversation)
    shown = found[: args.limit]
    people = await _people(call, {member.user_id for member in shown})
    await still_authorized(call)
    members = [
        {
            "user_id": member.user_id,
            "name": people.get(member.user_id),
            "is_manager": member.is_manager,
            "joined_at": member.joined_at,
            "untrusted": True,
        }
        for member in shown
    ]
    lines = [
        f"- {m['name'] or m['user_id']}{' (manager)' if m['is_manager'] else ''} id={m['user_id']}"
        for m in members
    ]
    if len(found) > args.limit:
        lines.append(_MORE)
    return Outcome(
        {"members": members, "has_more": len(found) > args.limit},
        "\n".join(["Members:", *lines]),
    )


# --- Catching up --------------------------------------------------------------


class ListMentions(Arguments):
    workspace_id: Id | None = Field(default=None, description="Only this workspace.")
    unread_only: bool = Field(default=False, description="Only the ones you have not read.")
    limit: int = Field(default=20, ge=1, le=50)


@tool(
    "list_mentions",
    ListMentions,
    target="workspace",
    conversations=True,
    description=(
        "The messages that mention you in the conversations you can read, newest first, "
        "with whether you read them."
    ),
)
async def list_mentions(call: Call, args: ListMentions) -> Outcome:
    [visible] = notification_service.visible(call.principal, args.workspace_id, only="conversation")
    stmt = (
        select(Notification, Message)
        .join(Message, Message.id == Notification.message_id)
        .where(
            visible,
            Notification.kind == NotificationKind.MENTION,
            Message.deleted_at.is_(None),
        )
        .order_by(Notification.created_at.desc(), Notification.id.desc())
        .limit(args.limit + 1)
    )
    if args.unread_only:
        stmt = stmt.where(Notification.read_at.is_(None))
    rows = (await call.session.execute(stmt)).all()
    page = rows[: args.limit]
    shown = await _messages(
        call, await messages.serialize(call.session, [row[1] for row in page], call.principal)
    )
    await still_authorized(call)
    found = [
        {"read": row[0].read_at is not None, "message": message}
        for row, message in zip(page, shown, strict=True)
    ]
    lines = [
        ("  " if entry["read"] else "* ") + _message_line(entry["message"], where=True)[2:]
        for entry in found
    ]
    if len(rows) > args.limit:
        lines.append(_MORE)
    return Outcome(
        {"mentions": found, "has_more": len(rows) > args.limit},
        "\n".join(["Mentions of you, newest first (* unread):", *lines])
        if found
        else "Nobody mentioned you in what you can read.",
    )


class ListMyThreads(Arguments):
    workspace_id: Id
    cursor: Id | None = Field(default=None, description="next_cursor of the previous call.")
    limit: int = Field(default=20, ge=1, le=50)


@tool(
    "list_my_threads",
    ListMyThreads,
    target="workspace",
    conversations=True,
    description=(
        "The threads you started, replied in or follow in a workspace, latest activity "
        "first, with their newest reply and how many replies you have not read."
    ),
)
async def list_my_threads(call: Call, args: ListMyThreads) -> Outcome:
    await permissions.require_workspace_access(
        call.session, call.principal, args.workspace_id, Role.VIEWER
    )
    places: dict[uuid.UUID, dict[str, Any]] = {}
    page = await messages.list_my_threads(
        call.session,
        call.principal,
        args.workspace_id,
        cursor=args.cursor,
        limit=args.limit,
        places=places,
        # As for list_my_pages: Ask reads only the page, a direct call one thread past it.
        lookahead=not isinstance(call.actor, AssistantActor),
        # The asker's things in Ask leave out what others mentioned them in (owner decision).
        mentions=not isinstance(call.actor, AssistantActor),
    )
    # The conversations of the threads are read as plain values, like those of the messages
    # a search finds: each must still be readable when the final check runs, and counts where
    # it was when its threads were read.
    conversation_ids = {item.conversation_id for item in page.items}
    call.authorization.recheck(
        readable_conversations(call.principal)
        .with_only_columns(Conversation.id)
        .where(Conversation.id.in_(conversation_ids)),
        [(conversation_id,) for conversation_id in conversation_ids],
    )
    for conversation_id in conversation_ids:
        call.authorization.see(Conversation, conversation_id, **places[conversation_id])
    every = [item.root for item in page.items] + [
        item.last_reply for item in page.items if item.last_reply is not None
    ]
    shown = {message["id"]: message for message in await _messages(call, every)}
    await still_authorized(call)
    threads = [
        {
            "conversation_id": item.conversation_id,
            "root": shown[item.root.id],
            "reply_count": item.reply_count,
            "last_reply_at": item.last_reply_at,
            "last_reply": shown[item.last_reply.id] if item.last_reply else None,
            "following": item.following,
            "unread_count": item.unread_count,
        }
        for item in page.items
    ]
    lines = []
    for thread in threads:
        lines.append(
            _message_line(thread["root"], where=True) + f" ({thread['unread_count']} unread)"
        )
        if thread["last_reply"] is not None:
            lines.append("  latest " + _message_line(thread["last_reply"]))
    if page.next_cursor:
        lines.append(f"More: call list_my_threads with cursor={page.next_cursor}")
    return Outcome(
        {"threads": threads, "next_cursor": page.next_cursor},
        "\n".join(["Your threads:", *lines]) if threads else "You are in no thread here.",
    )


@tool(
    "list_pinned_messages",
    ConversationRef,
    target="conversation",
    conversations=True,
    description="The pinned messages of a conversation you can read, the latest pinned first.",
)
async def list_pinned_messages(call: Call, args: ConversationRef) -> Outcome:
    access = await require_access(call.session, call.principal, args.conversation_id)
    pins = await messages.list_pins(call.session, access.conversation, call.principal)
    found = await _messages(call, pins)
    await still_authorized(call)
    return Outcome(
        {"conversation_id": access.conversation.id, "messages": found},
        "\n".join(["Pinned messages:", *map(_message_line, found)])
        if found
        else "No pinned message.",
    )


class ListConversationFiles(Arguments):
    conversation_id: Id
    limit: int = Field(default=20, ge=1, le=50)
    offset: int = Field(default=0, ge=0, le=10_000, description="Skip this many, to go back.")


@tool(
    "list_conversation_files",
    ListConversationFiles,
    target="conversation",
    conversations=True,
    description=(
        "The files posted in a conversation you can read, newest first, each with its message "
        "and, for a recording, what is said in it."
    ),
)
async def list_conversation_files(call: Call, args: ListConversationFiles) -> Outcome:
    access = await require_access(call.session, call.principal, args.conversation_id)
    page = await messages.list_files(
        call.session, access.conversation, call.principal, limit=args.limit, offset=args.offset
    )
    people = await _people(call, {item.author_id for item in page.items if item.author_id})
    files = [
        {
            **item.file.model_dump(),
            "message_id": item.message_id,
            "thread_root_id": item.thread_root_id,
            "author": people.get(item.author_id) if item.author_id else None,
            "created_at": item.created_at,
            "untrusted": True,
        }
        for item in page.items
    ]
    await still_authorized(call)
    lines = [
        f"{_one_line(file['file_name'])} [{file['content_type']}, {file['size_bytes']} bytes] "
        f"message_id={file['message_id']}"
        for file in files
    ]
    if page.has_more:
        lines.append(f"More: call again with offset={args.offset + args.limit}")
    return Outcome(
        {
            "conversation_id": access.conversation.id,
            "files": files,
            "has_more": page.has_more,
        },
        "\n".join(["Files:", *lines]) if files else "No file here.",
    )


class ListMentionGroups(Arguments):
    workspace_id: Id


def _group_line(group: MentionGroupOut) -> str:
    return f"- @{group.name} [{len(group.member_ids)} people] id={group.id}"


@tool(
    "list_mention_groups",
    ListMentionGroups,
    target="workspace",
    conversations=True,
    description=(
        "The groups of people of a workspace that a message mentions together with "
        "[[group:<id>]], with the user ids in each."
    ),
)
async def list_mention_groups(call: Call, args: ListMentionGroups) -> Outcome:
    access = await permissions.require_workspace_access(
        call.session, call.principal, args.workspace_id
    )
    found = await groups.list_groups(call.session, access.workspace_id)
    await still_authorized(call)
    return Outcome(
        {"groups": [group.model_dump() for group in found]},
        "\n".join(["Groups:", *map(_group_line, found)]) if found else "No group.",
    )


async def _managed_groups(call: Call, workspace_id: uuid.UUID) -> uuid.UUID:
    access = await permissions.require_workspace_access(
        call.session, call.principal, workspace_id, permissions.Role.ADMIN
    )
    await still_authorized(call, writes=True)
    return access.workspace_id


class SaveMentionGroup(Arguments):
    workspace_id: Id
    group_id: Id | None = Field(default=None, description="Change this one. Omit to add one.")
    name: groups.GroupName
    member_ids: groups.GroupPeople


@tool(
    "save_mention_group",
    SaveMentionGroup,
    target="workspace",
    writes=True,
    conversations=True,
    description=(
        "Add a group of people to mention together, or give an existing one this name and "
        "exactly these people (user ids of list_members). Workspace admins only. A group that "
        "opens projects to its people is changed only by a person, in the settings."
    ),
)
async def save_mention_group(call: Call, args: SaveMentionGroup) -> Outcome:
    workspace_id = await _managed_groups(call, args.workspace_id)
    payload = groups.MentionGroupIn(name=args.name, member_ids=args.member_ids)
    if args.group_id is None:
        group = await groups.create(call.session, workspace_id, payload)
    else:
        group = await groups.get(call.session, call.principal, workspace_id, args.group_id)
        await groups.update(call.session, group, payload)
    [saved] = await groups.out(call.session, [group])
    await _audit_write(
        call, workspace_id=workspace_id, target_type="mention_group", target_id=saved.id
    )
    return Outcome({"group": saved.model_dump()}, f"Saved:\n{_group_line(saved)}")


class DeleteMentionGroup(Arguments):
    workspace_id: Id
    group_id: Id


@tool(
    "delete_mention_group",
    DeleteMentionGroup,
    target="workspace",
    writes=True,
    conversations=True,
    description=(
        "Delete a group of people to mention, unless it opens projects to them. Admins only."
    ),
)
async def delete_mention_group(call: Call, args: DeleteMentionGroup) -> Outcome:
    workspace_id = await _managed_groups(call, args.workspace_id)
    group = await groups.get(call.session, call.principal, workspace_id, args.group_id)
    name = group.name
    await groups.remove(call.session, group)
    await _audit_write(
        call, workspace_id=workspace_id, target_type="mention_group", target_id=args.group_id
    )
    return Outcome({"group_id": args.group_id, "deleted": True}, f"Deleted the group @{name}")


class ListSavedMessages(Arguments):
    workspace_id: Id
    limit: int = Field(default=20, ge=1, le=50)
    offset: int = Field(default=0, ge=0, le=10_000, description="Skip this many, to go back.")


@tool(
    "list_saved_messages",
    ListSavedMessages,
    target="workspace",
    conversations=True,
    description=(
        "Your saved messages in a workspace that you can still read, the latest saved first."
    ),
)
async def list_saved_messages(call: Call, args: ListSavedMessages) -> Outcome:
    await permissions.require_workspace_access(
        call.session, call.principal, args.workspace_id, Role.GUEST
    )
    page = await messages.list_saved(
        call.session, call.principal, args.workspace_id, limit=args.limit, offset=args.offset
    )
    shown = await _messages(call, [entry.message for entry in page])
    await still_authorized(call)
    saved = [
        {"saved_at": entry.saved_at, "message": message}
        for entry, message in zip(page, shown, strict=True)
    ]
    lines = [
        _message_line(entry["message"]) + f" conversation={entry['message']['conversation_id']}"
        for entry in saved
    ]
    return Outcome(
        {"saved": saved},
        "\n".join(["Your saved messages:", *lines]) if saved else "No saved message here.",
    )
