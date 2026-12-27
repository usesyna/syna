"""What can be answered to a request, and what each answer does. Access changes only through
the functions that change it elsewhere, with their own checks; nothing here gives any."""

import hashlib
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.auth.models import User
from syna.errors import ApiError
from syna.grants import service as grants
from syna.grants.schemas import PageGrantWrite
from syna.messaging import access as messaging
from syna.messaging import conversations
from syna.messaging.guests import may_bring_guests
from syna.pages import privacy
from syna.pages import service as pages
from syna.pages.models import PageKind
from syna.pages.schemas import PagePrivacyChange
from syna.permissions import Principal, Role, WorkspaceAccess
from syna.requests import asking, notices, things
from syna.requests.models import AccessRequest, RequestStatus, ThingKind
from syna.workspaces import ends, groups, people
from syna.workspaces import service as workspaces
from syna.workspaces.changes import retried
from syna.workspaces.groups import GroupOut, GroupPerson, GroupUpdate
from syna.workspaces.models import Project, Workspace, WorkspaceMember

Blocked = Literal["guest", "row", "project", "limit", "page"]


class RequestPerson(BaseModel):
    user_id: uuid.UUID
    name: str
    email: str
    is_external: bool
    is_guest: bool


class RequestGroup(BaseModel):
    id: uuid.UUID
    name: str


