"""Manage document audiences under the same project lock as page tree changes."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions, realtime, weblinks
from syna.audiences import service as audiences
from syna.audiences.models import Audience, AudienceMember
from syna.auth.models import User
from syna.errors import ApiError
from syna.memory import service as memory
from syna.memory.errors import RuleViolation
from syna.memory.models import MemoryItem, MemoryKind
from syna.notifications import registry
from syna.pages import service
from syna.pages.models import Page, PageKind
from syna.pages.schemas import (
    PageAudienceMember,
    PagePrivacy,
    PagePrivacyChange,
    PagePrivacyPreview,
    PrivatePagePerson,
)
from syna.sharing.content import attachment_ids
from syna.workspaces.models import Role, Workspace, WorkspaceMember


async def details(session: AsyncSession, found: service.PageAccess) -> PagePrivacy:
    page = found.page
    audience = await session.get(Audience, page.audience_id) if page.audience_id else None
    overview = permissions.workspace_access_overview(page.workspace_id).subquery()
    rows = (
        await session.execute(
            select(User.id, User.name)
            .join(overview, overview.c.user_id == User.id)
            .where(overview.c.project_id == page.project_id)
            .order_by(User.name, User.id)
        )
    ).all()
    eligible = await permissions.readers_of(
        session, page.workspace_id, page.project_id, page.level_rank, {row.id for row in rows}
    )
    members = await audiences.list_audience_members(session, audience.id) if audience else eligible
    return PagePrivacy(
        owner_id=audience.page_owner_id if audience else None,
        people=[
            PrivatePagePerson(
                user_id=row.id,
                name=row.name,
                eligible=row.id in eligible,
                reader=row.id in members and row.id in eligible,
            )
            for row in rows
        ],
    )


async def change(
    session: AsyncSession, found: service.PageAccess, change: PagePrivacyChange
) -> PagePrivacyPreview:
    permissions.ensure_browser_session(found.principal)
    found = await service._relock(session, found, Role.EDITOR, in_trash=False)
    page, actor = found.page, found.access.user_id
    state = await details(session, found)
    if page.audience_id:
        if state.owner_id != actor or change.mode not in {"members", "project"}:
            raise ApiError(403, "page.private_owner", "Only the private page owner may share it")
    elif change.mode not in {"author", "self"} or (
        actor != page.created_by_id and not found.access.role.at_least(Role.ADMIN)
    ):
        raise ApiError(
            403,
            "page.private_author",
            "Only the author or a project admin may make this page private",
        )
    if page.parent_id and await session.scalar(
        select(Page.audience_id).where(Page.id == page.parent_id)
    ):
        raise ApiError(
            409,
            "page.private_parent",
            "Change sharing on the private parent or move this page first",
        )
    eligible = {person.user_id for person in state.people if person.eligible}
    current = {person.user_id for person in state.people if person.reader}
    owner_id = state.owner_id or (actor if change.mode == "self" else page.created_by_id)
    wanted = eligible if change.mode == "project" else {owner_id}
    if change.mode == "members":
        wanted |= change.member_ids
    if not wanted <= eligible:
        raise ApiError(
            422,
            "page.private_ineligible",
            "Everyone selected must have project access and sufficient clearance",
        )
    await service._ensure_subtree_reachable(session, found.principal, page)
    tree = select(service._subtree(page.id).c.id)
    rows = (
        await session.execute(
            select(
                Page.id, Page.kind, Page.audience_id, Page.cover_attachment_id, Page.content_json
            ).where(Page.id.in_(tree))
        )
    ).all()
    if any(
        row.audience_id != page.audience_id or row.kind != PageKind.DOC for row in rows
    ) or await session.scalar(service._boards_under(page.id).limit(1)):
        raise ApiError(
            409, "page.private_tree", "Sharing requires a tree of documents with the same audience"
        )
    if any(row.cover_attachment_id or attachment_ids(row.content_json) for row in rows):
        raise ApiError(409, "page.private_files", "Remove project files before changing privacy")

    def people(ids: set) -> list[PageAudienceMember]:
        return [
            PageAudienceMember(user_id=p.user_id, name=p.name)
            for p in state.people
            if p.user_id in ids
        ]

    preview = PagePrivacyPreview(gained=people(wanted - current), lost=people(current - wanted))
    if not change.confirm:
        return preview
    # Serialize owner removal with granting this audience. The member.remove
    # subscriber closes the newly created audience if removal commits second.
    locked = await session.scalar(
        select(WorkspaceMember.id)
        .where(
            WorkspaceMember.workspace_id == page.workspace_id, WorkspaceMember.user_id == owner_id
        )
        .with_for_update(read=True)
    )
    if not locked:
        raise ApiError(409, "page.private_ineligible", "The selected owner has left the workspace")
    found = await service.get_page(session, found.principal, page.id, Role.EDITOR, in_trash=False)
    audience_id = None
    if change.mode != "project":
        shared_elsewhere = page.audience_id and await session.scalar(
            select(Page.id)
            .where(Page.audience_id == page.audience_id, Page.id.not_in(tree))
            .limit(1)
        )
        if page.audience_id and not shared_elsewhere:
            await audiences.set_audience_members(session, page.audience_id, wanted)
            audience_id = page.audience_id
        else:
            audience = await audiences.create_audience(
                session, page.workspace_id, wanted, page_owner_id=owner_id
            )
            audience_id = audience.id
    ids = [row.id for row in rows]
    await session.execute(update(Page).where(Page.id.in_(ids)).values(audience_id=audience_id))
    # Change every mirror before propagating to facts with evidence on multiple subpages.
    mirrors = await session.scalars(
        select(MemoryItem.id).where(
            MemoryItem.kind == MemoryKind.PAGE, MemoryItem.external_id.in_([str(i) for i in ids])
        )
    )
    try:
        await memory.set_audience(session, list(mirrors), audience_id)
    except RuleViolation as exc:
        raise ApiError(
            409, "page.private_evidence", "A fact has evidence from another private audience"
        ) from exc
    await events.emit(
        session,
        "page.change_privacy",
        workspace_id=page.workspace_id,
        target_type="page",
        target_id=page.id,
        metadata={
            "private": audience_id is not None,
            "page_ids": ids,
            "gained": len(preview.gained),
            "lost": len(preview.lost),
        },
        payload={
            "page_ids": ids,
            "notify_author": page.created_by_id
            if change.mode == "self" and owner_id != page.created_by_id
            else None,
        },
    )
    recipients = sorted(current | wanted)
    for start in range(0, len(recipients), 100):
        await realtime.publish_ephemeral(
            session,
            "access.changed",
            {"workspace_id": page.workspace_id},
            realtime.to_users(recipients[start : start + 100], workspace_id=page.workspace_id),
        )
    return preview


async def close_departed(session: AsyncSession, event: events.Event) -> None:
    ids = list(
        await session.scalars(
            update(Audience)
            .where(
                Audience.workspace_id == event.workspace_id,
                Audience.page_owner_id == uuid.UUID(str(event.target_id)),
                Audience.closed_at.is_(None),
            )
            .values(closed_at=func.now())
            .returning(Audience.id)
        )
    )
    if ids:
        await session.execute(delete(AudienceMember).where(AudienceMember.audience_id.in_(ids)))


async def trash_closed(session: AsyncSession, now: datetime | None = None) -> None:
    now = now or datetime.now(UTC)
    expired = select(Audience.id).where(Audience.closed_at <= now - timedelta(days=30))
    rows = (
        await session.execute(
            update(Page)
            .where(Page.audience_id.in_(expired), Page.trashed_at.is_(None))
            .values(trashed_at=now)
            .returning(Page.id, Page.workspace_id)
        )
    ).all()
    for row in rows:
        await events.emit(
            session,
            "page.trash",
            workspace_id=row.workspace_id,
            target_type="page",
            target_id=row.id,
            payload={"page_ids": [row.id]},
        )


events.subscribe(close_departed, actions=["member.remove"])


class PrivacyNoticeSource:
    """A personal Inbox notice scoped to the workspace. It carries no page reference."""

    name = "page_privacy"

    def readable(self, principal, workspace_id):
        return permissions.workspace_scope(principal, workspace_id=workspace_id).with_only_columns(
            WorkspaceMember.workspace_id
        )

    async def readers(self, session, workspace_id, source_id, user_ids):
        if workspace_id != source_id:
            return set()
        return await permissions.members_with_access(session, workspace_id, user_ids)

    async def silenced(self, session, source_id, user_ids):
        return set()

    async def render(self, session, principal, notifications):
        scope = permissions.workspace_scope(principal).subquery()
        slugs = dict(
            (
                await session.execute(
                    select(Workspace.id, Workspace.slug)
                    .join(scope, scope.c.workspace_id == Workspace.id)
                    .where(Workspace.id.in_({n.workspace_id for n in notifications}))
                )
            ).all()
        )
        return {
            n.id: registry.Rendered(
                place=None, excerpt=None, path=weblinks.notifications(slugs[n.workspace_id])
            )
            for n in notifications
            if n.workspace_id in slugs
        }


registry.register_source(PrivacyNoticeSource())


@registry.on("page.change_privacy")
async def notify_author(session, event):
    author = event.payload.get("notify_author")
    if not author:
        return []
    return [
        registry.Notice(
            kind="page_made_private",
            workspace_id=event.workspace_id,
            user_ids=[author],
            source=registry.Ref("page_privacy", event.workspace_id),
            target=registry.Ref("notice", uuid.uuid4()),
            actor_id=event.actor_user_id,
        )
    ]
