"""Reading the audit log.

Workspace owners and admins, and who looks after security, read the events of
their workspace. Instance admins read the instance-level events (those without a
workspace): they never see what happens inside workspaces they do not belong to.

A domain whose objects are confidential beyond the role of the reader (a
conversation, restricted to who can read it) registers them with
:func:`restrict_to_readers`: the events about one are shown only to an admin
who can read it at that moment. Content that events can refer to from any target
(pages, databases and their rows, whiteboards) registers without a target type.
"""

import base64
import uuid
from collections.abc import Awaitable, Callable, Iterable
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, status
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import (
    ColumnElement,
    String,
    Text,
    and_,
    cast,
    false,
    func,
    literal,
    or_,
    select,
    text,
    tuple_,
)
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audit.models import AuditEvent
from syna.auth.models import PersonalAccessToken, User
from syna.auth.principal import PrincipalDep, SessionPrincipalDep
from syna.db import SessionDep, matches_ids
from syna.errors import ApiError, responses
from syna.permissions import (
    Duty,
    Principal,
    Role,
    WorkspaceAccess,
    access_scope,
    list_workspace_access,
    require_duty,
    require_instance_admin,
    workspace_scope,
)
from syna.workspaces.models import Invite, Project

router = APIRouter(tags=["audit"])

# (session, reader, workspace id) -> a condition on ``AuditEvent``: the events about
# targets of a type the reader may see.
Visible = Callable[[AsyncSession, Principal, uuid.UUID, bool], Awaitable[ColumnElement[bool]]]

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
    token_name: str | None = Field(
        default=None, description="The name of that token, while it still exists."
    )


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


class RevokedAgentToken(BaseModel):
    id: uuid.UUID
    name: str
    revoked_at: datetime


class AgentActivity(AuditPage):
    weekly_writes: dict[uuid.UUID, int]
    revoked_tokens: list[RevokedAgentToken]


class AuditFilters(BaseModel):
    action: list[str] = Field(
        default_factory=list,
        max_length=100,
        description="Exact action, e.g. member.change_role. Repeat it for any of several.",
    )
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


async def _workspace_log(
    session: AsyncSession, reader: Principal, workspace_id: uuid.UUID, *, include_deleted: bool
) -> ColumnElement[bool]:
    conditions = [AuditEvent.workspace_id == workspace_id]
    for target_type, visible in _restricted:
        condition = await visible(session, reader, workspace_id, include_deleted)
        if target_type is not None:
            condition = or_(AuditEvent.target_type.is_distinct_from(target_type), condition)
        conditions.append(condition)
    project_scope = access_scope(reader, workspace_id=workspace_id).subquery()
    conditions.append(
        or_(
            AuditEvent.action.not_in(("mcp.write", "agent.write")),
            AuditEvent.target_type.is_distinct_from("project"),
            AuditEvent.target_id.in_(select(cast(project_scope.c.project_id, Text))),
        )
    )
    return and_(*conditions)


def _of_reached_projects(reader: Principal, workspace_id: uuid.UUID) -> ColumnElement[bool]:
    """For a reader who is not an admin: no event is about, or refers to, a project they do
    not reach. Of a project that no longer exists they are told nothing either."""
    scope = access_scope(reader, workspace_id=workspace_id).subquery()
    reached = select(cast(scope.c.project_id, Text))
    hidden = select(Project.id).where(
        Project.workspace_id == workspace_id,
        Project.id.not_in(select(scope.c.project_id)),
        func.strpos(cast(AuditEvent.details, Text), cast(Project.id, Text)) > 0,
    )
    return and_(
        or_(AuditEvent.target_type.is_distinct_from("project"), AuditEvent.target_id.in_(reached)),
        ~hidden.correlate(AuditEvent).exists(),
    )


#: What the log wrote down about a person when it happened. The entries never change: once
#: the account is deleted, this is no longer shown.
_PERSONAL = {"email", "name"}


def _ids(values: Iterable[object]) -> set[uuid.UUID]:
    found = set()
    for value in values:
        try:
            found.add(uuid.UUID(str(value)))
        except ValueError:
            continue
    return found


