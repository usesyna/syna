"""Team conversations of the sample company, through the messaging services.

Channels of several projects (one private, one at the Confidential level), a direct
conversation, a bot that posts release notices and a scheduled message. They are
written by the people of the sample as they would be: members join public channels
by posting (with no line about it in the history), mentions and links are references
(``[[user:<id>]]``, ``[[page:<id>]]``, ``[[memory:<id>]]``) that each reader resolves
with their own access.

Messages are given a time in the past, as the comments of the sample are: the
service stamps them with the present, and they are moved back afterwards in the
order of the data (which must be chronological).
"""

import re
import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select

from syna import permissions
from syna.errors import ApiError
from syna.messaging import bots, conversations, messages, scheduled
from syna.messaging.access import ConversationAccess, require_access
from syna.messaging.integration_models import Bot
from syna.messaging.integration_schemas import BotCreate
from syna.messaging.models import Conversation, ConversationMember, Message
from syna.messaging.schemas import ChannelCreate
from syna.sample.content import SampleContext, once
from syna.sample.embeds import titles_of
from syna.workspaces.models import Role

type Json = dict[str, Any]

_MARKER = re.compile(r"\{\{(mention|page|memory):([a-z0-9-]+)\}\}")


def _text(context: SampleContext, text: str) -> str:
    """The text of a message with its markers turned into references.

    A page or item this workspace lacks is written as its title, plain.
    """
    titles = titles_of(context)

    def reference(match: re.Match[str]) -> str:
        kind, key = match.groups()
        if kind == "mention":
            return f"[[user:{context.user(key)}]]"
        known = context.pages if kind == "page" else context.items
        if key in known:
            return f"[[{kind}:{known[key]}]]"
        return titles.get(key, key)

    return _MARKER.sub(reference, text.strip())


def _moment(context: SampleContext, spec: Json) -> datetime:
    return context.when(spec["days_ago"], spec.get("at"))


async def _access(
    context: SampleContext, persona: str, conversation_id: uuid.UUID
) -> ConversationAccess:
    """The access of a person of the sample to a conversation, as one of its members.

    They were in their channels all along: whoever writes in a public channel joins it
    first, with no "joined" line dated today in a history that is moved back in time.
    """
    session = context.session
    access = await require_access(session, context.principal(persona), conversation_id)
    if access.member is None:
        await conversations.join(session, access, record=False)
        access = await require_access(session, context.principal(persona), conversation_id)
    return access


async def _post(
    context: SampleContext, conversation: Conversation, bot: Bot | None, specs: list[Json]
) -> None:
    """Post the messages in order, then their reactions and pins, then move them back in time."""
    session = context.session
    sent: list[tuple[Json, Message]] = []
    by_key: dict[str, Message] = {}
    for spec in specs:
        body = _text(context, spec["text"])
        if spec["by"] == "bot":
            if bot is None:
                continue
            access = ConversationAccess(conversation, bot.user_id, None, None, None, is_bot=True)
            message = await messages.post_message(session, access, body=body)
        else:
            access = await _access(context, spec["by"], conversation.id)
            root = by_key[spec["thread"]].id if spec.get("thread") else None
            message = await messages.post_message(session, access, body=body, thread_root_id=root)
        sent.append((spec, message))
        if spec.get("key"):
            by_key[spec["key"]] = message
    for spec, message in sent:
        for emoji, people in spec.get("reactions", {}).items():
            for persona in people:
                access = await _access(context, persona, conversation.id)
                await messages.set_reaction(session, access, message, emoji, present=True)
        if spec.get("pin"):
            access = await _access(context, spec["by"], conversation.id)
            await messages.set_pinned(session, access, message, True)
    await _back_date(context, conversation, sent)


async def _back_date(
    context: SampleContext, conversation: Conversation, sent: list[tuple[Json, Message]]
) -> None:
    session = context.session
    if not sent:
        return
    moments = [_moment(context, spec) for spec, _ in sent]
    assert moments == sorted(moments), "The messages of the data are not in order"
    last_reply: dict[uuid.UUID, datetime] = {}
    for (_spec, message), moment in zip(sent, moments, strict=True):
        message.created_at = moment
        if message.pinned_at is not None:
            message.pinned_at = moment + timedelta(minutes=20)
        if message.thread_root_id is not None:
            last_reply[message.thread_root_id] = moment
    for _spec, message in sent:
        if message.id in last_reply:
            message.last_reply_at = last_reply[message.id]
    top_level = [
        moment
        for (_, message), moment in zip(sent, moments, strict=True)
        if message.thread_root_id is None or message.broadcast
    ]
    conversation.last_message_at = max(top_level)
    opened = moments[0] - timedelta(hours=3)
    conversation.created_at = opened
    for member in await session.scalars(
        select(ConversationMember).where(ConversationMember.conversation_id == conversation.id)
    ):
        member.created_at = opened
    await session.flush()


