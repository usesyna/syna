"""Who can read a conversation: the one rule every messaging query goes through.

* A public channel is content of its project at its level: it is readable by
  whoever ``syna.permissions`` lets see that project up to that level.
* A private channel adds a condition: being one of its members.
* The conversation of a row is a public channel that is readable only while the row is no
  more restricted than it (:func:`row_open`): a row made more confidential, limited to some
  people, moved to another project or put in the trash closes its conversation until someone
  who can open the row opens it again. A guest never reads it.
* A direct or group conversation is readable by its participants while their
  membership of the workspace gives access.
* A guest of the workspace reads the channels they are a member of, up to their
  clearance, and their direct conversations; nothing else, public channels
  included.

Nothing else opens a conversation: workspace owners and admins and instance
admins read the private channels and direct conversations they are part of,
like anyone else. A personal access token reaches conversations, public
channels included, only when it was created with ``include_conversations``
(``permissions.reaches_conversations``); one that is limited to some projects
or capped to a level never reaches direct conversations, which have neither.

Everyone who can read a conversation can post in it.

Bots are the exception to all of the above: a bot reads exactly the
conversations it was added to (``syna.messaging.bots``), whatever their
project, level or audience, and nothing else. Even there it never reads what
comes from the memory, which its readers may read and it may not: answers of
the assistant and posts of rules, nor what happened to the conversation
(system messages): :func:`deliverable_to_bots`, in its history, its reads, its
stream (replay included) and its outgoing events.

Forward checks (what a caller reaches): :func:`readable_conversations`,
:func:`get_access`, :func:`require_access`. Reverse lookup (who reaches a
conversation, for realtime delivery and notifications): :func:`readers`.

Every conversation belongs to one workspace, whose access decides who reads it.
Its members also find it listed in the other workspaces they open when it is a
direct or group conversation, or a channel shown in all workspaces
(:func:`shown_in`): that only places it in a list, and the access stays that of
its own workspace.
"""

import uuid
from collections.abc import Collection
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, status
from sqlalchemy import ColumnElement, Row, Select, Text, and_, cast, false, func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna import permissions, realtime
from syna.audiences.models import AudienceMember
from syna.audit import router as audit
from syna.audit.models import AuditEvent
from syna.auth.models import User
from syna.auth.principal import PrincipalDep
from syna.auth.token_locks import lock_token_owner_for_call
from syna.db import SessionDep
from syna.errors import ApiError, declares
from syna.messaging.models import (
    RULE_SOURCE_PREFIX,
    AuthorKind,
    Conversation,
    ConversationKind,
    ConversationMember,
    Message,
)
from syna.pages.models import Page
from syna.permissions import Principal, Role
from syna.workspaces.models import WorkspaceMember


@dataclass(frozen=True, slots=True)
class ConversationAccess:
    """A conversation the caller can read, and what they are in it."""

    conversation: Conversation
    user_id: uuid.UUID
    # None when the caller reads a public channel without having joined it.
    member: ConversationMember | None
    # Role and clearance of the caller in the project of a channel; None for a
    # direct conversation.
    role: Role | None
    clearance_rank: int | None
    # The caller is a bot added to the conversation: it is never a member and manages nothing.
    is_bot: bool = False

    @property
    def can_manage(self) -> bool:
        """Channel managers, and the admins of the project among those who can read it."""
        if self.conversation.kind is not ConversationKind.CHANNEL:
            return False
        is_manager = self.member is not None and self.member.is_manager
        return is_manager or (self.role is not None and self.role.at_least(Role.ADMIN))


# Authors whose messages bots never receive.
_NOT_FOR_BOTS = (AuthorKind.ASSISTANT, AuthorKind.SYSTEM)


def deliverable_to_bots(message: Message) -> bool:
    """Whether a bot of the conversation may read this message: not what comes from the
    memory (answers of the assistant, posts of rules), nor what happened to the
    conversation (system messages)."""
    source = (message.integration or {}).get("source") or ""
    return message.author_kind not in _NOT_FOR_BOTS and not source.startswith(RULE_SOURCE_PREFIX)


def deliverable_to_bots_clause() -> ColumnElement[bool]:
    """:func:`deliverable_to_bots` as a condition on ``Message``."""
    return and_(
        Message.author_kind.not_in(_NOT_FOR_BOTS),
        func.coalesce(Message.integration["source"].astext, "").not_like(f"{RULE_SOURCE_PREFIX}%"),
    )


