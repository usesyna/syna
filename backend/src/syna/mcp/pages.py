"""The page organising and history tools of the MCP server.

Each tool does what the pages API lets the same token do, through ``syna.pages.service``
and its checks: reading needs a page the token can open, everything else a read-write
token with the editor role, or admin for purge. Nothing about who can read a page is
offered: no level change, no sharing, and a move that lets more people read the
page or its sub-pages is refused with the API's ``page.widening_confirmation_required``
(only a person at a browser confirms it). Restoring a revision stays with the people of
the workspace.
"""

import io
import uuid
from datetime import UTC
from typing import Any

from fastapi import UploadFile
from pydantic import Field
from sqlalchemy import select
from starlette.datastructures import Headers

from syna import permissions
from syna.db import after_outer_commit
from syna.mcp import content, files
from syna.mcp.tools import (
    PAGE_IDS,
    Arguments,
    Call,
    Id,
    Names,
    Outcome,
    PageIcon,
    ToolError,
    _audit_write,
    _lines,
    _page_line,
    _readable_summary,
    _render,
    agent_revision,
    tool,
)
from syna.pages import document, duplicate, locking, service, visits
from syna.pages import references as page_references
from syna.pages.markdown import mark_inserted_answer
from syna.pages.models import DOCUMENT_KINDS, Page
from syna.pages.realtime import rooms
from syna.pages.schemas import CoverToken, PageRevisionOut
from syna.permissions import Role
from syna.storage import service as storage
from syna.storage.backend import BlobNotFound, get_storage
from syna.whiteboards import cards
from syna.whiteboards.models import Whiteboard

type Json = dict[str, Any]


async def _fresh(call: Call, page_id: uuid.UUID) -> Page:
    """The page as it is now, after a change made in this transaction."""
    return (await service.get_page(call.session, call.principal, page_id)).page


async def _names(call: Call, page: Page) -> Names:
    return await Names.load(call.session, [page.workspace_id], [page.project_id])


def _others(page_ids: list[uuid.UUID], page_id: uuid.UUID) -> list[str]:
    """The sub-pages a change took along, named in its audit entry: it is listed only to
    who can read every one of them."""
    return [str(other) for other in page_ids if other != page_id]


def _recheck_after_commit(call: Call, page_ids: list[uuid.UUID]) -> None:
    """People who have a page open are checked again once the change is committed."""
    if page_ids:
        after_outer_commit(
            call.session, f"pages-recheck:{page_ids[0]}", lambda: rooms.recheck(page_ids)
        )


# --- Icon ----------------------------------------------------------------------


class SetPageIcon(Arguments):
    id: Id
    icon: PageIcon | None = Field(
        default=None, description="A standard emoji such as 📄. Omit it to remove the icon."
    )


@tool(
    "set_page_icon",
    SetPageIcon,
    target="page",
    writes=True,
    description=(
        "Set the icon of a page you can edit to a standard emoji, or remove it (omit icon). "
        "Pages can also get an icon when created (create_page)."
    ),
)
async def set_page_icon(call: Call, args: SetPageIcon) -> Outcome:
    found = await service.get_page(
        call.session, call.principal, args.id, Role.EDITOR, in_trash=False
    )
    await service.update_page(call.session, found, {"icon": args.icon}, agent=agent_revision(call))
    await _audit_write(
        call, workspace_id=found.page.workspace_id, target_type="page", target_id=args.id
    )
    page = await _fresh(call, args.id)
    names = await _names(call, page)
    return Outcome(
        {"page": await _readable_summary(call, page, names)},
        f"{'Set the icon of' if args.icon else 'Removed the icon of'} the page: "
        f"{_page_line(page, names)}",
    )


# --- Lock ----------------------------------------------------------------------


class LockPage(Arguments):
    id: Id
    locked: bool = Field(default=True, description="False unlocks the page.")


