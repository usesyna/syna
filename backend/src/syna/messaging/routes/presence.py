"""Presence, custom status and typing indicators."""

from typing import Annotated

from fastapi import APIRouter, Depends, status

from syna.auth.principal import PrincipalDep
from syna.db import SessionDep
from syna.errors import responses
from syna.messaging import presence
from syna.messaging.access import ConversationDep
from syna.messaging.schemas import PresenceOut, StatusOut, StatusUpdate, TypingIn
from syna.permissions import Role, WorkspaceAccess, require_workspace_role

router = APIRouter()


@router.get("/workspaces/{workspace_id}/presence")
async def list_presence(
    access: Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.VIEWER))],
    session: SessionDep,
) -> list[PresenceOut]:
    """Who is online or away in the workspace, with their status."""
    return await presence.list_presence(session, access.workspace_id)


@router.get("/messaging/status")
async def get_my_status(principal: PrincipalDep, session: SessionDep) -> StatusOut | None:
    return await presence.get_status(session, principal.user_id)


@router.put("/messaging/status", responses=responses(422))
async def set_my_status(
    payload: StatusUpdate, principal: PrincipalDep, session: SessionDep
) -> StatusOut | None:
    """Set the status shown next to the caller's name; an empty one clears it."""
    status_out = await presence.set_status(session, principal.user_id, payload)
    await session.commit()
    return status_out


@router.delete("/messaging/status", status_code=status.HTTP_204_NO_CONTENT)
async def clear_my_status(principal: PrincipalDep, session: SessionDep) -> None:
    await presence.clear_status(session, principal.user_id)
    await session.commit()


@router.post(
    "/conversations/{conversation_id}/typing",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(429),
)
async def send_typing(payload: TypingIn, access: ConversationDep, session: SessionDep) -> None:
    """Tell the readers of the conversation that the caller is typing (also possible on
    the realtime stream)."""
    await presence.typing(session, access, payload.thread_root_id)
    await session.commit()
