"""The intersection of a site's confirmed tree and the live access scope."""

import uuid
from collections import defaultdict
from dataclasses import dataclass
from functools import cached_property
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.databases.access import Reader
from syna.errors import ApiError
from syna.pages import dependencies
from syna.pages.models import Page
from syna.sharing.content import publishing_access
from syna.sharing.router import PUBLIC_HEADERS
from syna.sites.models import PublicSite, site_content_revisions
from syna.sites.schemas import SiteNode, SiteSettings
from syna.whiteboards.models import Whiteboard
from syna.workspaces.models import Project, ProjectVisibility

MAX_NODES = 10_000


@dataclass(frozen=True, slots=True)
class Entry:
    node: SiteNode
    revision: str
    position: int
    html_version: int | None = None


@dataclass(slots=True)
class Tree:
    entries: dict[uuid.UUID, Entry]
    excluded: set[uuid.UUID]

    @property
    def included(self) -> dict[uuid.UUID, Entry]:
        return {key: value for key, value in self.entries.items() if key not in self.excluded}

    def revisions(self) -> dict[str, str]:
        return {str(key): entry.revision for key, entry in self.included.items()}


@dataclass
class OpenSite:
    site: PublicSite
    workspace_id: uuid.UUID
    entries: dict[uuid.UUID, Entry]

    @cached_property
    def nodes(self) -> dict[uuid.UUID, SiteNode]:
        return {key: entry.node for key, entry in self.entries.items()}

    @cached_property
    def confirmed_files(self) -> frozenset[str] | None:
        if self.site.published_at is None:
            return None
        return frozenset(self.site.confirmed["files"])


def not_found() -> ApiError:
    return ApiError(404, "site.not_found", "Site or page not found", headers=PUBLIC_HEADERS)


def settings_of(site: PublicSite) -> SiteSettings:
    return SiteSettings.model_validate(site, from_attributes=True)


async def tree(
    session: AsyncSession,
    project_id: uuid.UUID,
    settings: SiteSettings,
    *,
    principal: permissions.Principal | None = None,
    confirmed: dict[str, str] | None = None,
    confirmed_html: dict[str, Any] | None = None,
) -> Tree:
    reader = Reader(principal, project_id=project_id, level_rank=settings.level_rank)
    revision = site_content_revisions.c.revision
    pages = (
        select(
            Page.id,
            Page.parent_id,
            Page.title,
            Page.icon,
            Page.kind,
            revision,
            Page.position,
            Page.version,
        )
        .outerjoin(site_content_revisions, site_content_revisions.c.id == Page.id)
        .where(
            Page.project_id == project_id,
            Page.level_rank <= settings.level_rank,
            Page.audience_id.is_(None),
            Page.trashed_at.is_(None),
            Page.has_inserted_answer.is_(False),
            func.cardinality(Page.source_ids) == 0,
            ~dependencies.has_inputs(Page.id),
            reader.can_read(Page.project_id, Page.level_rank, Page.audience_id),
        )
    )
    boards = (
        select(
            Whiteboard.id,
            Whiteboard.parent_page_id.label("parent_id"),
            Whiteboard.title,
            Whiteboard.icon,
            revision,
            Whiteboard.position,
        )
        .outerjoin(site_content_revisions, site_content_revisions.c.id == Whiteboard.id)
        .where(
            Whiteboard.project_id == project_id,
            Whiteboard.level_rank <= settings.level_rank,
            Whiteboard.trashed_at.is_(None),
            ~dependencies.has_inputs(Whiteboard.id),
            reader.can_read(Whiteboard.project_id, Whiteboard.level_rank),
        )
    )
    if confirmed is not None:
        ids = [uuid.UUID(key) for key in confirmed]
        pages = pages.where(Page.id.in_(ids))
        boards = boards.where(Whiteboard.id.in_(ids))
    page_rows = (await session.execute(pages)).all()
    board_rows = (await session.execute(boards)).all()
    candidates: dict[uuid.UUID, Entry] = {}
    children: dict[uuid.UUID | None, list[Entry]] = defaultdict(list)

    def add(row: Any, kind: str, icon: str | None) -> None:
        key = str(row.id)
        revision = str(row.revision) if row.revision is not None else ""
        if confirmed is not None and confirmed.get(key) != revision:
            return
        if kind == "html" and confirmed_html is not None and key not in confirmed_html:
            return
        node = SiteNode(id=row.id, parent_id=row.parent_id, title=row.title, kind=kind, icon=icon)
        entry = Entry(node, revision, row.position, row.version if kind == "html" else None)
        candidates[row.id] = entry
        children[row.parent_id].append(entry)

    for row in page_rows:
        add(row, row.kind, row.icon)
    for row in board_rows:
        add(row, "whiteboard", row.icon)

    root = candidates.get(settings.root_id)
    if settings.root_id is not None and (
        root is None or root.node.kind not in ("doc", "database", "html")
    ):
        return Tree({}, set())
    picks = set(settings.excluded_ids)
    entries = {}
    excluded = set()
    pending = (
        [(root, False)]
        if root
        else [(entry, False) for entry in sorted(children[None], key=_order, reverse=True)]
    )
    while pending:
        entry, parent_excluded = pending.pop()
        key = entry.node.id
        if key in entries:
            continue
        is_excluded = parent_excluded or key in picks
        if root is entry:
            entry = Entry(
                entry.node.model_copy(update={"parent_id": None}),
                entry.revision,
                entry.position,
                entry.html_version,
            )
        entries[key] = entry
        if is_excluded:
            excluded.add(key)
        elif len(entries) - len(excluded) > MAX_NODES:
            raise ApiError(422, "site.too_large", "The site contains too many pages and rows")
        pending.extend(
            (child, is_excluded) for child in sorted(children[key], key=_order, reverse=True)
        )
    return Tree(entries, excluded)


def _order(entry: Entry) -> tuple[int, str]:
    return entry.position, str(entry.node.id)


async def open_site(session: AsyncSession, slug: str) -> OpenSite:
    row = (
        await session.execute(
            select(PublicSite, Project.workspace_id)
            .join(Project, Project.id == PublicSite.project_id)
            .where(
                PublicSite.slug == slug,
                PublicSite.published_at.is_not(None),
                Project.visibility == ProjectVisibility.WORKSPACE,
                permissions.active_project(Project.id),
            )
        )
    ).one_or_none()
    if row is None:
        raise not_found()
    site, workspace_id = row
    allowed = await session.scalar(
        select(
            publishing_access(workspace_id, site.project_id, site.confirmed_by_id, site.level_rank)
        )
    )
    if not allowed:
        raise not_found()
    shown = await tree(
        session,
        site.project_id,
        settings_of(site),
        confirmed=site.confirmed["nodes"],
        confirmed_html=site.confirmed.get("html", {}),
    )
    if site.root_id is not None and site.root_id not in shown.included:
        raise not_found()
    opened = OpenSite(site, workspace_id, shown.included)
    from syna.sites import databases  # It reads an open site: it imports this module.

    hidden = await databases.unseen(session, databases.site_scope(opened))
    if not hidden:
        return opened
    entries = {key: entry for key, entry in opened.entries.items() if key not in hidden}
    return OpenSite(site, workspace_id, entries)
