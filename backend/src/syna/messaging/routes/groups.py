"""Groups of people mentioned together."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from syna.auth.principal import PrincipalDep
from syna.db import SessionDep
from syna.errors import responses
from syna.messaging import groups
from syna.messaging.groups import MentionGroupIn, MentionGroupOut, MentionGroupUpdate
from syna.permissions import Role, WorkspaceAccess, require_workspace_role

router = APIRouter()

AsMember = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.VIEWER))]
AsAdmin = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.ADMIN))]


@router.get("/workspaces/{workspace_id}/mention-groups")
async def list_mention_groups(
    access: AsMember, principal: PrincipalDep, session: SessionDep
) -> list[MentionGroupOut]:
    """The groups to mention in the conversations of the workspace, by name."""
    return await groups.list_groups(session, principal, access.workspace_id)


@router.post(
    "/workspaces/{workspace_id}/mention-groups",
    status_code=status.HTTP_201_CREATED,
    responses=responses(403, 409, 422),
)
async def create_mention_group(
    payload: MentionGroupIn, access: AsAdmin, principal: PrincipalDep, session: SessionDep
) -> MentionGroupOut:
    group = await groups.create(session, access.workspace_id, payload)
    await session.commit()
    return (await groups.out(session, principal, [group]))[0]


@router.put(
    "/workspaces/{workspace_id}/mention-groups/{group_id}", responses=responses(403, 404, 409, 422)
)
async def update_mention_group(
    group_id: uuid.UUID,
    payload: MentionGroupUpdate,
    access: AsAdmin,
    principal: PrincipalDep,
    session: SessionDep,
) -> MentionGroupOut:
    """Only a group that opens nothing: the others are changed in ``/groups``."""
    group = await groups.get(session, principal, access.workspace_id, group_id)
    await groups.update(session, group, payload, before=payload.before)
    await session.commit()
    return (await groups.out(session, principal, [group]))[0]


@router.delete(
    "/workspaces/{workspace_id}/mention-groups/{group_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(403, 404, 409),
)
async def delete_mention_group(
    group_id: uuid.UUID, access: AsAdmin, principal: PrincipalDep, session: SessionDep
) -> None:
    group = await groups.get(session, principal, access.workspace_id, group_id)
    await groups.remove(session, group)
    await session.commit()