def may_wake_assistant(principal: Principal) -> bool:
    """Whether what this caller posts may wake the assistant: a person at a browser session.

    An access token (the API or the agent server) never does, so the assistant
    never answers with more than the token's restrictions allow; nor does a bot.
    Webhooks, rules and system messages are not posted by a principal and never do.
    """
    return principal.token_id is None and not principal.is_bot


def reaches_direct(principal: Principal) -> bool:
    return (
        permissions.reaches_conversations(principal)
        and principal.project_ids is None
        and principal.max_level_rank is None
    )


def row_open() -> ColumnElement[bool]:
    """Whether a conversation is of no row, or its row is live and gives it its readers: the
    same project, no higher level and, for a restricted row, the same audience."""
    return or_(
        Conversation.page_id.is_(None),
        select(Page.id)
        .where(
            Page.id == Conversation.page_id,
            Page.trashed_at.is_(None),
            Page.audience_id.is_not_distinct_from(Conversation.audience_id),
            Page.project_id == Conversation.project_id,
            Page.level_rank <= Conversation.level_rank,
        )
        .correlate(Conversation)
        .exists(),
    )


def limited_row() -> ColumnElement[bool]:
    """Whether it is the conversation of a row that only some people read."""
    return and_(Conversation.page_id.is_not(None), Conversation.audience_id.is_not(None))


def active_conversation(
    conversation_id: ColumnElement[uuid.UUID], *, limited: bool = False
) -> ColumnElement[bool]:
    """Whether the conversation's owning workspace and project are live. The one of a
    restricted row counts only with ``limited``, for what acts as a person who reads it:
    bots, webhooks and guests have no part in it."""
    return conversation_id.in_(
        select(Conversation.id).where(
            permissions.active_workspace(Conversation.workspace_id),
            row_open(),
            true() if limited else ~limited_row(),
            or_(
                Conversation.project_id.is_(None),
                permissions.active_project(Conversation.project_id),
            ),
        )
    )


def readable_conversations(
    principal: Principal,
    *,
    workspace_id: uuid.UUID | None = None,
    include_trashed_projects: bool = False,
    scope=None,
) -> Select[tuple[Conversation, ConversationMember | None, Role | None, int | None]]:
    """``SELECT conversation, membership of the caller, role and clearance in the project``
    for every conversation the principal can read. Include trashed projects only
    when validating grants that take effect on restore."""
    if scope is None:
        scope = permissions.access_scope(
            principal, workspace_id=workspace_id, include_trashed_projects=include_trashed_projects
        ).cte()
    is_member = ConversationMember.id.is_not(None)
    channel = and_(
        Conversation.kind == ConversationKind.CHANNEL,
        scope.c.project_id.is_not(None),
        row_open(),
        or_(~Conversation.is_private, is_member),
        or_(~limited_row(), permissions.audience_visible(principal, Conversation.audience_id)),
    )
    # Guests reach no project: the channels they were added to, up to their clearance.
    guests = permissions.guest_scope(principal, workspace_id=workspace_id).subquery()
    guest_channel = and_(
        Conversation.kind == ConversationKind.CHANNEL,
        Conversation.page_id.is_(None),
        is_member,
        permissions.active_project(Conversation.project_id),
        select(guests.c.workspace_id)
        .where(
            guests.c.workspace_id == Conversation.workspace_id,
            guests.c.clearance_rank >= Conversation.level_rank,
        )
        .exists(),
    )
    direct = false()
    if reaches_direct(principal):
        workspaces = permissions.workspace_scope(
            principal, workspace_id=workspace_id, guests=True
        ).subquery()
        direct = and_(
            Conversation.kind != ConversationKind.CHANNEL,
            is_member,
            Conversation.workspace_id.in_(select(workspaces.c.workspace_id)),
        )
    stmt = (
        select(Conversation, ConversationMember, scope.c.role, scope.c.clearance_rank)
        .outerjoin(
            scope,
            permissions.content_visible(
                principal, scope, Conversation.project_id, Conversation.level_rank
            ),
        )
        .outerjoin(
            ConversationMember,
            and_(
                ConversationMember.conversation_id == Conversation.id,
                ConversationMember.user_id == principal.user_id,
            ),
        )
        .where(or_(channel, guest_channel, direct))
    )
    if workspace_id is not None:
        stmt = stmt.where(Conversation.workspace_id == workspace_id)
    if principal.agent_account_id is not None:
        stmt = stmt.where(_open_to_agent(principal))
    if not permissions.reaches_conversations(principal):
        # A token without the conversations option: none, public channels included.
        stmt = stmt.where(false())
    return stmt


