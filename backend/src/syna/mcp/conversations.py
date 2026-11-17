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

from pydantic import Field, StringConstraints
from sqlalchemy import func, select

from syna import permissions
from syna.auth.models import User
from syna.mcp.tools import (
    Arguments,
    Call,
    Id,
    Names,
    Outcome,
    _audit_write,
    still_authorized,
    tool,
)
from syna.messaging import messages
from syna.messaging.access import access_from_row, readable_conversations, require_access
from syna.messaging.conversations import ROW_LOCK
from syna.messaging.models import AuthorKind, Conversation, ConversationKind, ConversationMember
from syna.messaging.schemas import MessageOut
from syna.messaging.search import search_messages as search_conversations

type Json = dict

MESSAGE_MAX_CHARS = 40_000
ASSISTANT_NAME = "Syna"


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


def _message(message: MessageOut, people: dict[uuid.UUID, str]) -> Json:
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
        "attachments": [attachment.name for attachment in message.attachments],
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
    return f"- {message['created_at']:%Y-%m-%d %H:%M} {who}: {text}{replies} id={message['id']}"


async def _messages(call: Call, found: list[MessageOut]) -> list[Json]:
    people = await _people(call, {message.author_id for message in found if message.author_id})
    return [_message(message, people) for message in found]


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
    text: Annotated[str, StringConstraints(min_length=1, max_length=MESSAGE_MAX_CHARS)] = Field(
        description="The message, in Markdown. Mention a person with [[user:<id>]].",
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
    access = await require_access(call.session, call.principal, args.conversation_id)
    # Under the lock posting takes, the token and its access to the conversation, again.
    await call.session.refresh(access.conversation, with_for_update=ROW_LOCK)
    await still_authorized(call, writes=True)
    access = await require_access(call.session, call.principal, args.conversation_id)
    message = await messages.post_message(
        call.session, access, body=args.text, thread_root_id=args.thread_root_id
    )
    await _audit_write(
        call,
        workspace_id=access.conversation.workspace_id,
        target_type="conversation",
        target_id=access.conversation.id,
        message_id=message.id,
    )
    [posted] = await _messages(
        call, [await messages.serialize_one(call.session, message, call.principal)]
    )
    return Outcome({"message": posted}, f"Posted: {_message_line(posted)}")
