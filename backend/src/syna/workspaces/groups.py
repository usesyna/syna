"""The groups of a workspace as people keep them: who is in each, what it opens, who looks
after it. ``syna.workspaces.access`` works out what follows for each person.

* Owners and admins decide what a group opens, its name and who is responsible for it.
* Who is responsible for a group is in it, and chooses who else is, until when.
* Who looks after the people (``Duty.PEOPLE``) makes empty groups and chooses who is in all of
  them, within ``syna.workspaces.duties``: not told of projects they do not reach.
* Nobody puts themselves in a group that opens something, nor moves their own end, but owners.
* A group opens a clearance only up to that of who gives it or adds somebody.
* All of it takes a browser session: never a token, so never an agent.

A change is tried first and compared: when somebody's access is another after it, saving asks
to confirm exactly that (:class:`GroupChange`).
"""

import hashlib
import json
import re
import uuid
from collections import defaultdict
from collections.abc import Collection, Iterable
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions
from syna.auth.models import User
from syna.db import matches_ids
from syna.errors import ApiError, raise_on_unique
from syna.permissions import Principal, WorkspaceAccess
from syna.workspaces import access, duties, ends
from syna.workspaces.access import Place
from syna.workspaces.models import (
    Action,
    Duty,
    Group,
    GroupMember,
    GroupProject,
    Project,
    Role,
    Workspace,
    WorkspaceMember,
)
from syna.workspaces.schemas import ProjectRole

MAX_GROUPS = 100
MAX_PEOPLE = 200
MAX_PROJECTS = 200
RESERVED = {"everyone", "here", "syna"}

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]


class GroupPerson(BaseModel):
    user_id: uuid.UUID
    is_responsible: bool = Field(default=False, description="Chooses who is in the group.")
    ends_on: date | None = Field(
        default=None, description="Their last day in it, in the time zone of the workspace."
    )


class GroupPersonOut(GroupPerson):
    name: str
    has_access: bool = Field(
        description="False for who is suspended: they stay in the group and receive nothing."
    )


class GroupOpens(BaseModel):
    project_id: uuid.UUID
    role: ProjectRole


class GroupCreate(BaseModel):
    name: Title
    user_ids: list[uuid.UUID] = Field(default=[], max_length=MAX_PEOPLE)


class GroupState(BaseModel):
    """All of a group. Who is only responsible for it changes nothing but ``people``."""

    name: Title
    people: list[GroupPerson] = Field(max_length=MAX_PEOPLE)
    role: Literal[Role.EDITOR, Role.VIEWER] | None = Field(
        default=None, description="At least this role in the whole workspace."
    )
    clearance_rank: int | None = Field(
        default=None,
        description="At least this clearance, in every project each person reaches.",
    )
    projects: list[GroupOpens] = Field(default=[], max_length=MAX_PROJECTS)
    people_duty_adds: bool | None = Field(
        default=None,
        description="Set by an owner: who looks after the people may add somebody also when the "
        "group opens a private project, raises a clearance or allows what they may not do. "
        "Null leaves it as it is.",
    )


class GroupUpdate(GroupState):
    revision: str = Field(description="Of the group as it was read.")
    confirm: str | None = Field(
        default=None, description="The `confirm` of the change that was shown to the person."
    )


class GroupOut(GroupState):
    id: uuid.UUID
    mention: str = Field(description="The one word it is mentioned with, as in `@design`.")
    people: list[GroupPersonOut]
    revision: str
    manages: Literal["all", "people"] = Field(
        description="What the caller changes: everything, or only who is in it."
    )
    adds: bool = Field(description="False: the caller takes people out, and adds nobody.")
    allows: list[Action] = Field(description="What its people were chosen for in the settings.")
    hidden_projects: int = Field(
        description="Projects it opens that the caller does not reach: they stay as they are."
    )


class GroupEffect(BaseModel):
    """One thing some people gain or lose."""

    gains: bool
    what: Literal["project", "role_in_project", "role", "clearance", "action"]
    project_id: uuid.UUID | None = Field(
        default=None, description="Null for projects the caller does not reach."
    )
    action: Action | None = None
    project_name: str | None = None
    role: Role | None = Field(default=None, description="Their role after the change.")
    clearance_rank: int | None = Field(default=None, description="Their clearance after it.")
    user_ids: list[uuid.UUID]


