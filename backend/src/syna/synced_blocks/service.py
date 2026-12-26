"""Reading and changing synced blocks, always through the access of their original page."""

import uuid
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import Select, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, limits, permissions
from syna.config import get_settings
from syna.errors import ApiError
from syna.files.library import _credential_holds
from syna.pages import dependencies, document, locking, reading, verification
from syna.pages import service as pages
from syna.pages.models import (
    DOCUMENT_KINDS,
    ContentDependency,
    Page,
    PageReference,
    ReferenceTarget,
)
from syna.pages.realtime import DocumentTooLarge, PageGone, document_guards, rooms
from syna.permissions import Principal
from syna.ratelimit import RateLimiter
from syna.sharing.service import has_public_link, lock_audience
from syna.sites.models import PublicSite
from syna.synced_blocks.models import (
    MAX_LINE,
    MAX_LINES,
    MAX_TITLE,
    SyncedBlock,
    SyncedBlockRevision,
)
from syna.whiteboards.models import Whiteboard
from syna.workspaces.models import Role

# The most synced blocks a search returns, and the most revisions a block lists.
MAX_CHOICES = 50
MAX_REVISIONS = 50

# Blocks made, changed, restored and unsynced by one person: each one is a revision kept, or
# a change of a page.
changes = RateLimiter(limit=limits.SYNCED_BLOCK_CHANGES_PER_MINUTE, window=60.0)


def _admit_change(principal: Principal) -> None:
    wait = changes.hit(str(principal.user_id))
    if wait is not None:
        raise ApiError(
            429,
            "synced_block.rate_limited",
            "Too many changes of synced blocks in a short time: try again in a moment",
            params={"retry_after": wait},
            headers={"Retry-After": str(wait)},
        )


async def _audit(
    session: AsyncSession, action: str, page: Page, block_id: uuid.UUID, **metadata: Any
) -> None:
    """Who changed which block, on the page it happened to: the audit log lists it only to
    who can read that page, and never holds the text."""
    await events.emit(
        session,
        action,
        workspace_id=page.workspace_id,
        target_type="page",
        target_id=page.id,
        metadata={"project_id": page.project_id, "synced_block_id": block_id, **metadata},
    )


def _not_found() -> ApiError:
    # The same answer for a block that does not exist, one whose original the caller
    # cannot read, one whose original is in the trash and a disabled feature.
    return ApiError(404, "synced_block.not_found", "Synced block not found")


def require_enabled() -> None:
    if not get_settings().synced_blocks_enabled:
        raise _not_found()


@dataclass(frozen=True, slots=True)
class Found:
    block: SyncedBlock
    source: pages.PageAccess
    # An editor locked the original: its content stays as it is, this block included.
    locked: bool

    @property
    def can_edit(self) -> bool:
        return not self.locked and self.source.access.role.at_least(Role.EDITOR)


def _too_long() -> ApiError:
    return ApiError(
        422,
        "synced_block.too_long",
        "A synced block holds a title of at most {max_title} characters and at most "
        "{max_lines} lines of {max_line} characters.",
        params={"max_title": MAX_TITLE, "max_lines": MAX_LINES, "max_line": MAX_LINE},
    )


def clean_lines(lines: list[str]) -> list[str]:
    """One line per entry, without blank lines; refused when too many or too long."""
    kept = [part.strip() for line in lines for part in line.replace("\r", "\n").split("\n")]
    kept = [line for line in kept if line]
    if len(kept) > MAX_LINES or any(len(line) > MAX_LINE for line in kept):
        raise _too_long()
    return kept


def _reads(seen: tuple[str, list[str]], text: tuple[str, list[str]]) -> bool:
    """Whether the caller saw ``text``: one it could not have made (too long) is not it."""
    try:
        return seen == (text[0].strip(), clean_lines(text[1]))
    except ApiError:
        return False


