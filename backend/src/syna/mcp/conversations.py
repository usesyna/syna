"""The conversation tools of the MCP server, for tokens created with the conversations option.

A token without that option does not see these tools at all
(``permissions.reaches_conversations``, :func:`syna.mcp.tools.available`).
With it, the token reads the conversations its person reads, through the
messaging services and ``syna.messaging.access`` (a token limited to some
projects or capped at a level never reaches a direct conversation). A
conversation out of reach is answered exactly like one that does not exist.

Posting (read-write token) posts as the person, like the messaging API with a
token: it counts against their message rate limit, posting in a public channel
joins it, and it is audited as ``mcp.write`` on the conversation. Nothing that
needs a person at a browser is offered: no channel is created, no member is
added or removed, no setting is changed.

Everything returned is stored content written by people, bots and
integrations: labelled untrusted like every other result.

The token is read again right before content is returned, and before a post
is written, under the lock of the conversation, together with the access to
the conversation (``syna.mcp.tools.still_authorized``): a token revoked during
a call gets nothing and writes nothing.
"""

import uuid
from typing import Annotated

from pydantic import AwareDatetime, Field, StringConstraints
from sqlalchemy import func, select

from syna import permissions
from syna.auth.models import User
from syna.mcp.tools import (
    Arguments,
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
from syna.messaging import citations, messages, reads, scheduled
from syna.messaging import conversations as channels
from syna.messaging.access import (
    ConversationAccess,
    access_from_row,
    readable_conversations,
    require_access,
)
from syna.messaging.conversations import ROW_LOCK
from syna.messaging.models import (
    AuthorKind,
    Conversation,
    ConversationKind,
    ConversationMember,
    Message,
)
from syna.messaging.scheduled import ScheduledCreate, ScheduledOut, ScheduledUpdate
from syna.messaging.schemas import (
    ChannelCreate,
    ChannelName,
    ConversationUpdate,
    Description,
    Emoji,
    MessageOut,
    ReferenceOut,
    Topic,
)
from syna.messaging.search import search_messages as search_conversations
from syna.permissions import Role
from syna.workspaces.models import Project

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
    return {"kind": message.author_kind, "id": message.author_id, "name": name}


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
        # What the files are, never what they hold.
        "attachments": [
            {
                "id": attachment.id,
                "name": attachment.file_name,
                "type": attachment.content_type,
                "size": attachment.size_bytes,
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
        "untrusted": True,
    }


def _message_line(message: Json) -> str:
    author = message["author"]
    if author["kind"] is AuthorKind.SYSTEM:
        when = f"{message['created_at']:%Y-%m-%d %H:%M}"
        return f"- {when} system: {message['event']} id={message['id']}"
    who = author["name"] or author["kind"]
    if author["kind"] is not AuthorKind.PERSON:
        who = f"{who} ({author['kind']})"
    text = " ".join((message["text"] or "").split())
    if message["deleted"]:
        text = "(deleted)"
    elif message["withheld"]:
        text = "(withheld: written from something you cannot read)"
    replies = f" [{message['reply_count']} replies]" if message["reply_count"] else ""
    files = ", ".join(attachment["name"] for attachment in message["attachments"])
    extra = (f" [files: {files}]" if files else "") + (" [pinned]" if message["pinned"] else "")
    return (
        f"- {message['created_at']:%Y-%m-%d %H:%M} {who}: {text}{replies}{extra} id={message['id']}"
    )


async def _messages(call: Call, found: list[MessageOut]) -> list[Json]:
    people = await _people(call, {message.author_id for message in found if message.author_id})
    return [_message(message, people, call.principal.user_id) for message in found]


async def _locked_access(call: Call, conversation_id: uuid.UUID) -> ConversationAccess:
    """The access to a conversation a write goes through: read, then read again under the
    lock of the conversation together with the token (``still_authorized``), so a token
    revoked or a conversation lost while the call waited writes nothing."""
    access = await require_access(call.session, call.principal, conversation_id)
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
    limit: int = Field(default=50, ge=1, le=200)


@tool(
    "list_conversations",
    ListConversations,
    target="conversation",
    conversations=True,
    description=(
        "List the team conversations you can read, the most recently active first: channels "
        "(with their project and confidentiality level; a private channel only when you are "
        "a member) and your direct conversations. Read one with read_conversation."
    ),
)
async def list_conversations(call: Call, args: ListConversations) -> Outcome:
    stmt = (
        readable_conversations(call.principal, workspace_id=args.workspace_id)
        .where(Conversation.archived_at.is_(None))
        .order_by(
            func.coalesce(Conversation.last_message_at, Conversation.created_at).desc(),
            Conversation.id,
        )
        .limit(args.limit)
    )
    if args.joined_only:
        stmt = stmt.where(ConversationMember.id.is_not(None))
    accesses = [access_from_row(call.principal, row) for row in await call.session.execute(stmt)]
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
            "last_message_at": conversation.last_message_at,
            "untrusted": True,
        }
        if conversation.kind is ConversationKind.CHANNEL:
            assert conversation.project_id is not None
            assert conversation.level_rank is not None
            entry |= {
                "name": conversation.name,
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
        lines.append(f"- {label} id={conversation.id}")
    return Outcome(
        {"conversations": out},
        "\n".join(["Conversations you can read:", *lines])
        if lines
        else "You can read no conversation here.",
    )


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
    lines = [_message_line(root), *("  " + _message_line(reply) for reply in replies)]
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
    for workspace_id in workspace_ids:
        page = await search_conversations(
            call.session,
            call.principal,
            workspace_id,
            query=args.query,
            conversation_id=args.conversation_id,
            limit=args.limit,
        )
        found += page.items
        more = more or page.has_more
    found.sort(key=lambda message: message.created_at, reverse=True)
    more = more or len(found) > args.limit
    hits = await _messages(call, found[: args.limit])
    await still_authorized(call)
    lines = [_message_line(hit) + f" conversation={hit['conversation_id']}" for hit in hits]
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
            "The message, in Markdown. Mention a person with [[user:<id>]], everyone in the "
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
    description=(
        "Post a message in a conversation you can read, as yourself, or reply in a thread. "
        "Posting in a public channel joins it. Everyone who reads the conversation sees it. "
        "Mentioning the assistant ([[syna]]) here does not ask it: the mention stays text."
    ),
)
async def post_message(call: Call, args: PostMessage) -> Outcome:
    access = await _locked_access(call, args.conversation_id)
    message = await messages.post_message(
        call.session, access, body=args.text, thread_root_id=args.thread_root_id
    )
    await _audit(call, access.conversation, message_id=message.id)
    posted = await _one(call, message)
    return Outcome({"message": posted}, f"Posted: {_message_line(posted)}")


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
        "among them), whiteboards and memory items it mentions, each with its title when you "
        "can open it and only its state ('restricted' or 'removed') otherwise, and its files "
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
    lines = [_message_line(out)]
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
    return Outcome(
        {"scheduled_messages": found, "has_more": len(rows) > args.limit},
        "\n".join(["Your scheduled messages:", *map(_scheduled_line, found)])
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
            "project_id": conversation.project_id,
            "level_rank": conversation.level_rank,
        }
        privacy = "private channel" if conversation.is_private else "channel"
        label = f"#{conversation.name} [{privacy}, level {conversation.level_rank}]"
    else:
        people = await _people(call, set(conversation.participant_ids or ()))
        entry["participants"] = [
            {"id": user_id, "name": people.get(user_id)}
            for user_id in conversation.participant_ids or ()
        ]
        label = "Direct: " + ", ".join(p["name"] or str(p["id"]) for p in entry["participants"])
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
    default = await call.session.scalar(
        select(Project.default_level_rank).where(Project.id == access.project_id)
    )
    if args.level_rank is not None and default is not None and args.level_rank < default:
        raise ToolError(
            "conversation.level_below_default",
            "A channel created through the agent server is never below the project's default level",
            default_level_rank=default,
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


@tool(
    "update_channel",
    UpdateChannel,
    target="conversation",
    writes=True,
    conversations=True,
    description=(
        "Rename a channel you manage, or change its topic or description. Its level, "
        "visibility and members are changed in Syna by a person."
    ),
)
async def update_channel(call: Call, args: UpdateChannel) -> Outcome:
    if args.name is None and args.topic is None and args.description is None:
        raise ToolError("request.invalid", "Give a new name, topic or description")
    access = await _locked_access(call, args.conversation_id)
    await channels.update(
        call.session,
        call.principal,
        access,
        ConversationUpdate(name=args.name, topic=args.topic, description=args.description),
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
    return Outcome(
        {"members": members, "has_more": len(found) > args.limit},
        "\n".join(["Members:", *lines]),
    )
