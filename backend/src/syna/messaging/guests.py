"""Guests: external people who take part only in the conversations they were added to.

A guest is a workspace member with the role ``guest``. ``syna.permissions``
gives them no project and keeps them out of every workspace route that does not
ask for guests; ``syna.messaging.access`` lets them read the channels they are a
member of (up to their clearance) and their direct conversations. They are never
in an audience of the memory (``syna.audiences``).

* Who brings guests in follows the workspace setting ``guests``: ``off``
  (nobody), ``admins`` (the default) or ``managers`` (admins, and the managers of
  every channel concerned). A guest never manages a channel.
* An invitation names channels and group conversations; accepting it creates the
  account without a personal workspace and adds the person to those that still
  exist. A group has no managers: only those the setting lets bring guests in
  without managing anything (admins) name one, and they confirm that the guest
  reads everything already said there, as when a guest is added to it.
* A guest opens direct conversations only with people they already share a
  conversation with (``conversations.open_direct``).
* Becoming a member is an explicit admin action that states what the person
  gains (:func:`conversion_preview`, :func:`convert`), recorded as
  ``member.convert_guest``.
"""

import uuid
from datetime import datetime
from typing import Literal

from fastapi import status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions, realtime
from syna.audiences import service as audiences
from syna.auth.models import User, avatar_url
from syna.auth.principal import principal_of_user
from syna.errors import ApiError
from syna.messaging import conversations, presence
from syna.messaging.access import (
    ConversationAccess,
    access_from_row,
    active_conversation,
    lock_person,
    readable_conversations,
    require_access,
)
from syna.messaging.models import (
    AuthorKind,
    Conversation,
    ConversationKind,
    ConversationMember,
    Message,
)
from syna.messaging.schemas import StatusOut
from syna.pages.models import Page
from syna.permissions import Principal, Role, WorkspaceAccess
from syna.realtime import Presence
from syna.workspaces import access as access_changes
from syna.workspaces import invites
from syna.workspaces import people as known_people
from syna.workspaces import service as workspaces
from syna.workspaces import settings as workspace_settings
from syna.workspaces.models import (
    Action,
    Invite,
    Project,
    ProjectVisibility,
    Workspace,
    WorkspaceMember,
)
from syna.workspaces.schemas import Email, InviteBulkResult

# Channels one invitation may name.
MAX_INVITE_CONVERSATIONS = 20

MemberRole = Literal[Role.ADMIN, Role.EDITOR, Role.VIEWER]


class GuestInvite(BaseModel):
    emails: list[Email] = Field(min_length=1, max_length=50)
    conversation_ids: list[uuid.UUID] = Field(
        min_length=1,
        max_length=MAX_INVITE_CONVERSATIONS,
        description="The channels and group conversations the guests join on acceptance.",
    )
    clearance_rank: int | None = Field(
        default=None,
        description="Highest level of the channels a guest may be added to. Defaults to the "
        "highest level among the named channels.",
    )
    confirm_history: bool = Field(
        default=False,
        description="Required when a group conversation is named: the guests read everything "
        "already said in it (without it: 409 `conversation.confirmation_required`).",
    )


class GuestConversion(BaseModel):
    role: MemberRole
    clearance_rank: int = Field(description="Rank of an existing level.")
    confirm: bool = Field(
        default=False,
        description="Required: the person starts reading projects (see the conversion preview).",
    )


class GainedProject(BaseModel):
    id: uuid.UUID
    name: str


class GuestConversionPreview(BaseModel):
    """What a guest would read as a member, beyond their conversations."""

    role: Role
    clearance_rank: int
    projects: list[GainedProject] = Field(description="Projects they would reach.")
    pages: int = Field(description="Pages they would read in those projects.")
    channels: int = Field(description="Public channels they would read.")


class Contact(BaseModel):
    user_id: uuid.UUID
    name: str
    avatar_url: str | None = Field(
        default=None, description="The person's profile photo, or null for their initials."
    )
    is_guest: bool
    presence: Presence
    status: StatusOut | None
    notifications_paused_until: datetime | None


