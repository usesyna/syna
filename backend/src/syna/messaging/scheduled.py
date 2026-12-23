"""Scheduled messages: written now, posted later as their author.

A scheduled message has the content of a message (text, a thread, files the
author uploaded to the conversation) and a time. Until it is sent it is visible
to its author only, through these functions: it is not a message, so nothing
mirrors it into the memory, search does not find it and nobody is notified.

At its time a job posts it through the normal path (``messages.post_message``)
as the author, after checking again, under the lock of the conversation, that they
can still read it (and so post in it). A message scheduled with an access token is posted with
that token's access: when the token was revoked or expired since, it fails with
``no_access``. When they cannot, or posting is refused, the message stays
in their list as ``failed`` with the reason, and they get a notification
(``scheduled_message_failed``) that tells them without naming a conversation
they may no longer read. Once sent, the text is the message's alone: the row
keeps the id of the message and an empty ``body``.
"""

import logging
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import status
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import ColumnElement, Select, func, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, jobs, permissions, weblinks
from syna.auth.principal import principal_of_token, principal_of_user
from syna.db import SessionLocal
from syna.errors import ApiError, DatabaseBusy, is_lock_unavailable
from syna.limits import MAX_SCHEDULED_MESSAGES_PER_PERSON
from syna.messaging import messages
from syna.messaging.access import (
    ConversationAccess,
    active_conversation,
    get_access,
    lock_person,
    may_wake_assistant,
    readable_conversations,
    require_live_direct_participants,
)
from syna.messaging.conversations import ROW_LOCK
from syna.messaging.models import (
    Conversation,
    Message,
    MessageAttachment,
    ScheduledMessage,
    ScheduledState,
)
from syna.messaging.schemas import MessageBody
from syna.notifications import registry
from syna.notifications.registry import Notice, Ref, Rendered
from syna.permissions import Principal, reaches_conversations
from syna.workspaces.models import Workspace

logger = logging.getLogger("syna.messaging")
# The state Postgres gives the transaction it ends to settle a deadlock.
DEADLOCK = "40P01"

SEND_TASK = "messaging.send_scheduled"
# How far ahead a message may be scheduled.
MAX_AHEAD = timedelta(days=366)


class ScheduledCreate(BaseModel):
    body: MessageBody = ""
    thread_root_id: uuid.UUID | None = None
    broadcast: bool = False
    attachment_ids: list[uuid.UUID] = Field(default_factory=list, max_length=10)
    send_at: AwareDatetime


class GlobalScheduledCreate(ScheduledCreate):
    attachment_conversation_id: uuid.UUID | None = Field(
        default=None, description="Conversation in which these files were uploaded."
    )


class ScheduledUpdate(BaseModel):
    """The fields present change. A failed message scheduled again is pending again."""

    body: MessageBody | None = None
    attachment_ids: list[uuid.UUID] | None = Field(default=None, max_length=10)
    send_at: AwareDatetime | None = None


class ScheduledOut(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    conversation_id: uuid.UUID
    thread_root_id: uuid.UUID | None
    body: str = Field(description="Empty once sent: the text is then the message's.")
    broadcast: bool
    attachment_ids: list[uuid.UUID]
    send_at: datetime
    state: ScheduledState
    failure: str | None = Field(
        description="Why it was not sent: `no_access`, `archived`, or the code of the refusal."
    )
    message_id: uuid.UUID | None = Field(description="The message once it is sent.")
    created_at: datetime


def _not_found() -> ApiError:
    return ApiError(
        status.HTTP_404_NOT_FOUND, "scheduled_message.not_found", "Scheduled message not found"
    )


def out(row: ScheduledMessage) -> ScheduledOut:
    return ScheduledOut(
        id=row.id,
        workspace_id=row.workspace_id,
        conversation_id=row.conversation_id,
        thread_root_id=row.thread_root_id,
        body=row.body,
        broadcast=row.broadcast,
        attachment_ids=list(row.attachment_ids),
        send_at=row.send_at,
        state=row.state,
        failure=row.failure,
        message_id=row.message_id,
        created_at=row.created_at,
    )


def _mine(principal: Principal) -> list[ColumnElement[bool]]:
    """The caller's scheduled messages. A token reaches those of the conversations it reads:
    never a direct conversation when it is limited to projects or a level."""
    conditions = [
        ScheduledMessage.author_id == principal.user_id,
        active_conversation(ScheduledMessage.conversation_id, limited=True),
    ]
    if principal.token_id is not None:
        readable = readable_conversations(principal).with_only_columns(Conversation.id)
        conditions.append(ScheduledMessage.conversation_id.in_(readable.scalar_subquery()))
    return conditions


def _check_time(send_at: datetime) -> None:
    now = datetime.now(UTC)
    if send_at <= now or send_at > now + MAX_AHEAD:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "scheduled_message.invalid_time",
            "Schedule the message in the future, within a year",
        )