@tool(
    "lock_page",
    LockPage,
    target="page",
    writes=True,
    description=(
        "Lock a finished document or HTML page you can edit, or unlock it (locked=false). While "
        "it is locked nobody changes its title, look or content: writes are refused with "
        "page.locked. Comments, moving and the trash still work. A person locked it on "
        "purpose: unlock it only when asked to, never to get a write through."
    ),
)
async def lock_page(call: Call, args: LockPage) -> Outcome:
    found = await service.get_page(
        call.session, call.principal, args.id, Role.EDITOR, in_trash=False
    )
    await locking.set_locked(call.session, found, args.locked)
    await _audit_write(
        call, workspace_id=found.page.workspace_id, target_type="page", target_id=args.id
    )
    page = await _fresh(call, args.id)
    names = await _names(call, page)
    return Outcome(
        {"page": await _readable_summary(call, page, names), "locked": args.locked},
        f"{'Locked' if args.locked else 'Unlocked'} the page: {_page_line(page, names)}",
    )


# --- Visits --------------------------------------------------------------------


class ListPageVisits(Arguments):
    id: Id


@tool(
    "list_page_visits",
    ListPageVisits,
    target="page",
    description=(
        "Who opened a page you can edit, how many times and when last, with user ids of "
        "list_members. Agents and public links are not counted."
    ),
)
async def list_page_visits(call: Call, args: ListPageVisits) -> Outcome:
    found = await service.get_page(
        call.session, call.principal, args.id, Role.EDITOR, in_trash=False
    )
    seen = await visits.summary(call.session, found.page.id)
    return Outcome(
        seen.model_dump(),
        "\n".join(
            [
                f"{seen.people} people, {seen.visits} visits:",
                *(
                    f"- user {item.user_id}: {item.visits} visits, "
                    f"last {item.last_at.astimezone(UTC):%Y-%m-%d %H:%M} UTC"
                    for item in seen.visitors
                ),
            ]
        ),
    )


# --- Cover ---------------------------------------------------------------------


class SetPageCover(Arguments):
    id: Id
    token: CoverToken | None = Field(default=None, description="A built-in cover colour.")
    offset: int | None = Field(
        default=None, ge=0, le=100, description="Image position from top (0) to bottom (100)."
    )
    attachment_id: Id | None = Field(
        default=None,
        description=(
            "An image already uploaded to the page's project (upload_file, create_upload_link) "
            "and not more confidential than the page: the cover gets its own copy of it."
        ),
    )
    image_url: str | None = Field(
        default=None, min_length=1, description="A public HTTP or HTTPS URL of an image."
    )


async def _attachment_image(call: Call, page: Page, attachment_id: uuid.UUID) -> UploadFile:
    """An image of the project the page is in, read with the token's access, to copy as the
    cover: the copy takes the page's project and level, so the image may not come from
    another project nor be more confidential than the page. The page is locked for its
    content and the attachment row for update until the cover is stored, so neither moves
    nor changes level between these checks and the copy."""
    attachment, _ = await storage.get_visible(
        call.session, call.principal, attachment_id, lock=True
    )
    if attachment.project_id != page.project_id:
        raise ToolError(
            "page.cover_other_project",
            "The image is a file of another project: upload it to the page's project first.",
        )
    assert attachment.level_rank is not None
    if attachment.level_rank > service.project_attachment_level(page, None):
        raise ToolError(
            "page.cover_above_level",
            "The image is more confidential than the page: its readers could not see it.",
        )
    try:
        chunks = await get_storage().open(attachment.storage_key)
        data = b"".join([chunk async for chunk in chunks])
    except BlobNotFound:
        raise ToolError("attachment.not_found", "Attachment not found") from None
    return UploadFile(
        io.BytesIO(data),
        size=len(data),
        filename=attachment.file_name,
        headers=Headers({"content-type": attachment.content_type}),
    )