async def find(
    session: AsyncSession, principal: Principal, block_id: uuid.UUID, *, lock: bool = False
) -> Found:
    """The synced block, when the caller can read its original page and it is not trashed.

    The block and the access to its original are read by one statement, from one snapshot:
    never content read before a change paired with access granted after it."""
    require_enabled()
    statement = (
        pages.visible_pages(principal)
        .select_from(Page)
        .add_columns(SyncedBlock, Page.locked_at.is_not(None).label("locked"))
        .join(SyncedBlock, SyncedBlock.source_page_id == Page.id)
        .where(SyncedBlock.id == block_id, Page.trashed_at.is_(None))
        .execution_options(populate_existing=True)
    )
    if lock:
        statement = statement.with_for_update(of=SyncedBlock)
    row = (await session.execute(statement)).one_or_none()
    if row is None:
        raise _not_found()
    page: Page = row.Page
    access = permissions.ProjectAccess(
        principal.user_id, page.workspace_id, page.project_id, row.role, row.clearance_rank
    )
    source = pages.PageAccess(page, access, row.has_children, principal)
    return Found(row.SyncedBlock, source, row.locked)


async def keep_placements(session: AsyncSession, page_id: uuid.UUID, doc: Any) -> bool:
    """While the instance keeps synced blocks off, a page shows none it did not show when
    it was last stored: a block duplicated or pointed at another synced block in the editor
    becomes an empty line, so turning them on later shows nothing placed meanwhile. A guard
    of the room before every store (``realtime.document_guards``)."""
    if get_settings().synced_blocks_enabled:
        return False
    if not document.shows_synced_blocks(doc):
        return False
    stored = await session.scalar(select(Page.content_json).where(Page.id == page_id))
    return document.blank_synced_blocks(doc, document.synced_placements(stored))


document_guards.append(keep_placements)


def _editable(found: Found) -> None:
    permissions.ensure_role(found.source.access, Role.EDITOR)


def _version_conflict(block: SyncedBlock) -> ApiError:
    return ApiError(
        409,
        "synced_block.version_conflict",
        "The synced block changed. Read it again before writing.",
        params={"current_version": block.version},
    )


def _moved() -> ApiError:
    return ApiError(
        409, "synced_block.source_moved", "The original page was moved in the meantime: try again"
    )


async def _lock_source(session: AsyncSession, principal: Principal, source: Page) -> None:
    """Hold the locks a move, a trash or a level change of the original and a change of the
    caller's grants take, until the transaction ends: the caller's grants first, then the
    original's project, as every content write does (``pages.lock_for_content``)."""
    await permissions.lock_membership(session, principal, source.workspace_id)
    if not await permissions.lock_active_tenancy(session, source.workspace_id, source.project_id):
        raise _not_found()


async def _for_change(session: AsyncSession, principal: Principal, block_id: uuid.UUID) -> Found:
    """The block to change, checked again once its original is locked (:func:`_lock_source`),
    the block row last: nothing that would take the original from the caller runs between
    the check and the commit of the change, a sign-out or a revoked token included."""
    found = await find(session, principal, block_id)
    _editable(found)
    _admit_change(principal)
    if not await _credential_holds(session, principal):
        raise ApiError(401, "auth.required", "Not authenticated")
    # Read before the wait: the page read again after it is the same object, refreshed.
    project_id = found.source.page.project_id
    page_id = found.source.page.id
    await _lock_source(session, principal, found.source.page)
    # As any edit of the original (``realtime.rooms.write``): not while an editor locked it
    # or part of it is out of reach. The row is held, so a lock comes before or after.
    await reading.lock_sources(session, page_id)
    await session.execute(select(Page.id).where(Page.id == page_id).with_for_update(key_share=True))
    fresh = await find(session, principal, block_id, lock=True)
    _editable(fresh)
    if fresh.source.page.project_id != project_id:
        raise _moved()
    await reading.require_writable(session, page_id)
    await locking.require_unlocked(session, page_id)
    return fresh


async def _record(
    session: AsyncSession, block: SyncedBlock, source: Page, author_id: uuid.UUID
) -> None:
    session.add(
        SyncedBlockRevision(
            block_id=block.id,
            version=block.version,
            level_rank=source.level_rank,
            title=block.title,
            lines=list(block.lines),
            author_id=author_id,
        )
    )