def _open_to_agent(principal: Principal) -> ColumnElement[bool]:
    """For a run of an agent, which acts with the access of the admin behind it: the public
    channels, and of the private ones only those the agent itself was added to, and which
    whoever asked for the run is in."""
    from syna.messaging.integration_models import Bot, ConversationBot

    added = Conversation.id.in_(
        select(ConversationBot.conversation_id)
        .join(Bot, Bot.id == ConversationBot.bot_id)
        .where(Bot.user_id == principal.agent_account_id, Bot.deactivated_at.is_(None))
    )
    if principal.asked_by_id is not None:
        asker = aliased(ConversationMember)
        added = added & Conversation.id.in_(
            select(asker.conversation_id).where(asker.user_id == principal.asked_by_id)
        )
    return or_(~Conversation.is_private & ~limited_row(), added)


def shown_in(workspace_id: uuid.UUID) -> ColumnElement[bool]:
    """The conversations listed in a workspace, among those of :func:`readable_conversations`
    read without a workspace: its own, and the ones of other workspaces that their members
    find everywhere (direct and group conversations, channels shown in all workspaces).

    Being listed elsewhere changes nothing of who reads a conversation: the rows are those
    the access of each conversation's own workspace gives.
    """
    return or_(
        Conversation.workspace_id == workspace_id,
        and_(
            ConversationMember.id.is_not(None),
            or_(
                Conversation.kind != ConversationKind.CHANNEL,
                Conversation.show_in_all_workspaces,
            ),
        ),
    )


def readable_ids(principal: Principal) -> Select:
    return readable_conversations(principal).with_only_columns(Conversation.id)


def access_from_row(principal: Principal, row: Row) -> ConversationAccess:
    """Build the access from a row of :func:`readable_conversations`."""
    conversation, member, role, clearance = row[:4]
    return ConversationAccess(
        conversation, principal.user_id, member, Role(role) if role else None, clearance
    )


async def lock_person(
    session: AsyncSession, user_id: uuid.UUID, workspace_id: uuid.UUID, *, uses_token: bool = False
) -> None:
    """The first lock of whatever acts for a person in a conversation of a workspace (a
    scheduled send, an agent's write, a post): their account and their membership of the
    workspace, share-locked until the transaction ends, before the conversation and the
    token. The account first, as everything that locks both does (a call's final check, the
    creation of a token).

    Removing or suspending the person, or taking them out of a project, locks their
    membership first, and deactivating them their account: the two sides wait for each
    other in one order and never cross. Access is resolved after this lock.
    """
    if uses_token:
        await lock_token_owner_for_call(session, user_id)
    await session.execute(select(User.id).where(User.id == user_id).with_for_update(read=True))
    await session.execute(
        select(WorkspaceMember.id)
        .where(WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.user_id == user_id)
        .with_for_update(read=True)
    )


async def get_access(
    session: AsyncSession, principal: Principal, conversation_id: uuid.UUID
) -> ConversationAccess | None:
    if principal.is_bot:
        from syna.messaging.bots import bot_access

        return await bot_access(session, principal, conversation_id)
    row = (
        await session.execute(
            readable_conversations(principal).where(Conversation.id == conversation_id)
        )
    ).one_or_none()
    return access_from_row(principal, row) if row is not None else None


async def require_access(
    session: AsyncSession, principal: Principal, conversation_id: uuid.UUID
) -> ConversationAccess:
    """The caller's access to the conversation; 404 when they cannot read it."""
    access = await get_access(session, principal, conversation_id)
    if access is None:
        raise ApiError(
            status.HTTP_404_NOT_FOUND, "conversation.not_found", "Conversation not found"
        )
    return access


