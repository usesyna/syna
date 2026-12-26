"""Bots: accounts of a workspace that take part in some conversations.

A bot is created and managed by the admins of one workspace. It acts through
an account of kind ``bot`` (``syna.auth.models.UserKind``) that has no
password, no session and no workspace membership, and through tokens of that
account (personal access tokens, hashed, shown once, rotatable, revocable).

What a bot reaches
------------------
Only what it is given, nothing by role:

* the conversations it was added to (:class:`~syna.messaging.integration_models.ConversationBot`),
  by a manager of the channel or a workspace admin who can read it, or, for a
  direct or group conversation, by one of its participants. In them it reads
  the history, threads, pins and files, and posts, replies, edits and deletes
  its own messages, reacts and uploads files, through the messaging API;
* its own identity (``GET /bots/me``), the display name of a member of one of
  its conversations (``GET /bots/me/users/{user_id}``; anyone else, existing or
  not, answers the same 404 ``user.not_found``) and the instance description.

Every other route answers 401 ``bot.not_allowed`` to a bot token
(``syna.auth.principal.allow_bots``): pages, memory, search, answers, member
lists, its conversations' read state. Its messages carry ``author_kind``
``bot`` and are untrusted input for anything derived from them.

A bot receives the events of its conversations on the realtime stream
(``GET /api/v1/realtime`` with ``Authorization: Bearer <token>``, the same
frames, cursor and replay as people) or as signed requests
(``syna.messaging.outgoing``). Deactivating the bot or revoking a token closes
its streams at once (close code ``4401``).

Rate limits: a bot posts as many messages per minute as a person
(``messaging.throttle``) and makes at most :data:`REQUESTS_PER_MINUTE`
requests to its conversations (429 ``messaging.rate_limited``).

Realtime events (``syna.realtime``), to the readers of the conversation and
the bots in it: ``bot.added`` ``{"conversation_id", "bot"}`` with the
:class:`~syna.messaging.integration_schemas.BotProfile`, and ``bot.removed``
``{"conversation_id", "bot_id"}``, also sent to the bot removed.
"""

import uuid
from collections.abc import Collection
from datetime import UTC, datetime

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions, realtime
from syna.auth.models import PersonalAccessToken, User, UserKind
from syna.auth.token_locks import lock_token_owner_for_change, lock_tokens_for_change
from syna.errors import ApiError, raise_on_unique
from syna.messaging import throttle
from syna.messaging.access import ConversationAccess, active_conversation, recipients
from syna.messaging.integration_models import Bot, ConversationBot
from syna.messaging.integration_schemas import (
    BotCreate,
    BotOut,
    BotProfile,
    BotTokenOut,
    BotUpdate,
)
from syna.messaging.models import Conversation, ConversationKind, ConversationMember
from syna.permissions import Principal, Role, WorkspaceAccess
from syna.ratelimit import RateLimiter
from syna.realtime.publishing import notify
from syna.security import PAT_PREFIX, hash_token, new_token

# Requests a bot makes to its conversations, per minute.
REQUESTS_PER_MINUTE = 600
requests = RateLimiter(limit=REQUESTS_PER_MINUTE, window=60.0)

# Tokens one bot may hold at a time.
MAX_TOKENS = 10

_BOT_EMAIL_DOMAIN = "bots.syna.invalid"


def _not_found() -> ApiError:
    return ApiError(status.HTTP_404_NOT_FOUND, "bot.not_found", "Bot not found")


def _name_taken() -> ApiError:
    return ApiError(
        status.HTTP_409_CONFLICT,
        "bot.name_taken",
        "Another bot of this workspace has this name",
    )


def _inactive() -> ApiError:
    return ApiError(status.HTTP_409_CONFLICT, "bot.inactive", "This bot is deactivated")


# --- Profiles ---------------------------------------------------------------


def profile(bot: Bot) -> BotProfile:
    return BotProfile(
        id=bot.id,
        user_id=bot.user_id,
        workspace_id=bot.workspace_id,
        name=bot.name,
        description=bot.description,
        avatar=bot.avatar,
        active=bot.deactivated_at is None,
        is_agent=bot.is_agent or bot.was_agent,
    )