def _document(found: pages.PageAccess) -> None:
    if found.page.kind not in DOCUMENT_KINDS:
        raise ApiError(
            409,
            "synced_block.not_a_document",
            "Synced blocks are made on document pages and database rows",
        )


async def _derived(
    session: AsyncSession, page_id: uuid.UUID, doc: Any, replace_ids: list[str]
) -> bool:
    """Whether some of the blocks, or of those nested in them, are text that comes from other
    content: unsynced from another page (:func:`detach`), or written by the assistant or an
    agent from what it read. A withdrawal of that content takes them out of this page, which
    it could no longer do once they became a synced block, read wherever it is shown. A
    record does not say which of the two it is, so the answer names both."""
    taken = document.nested_block_ids(doc, replace_ids)
    if not taken:
        return False
    found = await session.scalar(
        select(ContentDependency.id)
        .where(
            ContentDependency.target_id == page_id,
            ContentDependency.target_kind == "page_blocks",
            ContentDependency.element_ids.overlap(sorted(taken)),
        )
        .limit(1)
    )
    return found is not None


async def create(
    session: AsyncSession,
    principal: Principal,
    page_id: uuid.UUID,
    *,
    title: str,
    lines: list[str],
    anchor_id: str | None = None,
    replace_ids: list[str] | None = None,
) -> tuple[Found, str]:
    """A synced block whose original is the page, which the caller must be able to edit,
    shown in the page in the same change; returns it with the block of the page showing it.

    Made either from ``title`` and ``lines``, shown where the slash menu was opened in the
    block ``anchor_id`` (:func:`document.place_block`), or from blocks of the page side by
    side (``replace_ids``), whose text it takes and whose place it takes
    (:func:`document.take_synced_text`): then ``title`` and ``lines`` are that text as the
    caller saw it, and nothing is made when the page holds other text there (an edit of
    theirs not received yet, or someone else's). Both are written through the page's room
    and checked right before, under the locks held until the change commits: when the page
    cannot take it, nothing is made, and nothing is left without a page showing it.
    """
    require_enabled()
    source = await pages.get_page(session, principal, page_id, Role.EDITOR, in_trash=False)
    _document(source)
    _admit_change(principal)
    block_id = uuid.uuid4()
    container = document.synced_container(block_id)

    async def write(locked: AsyncSession, draft: Any) -> None:
        if not await _credential_holds(locked, principal):
            raise ApiError(401, "auth.required", "Not authenticated")
        await _lock_source(locked, principal, source.page)
        fresh = await pages.get_page(locked, principal, page_id, Role.EDITOR, in_trash=False)
        if fresh.page.project_id != source.page.project_id:
            raise _moved()
        _document(fresh)
        made_title, made_lines = title, lines
        if replace_ids and await _derived(locked, fresh.page.id, draft, replace_ids):
            raise ApiError(
                409,
                "synced_block.derived_text",
                "Text that comes from other content, unsynced from another page or written "
                "from it by the assistant or an agent, cannot become a synced block",
            )
        try:
            if replace_ids:
                taken, before = document.take_synced_text(
                    draft, replace_ids, container, max_title=MAX_TITLE
                )
                # A caller reading the blocks as before a paragraph leading into a list was
                # a title gets what it saw.
                seen = (title.strip(), clean_lines(lines))
                made_title, made_lines = taken
                if not _reads(seen, taken) and _reads(seen, before):
                    made_title, made_lines = before
            else:
                document.place_block(draft, container, anchor_id)
        except document.AnchorError as exc:
            raise ApiError(
                409, "synced_block.blocks_missing", "The page no longer holds those blocks"
            ) from exc
        except document.NotText as exc:
            raise ApiError(
                422, "synced_block.not_text", "Only blocks of text can become a synced block"
            ) from exc
        if len(made_title.strip()) > MAX_TITLE:
            raise _too_long()
        if replace_ids and (made_title.strip(), clean_lines(made_lines)) != (
            title.strip(),
            clean_lines(lines),
        ):
            raise ApiError(
                409,
                "synced_block.blocks_changed",
                "The page holds other text in those blocks than the one given",
            )
        block = SyncedBlock(
            id=block_id,
            workspace_id=fresh.page.workspace_id,
            source_page_id=fresh.page.id,
            title=made_title.strip(),
            lines=clean_lines(made_lines),
            version=1,
            created_by_id=principal.user_id,
            updated_by_id=principal.user_id,
        )
        locked.add(block)
        await locked.flush()
        await _record(locked, block, fresh.page, principal.user_id)
        await _audit(locked, "synced_block.create", fresh.page, block_id)

    try:
        await rooms.write(
            page_id,
            None,
            editor_id=source.access.user_id,
            agent_revision=session.info.get(pages.AgentRevision),
            draft_change=write,
        )
    except DocumentTooLarge as exc:
        raise ApiError(413, "page.too_large", f"The page would be too large: {exc}") from exc
    except PageGone as exc:
        raise ApiError(404, "page.not_found", "Page not found") from exc
    return await find(session, principal, block_id), container["attrs"]["id"]