async def _bot(context: SampleContext, spec: Json) -> Bot | None:
    """The bot that posts in a channel: made once, and never made again once removed."""
    session = context.session
    key = f"bot:{spec['key']}"
    known = context.known(key)
    if known is not None:
        context.report.append(("exists", "bot", spec["name"], ""))
        return await bots.get_bot(session, known)
    taken = await session.scalar(
        select(Bot.id).where(Bot.workspace_id == context.workspace.id, Bot.name == spec["name"])
    )
    if taken is not None:
        context.report.append(("skipped", "bot", spec["name"], "a bot with this name exists"))
        return None
    owner = await permissions.require_workspace_access(
        session, context.principal("admin"), context.workspace.id, Role.OWNER
    )
    bot = await bots.create_bot(
        session,
        owner,
        BotCreate(name=spec["name"], description=spec.get("description", ""), avatar="🚀"),
    )
    context.parts[key] = str(bot.id)
    context.report.append(("added", "bot", spec["name"], ""))
    return bot


async def _channel(context: SampleContext, spec: Json) -> uuid.UUID:
    session = context.session
    persona = spec["by"]
    principal = context.principal(persona)
    created = await conversations.create_channel(
        session,
        principal,
        await context.access(persona, spec["project"]),
        ChannelCreate(
            name=spec["name"],
            topic=spec.get("topic", ""),
            description=spec.get("description", ""),
            is_private=spec.get("private", False),
            level_rank=spec.get("level"),
        ),
    )
    conversation = created.conversation
    for member in spec.get("members", []):
        if context.user(member) != context.user(persona):
            await conversations.set_member(
                session, principal, created, context.user(member), is_manager=False, record=False
            )
    bot = await _bot(context, spec["bot"]) if spec.get("bot") else None
    if bot is not None:
        await bots.add_to_conversation(session, principal, created, bot.id)
    await _post(context, conversation, bot, spec["messages"])
    return conversation.id


async def _direct(context: SampleContext, spec: Json) -> uuid.UUID:
    session = context.session
    first, second = spec["between"]
    people = [context.user(first), context.user(second)]
    if people[0] == people[1]:
        raise ApiError(409, "sample.people_missing", "The two people of the conversation are one")
    existing = await session.scalar(
        select(Conversation.id).where(
            Conversation.workspace_id == context.workspace.id,
            Conversation.direct_key == conversations.direct_key(people),
        )
    )
    if existing is not None:
        raise ApiError(409, "sample.conversation_exists", "They already have a conversation")
    principal = context.principal(first)
    opened, _ = await conversations.open_direct(
        session,
        principal,
        await permissions.require_workspace_access(
            session, principal, context.workspace.id, Role.VIEWER
        ),
        [people[1]],
    )
    await _post(context, opened.conversation, None, spec["messages"])
    return opened.conversation.id


async def _scheduled(context: SampleContext, spec: Json) -> uuid.UUID:
    channel_id = context.known(f"channel:{spec['channel']}")
    if channel_id is None:
        raise ApiError(404, "sample.channel_missing", "The channel of the message is not there")
    access = await _access(context, spec["by"], channel_id)
    send_at = (context.now + timedelta(days=spec.get("in_days", 1))).replace(
        hour=int(spec["at"][:2]), minute=int(spec["at"][3:]), second=0, microsecond=0
    )
    row = await scheduled.create(
        context.session,
        context.principal(spec["by"]),
        access,
        scheduled.ScheduledCreate(body=_text(context, spec["text"]), send_at=send_at),
    )
    return row.id


async def add_channels(context: SampleContext) -> None:
    data = context.data["channels"]
    for spec in data["channels"]:
        await once(
            context,
            f"channel:{spec['key']}",
            "channel",
            f"#{spec['name']}",
            lambda spec=spec: _channel(context, spec),
            projects=[spec["project"]],
        )
    for spec in data["direct"]:
        await once(
            context,
            f"direct:{spec['key']}",
            "conversation",
            " and ".join(context.data["workspace"]["people"][p]["name"] for p in spec["between"]),
            lambda spec=spec: _direct(context, spec),
        )
    for spec in data["scheduled"]:
        await once(
            context,
            f"scheduled:{spec['key']}",
            "scheduled message",
            f"{spec['text'][:40].rstrip()}...",
            lambda spec=spec: _scheduled(context, spec),
        )
