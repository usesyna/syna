"""Public links: publishing, judging at every view, suspending and revoking.

A public link is the widest audience there is, so it follows the rules of a
widening: it is created only after a preview of what becomes public and an
explicit confirmation, every change is audited, and it never shows more than
what was confirmed.

Who may publish (and manage the link: see its token, change it, revoke it):
public links allowed on the instance (``SYNA_PUBLIC_LINKS_ENABLED``) and by
the workspace setting ``public_links`` for the caller and their role in the project
(``permissions.ensure_may``), with a clearance that covers the page. Workspace
owners and admins, and who looks after security, can also list and revoke the links of
the workspace on pages they can open.

A link stores what was confirmed: the shared page, the sub-pages and the files
shown in the preview. What is served is decided at every view from the current
state, and is never more than that (see ``syna.sharing.content``): a page
created, moved or restored under the shared page, or a file added to one of its
pages, stays private until someone who may publish previews and confirms the
link again (``resume``). Edits to the content of confirmed pages are served at
once. On top of that, changes that would stop a page from being publishable are
recorded on the link in their own transaction, so that undoing them does not
publish again silently:

* the shared page raised above the confirmed level, trashed, or moved to
  another project: the link is suspended until someone resumes it with a new
  confirmation;
* a confirmed sub-page or file that stops qualifying, for any reason (moved out
  of the shared subtree in the same project or to another one, raised above the
  shared page, the shared page lowered below it, trashed, purged; a file no
  longer shown by a served page, raised, trashed or purged): its confirmation is
  withdrawn for good, with the sub-pages it carried. Coming back makes it a
  pending addition that needs a new confirmation;
* the workspace no longer letting whoever confirmed a link publish: the link is suspended,
  unless what is there was left going (``syna.workspaces.switches``).

The public endpoints withdraw too, as a safety net, any confirmed page or file
they find not qualifying at the time of a view or a download.

A link is also suspended, decided at every request, while the person who
confirmed it could not create it now: their access to the project as a request
of theirs would get it (``principal_of_user``: an active account and membership,
and the workspace's two-step requirement), their current role there against the
workspace's current rule and their clearance for the confirmed level (reason
``cannot_publish``). Being computed, it ends by itself once the person could
publish again (two-step verification turned back on, say), with the scope that
was confirmed. Someone else who may publish takes it over by confirming it
again. A link stops serving, without being suspended, when it expires and when
the instance forbids public links.
Confirmed scopes containing pages with inserted answers are unavailable.

For other domains: :func:`share_state` (is a page public, and through which
link) and :func:`has_public_link`, for the level-change preview of pages.
"""

import secrets
import uuid
from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from fastapi import status
from sqlalchemy import CTE, Select, exists, func, literal, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from sqlalchemy.sql.selectable import Exists

from syna import crypto, events, permissions
from syna.config import get_settings
from syna.errors import ApiError, raise_on_unique
from syna.files.models import MemoryFile
from syna.memory.models import MemoryItem
from syna.pages import dependencies, document
from syna.pages import service as pages
from syna.pages.models import Page, PageKind
from syna.pages.service import PageAccess
from syna.permissions import Action, Principal, ProjectAccess, Role
from syna.security import hash_token
from syna.sharing import content
from syna.sharing.content import Publication
from syna.sharing.models import PublicLink, PublicLinkStatus, SuspendReason
from syna.sharing.schemas import (
    ConfirmedScope,
    LinkStatus,
    PublicLinkInfo,
    PublicLinkPerson,
    PublicLinkPreview,
    WorkspacePublicLink,
)
from syna.workspaces import people as people_of
from syna.workspaces import settings as workspace_settings
from syna.workspaces.models import Project, Workspace

TOKEN_BYTES = 32


def _now() -> datetime:
    return datetime.now(UTC)


def _forbidden(code: str, detail: str) -> ApiError:
    return ApiError(status.HTTP_403_FORBIDDEN, code, detail)


def _conflict(code: str, detail: str) -> ApiError:
    return ApiError(status.HTTP_409_CONFLICT, code, detail)


def not_found() -> ApiError:
    return ApiError(status.HTTP_404_NOT_FOUND, "public_link.not_found", "No public link")


def url_of(token: str) -> str:
    return f"{get_settings().public_base_url.rstrip('/')}/share/{token}"


# --- Who may publish --------------------------------------------------------


async def may_publish(session: AsyncSession, access: ProjectAccess, *, kept: bool = False) -> bool:
    """Whether the server and the workspace let them publish something of the project."""
    return get_settings().public_links_enabled and await permissions.is_allowed(
        session, access, Action.PUBLISH, kept=kept
    )


