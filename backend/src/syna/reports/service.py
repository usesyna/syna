"""Who a report reaches, and what each of them sees of it."""

import uuid
from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import ColumnElement, Select, and_, func, literal, null, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions, weblinks
from syna.audit import router as audit
from syna.audit.models import AuditEvent
from syna.auth.models import User
from syna.avatars.service import sees
from syna.comments import service as comments
from syna.comments.models import Comment, CommentThread
from syna.errors import ApiError
from syna.messaging import messages, taking_out
from syna.messaging.access import get_access, readable_ids
from syna.messaging.models import (
    AuthorKind,
    Conversation,
    ConversationKind,
    Message,
    MessageAttachment,
)
from syna.notifications import registry
from syna.notifications.models import Notification
from syna.pages import service as pages
from syna.pages.models import Page
from syna.permissions import Principal, Role
from syna.ratelimit import RateLimiter
from syna.reports.models import ContentReport, ContentReportReason, ReportedKind
from syna.workspaces import hold
from syna.workspaces.models import Project, Workspace, WorkspaceMember

SOURCE = "report"
KIND = "content_reported"
NOTE_MAX = 500
hourly = RateLimiter(20, 3600.0)

MANAGERS = (Role.ADMIN, Role.OWNER)


@dataclass(slots=True)
class Thing:
    """What is reported, as the person who reports it reads it."""

    kind: ReportedKind
    id: uuid.UUID
    workspace_id: uuid.UUID
    author_id: uuid.UUID | None
    # Of a direct or group conversation: who receives the report does not read it.
    message: Message | None = None

    @property
    def is_private(self) -> bool:
        return self.message is not None


def _not_found(kind: ReportedKind) -> ApiError:
    return ApiError(status.HTTP_404_NOT_FOUND, f"report.{kind}_not_found", "Not found")


async def find(
    session: AsyncSession,
    principal: Principal,
    kind: ReportedKind,
    target_id: uuid.UUID,
    workspace_id: uuid.UUID | None = None,
) -> Thing:
    """What the caller reports, read with their own access; 404 when they do not read it."""
    try:
        match kind:
            case ReportedKind.MESSAGE:
                message, access = await messages.require_message(session, principal, target_id)
                hidden = await messages.withheld(session, [message], principal)
                if (
                    message.deleted_at is not None
                    or message.author_kind is AuthorKind.SYSTEM
                    or message.id in hidden
                ):
                    raise _not_found(kind)
                private = access.conversation.kind is not ConversationKind.CHANNEL
                return Thing(
                    kind,
                    message.id,
                    access.conversation.workspace_id,
                    message.author_id,
                    message if private else None,
                )
            case ReportedKind.COMMENT:
                comment, thread, _ = await comments.get_comment(session, principal, target_id)
                return Thing(kind, comment.id, thread.workspace_id, comment.author_id)
            case ReportedKind.PAGE:
                found = await pages.get_page(session, principal, target_id, in_trash=False)
                return Thing(kind, target_id, found.page.workspace_id, found.page.created_by_id)
            case ReportedKind.PERSON:
                if workspace_id is None:
                    raise _not_found(kind)
                await permissions.require_workspace_access(
                    session, principal, workspace_id, Role.GUEST
                )
                member = await session.scalar(
                    select(WorkspaceMember.id).where(
                        WorkspaceMember.workspace_id == workspace_id,
                        WorkspaceMember.user_id == target_id,
                    )
                )
                if member is None or not await sees(session, principal, target_id):
                    raise _not_found(kind)
                return Thing(kind, target_id, workspace_id, target_id)
    except (ApiError, HTTPException) as refused:
        if refused.status_code == status.HTTP_404_NOT_FOUND:
            raise _not_found(kind) from None
        raise


# --- Who it reaches ---------------------------------------------------------------


def _readable(principal: Principal, kind: ReportedKind) -> Select[tuple[uuid.UUID]]:
    """The ids of the things of a kind the principal reads now. A deleted message still says
    where it was."""
    if kind is ReportedKind.MESSAGE:
        return select(Message.id).where(
            Message.conversation_id.in_(readable_ids(principal)),
            messages.content_visible(principal),
        )
    if kind is ReportedKind.PAGE:
        return pages.visible_pages(principal).with_only_columns(Page.id)
    targets = [
        and_(
            CommentThread.target_type == name,
            CommentThread.target_id.in_(registry.get_source(name).readable(principal, None)),
        )
        for name in ("page", "memory_item")
    ]
    return (
        select(Comment.id)
        .join(CommentThread, CommentThread.id == Comment.thread_id)
        .where(or_(*targets))
    )


