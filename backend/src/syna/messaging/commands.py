"""Slash commands: what bots offer in the composer, and the answers they give.

A bot registers its commands (``PUT /bots/me/commands``): a name, a
description and an argument hint. Names are unique in the workspace, follow
:data:`NAME_PATTERN`, and :data:`RESERVED` names are refused.

Invoking
--------
The composer offers the commands of the bots in the conversation
(``GET /conversations/{id}/commands``). When a person sends ``/name args``,
the client calls ``POST /conversations/{id}/commands`` with the text instead
of posting it; ``POST /conversations/{id}/messages`` never interprets a
leading slash. Nothing is posted in the conversation:

* an unknown name answers 404 ``command.unknown``: offer to send the text as
  a message;
* a command whose bot is not in the conversation answers 409
  ``command.bot_not_member`` (409 ``bot.inactive`` when it was deactivated);
* otherwise the bot receives the realtime event ``command.invoked`` (on its
  stream and at its events address) with ``{"invocation_id", "command",
  "arguments", "conversation_id", "thread_root_id", "user_id",
  "response_handle", "expires_at"}``.

Answering
---------
With the response handle, within :data:`HANDLE_LIFETIME` and once, the bot
calls ``POST /commands/responses``:

* ``visibility: "ephemeral"``: only the person who invoked the command sees
  the answer, on their realtime stream (``message.ephemeral`` ``{"conversation_id",
  "thread_root_id", "invocation_id", "command", "bot", "body", "at"}``), and
  only while they can read the conversation. It is never stored: not in the
  history, not in the replay log of the stream, not in the memory or search.
  A client that is not connected then never sees it.
* ``visibility: "conversation"``: a message of the bot in the conversation,
  in the thread the command was invoked from.

A handle is refused (404 ``command.handle_invalid``) when it is unknown,
expired, or belongs to another bot, and answers 409 ``command.handle_used``
the second time.
"""

import re
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import status
from pydantic_core import to_jsonable_python
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, jobs, realtime
from syna.db import SessionLocal
from syna.errors import ApiError, raise_on_unique
from syna.messaging import bots, messages, throttle
from syna.messaging.access import ConversationAccess, readers
from syna.messaging.integration_models import Bot, BotCommand, CommandInvocation, ConversationBot
from syna.messaging.integration_schemas import (
    CommandIn,
    CommandInvoked,
    CommandOut,
    CommandResponse,
    ConversationCommandOut,
)
from syna.messaging.models import Conversation, Message
from syna.permissions import Principal
from syna.security import hash_token, new_token

NAME_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,31}$"
RESERVED = frozenset(
    {
        "away",
        "help",
        "invite",
        "join",
        "leave",
        "me",
        "mute",
        "remove",
        "search",
        "shrug",
        "status",
        "syna",
        "topic",
    }
)
MAX_COMMANDS = 25
HANDLE_LIFETIME = timedelta(minutes=15)
HANDLE_PREFIX = "syna_cmd_"
MAX_ARGUMENTS = 4000
# An ephemeral answer travels in a notification, which has to stay small.
MAX_EPHEMERAL_BYTES = 6000

_INVOCATION = re.compile(r"^/(\S+)(?:\s+(.*))?$", re.DOTALL)


def _unknown(name: str) -> ApiError:
    return ApiError(
        status.HTTP_404_NOT_FOUND,
        "command.unknown",
        f"There is no /{name} command here: send it as a message instead?",
        params={"name": name},
    )


def _invalid_handle() -> ApiError:
    return ApiError(
        status.HTTP_404_NOT_FOUND,
        "command.handle_invalid",
        "This response handle is unknown or has expired",
    )


def command_out(command: BotCommand) -> CommandOut:
    return CommandOut(
        name=command.name,
        description=command.description,
        argument_hint=command.argument_hint,
    )


# --- Registration -----------------------------------------------------------


async def list_commands(session: AsyncSession, bot: Bot) -> list[BotCommand]:
    rows = await session.scalars(
        select(BotCommand).where(BotCommand.bot_id == bot.id).order_by(BotCommand.name)
    )
    return list(rows)


