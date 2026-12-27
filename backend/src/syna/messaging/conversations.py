"""Conversations: channels, direct conversations, their settings and their members.

Functions add and flush; the caller commits. Who can read is decided by
``syna.messaging.access``; the rules that depend on stored data (who manages a
channel, the last manager, name clashes) live here. Every change emits its
event and publishes to the realtime stream as its last step.
"""

import hashlib
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from fastapi import status
from sqlalchemy import ScalarSelect, and_, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions, realtime
from syna.audiences import service as audiences
from syna.auth.models import User, avatar_url
from syna.blocks import service as blocks
from syna.errors import ApiError, raise_on_unique
from syna.messaging.access import (
    ConversationAccess,
    access_from_row,
    member_ids,
    message_recipients,
    reaches_direct,
    readable_conversations,
    readers,
    readers_now,
    recipients,
    shown_in,
    to_readers,
)
from syna.messaging.models import (
    AuthorKind,
    Conversation,
    ConversationKind,
    ConversationMember,
    Message,
    Notification,
    NotificationKind,
    NotifyLevel,
)
from syna.messaging.schemas import (
    ChannelCreate,
    ConversationAudiencePreview,
    ConversationMemberOut,
    ConversationOut,
    ConversationParticipantOut,
    ConversationUpdate,
    MembershipOut,
    ReaderOut,
    ReadersOut,
)
from syna.permissions import Principal, ProjectAccess, Role, WorkspaceAccess
from syna.workspaces import people as known_people
from syna.workspaces import service as workspaces
from syna.workspaces.models import Project, WorkspaceMember

# People in a group conversation, the caller included.
MAX_DIRECT_PARTICIPANTS = 9
# Unread messages are counted up to this many per conversation.
UNREAD_CAP = 1000

# Row locks that let other transactions keep inserting rows that refer to the locked
# one (FOR NO KEY UPDATE): a reply, a reaction or a new member never waits for them,
# so they cannot deadlock with a transaction that locks after inserting.
ROW_LOCK = {"key_share": True}

# The main timeline of a conversation: everything but the replies kept in their thread.
IN_TIMELINE = or_(Message.thread_root_id.is_(None), Message.broadcast)


def _conflict(code: str, detail: str, **params: object) -> ApiError:
    return ApiError(status.HTTP_409_CONFLICT, f"conversation.{code}", detail, params=params)


def _forbidden(code: str, detail: str) -> ApiError:
    return ApiError(status.HTTP_403_FORBIDDEN, f"conversation.{code}", detail)


def _unprocessable(code: str, detail: str, **params: object) -> ApiError:
    return ApiError(
        status.HTTP_422_UNPROCESSABLE_CONTENT, f"conversation.{code}", detail, params=params
    )


def _is_channel(conversation: Conversation) -> bool:
    return conversation.kind is ConversationKind.CHANNEL


def _require_channel(conversation: Conversation) -> None:
    if not _is_channel(conversation):
        raise _conflict(
            "not_a_channel", "A direct conversation has no settings and a fixed set of people"
        )


def _require_group(conversation: Conversation) -> None:
    if conversation.kind is not ConversationKind.GROUP:
        raise _conflict(
            "not_a_group", "Only a group conversation changes its people: a direct one is fixed"
        )


def _require_manager(access: ConversationAccess) -> None:
    _require_channel(access.conversation)
    if not access.can_manage:
        raise _forbidden("manager_required", "This action requires a manager of the channel")


def _project_access(access: ConversationAccess) -> ProjectAccess:
    conversation = access.conversation
    return ProjectAccess(
        access.user_id,
        conversation.workspace_id,
        conversation.project_id,
        access.role,
        access.clearance_rank,
    )


# --- What other domains and clients are told --------------------------------


@dataclass(frozen=True, slots=True)
class ConversationPlacement:
    """Who the content of a conversation is for, as a domain mirroring it needs to know.

    Content of a channel belongs to ``project_id`` at ``level_rank``. When
    ``participant_ids`` is set (private channels, direct and group
    conversations) it is restricted to those people on top of that.
    """

    conversation_id: uuid.UUID
    workspace_id: uuid.UUID
    kind: ConversationKind
    project_id: uuid.UUID | None
    level_rank: int | None
    is_private: bool
    participant_ids: list[uuid.UUID] | None
    exclude_from_memory: bool

    def metadata(self) -> dict[str, Any]:
        return {
            "conversation_id": self.conversation_id,
            "kind": self.kind,
            "project_id": self.project_id,
            "level_rank": self.level_rank,
            "is_private": self.is_private,
            "participant_ids": self.participant_ids,
            "exclude_from_memory": self.exclude_from_memory,
        }


async def conversation_placement(
    session: AsyncSession, conversation: Conversation
) -> ConversationPlacement:
    participants = None
    if conversation.is_private:
        participants = sorted(await member_ids(session, conversation.id), key=str)
    return ConversationPlacement(
        conversation_id=conversation.id,
        workspace_id=conversation.workspace_id,
        kind=conversation.kind,
        project_id=conversation.project_id,
        level_rank=conversation.level_rank,
        is_private=conversation.is_private,
        participant_ids=participants,
        exclude_from_memory=conversation.exclude_from_memory,
    )


async def _emit(
    session: AsyncSession,
    conversation: Conversation,
    action: str,
    **metadata: object,
) -> None:
    """Record a change of a conversation. Channels are audited; what happens between
    the people of a direct conversation only reaches the subscribers."""
    await events.emit(
        session,
        action,
        workspace_id=conversation.workspace_id,
        target_type="conversation",
        target_id=conversation.id,
        metadata={
            "kind": conversation.kind,
            "is_private": conversation.is_private,
            "project_id": conversation.project_id,
            "level_rank": conversation.level_rank,
            **metadata,
        },
        audit=_is_channel(conversation),
    )


