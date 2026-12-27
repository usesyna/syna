"""Deleting one's own account, and the signatures it leaves."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select

from syna.auth.models import User
from syna.auth.principal import SESSION_COOKIE, PrincipalDep, SessionPrincipalDep, allow_guests
from syna.auth.router import reconfirm
from syna.db import SessionDep
from syna.deletion import service
from syna.deletion.service import Reason
from syna.errors import ApiError, responses
from syna.messaging.access import readable_conversations
from syna.messaging.models import Conversation, Message
from syna.permissions import Role, WorkspaceAccess, require_workspace_role
from syna.workspaces import people

router = APIRouter(tags=["account deletion"])


class DeletionBlocker(BaseModel):
    reason: Reason
    workspace: str | None = Field(description="The name of the workspace it is about.")


class AccountDeletion(BaseModel):
    """What deleting the account would do now."""

    blockers: list[DeletionBlocker] = Field(
        description="What to settle first. While there is one, the account cannot be deleted."
    )
    deleted_workspaces: list[str] = Field(
        description="Nobody else is in them: they are deleted with everything in them."
    )
    left_workspaces: list[str] = Field(description="What the person wrote there stays.")


class ConfirmDeletion(BaseModel):
    password: Annotated[str, StringConstraints(max_length=256)] | None = Field(
        default=None, description="Of an account that has one; else a sign-in just now."
    )
    code: Annotated[str, StringConstraints(strip_whitespace=True, max_length=64)] | None = Field(
        default=None, description="With two-step verification on, a code of the app."
    )


@router.get("/auth/me/deletion")
async def get_account_deletion(
    principal: SessionPrincipalDep, session: SessionDep
) -> AccountDeletion:
    """What deleting one's own account takes away, and what stands in the way."""
    found = await service.plan(session, principal.user_id)
    return AccountDeletion(
        blockers=[
            DeletionBlocker(reason=reason, workspace=workspace.name if workspace else None)
            for reason, workspace in found.blockers
        ],
        deleted_workspaces=[workspace.name for workspace in found.goes],
        left_workspaces=[workspace.name for workspace in found.stays],
    )


@router.post(
    "/auth/me/deletion",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(403, 409, 422, 429),
)
async def delete_own_account(
    payload: ConfirmDeletion,
    principal: SessionPrincipalDep,
    session: SessionDep,
    response: Response,
) -> None:
    """Delete one's own account, at once and for good, after confirming who one is."""
    await reconfirm(
        session, principal, password=payload.password, code=payload.code, action="user.delete"
    )
    found = await service.plan(session, principal.user_id, lock=True)
    if found.blockers:
        reason, workspace = found.blockers[0]
        raise ApiError(
            status.HTTP_409_CONFLICT,
            f"deletion.{reason}",
            {
                Reason.LAST_OWNER: "Make someone else an owner of the workspace first",
                Reason.HELD: "Nothing in this workspace can be deleted for good for now",
                Reason.LAST_INSTANCE_ADMIN: "Make someone else an instance admin first",
            }[reason],
            params={"workspace": workspace.name} if workspace else {},
        )
    await service.erase(session, principal.user_id, found)
    await session.commit()
    response.delete_cookie(SESSION_COOKIE)


@router.get("/workspaces/{workspace_id}/deleted-people", responses=responses(404))
async def list_deleted_people(
    access: Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.GUEST))],
    principal: PrincipalDep,
    session: SessionDep,
) -> list[uuid.UUID]:
    """The ids of the deleted accounts that sign something in the workspace: who left it is a
    former member, who is among these has no account any more. Guests and external people are
    told only of those who wrote in a conversation they read."""
    stmt = select(User.id).where(User.deleted_from.contains([access.workspace_id]))
    limited = await people.seen(session, principal, access.workspace_id) is not None
    if limited or access.role is Role.GUEST:
        conversations = readable_conversations(principal, workspace_id=access.workspace_id)
        stmt = stmt.where(
            User.id.in_(
                select(Message.author_id).where(
                    Message.conversation_id.in_(conversations.with_only_columns(Conversation.id)),
                    Message.author_id.is_not(None),
                )
            )
        )
    return list(await session.scalars(stmt.order_by(User.id)))


allow_guests(get_account_deletion, delete_own_account, list_deleted_people)