async def _check_content(
    session: AsyncSession,
    access: ConversationAccess,
    body: str,
    attachment_ids: list[uuid.UUID],
    thread_root_id: uuid.UUID | None,
) -> None:
    await require_live_direct_participants(session, access.conversation)
    if not body.strip() and not attachment_ids:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "message.empty",
            "A message needs some text or a file",
        )
    if attachment_ids:
        found = await session.scalar(
            select(func.count())
            .select_from(MessageAttachment)
            .join(Message, Message.id == MessageAttachment.message_id, isouter=True)
            .where(
                MessageAttachment.attachment_id.in_(attachment_ids),
                MessageAttachment.conversation_id == access.conversation.id,
                MessageAttachment.message_id.is_(None),
            )
        )
        if found != len(set(attachment_ids)):
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "message.invalid_attachments",
                "Every attachment must be a file you uploaded to this conversation and have "
                "not posted yet",
            )
    if thread_root_id is not None:
        root = await session.scalar(
            select(Message.id).where(
                Message.id == thread_root_id,
                Message.conversation_id == access.conversation.id,
                Message.thread_root_id.is_(None),
            )
        )
        if root is None:
            raise ApiError(
                status.HTTP_404_NOT_FOUND, "message.thread_not_found", "Thread not found"
            )


async def _enqueue(session: AsyncSession, row: ScheduledMessage) -> None:
    await jobs.enqueue(
        session,
        SEND_TASK,
        scheduled_id=row.id,
        delay=max(row.send_at - datetime.now(UTC), timedelta(seconds=1)),
        idempotency_key=f"scheduled:{row.id}:{row.send_at.timestamp()}",
    )


async def create(
    session: AsyncSession,
    principal: Principal,
    access: ConversationAccess,
    payload: ScheduledCreate,
) -> ScheduledMessage:
    _check_time(payload.send_at)
    await _check_content(
        session, access, payload.body, payload.attachment_ids, payload.thread_root_id
    )
    pending = await session.scalar(
        select(func.count()).where(
            ScheduledMessage.author_id == access.user_id,
            ScheduledMessage.state == ScheduledState.PENDING,
        )
    )
    if (pending or 0) >= MAX_SCHEDULED_MESSAGES_PER_PERSON:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "scheduled_message.too_many",
            f"You have {MAX_SCHEDULED_MESSAGES_PER_PERSON} scheduled messages waiting: send or "
            "cancel some first",
            params={"max": MAX_SCHEDULED_MESSAGES_PER_PERSON},
        )
    row = ScheduledMessage(
        workspace_id=access.conversation.workspace_id,
        conversation_id=access.conversation.id,
        author_id=access.user_id,
        token_id=principal.token_id,
        thread_root_id=payload.thread_root_id,
        body=payload.body,
        broadcast=payload.thread_root_id is not None and payload.broadcast,
        attachment_ids=list(dict.fromkeys(payload.attachment_ids)),
        send_at=payload.send_at,
        state=ScheduledState.PENDING,
    )
    session.add(row)
    await session.flush()
    await _enqueue(session, row)
    return row


async def list_mine(
    session: AsyncSession,
    principal: Principal,
    *,
    workspace_id: uuid.UUID | None = None,
    conversation_id: uuid.UUID | None = None,
) -> list[ScheduledOut]:
    """Pending and failed ones first by time, then the ones sent. Failed ones stay listed
    even when the conversation is out of reach, so the author learns why."""
    stmt = select(ScheduledMessage).where(*_mine(principal))
    if workspace_id is not None:
        stmt = stmt.where(ScheduledMessage.workspace_id == workspace_id)
    if conversation_id is not None:
        stmt = stmt.where(ScheduledMessage.conversation_id == conversation_id)
    rows = await session.scalars(
        stmt.order_by(ScheduledMessage.send_at, ScheduledMessage.id).limit(500)
    )
    return [out(row) for row in rows]


async def get_mine(
    session: AsyncSession, principal: Principal, scheduled_id: uuid.UUID, *, lock: bool = False
) -> ScheduledMessage:
    stmt = select(ScheduledMessage).where(ScheduledMessage.id == scheduled_id, *_mine(principal))
    row = await session.scalar(stmt.with_for_update() if lock else stmt)
    if row is None:
        raise _not_found()
    return row