class GroupChange(BaseModel):
    effects: list[GroupEffect]
    people: int = Field(description="How many people have another access after the change.")
    confirm: str | None = Field(
        description="Send it back to save the change. Null when nobody's access changes."
    )


def _error(code: str, detail: str, status_code: int = 422, **params: object) -> ApiError:
    return ApiError(status_code, code, detail, params=params or None)


def _name_taken() -> ApiError:
    return _error("mention_group.name_taken", "Another group has this name", 409)


def mention_of(title: str) -> str:
    """The one word a group is mentioned with: "Human resources" is ``human-resources``."""
    word = re.sub(r"[^\w.]+", "-", title.lower()).strip("-_.")[:48].rstrip("-_.")
    if not word or word in RESERVED:
        raise _error("mention_group.invalid_name", "A group needs a name with letters or digits")
    return word


def _name(group: Group, title: str) -> None:
    if title != (group.title or group.name):
        word = mention_of(title)
        group.name, group.title = word, None if word == title else title


# --- Reading ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Seen:
    """What the caller may do with a group they see."""

    group: Group
    manages: Literal["all", "people"]
    # They see it for looking after the people, not as an admin or for being responsible.
    by_duty: bool = False
    adds: bool = True
    # The projects they may be told of; None for all.
    own: frozenset[uuid.UUID] | None = None


async def _seen(
    session: AsyncSession, caller: WorkspaceAccess, group_id: uuid.UUID | None = None
) -> list[_Seen]:
    """The groups of the workspace for its admins and who looks after the people; for others
    those they are responsible for."""
    everything = caller.role.at_least(Role.ADMIN)
    by_duty = not everything and permissions.has_duty(caller, Duty.PEOPLE)
    stmt = select(Group).where(Group.workspace_id == caller.workspace_id)
    if group_id is not None:
        stmt = stmt.where(Group.id == group_id).with_for_update()
    responsible_for = select(GroupMember.group_id).where(
        GroupMember.user_id == caller.user_id,
        GroupMember.is_responsible,
        access.not_ended(GroupMember.ends_at),
        # Never an external person, whatever is written.
        GroupMember.user_id.not_in(
            select(WorkspaceMember.user_id).where(
                WorkspaceMember.workspace_id == caller.workspace_id,
                WorkspaceMember.is_external,
            )
        ),
    )
    if not everything and not by_duty:
        stmt = stmt.where(Group.id.in_(responsible_for))
    found = await session.scalars(
        stmt.order_by(func.lower(func.coalesce(Group.title, Group.name)), Group.id)
    )
    found = found.all()
    if not by_duty:
        return [_Seen(group, "all" if everything else "people") for group in found]
    theirs = set(await session.scalars(responsible_for))
    adds = await duties.groups_to_add_to(session, caller, [group.id for group in found])
    own = frozenset(await duties.own_projects(session, caller))
    return [
        _Seen(group, "people")
        if group.id in theirs
        else _Seen(group, "people", by_duty=True, adds=group.id in adds, own=own)
        for group in found
    ]


@dataclass(frozen=True, slots=True)
class _Contents:
    """Who is in some groups and what these open, as read once: what is shown and its
    revision come from the same rows, whatever is saved meanwhile."""

    people: dict[uuid.UUID, list[Any]]
    opens: dict[uuid.UUID, list[Any]]

    def revision(self, group: Group) -> str:
        return _digest(
            [
                group.name,
                group.title,
                group.role,
                group.clearance_rank,
                group.people_duty_adds,
                [(row.user_id, row.is_responsible, row.ends_at) for row in self.people[group.id]],
                sorted((str(row.project_id), row.role) for row in self.opens[group.id]),
            ]
        )