def _forbidden(code: str, detail: str, **params: object) -> ApiError:
    return ApiError(status.HTTP_403_FORBIDDEN, code, detail, params=params)


def _unprocessable(code: str, detail: str) -> ApiError:
    return ApiError(status.HTTP_422_UNPROCESSABLE_CONTENT, code, detail)


async def _role(session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID) -> Role | None:
    return await session.scalar(
        select(WorkspaceMember.role).where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == user_id,
            permissions.HAS_ACCESS,
        )
    )


async def is_guest(session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    return await _role(session, workspace_id, user_id) is Role.GUEST


async def may_bring_guests(
    session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID, *, manages: bool
) -> bool:
    """``manages``: the channel or the page a guest is brought to; admins need not."""
    role = await session.scalar(
        select(WorkspaceMember.role).where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == user_id,
            permissions.HAS_ACCESS,
            permissions.may(Action.GUESTS, workspace_id, user_id, WorkspaceMember.role),
        )
    )
    return role is not None and (manages or role.at_least(Role.ADMIN))


async def _ensure_can_bring_guests(
    session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID, *, manages: bool
) -> None:
    """Refuse unless the workspace setting ``guests`` lets this person bring guests in."""
    if await may_bring_guests(session, workspace_id, user_id, manages=manages):
        return
    workspace = await session.get_one(Workspace, workspace_id)
    setting = workspace_settings.get_settings(workspace).guests
    if setting == "off":
        raise _forbidden("guest.not_allowed", "This workspace does not allow guests")
    raise _forbidden(
        "guest.not_allowed_for_you",
        "Only admins can bring guests in"
        if setting == "admins"
        else "Only admins and the managers of the channel can bring guests in",
        setting=setting,
    )


async def ensure_can_add(
    session: AsyncSession,
    principal: Principal,
    access: ConversationAccess,
    user_id: uuid.UUID,
    *,
    is_manager: bool,
) -> bool:
    """Whether a guest may be added to the channel by the caller (raises when the caller may
    not); false when the guest's clearance is below the level of the channel.

    Always a person at a browser: whatever the channel, its history goes to someone outside
    the company.
    """
    permissions.ensure_browser_session(principal)
    conversation = access.conversation
    if is_manager:
        raise _unprocessable("conversation.guest_cannot_manage", "A guest cannot manage a channel")
    await _ensure_can_bring_guests(
        session, conversation.workspace_id, access.user_id, manages=access.can_manage
    )
    return bool(
        await permissions.guests_with_access(
            session, conversation.workspace_id, conversation.level_rank, [user_id]
        )
    )


async def ensure_can_bring_to_group(session: AsyncSession, access: ConversationAccess) -> None:
    """A guest joins a group conversation as one joins a channel: brought in by someone the
    workspace setting ``guests`` allows (a group has no managers). Everything already said
    goes to someone outside the company; the caller has checked the browser session."""
    await _ensure_can_bring_guests(
        session, access.conversation.workspace_id, access.user_id, manages=False
    )


# --- Invitations -------------------------------------------------------------