def _require_open(row: ScheduledMessage) -> None:
    if row.state is ScheduledState.SENT:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "scheduled_message.already_sent",
            "This message was already sent: edit the message itself",
        )


async def update(
    session: AsyncSession, principal: Principal, row: ScheduledMessage, payload: ScheduledUpdate
) -> ScheduledMessage:
    _require_open(row)
    access = await get_access(session, principal, row.conversation_id)
    if access is None:
        raise _not_found()
    body = row.body if payload.body is None else payload.body
    attachments = row.attachment_ids if payload.attachment_ids is None else payload.attachment_ids
    await _check_content(session, access, body, list(attachments), row.thread_root_id)
    row.body = body
    row.attachment_ids = list(dict.fromkeys(attachments))
    # Whoever scheduled it last is who it is sent for.
    row.token_id = principal.token_id
    if payload.send_at is not None:
        _check_time(payload.send_at)
        row.send_at = payload.send_at
    if payload.send_at is not None or row.state is ScheduledState.FAILED:
        row.state = ScheduledState.PENDING
        row.failure = None
    await session.flush()
    await _enqueue(session, row)
    return row


async def cancel(session: AsyncSession, row: ScheduledMessage) -> None:
    _require_open(row)
    await session.delete(row)
    await session.flush()


async def _sender(session: AsyncSession, row: ScheduledMessage) -> Principal | None:
    """Who it is posted for: the author, or the token that scheduled it while it still
    authenticates and reaches conversations. The token is locked until the commit: it
    cannot be revoked while its message is posted."""
    if row.token_id is None:
        return await principal_of_user(session, row.author_id)
    principal = await principal_of_token(session, row.token_id, lock=True)
    if (
        principal is None
        or principal.user_id != row.author_id
        or principal.read_only
        or not reaches_conversations(principal)
    ):
        return None
    return principal


async def send_now(
    session: AsyncSession, principal: Principal, row: ScheduledMessage
) -> ScheduledMessage:
    return await send(session, row, requested_by=principal)


async def send(
    session: AsyncSession, row: ScheduledMessage, *, requested_by: Principal | None = None
) -> ScheduledMessage:
    """Post as the author or with the caller's credential. The scheduled row is locked."""
    if requested_by is None and row.state is not ScheduledState.PENDING:
        return row
    # Lock the account before the workspace, in the same order as workspace trash.
    # Membership, conversation and token locks keep the sender's access stable through posting.
    token_id = row.token_id if requested_by is None else requested_by.token_id
    await lock_person(session, row.author_id, row.workspace_id, uses_token=token_id is not None)
    tenancy = (
        await session.execute(
            select(Conversation.workspace_id, Conversation.project_id).where(
                Conversation.id == row.conversation_id
            )
        )
    ).one_or_none()
    if tenancy is None or not await permissions.lock_active_tenancy(session, *tenancy):
        if requested_by is not None:
            raise _not_found()
        return row
    if row.state is ScheduledState.SENT:
        return row
    if requested_by is not None:
        row.token_id = requested_by.token_id
        row.state = ScheduledState.PENDING
    await session.execute(
        select(Conversation.id)
        .where(Conversation.id == row.conversation_id)
        .with_for_update(**ROW_LOCK)
    )
    principal = await _sender(session, row)
    access = None
    if principal is not None:
        access = await get_access(session, principal, row.conversation_id)
    failure = None
    if access is None:
        failure = "no_access"
    elif access.conversation.archived_at is not None:
        failure = "archived"
    else:
        try:
            async with session.begin_nested():
                message = await messages.post_message(
                    session,
                    access,
                    body=row.body,
                    thread_root_id=row.thread_root_id,
                    broadcast=row.broadcast,
                    attachment_ids=list(row.attachment_ids),
                    wakes_assistant=may_wake_assistant(principal),
                )
        except ApiError as refused:
            failure = refused.code
        else:
            row.state = ScheduledState.SENT
            row.message_id = message.id
            row.sent_at = datetime.now(UTC)
            # The text lives in the message from now on: an edit or a deletion of it leaves
            # no earlier copy here.
            row.body = ""
    if failure is not None:
        row.state = ScheduledState.FAILED
        row.failure = failure
        await session.flush()
        created = await registry.create(
            session,
            Notice(
                kind="scheduled_message_failed",
                workspace_id=row.workspace_id,
                user_ids=[row.author_id],
                source=Ref("scheduled_message", row.id),
                target=Ref("scheduled_message", row.id),
            ),
        )
        await registry.publish(session, created)
    await session.flush()
    return row