async def _refusal(
    session: AsyncSession, found: PageAccess, workspace: Workspace, *, kept: bool = False
) -> ApiError | None:
    if found.page.audience_id is not None:
        return _forbidden("page.private", "Private pages cannot be published")
    if not get_settings().public_links_enabled:
        return _forbidden(
            "public_link.disabled_on_instance", "Public links are not allowed on this instance"
        )
    if not await may_publish(session, found.access, kept=kept):
        who = workspace_settings.get_settings(workspace).public_links
        if who == "off":
            return _forbidden(
                "public_link.disabled", "Public links are turned off in this workspace"
            )
        if who == "groups":
            return await permissions.not_allowed(session, workspace.id, Action.PUBLISH)
        role = Role.ADMIN if who == "admins" else Role.EDITOR
        return ApiError(
            status.HTTP_403_FORBIDDEN,
            "permission.role_required",
            f"Publishing a page requires the {role.value} role",
            params={"role": role.value},
        )
    if found.page.level_rank > found.access.clearance_rank:
        return _forbidden("permission.level_above_clearance", "The page is above your clearance")
    if found.page.trashed_at is not None:
        return _conflict("public_link.page_in_trash", "A page in the trash cannot be published")
    return None


async def ensure_can_publish(
    session: AsyncSession, found: PageAccess, *, kept: bool = False
) -> Workspace:
    """``kept``: to serve what they published before the workspace stopped letting them."""
    workspace = await session.get_one(Workspace, found.page.workspace_id)
    # An inserted answer carries its sources too: it is refused as an answer first.
    if found.page.has_inserted_answer:
        raise _answer_conflict()
    if await session.scalar(select(dependencies.has_inputs(found.page.id))):
        raise _forbidden(
            "public_link.source_audience",
            "This page contains content restricted to its source audience",
        )
    refusal = await _refusal(session, found, workspace, kept=kept)
    if refusal is not None:
        raise refusal
    return workspace


async def can_manage(session: AsyncSession, found: PageAccess) -> bool:
    workspace = await session.get_one(Workspace, found.page.workspace_id)
    return await _refusal(session, found, workspace) is None


async def _could_publish(session: AsyncSession, link: PublicLink | None) -> bool:
    """Whether who confirmed the link could create it now: their project access evaluated
    as a request of theirs would be now (account, membership, the workspace's two-step
    requirement), with the role the workspace requires today and a clearance covering
    its level.

    Run for unknown tokens too, so that every refusal costs about the same.
    """
    return bool(await session.scalar(select(content.publisher_eligible(link))))


@dataclass(frozen=True, slots=True)
class _PageState:
    project_id: uuid.UUID
    level_rank: int
    trashed_at: datetime | None
    has_inserted_answers: bool


def _confirmed_answers(link: PublicLink) -> Exists:
    confirmed = {link.page_id}
    if link.include_subpages:
        confirmed.update(link.confirmed_page_ids)
    page = aliased(Page)
    return exists().where(page.id.in_(confirmed), page.has_inserted_answer.is_(True))


async def _page_state(
    session: AsyncSession, link: PublicLink, *, active: bool = False
) -> _PageState | None:
    """The page of a link; with ``active``, only while its project and workspace are."""
    stmt = select(
        Page.project_id, Page.level_rank, Page.trashed_at, _confirmed_answers(link)
    ).where(Page.id == link.page_id)
    if active:
        stmt = stmt.where(permissions.active_project(Page.project_id))
    row = (await session.execute(stmt)).one_or_none()
    return _PageState(*row) if row is not None else None


def _status(
    link: PublicLink, page: _PageState, workspace: Workspace, could_publish: bool
) -> tuple[LinkStatus, SuspendReason | None]:
    if link.status is PublicLinkStatus.SUSPENDED:
        return "suspended", link.suspended_reason
    if link.expires_at is not None and link.expires_at <= _now():
        return "expired", None
    if (
        not get_settings().public_links_enabled
        or page.trashed_at is not None
        or page.has_inserted_answers
        or page.project_id != link.project_id
        or page.level_rank > link.level_rank
    ):
        return "unavailable", None
    if not could_publish:
        return "suspended", SuspendReason.CANNOT_PUBLISH
    return "active", None


async def link_status(
    session: AsyncSession, link: PublicLink
) -> tuple[LinkStatus, SuspendReason | None]:
    """The status of a link now, with the reason when it is suspended."""
    page = await _page_state(session, link)
    if page is None:
        return "unavailable", None
    workspace = await session.get_one(Workspace, link.workspace_id)
    could_publish = await _could_publish(session, link)
    return _status(link, page, workspace, could_publish)


# --- Reading links ----------------------------------------------------------


async def live_link(
    session: AsyncSession, page_id: uuid.UUID, *, lock: bool = False
) -> PublicLink | None:
    """The link of a page that is not revoked."""
    stmt = select(PublicLink).where(
        PublicLink.page_id == page_id, PublicLink.status != PublicLinkStatus.REVOKED
    )
    if lock:
        stmt = stmt.with_for_update()
    return await session.scalar(stmt.execution_options(populate_existing=True))


