"""Account-wide views over conversations with their original access and storage."""

import uuid
from datetime import datetime, timedelta
from typing import Literal, NamedTuple

from sqlalchemy import (
    String,
    Uuid,
    and_,
    any_,
    case,
    cast,
    func,
    literal,
    or_,
    select,
    true,
    tuple_,
)
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna import permissions
from syna.auth.models import User
from syna.auth.principal import user_two_step_verified
from syna.errors import ApiError
from syna.favourites.models import Favourite
from syna.messaging import conversations, groups, messages, notifications, reads
from syna.messaging.access import (
    ConversationAccess,
    access_from_row,
    get_access,
    lock_person,
    may_wake_assistant,
    reaches_direct,
    readable_conversations,
    readable_ids,
    require_access,
)
from syna.messaging.models import (
    AuthorKind,
    Conversation,
    ConversationKind,
    ConversationMember,
    Message,
    MessageAttachment,
    ScheduledMessage,
    ScheduledState,
)
from syna.messaging.references import (
    invited_names,
    mentioned_users,
    one_line,
    unreadable_pages,
    without_pages,
)
from syna.messaging.schemas import (
    CommonWorkspace,
    ConversationParticipantOut,
    GlobalConversation,
    GlobalConversationPage,
    GlobalConversationRow,
    GlobalMessageCreate,
    GlobalThread,
    MessagePage,
)
from syna.permissions import Principal
from syna.workspaces import people as known_people
from syna.workspaces.models import Project, Workspace, WorkspaceMember

Filter = Literal["all", "direct", "channel"]

#: How long after its last message a conversation stays in the sidebar on its own.
SIDEBAR_ACTIVITY = timedelta(days=30)
#: Characters of the last message shown in a list.
PREVIEW_LENGTH = 160


class Preview(NamedTuple):
    """The last message of a conversation, as a list shows it."""

    at: datetime
    text: str | None
    kind: Literal["text", "files", "call", "forward"]
    author_id: uuid.UUID | None
    author: str | None


def _verified_participants(principal: Principal):
    return select(User.id).where(
        or_(User.id == principal.user_id, user_two_step_verified(include_active_sessions=True))
    )


def _shared(principal: Principal, others: list[uuid.UUID], *, for_writing: bool = False):
    scope = permissions.workspace_scope(principal, guests=True).subquery()
    active = permissions.workspace_members_with_access(
        Workspace.id,
        guests=True,
        verified_users=_verified_participants(principal) if for_writing else None,
    )
    stmt = select(Workspace).join(scope, scope.c.workspace_id == Workspace.id)
    if others:
        present = (
            active.with_only_columns(func.count())
            .where(WorkspaceMember.user_id.in_(others))
            .correlate(Workspace)
            .scalar_subquery()
        )
        stmt = stmt.where(present == len(others))
    return stmt.order_by(Workspace.created_at, Workspace.id)


def _guest_contacts(principal: Principal):
    return (
        readable_ids(principal)
        .where(ConversationMember.user_id == principal.user_id)
        .with_only_columns(Conversation.id, Conversation.workspace_id)
        .subquery()
    )


def _contact_in_workspace(contacts, workspace_id, person_id):
    contact = aliased(ConversationMember)
    return (
        select(1)
        .select_from(contacts)
        .join(contact, contact.conversation_id == contacts.c.id)
        .where(contacts.c.workspace_id == workspace_id, contact.user_id == person_id)
        .exists()
    )


async def common_workspaces(
    session: AsyncSession, principal: Principal, person_id: uuid.UUID
) -> list[CommonWorkspace]:
    if not permissions.reaches_conversations(principal):
        return []
    stmt = (
        _shared(principal, [person_id])
        .add_columns(WorkspaceMember.role)
        .join(
            WorkspaceMember,
            and_(
                WorkspaceMember.workspace_id == Workspace.id, WorkspaceMember.user_id == person_id
            ),
        )
    )
    guest_spaces = permissions.guest_scope(principal).subquery()
    stmt = stmt.where(
        or_(
            Workspace.id.not_in(select(guest_spaces.c.workspace_id)),
            _contact_in_workspace(_guest_contacts(principal), Workspace.id, person_id),
        ),
        known_people.among_in(
            await known_people.limits(session, principal), Workspace.id, literal(person_id, Uuid)
        ),
    )
    return [
        CommonWorkspace(id=workspace.id, name=workspace.name, slug=workspace.slug, role=role)
        for workspace, role in await session.execute(stmt)
    ]


async def open_direct(
    session: AsyncSession,
    principal: Principal,
    user_ids: list[uuid.UUID],
    current_workspace_id: uuid.UUID | None,
    *,
    require_current_workspace: bool = False,
) -> ConversationAccess:
    ids = sorted({principal.user_id, *user_ids})
    if not reaches_direct(principal):
        raise ApiError(
            403,
            "conversation.token_not_allowed",
            "This access token does not reach direct conversations",
        )
    key = conversations.direct_key(ids)
    # Serialize account-wide opens of the same set of people, even with different active spaces.
    await session.execute(
        select(func.pg_advisory_xact_lock(func.hashtextextended(f"messages:{key}", 0)))
    )
    allowed = [
        access_from_row(principal, row)
        for row in await session.execute(
            readable_conversations(principal).where(
                ConversationMember.user_id == principal.user_id, Conversation.direct_key == key
            )
        )
    ]
    if target := await write_target(session, principal, allowed):
        return target
    if opened := await _open_in_shared(
        session,
        principal,
        ids,
        current_workspace_id,
        require_current_workspace=require_current_workspace,
    ):
        return opened
    raise ApiError(
        404,
        "conversation.participant_not_found",
        "The participants do not share an accessible workspace",
    )