def conversation_out(
    conversation: Conversation,
    access: ConversationAccess | None = None,
    *,
    unread_count: int = 0,
    mention_count: int = 0,
    participants: list[ConversationParticipantOut] | None = None,
) -> ConversationOut:
    """The conversation as every reader sees it; with ``access``, also as the caller does."""
    membership = None
    if access is not None and access.member is not None:
        member = access.member
        membership = MembershipOut(
            is_manager=member.is_manager,
            last_read_seq=member.last_read_seq,
            unread_count=unread_count,
            mention_count=mention_count,
            notify=member.notify,
            muted=member.muted,
            muted_until=member.muted_until,
            joined_at=member.created_at,
            welcome_pending=member.welcome_pending,
        )
    return ConversationOut(
        id=conversation.id,
        workspace_id=conversation.workspace_id,
        kind=conversation.kind,
        is_private=conversation.is_private,
        project_id=conversation.project_id,
        level_rank=conversation.level_rank,
        page_id=conversation.page_id,
        name=conversation.name,
        topic=conversation.topic,
        description=conversation.description,
        exclude_from_memory=conversation.exclude_from_memory,
        show_in_all_workspaces=conversation.show_in_all_workspaces,
        managers_post=conversation.managers_post,
        welcome=conversation.welcome,
        participant_ids=conversation.participant_ids,
        participants=participants,
        created_by_id=conversation.created_by_id,
        created_at=conversation.created_at,
        archived_at=conversation.archived_at,
        last_seq=conversation.last_seq,
        last_message_at=conversation.last_message_at,
        membership=membership,
        can_manage=access.can_manage if access is not None else None,
    )


async def publish_updated(session: AsyncSession, conversation: Conversation) -> None:
    await realtime.publish(
        session,
        "conversation.updated",
        {"conversation": conversation_out(conversation)},
        recipients(conversation),
    )


# --- System messages --------------------------------------------------------


async def record_system(
    session: AsyncSession,
    conversation: Conversation,
    event: str,
    *,
    actor_id: uuid.UUID | None,
    user_id: uuid.UUID | None = None,
    before: str | int | None = None,
    after: str | int | None = None,
) -> Message:
    """Write what happened to the conversation into its history, as a message of the
    ``system`` kind that holds data and no text.

    It is never mirrored into the memory, never notifies anyone, never counts as
    unread and never starts a rule: no domain event is emitted for it and the
    conversation does not count as active because of it. Nothing is published
    here: the caller ends with :func:`publish_system`, after its last write.
    """
    await session.flush()
    await session.refresh(conversation, with_for_update=ROW_LOCK)
    conversation.last_seq += 1
    message = Message(
        conversation_id=conversation.id,
        seq=conversation.last_seq,
        author_kind=AuthorKind.SYSTEM,
        body="",
        mentions=[],
        reply_user_ids=[],
        system_event={
            "event": event,
            "actor_id": str(actor_id) if actor_id else None,
            "user_id": str(user_id) if user_id else None,
            "from": before,
            "to": after,
        },
    )
    session.add(message)
    await session.flush()
    session.info.setdefault(_PENDING, []).append(message)
    return message


_PENDING = "syna_system_messages"


async def publish_system(session: AsyncSession, conversation: Conversation) -> None:
    """Tell the readers about the system messages recorded for the conversation."""
    from syna.messaging.messages import EVERY_READER, serialize_one

    # What a rolled-back transaction recorded is not in the session any more.
    pending: list[Message] = [m for m in session.info.get(_PENDING, []) if m in session]
    mine = [message for message in pending if message.conversation_id == conversation.id]
    session.info[_PENDING] = [message for message in pending if message not in mine]
    for message in mine:
        await realtime.publish(
            session,
            "message.created",
            {"message": await serialize_one(session, message, EVERY_READER)},
            message_recipients(conversation, message),
            subject=f"message:{message.id}",
        )


# --- Unread counts ----------------------------------------------------------


def unread_messages(*visibility):
    """Indexed unread range correlated to an existing membership."""
    return (
        select(literal(1))
        .where(
            Message.conversation_id == ConversationMember.conversation_id,
            Message.seq > ConversationMember.last_read_seq,
            IN_TIMELINE,
            Message.deleted_at.is_(None),
            Message.author_kind != AuthorKind.SYSTEM,
            Message.import_id.is_(None),
            Message.author_id.is_distinct_from(ConversationMember.user_id),
            *visibility,
        )
        .correlate(ConversationMember)
    )


def unread_count(*visibility) -> ScalarSelect[int]:
    """Unread messages of the membership row it is correlated to, up to the cap."""
    unread = unread_messages(*visibility).limit(UNREAD_CAP).subquery()
    return select(func.count()).select_from(unread).scalar_subquery()


def mention_count() -> ScalarSelect[int]:
    return (
        select(func.count())
        .where(
            Notification.user_id == ConversationMember.user_id,
            Notification.conversation_id == ConversationMember.conversation_id,
            Notification.kind == NotificationKind.MENTION,
            Notification.read_at.is_(None),
        )
        .correlate(ConversationMember)
        .scalar_subquery()
    )


async def counts(session: AsyncSession, member: ConversationMember) -> tuple[int, int]:
    """``(unread_count, mention_count)`` of a membership."""
    row = (
        await session.execute(
            select(unread_count(), mention_count()).where(ConversationMember.id == member.id)
        )
    ).one()
    return row[0], row[1]


async def describe(session: AsyncSession, access: ConversationAccess) -> ConversationOut:
    """The conversation as the caller sees it, unread counts included."""
    unread, mentions = (0, 0)
    if access.member is not None:
        unread, mentions = await counts(session, access.member)
    return conversation_out(
        access.conversation, access, unread_count=unread, mention_count=mentions
    )


# --- Listing ----------------------------------------------------------------


async def _participants_elsewhere(
    session: AsyncSession, workspace_id: uuid.UUID | None, found: list[Conversation]
) -> dict[uuid.UUID, list[ConversationParticipantOut]]:
    """The people of the direct and group conversations of other workspaces, by
    conversation: the members of each, whom every reader of it already sees there."""
    ids = [c.id for c in found if c.workspace_id != workspace_id and not _is_channel(c)]
    if not ids:
        return {}
    rows = await session.execute(
        select(ConversationMember.conversation_id, User.id, User.name, User.avatar_key)
        .join(User, User.id == ConversationMember.user_id)
        .where(ConversationMember.conversation_id.in_(ids))
        .order_by(User.name, User.id)
    )
    people: dict[uuid.UUID, list[ConversationParticipantOut]] = {}
    for conversation_id, user_id, name, avatar_key in rows:
        people.setdefault(conversation_id, []).append(
            ConversationParticipantOut(
                user_id=user_id, name=name, avatar_url=avatar_url(user_id, avatar_key)
            )
        )
    return people


