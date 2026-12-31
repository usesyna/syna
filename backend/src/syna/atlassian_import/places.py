"""The project a space or a project of the source becomes, and who gets in.

It is made private and without members, and opened (:func:`let_in`) once everything is in it.
Two things of Syna are wider than the source, and are held back here:

* the owners and admins of a workspace reach every project of it. Where one of them could not
  read the space, whoever they are and whoever runs the import, everything in it is kept for
  who could (``kept`` of the target): an audience binds them too;
* a page kept for fewer people than its space has an audience of those (:func:`audiences`).

"Everybody with an account" is everybody who had one there and has one here too: the workspace
has people the source never knew, and those it shut out (:func:`is_open`).

An audience is of the people who could read, those with an account here. The others are written
down by their address and enter it when they join (:func:`enter`).
"""

import hashlib
import logging
import uuid
from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import Any

from sqlalchemy import Text, cast, delete, exists, func, insert, select, update
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import insert as upsert
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions
from syna.atlassian_import.access import Kept, PlaceAccess, Readers
from syna.atlassian_import.models import AtlassianImport, AtlassianObject, AtlassianReader
from syna.atlassian_import.run import Failed, Run, Step
from syna.audiences.models import Audience, AudienceMember
from syna.auth.models import User
from syna.auth.principal import principal_of_user
from syna.automations import provenance
from syna.db import Base, matches_ids
from syna.imports.service import settle_files
from syna.pages.models import Page
from syna.permissions import Principal, Role
from syna.workspaces import access as memberships
from syna.workspaces import service as workspaces
from syna.workspaces.models import (
    FactReviewMode,
    Project,
    ProjectVisibility,
    WorkspaceMember,
)

log = logging.getLogger(__name__)

# Of a restriction, the names shown at most, and how long each.
MAX_NAMES = 50
MAX_NAME = 120


def is_open(target: Mapping[str, Any], access: PlaceAccess) -> bool:
    """Whether the project is for the whole workspace: only when the admin says so of this one,
    and where everybody with an account read it or nobody can tell who did. An account there is
    not one here: the project is otherwise for those who had one, and have it here."""
    return access.viewers.everyone and bool(target.get("open"))


async def _reaching(
    session: AsyncSession, workspace_id: uuid.UUID, project_id: uuid.UUID, level_rank: int
) -> set[uuid.UUID]:
    """Who reads something of the project at this level, with no audience on it."""
    overview = permissions.workspace_access_overview(workspace_id).subquery()
    return set(
        await session.scalars(
            select(overview.c.user_id).where(
                overview.c.project_id == project_id, overview.c.clearance_rank >= level_rank
            )
        )
    )


async def _note(step: Step, place: str, **values: Any) -> None:
    """Write something on the target of a place, in the transaction of the step."""
    run = step.run
    run.targets[place] = {**run.targets[place], **values}
    await step.session.execute(
        update(AtlassianImport)
        .where(AtlassianImport.id == run.id)
        .values(
            targets=func.jsonb_set(
                AtlassianImport.targets,
                cast([place], ARRAY(Text)),
                cast(run.targets[place], JSONB),
            )
        )
        .execution_options(synchronize_session=False)
    )


async def make(step: Step, place: str, access: PlaceAccess) -> uuid.UUID:
    """The project of a place, in a step of no place: its project is not there yet. Decides
    whether everything in it needs an audience."""
    session, run, target = step.session, step.run, step.run.targets[place]
    step.place = place
    project_id = run.project_id(place)
    if target["created"]:
        principal = await principal_of_user(session, run.started_by)
        actor = await permissions.get_workspace_access(session, principal, run.workspace_id)
        if actor is None:
            raise Failed("not_allowed")
        with events.acting_as(run.started_by, None):
            await workspaces.create_project(
                session,
                actor,
                name=target["name"],
                slug=None,
                visibility=ProjectVisibility.PRIVATE,
                default_level_rank=target["level_rank"],
                fact_review_mode=FactReviewMode.AUTO,
                project_id=project_id,
                by_system=True,
            )
    reaching = await _reaching(session, run.workspace_id, project_id, target["level_rank"])
    kept = not is_open(target, access) and not reaching <= run.people.accounts(access.viewers)
    if target["created"]:
        step.made("project", place, project_id, mark={"kept": kept})
    else:
        # Kept for some once, always: what comes now goes inside what came then.
        earlier = await session.scalar(
            select(AtlassianObject.mark).where(AtlassianObject.id == run.id_of("project", place))
        )
        kept = kept or bool((earlier or {}).get("kept"))
    await _note(step, place, kept=kept)
    return project_id


