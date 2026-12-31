"""Invites: how people join a workspace.

An invite is created by an owner or admin for an email, with the role, the
clearance and optionally the projects the person gets on acceptance. Its token
is returned once, with the invitation link ``<public base URL>/invite/<token>``,
and stored hashed. Since it cannot be shown again, a pending invite can get a
new link instead, which invalidates the previous one. The public endpoints that inspect and
accept an invite live in ``syna.auth.router``; this module holds the logic and
the endpoints that manage the invites of a workspace.
"""

import re
import uuid
from collections.abc import Awaitable, Callable, Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import (
    ColumnElement,
    Select,
    and_,
    delete,
    exists,
    func,
    or_,
    select,
    tuple_,
    update,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna import events, jobs, mail, permissions
from syna.auth.models import User
from syna.auth.principal import Principal, PrincipalDep
from syna.config import get_settings
from syna.db import SessionDep, SessionLocal
from syna.errors import ApiError, raise_on_unique, responses
from syna.permissions import Duty, WorkspaceAccess, require_duty
from syna.security import hash_token, new_token
from syna.workspaces import access as access_changes
from syna.workspaces import duties as people_duty
from syna.workspaces import group_notices, service
from syna.workspaces import groups as groups_module
from syna.workspaces.models import (
    Group,
    GroupMember,
    GroupProject,
    Invite,
    MembershipStatus,
    Project,
    Role,
    Workspace,
    WorkspaceKind,
    WorkspaceMember,
)
from syna.workspaces.schemas import (
    InviteAssignments,
    InviteBulkCreate,
    InviteBulkResult,
    InviteCreate,
    InviteCreated,
    InviteOut,
    InviteProject,
    InviteReach,
    InviteReachOut,
    InviteSkipped,
)

_PENDING = (Invite.accepted_at.is_(None), Invite.expires_at > func.now())

# Whether an invitation still grants something at acceptance, registered by the domains that
# add to what it grants (``syna.messaging.guests`` for the channels of a guest).
AcceptanceCheck = Callable[[AsyncSession, Invite], Awaitable[bool]]
_acceptance_checks: list[AcceptanceCheck] = []


def check_on_acceptance(check: AcceptanceCheck) -> None:
    _acceptance_checks.append(check)


async def still_grants(session: AsyncSession, invite: Invite) -> bool:
    """False when what the invitation was for has gone since: it is no longer valid."""
    for check in _acceptance_checks:
        if not await check(session, invite):
            return False
    return True


def invite_link(token: str) -> str:
    """The page where the invited person accepts: ``<public base URL>/invite/<token>``."""
    return f"{get_settings().public_base_url.rstrip('/')}/invite/{token}"


async def deliver_email(
    message: mail.Email, envelope: str, token_hash: str, *, invite_id: uuid.UUID | None
) -> None:
    """Deliver a pending invitation when its workspace and grants allow it."""
    async with SessionLocal() as session:
        stmt = select(Invite).where(
            Invite.token_hash == token_hash,
            Invite.email == message.to,
            Invite.accepted_at.is_(None),
            Invite.expires_at > func.clock_timestamp(),
        )
        if invite_id is not None:
            stmt = stmt.where(Invite.id == invite_id)
        workspace_id = await session.scalar(stmt.with_only_columns(Invite.workspace_id))
        if workspace_id is None:
            return
        active = await permissions.lock_active_tenancy(session, workspace_id, None)
        invite = await session.scalar(stmt)
        if invite is None:
            return
        if active:
            if invite.role is Role.GUEST:
                active = await still_grants(session, invite)
            else:
                projects = select(Project.id).where(
                    Project.workspace_id == workspace_id,
                    Project.trashed_at.is_not(None),
                    Project.id.in_(
                        [uuid.UUID(entry["project_id"]) for entry in invite.project_memberships]
                    ),
                )
                active = not await session.scalar(select(projects.exists()))
        if active:
            await mail.send(message)
        else:
            await jobs.enqueue(
                session,
                mail.SEND_TASK,
                envelope=envelope,
                invite_id=invite.id,
                token_hash=token_hash,
                delay=invite.expires_at - datetime.now(UTC),
                idempotency_key=f"invite:{workspace_id}:{invite.id}:{token_hash}",
            )
            await session.commit()


async def _resume_email(session: AsyncSession, event: events.Event) -> None:
    await jobs.resume_deferred(session, mail.SEND_TASK, f"invite:{event.workspace_id}:")


events.subscribe(_resume_email, actions=("workspace.restore", "project.restore"))


_TEXT = {
    "en": {
        "subject": "{who} invited you to {workspace}",
        "subject_guest": "{who} invited you to some conversations in {workspace}",
        "someone": "Someone",
        "line": "invited you to work together",
        "line_guest": "invited you to join some conversations",
        "title": "Join {workspace}",
        "intro": (
            "{workspace} uses Syna to keep pages, decisions and conversations in one place, "
            "and to get answers with their sources cited."
        ),
        "preheader": "The team's pages, decisions and conversations, in one place.",
        "action": "Accept the invitation",
        "note": "The link works until {date}. If the button does not work:",
        "footer": (
            "Did not expect this e-mail? You can ignore it: nothing happens unless you click."
        ),
        "roles": {
            Role.OWNER: (
                "You will join as an owner",
                "You will be able to manage everything in {workspace}, people and settings "
                "included.",
            ),
            Role.ADMIN: (
                "You will join as an admin",
                "You will be able to read and write, and to manage the people and settings "
                "of {workspace}.",
            ),
            Role.EDITOR: (
                "You will join as an editor",
                "You will be able to read and write in the projects open to the whole workspace. "
                "The rest is up to the admins of {workspace}.",
            ),
            Role.VIEWER: (
                "You will join as a viewer",
                "You will be able to read the projects open to the whole workspace. "
                "The rest is up to the admins of {workspace}.",
            ),
            Role.GUEST: (
                "You will join as a guest",
                "You will only see the conversations you are added to, nothing else of "
                "{workspace}.",
            ),
        },
        "some_projects": (
            "You will only see the projects you are added to, and nothing of the others. "
            "When you open the link you find their names and what you can do in each."
        ),
        "external": (
            "You will only see the projects you are added to, and the people who work there "
            "with you. When you open the link you find their names and what you can do in each."
        ),
    },
    "it": {
        "subject": "{who} ti ha invitato in {workspace}",
        "subject_guest": "{who} ti ha invitato ad alcune conversazioni di {workspace}",
        "someone": "Qualcuno",
        "line": "ti ha invitato a lavorare insieme",
        "line_guest": "ti ha invitato ad alcune conversazioni",
        "title": "Entra in {workspace}",
        "intro": (
            "{workspace} usa Syna per tenere pagine, decisioni e conversazioni in un posto solo, "
            "e per avere risposte con le fonti citate."
        ),
        "preheader": "Pagine, decisioni e conversazioni del team, in un posto solo.",
        "action": "Accetta l'invito",
        "note": "Il link vale fino al {date}. Se il bottone non funziona:",
        "footer": (
            "Non ti aspettavi questa email? Puoi ignorarla: senza il tuo clic non succede niente."
        ),
        "roles": {
            Role.OWNER: (
                "Entrerai come proprietario",
                "Potrai gestire tutto in {workspace}, comprese le persone e le impostazioni.",
            ),
            Role.ADMIN: (
                "Entrerai come amministratore",
                "Potrai leggere e scrivere, e gestire le persone e le impostazioni di {workspace}.",
            ),
            Role.EDITOR: (
                "Entrerai come editor",
                "Potrai leggere e scrivere nei progetti aperti a tutto lo spazio di lavoro. "
                "Il resto lo decide chi amministra {workspace}.",
            ),
            Role.VIEWER: (
                "Entrerai come lettore",
                "Potrai leggere i progetti aperti a tutto lo spazio di lavoro. "
                "Il resto lo decide chi amministra {workspace}.",
            ),
            Role.GUEST: (
                "Entrerai come ospite",
                "Vedrai solo le conversazioni a cui vieni aggiunto, nient'altro di {workspace}.",
            ),
        },
        "some_projects": (
            "Vedrai solo i progetti a cui vieni aggiunto, e niente degli altri. "
            "Aprendo il link trovi i loro nomi e cosa puoi fare in ognuno."
        ),
        "external": (
            "Vedrai solo i progetti a cui vieni aggiunto e le persone che ci lavorano con te. "
            "Aprendo il link trovi i nomi dei progetti e cosa puoi fare in ognuno."
        ),
    },
}


def invitation_email(
    invite: Invite,
    workspace: Workspace,
    inviter: User | None,
    link: str,
    *,
    invitee_language: str | None = None,
) -> mail.Email:
    """The invitation by e-mail, when SMTP is configured: the same link as the copyable one.

    In the language of the invited person when they have an account and chose one, otherwise
    of the inviter, otherwise English.
    """
    language = mail.language_of(invitee_language, inviter.language if inviter else None)
    text = _TEXT[language]
    guest = invite.role is Role.GUEST
    named = f"{workspace.icon} {workspace.name}" if workspace.icon else workspace.name
    who = inviter.name.split()[0] if inviter and inviter.name.split() else text["someone"]
    heading, allows = text["roles"][invite.role]
    if not invite.all_projects and invite.role in (Role.EDITOR, Role.VIEWER):
        allows = text["external" if invite.is_external else "some_projects"]
    date = mail.format_date(invite.expires_at, language)
    return mail.compose(
        invite.email,
        text["subject_guest" if guest else "subject"].format(who=who, workspace=named),
        language=language,
        title=text["title"].format(workspace=workspace.name),
        workspace=mail.Place(workspace.name, workspace.icon),
        preheader=text["preheader"],
        sender=(
            (mail.Person(inviter.name), text["line_guest" if guest else "line"])
            if inviter
            else None
        ),
        from_name=inviter.name if inviter else "",
        paragraphs=[text["intro"].format(workspace=workspace.name)],
        info=(heading, allows.format(workspace=workspace.name)),
        action=(text["action"], link),
        note=text["note"].format(date=date),
        note_strong=date,
        note_link=link,
        footer=text["footer"],
    )


def legacy_email_token_hash(text: str) -> str | None:
    """Identify invitations queued before the worker received invitation metadata."""
    # The label had an arrow at its end.
    labels = {language["action"] + end for language in _TEXT.values() for end in ("", " →")}
    lines = text.splitlines()
    for index in range(len(lines) - 2, -1, -1):
        if lines[index] in labels:
            link = re.fullmatch(r"https?://\S+/invite/([A-Za-z0-9_-]{43})", lines[index + 1])
            if link is not None:
                return hash_token(link[1])
    return None


async def _languages(session: AsyncSession, emails: Sequence[str]) -> dict[str, str | None]:
    """The language chosen by the people among ``emails`` who already have an account."""
    rows = await session.execute(
        select(User.email, User.language).where(User.email.in_([email.lower() for email in emails]))
    )
    return dict(rows.tuples().all())


def _already_member() -> ApiError:
    return ApiError(
        status.HTTP_409_CONFLICT,
        "invite.already_member",
        "You are already a member of this workspace",
    )


def _invite_out(invite: Invite, invited_by_name: str | None) -> InviteOut:
    return InviteOut(
        id=invite.id,
        email=invite.email,
        role=invite.role,
        clearance_rank=invite.clearance_rank,
        projects=[InviteProject.model_validate(entry) for entry in invite.project_memberships],
        group_ids=[uuid.UUID(value) for value in invite.group_ids],
        all_projects=invite.all_projects,
        is_external=invite.is_external,
        conversation_ids=[uuid.UUID(value) for value in invite.conversation_ids],
        invited_by_name=invited_by_name,
        created_at=invite.created_at,
        expires_at=invite.expires_at,
    )


def _made_anew_by(actor: WorkspaceAccess, role: Role) -> ColumnElement[bool]:
    """The pending invites of an address that a new one of ``actor`` takes the place of: for an
    admin those of admins, for who looks after the people those they could withdraw, for who
    only brings guests in their own."""
    own = Invite.invited_by_id == actor.user_id
    if not actor.role.at_least(Role.ADMIN):
        if role is not Role.GUEST:
            return Invite.role.in_(people_duty.ROLES)
        return and_(Invite.role == Role.GUEST, own)
    by_admin = exists().where(
        WorkspaceMember.workspace_id == Invite.workspace_id,
        WorkspaceMember.user_id == Invite.invited_by_id,
        WorkspaceMember.role.in_((Role.OWNER, Role.ADMIN)),
    )
    return or_(Invite.role != Role.GUEST, own, by_admin)


async def _ensure_can_put_in(
    session: AsyncSession, actor: WorkspaceAccess, group_ids: Collection[uuid.UUID]
) -> None:
    """The groups are of the workspace, and none gives a clearance above the caller's."""
    if not group_ids:
        return
    rows = await session.execute(
        select(Group.id, Group.clearance_rank).where(
            Group.workspace_id == actor.workspace_id, Group.id.in_(group_ids)
        )
    )
    found = dict(rows.all())
    if found.keys() != set(group_ids):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "invite.unknown_group",
            "A group does not belong to this workspace",
        )
    for rank in found.values():
        permissions.ensure_can_grant(actor, clearance_rank=rank)