async def list_mine(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID | None,
    *,
    include_archived: bool = False,
    sidebar_ids: set[uuid.UUID] | None = None,
) -> list[ConversationOut]:
    """The conversations the caller is a member of, the most recently active first: those of
    the workspace, and those of their other workspaces that are shown everywhere
    (:func:`syna.messaging.access.shown_in`), read with the access of their own workspace."""
    stmt = (
        readable_conversations(principal)
        .add_columns(unread_count(), mention_count())
        .where(ConversationMember.id.is_not(None))
        .order_by(
            func.coalesce(Conversation.last_message_at, Conversation.created_at).desc(),
            Conversation.id,
        )
    )
    if workspace_id is not None:
        stmt = stmt.where(shown_in(workspace_id))
    if not include_archived:
        stmt = stmt.where(Conversation.archived_at.is_(None))
    if sidebar_ids is not None:
        stmt = stmt.where(or_(Conversation.id.in_(sidebar_ids), unread_count() > 0))
    rows = (await session.execute(stmt)).all()
    people = await _participants_elsewhere(session, workspace_id, [row[0] for row in rows])
    return [
        conversation_out(
            row[0],
            access_from_row(principal, row),
            unread_count=row[4],
            mention_count=row[5],
            participants=people.get(row[0].id),
        )
        for row in rows
    ]


async def browse_channels(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    *,
    query: str | None,
    project_id: uuid.UUID | None,
    limit: int,
    offset: int,
) -> list[ConversationOut]:
    """The channels the caller can read, joined or not, by name."""
    stmt = (
        readable_conversations(principal, workspace_id=workspace_id)
        .where(
            Conversation.kind == ConversationKind.CHANNEL,
            Conversation.page_id.is_(None),
            Conversation.archived_at.is_(None),
        )
        .order_by(func.lower(Conversation.name), Conversation.id)
        .limit(limit)
        .offset(offset)
    )
    if query:
        stmt = stmt.where(Conversation.name.icontains(query, autoescape=True))
    if project_id is not None:
        stmt = stmt.where(Conversation.project_id == project_id)
    return [
        conversation_out(row[0], access_from_row(principal, row))
        for row in await session.execute(stmt)
    ]


# --- Creating ---------------------------------------------------------------


def _default_notify(conversation: Conversation) -> NotifyLevel:
    return NotifyLevel.MENTIONS if _is_channel(conversation) else NotifyLevel.ALL


async def _check_message_sources(session, conversation, principal=None, *, user_id=None):
    from syna.ask.provenance import InConversation
    from syna.auth.principal import principal_of_user
    from syna.pages import dependencies

    ids = select(Message.id).where(
        Message.conversation_id == conversation.id,
        Message.deleted_at.is_(None),
        # These replies resolve every input per reader in messages.withheld.
        Message.author_kind != AuthorKind.ASSISTANT,
    )
    if principal is None:
        if not await session.scalar(ids.where(dependencies.has_inputs(Message.id)).limit(1)):
            return
        principal = await principal_of_user(session, user_id)
    await dependencies.check(session, principal, ids, InConversation(conversation.id))


async def _add_member(
    session: AsyncSession, conversation: Conversation, user_id: uuid.UUID, *, manager: bool = False
) -> ConversationMember:
    member = ConversationMember(
        workspace_id=conversation.workspace_id,
        conversation_id=conversation.id,
        user_id=user_id,
        is_manager=manager,
        notify=_default_notify(conversation),
        # Someone who arrives starts from the present, not with the history as unread.
        last_read_seq=conversation.last_seq,
        welcome_pending=bool(conversation.welcome) and not manager,
    )
    session.add(member)
    await session.flush()
    if conversation.audience_id is not None and conversation.page_id is None:
        await audiences.add_audience_members(session, conversation.audience_id, [user_id])
    await _check_message_sources(session, conversation, user_id=user_id)
    return member


async def add_imported_member(
    session: AsyncSession, conversation: Conversation, user_id: uuid.UUID, *, manager: bool
) -> None:
    """Someone who was in the conversation where it was imported from: they are told nothing,
    and have read it."""
    if conversation.is_private:
        await _ensure_audience(session, conversation)
    present = await _get_member(session, conversation, user_id)
    if present is None:
        await _add_member(session, conversation, user_id, manager=manager)


async def _ensure_audience(session: AsyncSession, conversation: Conversation) -> None:
    """Give a private conversation its audience (``syna.audiences``).

    The audience is exactly the members, from now on in the transaction of
    every membership change: it decides who reads what the conversation has in
    the memory (``syna.messaging.mirror``).
    """
    if conversation.audience_id is None:
        audience = await audiences.create_audience(
            session,
            conversation.workspace_id,
            await member_ids(session, conversation.id),
            direct=not _is_channel(conversation),
        )
        conversation.audience_id = audience.id
        await session.flush()


async def _ensure_name_free(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    name: str,
    *,
    except_id: uuid.UUID | None = None,
) -> None:
    """Refuse a name already used by a channel the caller can see.

    Channels the caller cannot see are not considered: a refusal would reveal them.
    """
    stmt = (
        readable_conversations(principal, workspace_id=workspace_id)
        .with_only_columns(Conversation.id)
        .where(
            Conversation.kind == ConversationKind.CHANNEL,
            Conversation.page_id.is_(None),
            Conversation.archived_at.is_(None),
            func.lower(Conversation.name) == name.lower(),
        )
        .limit(1)
    )
    if except_id is not None:
        stmt = stmt.where(Conversation.id != except_id)
    if await session.scalar(stmt) is not None:
        raise _conflict("name_taken", "A channel with this name already exists")


async def announce_created(session: AsyncSession, conversation: Conversation) -> None:
    # A name is content: the audit log keeps the id, and a reader who can read the
    # channel gets its name from the API.
    await _emit(
        session,
        conversation,
        "conversation.create",
        exclude_from_memory=conversation.exclude_from_memory,
    )
    await realtime.publish(
        session,
        "conversation.created",
        {"conversation": conversation_out(conversation)},
        recipients(conversation),
    )


async def emit_deleted(session: AsyncSession, conversation: Conversation) -> None:
    await _emit(session, conversation, "conversation.delete")