# --- Audiences --------------------------------------------------------------


def needs_audience(target: Mapping[str, Any], access: PlaceAccess, readers: Readers) -> bool:
    return target["kept"] or readers != access.viewers


def audience_id(run: Run, place: str, readers: Readers) -> uuid.UUID:
    """The same people of the same place are one audience, made by this import alone: who
    changes the audience of an earlier import says nothing about what comes now."""
    whom = "*" if readers.everyone else "\n".join(sorted(readers.keys))
    digest = hashlib.sha256(whom.encode()).hexdigest()
    return uuid.uuid5(run.id, f"audience:{place}:{digest}")


async def audiences(
    step: Step, access: PlaceAccess, wanted: Iterable[Kept]
) -> dict[Readers, uuid.UUID | None]:
    """The audience of each, made when it is not there; None when who reaches the project are
    those who may read. The step is in the place."""
    session, run, place = step.session, step.run, step.place
    assert place is not None
    target = run.targets[place]
    found: dict[Readers, uuid.UUID | None] = {}
    new: dict[uuid.UUID, Kept] = {}
    for one in wanted:
        if one.readers in found:
            continue
        if not needs_audience(target, access, one.readers):
            found[one.readers] = None
            continue
        id = audience_id(run, place, one.readers)
        found[one.readers] = id
        new[id] = one
    if new:
        there = await session.scalars(select(Audience.id).where(matches_ids(Audience.id, new)))
        for id in there:
            del new[id]
    if new:
        await _make_audiences(session, run, place, access, new)
        for id in new:
            step.made("audience", f"{run.id}:{id}", id)
    return found


async def _make_audiences(
    session: AsyncSession,
    run: Run,
    place: str,
    access: PlaceAccess,
    new: Mapping[uuid.UUID, Kept],
) -> None:
    accounts = {id: run.people.accounts(one.readers) for id, one in new.items()}
    here = await _still_members(session, run.workspace_id, set().union(*accounts.values()))
    rows, members, waiting = [], [], []
    for id, one in new.items():
        readers = sorted(accounts[id] & here)
        owner = _owner(run, access, one, set(readers))
        rows.append(
            {
                "id": id,
                "workspace_id": run.workspace_id,
                "page_owner_id": owner,
                "origin": _origin(one),
            }
        )
        members += [
            {"workspace_id": run.workspace_id, "audience_id": id, "user_id": user_id}
            for user_id in readers
        ]
        waiting += [
            _waiting(run, place, email, audience_id=id)
            for email in sorted(run.people.waiting(one.readers))
        ]
    await session.execute(insert(Audience), rows)
    if members:
        await session.execute(insert(AudienceMember), members)
    await _wait_for(session, waiting)


def _owner(
    run: Run, access: PlaceAccess, one: Kept, readers: Collection[uuid.UUID]
) -> uuid.UUID | None:
    """Who may share it further: who wrote it, or else who does most in the place. As anywhere
    (``pages.privacy``) they have to write in the project too: being the owner of an audience
    gives nobody more than their role."""
    for key in one.owners:
        if key is not None and key in access.editors and run.people.account(key) in readers:
            return run.people.account(key)
    best: tuple[int, uuid.UUID] | None = None
    keys = run.people.everybody() if one.readers.everyone else one.readers.keys
    for key in keys:
        account = run.people.account(key)
        if account in readers:
            found = (0 if key in access.admins else 1 if key in access.editors else 2, account)
            best = found if best is None else min(best, found)
    return best[1] if best else None


def _origin(one: Kept) -> dict[str, Any] | None:
    origin = {
        kind: [name[:MAX_NAME] for name in names[:MAX_NAMES]]
        for kind, names in (("people", one.people), ("groups", one.groups))
        if names
    }
    return origin or None