def _group_ids(invite: Invite) -> list[uuid.UUID]:
    return [uuid.UUID(value) for value in invite.group_ids]


def _managing(group_ids: Collection[uuid.UUID]) -> Select[tuple[uuid.UUID]]:
    """Of these groups, those that have their people manage a project."""
    return select(GroupProject.group_id).where(
        GroupProject.group_id.in_(group_ids), GroupProject.role == Role.ADMIN
    )


async def _ensure_within_duty(
    session: AsyncSession, actor: WorkspaceAccess, invite: Invite
) -> None:
    """What who looks after the people may give (``syna.workspaces.duties``)."""
    if actor.role.at_least(Role.ADMIN) or invite.role is Role.GUEST:
        return
    permissions.ensure_duty(actor, Duty.PEOPLE)
    people_duty.ensure_role(actor, invite.role)
    permissions.ensure_can_grant(actor, clearance_rank=invite.clearance_rank)
    # Those the person would be put in: one that is gone since gives nothing.
    group_ids = set(await session.scalars(_groups_of(invite)))
    if group_ids - await people_duty.groups_to_add_to(session, actor, group_ids):
        raise people_duty.needs_an_owner()
    projects = [InviteProject.model_validate(entry) for entry in invite.project_memberships]
    await people_duty.ensure_invitation(
        session,
        actor,
        invite.role,
        {entry.project_id: entry.role for entry in projects},
        all_projects=invite.all_projects,
        group_ids=group_ids,
    )


