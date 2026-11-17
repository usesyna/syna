"""Bots: their administration, the bots of a conversation, and what a bot sees of itself."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy import select

from syna import permissions
from syna.auth import two_step
from syna.auth.principal import PrincipalDep, SessionPrincipalDep, allow_bots
from syna.db import SessionDep
from syna.errors import declares, responses
from syna.instance import router as instance_routes
from syna.messaging import bots, commands, conversations
from syna.messaging.access import ConversationDep, readable_conversations
from syna.messaging.integration_models import Bot
from syna.messaging.integration_schemas import (
    BotCreate,
    BotOut,
    BotProfile,
    BotSelf,
    BotTokenCreate,
    BotTokenCreated,
    BotTokenOut,
    BotUpdate,
    BotUserName,
)
from syna.messaging.models import Conversation
from syna.messaging.routes import conversations as conversation_routes
from syna.messaging.routes import messages as message_routes
from syna.messaging.schemas import ConversationOut
from syna.permissions import Role, WorkspaceAccess, require_workspace_role

router = APIRouter()

AsWorkspaceMember = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.VIEWER))]
AsWorkspaceAdmin = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.ADMIN))]


@declares(403, 404)
async def administered_bot(bot_id: uuid.UUID, principal: PrincipalDep, session: SessionDep) -> Bot:
    """Dependency for the routes of one bot: admins of its workspace only."""
    return await bots.require_admin(session, principal, bot_id)


AdministeredBot = Annotated[Bot, Depends(administered_bot)]


# --- The bot itself ---------------------------------------------------------


@router.get("/bots/me", responses=responses(404))
async def get_own_bot(principal: PrincipalDep, session: SessionDep) -> BotSelf:
    """The bot calling with its token: its identity and the commands it registered."""
    bot = await bots.bot_of(session, principal)
    registered = await commands.list_commands(session, bot)
    return BotSelf(
        **bots.profile(bot).model_dump(),
        commands=[commands.command_out(command) for command in registered],
    )


@router.get("/bots/me/conversations", responses=responses(404))
async def list_own_conversations(
    principal: PrincipalDep, session: SessionDep
) -> list[ConversationOut]:
    """The conversations the calling bot was added to, the most recently active first."""
    bot = await bots.bot_of(session, principal)
    return [conversations.conversation_out(c) for c in await bots.conversations_of(session, bot)]


@router.get("/bots/me/users/{user_id}", responses=responses(404))
async def get_member_name(
    user_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> BotUserName:
    """The display name of a member of one of the calling bot's conversations. Anyone else,
    existing or not, answers the same 404 `user.not_found`."""
    bot = await bots.bot_of(session, principal)
    return BotUserName(id=user_id, name=await bots.member_name(session, bot, user_id))


# --- Administration ---------------------------------------------------------


@router.get("/workspaces/{workspace_id}/bots")
async def list_bots(access: AsWorkspaceMember, session: SessionDep) -> list[BotOut]:
    """The bots of the workspace, active or not: every member sees who they are."""
    return [bots.bot_out(bot) for bot in await bots.list_bots(session, access.workspace_id)]


@router.post(
    "/workspaces/{workspace_id}/bots",
    status_code=status.HTTP_201_CREATED,
    responses=responses(409),
)
async def create_bot(payload: BotCreate, access: AsWorkspaceAdmin, session: SessionDep) -> BotOut:
    """Install a bot (admins). It reaches nothing until it is given a token and added to
    conversations: then it reads and writes only those, through the messaging API."""
    bot = await bots.create_bot(session, access, payload)
    await session.commit()
    return bots.bot_out(bot)


@router.get("/bots/{bot_id}")
async def get_bot(bot: AdministeredBot) -> BotOut:
    return bots.bot_out(bot)


@router.patch("/bots/{bot_id}", responses=responses(409))
async def update_bot(payload: BotUpdate, bot: AdministeredBot, session: SessionDep) -> BotOut:
    await bots.update_bot(session, bot, payload)
    await session.commit()
    return bots.bot_out(bot)


@router.post("/bots/{bot_id}/deactivate")
async def deactivate_bot(bot: AdministeredBot, session: SessionDep) -> BotOut:
    """Stop the bot at once: its tokens are refused and its event streams closed. It stays in
    its conversations and keeps its tokens, so it can be reactivated."""
    await bots.set_active(session, bot, False)
    await session.commit()
    return bots.bot_out(bot)


@router.post("/bots/{bot_id}/reactivate")
async def reactivate_bot(
    bot: AdministeredBot, principal: PrincipalDep, session: SessionDep
) -> BotOut:
    """Bring the bot back with its conversations, private ones included: it takes a browser
    session (403 ``auth.session_required`` for a token)."""
    permissions.ensure_browser_session(principal)
    await bots.set_active(session, bot, True)
    await session.commit()
    return bots.bot_out(bot)


@router.get("/bots/{bot_id}/conversations")
async def list_bot_conversations(
    bot: AdministeredBot, principal: PrincipalDep, session: SessionDep
) -> list[ConversationOut]:
    """The conversations of the bot that the caller can read. Private channels and direct
    conversations the caller is not part of are left out, without a count."""
    readable = readable_conversations(principal).with_only_columns(Conversation.id).subquery()
    visible = set(await session.scalars(select(readable.c.id)))
    return [
        conversations.conversation_out(conversation)
        for conversation in await bots.conversations_of(session, bot)
        if conversation.id in visible
    ]


@router.get("/bots/{bot_id}/tokens")
async def list_bot_tokens(bot: AdministeredBot, session: SessionDep) -> list[BotTokenOut]:
    return [bots.token_out(token) for token in await bots.list_tokens(session, bot)]


@router.post(
    "/bots/{bot_id}/tokens",
    status_code=status.HTTP_201_CREATED,
    responses=responses(409, 422),
)
async def create_bot_token(
    payload: BotTokenCreate,
    bot: AdministeredBot,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> BotTokenCreated:
    """A token for the bot, shown once. Needs a browser session and, with two-step
    verification on, a recent second step (``POST /auth/two-step/confirm``)."""
    await two_step.ensure_recently_confirmed(session, principal)
    token, value = await bots.create_token(
        session, bot, name=payload.name, expires_at=payload.expires_at
    )
    await session.commit()
    return BotTokenCreated(**bots.token_out(token).model_dump(), token=value)


@router.post("/bots/{bot_id}/tokens/{token_id}/rotate", responses=responses(404, 409))
async def rotate_bot_token(
    token_id: uuid.UUID,
    bot: AdministeredBot,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> BotTokenCreated:
    """A new value for the token, shown once: the previous one stops working at once and
    the streams opened with it are closed."""
    await two_step.ensure_recently_confirmed(session, principal)
    token, value = await bots.rotate_token(session, bot, token_id)
    await session.commit()
    return BotTokenCreated(**bots.token_out(token).model_dump(), token=value)


@router.delete(
    "/bots/{bot_id}/tokens/{token_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(404),
)
async def revoke_bot_token(token_id: uuid.UUID, bot: AdministeredBot, session: SessionDep) -> None:
    """Revoke a token: refused at once, and the streams opened with it are closed."""
    await bots.revoke_token(session, bot, token_id)
    await session.commit()


# --- Bots of a conversation -------------------------------------------------


@router.get("/conversations/{conversation_id}/bots")
async def list_conversation_bots(access: ConversationDep, session: SessionDep) -> list[BotProfile]:
    """The bots in the conversation: what they read, they read in full."""
    return [
        bots.profile(bot) for bot in await bots.list_in_conversation(session, access.conversation)
    ]


@router.put("/conversations/{conversation_id}/bots/{bot_id}", responses=responses(403, 404, 409))
async def add_conversation_bot(
    bot_id: uuid.UUID, access: ConversationDep, principal: PrincipalDep, session: SessionDep
) -> BotProfile:
    """Add a bot of the workspace: managers of a channel (and admins who read it), or a
    participant of a direct conversation. The bot then reads the whole history. In a private
    channel or a direct conversation it takes a browser session."""
    bot = await bots.add_to_conversation(session, principal, access, bot_id)
    await session.commit()
    return bots.profile(bot)


@router.delete(
    "/conversations/{conversation_id}/bots/{bot_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(403, 404),
)
async def remove_conversation_bot(
    bot_id: uuid.UUID, access: ConversationDep, session: SessionDep
) -> None:
    await bots.remove_from_conversation(session, access, bot_id)
    await session.commit()


# What a bot token may call: its identity, the instance description and the messaging
# API of its conversations. Everything else answers 401 ``bot.not_allowed``.
allow_bots(
    get_own_bot,
    list_own_conversations,
    get_member_name,
    instance_routes.get_instance,
    conversation_routes.get_conversation,
    message_routes.post_message,
    message_routes.list_messages,
    message_routes.list_pinned_messages,
    message_routes.upload_message_attachment,
    message_routes.download_message_attachment,
    message_routes.get_message,
    message_routes.edit_message,
    message_routes.delete_message,
    message_routes.list_message_revisions,
    message_routes.get_thread,
    message_routes.add_reaction,
    message_routes.remove_reaction,
)