async def _people(session: AsyncSession, principal: Principal, *user_ids: uuid.UUID | None) -> dict:
    names = await people_of.names(session, principal, user_ids)
    return {user_id: PublicLinkPerson(id=user_id, name=name) for user_id, name in names.items()}


async def _pending(session: AsyncSession, link: PublicLink) -> tuple[int, int, bool]:
    """Sub-pages and files that qualify for the link now but were never confirmed, and
    whether it serves databases whose values were never confirmed."""
    ceiling = await session.scalar(select(Page.level_rank).where(Page.id == link.page_id))
    eligible = await _eligible(
        session,
        page_id=link.page_id,
        workspace_id=link.workspace_id,
        project_id=link.project_id,
        ceiling=ceiling or 0,
        include_subpages=link.include_subpages,
    )
    if eligible is None:
        return 0, 0, False
    served, _ = eligible
    confirmed = set(link.confirmed_page_ids)
    return (
        len(served.page_ids - confirmed),
        len(served.attachments - set(link.confirmed_attachment_ids)),
        not link.database_values
        and any(page.kind == PageKind.DATABASE and page.id in confirmed for page in served.pages),
    )


async def link_info(
    session: AsyncSession, principal: Principal, link: PublicLink, *, manager: bool
) -> PublicLinkInfo:
    people = await _people(session, principal, link.created_by_id, link.confirmed_by_id)
    token = None
    if manager and link.token_encrypted:
        try:
            token = crypto.decrypt(link.token_encrypted)
        except crypto.DecryptionError:
            token = None
    current, reason = await link_status(session, link)
    pending = await _pending(session, link) if manager and current == "active" else None
    return PublicLinkInfo(
        id=link.id,
        status=current,
        suspended_reason=reason,
        include_subpages=link.include_subpages,
        level_rank=link.level_rank,
        expires_at=link.expires_at,
        created_at=link.created_at,
        created_by=people.get(link.created_by_id),
        confirmed_at=link.confirmed_at,
        confirmed_by=people.get(link.confirmed_by_id),
        last_viewed_at=link.last_viewed_at,
        view_count=link.view_count,
        token=token,
        url=url_of(token) if token else None,
        pending_subpages=pending[0] if pending else None,
        pending_attachments=pending[1] if pending else None,
        pending_database_values=pending[2] if pending else None,
    )


@dataclass(frozen=True, slots=True)
class ShareState:
    # The link of the page itself, not revoked.
    link: PublicLink | None
    # Whether anyone with a link reads the page now, and through which page's link.
    published: bool
    via_page_id: uuid.UUID | None


async def _ancestors(session: AsyncSession, page_id: uuid.UUID) -> list[uuid.UUID]:
    """The page and its ancestors, nearest first."""
    chain = (
        select(Page.id, Page.parent_id, literal(0).label("depth"))
        .where(Page.id == page_id)
        .cte("chain", recursive=True)
    )
    parent = aliased(Page)
    chain = chain.union_all(
        select(parent.id, parent.parent_id, chain.c.depth + 1).join(
            chain, parent.id == chain.c.parent_id
        )
    )
    return list(await session.scalars(select(chain.c.id).order_by(chain.c.depth)))


async def share_state(session: AsyncSession, page_id: uuid.UUID) -> ShareState:
    """Whether a page is public now. Nothing here is checked against a caller."""
    own = await live_link(session, page_id)
    chain = await _ancestors(session, page_id)
    links = {
        link.page_id: link
        for link in await session.scalars(
            select(PublicLink).where(
                PublicLink.page_id.in_(chain), PublicLink.status == PublicLinkStatus.ACTIVE
            )
        )
    }
    for candidate in chain:
        link = links.get(candidate)
        if link is None or (candidate != page_id and not link.include_subpages):
            continue
        served = await _publication(session, link)
        if served is not None and page_id in served.page_ids:
            return ShareState(own, True, candidate)
    return ShareState(own, False, None)


async def lock_audience(session: AsyncSession, page_id: uuid.UUID, *, publishing: bool) -> None:
    """Serialize publication with answer inserts, including through an ancestor's link.

    Call under the project lock so the ancestor chain stays fixed. The lock is separate
    from the page row so a realtime room can flush pending edits before the insert.
    """
    if publishing:
        lock = func.pg_advisory_xact_lock
        page_ids = [page_id]
    else:
        lock = func.pg_advisory_xact_lock_shared
        page_ids = sorted(await _ancestors(session, page_id))
    for candidate in page_ids:
        await session.execute(select(lock(func.hashtextextended(f"page.audience:{candidate}", 0))))


async def has_public_link(session: AsyncSession, page_id: uuid.UUID) -> bool:
    """For the level-change preview of a page: it has a link of its own (even suspended)
    or is published through the link of an ancestor."""
    state = await share_state(session, page_id)
    return state.link is not None or state.published


# --- Serving ----------------------------------------------------------------