def _received(principal: Principal, workspace_id: uuid.UUID | None = None) -> Select:
    """``SELECT id`` of the reports the principal receives, open or closed: in a workspace they
    manage, about something they read or that came with a copy, neither made by them nor about
    them. A token receives none."""
    managed = permissions.workspace_scope(principal, workspace_id=workspace_id).subquery()
    me = principal.user_id
    return select(ContentReport.id).where(
        literal(principal.token_id is None and not principal.is_bot),
        ContentReport.workspace_id.in_(
            select(managed.c.workspace_id).where(managed.c.role.in_(MANAGERS))
        ),
        ContentReport.reporter_id.is_distinct_from(me),
        ContentReport.reported_id.is_distinct_from(me),
        or_(
            ContentReport.is_copied,
            ContentReport.kind == ReportedKind.PERSON,
            *(
                and_(
                    ContentReport.kind == kind,
                    ContentReport.target_id.in_(_readable(principal, kind)),
                )
                for kind in (ReportedKind.MESSAGE, ReportedKind.COMMENT, ReportedKind.PAGE)
            ),
        ),
    )


async def receivers(session: AsyncSession, thing: Thing, reporter_id: uuid.UUID) -> set[uuid.UUID]:
    """The managers of the workspace a report of the thing reaches now."""
    managers = await session.scalars(
        permissions.workspace_members_with_access(thing.workspace_id)
        .with_only_columns(WorkspaceMember.user_id)
        .where(
            WorkspaceMember.role.in_(MANAGERS),
            WorkspaceMember.user_id.not_in({reporter_id, thing.author_id} - {None}),
        )
    )
    found = set(managers)
    if thing.is_private or thing.kind is ReportedKind.PERSON:
        return found
    able = set()
    for user_id in found:
        reader = Principal(user_id=user_id, two_step_verified=True)
        ids = _readable(reader, thing.kind)
        column = ids.selected_columns[0]
        if await session.scalar(ids.where(column == thing.id).limit(1)) is not None:
            able.add(user_id)
    return able


# --- Reporting ----------------------------------------------------------------------


async def open_report(
    session: AsyncSession, reporter_id: uuid.UUID, thing: Thing
) -> ContentReport | None:
    return await session.scalar(
        select(ContentReport).where(
            ContentReport.reporter_id == reporter_id,
            ContentReport.kind == thing.kind,
            ContentReport.target_id == thing.id,
            ContentReport.closed_at.is_(None),
        )
    )


async def _copy(session: AsyncSession, principal: Principal, message: Message) -> dict[str, Any]:
    text, _ = await taking_out.written_out(session, principal, message)
    if not text and message.forwarded:
        text = message.forwarded.get("body") or ""
    files = await session.scalar(
        select(func.count()).where(MessageAttachment.message_id == message.id)
    )
    return {"text": text, "written_at": message.created_at.isoformat(), "files": files or 0}


async def report(
    session: AsyncSession,
    principal: Principal,
    thing: Thing,
    *,
    reason: ContentReportReason,
    note: str | None,
    send_copy: bool,
) -> None:
    """Tell who manages the workspace, or add to the report the person has open already."""
    me = principal.user_id
    if thing.author_id == me:
        raise ApiError(
            status.HTTP_409_CONFLICT, "report.your_own", "You cannot report what you wrote"
        )
    if thing.is_private and not send_copy:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "report.copy_needed",
            "Who manages the workspace does not read this conversation: send them a copy",
        )
    # Of two at once, the second adds to the first.
    key = f"report:{me}:{thing.kind}:{thing.id}"
    await session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0))))
    who = await receivers(session, thing, me)
    if not who:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "report.nobody",
            "Nobody else who manages this workspace can receive it",
        )
    made = await open_report(session, me, thing)
    if made is None:
        made = ContentReport(
            workspace_id=thing.workspace_id,
            reporter_id=me,
            kind=thing.kind,
            target_id=thing.id,
            reported_id=thing.author_id,
            reason=reason,
            note=note,
            copy=await _copy(session, principal, thing.message) if thing.message else None,
            is_copied=thing.is_private,
        )
        session.add(made)
        await session.flush()
        await _record(session, made, "create")
    else:
        made.reason = reason
        made.note = note or made.note
        await session.flush()
    await tell(session, made, who)


