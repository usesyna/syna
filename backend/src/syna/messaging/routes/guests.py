"""Guests: invitations to channels, the people a guest sees, becoming a member."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from syna.auth.principal import PrincipalDep
from syna.db import SessionDep
from syna.errors import responses
from syna.messaging import guests
from syna.messaging.guests import (
    Contact,
    GuestConversion,
    GuestConversionPreview,
    GuestInvite,
    MemberRole,
)
from syna.permissions import Role, WorkspaceAccess, require_workspace_role
from syna.workspaces.schemas import InviteBulkResult

router = APIRouter()

AsMember = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.VIEWER))]
AsAdmin = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.ADMIN))]
AsGuest = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.GUEST))]


@router.post(
    "/workspaces/{workspace_id}/guests",
    status_code=status.HTTP_201_CREATED,
    responses=responses(403, 404, 409, 422),
)
async def invite_guests(
    payload: GuestInvite, access: AsMember, principal: PrincipalDep, session: SessionDep
) -> InviteBulkResult:
    """Invite people as guests of some channels: admins, or channel managers when the workspace
    setting `guests` is `managers`. Each invitation link is shown once."""
    result = await guests.invite_guests(session, principal, access, payload)
    await session.commit()
    return result


@router.get("/workspaces/{workspace_id}/contacts")
async def list_contacts(access: AsGuest, session: SessionDep) -> list[Contact]:
    """The people the caller shares a conversation with, with presence and status. For a
    guest, these are the only people of the workspace they see."""
    return await guests.contacts(session, access.workspace_id, access.user_id)


@router.get("/workspaces/{workspace_id}/guests/{user_id}/conversion", responses=responses(404))
async def preview_guest_conversion(
    user_id: uuid.UUID,
    access: AsAdmin,
    session: SessionDep,
    role: Annotated[MemberRole, Query()],
    clearance_rank: Annotated[int, Query()],
) -> GuestConversionPreview:
    """What a guest would read as a member with this role and clearance."""
    return await guests.conversion_preview(
        session, access, user_id, role=role, clearance_rank=clearance_rank
    )


@router.post(
    "/workspaces/{workspace_id}/guests/{user_id}/conversion", responses=responses(404, 409)
)
async def convert_guest(
    user_id: uuid.UUID, payload: GuestConversion, access: AsAdmin, session: SessionDep
) -> GuestConversionPreview:
    """Make a guest a member of the workspace. Requires `confirm`, after the preview."""
    gain = await guests.convert(session, access, user_id, payload)
    await session.commit()
    return gain