async def update(
    session: AsyncSession,
    principal: Principal,
    block_id: uuid.UUID,
    *,
    title: str,
    lines: list[str],
    base_version: int,
) -> Found:
    """Change the content everywhere it is shown; the caller must be able to edit the original."""
    found = await _for_change(session, principal, block_id)
    return await _write(
        session, principal, found, title, lines, base_version, action="synced_block.update"
    )


async def _write(
    session: AsyncSession,
    principal: Principal,
    found: Found,
    title: str,
    lines: list[str],
    base_version: int,
    *,
    action: str,
) -> Found:
    """Write the content over the version the caller read, or 409 when it changed since."""
    block = found.block
    if base_version != block.version:
        raise _version_conflict(block)
    title, lines = title.strip(), clean_lines(lines)
    if title == block.title and lines == block.lines:
        return found
    block.title = title
    block.lines = lines
    block.version += 1
    block.updated_by_id = principal.user_id
    block.updated_at = func.now()
    await session.flush()
    await session.refresh(block)
    await _record(session, block, found.source.page, principal.user_id)
    await _audit(session, action, found.source.page, block.id)
    # The block is content of the original: a page verified as it was no longer is.
    await verification.reset_after_edit(session, found.source.page.id, (principal.user_id,))
    return found


async def restore(
    session: AsyncSession,
    principal: Principal,
    block_id: uuid.UUID,
    revision_id: uuid.UUID,
    *,
    base_version: int,
) -> Found:
    """Write the content of an earlier revision as a new change over ``base_version``, the
    version the caller saw: 409 when the block changed since."""
    found = await _for_change(session, principal, block_id)
    revision = await session.scalar(
        _readable_revisions(principal, found).where(SyncedBlockRevision.id == revision_id)
    )
    if revision is None:
        raise ApiError(404, "synced_block.revision_not_found", "Revision not found")
    if revision.level_rank > found.source.page.level_rank:
        raise ApiError(
            409,
            "synced_block.revision_level",
            "Raise the confidentiality of the original page to restore this version.",
        )
    return await _write(
        session,
        principal,
        found,
        revision.title,
        list(revision.lines),
        base_version,
        action="synced_block.restore",
    )


def _readable_revisions(principal: Principal, found: Found) -> Select[tuple[SyncedBlockRevision]]:
    """The revisions of the block the caller may read: on top of the access to the original
    as it is now, each at the level it was written at. One written while the original was
    more confidential stays out of reach, without a trace, for who cannot read that level."""
    project_id = found.source.page.project_id
    scope = permissions.access_scope_cte(principal, project_id=project_id)
    return (
        select(SyncedBlockRevision)
        .join(
            scope,
            permissions.content_visible(
                principal, scope, literal(project_id), SyncedBlockRevision.level_rank
            ),
        )
        .where(SyncedBlockRevision.block_id == found.block.id)
    )