async def _ensure_link_is_theirs(
    session: AsyncSession, actor: WorkspaceAccess, email: str, group_ids: Collection[uuid.UUID]
) -> None:
    """Whoever looks after the people is given the link they make: not one that opens rows
    assigned to an invitation of somebody else, or kept from them."""
    if actor.role.at_least(Role.ADMIN):
        return
    from syna.atlassian_import import places
    from syna.databases import handover

    others = await session.scalars(
        select(Invite.id).where(
            Invite.workspace_id == actor.workspace_id,
            func.lower(Invite.email) == email.lower(),
            Invite.accepted_at.is_(None),
            Invite.invited_by_id.is_distinct_from(actor.user_id),
        )
    )
    for invite_id in others.all():
        if await handover.has_assignments(session, actor.workspace_id, invite_id):
            raise people_duty.needs_an_admin()
    holder = Principal(user_id=actor.user_id, two_step_verified=True)
    if await handover.opens_more(
        session, holder, actor.workspace_id, email, group_ids
    ) or await places.opens_more(session, holder, actor.workspace_id, email):
        raise people_duty.needs_an_admin()


async def _within_duty_still(session: AsyncSession, invite: Invite) -> bool:
    """An invitation of who looks after the people gives no more than they have now, and they
    know its link: once it opens rows kept from them, an admin has to send it again. Those of
    who administers, or did, hold as they were made."""
    from syna.atlassian_import import places
    from syna.databases import handover

    if invite.invited_by_id is None or invite.role is Role.GUEST:
        return True
    has_duty = await session.scalar(
        select(WorkspaceMember.id).where(
            WorkspaceMember.workspace_id == invite.workspace_id,
            WorkspaceMember.user_id == invite.invited_by_id,
            WorkspaceMember.duties.contains([Duty.PEOPLE.value]),
        )
    )
    if has_duty is None:
        return True
    inviter = Principal(user_id=invite.invited_by_id, two_step_verified=True)
    access = await permissions.get_workspace_access(session, inviter, invite.workspace_id)
    if access is None:
        return False
    try:
        await _ensure_within_duty(session, access, invite)
    except ApiError:
        return False
    return not (
        await handover.opens_more(
            session, inviter, invite.workspace_id, invite.email, _group_ids(invite)
        )
        or await places.opens_more(session, inviter, invite.workspace_id, invite.email)
    )


