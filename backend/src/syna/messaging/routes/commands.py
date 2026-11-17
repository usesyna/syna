"""Slash commands: what bots register, what the composer offers, invoking and answering."""

from fastapi import APIRouter, Body, status

from syna.auth.principal import PrincipalDep, allow_bots
from syna.db import SessionDep
from syna.errors import responses
from syna.messaging import bots, commands, messages
from syna.messaging.access import ConversationDep
from syna.messaging.integration_schemas import (
    CommandIn,
    CommandInvoke,
    CommandInvoked,
    CommandOut,
    CommandResponse,
    CommandResponseOut,
    ConversationCommandOut,
)
from syna.messaging.routes.bots import AdministeredBot

router = APIRouter()


@router.get("/bots/me/commands", responses=responses(404))
async def list_own_commands(principal: PrincipalDep, session: SessionDep) -> list[CommandOut]:
    """The slash commands the calling bot registered."""
    bot = await bots.bot_of(session, principal)
    return [commands.command_out(command) for command in await commands.list_commands(session, bot)]


@router.put("/bots/me/commands", responses=responses(404, 409, 422))
async def replace_own_commands(
    principal: PrincipalDep,
    session: SessionDep,
    payload: list[CommandIn] = Body(max_length=commands.MAX_COMMANDS),
) -> list[CommandOut]:
    """Make the calling bot's slash commands exactly these. Names are unique in the
    workspace (409 `command.name_taken`); a few are reserved (422 `command.reserved`)."""
    bot = await bots.bot_of(session, principal)
    await commands.replace_commands(session, bot, payload)
    await session.commit()
    return [commands.command_out(command) for command in await commands.list_commands(session, bot)]


@router.get("/bots/{bot_id}/commands")
async def list_bot_commands(bot: AdministeredBot, session: SessionDep) -> list[CommandOut]:
    return [commands.command_out(command) for command in await commands.list_commands(session, bot)]


@router.get("/conversations/{conversation_id}/commands")
async def list_conversation_commands(
    access: ConversationDep, session: SessionDep
) -> list[ConversationCommandOut]:
    """The slash commands of the bots in the conversation, for the composer's autocomplete."""
    return await commands.available(session, access.conversation)


@router.post(
    "/conversations/{conversation_id}/commands",
    status_code=status.HTTP_202_ACCEPTED,
    responses=responses(404, 409, 422, 429),
)
async def invoke_command(
    payload: CommandInvoke, access: ConversationDep, session: SessionDep
) -> CommandInvoked:
    """Hand `/name arguments` to the bot that registered the command. Nothing is posted.

    404 `command.unknown`: no such command (offer to send the text as a message).
    409 `command.bot_not_member`: its bot is not in this conversation. The bot
    receives `command.invoked` with a response handle.
    """
    invoked = await commands.invoke(
        session, access, payload.text, thread_root_id=payload.thread_root_id
    )
    await session.commit()
    return invoked


@router.post("/commands/responses", responses=responses(404, 409, 422, 429))
async def respond_to_command(
    payload: CommandResponse, principal: PrincipalDep, session: SessionDep
) -> CommandResponseOut:
    """A bot answers a command with the handle of its `command.invoked` event, once and
    within 15 minutes: only to the person who invoked it (never stored), or in the
    conversation."""
    message = await commands.respond(session, principal, payload)
    await session.commit()
    return CommandResponseOut(
        visibility=payload.visibility,
        message=await messages.serialize_one(session, message, principal)
        if message is not None
        else None,
    )


allow_bots(list_own_commands, replace_own_commands, respond_to_command)