@tool(
    "set_page_cover",
    SetPageCover,
    target="page",
    writes=True,
    description=(
        "Set the cover of a doc page or a database row: a built-in colour (token), an image "
        "(attachment_id of an image in the page's project, or a public image_url Syna "
        "downloads), or move its existing image cover (offset). Give at most one of them; "
        "omit all to remove the cover. Images are PNG, JPEG, GIF or WebP; an attachment "
        "from another project (page.cover_other_project) or more confidential than the page "
        "(page.cover_above_level) is refused."
    ),
)
async def set_page_cover(call: Call, args: SetPageCover) -> Outcome:
    given = [
        name
        for name in ("token", "offset", "attachment_id", "image_url")
        if getattr(args, name) is not None
    ]
    if len(given) > 1:
        raise ToolError("request.invalid", "Give one of token, offset, attachment_id or image_url")
    found = await service.get_page(
        call.session, call.principal, args.id, Role.EDITOR, in_trash=False
    )
    if args.attachment_id is not None or args.image_url is not None:
        if args.attachment_id is not None:
            found = await service.lock_for_content(call.session, found)
            upload = await _attachment_image(call, found.page, args.attachment_id)
        else:
            assert args.image_url is not None
            upload = await files._download(args.image_url, storage.upload_limit_bytes())
        try:
            await service.set_cover_image(
                call.session,
                found,
                upload,
                file_name=upload.filename,
                content_type=upload.content_type,
                agent=agent_revision(call),
            )
        finally:
            await upload.close()
    else:
        cover = args.model_dump(include={"token", "offset"}, exclude_none=True) or None
        await service.update_page(call.session, found, {"cover": cover}, agent=agent_revision(call))
    await _audit_write(
        call, workspace_id=found.page.workspace_id, target_type="page", target_id=args.id
    )
    page = await _fresh(call, args.id)
    names = await _names(call, page)
    if args.token is not None:
        action = f"Set the cover to {args.token}"
    elif args.offset is not None:
        action = f"Moved the image cover to {args.offset}%"
    elif args.attachment_id is not None or args.image_url is not None:
        action = "Set an image as the cover"
    else:
        action = "Removed the cover"
    return Outcome(
        {"page": await _readable_summary(call, page, names)}, f"{action}: {_page_line(page, names)}"
    )


# --- Moving --------------------------------------------------------------------


class MovePage(Arguments):
    id: Id
    parent_id: Id | None = Field(
        default=None,
        description=(
            "The page to put it under, in the target project. Omit it for the top level: to "
            "reorder a sub-page among its siblings, give its current parent again."
        ),
    )
    project_id: Id | None = Field(
        default=None, description="Another project of the same workspace. Omit to stay."
    )
    before_id: Id | None = Field(
        default=None,
        description=(
            "The sibling (a page, or a whiteboard under the parent) to place it before. Omit to "
            "place it last."
        ),
    )


@tool(
    "move_page",
    MovePage,
    target="page",
    writes=True,
    description=(
        "Move a page with its sub-pages under another page or to the top level, in its project "
        "or another one of the workspace where you can write, or reorder it among its siblings "
        "(before_id). Under a more confidential page it takes the page's level. A move to "
        "another project that lets more people read the page or its sub-pages is refused with "
        "page.widening_confirmation_required: only a person can confirm it, in Syna. The files "
        "the pages show go with them to another project, unless other pages or content there "
        "use them: those stay, listed in files_staying. A row stays in its database."
    ),
)
async def move_page(call: Call, args: MovePage) -> Outcome:
    found = await service.get_page(
        call.session, call.principal, args.id, Role.EDITOR, in_trash=False
    )
    origin = (found.page.project_id, found.page.parent_id)
    affected, change, site_offline = await service.move_page(
        call.session,
        call.principal,
        found,
        project_id=args.project_id,
        parent_id=args.parent_id,
        before_id=args.before_id,
    )
    _recheck_after_commit(call, affected)
    await _audit_write(
        call,
        workspace_id=found.page.workspace_id,
        target_type="page",
        target_id=args.id,
        from_project_id=origin[0],
        from_parent_page_id=origin[1],
        page_ids=_others(affected, args.id),
    )
    page = await _fresh(call, args.id)
    names = await Names.load(call.session, [page.workspace_id], [page.project_id, origin[0]])
    staying = change.files_staying if change is not None else []
    text = f"Moved the page: {_page_line(page, names)}"
    if staying:
        listed = ", ".join(file.name or "(a private file)" for file in staying)
        text += (
            f"\n{len(staying)} file(s) stay in {names.projects.get(origin[0], 'the project')} "
            f"because other pages or content there use them: {listed}"
        )
    if site_offline:
        text += (
            f"\nThe published site {site_offline!r} lost its start page: it is offline "
            "until a person publishes it again in Syna."
        )
    return Outcome(
        {
            "page": await _readable_summary(call, page, names),
            "files_staying": [file.model_dump(mode="json") for file in staying],
        },
        text,
    )


# --- Duplicating ---------------------------------------------------------------


class DuplicatePage(Arguments):
    id: Id
    include_subpages: bool = Field(
        default=False,
        description=(
            "Copy the doc pages and databases under the page too, with the rows of a database."
        ),
    )