async def _contents(
    session: AsyncSession, workspace_id: uuid.UUID, group_ids: Collection[uuid.UUID]
) -> _Contents:
    found = _Contents(defaultdict(list), defaultdict(list))
    for row in await session.execute(
        select(
            GroupMember.group_id,
            GroupMember.user_id,
            GroupMember.is_responsible,
            GroupMember.ends_at,
            access.not_ended(GroupMember.ends_at).label("counts"),
            User.name,
            GroupMember.user_id.in_(
                permissions.workspace_members_with_access(workspace_id).with_only_columns(
                    WorkspaceMember.user_id
                )
            ).label("has_access"),
        )
        .join(User, User.id == GroupMember.user_id)
        .where(GroupMember.group_id.in_(group_ids))
        .order_by(GroupMember.position, GroupMember.id)
    ):
        found.people[row.group_id].append(row)
    for row in await session.execute(
        select(
            GroupProject.group_id, GroupProject.project_id, GroupProject.role, Project.trashed_at
        )
        .join(Project, Project.id == GroupProject.project_id)
        .where(GroupProject.group_id.in_(group_ids))
        .order_by(Project.name, Project.id)
    ):
        found.opens[row.group_id].append(row)
    return found


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, default=str).encode()).hexdigest()[:32]


async def _out(session: AsyncSession, workspace_id: uuid.UUID, seen: list[_Seen]) -> list[GroupOut]:
    ids = [one.group.id for one in seen]
    if not ids:
        return []
    zone = ends.zone_of(await session.get_one(Workspace, workspace_id))
    contents = await _contents(session, workspace_id, ids)
    people = {
        group_id: [
            GroupPersonOut(
                user_id=row.user_id,
                name=row.name,
                is_responsible=row.is_responsible,
                ends_on=ends.last_day(row.ends_at, zone),
                has_access=row.has_access,
            )
            for row in contents.people[group_id]
            if row.counts
        ]
        for group_id in ids
    }
    projects = {
        group_id: [
            GroupOpens(project_id=row.project_id, role=row.role)
            for row in contents.opens[group_id]
            # One in the trash is given again to the group when it comes back.
            if row.trashed_at is None
        ]
        for group_id in ids
    }

    def told(one: _Seen) -> list[GroupOpens]:
        opens = projects[one.group.id]
        return opens if one.own is None else [o for o in opens if o.project_id in one.own]

    return [
        GroupOut(
            id=one.group.id,
            name=one.group.title or one.group.name,
            mention=one.group.name,
            people=people[one.group.id],
            role=one.group.role,
            clearance_rank=one.group.clearance_rank,
            projects=told(one),
            hidden_projects=len(projects[one.group.id]) - len(told(one)),
            people_duty_adds=one.group.people_duty_adds,
            allows=sorted(await access.allowed_by(session, one.group)),
            adds=one.adds,
            revision=contents.revision(one.group),
            manages=one.manages,
        )
        for one in seen
    ]


async def list_groups(session: AsyncSession, caller: WorkspaceAccess) -> list[GroupOut]:
    return await _out(session, caller.workspace_id, await _seen(session, caller))


# --- What a change does to people ---------------------------------------------


@dataclass(frozen=True, slots=True)
class _Reach:
    """What some people reach at a time."""

    workspace: dict[uuid.UUID, tuple[Role, int]]
    projects: dict[uuid.UUID, dict[uuid.UUID, Role]]
    # Of what the group allows, what each may do in the workspace.
    allowed: dict[uuid.UUID, set[Action]]


async def _reach(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    user_ids: Collection[uuid.UUID],
    allows: Collection[Action],
) -> _Reach:
    found = _Reach({}, defaultdict(dict), defaultdict(set))
    if not user_ids:
        return found
    for action in allows:
        for user_id in await session.scalars(
            permissions.workspace_members_with_access(workspace_id)
            .with_only_columns(WorkspaceMember.user_id)
            .where(
                matches_ids(WorkspaceMember.user_id, user_ids),
                permissions.may(
                    action, workspace_id, WorkspaceMember.user_id, WorkspaceMember.role
                ),
            )
        ):
            found.allowed[user_id].add(action)
    for user_id, role, rank in await session.execute(
        permissions.workspace_members_with_access(workspace_id)
        .with_only_columns(
            WorkspaceMember.user_id, WorkspaceMember.role, WorkspaceMember.clearance_rank
        )
        .where(matches_ids(WorkspaceMember.user_id, user_ids))
    ):
        found.workspace[user_id] = (role, rank)
    overview = permissions.workspace_access_overview(workspace_id).subquery()
    for user_id, project_id, role in await session.execute(
        select(overview.c.user_id, overview.c.project_id, overview.c.role).where(
            matches_ids(overview.c.user_id, user_ids)
        )
    ):
        found.projects[user_id][project_id] = role
    return found


