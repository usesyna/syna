"""Reviewing, confirming and withdrawing a project's public site."""

import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime

from sqlalchemy import func, insert, literal, or_, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions, weblinks
from syna.config import get_settings
from syna.errors import ApiError, raise_on_unique
from syna.pages.models import Page, PageKind, PageRevision, PageRevisionKind
from syna.pages.service import visible_pages
from syna.sharing.service import may_publish
from syna.sites import databases, render, scope
from syna.sites.models import PublicSite, site_slug_reservations
from syna.sites.schemas import (
    SiteConfirmation,
    SitePreview,
    SitePreviewNode,
    SiteSettings,
    SiteState,
)
from syna.workspaces.models import Action, Project, ProjectVisibility, Role, Workspace
from syna.workspaces.service import ensure_level_exists
from syna.workspaces.settings import get_settings as get_workspace_settings
from syna.workspaces.switches import kept_people


def _url(slug: str) -> str:
    return weblinks.absolute(f"/s/{slug}")


def _address_taken() -> ApiError:
    return ApiError(409, "site.address_taken", "This site address is already in use")


def _preview_stale() -> ApiError:
    return ApiError(409, "site.preview_stale", "The site changed. Review the audience again")


async def project_site(session: AsyncSession, project_id: uuid.UUID) -> PublicSite | None:
    return await session.scalar(select(PublicSite).where(PublicSite.project_id == project_id))


async def _may_publish(session: AsyncSession, access: permissions.ProjectAccess) -> bool:
    return await _is_open(session, access) and await may_publish(session, access)


async def _is_open(session: AsyncSession, access: permissions.ProjectAccess) -> bool:
    visibility = await session.scalar(
        select(Project.visibility).where(Project.id == access.project_id)
    )
    return visibility == ProjectVisibility.WORKSPACE


def _may_unpublish(site: PublicSite, access: permissions.ProjectAccess, may: bool) -> bool:
    return may or access.role.at_least(Role.ADMIN) or access.user_id == site.confirmed_by_id


async def state(session: AsyncSession, access: permissions.ProjectAccess) -> SiteState:
    site = await project_site(session, access.project_id)
    if site is not None and site.level_rank > access.clearance_rank:
        raise scope.not_found()
    may = await _may_publish(session, access)
    published_at = None
    if site and site.published_at is not None:
        try:
            await scope.open_site(session, site.slug)
        except ApiError as error:
            if error.status_code != 404:
                raise
        else:
            published_at = site.published_at
    return SiteState(
        settings=scope.settings_of(site) if site else None,
        url=_url(site.slug) if site else None,
        published_at=published_at,
        visits=site.visits if site else 0,
        can_publish=may,
        can_unpublish=bool(site and site.published_at and _may_unpublish(site, access, may)),
        clearance_rank=access.clearance_rank,
        base_url=weblinks.absolute("/s/"),
    )