def bot_out(bot: Bot) -> BotOut:
    return BotOut(
        **profile(bot).model_dump(),
        installed_by_id=bot.installed_by_id,
        created_at=bot.created_at,
        deactivated_at=bot.deactivated_at,
    )


async def _emit(session: AsyncSession, action: str, bot: Bot, **metadata: object) -> None:
    """Record an admin action on a bot: never a secret or a token."""
    await events.emit(
        session,
        action,
        workspace_id=bot.workspace_id,
        target_type="bot",
        target_id=bot.id,
        metadata={"name": bot.name, **metadata},
    )


async def _close_streams(session: AsyncSession, bot: Bot) -> None:
    """Have every API process check the streams of the bot again once this commits."""
    await notify(session, {"k": "sessions", "user_id": bot.user_id})


# --- Administration ---------------------------------------------------------


async def list_bots(session: AsyncSession, workspace_id: uuid.UUID) -> list[Bot]:
    rows = await session.scalars(
        select(Bot).where(Bot.workspace_id == workspace_id).order_by(Bot.name, Bot.id)
    )
    return list(rows)


async def get_bot(session: AsyncSession, bot_id: uuid.UUID, *, lock: bool = False) -> Bot | None:
    stmt = select(Bot).where(Bot.id == bot_id)
    return await session.scalar(stmt.with_for_update() if lock else stmt)


async def require_admin(
    session: AsyncSession, principal: Principal, bot_id: uuid.UUID, *, lock: bool = False
) -> Bot:
    """The bot, for an admin of its workspace: 404 when the caller is not in the workspace,
    403 when they do not administer it."""
    bot = await get_bot(session, bot_id, lock=lock)
    access = (
        await permissions.get_workspace_access(session, principal, bot.workspace_id)
        if bot
        else None
    )
    if bot is None or access is None:
        raise _not_found()
    permissions.ensure_role(access, Role.ADMIN)
    if bot.is_agent or bot.was_agent:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "bot.is_agent",
            "This is the account of an agent: change it from the agents of the workspace",
        )
    return bot


async def create_bot(session: AsyncSession, access: WorkspaceAccess, payload: BotCreate) -> Bot:
    """Install a bot in the workspace. It has no token and is in no conversation yet."""
    account = User(
        email=f"bot-{uuid.uuid4().hex}@{_BOT_EMAIL_DOMAIN}",
        name=payload.name,
        password_hash=None,
        kind=UserKind.BOT,
    )
    session.add(account)
    await session.flush()
    bot = Bot(
        workspace_id=access.workspace_id,
        user_id=account.id,
        name=payload.name,
        description=payload.description,
        avatar=payload.avatar,
        installed_by_id=access.user_id,
    )
    session.add(bot)
    with raise_on_unique({"uq_bots_workspace_id_name": _name_taken}):
        await session.flush()
    await session.refresh(bot)
    await _emit(session, "bot.create", bot)
    return bot


async def update_bot(session: AsyncSession, bot: Bot, payload: BotUpdate) -> None:
    changes = payload.model_dump(exclude_unset=True, exclude_none=True)
    changed = [field for field, value in changes.items() if getattr(bot, field) != value]
    if not changed:
        return
    for field in changed:
        setattr(bot, field, changes[field])
    if "name" in changed:
        account = await session.get_one(User, bot.user_id)
        account.name = bot.name
    with raise_on_unique({"uq_bots_workspace_id_name": _name_taken}):
        await session.flush()
    await _emit(session, "bot.update", bot, changed=changed)


async def set_active(session: AsyncSession, principal: Principal, bot: Bot, active: bool) -> None:
    """Deactivate a bot (its tokens stop working and its streams close at once) or bring
    it back. Its conversations and tokens are kept.

    Bringing it back gives it its conversations again, private ones included: a browser
    session only.
    """
    if active:
        permissions.ensure_browser_session(principal)
    if (bot.deactivated_at is None) == active:
        return
    if not active:
        await lock_token_owner_for_change(session, bot.user_id)
    account = await session.get_one(User, bot.user_id, with_for_update=True)
    account.is_active = active
    bot.deactivated_at = None if active else datetime.now(UTC)
    await session.flush()
    await _emit(session, "bot.reactivate" if active else "bot.deactivate", bot)
    if not active:
        await _close_streams(session, bot)