check_on_acceptance(_within_duty_still)


async def _open_a_project(session: AsyncSession, group_ids: Collection[uuid.UUID]) -> bool:
    opened = (
        select(GroupProject.id)
        .join(Project, Project.id == GroupProject.project_id)
        .where(GroupProject.group_id.in_(group_ids), Project.trashed_at.is_(None))
        .limit(1)
    )
    return await session.scalar(opened) is not None


async def create_invites(
    session: AsyncSession,
    actor: WorkspaceAccess,
    *,
    emails: list[str],
    role: Role,
    clearance_rank: int,
    projects: list[InviteProject],
    all_projects: bool = True,
    is_external: bool = False,
    group_ids: Collection[uuid.UUID] = (),
    conversation_ids: list[uuid.UUID] | None = None,
    private_conversation_ids: Sequence[uuid.UUID] = (),
) -> InviteBulkResult:
    """Invite each email with the same role, clearance and projects.

    Emails that already belong to a member are skipped. A new invite takes the place
    of the one of the same email that nobody accepted. Guests are invited to conversations
    (``conversation_ids``, checked by ``syna.messaging.guests``), never to projects.
    """
    if (role is Role.GUEST) != (conversation_ids is not None) or (
        role is Role.GUEST and (projects or group_ids)
    ):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "invite.guest_role",
            "Guests are invited to conversations, not to projects: use the guest invitation",
        )
    # Invites of a workspace are created one transaction at a time, so a replaced
    # pending invite is always seen and made anew by the next one.
    workspace = await session.scalar(
        select(Workspace).where(Workspace.id == actor.workspace_id).with_for_update(key_share=True)
    )
    if workspace is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "workspace.not_found", "Workspace not found")
    if workspace.kind is WorkspaceKind.PERSONAL:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "workspace.personal",
            "A personal workspace cannot have other members",
        )
    permissions.ensure_can_grant(actor, role=role, clearance_rank=clearance_rank)
    await service.ensure_level_exists(session, actor.workspace_id, clearance_rank)
    project_ids = {entry.project_id for entry in projects}
    if len(project_ids) != len(projects):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "invite.duplicate_project",
            "A project is listed twice",
        )
    known = await session.scalars(
        select(Project.id).where(
            Project.workspace_id == actor.workspace_id, Project.id.in_(project_ids)
        )
    )
    group_ids = list(dict.fromkeys(group_ids))
    await _ensure_can_put_in(session, actor, group_ids)
    limited = not all_projects and role not in (Role.OWNER, Role.ADMIN)
    if limited and not projects and not await _open_a_project(session, group_ids):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "invite.no_project",
            "Choose at least one project, or give access to every open project",
        )
    if is_external and (
        not limited
        or any(entry.role is Role.ADMIN for entry in projects)
        or await session.scalar(_managing(group_ids).limit(1)) is not None
    ):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "invite.external_limited",
            "An external person is a viewer or an editor of some projects only",
        )
    if set(known) != project_ids:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "invite.unknown_project",
            "A project does not belong to this workspace",
        )

    emails = list(dict.fromkeys(emails))
    members = set(
        await session.scalars(
            select(User.email)
            .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
            .where(WorkspaceMember.workspace_id == actor.workspace_id, User.email.in_(emails))
        )
    )
    inviter = await session.get(User, actor.user_id)
    inviter_name = inviter.name if inviter else None
    languages = await _languages(session, emails)
    expires_at = datetime.now(UTC) + timedelta(days=get_settings().invite_lifetime_days)
    result = InviteBulkResult(invites=[], skipped=[])
    for email in emails:
        if email in members:
            result.skipped.append(InviteSkipped(email=email, reason="already_member"))
            continue
        if role is not Role.GUEST:
            await _ensure_link_is_theirs(session, actor, email, group_ids)
        # The invite nobody accepted is made anew and keeps its id: rows may be assigned to it.
        # Who invites guests without being an admin never learns of another one.
        invite = await session.scalar(
            select(Invite)
            .where(
                Invite.workspace_id == actor.workspace_id,
                Invite.email == email,
                Invite.accepted_at.is_(None),
                _made_anew_by(actor, role),
            )
            .order_by(Invite.role == Role.GUEST, Invite.expires_at.desc(), Invite.id)
            .limit(1)
            .with_for_update()
            .execution_options(populate_existing=True)
        ) or Invite(workspace_id=actor.workspace_id, email=email)
        token = new_token()
        invite.role = role
        invite.clearance_rank = clearance_rank
        invite.all_projects = all_projects
        invite.is_external = is_external
        invite.project_memberships = [entry.model_dump(mode="json") for entry in projects]
        invite.group_ids = [str(value) for value in group_ids]
        invite.conversation_ids = [str(value) for value in conversation_ids or ()]
        invite.private_conversation_ids = [str(value) for value in private_conversation_ids]
        invite.token_hash = hash_token(token)
        invite.invited_by_id = actor.user_id
        invite.expires_at = expires_at
        invite.created_at = datetime.now(UTC)
        if not result.invites:
            await _ensure_within_duty(session, actor, invite)
        session.add(invite)
        await session.flush()
        await events.emit(
            session,
            "invite.create",
            workspace_id=actor.workspace_id,
            target_type="invite",
            target_id=invite.id,
            metadata={
                "email": email,
                "role": role,
                "clearance_rank": clearance_rank,
                "project_ids": sorted(str(project_id) for project_id in project_ids),
                "all_projects": all_projects,
                **({"external": True} if is_external else {}),
                **({"group_ids": sorted(group_ids)} if group_ids else {}),
                # Guests: how many channels they join, never which.
                **({"channels": len(conversation_ids)} if conversation_ids is not None else {}),
            },
        )
        link = invite_link(token)
        emailed = await mail.enqueue(
            session,
            invitation_email(
                invite, workspace, inviter, link, invitee_language=languages.get(email.lower())
            ),
            invitation=(invite.id, invite.token_hash),
        )
        result.invites.append(
            InviteCreated(
                **_invite_out(invite, inviter_name).model_dump(),
                token=token,
                link=link,
                emailed=emailed,
            )
        )
    return result