async def _publication(session: AsyncSession, link: PublicLink) -> Publication | None:
    """What the link serves now, or None when it serves nothing."""
    page = await _page_state(session, link, active=True)
    workspace = await session.get(Workspace, link.workspace_id)
    could_publish = await _could_publish(session, link)
    if page is None or workspace is None:
        return None
    if _status(link, page, workspace, could_publish)[0] != "active":
        return None
    return await content.publication(
        session,
        page_id=link.page_id,
        project_id=link.project_id,
        ceiling=page.level_rank,
        include_subpages=link.include_subpages,
        link=link,
        confirmed_pages=link.confirmed_page_ids,
        confirmed_attachments=link.confirmed_attachment_ids,
    )


@dataclass(slots=True)
class Opened:
    link: PublicLink
    publication: Publication
    workspace_name: str | None


async def open_link(session: AsyncSession, token: str) -> Opened | None:
    """The link of a token and what it serves now; None for any token that serves nothing.

    Unknown, expired, revoked and suspended tokens all end here with the same
    queries, so that they cannot be told apart.
    """
    link = await session.scalar(
        select(PublicLink)
        .where(PublicLink.token_hash == hash_token(token))
        .execution_options(populate_existing=True)
    )
    if link is None or link.status is PublicLinkStatus.REVOKED:
        await session.execute(select(Page.level_rank).where(Page.id == uuid.UUID(int=0)))
        await session.get(Workspace, uuid.UUID(int=0))
        await _could_publish(session, None)
        return None
    served = await _publication(session, link)
    if served is None:
        return None
    await _settle(session, link, pages=set(link.confirmed_page_ids) - served.page_ids)
    workspace = await session.get_one(Workspace, link.workspace_id)
    shown = workspace_settings.get_settings(workspace).public_links_show_workspace
    return Opened(link, served, workspace.name if shown else None)


async def record_view(session: AsyncSession, link_id: uuid.UUID) -> None:
    """Count a view. Nothing about the visitor is kept."""
    await session.execute(
        update(PublicLink)
        .where(PublicLink.id == link_id)
        .values(view_count=PublicLink.view_count + 1, last_viewed_at=_now())
        .execution_options(synchronize_session=False)
    )


async def render(
    session: AsyncSession,
    opened: Opened,
    page_ids: set[uuid.UUID],
    token: str,
    *,
    include_charts: bool = False,
) -> dict[uuid.UUID, Any]:
    return await content.render(
        session,
        opened.publication,
        page_ids,
        attachment_path=content.public_attachment_path(token),
        workspace_id=opened.link.workspace_id,
        project_id=opened.link.project_id,
        include_charts=include_charts,
    )


async def served_attachment(
    session: AsyncSession, opened: Opened, attachment_id: uuid.UUID
) -> bool:
    """Whether a page of the link shows this attachment and it may be downloaded."""
    publication, link = opened.publication, opened.link
    unseen = set(publication.unseen)
    await render(session, opened, publication.page_ids - unseen, "")
    shown = attachment_id in publication.attachments
    if unseen:
        # Confirmed, and served again once a view shows its row.
        await render(session, opened, unseen, "")
    await _settle(session, link, files=set(link.confirmed_attachment_ids) - publication.attachments)
    return shown