async def revisions(
    session: AsyncSession, principal: Principal, block_id: uuid.UUID
) -> tuple[int, list[SyncedBlockRevision]]:
    """The version of the block now, and the latest changes the caller may read, newest
    first: the newest of them is not the version now when it was written at a level the
    caller does not read."""
    found = await find(session, principal, block_id)
    rows = await session.scalars(
        _readable_revisions(principal, found)
        .order_by(SyncedBlockRevision.version.desc())
        .limit(MAX_REVISIONS)
    )
    return found.block.version, list(rows)


async def shown_in(
    session: AsyncSession, principal: Principal, block_id: uuid.UUID
) -> list[tuple[uuid.UUID, str]]:
    """The pages that show the block and that the caller can open, not in the trash.

    From the references of the pages, as of their last debounced pass.
    """
    hosts = select(PageReference.page_id).where(
        PageReference.target_type == ReferenceTarget.SYNCED_BLOCK,
        PageReference.target_id == block_id,
    )
    rows = await session.execute(
        pages.visible_pages(principal)
        .with_only_columns(Page.id, Page.title)
        .where(Page.id.in_(hosts), Page.trashed_at.is_(None))
        .order_by(Page.title, Page.id)
        .limit(MAX_CHOICES)
    )
    return [(row.id, row.title) for row in rows]


@dataclass(frozen=True, slots=True)
class Choice:
    block: SyncedBlock
    page_id: uuid.UUID
    page_title: str
    level_rank: int


async def choices(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID, query: str
) -> list[Choice]:
    """The synced blocks of a workspace the caller can read, matching the title of the block
    or of its original page, most recently changed first."""
    require_enabled()
    readable = (
        pages.visible_pages(principal)
        .with_only_columns(Page.id, Page.title, Page.level_rank)
        .where(Page.workspace_id == workspace_id, Page.trashed_at.is_(None))
        .subquery()
    )
    statement = (
        select(SyncedBlock, readable.c.id, readable.c.title, readable.c.level_rank)
        .join(readable, readable.c.id == SyncedBlock.source_page_id)
        .where(SyncedBlock.workspace_id == workspace_id)
        .order_by(SyncedBlock.updated_at.desc(), SyncedBlock.id)
        .limit(MAX_CHOICES)
    )
    words = query.strip()
    if words:
        statement = statement.where(
            or_(
                SyncedBlock.title.icontains(words, autoescape=True),
                readable.c.title.icontains(words, autoescape=True),
            )
        )
    rows = await session.execute(statement)
    return [Choice(row.SyncedBlock, row.id, row.title, row.level_rank) for row in rows]


type DetachRefusal = Literal["audience", "public", "original"]


async def published_outside(session: AsyncSession, page: Page) -> bool:
    """Whether people outside the workspace read the page: through a link of its own (even
    suspended) or of an ancestor that serves it, or the published site of its project."""
    return await has_public_link(session, page.id) or await on_site(session, page)


async def on_site(session: AsyncSession, page: Page | Whiteboard) -> bool:
    """Whether the published site of its project serves it now, as it opens for its public
    (``syna.sites.scope.open_site``)."""
    from syna.sites.scope import open_site

    slug = await session.scalar(
        select(PublicSite.slug).where(
            PublicSite.project_id == page.project_id, PublicSite.published_at.is_not(None)
        )
    )
    if slug is None:
        return False
    try:
        site = await open_site(session, slug)
    except ApiError:
        return False
    return page.id in site.entries


async def _refusal(
    session: AsyncSession, principal: Principal, source: Page, host: Page
) -> DetachRefusal | None:
    """Why the content of ``source`` may not become ordinary text of ``host``, or None.

    The original keeps the block itself: there it never becomes text, which would then
    stand there without the original as its source. Ordinary text is read by whoever
    reads the page, the public of a link or a site included: never where it is published.
    It stays in the original's project, whose access decides who reads it (a token limited
    to another project never reaches it), and follows the rule every copied or derived
    text follows (``syna.ask.provenance.check_target``), which looks at where the pages
    are, never at who happens to be a member today: a level at or above the original's
    and no original restricted to a private audience.
    """
    from syna.ask.provenance import Place, Provenance, check_target

    if host.id == source.id:
        return "original"
    if await published_outside(session, host):
        return "public"
    if host.project_id != source.project_id:
        return "audience"
    provenance = Provenance()
    provenance.add(source)
    refused = await check_target(
        session, principal, provenance, Place(host.workspace_id, host.project_id, host.level_rank)
    )
    return None if refused is None else "audience"