async def create_channel(
    session: AsyncSession, principal: Principal, access: ProjectAccess, payload: ChannelCreate
) -> ConversationAccess:
    """Create a channel in a project the caller can edit; they become its first manager.

    Below the default level of the project it is open to people the project's content is
    not: a person at a browser chooses that, an access token never does.
    """
    if not permissions.reaches_conversations(principal):
        raise _forbidden("token_not_allowed", "This access token does not reach conversations")
    project = await session.get_one(Project, access.project_id)
    level = project.default_level_rank if payload.level_rank is None else payload.level_rank
    if principal.token_id is not None and level < project.default_level_rank:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "conversation.level_below_default",
            "An access token creates no channel below the project's default level",
            params={"default_level_rank": project.default_level_rank},
        )
    permissions.ensure_can_assign_level(access, level)
    await workspaces.ensure_level_exists(session, access.workspace_id, level)
    await _ensure_name_free(session, principal, access.workspace_id, payload.name)

    conversation = Conversation(
        workspace_id=access.workspace_id,
        kind=ConversationKind.CHANNEL,
        is_private=payload.is_private,
        project_id=access.project_id,
        level_rank=level,
        name=payload.name,
        topic=payload.topic,
        description=payload.description,
        exclude_from_memory=payload.exclude_from_memory,
        show_in_all_workspaces=payload.show_in_all_workspaces,
        created_by_id=access.user_id,
    )
    session.add(conversation)
    await session.flush()
    member = await _add_member(session, conversation, access.user_id, manager=True)
    if conversation.is_private:
        await _ensure_audience(session, conversation)
    await announce_created(session, conversation)
    return ConversationAccess(
        conversation, access.user_id, member, access.role, access.clearance_rank
    )


async def shared_with(
    session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID
) -> set[uuid.UUID]:
    """The people who are in a conversation of the workspace that this person can read now.

    All a guest sees of the people of the workspace: who they reach in contacts, in
    direct conversations and mentions, and whose presence and status they receive. A
    membership left behind by a conversation they no longer read (its level raised
    above them, for instance) counts for nothing.
    """
    person = Principal(user_id=user_id, two_step_verified=True)
    mine = readable_conversations(person, workspace_id=workspace_id).with_only_columns(
        Conversation.id
    )
    return set(
        await session.scalars(
            select(ConversationMember.user_id)
            .where(ConversationMember.conversation_id.in_(mine))
            .distinct()
        )
    )


def direct_key(participant_ids: list[uuid.UUID]) -> str:
    return hashlib.sha256(
        ",".join(sorted(str(user_id) for user_id in participant_ids)).encode()
    ).hexdigest()


async def open_direct(
    session: AsyncSession,
    principal: Principal,
    workspace: WorkspaceAccess,
    user_ids: list[uuid.UUID],
) -> tuple[ConversationAccess, bool]:
    """The direct or group conversation between the caller and these people.

    There is one per set of people: it is created the first time and found
    again afterwards. Returns it and whether it was created.
    """
    if not reaches_direct(principal):
        raise _forbidden(
            "token_not_allowed", "This access token does not reach direct conversations"
        )
    participants = sorted({principal.user_id, *user_ids}, key=str)
    if len(participants) > MAX_DIRECT_PARTICIPANTS:
        raise _unprocessable(
            "too_many_participants",
            f"A group conversation has at most {MAX_DIRECT_PARTICIPANTS} people",
            max=MAX_DIRECT_PARTICIPANTS,
        )
    present = await permissions.members_with_access(
        session, workspace.workspace_id, participants, guests=True
    )
    if workspace.role is Role.GUEST:
        # A guest writes only to the people they already share a conversation with.
        present &= await shared_with(session, workspace.workspace_id, principal.user_id)
        present.add(principal.user_id)
    elif (known := await known_people.seen(session, principal, workspace.workspace_id)) is not None:
        present &= known
    if len(present) < len(participants):
        raise ApiError(
            status.HTTP_404_NOT_FOUND,
            "conversation.participant_not_found",
            "Someone is not an active member of this workspace",
        )
    key = direct_key(participants)
    # Concurrent opens in the same workspace share this key, including workspace-scoped clients.
    await session.execute(
        select(
            func.pg_advisory_xact_lock(
                func.hashtextextended(f"direct:{workspace.workspace_id}:{key}", 0)
            )
        )
    )
    conversation = await session.scalar(
        select(Conversation)
        .where(Conversation.workspace_id == workspace.workspace_id, Conversation.direct_key == key)
        .with_for_update(key_share=True)
    )
    created = conversation is None
    if conversation is None:
        await blocks.ensure_reaches(session, principal.user_id, participants)
        conversation = Conversation(
            workspace_id=workspace.workspace_id,
            kind=ConversationKind.GROUP if len(participants) > 2 else ConversationKind.DIRECT,
            is_private=True,
            direct_key=key,
            participant_ids=participants,
            created_by_id=principal.user_id,
        )
        session.add(conversation)
        await session.flush()
    # Someone who left the workspace and came back finds the conversation again.
    members = await member_ids(session, conversation.id)
    if not created and set(participants) - members:
        # They find its history again: a grant, as adding someone to a channel is.
        permissions.ensure_browser_session(principal)
    for user_id in participants:
        if user_id not in members:
            await _add_member(session, conversation, user_id)
    await _ensure_audience(session, conversation)
    member = await session.scalar(
        select(ConversationMember).where(
            ConversationMember.conversation_id == conversation.id,
            ConversationMember.user_id == principal.user_id,
        )
    )
    if created:
        await _emit(session, conversation, "conversation.create")
        await realtime.publish(
            session,
            "conversation.created",
            {"conversation": conversation_out(conversation)},
            recipients(conversation),
        )
    return ConversationAccess(conversation, principal.user_id, member, None, None), created


# --- Settings ---------------------------------------------------------------


async def _reader_sets(
    session: AsyncSession, conversation: Conversation, *, level_rank: int, is_private: bool
) -> tuple[set[uuid.UUID], set[uuid.UUID]]:
    """Who reads the channel now and who would with another level or visibility."""
    everyone = list(
        await session.scalars(
            select(WorkspaceMember.user_id).where(
                WorkspaceMember.workspace_id == conversation.workspace_id
            )
        )
    )
    current = await readers(session, conversation, everyone)
    proposed = await permissions.readers_of(
        session, conversation.workspace_id, conversation.project_id, level_rank, everyone
    )
    if is_private:
        proposed &= await member_ids(session, conversation.id)
    # Guests read the channels they are in, up to their clearance, whatever the visibility.
    guests = await permissions.guests_with_access(
        session, conversation.workspace_id, level_rank, everyone
    )
    if guests:
        proposed |= await member_ids(session, conversation.id, guests)
    return current, proposed