async def _settle(
    session: AsyncSession,
    link: PublicLink,
    *,
    pages: set[uuid.UUID] = frozenset(),
    files: set[uuid.UUID] = frozenset(),
) -> None:
    """The safety net of the public endpoints: what a view finds confirmed but not
    qualifying is withdrawn, as the changes that make it leave do (the caller commits)."""
    pages, files = pages - {link.page_id}, set(files)
    if not pages and not files:
        return
    await session.scalar(
        select(PublicLink)
        .where(PublicLink.id == link.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    await _withdraw(session, link, "not_served", page_ids=pages, attachment_ids=files)


# --- Preview, create, change, revoke ---------------------------------------


async def _eligible(
    session: AsyncSession,
    *,
    page_id: uuid.UUID,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    ceiling: int,
    include_subpages: bool,
) -> tuple[Publication, dict[uuid.UUID, Any]] | None:
    """Everything a link on the page could serve now, with its rendered pages."""
    served = await content.publication(
        session,
        page_id=page_id,
        project_id=project_id,
        ceiling=ceiling,
        include_subpages=include_subpages,
    )
    if served is None:
        return None
    rendered = await content.render(
        session,
        served,
        served.page_ids,
        attachment_path=content.public_attachment_path(""),
        workspace_id=workspace_id,
        project_id=project_id,
        include_charts=True,
    )
    return served, rendered


def _answer_conflict() -> ApiError:
    return _conflict(
        "public_link.answer_blocks",
        "Pages with a history of inserted answers cannot be published.",
    )


async def preview(
    session: AsyncSession,
    found: PageAccess,
    *,
    include_subpages: bool,
    link: PublicLink | None = None,
) -> PublicLinkPreview:
    """What confirming a link on the page would make public now, computed as the public
    endpoints do; with the page's ``link``, also what it does not serve yet."""
    workspace = await ensure_can_publish(session, found)
    page = found.page
    eligible = await _eligible(
        session,
        page_id=page.id,
        workspace_id=page.workspace_id,
        project_id=page.project_id,
        ceiling=page.level_rank,
        include_subpages=include_subpages,
    )
    if eligible is None:
        raise not_found()
    served, rendered = eligible
    if any(shared.has_inserted_answer for shared in served.pages):
        raise _answer_conflict()
    counts = dict.fromkeys(content.PLACEHOLDERS, 0)
    for body in rendered.values():
        for name, count in content.placeholders(body).items():
            counts[name] += count
    snapshots = [entry.snapshot for entry in served.pages if not entry.has_inserted_answer]
    return PublicLinkPreview(
        title=served.root.title,
        project_id=page.project_id,
        level_rank=page.level_rank,
        include_subpages=include_subpages,
        subpages=len(served.pages) - 1,
        attachments=len(served.attachments),
        citations=counts[content.CITATION_PLACEHOLDER],
        page_mentions=counts[content.MENTION_PLACEHOLDER],
        people=counts[content.PERSON_PLACEHOLDER],
        living_blocks=sum(map(content.living_blocks, snapshots)),
        embedded_whiteboards=sum(map(content.embedded_whiteboards, snapshots)),
        databases=sum(shared.kind == PageKind.DATABASE for shared in served.pages),
        embedded_databases=sum(map(content.embedded_databases, snapshots))
        - sum(
            node.get("type") == content.PUBLIC_CHART
            for body in rendered.values()
            for node in document.nodes(body)
        ),
        workspace_name_shown=workspace_settings.get_settings(workspace).public_links_show_workspace,
        page_ids=[shared.id for shared in served.pages],
        attachment_ids=sorted(served.attachments),
        new_subpages=len(served.page_ids - set(link.confirmed_page_ids)) if link else None,
        new_attachments=(
            len(served.attachments - set(link.confirmed_attachment_ids)) if link else None
        ),
    )


async def lock_page(session: AsyncSession, found: PageAccess) -> PageAccess:
    """Before confirming: wait for level, tree and trash changes in the page's project,
    and hold them off until the transaction ends, along with answer inserts."""
    project_id = found.page.project_id
    # Who may publish does not change meanwhile: what a change stops is all there.
    await session.execute(
        select(Workspace.id)
        .where(Workspace.id == found.page.workspace_id)
        .with_for_update(read=True)
    )
    await session.execute(
        select(Project.id).where(Project.id == project_id).with_for_update(read=True)
    )
    fresh = await pages.get_page(session, found.principal, found.page.id)
    if fresh.page.project_id != project_id:
        raise _conflict("preview_stale", "The page moved: check the new preview, then confirm it")
    await lock_audience(session, fresh.page.id, publishing=True)
    return fresh


def _confirmed_scope(
    shown: PublicLinkPreview, scope: ConfirmedScope
) -> tuple[list[uuid.UUID], list[uuid.UUID]]:
    """What a confirmation publishes: the preview the caller saw, if it is still what
    confirming publishes now (see :func:`lock_page`)."""
    fields = (scope.page_ids, scope.attachment_ids, scope.level_rank, scope.project_id)
    if any(value is None for value in fields):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "public_link.scope_required",
            "Send back the page_ids, attachment_ids, level_rank and project_id of the preview",
        )
    if (
        set(scope.page_ids or ()) != set(shown.page_ids)
        or set(scope.attachment_ids or ()) != set(shown.attachment_ids)
        or scope.level_rank != shown.level_rank
        or scope.project_id != shown.project_id
    ):
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "public_link.preview_stale",
            "The page changed since the preview: check the new preview, then confirm it",
            params={"preview": shown.model_dump(mode="json")},
        )
    return shown.page_ids, shown.attachment_ids


def _ensure_confirmed(confirm: bool) -> None:
    if not confirm:
        raise _conflict(
            "public_link.confirmation_required",
            "Publishing shows the page to anyone with the link: preview it, then confirm",
        )


def _ensure_future(expires_at: datetime | None) -> None:
    if expires_at is not None and expires_at <= _now():
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "public_link.expiry_in_past",
            "The expiry date must be in the future",
        )


async def _emit(session: AsyncSession, action: str, link: PublicLink, **metadata: Any) -> None:
    """Audit a change. Never the token, never a title."""
    await events.emit(
        session,
        f"public_link.{action}",
        workspace_id=link.workspace_id,
        target_type="public_link",
        target_id=link.id,
        metadata={"page_id": link.page_id, "project_id": link.project_id, **metadata},
    )