async def invite_guests(
    session: AsyncSession, principal: Principal, access: WorkspaceAccess, payload: GuestInvite
) -> InviteBulkResult:
    """Invite people as guests of some channels of the workspace.

    Always a person at a browser: whatever the channels, it opens them to someone outside
    the company.
    """
    permissions.ensure_browser_session(principal)
    channels: list[ConversationAccess] = []
    for conversation_id in dict.fromkeys(payload.conversation_ids):
        found = await require_access(session, principal, conversation_id)
        conversation = found.conversation
        if conversation.workspace_id != access.workspace_id:
            raise ApiError(
                status.HTTP_404_NOT_FOUND, "conversation.not_found", "Conversation not found"
            )
        if conversation.kind is ConversationKind.DIRECT or conversation.archived_at:
            raise _unprocessable(
                "guest.not_a_channel",
                "Guests are invited to channels and group conversations that are not "
                "archived; they open direct conversations themselves",
            )
        channels.append(found)
    groups = [found for found in channels if found.conversation.kind is ConversationKind.GROUP]
    for found in groups:
        people = len(found.conversation.participant_ids or ()) + len(set(payload.emails))
        if people > conversations.MAX_DIRECT_PARTICIPANTS:
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "conversation.too_many_participants",
                f"A group conversation has at most {conversations.MAX_DIRECT_PARTICIPANTS} people",
                params={"max": conversations.MAX_DIRECT_PARTICIPANTS},
            )
    await _ensure_can_bring_guests(
        session,
        access.workspace_id,
        access.user_id,
        manages=all(channel.can_manage for channel in channels),
    )
    highest = max(channel.conversation.level_rank or 0 for channel in channels)
    clearance = highest if payload.clearance_rank is None else payload.clearance_rank
    if clearance < highest:
        raise _unprocessable(
            "guest.clearance_below_channel",
            "The clearance of the guests is below the level of a channel they are invited to",
        )
    if groups and not payload.confirm_history:
        said = await session.scalar(
            select(func.count())
            .select_from(Message)
            .where(
                Message.conversation_id.in_([found.conversation.id for found in groups]),
                Message.deleted_at.is_(None),
                Message.author_kind != AuthorKind.SYSTEM,
            )
        )
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "conversation.confirmation_required",
            "The guests will read everything already said in the group conversations: "
            "confirm that they should",
            params={"change": "history", "messages": said or 0},
        )
    return await invites.create_invites(
        session,
        access,
        emails=payload.emails,
        role=Role.GUEST,
        clearance_rank=clearance,
        projects=[],
        conversation_ids=[channel.conversation.id for channel in channels],
        private_conversation_ids=[
            channel.conversation.id for channel in channels if channel.conversation.is_private
        ],
    )


async def _still_granted(
    session: AsyncSession, invite: Invite, *, include_trashed_projects: bool = False
) -> list[Conversation]:
    """The conversations of a guest invitation it still opens, read again at acceptance.

    Nothing once the workspace has guests switched off or the inviter may no longer bring
    guests in. Otherwise each channel that still exists, is not archived, is within the
    invitation's clearance, is still reachable by the inviter (and managed by them when
    they are not an admin), and is not private unless it already was when invited; and
    each group conversation the inviter, still an admin, is still in and that is not full.
    """
    if invite.role is not Role.GUEST or invite.invited_by_id is None:
        return []
    workspace = await session.get(Workspace, invite.workspace_id, populate_existing=True)
    if workspace is None or not await may_bring_guests(
        session, workspace.id, invite.invited_by_id, manages=True
    ):
        return []
    role = await _role(session, workspace.id, invite.invited_by_id)
    is_admin = role is not None and role.at_least(Role.ADMIN)
    inviter = await principal_of_user(session, invite.invited_by_id)
    private_when_invited = set(invite.private_conversation_ids)
    granted = []
    for value in invite.conversation_ids:
        conversation = await session.get(Conversation, uuid.UUID(value))
        if (
            conversation is None
            or conversation.workspace_id != invite.workspace_id
            or conversation.kind is ConversationKind.DIRECT
            or conversation.archived_at is not None
            or (conversation.level_rank or 0) > invite.clearance_rank
            or (conversation.is_private and value not in private_when_invited)
            or (
                conversation.kind is ConversationKind.GROUP
                and len(conversation.participant_ids or ()) >= conversations.MAX_DIRECT_PARTICIPANTS
            )
        ):
            continue
        row = (
            await session.execute(
                readable_conversations(
                    inviter, include_trashed_projects=include_trashed_projects
                ).where(Conversation.id == conversation.id)
            )
        ).one_or_none()
        if row is None:
            continue
        if is_admin or access_from_row(inviter, row).can_manage:
            granted.append(conversation)
    return granted


async def _grants_something(session: AsyncSession, invite: Invite) -> bool:
    return invite.role is not Role.GUEST or bool(await _still_granted(session, invite))


invites.check_on_acceptance(_grants_something)