async def _deleted_people(
    session: AsyncSession, page: list[AuditEvent]
) -> tuple[set[uuid.UUID], set[uuid.UUID]]:
    """The deleted accounts that acted in these entries, and the entries about one: named by
    its id, or by the invitation it came with."""
    invited = dict(
        (
            await session.execute(
                select(Invite.id, Invite.accepted_by_id).where(
                    matches_ids(
                        Invite.id, _ids(e.target_id for e in page if e.target_type == "invite")
                    )
                )
            )
        ).all()
    )
    about = {
        event.id: _ids(
            [
                event.details.get("user_id"),
                event.target_id if event.target_type == "user" else None,
                *(invited.get(id) for id in _ids([event.target_id])),
            ]
        )
        for event in page
    }
    people = {event.actor_user_id for event in page if event.actor_user_id}.union(*about.values())
    deleted = set(
        await session.scalars(
            select(User.id).where(matches_ids(User.id, people), User.deleted_at.is_not(None))
        )
    )
    return deleted, {event_id for event_id, named in about.items() if named & deleted}


async def _event_page(
    session: AsyncSession,
    in_log: ColumnElement[bool],
    filters: AuditFilters,
    *,
    reader: Principal | None = None,
    workspace_id: uuid.UUID | None = None,
) -> AuditPage:
    order = tuple_(AuditEvent.created_at, AuditEvent.id)
    # A token's name is told where it was made for (an account-wide one in the instance
    # log), and to its owner: in a workspace it is the personal label of an account.
    named = or_(
        PersonalAccessToken.workspace_id == AuditEvent.workspace_id,
        and_(PersonalAccessToken.workspace_id.is_(None), AuditEvent.workspace_id.is_(None)),
        *([PersonalAccessToken.user_id == reader.user_id] if reader is not None else []),
    )
    stmt = (
        select(AuditEvent, User.name, User.email, PersonalAccessToken.name)
        .outerjoin(User, User.id == AuditEvent.actor_user_id)
        .outerjoin(
            PersonalAccessToken,
            and_(PersonalAccessToken.id == AuditEvent.actor_token_id, named),
        )
    )
    stmt = stmt.where(in_log)
    if filters.action:
        stmt = stmt.where(AuditEvent.action.in_(filters.action))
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
    visible_projects = set()
    if (
        reader is not None
        and workspace_id is not None
        and any(event.target_type == "project" for event, *_ in page)
    ):
        scope = access_scope(reader, workspace_id=workspace_id).subquery()
        visible_projects = set(await session.scalars(select(cast(scope.c.project_id, String))))
    deleted, about_deleted = await _deleted_people(session, [event for event, *_ in page])
    items = [
        AuditEventOut(
            id=event.id,
            occurred_at=event.created_at,
            workspace_id=event.workspace_id,
            action=event.action,
            outcome=event.outcome,
            actor=AuditActor(
                user_id=event.actor_user_id,
                name=name,
                email=None if event.actor_user_id in deleted else email,
                token_id=event.actor_token_id,
                token_name=token_name if event.actor_token_id else None,
            )
            if event.actor_user_id
            else None,
            target_type=event.target_type,
            target_id=event.target_id,
            metadata=(
                {k: v for k, v in event.details.items() if k not in _PERSONAL}
                if event.id in about_deleted
                else {}
                if (event.target_type == "project" and event.target_id not in visible_projects)
                or (
                    event.action in ("project.merged_into", "project.moved_imported_items")
                    and (reader is None or reader.user_id != event.actor_user_id)
                )
                else {k: v for k, v in event.details.items() if k != "name"}
                if event.target_type == "automation_rule"
                else event.details
            ),
            ip=None if event.actor_user_id in deleted else event.ip,
        )
        for event, name, email, token_name in page
    ]
    has_more = len(rows) > filters.limit
    return AuditPage(items=items, next_cursor=_cursor(page[-1][0]) if has_more else None)


async def list_events(
    session: AsyncSession,
    workspace_id: uuid.UUID | None,
    filters: AuditFilters,
    reader: Principal | None = None,
    *,
    is_admin: bool = True,
) -> AuditPage:
    """Newest first. ``workspace_id`` None selects the instance-level events."""
    if workspace_id is None:
        in_log = AuditEvent.workspace_id.is_(None)
    elif reader is not None:
        # As for the agent activity: compiling the permission predicates with PostgreSQL JIT
        # takes seconds, reading the events a few milliseconds.
        await session.execute(text("SET LOCAL jit = off"))
        in_log = await _workspace_log(session, reader, workspace_id, include_deleted=is_admin)
        if not is_admin:
            in_log = and_(in_log, _of_reached_projects(reader, workspace_id))
    else:
        in_log = AuditEvent.workspace_id == workspace_id
    return await _event_page(session, in_log, filters, reader=reader, workspace_id=workspace_id)