async def _preview(
    session: AsyncSession,
    principal: permissions.Principal,
    access: permissions.ProjectAccess,
    settings: SiteSettings,
) -> tuple[SitePreview, dict]:
    workspace = await session.get_one(Workspace, access.workspace_id)
    who = get_workspace_settings(workspace).public_links
    if (
        who == "off"
        or not get_settings().public_links_enabled
        or not await _is_open(session, access)
    ):
        raise ApiError(403, "site.disabled", "Public publishing is disabled")
    if who == "groups":
        await permissions.ensure_may(session, access, Action.PUBLISH)
    else:
        permissions.ensure_role(access, Role.ADMIN if who == "admins" else Role.EDITOR)
    permissions.ensure_can_assign_level(access, settings.level_rank)
    await ensure_level_exists(session, access.workspace_id, settings.level_rank)
    current = await project_site(session, access.project_id)
    if current and current.level_rank > access.clearance_rank:
        raise scope.not_found()
    existing = await session.scalar(
        select(site_slug_reservations.c.slug).where(
            site_slug_reservations.c.slug == settings.slug,
            site_slug_reservations.c.project_id != access.project_id,
        )
    )
    if existing:
        raise _address_taken()
    proposed = await scope.tree(session, access.project_id, settings, principal=principal)
    entries = proposed.included
    if settings.root_id and settings.root_id not in entries:
        raise ApiError(422, "site.empty", "Choose at least one eligible page or whiteboard")
    draft = PublicSite(project_id=access.project_id, **settings.model_dump())
    opened = scope.OpenSite(draft, access.workspace_id, entries)
    boards = {key for key, entry in entries.items() if entry.node.kind == "whiteboard"}
    files = await render.attachments(
        session,
        opened,
        await render.page_snapshots(session, entries.keys() - boards),
        await render.board_snapshots(session, boards),
    )
    views = await databases.preview_views(session, databases.site_scope(opened))
    confirmed = {
        "nodes": proposed.revisions(),
        "html": {
            str(key): entry.html_version
            for key, entry in entries.items()
            if entry.html_version is not None
        },
        "files": sorted(map(str, files)),
        "views": {
            str(database.id): {
                str(view.id) if view.id else "default": [column.id for column in view.columns]
                for view in database.views
            }
            for database in views
        },
    }
    fingerprint = json.dumps(
        [
            str(access.project_id),
            str(principal.user_id),
            current.confirmed.get("revision") if current else None,
            settings.model_dump(mode="json"),
            confirmed,
            [entry.node.model_dump(mode="json") for entry in entries.values()],
            [view.model_dump(mode="json") for view in views],
        ],
        sort_keys=True,
        separators=(",", ":"),
    )
    ticket = hmac.new(
        get_settings().secret_key.get_secret_value().encode(), fingerprint.encode(), hashlib.sha256
    ).hexdigest()
    former = current.confirmed if current and current.published_at else {}
    return SitePreview(
        url=_url(settings.slug),
        preview=ticket,
        attachments=len(files),
        databases=views,
        nodes=[
            SitePreviewNode(
                **entry.node.model_dump(),
                included=key in entries,
                confirmed=(
                    former.get("nodes", {}).get(str(key)) == entry.revision
                    and (
                        entry.html_version is None
                        or former.get("html", {}).get(str(key), {}).get("version")
                        == entry.html_version
                    )
                ),
            )
            for key, entry in proposed.entries.items()
        ],
    ), confirmed


async def preview(
    session: AsyncSession,
    principal: permissions.Principal,
    access: permissions.ProjectAccess,
    settings: SiteSettings,
) -> SitePreview:
    shown, _ = await _preview(session, principal, access, settings)
    return shown


async def _lock_project(
    session: AsyncSession,
    principal: permissions.Principal,
    project_id: uuid.UUID,
) -> permissions.ProjectAccess:
    await session.execute(select(Project.id).where(Project.id == project_id).with_for_update())
    return await permissions.require_project_access(session, principal, project_id, Role.EDITOR)


async def _keep_html_revisions(
    session: AsyncSession,
    principal: permissions.Principal,
    site: PublicSite | None,
    project_id: uuid.UUID,
    level_rank: int,
    versions: dict[str, int],
    nodes: dict[str, str],
) -> dict[str, dict]:
    former = site.confirmed if site and site.published_at else {}
    saved = {
        key: revision
        for key, revision in former.get("html", {}).items()
        if versions.get(key) == revision["version"] and nodes.get(key) == former["nodes"][key]
    }
    pending = [(uuid.UUID(key), versions[key]) for key in versions.keys() - saved.keys()]
    if not pending:
        return saved
    # Keep each newly confirmed source in page history. Matching the reviewed
    # version prevents a concurrent edit from replacing the source being confirmed.
    source = (
        visible_pages(principal, project_id=project_id)
        .with_only_columns(
            Page.id,
            literal(PageRevisionKind.AUTO.value),
            Page.title,
            func.coalesce(Page.state, literal(b"")),
            Page.version,
            Page.level_rank,
            literal(principal.user_id),
            Page.content_author_id,
            func.clock_timestamp(),
        )
        .where(
            tuple_(Page.id, Page.version).in_(pending),
            Page.kind == PageKind.HTML,
            Page.level_rank <= level_rank,
            Page.audience_id.is_(None),
            Page.trashed_at.is_(None),
        )
    )
    rows = (
        await session.execute(
            insert(PageRevision)
            .from_select(
                [
                    "page_id",
                    "kind",
                    "title",
                    "state",
                    "page_version",
                    "level_rank",
                    "created_by_id",
                    "content_author_id",
                    "created_at",
                ],
                source,
            )
            .returning(PageRevision.page_id, PageRevision.id, PageRevision.page_version)
        )
    ).all()
    if len(rows) != len(pending):
        raise _preview_stale()
    saved.update(
        {str(row.page_id): {"id": str(row.id), "version": row.page_version} for row in rows}
    )
    return saved