async def audience_preview(
    session: AsyncSession,
    access: ConversationAccess,
    *,
    level_rank: int | None,
    is_private: bool | None,
) -> ConversationAudiencePreview:
    """What changing the level or the visibility of a channel would do to its audience."""
    _require_manager(access)
    conversation = access.conversation
    level = conversation.level_rank if level_rank is None else level_rank
    private = conversation.is_private if is_private is None else is_private
    current, proposed = await _reader_sets(
        session, conversation, level_rank=level, is_private=private
    )
    messages = await session.scalar(
        select(func.count())
        .select_from(Message)
        .where(Message.conversation_id == conversation.id, Message.deleted_at.is_(None))
    )
    return ConversationAudiencePreview(
        current_readers=len(current),
        new_readers=len(proposed),
        gained_readers=len(proposed - current),
        lost_readers=len(current - proposed),
        messages=messages or 0,
        widening=level < conversation.level_rank or (conversation.is_private and not private),
    )


def _require_confirmation(payload: ConversationUpdate, change: str, what: str) -> None:
    if not payload.confirm_widening:
        raise _conflict(
            "confirmation_required",
            f"{what} lets more people read the channel and its history: check the audience "
            "preview and confirm the change",
            change=change,
        )


async def update(
    session: AsyncSession,
    principal: Principal,
    access: ConversationAccess,
    payload: ConversationUpdate,
) -> None:
    """Change the settings of a channel. Widening its audience must be confirmed."""
    _require_manager(access)
    conversation = access.conversation
    if conversation.page_id is not None:
        raise _conflict("of_row", "The conversation of a row follows its row")
    # Who reads its content may change: nothing of it is mirrored into the memory
    # meanwhile (``syna.messaging.mirror``).
    await session.refresh(conversation, with_for_update=True)
    changed: list[str] = []
    previous_readers: set[uuid.UUID] | None = None
    widened = False
    promoted: ConversationMember | None = None

    if payload.name is not None and payload.name != conversation.name:
        await _ensure_name_free(
            session, principal, conversation.workspace_id, payload.name, except_id=conversation.id
        )
        conversation.name = payload.name
        changed.append("name")
        # Not the names: they stay out of a history that later readers will see.
        await record_system(session, conversation, "conversation.renamed", actor_id=access.user_id)
    if payload.topic is not None and payload.topic != conversation.topic:
        conversation.topic = payload.topic
        changed.append("topic")
    if payload.description is not None and payload.description != conversation.description:
        conversation.description = payload.description
        changed.append("description")
    shown = payload.show_in_all_workspaces
    if shown is not None and shown != conversation.show_in_all_workspaces:
        # Where its members find it, not who reads it.
        conversation.show_in_all_workspaces = shown
        changed.append("show_in_all_workspaces")
    if payload.managers_post is not None and payload.managers_post != conversation.managers_post:
        conversation.managers_post = payload.managers_post
        changed.append("managers_post")
    if payload.welcome is not None and payload.welcome != conversation.welcome:
        conversation.welcome = payload.welcome
        changed.append("welcome")
    if changed:
        # Names, topics and descriptions are content: the log records that they changed.
        await _emit(session, conversation, "conversation.update", fields=changed)

    exclude = payload.exclude_from_memory
    if exclude is not None and exclude != conversation.exclude_from_memory:
        if not exclude:
            permissions.ensure_browser_session(principal)
        conversation.exclude_from_memory = exclude
        await _emit(
            session, conversation, "conversation.change_memory", exclude_from_memory=exclude
        )
        changed.append("exclude_from_memory")

    level = payload.level_rank
    if level is not None and level != conversation.level_rank:
        await workspaces.ensure_level_exists(session, conversation.workspace_id, level)
        permissions.ensure_can_assign_level(_project_access(access), level)
        widening = level < conversation.level_rank
        if widening:
            widened = True
            permissions.ensure_browser_session(principal)
            _require_confirmation(payload, "level", "Lowering the level")
        previous_readers = await readers_now(session, conversation)
        previous, conversation.level_rank = conversation.level_rank, level
        await _emit(
            session,
            conversation,
            "conversation.change_level",
            **{"from": previous, "to": level, "widening": widening},
        )
        await record_system(
            session,
            conversation,
            "conversation.level_changed",
            actor_id=access.user_id,
            before=previous,
            after=level,
        )

    private = payload.is_private
    if private is not None and private != conversation.is_private:
        if private:
            if access.member is None:
                raise _conflict("membership_required", "Join the channel before making it private")
        else:
            widened = True
            permissions.ensure_browser_session(principal)
            _require_confirmation(payload, "visibility", "Making the channel public")
        if previous_readers is None:
            previous_readers = await readers_now(session, conversation)
        conversation.is_private = private
        if private:
            await _ensure_audience(session, conversation)
            managed = await session.scalar(
                select(ConversationMember.id)
                .where(
                    ConversationMember.conversation_id == conversation.id,
                    ConversationMember.is_manager,
                )
                .limit(1)
            )
            if managed is None:
                # Nobody outside can step in from now on: who closes it manages it.
                promoted = access.member
                promoted.is_manager = True
                await _emit(
                    session,
                    conversation,
                    "conversation_member.change_role",
                    user_id=promoted.user_id,
                    is_manager=True,
                    via="visibility",
                )
        await session.flush()
        await _emit(
            session,
            conversation,
            "conversation.change_visibility",
            **{
                "from": "public" if private else "private",
                "to": "private" if private else "public",
                "widening": not private,
            },
        )
        await record_system(
            session,
            conversation,
            "conversation.visibility_changed",
            actor_id=access.user_id,
            before="public" if private else "private",
            after="private" if private else "public",
        )

    await session.flush()
    if widened:
        await _check_message_sources(session, conversation, principal)
    if changed or previous_readers is not None:
        await publish_updated(session, conversation)
    if promoted is not None:
        await _publish_manager(session, conversation, promoted)
    if previous_readers is not None:
        # Include guests who could read the channel before or can read it now.
        affected = previous_readers | await readers_now(session, conversation)
        await realtime.publish(
            session,
            "access.changed",
            {"workspace_id": conversation.workspace_id},
            realtime.to_users(sorted(affected), workspace_id=conversation.workspace_id),
        )
    await publish_system(session, conversation)