class AccessRequestOut(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    kind: ThingKind
    title: str
    path: str
    project_name: str
    level_rank: int
    person: RequestPerson
    note: str | None
    created_at: datetime
    blocked: Blocked | None = Field(
        description="Why the caller cannot let them read it: a guest opens only pages and "
        "channels; a row is shown to who is named in it; who keeps a page or a channel for some "
        "people does not run its project; its level is above their clearance, which "
        "only an owner raises; the page cannot be shared as it is, or not by the caller."
    )
    whole_project: bool = Field(
        description="Letting them read it opens all of its project to them, for reading."
    )
    raises_clearance: bool = Field(
        description="Letting them read it raises their clearance, in every project."
    )
    can_end: bool = Field(description="Whether it can be for a time.")
    shown: str = Field(
        description="What an answer gives, as it is shown here: an answer that gives something "
        "sends it back, and gives nothing when it changed meanwhile."
    )
    groups: list[RequestGroup] = Field(
        description="Where the caller may add them, and which opens it."
    )


class LetRead(BaseModel):
    answer: Literal["read"]
    shown: str = Field(description="Of the request, as it was shown.")
    ends_on: date | None = Field(default=None, description="Their last day.")


class AddToGroup(BaseModel):
    answer: Literal["group"]
    shown: str = Field(description="Of the request, as it was shown.")
    group_id: uuid.UUID
    ends_on: date | None = Field(default=None, description="Their last day in it.")
    confirm: str | None = Field(
        default=None,
        description="The `confirm` of the change of the group that was shown, from the 409 "
        "`group.confirmation_required` given without it.",
    )


class Decline(BaseModel):
    answer: Literal["no"]


def _not_found() -> ApiError:
    return ApiError(404, "access_request.not_found", "This request is not open any more")


@dataclass(slots=True)
class _Open:
    request: AccessRequest
    title: str
    kept_for: str | None
    project: Project
    level_rank: int
    workspace: Workspace
    member: WorkspaceMember
    user: User
    access: WorkspaceAccess
    # What they are missing.
    needs_project: bool = False
    raises: bool = False
    # Given this page alone, not its project.
    alone: bool = False
    blocked: Blocked | None = None

    @property
    def can_end(self) -> bool:
        return self.blocked is None and not self.raises and (self.needs_project or self.alone)

    @property
    def whole_project(self) -> bool:
        return (
            self.blocked is None
            and self.needs_project
            and self.request.kind is not ThingKind.PROJECT
        )

    @property
    def shown(self) -> str:
        """Another one when an answer would give something else than what was shown."""
        gives = (
            self.project.id,
            self.level_rank,
            self.raises,
            self.whole_project,
            self.alone,
            self.can_end,
            self.blocked,
        )
        return hashlib.sha256(repr(gives).encode()).hexdigest()


async def _hold(session: AsyncSession, request_id: uuid.UUID) -> AccessRequest:
    """Lock the request, if it is still open: after the memberships that an answer changes, as
    who removes a person from the workspace does."""
    request = await session.scalar(
        select(AccessRequest)
        .where(AccessRequest.id == request_id, AccessRequest.status == RequestStatus.OPEN)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if request is None:
        raise _not_found()
    return request


async def _load(session: AsyncSession, principal: Principal, request_id: uuid.UUID) -> _Open:
    permissions.ensure_browser_session(principal)
    row = (
        await session.execute(
            notices.readable_requests(principal)
            .where(AccessRequest.id == request_id, AccessRequest.status == RequestStatus.OPEN)
            .execution_options(populate_existing=True)
            .limit(1)
        )
    ).one_or_none()
    if row is None:
        raise _not_found()
    request, title, kept_for, project, level_rank, workspace = row
    if await people.unknown(session, principal, [request.user_id]) or await things.reads(
        session, request.user_id, request.kind, request.target_id
    ):
        raise _not_found()
    member, user = (
        await session.execute(
            select(WorkspaceMember, User)
            .join(User, User.id == WorkspaceMember.user_id)
            .where(
                WorkspaceMember.workspace_id == request.workspace_id,
                WorkspaceMember.user_id == request.user_id,
            )
            .execution_options(populate_existing=True)
        )
    ).one()
    access = await permissions.require_workspace_access(session, principal, request.workspace_id)
    found = _Open(
        request, title or "", kept_for, project, level_rank, workspace, member, user, access
    )
    await _weigh(session, principal, found)
    return found


async def _weigh(session: AsyncSession, principal: Principal, found: _Open) -> None:
    request, member, caller = found.request, found.member, found.access
    if found.kept_for == "row":
        found.blocked = "row"
        return
    page = (
        await pages.get_page(session, principal, request.target_id)
        if request.kind is ThingKind.PAGE
        else None
    )
    share = await grants.can_share(session, page) if page is not None else None
    if member.role is Role.GUEST:
        if share is not None and share.guests:
            found.alone = True
        elif request.kind is not ThingKind.CONVERSATION or not await may_bring_guests(
            session, request.workspace_id, principal.user_id, manages=True
        ):
            found.blocked = "guest"
            return
    else:
        person = Principal(user_id=request.user_id, two_step_verified=True)
        found.needs_project = (
            await permissions.get_project_access(session, person, found.project.id) is None
        )
        if found.needs_project:
            mine = await permissions.get_project_access(session, principal, found.project.id)
            if share is not None and share.members and page.page.kind is PageKind.DATABASE:
                found.alone, found.needs_project = True, False
            elif mine is None or not mine.role.at_least(Role.ADMIN):
                found.blocked = "project"
                return
    if member.role is not Role.OWNER and member.clearance_rank < found.level_rank:
        # The clearance is of the person, everywhere: only an owner raises it.
        if caller.role is Role.OWNER:
            found.raises = True
        else:
            found.blocked = "limit"
            return
    if page is not None and found.kept_for == "owner":
        try:
            await privacy.change(
                session,
                page,
                PagePrivacyChange(mode="members", member_ids=await _readers(session, page)),
            )
        except ApiError:
            found.blocked = "page"


async def _readers(session: AsyncSession, page: pages.PageAccess) -> set[uuid.UUID]:
    return {
        person.user_id for person in (await privacy.details(session, page)).people if person.reader
    }


async def _groups(session: AsyncSession, found: _Open) -> list[GroupOut]:
    """The groups that would open it to them, among those the caller may add people to."""
    if found.member.role is Role.GUEST or found.kept_for is not None:
        return []
    needs_level = (
        found.member.role is not Role.OWNER and found.member.clearance_rank < found.level_rank
    )
    needs_project = found.needs_project or found.alone or found.blocked == "project"
    return [
        group
        for group in await groups.list_groups(session, found.access)
        if (group.manages == "all" or group.adds)
        and not any(person.user_id == found.request.user_id for person in group.people)
        and (not needs_project or any(o.project_id == found.project.id for o in group.projects))
        and (not needs_level or (group.clearance_rank or 0) >= found.level_rank)
        and (
            found.access.role is Role.OWNER
            or (group.clearance_rank or 0) <= found.member.clearance_rank
        )
        and (needs_project or needs_level)
    ]


async def read(
    session: AsyncSession, principal: Principal, request_id: uuid.UUID
) -> AccessRequestOut:
    found = await _load(session, principal, request_id)
    request, member = found.request, found.member
    return AccessRequestOut(
        id=request.id,
        workspace_id=request.workspace_id,
        kind=request.kind,
        title=found.title,
        path=things.path(request.kind, request.target_id, found.workspace.slug, found.project.slug),
        project_name=found.project.name,
        level_rank=found.level_rank,
        person=RequestPerson(
            user_id=member.user_id,
            name=found.user.name,
            email=found.user.email,
            is_external=member.is_external,
            is_guest=member.role is Role.GUEST,
        ),
        note=request.note,
        created_at=request.created_at,
        blocked=found.blocked,
        whole_project=found.whole_project,
        raises_clearance=found.raises,
        can_end=found.can_end,
        shown=found.shown,
        groups=[RequestGroup(id=g.id, name=g.name) for g in await _groups(session, found)],
    )


async def decide(
    session: AsyncSession,
    principal: Principal,
    request_id: uuid.UUID,
    answer: LetRead | AddToGroup | Decline,
) -> None:
    """Answer and commit. Whatever is given is what was asked for or nothing is given."""
    first = await _load(session, principal, request_id)

    async def change(_: WorkspaceAccess) -> None:
        found = await _load(session, principal, request_id)
        if isinstance(answer, Decline):
            request = await _hold(session, request_id)
            await asking.end(session, request, RequestStatus.DECLINED, principal.user_id)
            await asking.record(session, request, "decline")
            return
        if answer.shown != found.shown:
            raise ApiError(
                409,
                "access_request.changed",
                "What this gives changed since it was shown: look at the request again",
            )
        if isinstance(answer, AddToGroup):
            await _add_to_group(session, principal, found, answer)
        else:
            await _let_read(session, principal, found, answer.ends_on)
        await session.flush()
        # Answered meanwhile, or gone with the person: nothing of this is given.
        request = await _hold(session, request_id)
        if not await things.reads(session, request.user_id, request.kind, request.target_id):
            raise ApiError(
                409,
                "access_request.not_enough",
                "This would not let them open it: nothing was changed",
            )
        await asking.end(session, request, RequestStatus.APPROVED, principal.user_id)
        await asking.record(session, request, "approve")
        await notices.given(session, request)

    await retried(session, principal, first.access, Role.VIEWER, change)


async def _add_to_group(
    session: AsyncSession, principal: Principal, found: _Open, answer: AddToGroup
) -> None:
    group = next((g for g in await _groups(session, found) if g.id == answer.group_id), None)
    if group is None:
        raise ApiError(
            409, "access_request.group_changed", "This group does not open it, or is not yours"
        )
    kept = group.model_dump(include=set(groups.GroupState.model_fields) - {"people"})
    there = [
        GroupPerson(**p.model_dump(include=set(GroupPerson.model_fields))) for p in group.people
    ]
    await groups.update(
        session,
        principal,
        found.access,
        group.id,
        GroupUpdate(
            **kept | {"people_duty_adds": None},
            people=[*there, GroupPerson(user_id=found.request.user_id, ends_on=answer.ends_on)],
            revision=group.revision,
            confirm=answer.confirm,
        ),
    )


async def _let_read(
    session: AsyncSession, principal: Principal, found: _Open, ends_on: date | None
) -> None:
    request, user_id = found.request, found.request.user_id
    if found.blocked is not None:
        raise ApiError(
            409,
            "access_request.blocked",
            "You cannot let them read it",
            params={"why": found.blocked},
        )
    if ends_on is not None and not found.can_end:
        raise ApiError(422, "access_request.no_end", "This access cannot be for a time")
    if found.raises:
        await workspaces.update_member(
            session,
            found.access,
            user_id,
            role=None,
            clearance_rank=found.level_rank,
            status=None,
            principal=principal,
        )
    if found.alone:
        page = await pages.get_page(session, principal, request.target_id)
        until = ends.end_of(ends_on, ends.zone_of(found.workspace))
        await grants.share(session, page, user_id, PageGrantWrite(expires_at=until))
        return
    if found.needs_project:
        project = await permissions.require_project_access(session, principal, found.project.id)
        await workspaces.add_project_member(session, project, user_id, Role.VIEWER, ends_on=ends_on)
    if found.kept_for == "owner":
        page = await pages.get_page(session, principal, request.target_id)
        now = await _readers(session, page)
        await privacy.change(
            session,
            page,
            PagePrivacyChange(mode="members", member_ids=now | {user_id}, confirm=True),
        )
    elif request.kind is ThingKind.CONVERSATION and (
        found.kept_for == "members" or found.member.role is Role.GUEST
    ):
        channel = await messaging.require_access(session, principal, request.target_id)
        await conversations.set_member(session, principal, channel, user_id, is_manager=False)