@tool(
    "duplicate_page",
    DuplicatePage,
    target="page",
    writes=True,
    replay={"page": PAGE_IDS},
    description=(
        "Copy a doc page or a database you can edit, next to the original (same parent, "
        "project and level), titled 'Copy of ...', with its content, icon, width and cover; "
        "comments, living blocks and history are not copied. With include_subpages the doc "
        "pages and databases under it are copied too (at most 200 pages, rows included; "
        "refused when you cannot open all of them). A database with a relation or rollup to "
        "another one, and whiteboards, are not copied: they are listed in 'skipped'."
    ),
)
async def duplicate_page(call: Call, args: DuplicatePage) -> Outcome:
    found = await service.get_page(
        call.session, call.principal, args.id, Role.EDITOR, in_trash=False
    )
    done = await duplicate.duplicate_page(
        call.session, call.principal, found, include_subpages=args.include_subpages
    )
    await _audit_write(
        call,
        workspace_id=found.page.workspace_id,
        target_type="page",
        target_id=done.page.id,
        source_id=args.id,
        include_subpages=args.include_subpages,
        pages=done.pages,
        rows=done.rows,
        skipped=len(done.skipped),
    )
    page = await _fresh(call, done.page.id)
    names = await _names(call, page)
    skipped = [
        {
            "id": item.id,
            "kind": item.kind,
            "reason": item.reason,
            "uri": content.page_uri(item.id) if item.kind == "database" else None,
        }
        for item in done.skipped
    ]
    left_out = f", {len(skipped)} left out" if skipped else ""
    lines = [f"- {item['kind']} {item['uri'] or item['id']}: {item['reason']}" for item in skipped]
    return Outcome(
        {
            "page": await _readable_summary(call, page, names),
            "copied_pages": done.pages,
            "copied_rows": done.rows,
            "skipped": skipped,
        },
        "\n".join(
            [
                f"Copied the page: {_page_line(page, names)} "
                f"({done.pages} pages, {done.rows} rows{left_out})",
                *(["Left out (not copied):", *lines] if lines else []),
            ]
        ),
    )


# --- Trash ---------------------------------------------------------------------


class PageRef(Arguments):
    id: Id


@tool(
    "trash_page",
    PageRef,
    target="page",
    writes=True,
    description=(
        "Move a page you can edit, with its sub-pages and the whiteboards under it, to the "
        "trash of its project, where they stay for 30 days before they are deleted for good; "
        "restore_page takes them back. A page whose sub-pages you cannot all open stays where "
        "it is."
    ),
)
async def trash_page(call: Call, args: PageRef) -> Outcome:
    found = await service.get_page(
        call.session, call.principal, args.id, Role.EDITOR, in_trash=False
    )
    trashed = await service.trash_page(call.session, found)
    _recheck_after_commit(call, trashed)
    await _audit_write(
        call,
        workspace_id=found.page.workspace_id,
        target_type="page",
        target_id=args.id,
        page_ids=_others(trashed, args.id),
    )
    page = await _fresh(call, args.id)
    names = await _names(call, page)
    return Outcome(
        {
            "page": await _readable_summary(call, page, names),
            "in_trash": True,
            "trashed_pages": len(trashed),
        },
        f"Moved to the trash with {len(trashed) - 1} sub-pages: {_page_line(page, names)}",
    )


@tool(
    "purge_page",
    PageRef,
    target="page",
    writes=True,
    description=(
        "Permanently delete a trashed page and its trashed subtree. Requires a project admin. "
        "This cannot be undone."
    ),
)
async def purge_page(call: Call, args: PageRef) -> Outcome:
    found = await service.get_page(call.session, call.principal, args.id, Role.ADMIN, in_trash=True)
    purged = await service.purge_page(call.session, found, trashed_only=True)
    await _audit_write(
        call,
        workspace_id=found.page.workspace_id,
        target_type="page",
        target_id=args.id,
        page_ids=_others(purged, args.id),
    )
    return Outcome(
        {"id": args.id, "purged_pages": len(purged)}, f"Permanently deleted {len(purged)} page(s)."
    )