async def create_link(
    session: AsyncSession,
    found: PageAccess,
    *,
    include_subpages: bool,
    expires_at: datetime | None,
    confirm: bool,
    scope: ConfirmedScope,
) -> tuple[PublicLink, PublicLinkPreview]:
    """Publish the page after an explicit confirmation of the preview."""
    found = await lock_page(session, found)
    shown = await preview(session, found, include_subpages=include_subpages)
    _ensure_confirmed(confirm)
    confirmed_pages, confirmed_files = _confirmed_scope(shown, scope)
    _ensure_future(expires_at)
    if await live_link(session, found.page.id) is not None:
        raise _conflict("public_link.exists", "This page already has a public link")
    token = secrets.token_urlsafe(TOKEN_BYTES)
    page = found.page
    link = PublicLink(
        workspace_id=page.workspace_id,
        page_id=page.id,
        project_id=page.project_id,
        level_rank=page.level_rank,
        include_subpages=include_subpages,
        confirmed_page_ids=confirmed_pages,
        confirmed_attachment_ids=confirmed_files,
        database_values=scope.database_values,
        expires_at=expires_at,
        token_hash=hash_token(token),
        token_encrypted=crypto.encrypt(token),
        created_by_id=found.access.user_id,
        confirmed_by_id=found.access.user_id,
        confirmed_at=_now(),
    )
    session.add(link)
    exists_error = {
        "uq_public_links_page_id_live": lambda: _conflict(
            "public_link.exists", "This page already has a public link"
        )
    }
    with raise_on_unique(exists_error):
        await session.flush()
    await _emit(
        session,
        "create",
        link,
        level_rank=link.level_rank,
        include_subpages=include_subpages,
        expires_at=expires_at,
        subpages=len(confirmed_pages) - 1,
        attachments=len(confirmed_files),
    )
    return link, shown


async def update_link(
    session: AsyncSession,
    found: PageAccess,
    link: PublicLink,
    changes: dict[str, Any],
    *,
    resume: bool,
    confirm: bool,
    scope: ConfirmedScope,
) -> None:
    """Change a link. Anything that shows more, resuming included, needs ``confirm``.

    Resuming and turning sub-pages on confirm again what is published: exactly the
    preview the caller saw (``scope``). ``found`` must come from :func:`lock_page`,
    taken before the link was locked.
    """
    await ensure_can_publish(session, found)
    reconfirm = resume or bool(changes.get("include_subpages") and not link.include_subpages)
    widening = reconfirm
    if "expires_at" in changes:
        new = changes["expires_at"]
        _ensure_future(new)
        if link.expires_at is not None and (new is None or new > link.expires_at):
            widening = True
    if widening:
        _ensure_confirmed(confirm)
    counts: dict[str, Any] = {}
    if reconfirm:
        shown = await preview(
            session,
            found,
            include_subpages=changes.get("include_subpages", link.include_subpages),
            link=link,
        )
        pages, files = _confirmed_scope(shown, scope)
        link.confirmed_page_ids = pages
        link.confirmed_attachment_ids = files
        link.database_values = scope.database_values
        counts = {"subpages": len(pages) - 1, "attachments": len(files)}
    elif widening and await session.scalar(select(_confirmed_answers(link))):
        raise _answer_conflict()
    before = {"include_subpages": link.include_subpages, "expires_at": link.expires_at}
    for name, value in changes.items():
        setattr(link, name, value)
    if resume:
        page = found.page
        link.status = PublicLinkStatus.ACTIVE
        link.suspended_reason = None
        link.project_id = page.project_id
        link.level_rank = page.level_rank
        link.confirmed_by_id = found.access.user_id
        link.confirmed_at = _now()
    await session.flush()
    changed = {
        name: {"from": before[name], "to": value}
        for name, value in changes.items()
        if before[name] != value
    }
    if resume:
        await _emit(session, "resume", link, level_rank=link.level_rank, changes=changed, **counts)
    elif changed:
        await _emit(session, "update", link, changes=changed, **counts)


async def revoke(session: AsyncSession, link: PublicLink) -> None:
    """End a link for good; the page can be published again with a new one."""
    link.status = PublicLinkStatus.REVOKED
    link.revoked_at = _now()
    link.token_encrypted = None
    await session.flush()
    await _emit(session, "revoke", link)


def manageable_links(principal: Principal, workspace_id: uuid.UUID) -> Select:
    """``SELECT PublicLink, title``: the links of the workspace that are not revoked, on
    pages the caller can open. A link of a page above the caller's clearance or outside
    their projects is not listed, counted or revocable from the workspace listing."""
    scope = permissions.access_scope_cte(principal, workspace_id=workspace_id)
    return (
        select(PublicLink, Page.title)
        .join(Page, Page.id == PublicLink.page_id)
        .join(
            scope,
            permissions.content_visible(
                principal, scope, Page.project_id, Page.level_rank, audience_id=Page.audience_id
            ),
        )
        .where(
            PublicLink.workspace_id == workspace_id,
            PublicLink.status != PublicLinkStatus.REVOKED,
        )
    )