async def detach_refusal(
    session: AsyncSession, principal: Principal, block_id: uuid.UUID, page_id: uuid.UUID
) -> DetachRefusal | None:
    """Why the content of the block may not become ordinary text of the page, or None
    (:func:`_refusal`). The caller must read the block and be able to edit the page."""
    found = await find(session, principal, block_id)
    host = await pages.get_page(session, principal, page_id, Role.EDITOR, in_trash=False)
    return await _refusal(session, principal, found.source.page, host.page)


async def detach(
    session: AsyncSession,
    principal: Principal,
    block_id: uuid.UUID,
    *,
    page_id: uuid.UUID,
    container_id: str,
    base_version: int,
) -> int:
    """Make the content of the block ordinary text of a page that shows it, in place of the
    block ``container_id`` of the page, as one change of the page; returns its version.

    Written through the page's room, so people who have it open receive it as an ordinary
    edit, and checked right before the change, under the locks it holds until it commits:
    the caller's credential and grants, their right to edit the page and to read the block,
    the block still at ``base_version`` (the content they saw) and still shown there, and
    the rule of :func:`_refusal`, publication of the page included. The page then keeps the
    original as the source of the blocks written (``syna.pages.dependencies``): it is judged
    as a copy of it when moved, lowered or published, and when the original is trashed or
    made more confidential, those blocks leave the page and its revisions, and only them.
    """
    found = await find(session, principal, block_id)
    host = await pages.get_page(session, principal, page_id, Role.EDITOR, in_trash=False)
    _admit_change(principal)

    async def write(locked: AsyncSession, draft: Any) -> None:
        if not await _credential_holds(locked, principal):
            raise ApiError(401, "auth.required", "Not authenticated")
        await _lock_source(locked, principal, found.source.page)
        fresh_host = await pages.lock_for_content(locked, host)
        await lock_audience(locked, fresh_host.page.id, publishing=False)
        fresh = await find(locked, principal, block_id, lock=True)
        if fresh.source.page.project_id != found.source.page.project_id:
            raise _moved()
        if fresh.block.version != base_version:
            raise _version_conflict(fresh.block)
        refusal = await _refusal(locked, principal, fresh.source.page, fresh_host.page)
        if refusal is not None:
            raise ApiError(
                409,
                "synced_block.detach_refused",
                "The content of the synced block may not become text of this page",
                params={"reason": refusal},
            )
        blocks = document.synced_text_blocks(fresh.block.title, list(fresh.block.lines))
        if not document.detach_synced_block(draft, container_id, block_id, blocks):
            raise ApiError(
                409,
                "synced_block.placement_missing",
                "The page no longer shows the synced block there",
            )
        await dependencies.inherit(
            locked,
            fresh.source.page,
            fresh_host.page.id,
            kind="page_blocks",
            elements=[block["attrs"]["id"] for block in blocks],
        )
        # Naming the original keeps the entry from an admin who cannot read it.
        await _audit(
            locked,
            "synced_block.detach",
            fresh_host.page,
            block_id,
            source_id=fresh.source.page.id,
        )

    try:
        return await rooms.write(
            host.page.id,
            None,
            editor_id=host.access.user_id,
            agent_revision=session.info.get(pages.AgentRevision),
            draft_change=write,
        )
    except DocumentTooLarge as exc:
        raise ApiError(413, "page.too_large", f"The page would be too large: {exc}") from exc
    except PageGone as exc:
        raise ApiError(404, "page.not_found", "Page not found") from exc