@tool(
    "restore_page",
    PageRef,
    target="page",
    writes=True,
    description=(
        "Take a page out of the trash (list_trash lists them) together with the sub-pages "
        "trashed with it. When the page it was under is still in the trash, it comes back at "
        "the top level of its project; a row comes back only with its database."
    ),
)
async def restore_page(call: Call, args: PageRef) -> Outcome:
    found = await service.get_page(
        call.session, call.principal, args.id, Role.EDITOR, in_trash=True
    )
    restored = await service.restore_page(call.session, found)
    await _audit_write(
        call,
        workspace_id=found.page.workspace_id,
        target_type="page",
        target_id=args.id,
        page_ids=_others(restored, args.id),
    )
    page = await _fresh(call, args.id)
    names = await _names(call, page)
    return Outcome(
        {"page": await _readable_summary(call, page, names), "restored_pages": len(restored)},
        f"Restored with {len(restored) - 1} sub-pages: {_page_line(page, names)}",
    )


class ListTrash(Arguments):
    project_id: Id
    offset: int = Field(
        default=0, ge=0, le=100_000, description="next_offset of the previous call."
    )
    limit: int = Field(default=100, ge=1, le=200)


@tool(
    "list_trash",
    ListTrash,
    target="project",
    description=(
        "List the pages in the trash of a project where you can write, newest first: one entry "
        "per page trashed with its sub-pages, with when it is deleted for good. restore_page "
        "takes one back. Whiteboards in the trash are listed by list_whiteboards."
    ),
)
async def list_trash(call: Call, args: ListTrash) -> Outcome:
    access = await permissions.require_project_access(
        call.session, call.principal, args.project_id, Role.EDITOR
    )
    trashed = await service.list_trash(call.session, call.principal, access.project_id)
    window = trashed[args.offset : args.offset + args.limit]
    more = len(trashed) > args.offset + args.limit
    names = await Names.load(call.session, [access.workspace_id], [access.project_id])
    out = [
        {
            "id": item.id,
            "uri": content.page_uri(item.id),
            "kind": item.kind,
            "title": item.title,
            "icon": item.icon,
            "level": names.level(access.workspace_id, item.level_rank),
            "trashed_at": item.trashed_at,
            "purge_at": item.purge_at,
            "untrusted": True,
        }
        for item in window
    ]
    lines = [
        f"- {item.title or '(untitled)'} [{item.kind}, trashed {item.trashed_at:%Y-%m-%d}, "
        f"deleted for good {item.purge_at:%Y-%m-%d}] {content.page_uri(item.id)}"
        for item in window
    ]
    next_offset = args.offset + args.limit if more else None
    if next_offset is not None:
        lines.append(f"(More: call again with offset={next_offset}.)")
    return Outcome(
        {"pages": out, "project_id": access.project_id, "next_offset": next_offset},
        _lines("Pages in the trash:", lines, "The trash holds no page that you can open."),
    )


# --- Backlinks -----------------------------------------------------------------


@tool(
    "get_backlinks",
    PageRef,
    target="page",
    description=(
        "What points at a page you can open: the pages that link to it and the whiteboards that "
        "show it as a card, among the ones you can open, most recently changed first. What you "
        "cannot open is left out without a trace, with no count. For what a page itself cites "
        "and links to, read it with get_page."
    ),
)
async def get_backlinks(call: Call, args: PageRef) -> Outcome:
    found = await service.get_page(call.session, call.principal, args.id, in_trash=False)
    linking = await page_references.backlinks_of(call.session, call.principal, found.page)
    boards = await cards.boards_showing(call.session, call.principal, found.page)
    entries: list[tuple[Page | Whiteboard, str, str]] = [
        *((p, p.kind, content.page_uri(p.id)) for p in linking),
        *((b, "whiteboard", content.whiteboard_uri(b.id)) for b in boards),
    ]
    entries.sort(key=lambda entry: entry[0].updated_at, reverse=True)
    names = await Names.load(
        call.session,
        {found.page.workspace_id},
        {entry.project_id for entry, _, _ in entries},
    )
    out = [
        {
            "id": entry.id,
            "uri": uri,
            "kind": kind,
            "title": entry.title,
            "icon": getattr(entry, "icon", None),
            "project": {"id": entry.project_id, "name": names.projects.get(entry.project_id)},
            "level": names.level(entry.workspace_id, entry.level_rank),
            "updated_at": entry.updated_at,
            "untrusted": True,
        }
        for entry, kind, uri in entries
    ]
    lines = [
        f"- {entry.title or '(untitled)'} [{kind}, "
        f"{names.level_name(entry.workspace_id, entry.level_rank)}] {uri}"
        for entry, kind, uri in entries
    ]
    return Outcome(
        {"page_id": found.page.id, "backlinks": out},
        _lines(
            f"Pointing at {content.page_uri(found.page.id)}:",
            lines,
            "Nothing that you can open points at this page.",
        ),
    )