async def tell(session: AsyncSession, made: ContentReport, who: Collection[uuid.UUID]) -> None:
    """Notify each manager once."""
    ref = registry.Ref(SOURCE, made.id)
    created = await registry.create(
        session,
        registry.Notice(
            kind=KIND,
            workspace_id=made.workspace_id,
            user_ids=who,
            source=ref,
            target=ref,
            actor_id=made.reporter_id,
        ),
    )
    await registry.publish(session, created)


async def _record(session: AsyncSession, made: ContentReport, verb: str) -> None:
    await events.emit(
        session,
        f"report.{verb}",
        workspace_id=made.workspace_id,
        target_type="report",
        target_id=made.id,
        metadata={"kind": made.kind, "reason": made.reason},
    )


async def _audited(
    _session: AsyncSession, principal: Principal, workspace_id: uuid.UUID, _include_deleted: bool
) -> ColumnElement[bool]:
    """In the log only for who receives the report: the person reported may be an admin."""
    received = _received(principal, workspace_id).subquery()
    return AuditEvent.target_id.in_(select(func.cast(received.c.id, AuditEvent.target_id.type)))


audit.restrict_to_readers("report", _audited)


# --- What who receives it sees --------------------------------------------------------


@dataclass(slots=True)
class Received:
    report: ContentReport
    workspace: Workspace
    # The channel, or the title of the page; None for a direct conversation or a person.
    place: str | None = None
    # Where the thing opens; None when who receives the report does not read it there.
    path: str | None = None
    level_rank: int | None = None
    # It was deleted, or moved to the trash.
    is_gone: bool = False
    can_remove: bool = False


async def received(session: AsyncSession, principal: Principal, report_id: uuid.UUID) -> Received:
    """An open report with what it is about, as the caller reads it; 404 otherwise."""
    [found] = await _open(session, principal, {report_id}) or [None]
    if found is None:
        raise ApiError(
            status.HTTP_404_NOT_FOUND, "report.not_found", "This report is not open any more"
        )
    made = found.report
    held = await hold.is_held(session, found.workspace.id)
    if found.is_gone or found.path is None:
        return found
    if made.kind is ReportedKind.MESSAGE:
        message = await session.get_one(Message, made.target_id)
        access = await get_access(session, principal, message.conversation_id)
        found.can_remove = access is not None and access.can_manage and not held
    elif made.kind is ReportedKind.COMMENT:
        comment, _, target = await comments.get_comment(session, principal, made.target_id)
        found.can_remove = comments.can_delete(principal, comment, target) and not held
    elif made.kind is ReportedKind.PAGE:
        page = await pages.find_page(session, principal, made.target_id)
        found.can_remove = page is not None and page.access.role.at_least(Role.EDITOR)
    return found


async def _open(
    session: AsyncSession, principal: Principal, ids: Collection[uuid.UUID]
) -> list[Received]:
    rows = (
        await session.execute(
            select(ContentReport, Workspace)
            .join(Workspace, Workspace.id == ContentReport.workspace_id)
            .where(
                ContentReport.id.in_(ids),
                ContentReport.closed_at.is_(None),
                ContentReport.id.in_(_received(principal)),
            )
        )
    ).all()
    return [await _describe(session, principal, *row) for row in rows]


async def _describe(
    session: AsyncSession, principal: Principal, made: ContentReport, workspace: Workspace
) -> Received:
    found = Received(made, workspace)
    if made.kind is ReportedKind.PERSON:
        found.path = weblinks.people(workspace.slug)
        return found
    if made.kind is ReportedKind.MESSAGE:
        row = (
            await session.execute(
                select(Message, Conversation)
                .join(Conversation, Conversation.id == Message.conversation_id)
                .where(Message.id == made.target_id)
            )
        ).one_or_none()
        if row is None:
            found.is_gone = True
            return found
        message, conversation = row
        found.level_rank = conversation.level_rank
        found.is_gone = message.deleted_at is not None
        if await get_access(session, principal, conversation.id) is not None:
            found.place = conversation.name
            found.path = weblinks.message(
                workspace.slug, conversation.id, message.id, message.thread_root_id
            )
        return found
    if made.kind is ReportedKind.PAGE:
        page = await session.get_one(Page, made.target_id)
        found.place, found.level_rank = page.title, page.level_rank
        found.is_gone = page.trashed_at is not None
        found.path = weblinks.any_page(page.id)
        return found
    comment = await session.get_one(Comment, made.target_id)
    thread = await session.get_one(CommentThread, comment.thread_id)
    found.is_gone = comment.deleted_at is not None
    target = (
        await comments.targets.find(session, principal, thread.target_type, [thread.target_id])
    ).get(thread.target_id)
    if target is None:
        found.is_gone = True
        return found
    found.place, found.level_rank = target.title, target.level_rank
    if target.type == "page":
        project = await session.get_one(Project, target.project_id)
        found.path = weblinks.page(
            workspace.slug, project.slug, target.id, comment_thread_id=thread.id
        )
    else:
        found.path = weblinks.memory_item(workspace.slug, target.id, comment_thread_id=thread.id)
    return found