async def _change(session: AsyncSession, seen: _Seen, before: _Reach, after: _Reach) -> GroupChange:
    """What is different for whom, the losses last."""
    effects: dict[tuple, list[uuid.UUID]] = defaultdict(list)
    for user_id in sorted(before.workspace.keys() | after.workspace.keys()):
        old, new = before.workspace.get(user_id), after.workspace.get(user_id)
        whole = None
        if old and new and old[0] is not new[0]:
            whole = (old[0], new[0])
            effects[(new[0].order > old[0].order, "role", None, new[0], None)].append(user_id)
        if old and new and old[1] != new[1]:
            effects[(new[1] > old[1], "clearance", None, None, new[1])].append(user_id)
        was, now = before.projects[user_id], after.projects[user_id]
        for project_id in sorted(was.keys() | now.keys()):
            role, given = was.get(project_id), now.get(project_id)
            if role is given or (role, given) == whole:
                # As in the whole workspace: said once.
                continue
            if role is None or given is None:
                key = (role is None, "project", project_id, given, None)
            else:
                key = (given.order > role.order, "role_in_project", project_id, given, None)
            effects[key].append(user_id)
        could, can = before.allowed[user_id], after.allowed[user_id]
        for action in sorted(could ^ can):
            effects[(action in can, "action", action, None, None)].append(user_id)
    names = dict(
        (
            await session.execute(
                select(Project.id, Project.name).where(
                    Project.id.in_({key[2] for key in effects if isinstance(key[2], uuid.UUID)})
                )
            )
        ).all()
    )
    if seen.own is not None:
        names = {key: name for key, name in names.items() if key in seen.own}
    listed = [
        GroupEffect(
            gains=gains,
            what=what,
            project_id=subject if subject in names else None,
            project_name=names.get(subject),
            action=subject if isinstance(subject, Action) else None,
            role=role,
            clearance_rank=rank,
            user_ids=user_ids,
        )
        for (gains, what, subject, role, rank), user_ids in effects.items()
    ]
    listed.sort(
        key=lambda e: (
            not e.gains,
            e.what,
            (e.project_name or "").lower(),
            str(e.role),
            str(e.action),
        )
    )
    people = {user_id for effect in listed for user_id in effect.user_ids}
    return GroupChange(
        effects=listed,
        people=len(people),
        # Not the names, which change without the change being another.
        confirm=_digest(sorted(str((key, value)) for key, value in effects.items()))
        if listed
        else None,
    )


def _ensure_confirmed(change: GroupChange, confirm: str | None) -> None:
    if change.confirm != confirm and change.confirm is not None:
        raise _error(
            "group.confirmation_required",
            "This changes what some people reach: look at it, then confirm",
            409,
            change=change.model_dump(mode="json"),
        )


# --- Changing -----------------------------------------------------------------


async def create(session: AsyncSession, caller: WorkspaceAccess, payload: GroupCreate) -> GroupOut:
    """A new group opens nothing, so whoever is in it gains nothing."""
    # One new group at a time, for the limit to hold.
    await session.execute(
        select(Workspace.id).where(Workspace.id == caller.workspace_id).with_for_update()
    )
    count = await session.scalar(
        select(func.count()).where(Group.workspace_id == caller.workspace_id)
    )
    if (count or 0) >= MAX_GROUPS:
        raise _error(
            "mention_group.too_many",
            f"A workspace has at most {MAX_GROUPS} groups",
            409,
            max=MAX_GROUPS,
        )
    group = Group(workspace_id=caller.workspace_id)
    _name(group, payload.name)
    session.add(group)
    with raise_on_unique({"uq_groups_workspace_id_name": _name_taken}):
        await session.flush()
    people = list(dict.fromkeys(payload.user_ids))
    await _ensure_members(session, caller.workspace_id, people)
    await access.set_group(session, group, people=[Place(user_id) for user_id in people])
    await _record(session, group, "create", added=people)
    return (await _out(session, caller.workspace_id, await _seen(session, caller, group.id)))[0]


