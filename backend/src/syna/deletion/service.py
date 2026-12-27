"""What goes with an account, what stays, and what keeps it from being deleted."""

import enum
import re
import uuid
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import delete, func, literal, or_, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, jobs
from syna.auth import service as credentials
from syna.auth.models import DELETED_NAME, User, UserKind
from syna.auth.token_locks import lock_token_owner_for_change
from syna.capture import service as captures
from syna.capture.models import Capture
from syna.connections import tasks as connection_tasks
from syna.connections.models import Connection, ConnectionState
from syna.db import Base, matches_ids
from syna.memory.models import MemoryItem
from syna.messaging.mirror import SOURCE_TYPE
from syna.messaging.models import Conversation, Message
from syna.reviews.models import AccessReviewEntry
from syna.search import indexing
from syna.templates.models import PageTemplate
from syna.workspaces import access, hold, invites, trash
from syna.workspaces.models import (
    Duty,
    Invite,
    MembershipStatus,
    Role,
    Workspace,
    WorkspaceMember,
)

#: Rows that would go with the row of the account (``ON DELETE CASCADE``) and stay with it:
#: part of what others read or use, signed by a deleted account. Everything else that goes
#: with an account is deleted (:func:`_erase_what_is_theirs`), a table added later included.
KEPT = {
    ("agents", "user_id"),
    ("bots", "user_id"),
    ("comment_reactions", "user_id"),
    ("message_reactions", "user_id"),
    ("message_votes", "user_id"),
    ("page_contributors", "user_id"),
    ("page_templates", "created_by_id"),
    ("sample_workspaces", "created_by_id"),
}
#: Deleted by their own rules, before the rest.
_APART = {
    ("captures", "owner_id"),
    ("connections", "owner_id"),
    ("workspace_members", "user_id"),
}
#: Kept while a legal hold on their workspace is on. Nobody can open them meanwhile.
_UNDER_HOLD = {"ask_conversations", "ask_proposals"}


class Reason(enum.StrEnum):
    # The only owner of a workspace that has other people.
    LAST_OWNER = "last_owner"
    # Nobody else is in the workspace, and nothing of it may be deleted for good now.
    HELD = "held"
    # The only instance admin of an instance with other people.
    LAST_INSTANCE_ADMIN = "last_instance_admin"


@dataclass(slots=True)
class Plan:
    blockers: list[tuple[Reason, Workspace | None]] = field(default_factory=list)
    # The workspaces nobody else is in: they are deleted, with everything in them.
    goes: list[Workspace] = field(default_factory=list)
    # The person leaves them; what they wrote stays.
    stays: list[Workspace] = field(default_factory=list)


