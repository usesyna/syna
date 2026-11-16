"""Workspaces with their members, confidentiality levels and invites."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status

from syna.auth import service as auth
from syna.auth.principal import PrincipalDep
from syna.db import SessionDep
from syna.permissions import UNLIMITED_CLEARANCE, WorkspaceAccess, require_workspace_role
from syna.workspaces import projects, service
from syna.workspaces.models import Role, WorkspaceKind
from syna.workspaces.schemas import (
    InviteCreate,
    InviteCreated,
    LevelCreate,
    LevelOut,
    LevelUpdate,
    MemberOut,
    MemberUpdate,
    WorkspaceCreate,
    WorkspaceOut,
    WorkspaceUpdate,
)

workspaces_router = APIRouter(tags=["workspaces"])

AsMember = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.VIEWER))]
AsAdmin = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.ADMIN))]


@workspaces_router.get("/workspaces")
async def list_workspaces(principal: PrincipalDep, session: SessionDep) -> list[WorkspaceOut]:
    return await service.list_workspaces(session, principal)


@workspaces_router.post("/workspaces", status_code=status.HTTP_201_CREATED)
async def create_workspace(
    payload: WorkspaceCreate, principal: PrincipalDep, session: SessionDep
) -> WorkspaceOut:
    """Create a company workspace owned by the caller."""
    if principal.workspace_id is not None:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "A workspace-scoped token cannot create workspaces"
        )
    workspace = await service.create_workspace(
        session,
        name=payload.name,
        slug=payload.slug,
        kind=WorkspaceKind.COMPANY,
        owner_id=principal.user_id,
    )
    await session.commit()
    return service.workspace_out(workspace, Role.OWNER, UNLIMITED_CLEARANCE)


@workspaces_router.get("/workspaces/{workspace_id}")
async def get_workspace(access: AsMember, session: SessionDep) -> WorkspaceOut:
    workspace = await service.get_workspace(session, access.workspace_id)
    return service.workspace_out(workspace, access.role, access.clearance_rank)


@workspaces_router.patch("/workspaces/{workspace_id}")
async def update_workspace(
    payload: WorkspaceUpdate, access: AsAdmin, session: SessionDep
) -> WorkspaceOut:
    workspace = await service.get_workspace(session, access.workspace_id)
    await service.update_workspace(session, workspace, name=payload.name, slug=payload.slug)
    await session.commit()
    return service.workspace_out(workspace, access.role, access.clearance_rank)


# --- Members ----------------------------------------------------------------


@workspaces_router.get("/workspaces/{workspace_id}/members")
async def list_members(access: AsMember, session: SessionDep) -> list[MemberOut]:
    return await service.list_members(session, access.workspace_id)


@workspaces_router.patch("/workspaces/{workspace_id}/members/{user_id}")
async def update_member(
    user_id: uuid.UUID, payload: MemberUpdate, access: AsAdmin, session: SessionDep
) -> MemberOut:
    member = await service.update_member(
        session, access, user_id, role=payload.role, clearance_rank=payload.clearance_rank
    )
    await session.commit()
    return member


@workspaces_router.delete(
    "/workspaces/{workspace_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def remove_member(user_id: uuid.UUID, access: AsMember, session: SessionDep) -> None:
    """Remove a member (owners and admins), or leave the workspace (anyone, for themselves)."""
    await service.remove_member(session, access, user_id)
    await session.commit()


# --- Confidentiality levels -------------------------------------------------


@workspaces_router.get("/workspaces/{workspace_id}/levels")
async def list_levels(access: AsMember, session: SessionDep) -> list[LevelOut]:
    levels = await service.list_levels(session, access.workspace_id)
    return [LevelOut.model_validate(level, from_attributes=True) for level in levels]


@workspaces_router.post("/workspaces/{workspace_id}/levels", status_code=status.HTTP_201_CREATED)
async def create_level(payload: LevelCreate, access: AsAdmin, session: SessionDep) -> LevelOut:
    level = await service.create_level(
        session, access.workspace_id, name=payload.name, rank=payload.rank, color=payload.color
    )
    await session.commit()
    return LevelOut.model_validate(level, from_attributes=True)


@workspaces_router.patch("/workspaces/{workspace_id}/levels/{level_id}")
async def update_level(
    level_id: uuid.UUID, payload: LevelUpdate, access: AsAdmin, session: SessionDep
) -> LevelOut:
    """Rename or recolor a level. Its rank never changes."""
    level = await service.update_level(
        session, access.workspace_id, level_id, name=payload.name, color=payload.color
    )
    await session.commit()
    return LevelOut.model_validate(level, from_attributes=True)


# --- Invites ----------------------------------------------------------------


@workspaces_router.post("/workspaces/{workspace_id}/invites", status_code=status.HTTP_201_CREATED)
async def create_invite(
    payload: InviteCreate, access: AsAdmin, session: SessionDep
) -> InviteCreated:
    """Invite an email to the workspace. The token in the response is the invitation link secret."""
    invite, token = await auth.create_invite(
        session,
        access,
        email=payload.email,
        role=payload.role,
        clearance_rank=payload.clearance_rank,
    )
    await session.commit()
    return InviteCreated(
        id=invite.id,
        email=invite.email,
        role=invite.role,
        clearance_rank=invite.clearance_rank,
        expires_at=invite.expires_at,
        token=token,
    )


router = APIRouter()
router.include_router(workspaces_router)
router.include_router(projects.router)
