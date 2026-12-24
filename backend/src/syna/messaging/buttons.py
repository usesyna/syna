"""Buttons under a message of a bot: Approve, Reject.

A bot posts a message with up to five buttons (``buttons`` of ``POST
/conversations/{id}/messages``). Any person of the workspace who can write in the conversation,
at a browser session and not a guest, presses one (``POST /messages/{id}/button``): the first
press answers for everyone. The message then shows who chose what, no other press is accepted
(409 ``button.answered``), and the bot receives the realtime event ``button.pressed`` (also at
its address, ``syna.messaging.outgoing``)::

    {"conversation_id", "thread_root_id", "message_id", "button_id", "label", "user_id", "at"}

Whoever pressed is a person who reads the conversation, nothing more: a bot that does something
that matters checks who they are first.
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import realtime
from syna.errors import ApiError
from syna.messaging import bots, guests, messages, throttle
from syna.messaging.access import ConversationAccess
from syna.messaging.integration_models import Bot, ConversationBot
from syna.messaging.models import Message
from syna.messaging.schemas import MessageButton


def of_bot(access: ConversationAccess, items: Sequence[MessageButton]) -> dict[str, Any] | None:
    """The buttons to keep with a new message; only a bot, which can hear them, puts any."""
    if not items:
        return None
    if not access.is_bot:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "button.bots_only",
            "Only a bot can put buttons under a message",
        )
    if len({item.id for item in items}) < len(items):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "button.same_id",
            "Each button needs an id of its own",
        )
    return {"items": [item.model_dump() for item in items], "chosen": None}


async def press(
    session: AsyncSession, access: ConversationAccess, message: Message, button_id: str
) -> None:
    if await guests.is_guest(session, access.conversation.workspace_id, access.user_id):
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "button.not_for_guests",
            "Only the people of the workspace can answer this message",
        )
    throttle.admit(throttle.posts, access.user_id)
    # Under the lock of the message: of two presses at once, one is the first.
    await messages.lock_for_answer(session, access, message)
    asked = message.buttons
    button = next(
        (item for item in asked["items"] if item["id"] == button_id) if asked else (), None
    )
    if asked is None or button is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "button.not_found", "Button not found")
    if asked["chosen"] is not None:
        raise ApiError(
            status.HTTP_409_CONFLICT, "button.answered", "Someone already answered this message"
        )
    bot = await session.scalar(
        select(Bot)
        .join(ConversationBot, ConversationBot.bot_id == Bot.id)
        .where(
            Bot.user_id == message.author_id,
            Bot.deactivated_at.is_(None),
            ConversationBot.conversation_id == message.conversation_id,
        )
    )
    if bot is None:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "button.bot_gone",
            "This bot is no longer in the conversation: nobody would hear the answer",
        )
    now = datetime.now(UTC)
    message.buttons = {
        **asked,
        "chosen": {"id": button_id, "user_id": str(access.user_id), "at": now.isoformat()},
    }
    await session.flush()
    await messages.publish_update(session, access.conversation, message)
    await realtime.publish(
        session,
        "button.pressed",
        {
            "conversation_id": message.conversation_id,
            "thread_root_id": message.thread_root_id,
            "message_id": message.id,
            "button_id": button_id,
            "label": button["label"],
            "user_id": access.user_id,
            "at": now,
        },
        bots.to_bot(bot),
    )
