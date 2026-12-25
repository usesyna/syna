"""Groups of people mentioned together."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from syna.db import SessionDep
from syna.errors import responses
from syna.messaging import groups
from syna.messaging.groups import MentionGroupIn, MentionGroupOut, MentionGroupUpdate
from syna.permissions import Role, WorkspaceAccess, require_workspace_role

router = APIRouter()

AsMember = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.VIEWER))]
AsAdmin = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.ADMIN))]


@router.get("/workspaces/{workspace_id}/mention-groups")
async def list_mention_groups(access: AsMember, session: SessionDep) -> list[MentionGroupOut]:
    """The groups to mention in the conversations of the workspace, by name."""
    return await groups.list_groups(session, access.workspace_id)


@router.post(
    "/workspaces/{workspace_id}/mention-groups",
    status_code=status.HTTP_201_CREATED,
    responses=responses(403, 409, 422),
)
async def create_mention_group(
    payload: MentionGroupIn, access: AsAdmin, session: SessionDep
) -> MentionGroupOut:
    group = await groups.create(session, access.workspace_id, payload)
    await session.commit()
    return (await groups.out(session, [group]))[0]


@router.put(
    "/workspaces/{workspace_id}/mention-groups/{group_id}", responses=responses(403, 404, 409, 422)
)
async def update_mention_group(
    group_id: uuid.UUID, payload: MentionGroupUpdate, access: AsAdmin, session: SessionDep
) -> MentionGroupOut:
    group = await groups.get(session, access.workspace_id, group_id)
    await groups.update(session, group, payload, before=payload.before)
    await session.commit()
    return (await groups.out(session, [group]))[0]


@router.delete(
    "/workspaces/{workspace_id}/mention-groups/{group_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(403, 404),
)
async def delete_mention_group(group_id: uuid.UUID, access: AsAdmin, session: SessionDep) -> None:
    await groups.remove(session, await groups.get(session, access.workspace_id, group_id))
    await session.commit()
