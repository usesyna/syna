"""Scheduled messages, visible to their author only until they are sent."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from syna.auth.principal import PrincipalDep
from syna.db import SessionDep
from syna.errors import responses
from syna.messaging import scheduled
from syna.messaging.access import ConversationDep
from syna.messaging.scheduled import ScheduledCreate, ScheduledOut, ScheduledUpdate
from syna.permissions import Role, WorkspaceAccess, require_workspace_role

router = APIRouter()


@router.post(
    "/conversations/{conversation_id}/scheduled-messages",
    status_code=status.HTTP_201_CREATED,
    responses=responses(404, 409, 422),
)
async def schedule_message(
    payload: ScheduledCreate, access: ConversationDep, principal: PrincipalDep, session: SessionDep
) -> ScheduledOut:
    """Write a message to be posted later, as the caller, at `send_at`. Scheduled with an
    access token, it is posted only while that token still works (else it fails with
    `no_access`)."""
    row = await scheduled.create(session, principal, access, payload)
    await session.commit()
    return scheduled.out(row)


@router.get("/conversations/{conversation_id}/scheduled-messages")
async def list_conversation_scheduled_messages(
    access: ConversationDep, principal: PrincipalDep, session: SessionDep
) -> list[ScheduledOut]:
    """The caller's scheduled messages in this conversation."""
    return await scheduled.list_mine(session, principal, conversation_id=access.conversation.id)


@router.get("/workspaces/{workspace_id}/scheduled-messages")
async def list_scheduled_messages(
    access: Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.GUEST))],
    principal: PrincipalDep,
    session: SessionDep,
) -> list[ScheduledOut]:
    """The caller's scheduled messages in the workspace: pending, failed and sent."""
    return await scheduled.list_mine(session, principal, workspace_id=access.workspace_id)


@router.get("/scheduled-messages/{scheduled_id}", responses=responses(404))
async def get_scheduled_message(
    scheduled_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> ScheduledOut:
    return scheduled.out(await scheduled.get_mine(session, principal, scheduled_id))


@router.patch("/scheduled-messages/{scheduled_id}", responses=responses(404, 409, 422))
async def update_scheduled_message(
    scheduled_id: uuid.UUID, payload: ScheduledUpdate, principal: PrincipalDep, session: SessionDep
) -> ScheduledOut:
    """Edit or reschedule. A failed message scheduled again is pending again."""
    row = await scheduled.get_mine(session, principal, scheduled_id, lock=True)
    await scheduled.update(session, principal, row, payload)
    await session.commit()
    return scheduled.out(row)


@router.delete(
    "/scheduled-messages/{scheduled_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(404, 409),
)
async def cancel_scheduled_message(
    scheduled_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> None:
    row = await scheduled.get_mine(session, principal, scheduled_id, lock=True)
    await scheduled.cancel(session, row)
    await session.commit()


@router.post("/scheduled-messages/{scheduled_id}/send", responses=responses(404, 409, 503))
async def send_scheduled_message_now(
    scheduled_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> ScheduledOut:
    """Post it now. When it cannot be posted, it is marked failed with the reason."""
    row = await scheduled.get_mine(session, principal, scheduled_id, lock=True)
    await scheduled.send_now(session, principal, row)
    await session.commit()
    return scheduled.out(row)