async def _ensure_members(
    session: AsyncSession, workspace_id: uuid.UUID, user_ids: Collection[uuid.UUID]
) -> None:
    if set(user_ids) - set(await permissions.members_with_access(session, workspace_id, user_ids)):
        raise _error("mention_group.not_a_member", "Only members of the workspace go in a group")


async def _get(
    session: AsyncSession, principal: Principal, caller: WorkspaceAccess, group_id: uuid.UUID
) -> tuple[_Seen, WorkspaceAccess]:
    """The group, locked, for a caller who may change it, and their access as it is now."""
    await session.execute(select(Group.id).where(Group.id == group_id).with_for_update())
    caller = await permissions.require_workspace_access(session, principal, caller.workspace_id)
    seen = await _seen(session, caller, group_id)
    if not seen:
        raise _error("mention_group.not_found", "Group not found", 404)
    return seen[0], caller


async def update(
    session: AsyncSession,
    principal: Principal,
    caller: WorkspaceAccess,
    group_id: uuid.UUID,
    payload: GroupUpdate,
    *,
    dry_run: bool = False,
) -> tuple[GroupOut | None, GroupChange]:
    """Leave the group as ``payload`` says. With ``dry_run`` the caller rolls back: only the
    change is told."""
    seen, caller = await _get(session, principal, caller, group_id)
    group = seen.group
    contents = await _contents(session, group.workspace_id, [group.id])
    if contents.revision(group) != payload.revision:
        raise _error("group.changed", "The group has changed meanwhile: look again", 409)
    zone = ends.zone_of(await session.get_one(Workspace, caller.workspace_id))
    [current] = await _out(session, caller.workspace_id, [seen])
    was = {place.user_id: place for place in await access.places_in(session, group)}
    people = []
    for person in payload.people:
        old = was.get(person.user_id)
        ends_at = ends.moved(old.ends_at if old else None, person.ends_on, zone)
        people.append(Place(person.user_id, person.is_responsible, ends_at))
    if len({place.user_id for place in people}) != len(people):
        raise _error("group.listed_twice", "A person is listed twice")
    wanted = {opens.project_id: opens.role for opens in payload.projects}
    if len(wanted) != len(payload.projects):
        raise _error("group.listed_twice", "A project is listed twice")
    if seen.manages == "people":
        _ensure_only_people(current, payload, wanted)
    if payload.people_duty_adds is not None and (
        payload.people_duty_adds is not group.people_duty_adds
    ):
        if caller.role is not Role.OWNER:
            raise _error(
                "permission.owner_only", "Only an owner lets others add people to this group", 403
            )
        group.people_duty_adds = payload.people_duty_adds
    allows = await access.allowed_by(session, group)
    opens_something = (
        _opens(payload, wanted) or bool(allows) or await access.opens_something(session, group)
    )
    affected = was.keys() | {place.user_id for place in people}
    affected |= await access.people_of(session, group)
    # From here on nobody becomes external or an admin, or leaves, until this is saved. All of
    # them at once: another change of a group may hold some.
    await access.lock_people(session, caller.workspace_id, affected)
    if seen.by_duty:
        await _ensure_by_duty(session, caller, seen, was, people, opens=opens_something)
        # What they are not told of stays.
        wanted |= await _hidden(session, seen)
    _ensure_own_place(caller, was, people, group, payload, opens=opens_something)
    if payload.clearance_rank is not None and (
        payload.clearance_rank != group.clearance_rank or _reaches_more(was, people)
    ):
        permissions.ensure_can_grant(caller, clearance_rank=payload.clearance_rank)
        from syna.workspaces.service import ensure_level_exists

        await ensure_level_exists(session, caller.workspace_id, payload.clearance_rank)
    added = [place.user_id for place in people if place.user_id not in was]
    await _ensure_members(session, caller.workspace_id, added)
    await _ensure_can_be_responsible(session, group, people)

    gained = await _gained_before(session, seen, was, people)
    before = await _reach(session, caller.workspace_id, affected, allows)
    _name(group, payload.name)
    group.role, group.clearance_rank = payload.role, payload.clearance_rank
    with raise_on_unique({"uq_groups_workspace_id_name": _name_taken}):
        await session.flush()
    opens = await _projects(session, group, wanted)
    changed = await access.set_group(session, group, people=people, opens=opens)
    after = await _reach(session, caller.workspace_id, affected, allows)
    changed |= {user for user in affected if before.allowed[user] != after.allowed[user]}
    await duties.ensure_gained_within(session, caller, gained)
    change = await _change(session, seen, before, after)
    if dry_run:
        return None, change
    _ensure_confirmed(change, payload.confirm)
    if changed:
        await access.announce_many(session, caller.workspace_id, changed, reason="group")
    await _record(
        session,
        group,
        "update",
        added=added,
        removed=was.keys() - {place.user_id for place in people},
    )
    return (await _out(session, caller.workspace_id, [seen]))[0], change


