"""Reading the audit log.

Workspace owners and admins read the events of their workspace. Instance
admins read the instance-level events (those without a workspace): they never
see what happens inside workspaces they do not belong to.

A domain whose objects are confidential beyond the role of the reader (a
conversation, restricted to who can read it) registers them with
:func:`restrict_to_readers`: the events about one are shown only to an admin
who can read it at that moment. Content that events can refer to from any target
(pages, databases and their rows, whiteboards) registers without a target type.
"""

import base64
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, status
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import ColumnElement, literal, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audit.models import AuditEvent
from syna.auth.models import User
from syna.auth.principal import PrincipalDep
from syna.db import SessionDep
from syna.errors import ApiError, responses
from syna.permissions import (
    Principal,
    Role,
    WorkspaceAccess,
    require_instance_admin,
    require_workspace_role,
)

router = APIRouter(tags=["audit"])

# (session, reader, workspace id) -> a condition on ``AuditEvent``: the events about
# targets of a type the reader may see.
Visible = Callable[[AsyncSession, Principal, uuid.UUID], Awaitable[ColumnElement[bool]]]

_restricted: list[tuple[str | None, Visible]] = []


def restrict_to_readers(target_type: str | None, visible: Visible) -> None:
    """Show the events about targets of this type only when ``visible`` holds for them;
    every event when ``target_type`` is None."""
    _restricted.append((target_type, visible))


class AuditActor(BaseModel):
    user_id: uuid.UUID
    name: str | None = Field(description="Null when the account no longer exists.")
    email: str | None
    token_id: uuid.UUID | None = Field(description="Set when a personal access token was used.")


class AuditEventOut(BaseModel):
    id: uuid.UUID
    occurred_at: datetime
    workspace_id: uuid.UUID | None
    action: str
    outcome: Literal["success", "failure"]
    actor: AuditActor | None = Field(description="Null for anonymous and system events.")
    target_type: str | None
    target_id: str | None
    metadata: dict[str, Any]
    ip: str | None


class AuditPage(BaseModel):
    items: list[AuditEventOut]
    next_cursor: str | None = Field(
        description="Pass it as `cursor` to get the next, older page. Null on the last page."
    )


class AuditFilters(BaseModel):
    action: str | None = Field(default=None, description="Exact action, e.g. member.change_role.")
    actor: uuid.UUID | None = Field(default=None, description="User who performed the action.")
    since: AwareDatetime | None = Field(default=None, description="Events at or after this time.")
    until: AwareDatetime | None = Field(default=None, description="Events before this time.")
    cursor: str | None = Field(default=None, max_length=200)
    limit: int = Field(default=50, ge=1, le=200)


def _cursor(event: AuditEvent) -> str:
    """Where a page ended, as the time and the id it is ordered by: paging never reads that
    entry again, so one hidden from the reader since does not cut the log short."""
    return base64.urlsafe_b64encode(f"{event.created_at.isoformat()}|{event.id}".encode()).decode()


def _decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        created_at, event_id = base64.urlsafe_b64decode(cursor.encode()).decode().split("|")
        decoded = datetime.fromisoformat(created_at), uuid.UUID(event_id)
    except ValueError:
        decoded = None
    if decoded is None or decoded[0].tzinfo is None:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "audit.invalid_cursor", "Invalid cursor"
        )
    return decoded


async def list_events(
    session: AsyncSession,
    workspace_id: uuid.UUID | None,
    filters: AuditFilters,
    reader: Principal | None = None,
) -> AuditPage:
    """Newest first. ``workspace_id`` None selects the instance-level events.

    With a ``reader``, the events about restricted targets are those of the targets
    the reader can read (:func:`restrict_to_readers`).
    """
    order = tuple_(AuditEvent.created_at, AuditEvent.id)
    stmt = select(AuditEvent, User.name, User.email).outerjoin(
        User, User.id == AuditEvent.actor_user_id
    )
    in_log = (
        AuditEvent.workspace_id.is_(None)
        if workspace_id is None
        else AuditEvent.workspace_id == workspace_id
    )
    if reader is not None and workspace_id is not None:
        for target_type, visible in _restricted:
            condition = await visible(session, reader, workspace_id)
            if target_type is not None:
                condition = or_(AuditEvent.target_type.is_distinct_from(target_type), condition)
            in_log = in_log & condition
    stmt = stmt.where(in_log)
    if filters.action is not None:
        stmt = stmt.where(AuditEvent.action == filters.action)
    if filters.actor is not None:
        stmt = stmt.where(AuditEvent.actor_user_id == filters.actor)
    if filters.since is not None:
        stmt = stmt.where(AuditEvent.created_at >= filters.since)
    if filters.until is not None:
        stmt = stmt.where(AuditEvent.created_at < filters.until)
    if filters.cursor is not None:
        # Only a starting point: what follows it is filtered as any page is.
        created_at, event_id = _decode_cursor(filters.cursor)
        stmt = stmt.where(order < tuple_(literal(created_at), literal(event_id)))
    rows = (
        await session.execute(
            stmt.order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc()).limit(
                filters.limit + 1
            )
        )
    ).all()
    page = rows[: filters.limit]
    items = [
        AuditEventOut(
            id=event.id,
            occurred_at=event.created_at,
            workspace_id=event.workspace_id,
            action=event.action,
            outcome=event.outcome,
            actor=AuditActor(
                user_id=event.actor_user_id, name=name, email=email, token_id=event.actor_token_id
            )
            if event.actor_user_id
            else None,
            target_type=event.target_type,
            target_id=event.target_id,
            metadata=event.details,
            ip=event.ip,
        )
        for event, name, email in page
    ]
    has_more = len(rows) > filters.limit
    return AuditPage(items=items, next_cursor=_cursor(page[-1][0]) if has_more else None)


@router.get("/workspaces/{workspace_id}/audit", responses=responses(422))
async def list_workspace_audit_events(
    access: Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.ADMIN))],
    filters: Annotated[AuditFilters, Query()],
    principal: PrincipalDep,
    session: SessionDep,
) -> AuditPage:
    """The audit log of the workspace, newest first. The events about a conversation, or
    about or referring to content the reader cannot read, are listed only for who can read
    it."""
    return await list_events(session, access.workspace_id, filters, principal)


@router.get("/instance/audit", responses=responses(422))
async def list_instance_audit_events(
    _: Annotated[Principal, Depends(require_instance_admin)],
    filters: Annotated[AuditFilters, Query()],
    session: SessionDep,
) -> AuditPage:
    """Instance-level events (sign-ins, users, instance settings), newest first."""
    return await list_events(session, None, filters)