async def set_archived(session: AsyncSession, access: ConversationAccess, archived: bool) -> None:
    _require_manager(access)
    conversation = access.conversation
    if (conversation.archived_at is not None) == archived:
        return
    conversation.archived_at = func.now() if archived else None
    await session.flush()
    await session.refresh(conversation)
    await _emit(
        session, conversation, "conversation.archive" if archived else "conversation.unarchive"
    )
    await publish_updated(session, conversation)


# --- Who can read ------------------------------------------------------------


async def check_readers(
    session: AsyncSession, conversation: Conversation, user_ids: list[uuid.UUID]
) -> ReadersOut:
    """Whether each of these people can read the conversation, for the composer that warns
    "they will not see this". Only the members of the workspace are answered, with a
    yes or a no: the caller can read the conversation, and sees them all."""
    asked = list(dict.fromkeys(user_ids))
    members = await permissions.members_with_access(
        session, conversation.workspace_id, asked, guests=True
    )
    can_read = await readers(session, conversation, members)
    return ReadersOut(
        people=[
            ReaderOut(user_id=user_id, can_read=user_id in can_read)
            for user_id in asked
            if user_id in members
        ]
    )


# --- Members ----------------------------------------------------------------


def member_out(member: ConversationMember) -> ConversationMemberOut:
    return ConversationMemberOut(
        user_id=member.user_id, is_manager=member.is_manager, joined_at=member.created_at
    )


async def list_members(
    session: AsyncSession, conversation: Conversation
) -> list[ConversationMemberOut]:
    rows = await session.scalars(
        select(ConversationMember)
        .where(ConversationMember.conversation_id == conversation.id)
        .order_by(ConversationMember.created_at, ConversationMember.id)
    )
    return [member_out(member) for member in rows]


async def _get_member(
    session: AsyncSession, conversation: Conversation, user_id: uuid.UUID, *, lock: bool = False
) -> ConversationMember | None:
    stmt = select(ConversationMember).where(
        ConversationMember.conversation_id == conversation.id,
        ConversationMember.user_id == user_id,
    )
    return await session.scalar(stmt.with_for_update() if lock else stmt)


async def publish_member_added(
    session: AsyncSession, conversation: Conversation, member: ConversationMember
) -> None:
    await realtime.publish(
        session,
        "membership.added",
        {
            "conversation_id": conversation.id,
            "user_id": member.user_id,
            "is_manager": member.is_manager,
            # The person who was added may see the conversation for the first time.
            "conversation": conversation_out(conversation),
        },
        recipients(conversation),
    )
    await publish_system(session, conversation)


async def join(
    session: AsyncSession,
    access: ConversationAccess,
    *,
    announce: bool = True,
    record: bool = True,
) -> ConversationMember:
    """Become a member of a channel the caller can read. One click, no approval.

    With ``announce`` false the caller publishes :func:`publish_member_added` itself,
    once it has finished writing. With ``record`` false the history gets no line about
    it: for content that is loaded with its past (an import, the sample company),
    never for a request.
    """
    conversation = access.conversation
    if access.member is not None:
        return access.member
    _require_channel(conversation)
    if conversation.archived_at is not None:
        raise _conflict("archived", "This channel is archived")
    member = await _add_member(session, conversation, access.user_id)
    await _emit(
        session, conversation, "conversation_member.add", user_id=access.user_id, via="join"
    )
    if record:
        await record_system(
            session, conversation, "member.joined", actor_id=access.user_id, user_id=access.user_id
        )
    if announce:
        await publish_member_added(session, conversation, member)
    return member


async def ensure_member(
    session: AsyncSession, access: ConversationAccess, *, announce: bool = True
) -> ConversationAccess:
    """The same access with a membership: posting in a public channel joins it."""
    if access.member is not None:
        return access
    member = await join(session, access, announce=announce)
    return ConversationAccess(
        access.conversation, access.user_id, member, access.role, access.clearance_rank
    )


async def set_member(
    session: AsyncSession,
    principal: Principal,
    access: ConversationAccess,
    user_id: uuid.UUID,
    *,
    is_manager: bool,
    confirm_widening: bool = False,
    record: bool = True,
) -> ConversationMember:
    """Add someone to a channel, or change whether they manage it.

    Members of a public channel add anyone who could join it themselves. A
    private channel grows only through its managers, and only with people who
    reach its project at its level. Both, and making someone a manager, need a
    browser session, as adding a guest anywhere does.

    A group conversation takes any member of the workspace its participants add (a
    guest, only people they share a conversation with), at most
    :data:`MAX_DIRECT_PARTICIPANTS` in all. The person reads everything already said:
    a browser session and ``confirm_widening`` are needed, as for a private channel.

    With ``record`` false a new member of a channel leaves no line in its history, as in
    :func:`join`: every check stays.
    """
    conversation = access.conversation
    if not _is_channel(conversation):
        if is_manager:
            raise _conflict("not_a_channel", "A group conversation has no managers")
        return await _add_participant(
            session, principal, access, user_id, confirmed=confirm_widening
        )
    member = await _get_member(session, conversation, user_id, lock=True)
    if member is None:
        if conversation.is_private or is_manager:
            _require_manager(access)
            permissions.ensure_browser_session(principal)
        elif access.member is None and not access.can_manage:
            raise _forbidden("membership_required", "Join the channel before adding people to it")
        if conversation.archived_at is not None:
            raise _conflict("archived", "This channel is archived")
        from syna.messaging import guests

        if await guests.is_guest(session, conversation.workspace_id, user_id):
            allowed = await guests.ensure_can_add(
                session, principal, access, user_id, is_manager=is_manager
            )
        else:
            allowed = await permissions.readers_of(
                session,
                conversation.workspace_id,
                conversation.project_id,
                conversation.level_rank,
                [user_id],
            )
            if conversation.limited_to is not None and conversation.page_id is not None:
                # Only who reads the restricted row takes part in its conversation.
                allowed &= await readers(session, conversation, [user_id])
        if not allowed:
            raise _unprocessable(
                "member_not_eligible",
                "This person cannot access the project of the channel at its level",
            )
        member = await _add_member(session, conversation, user_id, manager=is_manager)
        await _emit(
            session,
            conversation,
            "conversation_member.add",
            user_id=user_id,
            via="add",
            is_manager=is_manager,
        )
        if record:
            await record_system(
                session, conversation, "member.added", actor_id=access.user_id, user_id=user_id
            )
        await publish_member_added(session, conversation, member)
    elif member.is_manager != is_manager:
        _require_manager(access)
        if is_manager:
            permissions.ensure_browser_session(principal)
        if not is_manager:
            await session.refresh(conversation, with_for_update=ROW_LOCK)
            await _ensure_not_last_manager(session, conversation, member)
        member.is_manager = is_manager
        await session.flush()
        await _emit(
            session,
            conversation,
            "conversation_member.change_role",
            user_id=user_id,
            is_manager=is_manager,
        )
        await realtime.publish(
            session,
            "membership.updated",
            {"conversation_id": conversation.id, "user_id": user_id, "is_manager": is_manager},
            recipients(conversation),
        )
    return member