async def _others_in(session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    return bool(
        await session.scalar(
            select(
                select(WorkspaceMember.id)
                .join(User, User.id == WorkspaceMember.user_id)
                .where(
                    WorkspaceMember.workspace_id == workspace_id,
                    WorkspaceMember.user_id != user_id,
                    User.kind == UserKind.PERSON,
                )
                .exists()
            )
        )
    )


async def plan(session: AsyncSession, user_id: uuid.UUID, *, lock: bool = False) -> Plan:
    """What deleting the account does. With ``lock`` it stays true until the transaction ends:
    the admins and owners it was judged by, and the workspaces that go, are locked."""
    admins = (
        select(User.id, User.is_active)
        .where(or_(User.is_instance_admin, User.id == user_id))
        .order_by(User.id)
    )
    owners = (
        select(WorkspaceMember)
        .where(
            WorkspaceMember.workspace_id.in_(
                select(WorkspaceMember.workspace_id).where(WorkspaceMember.user_id == user_id)
            ),
            or_(WorkspaceMember.role == Role.OWNER, WorkspaceMember.user_id == user_id),
        )
        .order_by(WorkspaceMember.workspace_id, WorkspaceMember.id)
        .execution_options(populate_existing=True)
    )
    if lock:
        # In the order every change of an account takes them.
        await lock_token_owner_for_change(session, user_id)
        admins, owners = admins.with_for_update(), owners.with_for_update()
    others = [row for row in (await session.execute(admins)).all() if row.id != user_id]
    rows = list(await session.scalars(owners))
    active = set(
        await session.scalars(
            select(User.id).where(
                matches_ids(User.id, {row.user_id for row in rows}), User.is_active
            )
        )
    )
    found = Plan()
    is_admin = await session.scalar(select(User.is_instance_admin).where(User.id == user_id))
    if is_admin and not any(row.is_active for row in others):
        someone = await session.scalar(
            select(User.id)
            .where(User.id != user_id, User.kind == UserKind.PERSON, User.deleted_at.is_(None))
            .limit(1)
        )
        if someone is not None:
            found.blockers.append((Reason.LAST_INSTANCE_ADMIN, None))
    workspaces = await session.scalars(
        select(Workspace)
        .where(Workspace.id.in_({row.workspace_id for row in rows}))
        .order_by(func.lower(Workspace.name), Workspace.id)
        .execution_options(populate_existing=True)
    )
    for workspace in workspaces.all():
        alone = not await _others_in(session, workspace.id, user_id)
        if alone and lock:
            # Whoever is joining comes first, and is seen here, or finds nothing to join.
            await session.refresh(workspace, with_for_update=True)
            alone = not await _others_in(session, workspace.id, user_id)
        if alone:
            if await hold.is_held(session, workspace.id):
                found.blockers.append((Reason.HELD, workspace))
            else:
                found.goes.append(workspace)
            continue
        acting = {
            row.user_id
            for row in rows
            if row.workspace_id == workspace.id
            and row.role is Role.OWNER
            and row.status is MembershipStatus.ACTIVE
            and row.user_id in active
        }
        if acting == {user_id} and workspace.trashed_at is None:
            found.blockers.append((Reason.LAST_OWNER, workspace))
        else:
            found.stays.append(workspace)
    return found


async def erase(session: AsyncSession, user_id: uuid.UUID, found: Plan) -> None:
    """Delete the account, for good. ``found``: the locked plan, without blockers."""
    user = await session.get_one(User, user_id, populate_existing=True)
    name, email = user.name, user.email
    wrote_in = set(
        await session.scalars(
            select(Conversation.workspace_id)
            .where(
                Conversation.id.in_(
                    select(Message.conversation_id).where(Message.author_id == user_id)
                )
            )
            .distinct()
        )
    )
    going = {workspace.id for workspace in found.goes}
    await _leave(session, user_id, found)
    user.deleted_from = sorted((wrote_in | {w.id for w in found.stays}) - going, key=str)

    user.is_active = False
    user.is_instance_admin = False
    await credentials.revoke_credentials(session, user_id)
    # What follows a deactivated account follows a deleted one: devices, linked accounts and
    # servers, the photo, open connections. The log says it once, below.
    await events.emit(
        session, "user.deactivate", target_type="user", target_id=user_id, audit=False
    )
    await _erase_connections(session, user_id, going)
    await _erase_what_is_theirs(session, user_id)
    await _forget_name(session, user_id, name, user.deleted_from)

    placeholder = f"deleted-{user_id}@deleted.invalid"
    await session.execute(
        update(Invite)
        .where(or_(Invite.accepted_by_id == user_id, Invite.email == email))
        .where(Invite.accepted_at.is_not(None))
        .values(email=placeholder)
    )
    await session.execute(
        update(AccessReviewEntry)
        .where(AccessReviewEntry.user_id == user_id)
        .values(name=DELETED_NAME, email="")
    )
    await session.execute(
        update(AccessReviewEntry)
        .where(AccessReviewEntry.answered_by_id == user_id)
        .values(answered_by=DELETED_NAME)
    )

    user.name = DELETED_NAME
    user.email = placeholder
    user.deleted_at = datetime.now(UTC)
    for column in (
        "password_hash",
        "passkey_handle",
        "language",
        "time_zone",
        "meeting_link",
        "avatar_key",
        "totp_secret",
        "two_step_enabled_at",
        "totp_last_step",
    ):
        setattr(user, column, None)
    user.away = False
    user.text_size = 100
    await session.flush()
    await events.emit(session, "user.delete", target_type="user", target_id=user_id)


async def _leave(session: AsyncSession, user_id: uuid.UUID, found: Plan) -> None:
    members = {
        member.workspace_id: member
        for member in await session.scalars(
            select(WorkspaceMember).where(WorkspaceMember.user_id == user_id)
        )
    }
    for workspace in found.goes:
        await access.leave(session, members[workspace.id])
        await trash.delete_now(session, workspace)
    for workspace in found.stays:
        member = members[workspace.id]
        role = member.role
        if Duty.PEOPLE in member.duties:
            await invites.close_links_of(session, workspace.id, user_id)
        await access.leave(session, member)
        await events.emit(
            session,
            "member.remove",
            workspace_id=workspace.id,
            target_type="user",
            target_id=user_id,
            metadata={"role": role, "deleted": True},
        )


async def _erase_connections(
    session: AsyncSession, user_id: uuid.UUID, going: Collection[uuid.UUID]
) -> None:
    """Their personal connections go with their secrets. What they brought for their owner
    alone goes too; what they brought into a project stays there."""
    connections = await session.scalars(
        select(Connection)
        .where(Connection.owner_id == user_id, Connection.workspace_id.not_in(going))
        .with_for_update()
    )
    for connection in connections.all():
        if connection.audience_id is None:
            await session.delete(connection)
            continue
        connection.secrets = None
        connection.state = ConnectionState.DISABLED
        connection.next_sync_at = None
        connection.remove_requested_at = datetime.now(UTC)
        await jobs.enqueue(
            session,
            connection_tasks.remove,
            connection_id=connection.id,
            idempotency_key=f"connection-remove:{connection.id}",
        )
    await session.flush()


async def _erase_what_is_theirs(session: AsyncSession, user_id: uuid.UUID) -> None:
    for capture in await session.scalars(select(Capture).where(Capture.owner_id == user_id)):
        await captures.discard(session, capture)
    await session.execute(
        delete(PageTemplate).where(
            PageTemplate.created_by_id == user_id, PageTemplate.shared.is_(False)
        )
    )
    for table in reversed(Base.metadata.sorted_tables):
        for key in table.foreign_keys:
            column = key.parent
            if (
                key.column.table is not User.__table__
                or key.ondelete != "CASCADE"
                or (table.name, column.name) in KEPT | _APART
            ):
                continue
            stmt = delete(table).where(column == user_id)
            if table.name in _UNDER_HOLD:
                stmt = stmt.where(hold.not_held(table.c.workspace_id))
            await session.execute(stmt)


async def _forget_name(
    session: AsyncSession, user_id: uuid.UUID, name: str, workspace_ids: list[uuid.UUID]
) -> None:
    """Where a name was written down with what the person did, it is that of a deleted
    account: the author of what is in the memory, a forwarded message, and the transcripts of
    the conversations that search reads."""
    await session.execute(
        update(MemoryItem)
        .where(
            MemoryItem.author_name.is_not(None),
            or_(
                MemoryItem.author_user_id == user_id,
                MemoryItem.author_external_id == str(user_id),
            ),
        )
        .values(author_name=DELETED_NAME, updated_at=MemoryItem.updated_at)
        .execution_options(synchronize_session=False)
    )
    await session.execute(
        update(Message)
        .where(Message.forwarded["author_id"].astext == str(user_id))
        .values(forwarded=Message.forwarded.op("||")(literal({"author_name": DELETED_NAME}, JSONB)))
        .execution_options(synchronize_session=False)
    )
    for workspace_id in workspace_ids:
        # The text names another person with it, or one whose name starts with it: that name
        # is still theirs.
        shared = await session.scalar(
            select(User.id)
            .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
            .where(
                WorkspaceMember.workspace_id == workspace_id,
                User.id != user_id,
                or_(User.name == name, User.name.startswith(f"{name} ", autoescape=True)),
            )
            .limit(1)
        )
        if shared is not None:
            continue
        signed, mentioned = f"**{name}**", rf"@{re.escape(name)}\M"
        changed = await session.scalars(
            update(MemoryItem)
            .where(
                MemoryItem.workspace_id == workspace_id,
                MemoryItem.source_type == SOURCE_TYPE,
                MemoryItem.body.contains(name, autoescape=True),
            )
            .values(
                body=func.regexp_replace(
                    func.replace(MemoryItem.body, signed, f"**{DELETED_NAME}**"),
                    mentioned,
                    f"@{DELETED_NAME}",
                    "g",
                ),
                updated_at=MemoryItem.updated_at,
            )
            .returning(MemoryItem.id)
            .execution_options(synchronize_session=False)
        )
        if changed.all():
            await indexing.enqueue_reindex(session, workspace_id)
