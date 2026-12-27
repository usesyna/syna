"""Ownership and verification of document pages."""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Collection
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import and_, case, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from syna import events, permissions
from syna.auth.models import User, UserKind
from syna.errors import ApiError
from syna.memory import derivations
from syna.pages import reading
from syna.pages.models import Page, PageKind, VerificationState
from syna.pages.schemas import PageOwner, PageVerification
from syna.permissions import Principal, Role
from syna.workspaces import people as known_people
from syna.workspaces.models import Project, WorkspaceMember

if TYPE_CHECKING:
    from syna.pages.service import PageAccess


def expired():
    return and_(Page.verified_at.is_not(None), Page.verification_expires_at <= func.now())


def state_of(page: Page) -> VerificationState:
    if page.verified_at is None:
        return VerificationState.UNVERIFIED
    if page.verification_expires_at and page.verification_expires_at <= datetime.now(UTC):
        return VerificationState.EXPIRED
    return VerificationState.VERIFIED


def state_column():
    return case(
        (Page.verified_at.is_(None), VerificationState.UNVERIFIED.value),
        (expired(), VerificationState.EXPIRED.value),
        else_=VerificationState.VERIFIED.value,
    )


def can_verify(found: PageAccess) -> bool:
    return found.principal.token_id is None and (
        found.access.role.at_least(Role.EDITOR) or found.page.owner_id == found.access.user_id
    )


async def details(session: AsyncSession, found: PageAccess) -> PageVerification | None:
    page = found.page
    if page.kind is not PageKind.DOC or page.trashed_at is not None:
        return None
    project = await session.get_one(Project, page.project_id)
    people = {person for person in (page.owner_id, page.verified_by_id) if person is not None}
    names = await known_people.names(session, found.principal, people)
    return PageVerification(
        state=state_of(page),
        owner_id=page.owner_id,
        owner_name=names.get(page.owner_id),
        verified_by_name=names.get(page.verified_by_id),
        verified_by_id=page.verified_by_id,
        verified_at=page.verified_at,
        expires_at=page.verification_expires_at,
        interval_days=project.verification_days,
        reset_on_edit=project.verification_reset_on_edit,
        can_verify=can_verify(found) and not await reading.snapshot_only(session, page.id),
    )


async def _lock(
    session: AsyncSession, found: PageAccess, *, verify_content: bool = False
) -> PageAccess:
    from syna.pages import service

    project_id = found.page.project_id
    page_id = found.page.id
    if not await permissions.lock_active_tenancy(session, found.page.workspace_id, project_id):
        raise service._not_found("Page not found")
    if verify_content:
        await reading.lock_sources(session, page_id)
    await session.execute(select(Page.id).where(Page.id == page_id).with_for_update())
    current = await service.get_page(session, found.principal, page_id, in_trash=False)
    if current.page.project_id != project_id:
        raise ApiError(409, "page.moved", "The page moved. Try again.")
    if current.page.kind is not PageKind.DOC:
        raise ApiError(409, "page.verification_unsupported", "Only document pages can be verified.")
    return current


async def _record(session: AsyncSession, page: Page, action: str, **metadata) -> None:
    await events.emit(
        session,
        action,
        workspace_id=page.workspace_id,
        target_type="page",
        target_id=page.id,
        metadata={"project_id": page.project_id, **metadata},
    )


async def _clear_expiry_notices(session: AsyncSession, page_id: uuid.UUID) -> None:
    # Imported here: the notification centre imports the page service through its sources.
    from syna.notifications.models import Notification
    from syna.notifications.service import publish_read

    cleared = await session.scalars(
        delete(Notification)
        .where(
            Notification.source_type == "page",
            Notification.source_id == page_id,
            Notification.kind == "page_verification_expired",
        )
        .returning(Notification)
    )
    by_user: dict[uuid.UUID, list[Notification]] = defaultdict(list)
    for notice in cleared:
        by_user[notice.user_id].append(notice)
    for user_id, notices in by_user.items():
        await publish_read(session, user_id, notices)


async def eligible_owners(session: AsyncSession, found: PageAccess) -> list[PageOwner]:
    page = found.page
    if page.kind is not PageKind.DOC:
        return []
    people = list(
        await session.execute(
            select(User.id, User.name)
            .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
            .where(
                WorkspaceMember.workspace_id == page.workspace_id,
                User.is_active,
                User.kind == UserKind.PERSON,
            )
            .order_by(func.lower(User.name), User.id)
        )
    )
    readers = await permissions.readers_of(
        session,
        page.workspace_id,
        page.project_id,
        page.level_rank,
        {person.id for person in people},
    )
    return [PageOwner(id=person.id, name=person.name) for person in people if person.id in readers]