async def retire_agent(session: AsyncSession, principal: Principal, bot: Bot) -> None:
    """The agent of this account was deleted: it leaves its channels and never comes back."""
    bot.was_agent = True
    links = await session.execute(
        select(ConversationBot, Conversation)
        .join(Conversation, Conversation.id == ConversationBot.conversation_id)
        .where(ConversationBot.bot_id == bot.id)
    )
    for link, conversation in links.all():
        await _leave(session, conversation, link, bot)
    await set_active(session, principal, bot, False)


# --- Tokens -----------------------------------------------------------------


async def list_tokens(session: AsyncSession, bot: Bot) -> list[PersonalAccessToken]:
    rows = await session.scalars(
        select(PersonalAccessToken)
        .where(PersonalAccessToken.user_id == bot.user_id)
        .order_by(PersonalAccessToken.created_at.desc(), PersonalAccessToken.id)
    )
    return list(rows)


def token_out(token: PersonalAccessToken) -> BotTokenOut:
    return BotTokenOut(
        id=token.id,
        name=token.name,
        expires_at=token.expires_at,
        last_used_at=token.last_used_at,
        created_at=token.created_at,
    )


async def create_token(
    session: AsyncSession, bot: Bot, *, name: str, expires_at: datetime | None
) -> tuple[PersonalAccessToken, str]:
    """A token of the bot's account, bound to its workspace. Returns its plain value once."""
    if bot.deactivated_at is not None:
        raise _inactive()
    if expires_at is not None and expires_at <= datetime.now(UTC):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "token.expiry_in_past",
            "The expiry must be in the future",
        )
    if len(await list_tokens(session, bot)) >= MAX_TOKENS:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "bot.too_many_tokens",
            "This bot has too many tokens: revoke one first",
            params={"max": MAX_TOKENS},
        )
    value = new_token(PAT_PREFIX)
    token = PersonalAccessToken(
        user_id=bot.user_id,
        name=name,
        token_hash=hash_token(value),
        workspace_id=bot.workspace_id,
        read_only=False,
        expires_at=expires_at,
        # What a bot reaches is decided by its conversations, not by this option.
        include_conversations=True,
    )
    session.add(token)
    await session.flush()
    await _emit(session, "bot_token.create", bot, token_id=token.id, token_name=name)
    return token, value


async def _lock_token(session: AsyncSession, bot: Bot, token_id: uuid.UUID) -> PersonalAccessToken:
    token = (
        await lock_tokens_for_change(
            session,
            select(PersonalAccessToken).where(
                PersonalAccessToken.id == token_id, PersonalAccessToken.user_id == bot.user_id
            ),
        )
    ).one_or_none()
    if token is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "token.not_found", "Token not found")
    return token


async def rotate_token(
    session: AsyncSession, bot: Bot, token_id: uuid.UUID
) -> tuple[PersonalAccessToken, str]:
    """Give a token a new value: the previous one stops working at once."""
    if bot.deactivated_at is not None:
        raise _inactive()
    token = await _lock_token(session, bot, token_id)
    value = new_token(PAT_PREFIX)
    token.token_hash = hash_token(value)
    token.last_used_at = None
    await session.flush()
    await _emit(session, "bot_token.rotate", bot, token_id=token.id, token_name=token.name)
    await _close_streams(session, bot)
    return token, value


async def revoke_token(session: AsyncSession, bot: Bot, token_id: uuid.UUID) -> None:
    token = await _lock_token(session, bot, token_id)
    await session.delete(token)
    await session.flush()
    await _emit(session, "bot_token.revoke", bot, token_id=token_id, token_name=token.name)
    await _close_streams(session, bot)


# --- What the bot reaches ---------------------------------------------------


async def bot_of(session: AsyncSession, principal: Principal) -> Bot:
    """The active bot of a bot token."""
    bot = await session.scalar(
        select(Bot).where(
            Bot.user_id == principal.user_id,
            Bot.deactivated_at.is_(None),
            permissions.active_workspace(Bot.workspace_id),
        )
    )
    if bot is None:
        raise _not_found()
    return bot