async def list_pending_invites(
    session: AsyncSession, workspace_id: uuid.UUID, *, invited_by_id: uuid.UUID | None = None
) -> list[InviteOut]:
    """The invites nobody accepted: an expired one is still there to renew or withdraw, unless
    the address joined or was invited again otherwise. Being a guest, or invited as one, does
    not take the place of an invite as a member."""
    newer = aliased(Invite)
    replaced = exists().where(
        newer.workspace_id == workspace_id,
        newer.email == Invite.email,
        newer.accepted_at.is_(None),
        tuple_(newer.expires_at, newer.id) > tuple_(Invite.expires_at, Invite.id),
        or_(newer.role != Role.GUEST, Invite.role == Role.GUEST),
    )
    joined = exists().where(
        WorkspaceMember.workspace_id == workspace_id,
        WorkspaceMember.user_id == User.id,
        User.email == func.lower(Invite.email),
        or_(WorkspaceMember.role != Role.GUEST, Invite.role == Role.GUEST),
    )
    inviter = aliased(User)
    stmt = (
        select(Invite, inviter.name)
        .outerjoin(inviter, inviter.id == Invite.invited_by_id)
        .where(
            Invite.workspace_id == workspace_id,
            Invite.accepted_at.is_(None),
            or_(Invite.expires_at > func.now(), and_(~replaced, ~joined)),
        )
        .order_by(Invite.created_at.desc(), Invite.id)
    )
    if invited_by_id is not None:
        stmt = stmt.where(Invite.invited_by_id == invited_by_id)
    rows = await session.execute(stmt)
    return [_invite_out(invite, invited_by_name) for invite, invited_by_name in rows]


async def _shown_to(
    session: AsyncSession, caller: WorkspaceAccess, invites: list[InviteOut]
) -> list[InviteOut]:
    """Who is not an admin is told of no project or conversation they do not reach."""
    if caller.role.at_least(Role.ADMIN):
        return invites
    own = await people_duty.own_projects(session, caller)
    return [
        invite.model_copy(
            update={
                "projects": [entry for entry in invite.projects if entry.project_id in own],
                "conversation_ids": [],
            }
        )
        for invite in invites
    ]


async def delete_invite(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    invite_id: uuid.UUID,
    *,
    clear: bool = False,
    reassign_to: uuid.UUID | None = None,
) -> None:
    """Withdraw an invite. The caller must be at a browser session: the choice reaches also
    rows a token does not."""
    from syna.databases import handover

    permissions.ensure_browser_session(principal)
    # Locked like an acceptance does: an invite accepted meanwhile is no longer pending.
    email = await handover.withdraw(
        session, principal, workspace_id, invite_id, clear=clear, reassign_to=reassign_to
    )
    await session.execute(delete(Invite).where(Invite.id == invite_id))
    await events.emit(
        session,
        "invite.revoke",
        workspace_id=workspace_id,
        target_type="invite",
        target_id=invite_id,
        metadata={
            "email": email,
            "assignments": "clear" if reassign_to is None else "reassign",
            **({"reassign_to": str(reassign_to)} if reassign_to is not None else {}),
        },
    )


