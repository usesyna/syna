"""The register of calls: a row of a database for each call started in a channel.

The workspace setting ``call_database_id`` names the database. The row is made once the call
is posted, in a transaction of its own and as the person who started it: whatever goes wrong
here (they may not edit that database, it is in the trash) never costs anyone the call. It
takes a title, the time in the first date property and, for a call started in the chat of a
row, the link to that row in the relation properties that point at its database. What was
said is added later to the page of the row, by a person or through MCP.

Direct conversations and private channels are never registered: the readers of a database
are not told who speaks to whom.
"""

import logging
import uuid
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.models import User
from syna.databases import rows
from syna.databases.access import get_database
from syna.databases.properties import PropertyType, Schema
from syna.errors import ApiError
from syna.messaging.access import require_access
from syna.messaging.messages import publish_update
from syna.messaging.models import Conversation, ConversationKind, Message, MessageRow
from syna.pages.models import Page
from syna.permissions import Principal
from syna.workspaces.models import Role, Workspace
from syna.workspaces.settings import get_settings

logger = logging.getLogger(__name__)


async def check_database(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    database_id: uuid.UUID,
) -> None:
    """Refuse a register the caller cannot open, or one of another workspace."""
    found = await get_database(session, principal, database_id)
    if found.page.workspace_id != workspace_id:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "settings.call_database_elsewhere",
            "Choose a database of this workspace",
        )


def registered(conversation: Conversation) -> bool:
    return (
        conversation.kind is ConversationKind.CHANNEL
        and not conversation.is_private
        and conversation.limited_to is None
    )


async def _values(
    session: AsyncSession, conversation: Conversation, schema: Schema, started: datetime
) -> dict[str, Any]:
    values: dict[str, Any] = {}
    day = next((prop for prop in schema.active if prop.type is PropertyType.DATE), None)
    if day is not None:
        values[day.id] = {"start": started.replace(second=0, microsecond=0).isoformat()}
    subject = await session.get(Page, conversation.page_id) if conversation.page_id else None
    if subject is not None:
        for prop in schema.active:
            if prop.type is PropertyType.RELATION and prop.config.get("database_id") == str(
                subject.parent_id
            ):
                values[prop.id] = [str(subject.id)]
    return values


async def _record(session: AsyncSession, principal: Principal, message_id: uuid.UUID) -> None:
    message = await session.get_one(Message, message_id)
    access = await require_access(session, principal, message.conversation_id)
    conversation = access.conversation
    workspace = await session.get_one(Workspace, conversation.workspace_id)
    settings = get_settings(workspace)
    if settings.call_database_id is None or not registered(conversation):
        return
    found = await get_database(session, principal, settings.call_database_id, Role.EDITOR)
    if found.page.workspace_id != workspace.id:
        return
    started = message.created_at.astimezone(ZoneInfo(settings.time_zone))
    person = await session.get_one(User, principal.user_id)
    row_id = await rows.create_row(
        session,
        principal,
        found,
        title=f"Call: {conversation.name}, {started:%d/%m/%Y %H:%M}",
        values=await _values(session, conversation, Schema(found.database.properties), started),
        level_rank=max(conversation.level_rank or 0, found.page.level_rank),
        body=f"{person.name}, [{conversation.name}]"
        f"(/messages/{conversation.id}?message={message.id})",
    )
    session.add(MessageRow(message_id=message.id, row_id=row_id, created_by_id=principal.user_id))
    await session.flush()
    await publish_update(session, conversation, message)


async def record(session: AsyncSession, principal: Principal, message_id: uuid.UUID) -> None:
    """Register a posted call and commit; a refusal is logged and leaves the call alone."""
    try:
        await _record(session, principal, message_id)
        await session.commit()
    except ApiError as refusal:
        await session.rollback()
        logger.info("Call %s has no row: %s", message_id, refusal.code)