async def replace_commands(session: AsyncSession, bot: Bot, wanted: list[CommandIn]) -> None:
    """Make the bot's commands exactly ``wanted``."""
    names = [command.name for command in wanted]
    if len(set(names)) != len(names):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "command.duplicate",
            "Each command needs its own name",
        )
    reserved = sorted(set(names) & RESERVED)
    if reserved:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "command.reserved",
            f"/{reserved[0]} is reserved by Syna",
            params={"name": reserved[0]},
        )
    taken = await session.scalar(
        select(BotCommand.name).where(
            BotCommand.workspace_id == bot.workspace_id,
            BotCommand.bot_id != bot.id,
            BotCommand.name.in_(names),
        )
    )
    if taken is not None:
        raise _taken(taken)
    await session.execute(delete(BotCommand).where(BotCommand.bot_id == bot.id))
    for command in wanted:
        session.add(
            BotCommand(
                workspace_id=bot.workspace_id,
                bot_id=bot.id,
                name=command.name,
                description=command.description,
                argument_hint=command.argument_hint,
            )
        )
    with raise_on_unique({"uq_bot_commands_workspace_id_name": lambda: _taken(None)}):
        await session.flush()
    await events.emit(
        session,
        "bot.commands_update",
        workspace_id=bot.workspace_id,
        target_type="bot",
        target_id=bot.id,
        metadata={"names": sorted(names)},
    )


def _taken(name: str | None) -> ApiError:
    return ApiError(
        status.HTTP_409_CONFLICT,
        "command.name_taken",
        f"Another bot of this workspace has the command /{name}"
        if name
        else "Another bot of this workspace registered one of these commands",
        params={"name": name} if name else {},
    )


async def available(
    session: AsyncSession, conversation: Conversation
) -> list[ConversationCommandOut]:
    """The commands of the active bots in the conversation, for the composer."""
    rows = await session.execute(
        select(BotCommand, Bot)
        .join(Bot, Bot.id == BotCommand.bot_id)
        .join(ConversationBot, ConversationBot.bot_id == Bot.id)
        .where(ConversationBot.conversation_id == conversation.id, Bot.deactivated_at.is_(None))
        .order_by(BotCommand.name)
    )
    return [
        ConversationCommandOut(**command_out(command).model_dump(), bot=bots.profile(bot))
        for command, bot in rows.all()
    ]


# --- Invoking ---------------------------------------------------------------


def parse(text: str) -> tuple[str, str]:
    """``(name, arguments)`` of ``/name arguments``."""
    match = _INVOCATION.match(text.strip())
    if match is None:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "command.invalid",
            "A command starts with / followed by its name",
        )
    name, arguments = match.group(1).lower(), (match.group(2) or "").strip()
    if len(arguments) > MAX_ARGUMENTS:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "command.arguments_too_long",
            "The arguments of a command are too long",
            params={"max": MAX_ARGUMENTS},
        )
    return name, arguments


async def invoke(
    session: AsyncSession,
    access: ConversationAccess,
    text: str,
    *,
    thread_root_id: uuid.UUID | None = None,
) -> CommandInvoked:
    """Hand a command to its bot. Nothing is posted in the conversation."""
    conversation = access.conversation
    if conversation.archived_at is not None:
        raise ApiError(
            status.HTTP_409_CONFLICT, "conversation.archived", "This conversation is archived"
        )
    throttle.admit(throttle.posts, access.user_id)
    name, arguments = parse(text)
    bot = await session.scalar(
        select(Bot)
        .join(BotCommand, BotCommand.bot_id == Bot.id)
        .where(BotCommand.workspace_id == conversation.workspace_id, BotCommand.name == name)
    )
    if bot is None:
        raise _unknown(name)
    if bot.deactivated_at is not None:
        raise ApiError(status.HTTP_409_CONFLICT, "bot.inactive", "This bot is deactivated")
    member = await session.scalar(
        select(ConversationBot.id).where(
            ConversationBot.conversation_id == conversation.id, ConversationBot.bot_id == bot.id
        )
    )
    if member is None:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "command.bot_not_member",
            f"{bot.name} is not in this conversation: add it to use /{name}",
            params={"name": name, "bot_id": bot.id},
        )
    root_id = None
    if thread_root_id is not None:
        root = await session.scalar(
            select(Message).where(
                Message.id == thread_root_id, Message.conversation_id == conversation.id
            )
        )
        if root is None or (root.deleted_at is not None and root.reply_count == 0):
            raise ApiError(
                status.HTTP_404_NOT_FOUND, "message.thread_not_found", "Thread not found"
            )
        root_id = root.thread_root_id or root.id
    handle = new_token(HANDLE_PREFIX)
    expires_at = datetime.now(UTC) + HANDLE_LIFETIME
    invocation = CommandInvocation(
        bot_id=bot.id,
        conversation_id=conversation.id,
        thread_root_id=root_id,
        user_id=access.user_id,
        command=name,
        handle_hash=hash_token(handle),
        expires_at=expires_at,
    )
    session.add(invocation)
    await session.flush()
    await realtime.publish(
        session,
        "command.invoked",
        {
            "invocation_id": invocation.id,
            "command": name,
            "arguments": arguments,
            "conversation_id": conversation.id,
            "thread_root_id": root_id,
            "user_id": access.user_id,
            "response_handle": handle,
            "expires_at": expires_at,
        },
        bots.to_bot(bot),
        # Forgotten once answered: the handle is not replayed after it was used.
        subject=_subject(invocation.id),
    )
    return CommandInvoked(
        invocation_id=invocation.id, command=name, bot=bots.profile(bot), expires_at=expires_at
    )