async def close_links_of(
    session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    """What a person invited to with a duty they no longer have is not to be accepted. The
    invites stay, expired, for others to renew or withdraw: rows may be assigned to them."""
    now = datetime.now(UTC)
    closed = await session.execute(
        update(Invite)
        .where(
            Invite.workspace_id == workspace_id,
            Invite.invited_by_id == user_id,
            Invite.role != Role.GUEST,
            Invite.accepted_at.is_(None),
            Invite.expires_at > now,
        )
        .values(expires_at=now)
        .returning(Invite.id, Invite.email)
    )
    for invite_id, email in closed.all():
        await events.emit(
            session,
            "invite.revoke",
            workspace_id=workspace_id,
            target_type="invite",
            target_id=invite_id,
            metadata={"email": email},
        )


async def regenerate_invite(
    session: AsyncSession, actor: WorkspaceAccess, invite_id: uuid.UUID, principal: Principal
) -> InviteCreated:
    """Give an invite nobody accepted, expired or not, a new token and a new expiry; the
    previous link stops working.

    The caller must be at a browser session and able to grant what the invite grants, as
    when creating it.
    """
    permissions.ensure_browser_session(principal)
    # Locked like an acceptance does: an invite accepted meanwhile is no longer pending.
    invite = await session.scalar(
        select(Invite)
        .where(
            Invite.id == invite_id,
            Invite.workspace_id == actor.workspace_id,
            Invite.accepted_at.is_(None),
        )
        .with_for_update()
    )
    if invite is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "invite.not_found", "Invite not found")
    permissions.ensure_can_grant(actor, role=invite.role, clearance_rank=invite.clearance_rank)
    if not actor.role.at_least(Role.ADMIN) and invite.role is Role.GUEST:
        raise people_duty.needs_an_admin()
    # Of the groups, those that are still there and give no more than the caller has.
    there = list(await session.scalars(_groups_of(invite)))
    await _ensure_can_put_in(session, actor, there)
    invite.group_ids = [str(group_id) for group_id in there]
    await _ensure_within_duty(session, actor, invite)
    await _ensure_link_is_theirs(session, actor, invite.email, _group_ids(invite))
    # The new link is theirs, and holds as long as they may give what it does. One of a guest is
    # for the conversations of who invited: theirs only once it stopped working.
    if invite.role is not Role.GUEST or not await still_grants(session, invite):
        invite.invited_by_id = actor.user_id
    token = new_token()
    invite.token_hash = hash_token(token)
    invite.expires_at = datetime.now(UTC) + timedelta(days=get_settings().invite_lifetime_days)
    await session.flush()
    await events.emit(
        session,
        "invite.regenerate",
        workspace_id=actor.workspace_id,
        target_type="invite",
        target_id=invite.id,
        metadata={"email": invite.email},
    )
    inviter = await session.get(User, invite.invited_by_id) if invite.invited_by_id else None
    inviter_name = inviter.name if inviter else None
    link = invite_link(token)
    workspace = await session.get_one(Workspace, invite.workspace_id)
    languages = await _languages(session, [invite.email])
    emailed = await mail.enqueue(
        session,
        invitation_email(
            invite, workspace, inviter, link, invitee_language=languages.get(invite.email.lower())
        ),
        invitation=(invite.id, invite.token_hash),
    )
    return InviteCreated(
        **_invite_out(invite, inviter_name).model_dump(), token=token, link=link, emailed=emailed
    )


async def get_pending_invite(session: AsyncSession, token: str, *, lock: bool = False) -> Invite:
    """The invite for this token if it can still be accepted, otherwise 404: also when what
    it was for has gone since (:func:`still_grants`), before any account is created."""
    stmt = select(Invite).where(
        Invite.token_hash == hash_token(token),
        permissions.active_workspace(Invite.workspace_id),
        *_PENDING,
    )
    if lock:
        from syna.databases import handover

        # Before the invite: what is assigned to it is about to change hands.
        found = await session.scalar(stmt)
        if found is not None:
            await hold_groups(session, [found])
            await handover.hold_writers(session, found.workspace_id)
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    invite = await session.scalar(stmt)
    if invite is None:
        raise ApiError(
            status.HTTP_404_NOT_FOUND, "invite.not_found", "Invite not found or no longer valid"
        )
    if not await still_grants(session, invite):
        raise ApiError(
            status.HTTP_404_NOT_FOUND, "invite.not_found", "This invitation is no longer valid"
        )
    return invite


def _groups_of(invite: Invite) -> Select[tuple[uuid.UUID]]:
    """The groups of an invitation that are still there. An external person is in none that
    has them manage a project, also when it came to later."""
    group_ids = [uuid.UUID(value) for value in invite.group_ids]
    found = select(Group.id).where(
        Group.workspace_id == invite.workspace_id, Group.id.in_(group_ids)
    )
    if invite.is_external:
        found = found.where(Group.id.not_in(_managing(group_ids)))
    return found.order_by(Group.id)


@dataclass(frozen=True, slots=True)
class Given:
    """What an invitation gives to who accepts it now."""

    role: Role
    clearance_rank: int
    projects: list[InviteProject]
    full_group_ids: list[uuid.UUID]


async def given(session: AsyncSession, invite: Invite) -> Given:
    """Worked out as it will be on acceptance: by the same groups, with the same rules."""
    joined, full = await _groups_to_join(session, invite)
    projects = [InviteProject.model_validate(entry) for entry in invite.project_memberships]
    role, roles = await access_changes.foreseen(
        session,
        invite.workspace_id,
        role=invite.role,
        projects={entry.project_id: entry.role for entry in projects},
        all_projects=invite.all_projects,
        group_ids=joined,
    )
    ranks = await session.scalars(
        select(Group.clearance_rank).where(Group.id.in_(joined), Group.clearance_rank.is_not(None))
    )
    return Given(
        role,
        max(invite.clearance_rank, *ranks.all(), 0),
        [
            InviteProject(project_id=project_id, role=None if own is role else own)
            for project_id, own in roles.items()
        ],
        full,
    )


async def hold_groups(session: AsyncSession, invites: Iterable[Invite]) -> None:
    """Before an acceptance takes the projects: who changes a group, or whether a project it
    opens is private, takes the group first."""
    ids = {uuid.UUID(value) for invite in invites for value in invite.group_ids}
    if ids:
        await session.execute(
            select(Group.id).where(Group.id.in_(ids)).order_by(Group.id).with_for_update()
        )


async def _groups_to_join(
    session: AsyncSession, invite: Invite, *, lock: bool = False
) -> tuple[list[uuid.UUID], list[uuid.UUID]]:
    """The groups the person is put in, and those with no place left for them. Without those
    that were given a clearance above that of who invited since."""
    if not invite.group_ids or invite.role is Role.GUEST:
        return [], []
    if lock:
        # Before reading them: what waited for the lock may have filled one.
        await session.execute(_groups_of(invite).with_for_update())
    ceiling = invite.clearance_rank
    if invite.invited_by_id is not None:
        inviter = Principal(user_id=invite.invited_by_id, two_step_verified=True)
        found = await permissions.get_workspace_access(session, inviter, invite.workspace_id)
        ceiling = max(ceiling, found.clearance_rank if found else 0)
    people = (
        select(func.count())
        .where(GroupMember.group_id == Group.id, access_changes.not_ended(GroupMember.ends_at))
        .scalar_subquery()
    )
    joined, full = [], []
    for group_id, count in await session.execute(
        _groups_of(invite)
        .add_columns(people)
        .where(func.coalesce(Group.clearance_rank, 0) <= ceiling)
    ):
        (joined if count < groups_module.MAX_PEOPLE else full).append(group_id)
    return joined, full