async def workspace_links(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID
) -> list[WorkspacePublicLink]:
    """The links of :func:`manageable_links`, newest first, for the workspace admins."""
    rows = (
        await session.execute(
            manageable_links(principal, workspace_id).order_by(
                PublicLink.created_at.desc(), PublicLink.id
            )
        )
    ).all()
    links = [row.PublicLink for row in rows]
    readable = {row.PublicLink.page_id: row.title for row in rows}
    people = await _people(
        session,
        principal,
        *(user for link in links for user in (link.created_by_id, link.confirmed_by_id)),
    )
    statuses = {link.id: await link_status(session, link) for link in links}
    return [
        WorkspacePublicLink(
            id=link.id,
            page_id=link.page_id,
            page_title=readable.get(link.page_id),
            project_id=link.project_id,
            status=statuses[link.id][0],
            suspended_reason=statuses[link.id][1],
            include_subpages=link.include_subpages,
            level_rank=link.level_rank,
            expires_at=link.expires_at,
            created_at=link.created_at,
            created_by=people.get(link.created_by_id),
            confirmed_by=people.get(link.confirmed_by_id),
            last_viewed_at=link.last_viewed_at,
            view_count=link.view_count,
        )
        for link in links
    ]


# --- Safety rails -----------------------------------------------------------


async def _suspend(session: AsyncSession, link: PublicLink, reason: SuspendReason) -> None:
    link.status = PublicLinkStatus.SUSPENDED
    link.suspended_reason = reason
    await session.flush()
    await _emit(session, "suspend", link, reason=reason)


async def _withdraw(
    session: AsyncSession,
    link: PublicLink,
    reason: str,
    page_ids: Collection[uuid.UUID] = (),
    attachment_ids: Collection[uuid.UUID] = (),
) -> None:
    """Take pages and files out of what the link confirmed, for good."""
    pages_out = sorted(set(page_ids) & set(link.confirmed_page_ids) - {link.page_id})
    files_out = sorted(set(attachment_ids) & set(link.confirmed_attachment_ids))
    if not pages_out and not files_out:
        return
    link.confirmed_page_ids = [i for i in link.confirmed_page_ids if i not in pages_out]
    link.confirmed_attachment_ids = [i for i in link.confirmed_attachment_ids if i not in files_out]
    await session.flush()
    metadata: dict[str, Any] = {"reason": reason}
    if pages_out:
        metadata["withdrawn_page_ids"] = pages_out
    if files_out:
        metadata["withdrawn_attachment_ids"] = files_out
    await _emit(session, "update", link, **metadata)


async def _qualifying(
    session: AsyncSession, link: PublicLink
) -> tuple[set[uuid.UUID], set[uuid.UUID]] | None:
    """The confirmed pages and files that still qualify for the link, whatever its status;
    None when its shared page does not (the link is suspended or serves nothing, and only
    a new confirmation, which replaces the scope, brings it back)."""
    root_level = await session.scalar(select(Page.level_rank).where(Page.id == link.page_id))
    if root_level is None:
        return None
    ceiling = min(root_level, link.level_rank)
    served = await content.publication(
        session,
        page_id=link.page_id,
        project_id=link.project_id,
        ceiling=ceiling,
        include_subpages=link.include_subpages,
        confirmed_pages=link.confirmed_page_ids,
    )
    if served is None:
        return None
    files: set[uuid.UUID] = set()
    if link.confirmed_attachment_ids:
        shown = {i for page in served.pages for i in content.attachment_ids(page.snapshot)}
        shown |= content.cover_images(served.pages, served.page_ids)
        files = await content.qualifying_attachments(
            session,
            shown & set(link.confirmed_attachment_ids),
            workspace_id=link.workspace_id,
            project_id=link.project_id,
            ceiling=ceiling,
        )
    return served.page_ids, files


async def _prune(session: AsyncSession, link: PublicLink, reason: str) -> None:
    """Withdraw what the link confirmed and no longer qualifies."""
    qualifying = await _qualifying(session, link)
    if qualifying is None:
        return
    pages_now, files_now = qualifying
    await _withdraw(
        session,
        link,
        reason,
        page_ids=set(link.confirmed_page_ids) - pages_now,
        attachment_ids=set(link.confirmed_attachment_ids) - files_now,
    )


def _subtree(root_id: uuid.UUID) -> CTE:
    tree = select(Page.id).where(Page.id == root_id).cte("link_subtree", recursive=True)
    return tree.union_all(select(Page.id).join(tree, Page.parent_id == tree.c.id))


async def _active_links(
    session: AsyncSession, workspace_id: uuid.UUID | None, *, include_trash: bool = False
) -> list[PublicLink]:
    links = select(PublicLink).where(
        PublicLink.workspace_id == workspace_id, PublicLink.status == PublicLinkStatus.ACTIVE
    )
    if not include_trash:
        links = links.where(permissions.active_project(PublicLink.project_id))
    return list(await session.scalars(links.with_for_update()))