async def _hold_grant(session: AsyncSession, invite: Invite) -> None:
    """Hold what a guest invitation grants until the acceptance ends, before reading it again.

    The inviter first (account and membership, as whatever acts for a person locks them),
    then the conversations in id order, as every change of their members locks them: a
    removal, a suspension, a demotion or a departure that started meanwhile is seen once it
    is done, and one that starts later waits for the acceptance. What was read before is
    read again.
    """
    if invite.invited_by_id is None:
        return
    await lock_person(session, invite.invited_by_id, invite.workspace_id)
    conversation_ids = sorted({uuid.UUID(value) for value in invite.conversation_ids})
    await session.execute(
        select(Conversation)
        .where(Conversation.id.in_(conversation_ids))
        .order_by(Conversation.id)
        .with_for_update(**conversations.ROW_LOCK)
        .execution_options(populate_existing=True)
    )
    await session.execute(
        select(ConversationMember)
        .where(
            ConversationMember.conversation_id.in_(conversation_ids),
            ConversationMember.user_id == invite.invited_by_id,
        )
        .execution_options(populate_existing=True)
    )


async def _remember_conversations(
    session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    """The private conversations a former guest is in now include them in what they have in
    memory."""
    private = await session.scalars(
        select(Conversation.audience_id)
        .join(ConversationMember, ConversationMember.conversation_id == Conversation.id)
        .where(
            ConversationMember.user_id == user_id,
            Conversation.workspace_id == workspace_id,
            Conversation.is_private,
            Conversation.audience_id.is_not(None),
        )
    )
    for audience_id in private.all():
        await audiences.add_audience_members(session, audience_id, [user_id])


async def _on_invite_accept(session: AsyncSession, event: events.Event) -> None:
    """A guest who accepts joins the channels and groups of the invitation that are still
    open to them."""
    if event.actor_user_id is None:
        return
    if event.metadata.get("role") != Role.GUEST:
        if event.workspace_id is not None:
            await _remember_conversations(session, event.workspace_id, event.actor_user_id)
        return
    invite = await session.get(Invite, uuid.UUID(str(event.target_id)))
    if invite is None:
        return
    user_id = event.actor_user_id
    await _hold_grant(session, invite)
    granted = await _still_granted(session, invite, include_trashed_projects=True)
    if not await session.scalar(
        select(Conversation.id)
        .where(
            Conversation.id.in_([conversation.id for conversation in granted]),
            active_conversation(Conversation.id),
        )
        .limit(1)
    ):
        raise ApiError(
            status.HTTP_404_NOT_FOUND, "invite.not_found", "This invitation is no longer valid"
        )
    for conversation in granted:
        present = await session.scalar(
            select(ConversationMember.id).where(
                ConversationMember.conversation_id == conversation.id,
                ConversationMember.user_id == user_id,
            )
        )
        if present is not None:
            continue
        if conversation.kind is ConversationKind.GROUP:
            member = await conversations.add_invited_guest(session, conversation, user_id)
            if member is None:
                continue
        else:
            member = await conversations._add_member(session, conversation, user_id)
        await conversations._emit(
            session, conversation, "conversation_member.add", user_id=user_id, via="guest_invite"
        )
        await conversations.publish_member_added(session, conversation, member)


events.subscribe(_on_invite_accept, actions=("invite.accept",))


# --- The people a guest sees --------------------------------------------------


async def contacts(
    session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID
) -> list[Contact]:
    """The people who share a conversation of the workspace with the caller, with their
    presence and status. All a guest learns about the people of the workspace."""
    people = await conversations.shared_with(session, workspace_id, user_id)
    known = await known_people.seen(session, Principal(user_id=user_id), workspace_id)
    people = people if known is None else people & known
    people = await permissions.members_with_access(session, workspace_id, people, guests=True)
    rows = (
        await session.execute(
            select(User.id, User.name, User.avatar_key, WorkspaceMember.role)
            .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
            .where(WorkspaceMember.workspace_id == workspace_id, User.id.in_(people))
            .order_by(User.name, User.id)
        )
    ).all()
    shown = await presence.availability(session, [row.id for row in rows])
    return [
        Contact(
            user_id=row.id,
            name=row.name,
            avatar_url=avatar_url(row.id, row.avatar_key),
            is_guest=row.role is Role.GUEST,
            presence=shown[row.id].presence,
            status=shown[row.id].status,
            notifications_paused_until=shown[row.id].notifications_paused_until,
        )
        for row in rows
    ]


# --- Becoming a member --------------------------------------------------------


async def _guest(session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID):
    member = await session.scalar(
        select(WorkspaceMember)
        .where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == user_id,
            WorkspaceMember.role == Role.GUEST,
        )
        .with_for_update()
    )
    if member is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "guest.not_found", "Guest not found")
    return member