async def _rekey(session: AsyncSession, conversation: Conversation, people: set[uuid.UUID]) -> None:
    """The people of a group are what identifies it: opening a conversation with exactly
    them finds this one, so no other conversation may have the same set."""
    conversation.participant_ids = sorted(people, key=str)
    conversation.direct_key = direct_key(conversation.participant_ids)
    with raise_on_unique(
        {
            "uq_conversations_workspace_id_direct_key": lambda: _conflict(
                "participants_taken", "A conversation with exactly these people already exists"
            )
        }
    ):
        await session.flush()


async def _add_participant(
    session: AsyncSession,
    principal: Principal,
    access: ConversationAccess,
    user_id: uuid.UUID,
    *,
    confirmed: bool,
) -> ConversationMember:
    conversation = access.conversation
    _require_group(conversation)
    member = await _get_member(session, conversation, user_id, lock=True)
    if member is not None:
        return member
    permissions.ensure_browser_session(principal)
    # One change of the people at a time, and none while someone posts.
    await session.refresh(conversation, with_for_update=ROW_LOCK)
    people = set(conversation.participant_ids or ())
    present = await permissions.members_with_access(
        session, conversation.workspace_id, [user_id], guests=True
    )
    from syna.messaging import guests

    if await guests.is_guest(session, conversation.workspace_id, access.user_id):
        present &= await shared_with(session, conversation.workspace_id, access.user_id)
    elif (
        known := await known_people.seen(session, principal, conversation.workspace_id)
    ) is not None:
        present &= known
    if not present:
        raise ApiError(
            status.HTTP_404_NOT_FOUND,
            "conversation.participant_not_found",
            "Someone is not an active member of this workspace",
        )
    if await guests.is_guest(session, conversation.workspace_id, user_id):
        await guests.ensure_can_bring_to_group(session, access)
    if len(people | {user_id}) > MAX_DIRECT_PARTICIPANTS:
        raise _unprocessable(
            "too_many_participants",
            f"A group conversation has at most {MAX_DIRECT_PARTICIPANTS} people",
            max=MAX_DIRECT_PARTICIPANTS,
        )
    if not confirmed:
        said = await session.scalar(
            select(func.count())
            .select_from(Message)
            .where(
                Message.conversation_id == conversation.id,
                Message.deleted_at.is_(None),
                Message.author_kind != AuthorKind.SYSTEM,
            )
        )
        raise _conflict(
            "confirmation_required",
            "The person will read everything already said in this conversation: confirm "
            "that they should",
            change="history",
            messages=said or 0,
        )
    member = await _add_member(session, conversation, user_id)
    await _rekey(session, conversation, people | {user_id})
    await _emit(session, conversation, "conversation_member.add", user_id=user_id, via="add")
    await record_system(
        session, conversation, "member.added", actor_id=access.user_id, user_id=user_id
    )
    await publish_member_added(session, conversation, member)
    return member


async def add_invited_guest(
    session: AsyncSession, conversation: Conversation, user_id: uuid.UUID
) -> ConversationMember | None:
    """A guest who accepted an invitation joins the group conversation it named.

    Nobody is added when the group is full, or when another conversation of the workspace
    already has exactly its people with the guest: its people are what identifies it.
    The caller announces the new member with :func:`publish_member_added`.
    """
    _require_group(conversation)
    # One change of the people at a time, and none while someone posts.
    await session.refresh(conversation, with_for_update=ROW_LOCK)
    people = set(conversation.participant_ids or ()) | {user_id}
    if len(people) > MAX_DIRECT_PARTICIPANTS:
        return None
    taken = await session.scalar(
        select(Conversation.id).where(
            Conversation.workspace_id == conversation.workspace_id,
            Conversation.direct_key == direct_key(sorted(people, key=str)),
        )
    )
    if taken is not None:
        return None
    member = await _add_member(session, conversation, user_id)
    await _rekey(session, conversation, people)
    await record_system(session, conversation, "member.joined", actor_id=user_id, user_id=user_id)
    return member


async def _ensure_not_last_manager(
    session: AsyncSession, conversation: Conversation, member: ConversationMember
) -> None:
    """A manager of a private channel steps down only once someone else manages it."""
    if not (conversation.is_private and member.is_manager):
        return
    # Guests cannot take over: only the other members who are not guests count.
    others = await session.execute(
        select(
            func.count().filter(ConversationMember.is_manager),
            func.count(),
        )
        .join(
            WorkspaceMember,
            and_(
                WorkspaceMember.workspace_id == ConversationMember.workspace_id,
                WorkspaceMember.user_id == ConversationMember.user_id,
            ),
        )
        .where(
            ConversationMember.conversation_id == conversation.id,
            ConversationMember.user_id != member.user_id,
            WorkspaceMember.role != Role.GUEST,
        )
    )
    managers, members = others.one()
    if members and not managers:
        raise _conflict(
            "last_manager",
            "This is the last manager of a private channel: make someone else a manager first",
        )