async def accept_invite(session: AsyncSession, invite: Invite, user: User) -> None:
    """Make ``user`` a member with what the invite grants. The invite is for one email only.

    It grants what it says and nothing of other invites of the same address, whose links are in
    other hands. A guest who accepts another one keeps the better of the two."""
    if user.email != invite.email.lower():
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "invite.email_mismatch",
            "This invite was sent to a different email address",
        )
    # Someone joining waits for a write of the assistant that holds who reads the workspace's
    # content (``syna.ask.proposals``), or it waits for them.
    locked = await session.scalar(
        select(Workspace.id)
        .where(Workspace.id == invite.workspace_id, Workspace.trashed_at.is_(None))
        .with_for_update(key_share=True)
    )
    if locked is None:
        raise ApiError(
            status.HTTP_404_NOT_FOUND, "invite.not_found", "This invitation is no longer valid"
        )
    # Before the membership, in the order a change of a group takes them.
    groups, full = await _groups_to_join(session, invite, lock=True)
    member = await session.scalar(
        select(WorkspaceMember)
        .where(
            WorkspaceMember.workspace_id == invite.workspace_id, WorkspaceMember.user_id == user.id
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if member is None:
        # Two invites of the same person can be accepted at the same time.
        with raise_on_unique({"uq_workspace_members_workspace_id_user_id": _already_member}):
            await access_changes.join(
                session,
                invite.workspace_id,
                user.id,
                role=invite.role,
                clearance_rank=invite.clearance_rank,
                all_projects=invite.all_projects,
                is_external=invite.is_external,
            )
    elif member.role is Role.GUEST and member.status is MembershipStatus.ACTIVE:
        # As in a conversion: nothing left from before comes with it.
        await access_changes.take_from_projects(session, invite.workspace_id, user.id)
        await access_changes.give(
            session,
            member,
            role=invite.role,
            clearance_rank=max(member.given_clearance_rank, invite.clearance_rank),
            all_projects=invite.all_projects,
            is_external=invite.is_external,
        )
    else:
        raise _already_member()
    # A trashed project keeps its grant for restore. Purged projects are skipped.
    granted = {
        uuid.UUID(entry["project_id"]): Role(entry["role"]) if entry["role"] else None
        for entry in invite.project_memberships
    }
    existing = await session.scalars(
        select(Project.id)
        .where(Project.workspace_id == invite.workspace_id, Project.id.in_(granted))
        .with_for_update(read=True, key_share=True)
    )
    await access_changes.add_to_projects(
        session,
        invite.workspace_id,
        user.id,
        {project_id: granted[project_id] for project_id in existing},
        added_by_id=invite.invited_by_id,
    )
    await access_changes.join_groups(
        session, invite.workspace_id, user.id, groups, added_by_id=invite.invited_by_id
    )
    from syna.databases import handover

    invite.accepted_at = datetime.now(UTC)
    assigned = await handover.accepted(session, invite, user)
    await events.emit(
        session,
        "invite.accept",
        workspace_id=invite.workspace_id,
        actor_user_id=user.id,
        target_type="invite",
        target_id=invite.id,
        metadata={
            "email": user.email,
            "role": invite.role,
            "clearance_rank": invite.clearance_rank,
        },
    )
    await access_changes.announce(session, invite.workspace_id, [user.id])
    await handover.announce(session, invite, user, assigned)
    await group_notices.tell_full(session, invite, user.id, full)


def _waiting_as_member(workspace_id: uuid.UUID, user_id: uuid.UUID) -> Select[tuple[Invite]]:
    """The invites as a member still open for the address of a guest, the latest first."""
    return (
        select(Invite)
        .where(
            Invite.workspace_id == workspace_id,
            Invite.email == select(User.email).where(User.id == user_id).scalar_subquery(),
            Invite.accepted_at.is_(None),
            Invite.role != Role.GUEST,
        )
        .order_by(Invite.expires_at.desc(), Invite.id)
        .limit(1)
    )


async def hold_as_member(
    session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    """Before any other lock: what is assigned to the invite :func:`close_as_member` settles is
    about to change hands."""
    from syna.databases import handover

    if await session.scalar(_waiting_as_member(workspace_id, user_id)) is not None:
        await handover.hold_writers(session, workspace_id)


async def close_as_member(
    session: AsyncSession, workspace_id: uuid.UUID, user: User
) -> tuple[Invite, User, list[uuid.UUID]] | None:
    """An admin made a guest a member while an invite as a member waited for them: it is
    settled as if accepted. Returns what ``handover.announce`` needs."""
    from syna.databases import handover

    invite = await session.scalar(_waiting_as_member(workspace_id, user.id).with_for_update())
    if invite is None:
        return None
    invite.accepted_at = datetime.now(UTC)
    return invite, user, await handover.accepted(session, invite, user)


# --- Endpoints for who looks after the people -------------------------------

router = APIRouter(prefix="/workspaces/{workspace_id}/invites", tags=["invites"])

LooksAfterPeople = Annotated[WorkspaceAccess, Depends(require_duty(Duty.PEOPLE))]


@router.get("")
async def list_invites(access: LooksAfterPeople, session: SessionDep) -> list[InviteOut]:
    """Invites that nobody accepted yet. The link of an expired one no longer works until it
    is regenerated (`expires_at`)."""
    return await _shown_to(
        session, access, await list_pending_invites(session, access.workspace_id)
    )


@router.post("", status_code=status.HTTP_201_CREATED, responses=responses(409))
async def create_invite(
    payload: InviteCreate, access: LooksAfterPeople, principal: PrincipalDep, session: SessionDep
) -> InviteCreated:
    """Invite an email to the workspace. The response carries the invitation link, shown once.

    Any invitation adds a reader of the workspace, so it needs a browser session.
    """
    permissions.ensure_browser_session(principal)
    result = await create_invites(
        session,
        access,
        emails=[payload.email],
        role=payload.role,
        clearance_rank=payload.clearance_rank,
        projects=payload.projects,
        all_projects=payload.all_projects,
        is_external=payload.is_external,
        group_ids=payload.group_ids,
    )
    if result.skipped:
        raise ApiError(
            status.HTTP_409_CONFLICT, "member.already_member", "This user is already a member"
        )
    await session.commit()
    return result.invites[0]


@router.post("/bulk", status_code=status.HTTP_201_CREATED, responses=responses(409))
async def create_invites_in_bulk(
    payload: InviteBulkCreate,
    access: LooksAfterPeople,
    principal: PrincipalDep,
    session: SessionDep,
) -> InviteBulkResult:
    """Invite several emails at once with the same role, clearance and projects."""
    permissions.ensure_browser_session(principal)
    result = await create_invites(
        session,
        access,
        emails=payload.emails,
        role=payload.role,
        clearance_rank=payload.clearance_rank,
        projects=payload.projects,
        all_projects=payload.all_projects,
        is_external=payload.is_external,
        group_ids=payload.group_ids,
    )
    await session.commit()
    return result


@router.get("/{invite_id}/assignments", responses=responses(404))
async def count_invite_assignments(
    invite_id: uuid.UUID, access: LooksAfterPeople, principal: PrincipalDep, session: SessionDep
) -> InviteAssignments:
    """How many rows you can read are assigned to an invited person, to say before withdrawing
    the invite. Databases you cannot open are never counted."""
    from syna.databases import handover

    known = select(Invite.id).where(
        Invite.id == invite_id,
        Invite.workspace_id == access.workspace_id,
        Invite.accepted_at.is_(None),
    )
    if await session.scalar(known) is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "invite.not_found", "Invite not found")
    return InviteAssignments(
        count=await handover.assignments(session, principal, access.workspace_id, invite_id)
    )


@router.post("/preview")
async def preview_invite(
    payload: InviteReach, access: LooksAfterPeople, session: SessionDep
) -> InviteReachOut:
    """What an invitation with these projects and groups would give. Nothing is sent."""
    await _ensure_can_put_in(session, access, payload.group_ids)
    invite = Invite(
        workspace_id=access.workspace_id,
        role=payload.role,
        clearance_rank=payload.clearance_rank,
        all_projects=payload.all_projects,
        is_external=payload.is_external,
        project_memberships=[entry.model_dump(mode="json") for entry in payload.projects],
        group_ids=[str(value) for value in payload.group_ids],
        invited_by_id=access.user_id,
    )
    await _ensure_within_duty(session, access, invite)
    found = await given(session, invite)
    told = found.projects
    if not access.role.at_least(Role.ADMIN):
        own = await people_duty.own_projects(session, access)
        told = [entry for entry in told if entry.project_id in own]
    return InviteReachOut(
        role=found.role,
        clearance_rank=found.clearance_rank,
        projects=told,
        hidden_projects=len(found.projects) - len(told),
        full_group_ids=found.full_group_ids,
    )


@router.delete(
    "/{invite_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(404, 409),
)
async def revoke_invite(
    invite_id: uuid.UUID,
    access: LooksAfterPeople,
    principal: PrincipalDep,
    session: SessionDep,
    assignments: Annotated[
        Literal["clear"] | None,
        Query(description="`clear`: leave the rows assigned to the person unassigned."),
    ] = None,
    reassign_to: Annotated[
        uuid.UUID | None,
        Query(description="Pass the rows assigned to the person to this member (a user id)."),
    ] = None,
) -> None:
    """Withdraw an invite. It needs a browser session. Rows of databases can be assigned to the
    invited person: say what becomes of them with `assignments=clear` or `reassign_to`. The
    choice applies to every database of the workspace, also those you cannot open.

    Without a choice nothing changes and the answer is 409 `invite.has_assignments`, with the
    `count` of the rows you can read, unless there is none. Only an admin passes them on."""
    if not access.role.at_least(Role.ADMIN):
        role = await session.scalar(
            select(Invite.role).where(
                Invite.id == invite_id, Invite.workspace_id == access.workspace_id
            )
        )
        # Whom a row is assigned to may read it, also where the caller does not.
        if role in (Role.OWNER, Role.ADMIN) or reassign_to is not None:
            raise people_duty.needs_an_admin()
    await delete_invite(
        session,
        principal,
        access.workspace_id,
        invite_id,
        clear=assignments is not None,
        reassign_to=reassign_to,
    )
    await session.commit()


@router.post("/{invite_id}/regenerate", responses=responses(404))
async def regenerate_invite_link(
    invite_id: uuid.UUID, access: LooksAfterPeople, principal: PrincipalDep, session: SessionDep
) -> InviteCreated:
    """Replace the link of an invite, for example when it was lost or it expired.

    The previous link stops working; the new one is shown once and the invite
    gets a new expiry. It needs a browser session, like creating it.
    """
    invite = await regenerate_invite(session, access, invite_id, principal)
    await session.commit()
    return invite