async def bot_access(
    session: AsyncSession, principal: Principal, conversation_id: uuid.UUID
) -> ConversationAccess | None:
    """A conversation the bot was added to; None otherwise. Counts one request of the bot."""
    throttle.admit(requests, principal.user_id)
    conversation = await session.scalar(
        select(Conversation)
        .join(ConversationBot, ConversationBot.conversation_id == Conversation.id)
        .join(Bot, Bot.id == ConversationBot.bot_id)
        .where(
            Conversation.id == conversation_id,
            active_conversation(Conversation.id),
            Bot.user_id == principal.user_id,
            Bot.deactivated_at.is_(None),
        )
    )
    if conversation is None:
        return None
    if principal.workspace_id is not None and conversation.workspace_id != principal.workspace_id:
        return None
    return ConversationAccess(conversation, principal.user_id, None, None, None, is_bot=True)


async def agent_access(
    session: AsyncSession, access: ConversationAccess, account_id: uuid.UUID
) -> ConversationAccess:
    """The conversation of ``access`` as the agent with this account posts in it: refused
    unless the agent was added to it (``syna.agents``)."""
    if account_id not in await bot_readers(session, access.conversation.id, [account_id]):
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "agent.not_in_conversation",
            "This agent was not added to the conversation",
        )
    return ConversationAccess(access.conversation, account_id, None, None, None, is_bot=True)


async def bot_readers(
    session: AsyncSession, conversation_id: uuid.UUID, user_ids: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """The accounts among ``user_ids`` of the active bots in the conversation."""
    if not user_ids:
        return set()
    rows = await session.scalars(
        select(Bot.user_id)
        .join(ConversationBot, ConversationBot.bot_id == Bot.id)
        .where(
            ConversationBot.conversation_id == conversation_id,
            active_conversation(ConversationBot.conversation_id),
            Bot.deactivated_at.is_(None),
            Bot.user_id.in_(user_ids),
        )
    )
    return set(rows)


async def member_name(session: AsyncSession, bot: Bot, user_id: uuid.UUID) -> str:
    """The name of a member of a conversation the bot is in; 404 ``user.not_found`` for
    anyone else, whether they exist or not. Counts one request of the bot."""
    throttle.admit(requests, bot.user_id)
    name = await session.scalar(
        select(User.name)
        .join(ConversationMember, ConversationMember.user_id == User.id)
        .join(
            ConversationBot, ConversationBot.conversation_id == ConversationMember.conversation_id
        )
        .where(
            ConversationBot.bot_id == bot.id,
            User.id == user_id,
            active_conversation(ConversationBot.conversation_id),
        )
        .limit(1)
    )
    if name is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "user.not_found", "Unknown user")
    return name


async def conversations_of(session: AsyncSession, bot: Bot) -> list[Conversation]:
    rows = await session.scalars(
        select(Conversation)
        .join(ConversationBot, ConversationBot.conversation_id == Conversation.id)
        .where(ConversationBot.bot_id == bot.id, active_conversation(Conversation.id))
        .order_by(Conversation.last_message_at.desc().nulls_last(), Conversation.id)
    )
    return list(rows)


# --- Bots in a conversation -------------------------------------------------


def _require_can_add(access: ConversationAccess) -> None:
    """Channel managers and admins who read it; for a direct conversation, its participants."""
    conversation = access.conversation
    if access.is_bot:
        allowed = False
    elif conversation.kind is ConversationKind.CHANNEL:
        allowed = access.can_manage
    else:
        allowed = access.member is not None
    if not allowed:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "conversation.manager_required",
            "Only a manager of the channel, or a participant of a direct conversation, can "
            "add or remove bots",
        )


async def _conversation_bot(
    session: AsyncSession, conversation: Conversation, bot_id: uuid.UUID
) -> ConversationBot | None:
    return await session.scalar(
        select(ConversationBot).where(
            ConversationBot.conversation_id == conversation.id, ConversationBot.bot_id == bot_id
        )
    )