_REASONS = {
    "page.change_level": "level_changed",
    "page.change_privacy": "privacy_changed",
    "page.trash": "trashed",
    "page.move": "moved",
    "page.purge": "purged",
    "page.change_content": "not_shown",
}


async def _on_page_change(session: AsyncSession, event: events.Event) -> None:
    if event.target_type != "page":
        return
    await session.flush()
    links = await _active_links(session, event.workspace_id)
    if not links:
        return
    if event.action == "page.move":
        moved = event.metadata
        if moved["from"]["project_id"] != moved["to"]["project_id"]:
            tree = _subtree(uuid.UUID(str(event.target_id)))
            moved_ids = set(await session.scalars(select(tree.c.id)))
            for link in links:
                if link.page_id in moved_ids:
                    await _suspend(session, link, SuspendReason.MOVED)
    elif event.action == "page.change_privacy" and event.metadata["private"]:
        affected = set(event.payload["page_ids"])
        for link in links:
            if link.page_id in affected:
                await revoke(session, link)
    elif event.action in ("page.trash", "page.change_level"):
        page_ids = {uuid.UUID(str(page_id)) for page_id in event.payload.get("page_ids") or []}
        levels = dict(
            (
                await session.execute(
                    select(Page.id, Page.level_rank).where(
                        Page.id.in_({link.page_id for link in links} & page_ids)
                    )
                )
            ).all()
        )
        for link in links:
            if link.page_id not in page_ids:
                continue
            if event.action == "page.trash":
                await _suspend(session, link, SuspendReason.TRASHED)
            elif levels.get(link.page_id, 0) > link.level_rank:
                await _suspend(session, link, SuspendReason.LEVEL_RAISED)
    for link in links:
        if link.status is PublicLinkStatus.ACTIVE:
            await _prune(session, link, _REASONS[event.action])


async def _on_content_change(session: AsyncSession, event: events.Event) -> None:
    """A confirmed page saved: the files it no longer shows leave the link."""
    if event.target_type != "page" or event.target_id is None:
        return
    page_id = uuid.UUID(str(event.target_id))
    links = await session.scalars(
        select(PublicLink)
        .where(
            PublicLink.workspace_id == event.workspace_id,
            PublicLink.status == PublicLinkStatus.ACTIVE,
            PublicLink.confirmed_page_ids.contains([page_id]),
            func.cardinality(PublicLink.confirmed_attachment_ids) > 0,
        )
        .with_for_update()
    )
    for link in list(links):
        await _prune(session, link, _REASONS[event.action])


async def _on_file_change(session: AsyncSession, event: events.Event) -> None:
    """A confirmed file raised, trashed or purged, directly or with its memory item."""
    if event.target_id is None:
        return
    target = uuid.UUID(str(event.target_id))
    if event.target_type == "memory_item":
        # Read from the item: the attachment may follow it only after this handler.
        row = (
            await session.execute(
                select(MemoryFile.attachment_id, MemoryItem.level_rank, MemoryItem.trashed_at)
                .join(MemoryItem, MemoryItem.id == MemoryFile.item_id)
                .where(MemoryFile.item_id == target)
            )
        ).one_or_none()
        if row is None or row.attachment_id is None:
            return
        attachment_id, level_rank = row.attachment_id, row.level_rank
        gone = row.trashed_at is not None or event.action == "memory_item.purge"
    elif event.target_type == "attachment":
        await session.flush()
        attachment_id, level_rank, gone = target, None, True
    else:
        return
    links = await session.scalars(
        select(PublicLink)
        .where(
            PublicLink.workspace_id == event.workspace_id,
            PublicLink.status == PublicLinkStatus.ACTIVE,
            PublicLink.confirmed_attachment_ids.contains([attachment_id]),
        )
        .with_for_update()
    )
    for link in list(links):
        root_level = await session.scalar(select(Page.level_rank).where(Page.id == link.page_id))
        ceiling = min(root_level or 0, link.level_rank)
        if gone or (level_rank is not None and level_rank > ceiling):
            await _withdraw(session, link, "file_changed", attachment_ids={attachment_id})
        await _prune(session, link, "file_changed")


async def _on_settings_change(session: AsyncSession, event: events.Event) -> None:
    stopped = event.payload["stopped"].get("link")
    if not stopped:
        return
    for link in await _active_links(session, event.workspace_id, include_trash=True):
        if link.id in stopped:
            await _suspend(session, link, SuspendReason.SETTING_OFF)


events.subscribe(
    _on_page_change,
    actions=["page.change_privacy", "page.change_level", "page.trash", "page.move", "page.purge"],
)
events.subscribe(_on_content_change, actions=["page.change_content"])
events.subscribe(
    _on_file_change,
    actions=[
        "memory_item.raise_level",
        "memory_item.trash",
        "memory_item.purge",
        "attachment.trash",
        "attachment.purge",
    ],
)
events.subscribe(_on_settings_change, actions=["workspace.change_settings"])