def _subject(invocation_id: uuid.UUID) -> str:
    return f"command:{invocation_id}"


# --- Answering --------------------------------------------------------------


async def respond(
    session: AsyncSession, principal: Principal, response: CommandResponse
) -> Message | None:
    """Answer an invocation with its handle; returns the message when one was posted."""
    invocation = await session.scalar(
        select(CommandInvocation)
        .join(Bot, Bot.id == CommandInvocation.bot_id)
        .where(
            CommandInvocation.handle_hash == hash_token(response.handle),
            Bot.user_id == principal.user_id,
            Bot.deactivated_at.is_(None),
        )
        .with_for_update(of=CommandInvocation)
    )
    if invocation is None or invocation.expires_at <= datetime.now(UTC):
        raise _invalid_handle()
    if invocation.used_at is not None:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "command.handle_used",
            "This command was already answered",
        )
    bot = await session.get_one(Bot, invocation.bot_id)
    access = await bots.bot_access(session, principal, invocation.conversation_id)
    if access is None:
        # Removed from the conversation since: as if the handle had expired.
        raise _invalid_handle()
    invocation.used_at = datetime.now(UTC)
    await session.flush()
    await realtime.forget(session, _subject(invocation.id))
    if response.visibility == "conversation":
        return await messages.post_message(
            session, access, body=response.body, thread_root_id=invocation.thread_root_id
        )
    await _answer_invoker(session, access.conversation, bot, invocation, response.body)
    return None


async def _answer_invoker(
    session: AsyncSession,
    conversation: Conversation,
    bot: Bot,
    invocation: CommandInvocation,
    body: str,
) -> None:
    """Send the answer to the person who invoked the command, and to nobody else."""
    body = body.strip()
    if not body:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "message.empty", "The answer has no text"
        )
    data = to_jsonable_python(
        {
            "conversation_id": conversation.id,
            "thread_root_id": invocation.thread_root_id,
            "invocation_id": invocation.id,
            "command": invocation.command,
            "bot": bots.profile(bot),
            "body": body,
            "at": datetime.now(UTC),
        }
    )
    if len(str(data).encode()) > MAX_EPHEMERAL_BYTES:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "command.response_too_large",
            "An answer only the invoker sees must be short: post it in the conversation instead",
            params={"max_bytes": MAX_EPHEMERAL_BYTES},
        )
    if not await readers(session, conversation, [invocation.user_id]):
        return
    await realtime.publish_ephemeral(
        session,
        "message.ephemeral",
        data,
        realtime.to_users([invocation.user_id], workspace_id=conversation.workspace_id),
    )


@jobs.periodic("messaging.purge_command_invocations", cron="41 * * * *")
async def purge_command_invocations() -> None:
    """Forget the invocations whose handle expired a day ago."""
    async with SessionLocal() as session:
        await session.execute(
            delete(CommandInvocation).where(
                CommandInvocation.expires_at < datetime.now(UTC) - timedelta(days=1)
            )
        )
        await session.commit()