async def member_ids(
    session: AsyncSession, conversation_id: uuid.UUID, user_ids: Collection[uuid.UUID] | None = None
) -> set[uuid.UUID]:
    stmt = select(ConversationMember.user_id).where(
        ConversationMember.conversation_id == conversation_id
    )
    if user_ids is not None:
        stmt = stmt.where(ConversationMember.user_id.in_(user_ids))
    return set(await session.scalars(stmt))


async def direct_participants_present(session: AsyncSession, conversation: Conversation) -> bool:
    """Direct history stays readable when a guest can no longer take part."""
    if conversation.kind is not ConversationKind.DIRECT:
        return True
    participants = set(conversation.participant_ids or [])
    active = permissions.workspace_members_with_access(conversation.workspace_id, guests=True)
    rows = (
        await session.execute(
            select(
                WorkspaceMember.user_id,
                WorkspaceMember.role,
                WorkspaceMember.user_id.in_(active.with_only_columns(WorkspaceMember.user_id)),
                ConversationMember.id,
            )
            .outerjoin(
                ConversationMember,
                and_(
                    ConversationMember.user_id == WorkspaceMember.user_id,
                    ConversationMember.conversation_id == conversation.id,
                ),
            )
            .where(
                WorkspaceMember.workspace_id == conversation.workspace_id,
                WorkspaceMember.user_id.in_(participants),
            )
        )
    ).all()
    for user_id, role, allowed, member_id in rows:
        if role is Role.GUEST and (not allowed or member_id is None):
            return False
        participants.remove(user_id)
    # Nobody reads what is written to a deleted account.
    gone = select(User.id).where(User.id.in_(participants), User.deleted_at.is_not(None))
    if await session.scalar(gone.limit(1)) is not None:
        return False
    # A removal deletes both membership rows. The audit log retains the former role
    # without changing historical direct conversations or re-granting their access.
    for user_id in participants:
        former_role = await session.scalar(
            select(AuditEvent.details["role"].astext)
            .where(
                AuditEvent.workspace_id == conversation.workspace_id,
                AuditEvent.action == "member.remove",
                AuditEvent.target_id == str(user_id),
            )
            .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
            .limit(1)
        )
        if former_role == Role.GUEST:
            return False
    return True


async def require_live_direct_participants(
    session: AsyncSession, conversation: Conversation
) -> None:
    if not await direct_participants_present(session, conversation):
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "conversation.read_only",
            "A participant no longer has access to this conversation",
        )


async def readers_now(session: AsyncSession, conversation: Conversation) -> set[uuid.UUID]:
    """Every person who can read the conversation at this moment (bots are not people)."""
    if conversation.kind is ConversationKind.CHANNEL and not conversation.is_private:
        candidates = set(
            await session.scalars(
                select(WorkspaceMember.user_id).where(
                    WorkspaceMember.workspace_id == conversation.workspace_id
                )
            )
        )
    else:
        candidates = await member_ids(session, conversation.id)
    return await readers(session, conversation, candidates)