async def _hidden(session: AsyncSession, seen: _Seen) -> dict[uuid.UUID, Role]:
    rows = await session.execute(
        select(GroupProject.project_id, GroupProject.role)
        .join(Project, Project.id == GroupProject.project_id)
        .where(
            GroupProject.group_id == seen.group.id,
            Project.trashed_at.is_(None),
            Project.id.not_in(seen.own or ()),
        )
    )
    return dict(rows.all())


async def _ensure_by_duty(
    session: AsyncSession,
    caller: WorkspaceAccess,
    seen: _Seen,
    was: dict[uuid.UUID, Place],
    people: list[Place],
    *,
    opens: bool,
) -> None:
    """In a group that gives something, who looks after the people adds somebody only within
    what they have, and leaves the place of those they may not change."""
    if not opens:
        return
    now = {place.user_id: place for place in people}
    if not seen.adds and any(
        user_id not in was or _is_later(was[user_id].ends_at, place.ends_at)
        for user_id, place in now.items()
    ):
        raise duties.needs_an_owner()
    touched = {
        user_id
        for user_id in was.keys() | now.keys()
        if user_id not in was or user_id not in now or was[user_id].ends_at != now[user_id].ends_at
    }
    for member in await session.scalars(
        select(WorkspaceMember)
        .where(
            WorkspaceMember.workspace_id == caller.workspace_id,
            matches_ids(WorkspaceMember.user_id, touched),
        )
        .execution_options(populate_existing=True)
    ):
        duties.ensure_not_protected(caller, member)


async def _gained_before(
    session: AsyncSession, seen: _Seen, was: dict[uuid.UUID, Place], people: list[Place]
) -> dict[uuid.UUID, duties.Reached]:
    """What those who come in, or stay for longer, reach before a change by who looks after the
    people: a role raised in the workspace counts also in private projects they are in. Empty
    when an owner lets them add anybody."""
    group = seen.group
    if not seen.by_duty or group.people_duty_adds:
        return {}
    found = {}
    for place in people:
        old = was.get(place.user_id)
        if old and not _is_later(old.ends_at, place.ends_at):
            continue
        reached = await duties.reach(session, group.workspace_id, place.user_id)
        if old:
            # What the group may be giving them is given again.
            projects = {
                project_id: role
                for project_id, role in reached.projects.items()
                if role is Role.VIEWER or role is not group.role
            }
            reached = replace(reached, projects=projects)
        found[place.user_id] = reached
    return found


def _is_later(before: datetime | None, after: datetime | None) -> bool:
    return before is not None and (after is None or after > before)


def _opens(payload: GroupState, wanted: dict) -> bool:
    return bool(wanted) or payload.role is not None or payload.clearance_rank is not None


def _reaches_more(was: dict[uuid.UUID, Place], people: Iterable[Place]) -> bool:
    """Whether somebody comes in, or stays for longer."""
    return any(
        place.user_id not in was or was[place.user_id].ends_at != place.ends_at for place in people
    )


def _ensure_only_people(
    current: GroupOut, payload: GroupUpdate, wanted: dict[uuid.UUID, Role]
) -> None:
    """Who is responsible for a group chooses its people, never who else is responsible."""
    same = (
        payload.name == current.name
        and payload.role is current.role
        and payload.clearance_rank == current.clearance_rank
        and wanted == {opens.project_id: opens.role for opens in current.projects}
        and [person for person in payload.people if person.is_responsible]
        == [
            GroupPerson(user_id=p.user_id, is_responsible=True, ends_on=p.ends_on)
            for p in current.people
            if p.is_responsible
        ]
    )
    if not same:
        raise _error(
            "group.people_only",
            "Only an admin changes what a group opens, its name and who is responsible",
            403,
        )