# --- History -------------------------------------------------------------------


def _revision_summary(revision: PageRevisionOut) -> Json:
    return {
        "id": revision.id,
        "kind": revision.kind,
        "label": revision.label,
        "title": revision.title,
        "created_at": revision.created_at,
        "created_by": {"id": revision.created_by_id, "name": revision.created_by_name},
        "restored_from_id": revision.restored_from_id,
        "untrusted": True,
    }


def _revision_line(revision: PageRevisionOut) -> str:
    who = revision.created_by_name or "unknown"
    label = f", {revision.label!r}" if revision.label else ""
    return f"{revision.created_at:%Y-%m-%d %H:%M} [{revision.kind}, {who}{label}] {revision.id}"


class ListPageRevisions(Arguments):
    id: Id
    offset: int = Field(
        default=0, ge=0, le=100_000, description="next_offset of the previous call."
    )
    limit: int = Field(default=50, ge=1, le=200)


@tool(
    "list_page_revisions",
    ListPageRevisions,
    target="page",
    description=(
        "List the past states of a page you can open, newest first: when each was kept, by "
        "whom (an agent's revisions say so in their label), what kind (automatic, manual, "
        "restore) and the title the page had. A revision kept while the page was more "
        "confidential than your clearance is left out. Read one with get_page_revision."
    ),
)
async def list_page_revisions(call: Call, args: ListPageRevisions) -> Outcome:
    found = await service.get_page(call.session, call.principal, args.id, in_trash=False)
    revisions = await service.list_revisions(call.session, call.principal, found.page.id)
    window = revisions[args.offset : args.offset + args.limit]
    next_offset = args.offset + args.limit if len(revisions) > args.offset + args.limit else None
    lines = [f"- {_revision_line(revision)}" for revision in window]
    if next_offset is not None:
        lines.append(f"(More: call again with offset={next_offset}.)")
    return Outcome(
        {
            "page_id": found.page.id,
            "revisions": [_revision_summary(revision) for revision in window],
            "next_offset": next_offset,
        },
        _lines("Revisions, newest first:", lines, "This page has no revision you can read."),
    )


class GetPageRevision(Arguments):
    id: Id
    revision_id: Id


@tool(
    "get_page_revision",
    GetPageRevision,
    target="page",
    description=(
        "Read a past state of a page as Markdown, as get_page reads the current one (citations "
        "and links to pages you cannot read show 'restricted'; generated blocks of living "
        "pages are blank until refreshed). Restoring a revision is done by a person in Syna: "
        "to bring old content back, write it with update_page."
    ),
)
async def get_page_revision(call: Call, args: GetPageRevision) -> Outcome:
    found = await service.get_page(call.session, call.principal, args.id, in_trash=False)
    page = found.page
    revision, created_by_name, restored_from_shown = await service.get_revision(
        call.session, call.principal, page.id, args.revision_id
    )
    summary = service.revision_out(revision, created_by_name, restored_from_shown)
    names = await _names(call, page)
    markdown, citations, mentions = "", [], []
    if page.kind in DOCUMENT_KINDS:
        # Living blocks wait for a refresh: their sources may have changed since.
        doc = document.load(revision.state)
        document.blank_living_blocks(doc)
        _, snapshot = document.derive(doc)
        rendered = await _render(call, page, snapshot, names)
        markdown = rendered.markdown.strip()
        if await call.session.scalar(select(Page.has_inserted_answer).where(Page.id == page.id)):
            markdown = mark_inserted_answer(markdown)
        citations, mentions = rendered.citations, rendered.mentions
    heading = f"# {summary.title or '(untitled)'}"
    where = f"[revision of {content.page_uri(page.id)}: {_revision_line(summary)}]"
    return Outcome(
        {
            "revision": _revision_summary(summary),
            "page_id": page.id,
            "markdown": markdown,
            "citations": citations,
            "mentions": mentions,
        },
        "\n".join([heading, where, "", markdown or "(empty)"]),
    )