async def readers(
    session: AsyncSession, conversation: Conversation, user_ids: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """The users among ``user_ids`` who can read the conversation, signed in with a session.

    Guests who are in the conversation are readers like anyone else; a principal
    of a guest has no access to any content beyond the conversations.
    """
    if not user_ids:
        return set()
    if conversation.kind is ConversationKind.CHANNEL:
        if not await session.scalar(
            select(Conversation.id).where(
                Conversation.id == conversation.id,
                row_open(),
                permissions.active_project(Conversation.project_id),
            )
        ):
            return set()
        allowed = await permissions.readers_of(
            session,
            conversation.workspace_id,
            conversation.project_id,
            conversation.level_rank,
            user_ids,
        )
        if conversation.page_id is not None and conversation.limited_to is not None:
            allowed &= set(
                await session.scalars(
                    select(AudienceMember.user_id).where(
                        AudienceMember.audience_id == conversation.limited_to
                    )
                )
            )
        guests = (
            await permissions.guests_with_access(
                session, conversation.workspace_id, conversation.level_rank, set(user_ids) - allowed
            )
            if conversation.page_id is None
            else set()
        )
        if guests:
            guests &= await member_ids(session, conversation.id, guests)
        if not conversation.is_private:
            return allowed | guests
    else:
        allowed = await permissions.members_with_access(
            session, conversation.workspace_id, user_ids, guests=True
        )
        guests = set()
    if not allowed:
        return guests
    return (allowed & await member_ids(session, conversation.id, allowed)) | guests


@declares(404)
async def conversation_access(
    conversation_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> ConversationAccess:
    """Dependency for routes with a ``conversation_id`` path parameter."""
    return await require_access(session, principal, conversation_id)


ConversationDep = Annotated[ConversationAccess, Depends(conversation_access)]


# --- Realtime recipients ----------------------------------------------------


def recipients(conversation: Conversation) -> realtime.Recipients:
    """The people who can read the conversation when an event is delivered."""
    return realtime.to_recipients(
        "conversation", conversation.id, workspace_id=conversation.workspace_id
    )


def people(conversation: Conversation) -> realtime.Recipients:
    """The people who can read the conversation when an event is delivered, never its bots."""
    return realtime.to_recipients(
        "conversation_people", conversation.id, workspace_id=conversation.workspace_id
    )


def message_recipients(conversation: Conversation, message: Message) -> realtime.Recipients:
    """Who receives an event about a message: its bots only when it is for them."""
    if deliverable_to_bots(message):
        return recipients(conversation)
    return people(conversation)


def to_readers(conversation: Conversation, user_ids: Collection[uuid.UUID]) -> realtime.Recipients:
    """These people, only while they can read the conversation when an event is delivered
    or replayed: for what is personal to them about it (read state, preferences)."""
    return realtime.Recipients(
        "conversation",
        workspace_id=conversation.workspace_id,
        id=conversation.id,
        user_ids=tuple(dict.fromkeys(user_ids)),
    )


# --- The audit log ----------------------------------------------------------


async def _audited_conversation(
    _session: AsyncSession, principal: Principal, workspace_id: uuid.UUID, _include_deleted: bool
) -> ColumnElement[bool]:
    """The events of a conversation are listed to an admin who can read it now."""
    readable = readable_conversations(principal, workspace_id=workspace_id)
    return AuditEvent.target_id.in_(readable.with_only_columns(cast(Conversation.id, Text)))


async def _hidden_audiences(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID
) -> list[str]:
    """The audiences of the conversations of the workspace the principal cannot read."""
    readable = (
        readable_conversations(principal, workspace_id=workspace_id)
        .with_only_columns(Conversation.id)
        .subquery()
    )
    hidden = await session.scalars(
        select(Conversation.audience_id).where(
            Conversation.workspace_id == workspace_id,
            Conversation.audience_id.is_not(None),
            Conversation.id.not_in(select(readable.c.id)),
        )
    )
    return [str(audience_id) for audience_id in hidden]


async def _audited_audience(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID, _include_deleted: bool
) -> ColumnElement[bool]:
    """The audience of a conversation is listed with the conversation."""
    return AuditEvent.target_id.not_in(await _hidden_audiences(session, principal, workspace_id))


async def _audited_memory_item(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID, _include_deleted: bool
) -> ColumnElement[bool]:
    """The items mirroring a conversation follow it: their changes are those of the
    conversation, listed with it. Facts in the audience of a conversation go with it."""
    audience = AuditEvent.details["audience_id"].astext
    return and_(
        AuditEvent.details["source_type"].astext.is_distinct_from("messaging"),
        or_(
            audience.is_(None),
            audience.not_in(await _hidden_audiences(session, principal, workspace_id)),
        ),
    )


audit.restrict_to_readers("conversation", _audited_conversation)
audit.restrict_to_readers("audience", _audited_audience)
audit.restrict_to_readers("memory_item", _audited_memory_item)


async def _resolve_recipients(
    session: AsyncSession, target: realtime.Recipients, user_ids: Collection[uuid.UUID]
) -> Collection[uuid.UUID]:
    # Read again at every delivery: the session of a hub lives across many events.
    conversation = await session.scalar(
        select(Conversation)
        .where(Conversation.id == target.id)
        .execution_options(populate_existing=True)
    )
    if conversation is None:
        return ()
    if target.user_ids:
        # Addressed to some people (``to_readers``).
        user_ids = set(user_ids) & set(target.user_ids)
    from syna.messaging.bots import bot_readers

    found = await readers(session, conversation, user_ids)
    if target.kind == "conversation_people":
        return found
    return found | await bot_readers(session, conversation.id, user_ids)


realtime.register_recipients("conversation", _resolve_recipients)
realtime.register_recipients("conversation_people", _resolve_recipients)