def _ensure_own_place(
    caller: WorkspaceAccess,
    was: dict[uuid.UUID, Place],
    people: list[Place],
    group: Group,
    payload: GroupUpdate,
    *,
    opens: bool,
) -> None:
    """Nobody but an owner raises their own access, not even up to what they have otherwise,
    which may end."""
    if caller.role is Role.OWNER or not opens:
        return
    mine = next((place for place in people if place.user_id == caller.user_id), None)
    old = was.get(caller.user_id)
    if mine is None:
        return
    raising = (payload.clearance_rank or 0) > (group.clearance_rank or 0)
    if old is None or old.ends_at != mine.ends_at or raising:
        raise _error(
            "group.not_yourself",
            "Nobody puts themselves in a group, nor raises what they have from it",
            403,
        )


async def _ensure_can_be_responsible(
    session: AsyncSession, group: Group, people: list[Place]
) -> None:
    responsible = {place.user_id for place in people if place.is_responsible}
    external = await session.scalar(
        select(WorkspaceMember.id)
        .where(
            WorkspaceMember.workspace_id == group.workspace_id,
            matches_ids(WorkspaceMember.user_id, responsible),
            WorkspaceMember.is_external,
        )
        .limit(1)
    )
    if external is not None:
        raise _error(
            "group.external_responsible", "An external person cannot be responsible for a group"
        )


async def _projects(
    session: AsyncSession, group: Group, wanted: dict[uuid.UUID, Role]
) -> dict[uuid.UUID, Role]:
    """What the group is to open, with what it opens in the trash, which is not shown."""
    known = set(
        await session.scalars(
            select(Project.id)
            .where(
                Project.workspace_id == group.workspace_id,
                Project.id.in_(wanted),
                Project.trashed_at.is_(None),
            )
            .order_by(Project.id)
            .with_for_update(read=True)
        )
    )
    if known != wanted.keys():
        raise _error("group.unknown_project", "A project does not belong to this workspace")
    trashed = await session.execute(
        select(GroupProject.project_id, GroupProject.role)
        .join(Project, Project.id == GroupProject.project_id)
        .where(GroupProject.group_id == group.id, Project.trashed_at.is_not(None))
    )
    return dict(trashed.all()) | wanted


async def remove(
    session: AsyncSession,
    principal: Principal,
    caller: WorkspaceAccess,
    group_id: uuid.UUID,
    *,
    confirm: str | None,
) -> None:
    """Delete the group. Messages that mention it keep the mention, which reaches nobody."""
    seen, caller = await _get(session, principal, caller, group_id)
    permissions.ensure_role(caller, Role.ADMIN)
    people = {place.user_id for place in await access.places_in(session, seen.group)}
    allows = await access.allowed_by(session, seen.group)
    before = await _reach(session, caller.workspace_id, people, allows)
    changed = await access.remove_group(session, seen.group)
    after = await _reach(session, caller.workspace_id, people, allows)
    changed |= {user for user in people if before.allowed[user] != after.allowed[user]}
    _ensure_confirmed(await _change(session, seen, before, after), confirm)
    if changed:
        await access.announce_many(session, caller.workspace_id, changed, reason="group")
    await _record(session, seen.group, "delete", removed=people)


async def _record(
    session: AsyncSession,
    group: Group,
    action: str,
    *,
    added: Iterable[uuid.UUID] = (),
    removed: Iterable[uuid.UUID] = (),
) -> None:
    opens = await session.scalars(
        select(GroupProject.project_id).where(GroupProject.group_id == group.id)
    )
    await events.emit(
        session,
        f"mention_group.{action}",
        workspace_id=group.workspace_id,
        target_type="mention_group",
        target_id=group.id,
        metadata={
            "name": group.title or group.name,
            "added": sorted(added),
            "removed": sorted(removed),
            "role": group.role,
            "clearance_rank": group.clearance_rank,
            "people_duty_adds": group.people_duty_adds,
            "project_ids": sorted(opens),
        },
    )