async def publish(
    session: AsyncSession,
    principal: permissions.Principal,
    access: permissions.ProjectAccess,
    payload: SiteConfirmation,
) -> SiteState:
    # Workspace settings and project visibility changes hold these same row locks
    # until their site withdrawals commit.
    await session.get_one(
        Workspace, access.workspace_id, with_for_update={"read": True}, populate_existing=True
    )
    access = await _lock_project(session, principal, access.project_id)
    shown, confirmed = await _preview(session, principal, access, payload.settings)
    if not confirmed["nodes"]:
        raise ApiError(422, "site.empty", "Choose at least one eligible page or whiteboard")
    if not hmac.compare_digest(shown.preview, payload.preview):
        raise _preview_stale()
    site = await project_site(session, access.project_id)
    confirmed["html"] = await _keep_html_revisions(
        session,
        principal,
        site,
        access.project_id,
        payload.settings.level_rank,
        confirmed["html"],
        confirmed["nodes"],
    )
    if site is None:
        site = PublicSite(project_id=access.project_id)
        session.add(site)
    values = payload.settings.model_dump()
    values["excluded_ids"] = list(map(str, payload.settings.excluded_ids))
    for field, value in values.items():
        setattr(site, field, value)
    site.confirmed = {**confirmed, "revision": str(uuid.uuid4())}
    site.confirmed_by_id = principal.user_id
    site.published_at = datetime.now(UTC)
    with raise_on_unique(
        {"uq_public_sites_slug": _address_taken, "pk_site_slug_reservations": _address_taken}
    ):
        await session.flush()
    await events.emit(
        session,
        "site.publish",
        workspace_id=access.workspace_id,
        target_type="site",
        target_id=site.id,
    )
    await session.commit()
    return await state(session, access)


async def unpublish(
    session: AsyncSession,
    principal: permissions.Principal,
    access: permissions.ProjectAccess,
) -> SiteState:
    access = await _lock_project(session, principal, access.project_id)
    site = await project_site(session, access.project_id)
    if site is None or site.level_rank > access.clearance_rank:
        raise scope.not_found()
    if not _may_unpublish(site, access, await _may_publish(session, access)):
        permissions.ensure_role(access, Role.ADMIN)
    if site.published_at is not None:
        await _withdraw(session, site, access.workspace_id)
        await session.commit()
    return await state(session, access)


async def _withdraw(
    session: AsyncSession, site: PublicSite, workspace_id: uuid.UUID, *, reason: str | None = None
) -> None:
    site.published_at = None
    # A previously issued confirmation cannot put the site back online.
    site.confirmed = {"revision": str(uuid.uuid4())}
    site.confirmed_by_id = None
    await events.emit(
        session,
        "site.unpublish",
        workspace_id=workspace_id,
        target_type="site",
        target_id=site.id,
        metadata={"reason": reason} if reason else None,
    )


async def move_site(
    session: AsyncSession,
    site: PublicSite,
    workspace_id: uuid.UUID,
    target_id: uuid.UUID,
    container_id: uuid.UUID | None,
) -> None:
    """Transfer the current address and require review of the new publication scope."""
    if site.published_at is not None:
        await _withdraw(session, site, workspace_id, reason="project_merged")
    await session.execute(
        update(site_slug_reservations)
        .where(site_slug_reservations.c.slug == site.slug)
        .values(project_id=target_id)
    )
    site.project_id = target_id
    if site.root_id is None:
        site.root_id = container_id
    await session.flush()


async def _on_policy_change(session: AsyncSession, event: events.Event) -> None:
    if event.workspace_id is None:
        return
    sites = (
        select(PublicSite)
        .join(Project, Project.id == PublicSite.project_id)
        .where(Project.workspace_id == event.workspace_id, PublicSite.published_at.is_not(None))
        .order_by(PublicSite.id)
        .with_for_update(of=PublicSite)
    )
    if event.action == "project.change_visibility":
        if event.metadata.get("to") != ProjectVisibility.PRIVATE or event.target_id is None:
            return
        sites = sites.where(PublicSite.project_id == uuid.UUID(event.target_id))
        reason = "project_private"
    else:
        change = (event.metadata.get("changes") or {}).get("public_links")
        if change is None or change.get("to") != "off":
            return
        reason = "workspace_publishing_off"
        kept = kept_people(await session.get_one(Workspace, event.workspace_id), Action.PUBLISH)
        sites = sites.where(
            or_(PublicSite.confirmed_by_id.is_(None), PublicSite.confirmed_by_id.not_in(kept))
        )
    for site in await session.scalars(sites):
        await _withdraw(session, site, event.workspace_id, reason=reason)


events.subscribe(
    _on_policy_change, actions=["project.change_visibility", "workspace.change_settings"]
)