async def close(session: AsyncSession, principal: Principal, report_id: uuid.UUID) -> None:
    """The report is dealt with, for every manager. Who made it is not told how it ended."""
    ids = _received(principal).where(
        ContentReport.id == report_id, ContentReport.closed_at.is_(None)
    )
    made = await session.scalar(
        select(ContentReport).where(ContentReport.id.in_(ids)).with_for_update()
    )
    if made is None or made.closed_at is not None:
        raise ApiError(
            status.HTTP_404_NOT_FOUND, "report.not_found", "This report is not open any more"
        )
    made.closed_at = datetime.now(UTC)
    made.closed_by_id = principal.user_id
    made.note = None
    made.copy = None
    await session.flush()
    await registry.forget(session, source=registry.Ref(SOURCE, made.id))
    await _record(session, made, "close")


# --- As a source of the notifications -----------------------------------------------------


class _ReportSource:
    name = SOURCE

    def tenancy(self) -> Select:
        return select(ContentReport.id, ContentReport.workspace_id, null().label("project_id"))

    def readable(self, principal: Principal, workspace_id: uuid.UUID | None) -> Select:
        return _received(principal, workspace_id).where(ContentReport.closed_at.is_(None))

    async def readers(
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        source_id: uuid.UUID,
        user_ids: Collection[uuid.UUID],
    ) -> set[uuid.UUID]:
        found = set()
        for user_id in user_ids:
            principal = Principal(user_id=user_id, two_step_verified=True)
            ids = self.readable(principal, workspace_id).where(ContentReport.id == source_id)
            if await session.scalar(ids.limit(1)) is not None:
                found.add(user_id)
        return found

    async def silenced(
        self, session: AsyncSession, source_id: uuid.UUID, user_ids: Collection[uuid.UUID]
    ) -> set[uuid.UUID]:
        return set()

    async def render(
        self, session: AsyncSession, principal: Principal, notifications: list[Notification]
    ) -> dict[uuid.UUID, registry.Rendered]:
        found = await _open(session, principal, {item.source_id for item in notifications})
        shown = {
            one.report.id: registry.Rendered(
                place=one.place or None,
                # Never what was reported: this goes in e-mails and on locked phones.
                excerpt=None,
                path=weblinks.report(one.workspace.slug, one.report.id),
                level_rank=one.level_rank,
            )
            for one in found
        }
        return {item.id: shown[item.source_id] for item in notifications if item.source_id in shown}


registry.register_source(_ReportSource())


# --- For the job ------------------------------------------------------------------------------


async def waiting(session: AsyncSession, limit: int) -> list[uuid.UUID]:
    """Open reports, those looked at least recently first."""
    return list(
        await session.scalars(
            select(ContentReport.id)
            .where(
                ContentReport.closed_at.is_(None),
                permissions.active_workspace(ContentReport.workspace_id),
            )
            .order_by(ContentReport.updated_at, ContentReport.id)
            .limit(limit)
        )
    )


async def look_again(session: AsyncSession, report_id: uuid.UUID) -> None:
    """Tell who manages the workspace, or reads the thing, only since the report was made. A
    report of something that is no longer there at all ends."""
    made = await session.scalar(
        select(ContentReport)
        .where(ContentReport.id == report_id, ContentReport.closed_at.is_(None))
        .with_for_update(skip_locked=True)
    )
    if made is None:
        return
    made.updated_at = datetime.now(UTC)
    model = {
        ReportedKind.MESSAGE: Message,
        ReportedKind.COMMENT: Comment,
        ReportedKind.PAGE: Page,
        ReportedKind.PERSON: User,
    }[made.kind]
    there = await session.scalar(select(model.id).where(model.id == made.target_id))
    if there is None and not made.is_copied:
        made.closed_at = datetime.now(UTC)
        made.note = None
        return
    managers = await session.scalars(
        permissions.workspace_members_with_access(made.workspace_id)
        .with_only_columns(WorkspaceMember.user_id)
        .where(WorkspaceMember.role.in_(MANAGERS))
    )
    await tell(session, made, list(managers))