async def _still_members(
    session: AsyncSession, workspace_id: uuid.UUID, user_ids: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """Those who did not leave since the import started. They stay until its step is over."""
    return set(
        await session.scalars(
            select(WorkspaceMember.user_id)
            .where(
                WorkspaceMember.workspace_id == workspace_id,
                WorkspaceMember.role != Role.GUEST,
                matches_ids(WorkspaceMember.user_id, user_ids),
            )
            .order_by(WorkspaceMember.id)
            .with_for_update(key_share=True, read=True)
        )
    )


# --- Who gets in ------------------------------------------------------------


def role_of(access: PlaceAccess, key: str) -> Role:
    if key in access.admins:
        return Role.ADMIN
    return Role.EDITOR if key in access.editors else Role.VIEWER


async def let_in(step: Step, access: PlaceAccess) -> dict[str, int]:
    """Open the project to who read the space, each with what they could do there. The last
    step of a place: nobody but who runs the workspace saw it being filled. A project of an
    earlier import stays as its people have it now. Returns what the source did not say,
    counted."""
    session, run, place = step.session, step.run, step.place
    assert place is not None
    target, project_id = run.targets[place], run.project_id(place)
    # A file is written with its page and follows it: whatever went wrong, it does before
    # anybody gets in.
    astray = await settle_files(session, run.id, project_id)
    if astray:
        log.warning(
            "Import %s had %s files away from their pages; it went on from %s",
            *(run.id, astray, run.resumed),
        )
    if not target["created"]:
        await admit(session, run.workspace_id)
        await _note(step, place, done=True)
        return {}
    opens = is_open(target, access)
    roles: dict[uuid.UUID, Role] = {}
    waiting: list[dict[str, Any]] = []
    for key in run.people.everybody():
        if key not in access.viewers:
            continue
        role = role_of(access, key)
        account = run.people.account(key)
        if account is not None:
            roles[account] = role
        else:
            email = run.people.address(key)
            if email is not None:
                waiting.append(_waiting(run, place, email, role=role))
    members = (
        await session.execute(
            select(
                WorkspaceMember.user_id,
                WorkspaceMember.role,
                WorkspaceMember.is_external,
                WorkspaceMember.all_projects,
                WorkspaceMember.clearance_rank,
            ).where(
                WorkspaceMember.workspace_id == run.workspace_id,
                WorkspaceMember.role != Role.GUEST,
            )
        )
    ).all()
    given = {}
    # Opening it lets everybody read, as everybody did there: who wrote there is said.
    anybody = Role.EDITOR if access.editors.everyone else Role.VIEWER
    for member in members:
        role = roles.get(member.user_id)
        if role is None and opens and member.all_projects and not anybody.at_least(member.role):
            role = anybody
        # Who runs the workspace runs its projects.
        if role is None or member.role.at_least(Role.ADMIN):
            continue
        if role is Role.ADMIN and member.is_external:
            role = Role.EDITOR
        if not opens or role is not member.role or not member.all_projects:
            given[member.user_id] = role
    await _wait_for(session, waiting)
    with events.acting_as(run.started_by, None):
        if opens:
            await _open(session, run, project_id)
        changed = await memberships.add_to_project(
            session, run.workspace_id, project_id, given, added_by_id=run.started_by
        )
        if changed:
            await memberships.announce_many(
                session, run.workspace_id, changed, reason="atlassian_import"
            )
        # Who joined while it was going on found nothing written for them yet.
        await admit(session, run.workspace_id)
    await _note(step, place, done=True)
    extra: set[uuid.UUID] = set()
    if opens:
        extra = await _reaching(session, run.workspace_id, project_id, target["level_rank"])
        if access.told:
            extra -= roles.keys()
    return {
        # Who reads it here and is not said to have read it there.
        "extra_readers": len(extra),
        "below_level": sum(
            1
            for member in members
            if member.user_id in roles and member.clearance_rank < target["level_rank"]
        ),
        "without_account": len(waiting),
    }


async def _open(session: AsyncSession, run: Run, project_id: uuid.UUID) -> None:
    principal = await principal_of_user(session, run.started_by)
    actor = await permissions.require_project_access(session, principal, project_id, Role.ADMIN)
    await workspaces.update_project(
        session,
        actor,
        name=None,
        visibility=ProjectVisibility.WORKSPACE,
        default_level_rank=None,
        fact_review_mode=None,
        confirm_widening=True,
    )


# --- Who arrives later ------------------------------------------------------


def _waiting(
    run: Run,
    place: str,
    email: str,
    *,
    role: Role | None = None,
    audience_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    project_id = run.project_id(place)
    return {
        "id": uuid.uuid5(run.id, f"reader:{audience_id or project_id}:{email}"),
        "workspace_id": run.workspace_id,
        "import_id": run.id,
        "email": email,
        "project_id": project_id,
        "role": role,
        "audience_id": audience_id,
    }


async def _wait_for(session: AsyncSession, rows: Sequence[dict[str, Any]]) -> None:
    if rows:
        await session.execute(upsert(AtlassianReader).on_conflict_do_nothing(), rows)


async def admit(
    session: AsyncSession, workspace_id: uuid.UUID, user_ids: Collection[uuid.UUID] | None = None
) -> None:
    """Give to who is a member now, by the address of their account, what the source let them
    read: all of them, or these."""
    members = permissions.workspace_members_with_access(workspace_id).with_only_columns(
        WorkspaceMember.user_id
    )
    waiting = (
        select(AtlassianReader, User.id.label("user_id"))
        .join(User, User.email == AtlassianReader.email)
        .where(AtlassianReader.workspace_id == workspace_id, User.id.in_(members))
        .order_by(AtlassianReader.id)
        .with_for_update(of=AtlassianReader)
    )
    if user_ids is not None:
        waiting = waiting.where(matches_ids(User.id, user_ids))
    rows = (await session.execute(waiting)).all()
    if not rows:
        return
    entering: dict[uuid.UUID, dict[uuid.UUID, Role]] = {}
    audiences: list[tuple[uuid.UUID, uuid.UUID]] = []
    for reader, user_id in rows:
        if reader.audience_id is not None:
            audiences.append((reader.audience_id, user_id))
        else:
            entering.setdefault(user_id, {})[reader.project_id] = reader.role
    # First, so that what follows from the change of access finds nothing left to give.
    await session.execute(
        delete(AtlassianReader).where(
            matches_ids(AtlassianReader.id, [reader.id for reader, _ in rows])
        )
    )
    entered = await _enter_audiences(session, workspace_id, audiences)
    external = set(
        await session.scalars(
            select(WorkspaceMember.user_id).where(
                WorkspaceMember.workspace_id == workspace_id,
                matches_ids(WorkspaceMember.user_id, entering),
                WorkspaceMember.is_external,
            )
        )
    )
    for user_id in sorted(entering):
        roles = {
            project_id: Role.EDITOR if role is Role.ADMIN and user_id in external else role
            for project_id, role in entering[user_id].items()
        }
        await memberships.add_to_projects(session, workspace_id, user_id, roles)
    await _note_who_entered(session, workspace_id, entering, entered)
    await memberships.announce_many(
        session, workspace_id, {user_id for _, user_id in rows}, reason="atlassian_import"
    )


async def _note_who_entered(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    projects: Mapping[uuid.UUID, Mapping[uuid.UUID, Role]],
    audiences: Mapping[uuid.UUID, Collection[uuid.UUID]],
) -> None:
    """In the audit log, of each one: an address was enough to open all this to them, and it was
    whoever invited them that wrote it."""
    pages = dict(
        (
            await session.execute(
                select(Page.audience_id, func.count())
                .where(matches_ids(Page.audience_id, set().union(*audiences.values())))
                .group_by(Page.audience_id)
            )
        )
        .tuples()
        .all()
    )
    for user_id in sorted(projects.keys() | audiences.keys()):
        await events.emit(
            session,
            "atlassian_import.admit",
            workspace_id=workspace_id,
            target_type="user",
            target_id=user_id,
            metadata={
                "projects": len(projects.get(user_id, ())),
                "kept_pages": sum(pages.get(id, 0) for id in audiences.get(user_id, ())),
            },
        )


async def opens_more(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID, email: str
) -> bool:
    """Whether who joins with this address would read of an import what ``principal`` does not,
    or do more in a project: who is given the link of an invitation could be the one to use it."""
    waiting = (
        await session.execute(
            select(
                AtlassianReader.project_id, AtlassianReader.role, AtlassianReader.audience_id
            ).where(
                AtlassianReader.workspace_id == workspace_id,
                AtlassianReader.email == email.strip().lower(),
            )
        )
    ).all()
    if not waiting:
        return False
    kept = {row.audience_id for row in waiting if row.audience_id is not None}
    mine = await session.scalar(
        select(func.count()).where(
            matches_ids(AudienceMember.audience_id, kept),
            AudienceMember.user_id == principal.user_id,
        )
    )
    if (mine or 0) < len(kept):
        return True
    for project_id, role in {(row.project_id, row.role) for row in waiting if row.role}:
        access = await permissions.get_project_access(session, principal, project_id)
        if access is None or not access.role.at_least(role):
            return True
    return False


async def _enter_audiences(
    session: AsyncSession, workspace_id: uuid.UUID, entering: list[tuple[uuid.UUID, uuid.UUID]]
) -> dict[uuid.UUID, set[uuid.UUID]]:
    """Returns the audiences each one is in now, of those they waited for."""
    if not entering:
        return {}
    open_ = {
        audience.id: audience
        for audience in await session.scalars(
            select(Audience)
            .where(
                matches_ids(Audience.id, {audience_id for audience_id, _ in entering}),
                Audience.closed_at.is_(None),
            )
            .order_by(Audience.id)
            .with_for_update(key_share=True)
        )
    }
    rows = [
        {"workspace_id": workspace_id, "audience_id": audience_id, "user_id": user_id}
        for audience_id, user_id in entering
        if audience_id in open_
    ]
    if rows:
        await session.execute(upsert(AudienceMember).on_conflict_do_nothing(), rows)
    for row in rows:
        # Nobody of its readers was here yet: the first one is who may share it.
        if open_[row["audience_id"]].page_owner_id is None:
            open_[row["audience_id"]].page_owner_id = row["user_id"]
    await session.flush()
    entered: dict[uuid.UUID, set[uuid.UUID]] = {}
    for row in rows:
        entered.setdefault(row["user_id"], set()).add(row["audience_id"])
    return entered


async def forget_waiting(session: AsyncSession, audience_id: uuid.UUID) -> None:
    """Somebody chose who reads it now: who was waiting to is not among them."""
    await session.execute(delete(AtlassianReader).where(AtlassianReader.audience_id == audience_id))


# --- Taking it out ----------------------------------------------------------

# What names a project and is nothing of anybody in it: who may enter it, and what was only
# worked out about it.
_AROUND = {
    "ask_unanswered",
    "atlassian_readers",
    "automation_batch_cursors",
    "automation_onboarding_projects",
    "claude_code_receipts",
    "connection_routed_items",
    "favourites",
    "group_projects",
    "project_members",
    "purged_targets",
}


async def remove_project(session: AsyncSession, project: Project) -> bool:
    """Delete an empty project; False, and nothing is done, when there is something in it, in
    the trash too, or new things go there."""
    if project.is_default:
        return False
    for table in Base.metadata.tables.values():
        if table.name in _AROUND:
            continue
        for key in table.foreign_key_constraints:
            if key.referred_table is Project.__table__:
                column = next(one.parent for one in key.elements if one.column.name == "id")
                if await session.scalar(select(exists().where(column == project.id))):
                    return False
    await provenance.purge_project_inputs(session, project.id)
    await session.execute(delete(Project).where(Project.id == project.id))
    await events.emit(
        session,
        "project.purge",
        workspace_id=project.workspace_id,
        target_type="project",
        target_id=project.id,
    )
    return True


__all__ = [
    "Kept",
    "admit",
    "audience_id",
    "audiences",
    "forget_waiting",
    "is_open",
    "let_in",
    "make",
    "needs_audience",
    "opens_more",
    "remove_project",
    "role_of",
]