async def _shared_destinations(session: AsyncSession, principal: Principal, ids: list[uuid.UUID]):
    limits = await known_people.limits(session, principal)
    return list(await session.scalars(_shared_with_contacts(principal, ids, limits)))


def _shared_with_contacts(principal: Principal, ids: list[uuid.UUID], limits: known_people.Limits):
    others = [user_id for user_id in ids if user_id != principal.user_id]
    eligible = _shared(principal, others, for_writing=True)
    guest = permissions.guest_scope(principal).subquery()
    contacts = _guest_contacts(principal)
    return eligible.where(
        ~select(Conversation.id)
        .where(
            Conversation.workspace_id == Workspace.id,
            Conversation.direct_key == conversations.direct_key(ids),
            Conversation.archived_at.is_not(None),
        )
        .exists(),
        or_(
            Workspace.id.not_in(select(guest.c.workspace_id)),
            and_(true(), *(_contact_in_workspace(contacts, Workspace.id, uid) for uid in others)),
        ),
        *(known_people.among_in(limits, Workspace.id, literal(uid, Uuid)) for uid in others),
    )


async def _open_in_shared(
    session: AsyncSession,
    principal: Principal,
    ids: list[uuid.UUID],
    current_workspace_id: uuid.UUID | None = None,
    *,
    require_current_workspace: bool = False,
) -> ConversationAccess | None:
    eligible = _shared_with_contacts(principal, ids, await known_people.limits(session, principal))
    if require_current_workspace:
        eligible = eligible.where(Workspace.id == current_workspace_id)
    workspaces = list(await session.scalars(eligible))
    workspaces.sort(key=lambda workspace: workspace.id != current_workspace_id)
    for workspace in workspaces:
        for user_id in sorted(ids):
            await lock_person(session, user_id, workspace.id)
        if (await session.scalar(eligible.where(Workspace.id == workspace.id))) is None:
            continue
        access = await permissions.get_workspace_access(
            session, principal, workspace.id, guests=True
        )
        if access is not None:
            try:
                opened, _ = await conversations.open_direct(session, principal, access, ids)
            except ApiError as error:
                if error.code != "conversation.participant_not_found":
                    raise
            else:
                return opened
    return None


async def sources(
    session: AsyncSession, principal: Principal, anchor: ConversationAccess
) -> list[ConversationAccess]:
    key = anchor.conversation.direct_key
    if key is None:
        return [anchor]
    rows = await session.execute(
        readable_conversations(principal)
        .where(ConversationMember.user_id == principal.user_id, Conversation.direct_key == key)
        .order_by(Conversation.id)
        .execution_options(populate_existing=True)
    )
    if not (result := [access_from_row(principal, row) for row in rows]):
        raise ApiError(404, "conversation.not_found", "Conversation not found")
    return result


