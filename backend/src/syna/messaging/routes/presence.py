"""Presence, custom status and typing indicators."""

from typing import Annotated

from fastapi import APIRouter, Depends, status

from syna.auth.principal import PrincipalDep, SessionPrincipalDep
from syna.db import SessionDep
from syna.errors import responses
from syna.messaging import presence
from syna.messaging.access import ConversationDep
from syna.messaging.schemas import AwayUpdate, MyStatus, PresenceOut, StatusUpdate, TypingIn
from syna.permissions import Role, WorkspaceAccess, require_workspace_role
from syna.realtime.hub import SNAPSHOT_RESPONSE, read_snapshot

router = APIRouter()


@router.get(
    "/workspaces/{workspace_id}/presence",
    dependencies=[Depends(read_snapshot)],
    responses=SNAPSHOT_RESPONSE,
)
async def list_presence(
    access: Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.VIEWER))],
    principal: PrincipalDep,
    session: SessionDep,
) -> list[PresenceOut]:
    """Who is online or away in the workspace, with their status."""
    return await presence.list_presence(session, principal, access.workspace_id)


# The person's own status lives with their account; only a browser session changes it.


@router.get("/auth/me/status", tags=["auth"])
async def get_my_status(principal: PrincipalDep, session: SessionDep) -> MyStatus:
    """What the caller shows the people who see them: status, away, notifications paused."""
    shown = await presence.my_status(session, principal.user_id)
    await session.commit()
    return shown


@router.put("/auth/me/status", tags=["auth"], responses=responses(403, 422, 429))
async def set_my_status(
    payload: StatusUpdate, principal: SessionPrincipalDep, session: SessionDep
) -> MyStatus:
    """Set the status shown next to the caller's name; an empty one clears it."""
    await presence.set_status(session, principal.user_id, payload)
    shown = await presence.my_status(session, principal.user_id)
    await session.commit()
    return shown


@router.delete("/auth/me/status", tags=["auth"], responses=responses(403, 429))
async def clear_my_status(principal: SessionPrincipalDep, session: SessionDep) -> MyStatus:
    await presence.clear_status(session, principal.user_id)
    shown = await presence.my_status(session, principal.user_id)
    await session.commit()
    return shown


@router.put("/auth/me/away", tags=["auth"], responses=responses(403, 429, 503))
async def set_my_away(
    payload: AwayUpdate, principal: SessionPrincipalDep, session: SessionDep
) -> MyStatus:
    """Show the caller as away even while connected, or as active again."""
    await presence.set_away(session, principal.user_id, payload.away)
    shown = await presence.my_status(session, principal.user_id)
    await session.commit()
    return shown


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