async def set_owner(session: AsyncSession, found: PageAccess, owner_id: uuid.UUID | None) -> None:
    from syna.pages import service

    current = await _lock(session, found)
    permissions.ensure_role(current.access, Role.EDITOR)
    page = current.page
    if page.owner_id == owner_id:
        return
    if owner_id is not None:
        user = await session.get(User, owner_id)
        owner = (
            await service.find_page(
                session, Principal(user_id=owner_id, two_step_verified=True), page.id
            )
            if user and user.is_active and user.kind is UserKind.PERSON
            else None
        )
        if owner is None:
            raise ApiError(422, "page.owner_unavailable", "Choose a person who can open this page.")
    page.owner_assignment_id = uuid.uuid4()
    page.owner_id = owner_id
    page.verification_notified_at = None
    await _clear_expiry_notices(session, page.id)
    await _record(session, page, "page.change_owner", owner_id=owner_id)


async def verify(
    session: AsyncSession, found: PageAccess, *, summary_revision: str | None = None
) -> None:
    current = await _lock(session, found, verify_content=True)
    if not can_verify(current):
        permissions.ensure_browser_session(current.principal)
        permissions.ensure_role(current.access, Role.EDITOR)
    page = current.page
    actor = current.access.user_id
    user = await session.get(User, actor)
    if user is None or user.kind is not UserKind.PERSON:
        raise ApiError(403, "page.verification_person_required", "A person must verify the page.")
    await reading.require_writable(session, page.id)
    project = await session.get_one(Project, page.project_id, populate_existing=True)
    now = datetime.now(UTC)
    page.owner_id = page.owner_id or actor
    page.verified_by_id = actor
    page.verified_at = now
    days = project.verification_days
    page.verification_expires_at = now + timedelta(days=days) if days else None
    page.verification_notified_at = None
    await _clear_expiry_notices(session, page.id)
    await _record(session, page, "page.verify", interval_days=days)
    # Verifying the page as it was shown confirms it as a summary of its sources too: a redo
    # asked or a source changed since the person looked is never cleared unseen.
    mirror = await derivations.page_mirror(session, page.id) if summary_revision else None
    if mirror is not None:
        await derivations.confirm(
            session, mirror, principal=current.principal, revision=summary_revision
        )


async def reset_after_edit(
    session: AsyncSession, page_id: uuid.UUID, editor_ids: Collection[uuid.UUID]
) -> None:
    editor_id = next(iter(editor_ids)) if len(editor_ids) == 1 else None
    owner = func.coalesce(Page.owner_id, Page.verified_by_id)
    edited_by_someone_else = len(editor_ids) > 1 or owner.is_distinct_from(editor_id)
    reset = await session.execute(
        update(Page)
        .where(
            Page.id == page_id,
            Page.verified_at.is_not(None),
            or_(Page.verification_expires_at.is_(None), Page.verification_expires_at > func.now()),
            edited_by_someone_else,
            select(Project.verification_reset_on_edit)
            .where(Project.id == Page.project_id)
            .scalar_subquery(),
        )
        .values(
            verified_at=None,
            verified_by_id=None,
            verification_expires_at=None,
            verification_notified_at=None,
        )
        .returning(Page.workspace_id, Page.project_id)
    )
    row = reset.one_or_none()
    if row is not None:
        await events.emit(
            session,
            "page.reset_verification",
            workspace_id=row.workspace_id,
            target_type="page",
            target_id=page_id,
            actor_user_id=editor_id,
            metadata={"project_id": row.project_id},
        )


def expiry_notice_id(
    page_id: uuid.UUID, verified_at: datetime, assignment_id: uuid.UUID | None
) -> uuid.UUID:
    return uuid.uuid5(assignment_id or page_id, verified_at.isoformat())


EXPIRY_BATCH = 100


async def notify_expired(session: AsyncSession) -> int:
    """Send one notice per expiry, in the same transaction as recording delivery."""
    # Imported here: the notification centre imports the page service through its sources.
    from syna.notifications import registry
    from syna.notifications.models import Notification

    owner = Principal(user_id=Page.owner_id, two_step_verified=True)
    scope = permissions.access_scope(owner).correlate(Page).lateral()
    pages = list(
        await session.scalars(
            select(Page)
            .join(
                scope,
                permissions.content_visible(
                    owner, scope, Page.project_id, Page.level_rank, audience_id=Page.audience_id
                ),
            )
            .options(undefer(Page.owner_assignment_id))
            .where(
                expired(),
                Page.trashed_at.is_(None),
                Page.owner_id.is_not(None),
                Page.verification_notified_at.is_(None),
                permissions.active_project(Page.project_id),
            )
            .order_by(Page.verification_expires_at, Page.id)
            .limit(EXPIRY_BATCH)
            .with_for_update(of=Page, skip_locked=True)
        )
    )
    delivered = 0
    for page in pages:
        target_id = expiry_notice_id(page.id, page.verified_at, page.owner_assignment_id)
        notices = await registry.create(
            session,
            registry.Notice(
                kind="page_verification_expired",
                workspace_id=page.workspace_id,
                user_ids=[page.owner_id],
                source=registry.Ref("page", page.id),
                target=registry.Ref("page_verification", target_id),
            ),
        )
        if notices or await session.scalar(
            select(Notification.id).where(
                Notification.kind == "page_verification_expired",
                Notification.user_id == page.owner_id,
                Notification.source_id == page.id,
                Notification.target_id == target_id,
            )
        ):
            page.verification_notified_at = datetime.now(UTC)
            delivered += 1
            await registry.publish(session, notices)
    return delivered