async def sources_for_update(
    session: AsyncSession,
    principal: Principal,
    anchor: ConversationAccess,
) -> list[ConversationAccess]:
    allowed = await sources(session, principal, anchor)
    await session.execute(
        select(ConversationMember)
        .where(ConversationMember.id.in_([item.member.id for item in allowed if item.member]))
        .order_by(ConversationMember.conversation_id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    return await sources(session, principal, anchor)


def _live_participants(principal: Principal, *, merged: bool):
    active = (
        permissions.workspace_members_with_access(
            Conversation.workspace_id, guests=True, verified_users=_verified_participants(principal)
        )
        .join(
            ConversationMember,
            and_(
                ConversationMember.user_id == WorkspaceMember.user_id,
                ConversationMember.conversation_id == Conversation.id,
            ),
        )
        .where(WorkspaceMember.user_id == any_(Conversation.participant_ids))
        .with_only_columns(func.count())
        .correlate(Conversation)
        .scalar_subquery()
    )
    all_listed_active = active == func.cardinality(Conversation.participant_ids)
    if merged:
        return all_listed_active
    members = (
        select(func.count())
        .select_from(ConversationMember)
        .where(ConversationMember.conversation_id == Conversation.id)
        .correlate(Conversation)
        .scalar_subquery()
    )
    # Workspace departure removes the membership. A group with one source can
    # continue with its remaining members.
    return or_(
        and_(Conversation.kind == ConversationKind.GROUP, members >= 2, active == members),
        and_(Conversation.kind == ConversationKind.DIRECT, all_listed_active),
    )


async def write_target(
    session: AsyncSession, principal: Principal, allowed: list[ConversationAccess]
) -> ConversationAccess | None:
    if not allowed:
        return None
    if allowed[0].conversation.direct_key is None:
        return allowed[0]
    # Person-authored replies count as conversation activity even when they stay in a thread.
    latest = (
        select(Message.created_at)
        .where(
            Message.conversation_id == Conversation.id,
            Message.author_kind == AuthorKind.PERSON,
            Message.deleted_at.is_(None),
        )
        .order_by(Message.created_at.desc(), Message.id.desc())
        .limit(1)
        .correlate(Conversation)
        .scalar_subquery()
    )
    target_id = await session.scalar(
        select(Conversation.id)
        .join(Workspace, Workspace.id == Conversation.workspace_id)
        .where(
            Conversation.id.in_([a.conversation.id for a in allowed]),
            Conversation.id.in_(readable_ids(principal)),
            Conversation.archived_at.is_(None),
            _live_participants(principal, merged=len(allowed) > 1),
        )
        .order_by(latest.desc().nulls_last(), Workspace.created_at, Workspace.id, Conversation.id)
        .limit(1)
    )
    return next((a for a in allowed if a.conversation.id == target_id), None)


async def _group_drafts(
    session: AsyncSession, principal: Principal, allowed: list[ConversationAccess]
) -> tuple[str, list[list[uuid.UUID]], list[str]]:
    """Recover the participant lists used by older composers from readable group history."""
    groups = {source.conversation.id: source.conversation for source in allowed}
    participants = {group.id: set(group.participant_ids or []) for group in groups.values()}
    participant_sets = {tuple(sorted(people)) for people in participants.values()}
    event = Message.system_event["event"].astext
    rows = await session.execute(
        select(Message.conversation_id, Message.seq, event, Message.system_event["user_id"].astext)
        .where(
            Message.conversation_id.in_(groups),
            Message.conversation_id.in_(readable_ids(principal)),
            Message.author_kind == AuthorKind.SYSTEM,
            event.in_(("member.added", "member.joined", "member.left", "member.removed")),
        )
        .order_by(Message.seq.desc())
    )
    for group_id, seq, change, user_id in rows:
        if user_id is None or seq > groups[group_id].last_seq:
            continue
        people = participants[group_id]
        person = uuid.UUID(user_id)
        if change in ("member.added", "member.joined"):
            people.discard(person)
        else:
            people.add(person)
        participant_sets.add(tuple(sorted(people)))
    ordered = sorted(groups, key=lambda source_id: (groups[source_id].created_at, source_id))
    original = [
        f"group:{conversations.direct_key(sorted(participants[source_id]))}"
        if groups[source_id].kind is ConversationKind.GROUP
        else groups[source_id].direct_key or str(source_id)
        for source_id in ordered
    ]
    memberships = {source.conversation.id: source.member for source in allowed}
    members = [member for source_id in ordered if (member := memberships[source_id])]
    known = [identity for member in members for identity in member.draft_identities or []]
    identity = next(iter(known), original[0])
    if principal.session_id and any(
        not member.draft_identities or member.draft_identities[0] != identity for member in members
    ):
        locked = {
            member.conversation_id: member
            for member in await session.scalars(
                select(ConversationMember)
                .where(
                    ConversationMember.id.in_([member.id for member in members]),
                    ConversationMember.conversation_id.in_(readable_ids(principal)),
                )
                .order_by(ConversationMember.conversation_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        }
        members = [locked[source_id] for source_id in ordered if source_id in locked]
        known = [identity for member in members for identity in member.draft_identities or []]
        identity = next(iter(known), original[0])
        # When histories with different original participants meet, each readable
        # membership keeps the shared identity so it survives either source being lost.
        for member in members:
            member.draft_identities = [
                identity,
                *(value for value in member.draft_identities or [] if value != identity),
            ]
    aliases = list(dict.fromkeys(value for value in [*known, *original] if value != identity))
    return identity, [list(people) for people in sorted(participant_sets)], aliases


async def thread_info(
    session: AsyncSession,
    principal: Principal,
    anchor: ConversationAccess,
) -> GlobalThread:
    allowed = await sources(session, principal, anchor)
    destination = await write_target(session, principal, allowed)
    target = destination or anchor
    ids = [a.conversation.id for a in allowed]
    labels = dict(
        (
            await session.execute(
                select(Workspace.id, Workspace.name).where(
                    Workspace.id.in_([a.conversation.workspace_id for a in allowed])
                )
            )
        ).all()
    )
    unread = dict(
        (
            await session.execute(
                select(
                    ConversationMember.conversation_id,
                    conversations.unread_count(messages.content_visible(principal)),
                ).where(
                    ConversationMember.user_id == principal.user_id,
                    ConversationMember.conversation_id.in_(ids),
                    ConversationMember.conversation_id.in_(readable_ids(principal)),
                )
            )
        ).all()
    )
    counts: dict[uuid.UUID, int] = {}
    pinned_count = scheduled_count = 0
    if len(ids) > 1:
        stats = await _source_message_counts(session, principal, ids)
        counts = {source_id: count for source_id, count, _ in stats}
        pinned_count = sum(pins for _, _, pins in stats)
        scheduled_count = (
            await session.scalar(
                select(func.count())
                .select_from(ScheduledMessage)
                .where(
                    ScheduledMessage.author_id == principal.user_id,
                    ScheduledMessage.state == ScheduledState.PENDING,
                    ScheduledMessage.conversation_id.in_(ids),
                    ScheduledMessage.conversation_id.in_(readable_ids(principal)),
                )
            )
            or 0
        )
    members = [a.member for a in allowed if a.member]
    muted, notify = notifications.thread_preferences(members)
    muted_in = (
        next((labels[a.conversation.workspace_id] for a in allowed if a.member is muted), None)
        if muted
        else None
    )
    writable = not principal.read_only and (
        destination.conversation.archived_at is None
        if destination
        else bool(
            await _shared_destinations(
                session, principal, target.conversation.participant_ids or []
            )
        )
    )
    project = None
    if anchor.conversation.project_id and anchor.role is not None:
        project = await session.scalar(
            select(Project.name).where(Project.id == anchor.conversation.project_id)
        )
    group_workspaces = []
    draft_identity = anchor.conversation.direct_key or str(anchor.conversation.id)
    draft_participant_sets = []
    draft_aliases = []
    if any(
        source.conversation.kind is ConversationKind.GROUP
        or (source.member and source.member.draft_identities)
        for source in allowed
    ):
        draft_identity, draft_participant_sets, draft_aliases = await _group_drafts(
            session, principal, allowed
        )
    if target.conversation.kind is ConversationKind.GROUP:
        limits = await known_people.limits(session, principal)
        guest = permissions.guest_scope(principal).subquery()
        shared = _shared(
            principal,
            [
                user_id
                for user_id in target.conversation.participant_ids or []
                if user_id != principal.user_id
            ],
        ).where(
            or_(
                Workspace.id.not_in(select(guest.c.workspace_id)),
                Workspace.id.in_([source.conversation.workspace_id for source in allowed]),
            ),
            *(
                known_people.among_in(limits, Workspace.id, literal(uid, Uuid))
                for uid in target.conversation.participant_ids or []
            ),
        )
        group_workspaces = list(await session.scalars(shared.with_only_columns(Workspace.name)))
    return GlobalThread(
        id=ids[0],
        draft_identity=draft_identity,
        draft_participant_sets=draft_participant_sets,
        draft_aliases=draft_aliases,
        target=await conversations.describe(session, target),
        sources=[
            GlobalConversation(
                conversation_id=a.conversation.id,
                workspace_id=a.conversation.workspace_id,
                workspace_name=labels[a.conversation.workspace_id],
                unread_count=unread.get(a.conversation.id, 0),
                last_read_seq=a.member.last_read_seq if a.member else None,
                last_seq=a.conversation.last_seq,
                message_count=counts.get(a.conversation.id, 0),
            )
            for a in allowed
        ],
        project_name=project,
        pinned_count=pinned_count,
        scheduled_count=scheduled_count,
        group_workspaces=group_workspaces,
        participants=await _people(session, target.conversation.participant_ids or []),
        writable=writable,
        needs_destination=writable and destination is None,
        muted_in=muted_in,
        notify=notify,
    )


async def _people(session: AsyncSession, ids: list[uuid.UUID]) -> list[ConversationParticipantOut]:
    if not ids:
        return []
    return [
        ConversationParticipantOut(user_id=user.id, name=user.name, avatar_url=user.avatar_url)
        for user in await session.scalars(
            select(User).where(User.id.in_(ids)).order_by(User.name, User.id)
        )
    ]


async def _source_message_counts(session: AsyncSession, principal: Principal, ids: list[uuid.UUID]):
    return (
        await session.execute(
            select(
                Message.conversation_id,
                func.count(),
                func.count().filter(Message.pinned_at.is_not(None)),
            )
            .where(
                Message.conversation_id.in_(ids),
                Message.conversation_id.in_(readable_ids(principal)),
                Message.deleted_at.is_(None),
                Message.author_kind != AuthorKind.SYSTEM,
                messages.content_visible(principal),
            )
            .group_by(Message.conversation_id)
        )
    ).all()


async def _common_spaces(
    session: AsyncSession, principal: Principal, peer_ids: set[uuid.UUID]
) -> dict[uuid.UUID, set[uuid.UUID]]:
    scope = permissions.workspace_scope(principal, guests=True).subquery()
    guest_spaces = permissions.guest_scope(principal).subquery()
    active = permissions.workspace_members_with_access(scope.c.workspace_id, guests=True)
    stmt = (
        active.with_only_columns(WorkspaceMember.user_id, WorkspaceMember.workspace_id)
        .join_from(WorkspaceMember, scope, scope.c.workspace_id == WorkspaceMember.workspace_id)
        .where(
            WorkspaceMember.user_id.in_(peer_ids),
            or_(
                WorkspaceMember.workspace_id.not_in(select(guest_spaces.c.workspace_id)),
                _contact_in_workspace(
                    _guest_contacts(principal),
                    WorkspaceMember.workspace_id,
                    WorkspaceMember.user_id,
                ),
            ),
            known_people.among_in(
                await known_people.limits(session, principal),
                WorkspaceMember.workspace_id,
                WorkspaceMember.user_id,
            ),
        )
    )
    spaces: dict[uuid.UUID, set[uuid.UUID]] = {}
    for user_id, workspace_id in await session.execute(stmt):
        spaces.setdefault(user_id, set()).add(workspace_id)
    return spaces


async def list_conversations(
    session: AsyncSession,
    principal: Principal,
    *,
    kind: Filter,
    workspace_id: uuid.UUID | None,
    unread_only: bool,
    sidebar: bool,
    q: str | None,
    cursor: str | None,
    limit: int,
) -> GlobalConversationPage:
    is_favourite = (
        select(Favourite.id)
        .where(
            Favourite.conversation_id == Conversation.id,
            Favourite.user_id == principal.user_id,
            Favourite.workspace_id.in_(
                select(
                    permissions.workspace_scope(principal, guests=True).subquery().c.workspace_id
                )
            ),
        )
        .correlate(Conversation)
        .exists()
    )
    # Start at the caller's indexed memberships. Other public channels can be opened by ID.
    candidates = readable_conversations(principal).where(
        ConversationMember.user_id == principal.user_id, Conversation.archived_at.is_(None)
    )
    rows = candidates.with_only_columns(
        Conversation.id,
        Conversation.direct_key,
        Conversation.workspace_id,
        func.coalesce(Conversation.last_message_at, Conversation.created_at).label("activity"),
        # A new channel shows at once to who made it or was added. A direct conversation that
        # was only opened shows once somebody writes.
        case(
            (Conversation.kind != ConversationKind.CHANNEL, Conversation.last_message_at),
            else_=func.coalesce(Conversation.last_message_at, Conversation.created_at),
        ).label("written"),
        conversations.unread_messages(messages.content_visible(principal))
        .exists()
        .label("has_unread"),
        is_favourite.label("favourite"),
    ).subquery()
    key = func.coalesce(rows.c.direct_key, cast(rows.c.id, String))
    grouped = (
        select(
            func.array_agg(aggregate_order_by(rows.c.id, rows.c.id))[1].label("id"),
            func.max(rows.c.activity).label("activity"),
            func.max(rows.c.written).label("written"),
            func.bool_or(rows.c.has_unread).label("has_unread"),
            func.bool_or(rows.c.favourite).label("favourite"),
            func.array_agg(rows.c.id).label("source_ids"),
            func.array_agg(rows.c.workspace_id).label("workspace_ids"),
        )
        .group_by(key)
        .subquery()
    )
    scope = permissions.workspace_scope(principal, guests=True).subquery()
    favourite = grouped.c.favourite if sidebar else literal(False)
    stmt = (
        select(
            Conversation,
            Workspace.name.label("workspace_name"),
            Project.name.label("project_name"),
            *grouped.c,
        )
        .join(grouped, grouped.c.id == Conversation.id)
        .join(Workspace, Workspace.id == Conversation.workspace_id)
        .outerjoin_from(
            Conversation,
            Project,
            and_(
                Project.id == Conversation.project_id,
                Project.id.in_(select(permissions.access_scope(principal).subquery().c.project_id)),
            ),
        )
    )
    if unread_only:
        stmt = stmt.where(grouped.c.has_unread)
    if sidebar:
        # What the person is part of now: a channel nobody writes in stays in the full list.
        recent = grouped.c.written > func.now() - SIDEBAR_ACTIVITY
        stmt = stmt.where(or_(grouped.c.favourite, grouped.c.has_unread, recent))
    if workspace_id is not None:
        peers = permissions.workspace_members_with_access(workspace_id, guests=True).where(
            WorkspaceMember.user_id == any_(Conversation.participant_ids)
        )
        shared = peers.with_only_columns(func.count()).correlate(
            Conversation
        ).scalar_subquery() == func.cardinality(Conversation.participant_ids)
        guest = permissions.guest_scope(principal, workspace_id=workspace_id).exists()
        contacts = _guest_contacts(principal)
        # Every peer must be reachable in a readable conversation of the guest workspace.
        hidden_peer = (
            select(User.id)
            .where(
                User.id == any_(Conversation.participant_ids),
                User.id != principal.user_id,
                ~_contact_in_workspace(contacts, workspace_id, User.id),
            )
            .correlate(Conversation)
            .exists()
        )
        unknown_peer = (
            select(User.id)
            .where(
                User.id == any_(Conversation.participant_ids),
                ~known_people.among(
                    User.id, await known_people.seen(session, principal, workspace_id)
                ),
            )
            .correlate(Conversation)
            .exists()
        )
        stmt = stmt.where(
            select(scope.c.workspace_id).where(scope.c.workspace_id == workspace_id).exists(),
            or_(
                func.array_position(grouped.c.workspace_ids, workspace_id).is_not(None),
                and_(shared, or_(~guest, ~hidden_peer), ~unknown_peer),
            ),
        )
    if q:
        match = "%" + q.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_") + "%"
        named_person = (
            select(User.id)
            .where(
                User.id == any_(Conversation.participant_ids),
                User.id != principal.user_id,
                User.name.ilike(match),
            )
            .correlate(Conversation)
            .exists()
        )
        named_space = (
            select(Workspace.id)
            .where(Workspace.id == any_(grouped.c.workspace_ids), Workspace.name.ilike(match))
            .correlate(grouped)
            .exists()
        )
        stmt = stmt.where(or_(Conversation.name.ilike(match), named_person, named_space))
    is_channel = Conversation.kind == ConversationKind.CHANNEL
    count_total = (
        select(func.count())
        .select_from(grouped)
        .where(grouped.c.has_unread)
        .correlate(None)
        .scalar_subquery()
        if workspace_id is not None or q
        else literal(None)
    )
    direct_count, channel_count, unread_total = (
        await session.execute(
            stmt.with_only_columns(
                func.count().filter(~is_channel),
                func.count().filter(is_channel),
                count_total,
                maintain_column_froms=True,
            ).where(grouped.c.has_unread)
        )
    ).one()
    if kind != "all":
        stmt = stmt.where(is_channel if kind == "channel" else ~is_channel)
    order = (favourite, grouped.c.activity, grouped.c.id)
    if cursor:
        try:
            flag, stamp, ident = cursor.split("|")
            if flag not in {"0", "1"}:
                raise ValueError
            point = datetime.fromisoformat(stamp)
            if point.tzinfo is None:
                raise ValueError
            ident = uuid.UUID(ident)
        except ValueError as exc:
            raise ApiError(
                422, "messaging.invalid_cursor", "The messages cursor is invalid"
            ) from exc
        stmt = stmt.where(tuple_(*order) < tuple_(sidebar and flag == "1", point, ident))
    stmt = stmt.order_by(*(column.desc() for column in (order if sidebar else order[1:]))).limit(
        limit + 1
    )
    page = (await session.execute(stmt)).all()
    source_ids = [id for row in page[:limit] for id in row.source_ids]
    unread = (
        dict(
            (
                await session.execute(
                    select(
                        ConversationMember.conversation_id,
                        conversations.unread_count(messages.content_visible(principal)),
                    ).where(
                        ConversationMember.user_id == principal.user_id,
                        ConversationMember.conversation_id.in_(source_ids),
                        ConversationMember.conversation_id.in_(readable_ids(principal)),
                    )
                )
            ).all()
        )
        if source_ids
        else {}
    )
    people = {
        p.user_id: p
        for p in await _people(
            session, list({uid for row in page[:limit] for uid in row[0].participant_ids or []})
        )
    }
    previews = await _previews(session, principal, source_ids) if source_ids and not sidebar else {}
    peers = {
        row.id: set(row[0].participant_ids or []) - {principal.user_id}
        for row in page[:limit]
        if row[0].direct_key is not None
    }
    common = {}
    if peers and not sidebar:
        spaces = await _common_spaces(session, principal, set().union(*peers.values()))
        common = {
            row_id: len(set.intersection(*(spaces.get(uid, set()) for uid in ids)))
            for row_id, ids in peers.items()
            if ids
        }
    tail = page[limit - 1] if len(page) > limit else None
    return GlobalConversationPage(
        items=[
            GlobalConversationRow(
                conversation=conversations.conversation_out(
                    row[0],
                    participants=[
                        people[uid] for uid in row[0].participant_ids or [] if uid in people
                    ],
                ),
                source_ids=row.source_ids,
                workspace_name=row.workspace_name,
                project_name=row.project_name,
                common_workspace_count=common.get(row.id, 0),
                activity_at=row.activity,
                unread_count=sum(unread.get(id, 0) for id in row.source_ids),
                favourite=row.favourite,
                **_preview_fields(
                    max(
                        (previews[id] for id in row.source_ids if id in previews),
                        key=lambda preview: preview.at,
                        default=None,
                    )
                ),
            )
            for row in page[:limit]
        ],
        next_cursor=(
            f"{int(tail.favourite)}|{tail.activity.isoformat()}|{tail.id}"
            if tail is not None
            else None
        ),
        unread_direct=direct_count,
        unread_channel=channel_count,
        unread_total=direct_count + channel_count if unread_total is None else unread_total,
    )


def _preview_fields(preview: Preview | None) -> dict:
    return {
        "preview": preview and preview.text,
        "preview_kind": preview and preview.kind,
        "preview_author_id": preview and preview.author_id,
        "preview_author": preview and preview.author,
    }


async def _previews(
    session: AsyncSession,
    principal: Principal,
    source_ids: list[uuid.UUID],
) -> dict[uuid.UUID, Preview]:
    latest = (
        select(Message)
        .where(
            Message.conversation_id == Conversation.id,
            conversations.IN_TIMELINE,
            Message.deleted_at.is_(None),
            Message.author_kind != AuthorKind.SYSTEM,
        )
        .order_by(Message.created_at.desc(), Message.id.desc())
        .limit(1)
        .correlate(Conversation)
        .lateral()
    )
    message = aliased(Message, latest)
    rows = (
        await session.execute(
            select(message, Conversation.workspace_id)
            .select_from(Conversation)
            .join(message, true())
            .where(Conversation.id.in_(source_ids), Conversation.id.in_(readable_ids(principal)))
        )
    ).all()
    found = [item for item, _ in rows]
    spaces = {item.conversation_id: workspace_id for item, workspace_id in rows}
    hidden = await messages.withheld(session, found, principal)
    shown = [item for item in found if item.id not in hidden]
    hidden_pages = await unreadable_pages(session, principal, [item.body for item in shown])
    people = {item.author_id for item in shown if item.author_id}
    people.update(*(mentioned_users(item.mentions) for item in shown))
    names = await known_people.names(session, principal, people)
    titles = await _titles(session, principal, shown, hidden_pages)
    with_files = set(
        await session.scalars(
            select(MessageAttachment.message_id).where(
                MessageAttachment.message_id.in_([item.id for item in shown])
            )
        )
    )
    # A guest learns the names of the people they share a conversation with, and of no group.
    guest_spaces = set(
        await session.scalars(
            permissions.guest_scope(principal).with_only_columns(WorkspaceMember.workspace_id)
        )
    )
    contacts = {
        workspace_id: await conversations.shared_with(session, workspace_id, principal.user_id)
        for workspace_id in guest_spaces.intersection(spaces.values())
    }
    # A body can refer to anyone by id: only people of its own workspace are named.
    members: dict[uuid.UUID, set[uuid.UUID]] = {}
    for workspace_id, user_id in await session.execute(
        select(WorkspaceMember.workspace_id, WorkspaceMember.user_id).where(
            WorkspaceMember.workspace_id.in_(set(spaces.values())),
            WorkspaceMember.user_id.in_(people),
        )
    ):
        members.setdefault(workspace_id, set()).add(user_id)
    previews = {}
    for item in shown:
        workspace_id = spaces[item.conversation_id]
        known = members.get(workspace_id, set())
        author_name = names.get(item.author_id)
        if workspace_id in contacts:
            known = known & contacts[workspace_id]
            author_name = author_name if item.author_id in known else None
        called = {id: name for id, name in names.items() if id in known}
        called |= invited_names(item.mentions)
        if workspace_id not in contacts:
            called |= await groups.names(session, workspace_id, item.mentions)
        text = one_line(without_pages(item.body, hidden_pages), called, titles)
        if (item.system_event or {}).get("url"):
            # The body of a call is a fixed English text: the client says it in its language.
            text, kind = "", "call"
        elif text:
            kind = "text"
        elif item.id in with_files:
            kind = "files"
        else:
            kind = "forward" if item.forwarded else "text"
        author = (
            "Syna"
            if item.author_kind is AuthorKind.ASSISTANT
            else (item.integration or {}).get("name")
            if item.author_kind is AuthorKind.INTEGRATION
            else author_name
        )
        previews[item.conversation_id] = Preview(
            item.created_at, text[:PREVIEW_LENGTH] or None, kind, item.author_id, author
        )
    return previews


async def _titles(
    session: AsyncSession,
    principal: Principal,
    shown: list[Message],
    hidden_pages: set[uuid.UUID],
) -> dict[uuid.UUID, str]:
    """The names of what the messages refer to, of what the reader can open."""
    from syna.pages.models import Page
    from syna.whiteboards.models import Whiteboard
    from syna.whiteboards.service import visible_whiteboards

    ids: dict[str, set[uuid.UUID]] = {"page": set(), "whiteboard": set(), "channel": set()}
    for item in shown:
        for mention in item.mentions:
            if mention["type"] in ids:
                ids[mention["type"]].add(uuid.UUID(mention["id"]))
    titles: dict[uuid.UUID, str] = {}
    if pages := ids["page"] - hidden_pages:
        titles |= dict(
            (await session.execute(select(Page.id, Page.title).where(Page.id.in_(pages)))).all()
        )
    if ids["whiteboard"]:
        boards = visible_whiteboards(principal).where(
            Whiteboard.id.in_(ids["whiteboard"]), Whiteboard.trashed_at.is_(None)
        )
        titles |= {board.id: board.title for board in await session.scalars(boards)}
    if ids["channel"]:
        titles |= dict(
            (
                await session.execute(
                    select(Conversation.id, Conversation.name).where(
                        Conversation.id.in_(ids["channel"]),
                        Conversation.id.in_(readable_ids(principal)),
                    )
                )
            ).all()
        )
    return titles


async def history(
    session: AsyncSession,
    principal: Principal,
    allowed: list[ConversationAccess],
    *,
    before: uuid.UUID | None,
    after: uuid.UUID | None,
    around: uuid.UUID | None,
    limit: int,
) -> MessagePage:
    if len(allowed) == 1:
        return await messages.history(
            session,
            allowed[0].conversation,
            principal,
            before=before,
            after=after,
            around=around,
            limit=limit,
            scope=(Message.conversation_id.in_(readable_ids(principal)),),
        )
    ids = [a.conversation.id for a in allowed]
    anchor = before or after or around
    bound = None
    if anchor:
        bound = (
            await session.execute(
                select(Message.created_at, Message.id).where(
                    Message.id == anchor,
                    Message.conversation_id.in_(ids),
                    Message.conversation_id.in_(readable_ids(principal)),
                )
            )
        ).one_or_none()
        if bound is None:
            raise ApiError(404, "message.not_found", "Message not found")

    async def window(count: int, *, newer: bool = False, include: bool = False):
        order = (Message.created_at, Message.id)
        inner = select(Message).where(
            Message.conversation_id == Conversation.id,
            conversations.IN_TIMELINE,
            messages.VISIBLE_IN_HISTORY,
        )
        if bound is not None:
            position = tuple_(*order)
            cursor = tuple_(*bound)
            if newer:
                inner = inner.where(position >= cursor if include else position > cursor)
            else:
                inner = inner.where(position <= cursor if include else position < cursor)
        inner = inner.order_by(*(order if newer else [column.desc() for column in order])).limit(
            count + 1
        )
        part = aliased(Message, inner.correlate(Conversation).lateral())
        columns = (part.created_at, part.id)
        stmt = (
            select(part)
            .select_from(Conversation)
            .join(part, true())
            .where(Conversation.id.in_(ids), Conversation.id.in_(readable_ids(principal)))
            .order_by(*(columns if newer else [column.desc() for column in columns]))
            .limit(count + 1)
        )
        rows = list(await session.scalars(stmt))
        return (rows[:count] if newer else rows[:count][::-1]), len(rows) > count

    if around:
        first, older = await window(limit // 2 + 1, include=True)
        last, newer = await window(limit - len(first), newer=True)
        rows = first + last
    elif after:
        rows, newer = await window(limit, newer=True)
        _, older = await window(0, include=True)
    else:
        rows, older = await window(limit)
        newer = before is not None and (await window(0, newer=True, include=True))[1]
    return MessagePage(
        items=await messages.serialize(session, rows, principal), has_older=older, has_newer=newer
    )


async def message_at(
    session: AsyncSession,
    principal: Principal,
    allowed: list[ConversationAccess],
    moment: datetime,
) -> uuid.UUID | None:
    """The first message written from a moment on, or the last one before it."""
    listed = select(Message.id).where(
        Message.conversation_id.in_([access.conversation.id for access in allowed]),
        Message.conversation_id.in_(readable_ids(principal)),
        conversations.IN_TIMELINE,
        messages.VISIBLE_IN_HISTORY,
        messages.content_visible(principal),
        Message.deleted_at.is_(None),
    )
    return await session.scalar(
        listed.where(Message.created_at >= moment).order_by(Message.created_at, Message.id).limit(1)
    ) or await session.scalar(
        listed.where(Message.created_at < moment)
        .order_by(Message.created_at.desc(), Message.id.desc())
        .limit(1)
    )


class _DestinationUnavailable(Exception):
    """A destination lost a grant before its transaction could lock it."""


async def lock_write_target(
    session: AsyncSession,
    principal: Principal,
    anchor: ConversationAccess,
    *,
    thread_root_id: uuid.UUID | None,
    attachment_conversation_id: uuid.UUID | None,
) -> ConversationAccess:
    key = anchor.conversation.direct_key
    anchor_id = anchor.conversation.id
    while True:
        anchor = await require_access(session, principal, anchor_id)
        if anchor.conversation.direct_key != key:
            raise _participants_changed()
        allowed = await sources(session, principal, anchor)
        if thread_root_id:
            _, target = await messages.require_message(session, principal, thread_root_id)
            if target.conversation.id not in {item.conversation.id for item in allowed}:
                raise ApiError(404, "message.not_found", "Message not found")
        else:
            target = await write_target(session, principal, allowed)
            if target is None:
                try:
                    target = await open_direct(
                        session, principal, anchor.conversation.participant_ids or [], None
                    )
                except ApiError as error:
                    if error.code == "conversation.participant_not_found":
                        raise _read_only() from error
                    raise
        try:
            # Release a rejected destination's locks before trying another workspace.
            async with session.begin_nested():
                conversation = target.conversation
                for user_id in sorted(conversation.participant_ids or [principal.user_id]):
                    await lock_person(session, user_id, conversation.workspace_id)
                await session.refresh(conversation, with_for_update=conversations.ROW_LOCK)
                if conversation.direct_key != key and (
                    thread_root_id or conversation.id == anchor_id
                ):
                    raise _participants_changed()
                access = await get_access(session, principal, conversation.id)
                if access is None or (
                    key is not None
                    and (
                        conversation.direct_key != key
                        or not await session.scalar(
                            select(Conversation.id).where(
                                Conversation.id == conversation.id,
                                _live_participants(principal, merged=len(allowed) > 1),
                            )
                        )
                    )
                ):
                    raise _DestinationUnavailable()
                if not thread_root_id and key is not None and conversation.archived_at is not None:
                    raise _DestinationUnavailable()
        except _DestinationUnavailable:
            if thread_root_id:
                raise _read_only() from None
            continue
        if attachment_conversation_id is not None and attachment_conversation_id != conversation.id:
            raise ApiError(
                409, "conversation.write_target_changed", "This conversation's destination changed"
            )
        return access


def _participants_changed() -> ApiError:
    return ApiError(
        409,
        "conversation.participants_changed",
        "The participants of this conversation changed",
    )


async def post(
    session: AsyncSession,
    principal: Principal,
    anchor: ConversationAccess,
    payload: GlobalMessageCreate,
) -> Message:
    # The people, not the conversation: which one takes the message may change meanwhile.
    attempt = messages.attempt_of(payload, anchor.conversation.direct_key or anchor.conversation.id)
    earlier = await messages.earlier_attempt(session, principal, attempt)
    if earlier is not None:
        return earlier
    target = await lock_write_target(
        session,
        principal,
        anchor,
        thread_root_id=payload.thread_root_id,
        attachment_conversation_id=payload.attachment_conversation_id
        if payload.attachment_ids
        else None,
    )
    return await messages.post_message(
        session,
        target,
        body=payload.body,
        thread_root_id=payload.thread_root_id,
        broadcast=payload.broadcast,
        attachment_ids=payload.attachment_ids,
        wakes_assistant=may_wake_assistant(principal),
        posted_in_messages=payload.thread_root_id is None,
        attempt=attempt,
    )


def _read_only() -> ApiError:
    return ApiError(
        409, "conversation.read_only", "A participant no longer has access to this conversation"
    )


async def mark_all_read(session: AsyncSession, principal: Principal) -> None:
    stmt = (
        readable_conversations(principal)
        .where(
            ConversationMember.user_id == principal.user_id,
            Conversation.archived_at.is_(None),
            conversations.unread_messages(messages.content_visible(principal)).exists(),
        )
        .order_by(ConversationMember.conversation_id)
        .with_for_update(key_share=True, of=ConversationMember)
    )
    changed = []
    for row in (await session.execute(stmt)).all():
        access = access_from_row(principal, row)
        state = await reads.set_read_position(
            session, access, observed_seq=access.conversation.last_seq, announce=False
        )
        changed.append((access, state))
    for access, state in changed:
        await reads.publish_read_position(session, access, state)