async def remove_member(
    session: AsyncSession, access: ConversationAccess, user_id: uuid.UUID
) -> None:
    """Leave a channel or a group, or remove someone from it: the managers of a channel, or
    who started a group."""
    conversation = access.conversation
    group = not _is_channel(conversation)
    leaving = user_id == access.user_id
    if group:
        _require_group(conversation)
        if not leaving and conversation.created_by_id != access.user_id:
            raise _forbidden(
                "creator_required", "Only who started the conversation removes other people"
            )
    else:
        if not leaving:
            _require_manager(access)
    # One departure at a time, so that two managers cannot both leave as "not the last".
    await session.refresh(conversation, with_for_update=ROW_LOCK)
    member = await _get_member(session, conversation, user_id, lock=True)
    if member is None:
        raise ApiError(
            status.HTTP_404_NOT_FOUND, "conversation.member_not_found", "Member not found"
        )
    if group:
        people = set(conversation.participant_ids or ())
        if len(people) <= 2:
            raise _conflict("group_too_small", "A group conversation keeps at least two people")
        await _rekey(session, conversation, people - {user_id})
    await session.delete(member)
    await session.flush()
    if conversation.audience_id is not None and conversation.page_id is None:
        # Out of what the conversation has in the memory in the same transaction.
        await audiences.remove_audience_members(session, conversation.audience_id, [user_id])
    successor = await _after_departure(session, conversation)
    await _emit(
        session,
        conversation,
        "conversation_member.remove",
        user_id=user_id,
        via="leave" if leaving else "remove",
    )
    if conversation.archived_at is None:
        await record_system(
            session,
            conversation,
            "member.left" if leaving else "member.removed",
            actor_id=access.user_id,
            user_id=user_id,
        )
    removed = {"conversation_id": conversation.id, "user_id": user_id}
    await realtime.publish(session, "membership.removed", removed, recipients(conversation))
    if conversation.is_private:
        # No longer among the readers: tell the person directly.
        await realtime.publish(session, "membership.removed", removed, realtime.to_users([user_id]))
    if successor is not None:
        await _publish_manager(session, conversation, successor)
    await publish_system(session, conversation)


async def _after_departure(
    session: AsyncSession, conversation: Conversation
) -> ConversationMember | None:
    """Keep a private channel someone left in order; the conversation must be locked.

    Nobody outside can step in: without members it is archived (nobody can read
    it any more), and without a manager its longest-standing member becomes
    one. Returns the new manager, to be announced with :func:`_publish_manager`.
    """
    if not (conversation.is_private and _is_channel(conversation)):
        return None
    in_conversation = ConversationMember.conversation_id == conversation.id
    # Guests never manage a channel: the longest-standing member who is not a guest.
    first = await session.scalar(
        select(ConversationMember)
        .join(
            WorkspaceMember,
            and_(
                WorkspaceMember.workspace_id == ConversationMember.workspace_id,
                WorkspaceMember.user_id == ConversationMember.user_id,
            ),
        )
        .where(in_conversation, WorkspaceMember.role != Role.GUEST)
        .order_by(
            ConversationMember.is_manager.desc(),
            ConversationMember.created_at,
            ConversationMember.id,
        )
        .limit(1)
    )
    if first is None:
        if await session.scalar(select(ConversationMember.id).where(in_conversation).limit(1)):
            return None
        if conversation.archived_at is None:
            conversation.archived_at = func.now()
            await session.flush()
            await session.refresh(conversation)
            await _emit(session, conversation, "conversation.archive", reason="no_members")
        return None
    if first.is_manager:
        return None
    first.is_manager = True
    await session.flush()
    await _emit(
        session,
        conversation,
        "conversation_member.change_role",
        user_id=first.user_id,
        is_manager=True,
        via="succession",
    )
    return first


async def _publish_manager(
    session: AsyncSession, conversation: Conversation, member: ConversationMember
) -> None:
    await realtime.publish(
        session,
        "membership.updated",
        {
            "conversation_id": conversation.id,
            "user_id": member.user_id,
            "is_manager": member.is_manager,
        },
        recipients(conversation),
    )


async def _on_workspace_member_removed(session: AsyncSession, event: events.Event) -> None:
    """The memberships of a person end with their workspace membership (foreign key):
    the private channels they were in may have lost their last manager or member."""
    private = (
        Conversation.workspace_id == event.workspace_id,
        Conversation.kind == ConversationKind.CHANNEL,
        Conversation.is_private,
        Conversation.archived_at.is_(None),
    )
    # Every private channel is locked before looking at any: someone leaving one at
    # this moment either is seen here or sees this removal (``remove_member``).
    await session.execute(
        select(Conversation.id)
        .where(*private)
        .order_by(Conversation.id)
        .with_for_update(**ROW_LOCK)
    )
    unmanaged = await session.scalars(
        select(Conversation).where(
            *private,
            ~select(ConversationMember.id)
            .where(
                ConversationMember.conversation_id == Conversation.id,
                ConversationMember.is_manager,
            )
            .exists(),
        )
    )
    promoted = [
        (conversation, successor)
        for conversation in unmanaged.all()
        if (successor := await _after_departure(session, conversation)) is not None
    ]
    for conversation, successor in promoted:
        await _publish_manager(session, conversation, successor)


events.subscribe(_on_workspace_member_removed, actions=("member.remove",))


async def _refresh_peer_access(session: AsyncSession, event: events.Event) -> None:
    if event.workspace_id is None or event.target_id is None:
        return
    user_ids = event.payload.get("access_user_ids") or [uuid.UUID(event.target_id)]
    affected = await session.scalars(
        select(Conversation).where(
            Conversation.workspace_id == event.workspace_id,
            Conversation.direct_key.is_not(None),
            Conversation.participant_ids.overlap(user_ids),
        )
    )
    for conversation in affected:
        realtime.refresh_access(session, conversation.workspace_id, recipients(conversation))


events.subscribe(
    _refresh_peer_access,
    actions=(
        "member.change_access",
        "member.remove",
        "member.change_status",
        "member.change_role",
    ),
)


async def set_preferences(
    session: AsyncSession,
    access: ConversationAccess,
    *,
    notify: NotifyLevel | None,
    muted: bool | None,
    muted_until: datetime | None = None,
    welcome_seen: bool = False,
    announce: bool = True,
) -> ConversationMember:
    member = require_member(access)
    if notify is not None:
        member.notify = notify
    if muted is not None:
        member.muted = muted
        if not muted:
            member.muted_until = None
    if muted_until is not None:
        member.muted_until = muted_until
    if welcome_seen:
        member.welcome_pending = False
    await session.flush()
    if announce:
        await publish_preferences(session, access, member)
    return member


async def publish_preferences(
    session: AsyncSession, access: ConversationAccess, member: ConversationMember
) -> None:
    await realtime.publish(
        session,
        "preferences.updated",
        {
            "conversation_id": access.conversation.id,
            "notify": member.notify,
            "muted": member.muted,
            "muted_until": member.muted_until,
            "welcome_pending": member.welcome_pending,
        },
        to_readers(access.conversation, [access.user_id]),
    )


def require_member(access: ConversationAccess) -> ConversationMember:
    if access.member is None:
        raise _conflict("membership_required", "Join the channel first")
    return access.member