async def conversion_preview(
    session: AsyncSession,
    actor: WorkspaceAccess,
    user_id: uuid.UUID,
    *,
    role: Role,
    clearance_rank: int,
) -> GuestConversionPreview:
    """What the guest would read as a member with this role and clearance."""
    await _guest(session, actor.workspace_id, user_id)
    permissions.ensure_can_grant(actor, role=role, clearance_rank=clearance_rank)
    await workspaces.ensure_level_exists(session, actor.workspace_id, clearance_rank)
    stmt = select(Project.id, Project.name).where(
        Project.workspace_id == actor.workspace_id, permissions.active_project(Project.id)
    )
    if not role.at_least(Role.ADMIN):
        stmt = stmt.where(Project.visibility == ProjectVisibility.WORKSPACE)
    projects = (await session.execute(stmt.order_by(Project.name, Project.id))).all()
    project_ids = [row.id for row in projects]
    pages = await session.scalar(
        select(func.count()).where(
            Page.audience_id.is_(None),
            Page.project_id.in_(project_ids),
            Page.level_rank <= clearance_rank,
            Page.trashed_at.is_(None),
        )
    )
    channels = await session.scalar(
        select(func.count()).where(
            Conversation.project_id.in_(project_ids),
            Conversation.level_rank <= clearance_rank,
            ~Conversation.is_private,
            Conversation.page_id.is_(None) | Conversation.audience_id.is_(None),
            Conversation.archived_at.is_(None),
        )
    )
    return GuestConversionPreview(
        role=role,
        clearance_rank=clearance_rank,
        projects=[GainedProject(id=row.id, name=row.name) for row in projects],
        pages=pages or 0,
        channels=channels or 0,
    )


async def convert(
    session: AsyncSession,
    principal: Principal,
    actor: WorkspaceAccess,
    user_id: uuid.UUID,
    payload: GuestConversion,
) -> GuestConversionPreview:
    """Make a guest a member. The caller confirms having seen what they gain.

    Always a person at a browser: the conversion gives projects, a token never grants that.
    """
    permissions.ensure_browser_session(principal)
    if payload.confirm:
        await invites.hold_as_member(session, actor.workspace_id, user_id)
    gain = await conversion_preview(
        session, actor, user_id, role=payload.role, clearance_rank=payload.clearance_rank
    )
    if not payload.confirm:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "guest.confirmation_required",
            "The person starts reading projects of the workspace: check the conversion preview "
            "and confirm",
            params={"projects": len(gain.projects), "pages": gain.pages},
        )
    member = await _guest(session, actor.workspace_id, user_id)
    # What they gain is what the preview counted: nothing left from before comes with it.
    await access_changes.take_from_projects(session, actor.workspace_id, user_id)
    await access_changes.give(
        session,
        member,
        role=payload.role,
        clearance_rank=payload.clearance_rank,
        all_projects=True,
    )
    await _remember_conversations(session, actor.workspace_id, user_id)
    user = await session.get_one(User, user_id)
    invite = await invites.close_as_member(session, actor.workspace_id, user)
    await events.emit(
        session,
        "member.convert_guest",
        workspace_id=actor.workspace_id,
        target_type="user",
        target_id=user_id,
        metadata={
            "email": user.email,
            "from": Role.GUEST,
            "to": payload.role,
            "clearance_rank": payload.clearance_rank,
            "projects": len(gain.projects),
            "pages": gain.pages,
        },
    )
    await access_changes.announce(session, actor.workspace_id, [user_id])
    if invite is not None:
        from syna.databases import handover

        await handover.announce(session, *invite)
    await realtime.publish_ephemeral(
        session,
        "access.changed",
        {"workspace_id": actor.workspace_id},
        realtime.to_users([user_id]),
    )
    return gain