async def send_due(scheduled_id: uuid.UUID) -> None:
    """The task: send it if it is due and still pending. Safe to run twice."""
    try:
        async with SessionLocal.begin() as session:
            row = await session.scalar(
                select(ScheduledMessage)
                .where(
                    ScheduledMessage.id == scheduled_id,
                    active_conversation(ScheduledMessage.conversation_id, limited=True),
                )
                .with_for_update(skip_locked=True)
            )
            if (
                row is None
                or row.state is not ScheduledState.PENDING
                or row.send_at > datetime.now(UTC) + timedelta(seconds=1)
            ):
                return
            await send(session, row)
    except (DatabaseBusy, DBAPIError) as error:
        if isinstance(error, DBAPIError) and not (
            is_lock_unavailable(error) or getattr(error.orig, "sqlstate", None) == DEADLOCK
        ):
            raise
        # The transaction rolled back. The sweep picks up the pending message again.
        logger.info("Scheduled message %s is pending after lock contention", scheduled_id)


async def sweep(session: AsyncSession) -> int:
    """Enqueue again the messages that are due and still waiting."""
    stale = list(
        await session.scalars(
            select(ScheduledMessage)
            .where(
                ScheduledMessage.state == ScheduledState.PENDING,
                ScheduledMessage.send_at < func.now() - timedelta(minutes=1),
                active_conversation(ScheduledMessage.conversation_id, limited=True),
            )
            .limit(500)
        )
    )
    for row in stale:
        await _enqueue(session, row)
    return len(stale)


async def _resume_pending(session: AsyncSession, event: events.Event) -> None:
    conversations = select(Conversation.id).where(
        Conversation.workspace_id == event.workspace_id,
        permissions.active_tenancy(Conversation.workspace_id, Conversation.project_id),
    )
    if event.action == "project.restore":
        conversations = conversations.where(Conversation.project_id == event.target_id)
    waiting = select(ScheduledMessage).where(
        ScheduledMessage.conversation_id.in_(conversations),
        ScheduledMessage.state == ScheduledState.PENDING,
    )
    for row in await session.scalars(waiting):
        await _enqueue(session, row)


events.subscribe(_resume_pending, actions=("workspace.restore", "project.restore"))


# --- In the notification centre ------------------------------------------------------


class ScheduledSource:
    """A scheduled message that could not be sent, for its author only."""

    name = "scheduled_message"

    def tenancy(self) -> Select:
        return select(ScheduledMessage.id, Conversation.workspace_id, Conversation.project_id).join(
            Conversation, Conversation.id == ScheduledMessage.conversation_id
        )

    def readable(self, principal: Principal, workspace_id: uuid.UUID | None) -> Select:
        # Of the conversations the caller reads: none for a token without the option.
        stmt = select(ScheduledMessage.id).where(*_mine(principal))
        if workspace_id is not None:
            stmt = stmt.where(ScheduledMessage.workspace_id == workspace_id)
        return stmt

    async def readers(self, session, workspace_id, source_id, user_ids) -> set[uuid.UUID]:
        author = await session.scalar(
            select(ScheduledMessage.author_id).where(ScheduledMessage.id == source_id)
        )
        return {author} & set(user_ids) if author is not None else set()

    async def silenced(self, session, source_id, user_ids) -> set[uuid.UUID]:
        return set()

    async def render(self, session, principal, notifications) -> dict[uuid.UUID, Rendered]:
        rows = {
            row.id: (row, rank)
            for row, rank in await session.execute(
                select(ScheduledMessage, Conversation.level_rank)
                .join(Conversation, Conversation.id == ScheduledMessage.conversation_id)
                .where(
                    ScheduledMessage.id.in_({n.source_id for n in notifications}),
                    ScheduledMessage.id.in_(self.readable(principal, None).scalar_subquery()),
                )
            )
        }
        slugs = dict(
            (
                await session.execute(
                    select(Workspace.id, Workspace.slug).where(
                        Workspace.id.in_({row.workspace_id for row, _ in rows.values()})
                    )
                )
            ).all()
        )
        rendered = {}
        for notification in notifications:
            if notification.source_id in rows:
                row, rank = rows[notification.source_id]
                rendered[notification.id] = Rendered(
                    place=None,
                    level_rank=rank,
                    excerpt=row.body[:280] or None,
                    path=weblinks.scheduled_messages(slugs[row.workspace_id]),
                )
        return rendered


registry.register_source(ScheduledSource())