@router.get("/mcp/activity", responses=responses(422))
async def list_agent_activity(
    principal: SessionPrincipalDep,
    session: SessionDep,
    token_id: uuid.UUID | None = None,
    kind: Literal["write", "feedback", "revoke"] | None = None,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> AgentActivity:
    """The person's agent writes still within their access, reports and token revocations."""
    own = AuditEvent.actor_user_id == principal.user_id
    workspaces = []
    if kind in (None, "write"):
        # The permission predicates make the plan large even for a short log.
        # Compiling them with PostgreSQL JIT costs more than reading the events.
        await session.execute(text("SET LOCAL jit = off"))
        for access in await list_workspace_access(session, principal, guests=True):
            workspaces.append(
                await _workspace_log(session, principal, access.workspace_id, include_deleted=False)
            )
    scope = workspace_scope(principal, guests=True).subquery()
    writes = and_(
        own,
        AuditEvent.action == "mcp.write",
        AuditEvent.workspace_id.in_(select(scope.c.workspace_id)),
        or_(false(), *workspaces),
    )
    feedback = and_(own, AuditEvent.action == "mcp.feedback", AuditEvent.workspace_id.is_(None))
    # Self-revocation events recorded only the actor, who is also the owner.
    token_owner = func.coalesce(
        AuditEvent.details["user_id"].astext, cast(AuditEvent.actor_user_id, Text)
    )
    revokes = and_(AuditEvent.action == "token.revoke", token_owner == str(principal.user_id))
    if token_id is not None:
        writes = and_(writes, AuditEvent.actor_token_id == token_id)
        feedback = and_(feedback, AuditEvent.actor_token_id == token_id)
        revokes = and_(revokes, AuditEvent.target_id == str(token_id))
    conditions = {"write": writes, "feedback": feedback, "revoke": revokes}
    in_log = conditions[kind] if kind else or_(*conditions.values())
    # Their own tokens are named to them, wherever they wrote with one.
    page = await _event_page(
        session, in_log, AuditFilters(cursor=cursor, limit=limit), reader=principal
    )

    weekly_writes = {}
    revoked_tokens = []
    if cursor is None and token_id is None and kind is None:
        now = datetime.now(UTC)
        monday = (now - timedelta(days=now.weekday())).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        rows = await session.execute(
            select(AuditEvent.actor_token_id, func.count())
            .where(writes, AuditEvent.actor_token_id.is_not(None), AuditEvent.created_at >= monday)
            .group_by(AuditEvent.actor_token_id)
        )
        weekly_writes = dict(rows.all())
        revoked = await session.scalars(
            select(AuditEvent).where(revokes).order_by(AuditEvent.created_at.desc())
        )
        revoked_tokens = [
            RevokedAgentToken(
                id=event.target_id, name=event.details["name"], revoked_at=event.created_at
            )
            for event in revoked
        ]
    # Reports are acknowledgements. The report text is only in the server admin's inbox.
    # Keep workspace write details to the tool, client and the linkable database of a view.
    visible_metadata = {
        "mcp.write": {"tool", "client_name", "database_id"},
        "mcp.feedback": {"client_name"},
        "token.revoke": {"name"},
    }
    for item in page.items:
        item.metadata = {
            key: value
            for key, value in item.metadata.items()
            if key in visible_metadata[item.action]
        }
        item.ip = None
        if item.action == "token.revoke":
            item.workspace_id = None
            if item.actor and item.actor.user_id != principal.user_id:
                item.actor = None
    return AgentActivity(
        items=page.items,
        next_cursor=page.next_cursor,
        weekly_writes=weekly_writes,
        revoked_tokens=revoked_tokens,
    )


@router.get("/workspaces/{workspace_id}/audit", responses=responses(422))
async def list_workspace_audit_events(
    access: Annotated[WorkspaceAccess, Depends(require_duty(Duty.SECURITY))],
    filters: Annotated[AuditFilters, Query()],
    principal: PrincipalDep,
    session: SessionDep,
) -> AuditPage:
    """The audit log of the workspace, newest first. The events about a conversation, or
    about or referring to content the reader cannot read, are listed only for who can read
    it; so are, for who looks after security without being an admin, those about projects."""
    return await list_events(
        session,
        access.workspace_id,
        filters,
        principal,
        is_admin=access.role.at_least(Role.ADMIN),
    )


@router.get("/instance/audit", responses=responses(422))
async def list_instance_audit_events(
    _: Annotated[Principal, Depends(require_instance_admin)],
    filters: Annotated[AuditFilters, Query()],
    session: SessionDep,
) -> AuditPage:
    """Instance-level events (sign-ins, users, instance settings), newest first."""
    return await list_events(session, None, filters)