async def _emit_membership(
    session: AsyncSession, conversation: Conversation, action: str, bot: Bot
) -> None:
    """Channels are audited like their members; direct conversations reach subscribers only."""
    await events.emit(
        session,
        action,
        workspace_id=conversation.workspace_id,
        target_type="conversation",
        target_id=conversation.id,
        metadata={
            "kind": conversation.kind,
            "is_private": conversation.is_private,
            "bot_id": bot.id,
            "bot_user_id": bot.user_id,
        },
        audit=conversation.kind is ConversationKind.CHANNEL,
    )


async def list_in_conversation(session: AsyncSession, conversation: Conversation) -> list[Bot]:
    rows = await session.scalars(
        select(Bot)
        .join(ConversationBot, ConversationBot.bot_id == Bot.id)
        .where(ConversationBot.conversation_id == conversation.id)
        .order_by(Bot.name, Bot.id)
    )
    return list(rows)


async def add_to_conversation(
    session: AsyncSession, principal: Principal, access: ConversationAccess, bot_id: uuid.UUID
) -> Bot:
    """Add a bot of the workspace to the conversation. Adding it twice changes nothing.

    The bot reads the whole history from then on, and whoever holds its token with it:
    a grant in any conversation, public channels included. A browser session only.
    """
    conversation = access.conversation
    _require_can_add(access)
    permissions.ensure_browser_session(principal)
    if conversation.archived_at is not None:
        raise ApiError(
            status.HTTP_409_CONFLICT, "conversation.archived", "This conversation is archived"
        )
    bot = await get_bot(session, bot_id)
    if bot is None or bot.workspace_id != conversation.workspace_id:
        raise _not_found()
    if bot.deactivated_at is not None:
        raise _inactive()
    if bot.is_agent and conversation.kind is not ConversationKind.CHANNEL:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "agent.channels_only",
            "An agent can only be added to channels",
        )
    if await _conversation_bot(session, conversation, bot.id) is not None:
        return bot
    session.add(
        ConversationBot(
            workspace_id=conversation.workspace_id,
            conversation_id=conversation.id,
            bot_id=bot.id,
            added_by_id=access.user_id,
        )
    )
    with raise_on_unique({"uq_conversation_bots_conversation_id_bot_id": lambda: _already()}):
        await session.flush()
    await _emit_membership(session, conversation, "conversation_bot.add", bot)
    await realtime.publish(
        session,
        "bot.added",
        {"conversation_id": conversation.id, "bot": profile(bot)},
        recipients(conversation),
    )
    return bot


def _already() -> ApiError:
    return ApiError(
        status.HTTP_409_CONFLICT, "bot.already_added", "The bot was added at the same time"
    )


def to_bot(bot: Bot) -> realtime.Recipients:
    """The bot itself, while it is active."""
    return realtime.to_recipients("bot", bot.id, workspace_id=bot.workspace_id)


async def remove_from_conversation(
    session: AsyncSession, access: ConversationAccess, bot_id: uuid.UUID
) -> None:
    conversation = access.conversation
    _require_can_add(access)
    link = await _conversation_bot(session, conversation, bot_id)
    if link is None:
        raise _not_found()
    await _leave(session, conversation, link, await session.get_one(Bot, bot_id))


async def _leave(
    session: AsyncSession, conversation: Conversation, link: ConversationBot, bot: Bot
) -> None:
    await session.delete(link)
    await session.flush()
    await _emit_membership(session, conversation, "conversation_bot.remove", bot)
    removed = {"conversation_id": conversation.id, "bot_id": bot.id}
    await realtime.publish(session, "bot.removed", removed, recipients(conversation))
    # No longer among the readers: told directly.
    await realtime.publish(session, "bot.removed", removed, to_bot(bot))


async def _resolve_bot(
    session: AsyncSession, target: realtime.Recipients, user_ids: Collection[uuid.UUID]
) -> Collection[uuid.UUID]:
    account = await session.scalar(
        select(Bot.user_id).where(Bot.id == target.id, Bot.deactivated_at.is_(None))
    )
    return {account} & set(user_ids) if account is not None else ()


realtime.register_recipients("bot", _resolve_bot)
