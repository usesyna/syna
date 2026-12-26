"""What pages cite and link to: extraction, resolution for a reader, backlinks and lookup.

A page cites memory items and links to other pages through inline nodes (see
``syna.pages.document``). The server derives them from the stored content into
``page_references`` on the debounced pass of ``syna.pages.mirror``. A database row
also links to the standalone pages its page properties name: those are read from
its values when backlinks are asked for.

References are resolved in the scope of whoever reads them. Unreadable targets
are omitted from both structured content and reference lists.
"""

import itertools
import uuid
from typing import Any

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, undefer

from syna import derived, permissions
from syna.audiences.models import AudienceMember
from syna.config import get_settings
from syna.errors import ApiError
from syna.files.models import MemoryFile
from syna.memory import access
from syna.memory.access import ReferenceState
from syna.memory.models import MemoryItem, MemoryKind, mirrored
from syna.memory.schemas import RelatedItem
from syna.pages import document, reading
from syna.pages.models import Page, PageKind, PageReference, PurgedTarget, ReferenceTarget
from syna.pages.schemas import (
    PageCitation,
    PageMention,
    PageReferences,
    PageWhiteboard,
    ReferenceCandidate,
)
from syna.pages.service import PageAccess, find_page, visible_pages
from syna.permissions import Principal
from syna.storage import service as storage
from syna.storage.models import Attachment
from syna.whiteboards.models import Whiteboard
from syna.workspaces.models import Role

__all__ = [
    "backlinks_of",
    "lookup",
    "readable_whiteboards",
    "references_of",
    "replace",
    "resolve",
    "resolve_mentions",
    "resolve_whiteboards",
]

# A page that cites more is cut: the content is written by clients.
MAX_REFERENCES = 1000

# Ids per statement: one takes at most 65,535 parameters.
_BATCH = 10_000


# --- Extraction -------------------------------------------------------------


async def replace(
    session: AsyncSession, page_id: uuid.UUID, snapshot: dict[str, Any] | None
) -> None:
    """Make the references of a page equal to the ones in its JSON snapshot."""
    stored = (
        await session.execute(
            select(PageReference.id, PageReference.target_type, PageReference.target_id).where(
                PageReference.page_id == page_id
            )
        )
    ).all()
    from syna.workspaces import invited_mentions

    items, pages = document.references(snapshot)
    pages.discard(page_id)
    people = document.block_targets(snapshot, document.USER_MENTION, document.USER_ATTRIBUTE)
    wanted = [(ReferenceTarget.MEMORY_ITEM, item_id) for item_id in sorted(items)] + [
        (ReferenceTarget.PAGE, target_id) for target_id in sorted(pages)
    ]
    wanted += [
        (ReferenceTarget.WHITEBOARD, board_id)
        for board_id in sorted(document.embedded_whiteboards(snapshot))
    ]
    synced = sorted(document.embedded_synced_blocks(snapshot))
    # While the instance keeps synced blocks off, none is added (see ``syna.synced_blocks``);
    # the ones listed before stay while the page shows them, to be found once turned on.
    if not get_settings().synced_blocks_enabled:
        listed = {
            row.target_id for row in stored if row.target_type == ReferenceTarget.SYNCED_BLOCK
        }
        synced = [block_id for block_id in synced if block_id in listed]
    wanted += [(ReferenceTarget.SYNCED_BLOCK, block_id) for block_id in synced]
    wanted += [
        (ReferenceTarget.ATTACHMENT, attachment_id)
        for attachment_id in sorted(document.attachment_ids(snapshot))
    ]
    wanted += [
        (ReferenceTarget.INVITE, invite_id)
        for invite_id in sorted(await invited_mentions.in_page(session, page_id, people))
    ]
    wanted = wanted[:MAX_REFERENCES]
    kept = set(wanted)
    gone = [row.id for row in stored if (row.target_type, row.target_id) not in kept]
    if gone:
        await session.execute(delete(PageReference).where(PageReference.id.in_(gone)))
    new = kept - {(row.target_type, row.target_id) for row in stored}
    if new:
        await session.execute(
            insert(PageReference)
            .values(
                [
                    {"page_id": page_id, "target_type": target_type, "target_id": target_id}
                    for target_type, target_id in sorted(new)
                ]
            )
            .on_conflict_do_nothing()
        )


async def references_of(
    session: AsyncSession, page: Page, *, principal: Principal | None = None
) -> list[PageReference]:
    """The references stored for a page, as of its last debounced pass.

    Raw rows, for features that build on the graph of pages (the knowledge
    graph, living pages): nothing here is checked against a reader. Resolve
    them with :func:`resolve` or ``syna.memory.access.resolve_references``.
    """
    query = select(PageReference).where(PageReference.page_id == page.id)
    if principal is not None:
        query = query.where(
            PageReference.page_id.in_(visible_pages(principal).with_only_columns(Page.id))
        )
    rows = await session.scalars(
        query.where(~derived.hidden_rules(PageReference.page_id).exists()).order_by(
            PageReference.target_type, PageReference.created_at, PageReference.id
        )
    )
    return list(rows)


# --- Resolution -------------------------------------------------------------


async def _readers(session: AsyncSession, page: Page, item: MemoryItem) -> int:
    """How many people can read the page and the item both."""
    on_page = permissions.workspace_access_overview(page.workspace_id).subquery("on_page")
    on_item = permissions.workspace_access_overview(item.workspace_id).subquery("on_item")
    stmt = (
        select(func.count())
        .select_from(on_page)
        .join(on_item, on_item.c.user_id == on_page.c.user_id)
        .where(
            on_page.c.project_id == page.project_id,
            on_page.c.clearance_rank >= page.level_rank,
            on_item.c.project_id == item.project_id,
            on_item.c.clearance_rank >= item.level_rank,
        )
    )
    if page.audience_id is not None:
        stmt = stmt.where(
            on_page.c.user_id.in_(
                select(AudienceMember.user_id).where(AudienceMember.audience_id == page.audience_id)
            )
        )
    if item.audience_id is not None:
        stmt = stmt.where(
            on_page.c.user_id.in_(
                select(AudienceMember.user_id).where(AudienceMember.audience_id == item.audience_id)
            )
        )
    return await session.scalar(stmt) or 0


async def _gone(
    session: AsyncSession, principal: Principal, model, ids, *, workspace_id: uuid.UUID
) -> set[uuid.UUID]:
    """The ids of ``model`` rows (pages, items or whiteboards) that are purged, or in a trashed
    project, which the reader could have reached.

    A reference to one is no concern of confidentiality: the page keeps it, and shows it as
    deleted (see :func:`visible_snapshot`). What the reader could not reach, or could not have
    reached before it was purged (see ``PurgedTarget``), does not count, in a trashed project
    or workspace, or in another workspace, either: it is taken out like any other restricted
    reference. So is an id of no row, nor trace of one, at all: nothing tells it from them.
    """
    ids = set(ids)
    if not ids:
        return set()
    scope = permissions.access_scope(
        principal, workspace_id=workspace_id, include_trashed_projects=True
    ).cte()
    if model is MemoryItem:
        reachable = access.referable(principal, scope, in_own_project=True)
    else:
        reachable = permissions.content_visible(
            principal,
            scope,
            model.project_id,
            model.level_rank,
            audience_id=getattr(model, "audience_id", None),
        )
    was_reachable = permissions.content_visible(
        principal,
        scope,
        PurgedTarget.project_id,
        PurgedTarget.level_rank,
        audience_id=PurgedTarget.audience_id,
    )
    present: set[uuid.UUID] = set()
    purged: set[uuid.UUID] = set()
    trashed: set[uuid.UUID] = set()
    for batch in itertools.batched(ids, _BATCH):
        present.update(await session.scalars(select(model.id).where(model.id.in_(batch))))
        purged.update(
            await session.scalars(
                select(PurgedTarget.id).join(scope, was_reachable).where(PurgedTarget.id.in_(batch))
            )
        )
        trashed.update(
            await session.scalars(
                select(model.id)
                .join(scope, reachable)
                .where(model.id.in_(batch), ~permissions.active_project(model.project_id))
            )
        )
    return (purged - present) | trashed


async def _citations(
    session: AsyncSession, principal: Principal, found: PageAccess, item_ids: list[uuid.UUID]
) -> list[PageCitation]:
    resolved = await access.resolve_references(
        session, principal, item_ids, workspace_id=found.page.workspace_id
    )
    # A purged item the reader could have read is one the page keeps (see ``visible_snapshot``).
    gone = await _gone(
        session,
        principal,
        MemoryItem,
        (i for i, ref in resolved.items() if ref.state == ReferenceState.RESTRICTED),
        workspace_id=found.page.workspace_id,
    )
    editor = found.access.role.at_least(Role.EDITOR)
    readers: dict[tuple, int] = {}
    citations = []
    for item_id in item_ids:
        reference = resolved[item_id]
        item = reference.item
        if reference.state == ReferenceState.RESTRICTED:
            if item_id not in gone:
                continue
            reference = access.REMOVED
        count = None
        if editor and item is not None:
            key = (item.workspace_id, item.project_id, item.level_rank, item.audience_id)
            if key not in readers:
                readers[key] = await _readers(session, found.page, item)
            count = readers[key]
        citations.append(
            PageCitation(
                item_id=item_id,
                item=RelatedItem.of(reference),
                page_id=mirrored(item).page_id,
                whiteboard_id=mirrored(item).whiteboard_id,
                readers=count,
            )
        )
    return citations


async def visible_snapshot(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID, snapshot
):
    """Remove structured references the reader cannot open, including their attributes.

    A reference to something in the trash or purged, which the reader could have opened, is no
    concern of confidentiality: it stays, for the page to keep its shared document and stay
    writable."""
    items, pages = document.references(snapshot)
    boards = document.embedded_whiteboards(snapshot)
    if not (items or pages or boards):
        return snapshot
    visible = {}
    if pages:
        # A page in the trash the reader can read, or one purged that they could have, stays:
        # the editor shows it as deleted. Any other that stays out of the reader's reach, here
        # or in another workspace, or is not known at all, is taken out.
        ids = set(
            await session.scalars(
                visible_pages(principal)
                .with_only_columns(Page.id)
                .where(Page.id.in_(pages), Page.workspace_id == workspace_id)
            )
        )
        ids |= await _gone(session, principal, Page, pages, workspace_id=workspace_id)
        visible[document.PAGE_MENTION] = (document.MENTION_ATTRIBUTE, ids)
        visible[document.DATABASE_VIEW_BLOCK] = (document.DATABASE_ATTRIBUTE, ids)
        visible[document.HTML_PAGE_BLOCK] = (document.HTML_PAGE_ATTRIBUTE, ids)
    if items:
        # Same for an item in the trash the reader can reach, or one purged that they could.
        ids = await access.referable_ids(session, principal, items, workspace_id=workspace_id)
        ids |= await _gone(session, principal, MemoryItem, items - ids, workspace_id=workspace_id)
        visible[document.MEMORY_CITATION] = (document.CITATION_ATTRIBUTE, ids)
    if boards:
        # And a whiteboard in the trash the reader can open, or one purged that they could.
        found = await readable_whiteboards(session, principal, boards, workspace_id=workspace_id)
        visible[document.WHITEBOARD_BLOCK] = (
            document.WHITEBOARD_ATTRIBUTE,
            found.keys()
            | await _gone(
                session,
                principal,
                Whiteboard,
                set(boards) - found.keys(),
                workspace_id=workspace_id,
            ),
        )

    def keep(node):
        ref = visible.get(node.get("type"))
        if ref:
            attr, allowed = ref
            attrs = node.get("attrs") or {}
            if node["type"] == document.DATABASE_VIEW_BLOCK and not any(attrs.values()):
                # A place of a dashboard that waits for its view points to nothing.
                return node
            try:
                target = uuid.UUID(str(attrs.get(attr)))
            except ValueError:
                return None
            if target not in allowed:
                return None
        children = node.get("content")
        if isinstance(children, list):
            kept = [value for child in children if (value := keep(child)) is not None]
            if children and not kept and node.get("type") in {"blockContainer", "blockGroup"}:
                return None
            return {**node, "content": kept}
        return node

    return keep(snapshot)


async def resolve_mentions(
    session: AsyncSession,
    principal: Principal,
    page_ids: list[uuid.UUID],
    *,
    workspace_id: uuid.UUID,
    deleted: bool = False,
) -> list[PageMention]:
    """Mentioned pages as the caller may see them, in the order given.

    ``AVAILABLE`` with the title, ``REMOVED`` for a page in a trash the caller
    can read. Other targets are omitted. With ``deleted``, as the page editor
    keeps them (see :func:`visible_snapshot`), a page in the trash comes with
    its title and a purged one the caller could have read is ``REMOVED`` too, without one.
    """
    if not page_ids:
        return []
    rows = await session.execute(
        visible_pages(principal).where(Page.id.in_(page_ids), Page.workspace_id == workspace_id)
    )
    readable = {row.Page.id: row.Page for row in rows}
    gone = (
        await _gone(session, principal, Page, page_ids, workspace_id=workspace_id)
        if deleted
        else set()
    )
    mentions = []
    for page_id in page_ids:
        target = readable.get(page_id)
        if target is not None and target.trashed_at is None:
            mentions.append(
                PageMention(
                    page_id=page_id,
                    state=ReferenceState.AVAILABLE,
                    project_id=target.project_id,
                    kind=target.kind,
                    title=target.title,
                    icon=target.icon,
                    level_rank=target.level_rank,
                )
            )
        elif target is not None:
            title = target.title if deleted else None
            mentions.append(PageMention(page_id=page_id, state=ReferenceState.REMOVED, title=title))
        elif page_id in gone:
            mentions.append(PageMention(page_id=page_id, state=ReferenceState.REMOVED))
    return mentions


async def readable_whiteboards(
    session: AsyncSession,
    principal: Principal,
    whiteboard_ids: list[uuid.UUID],
    *,
    workspace_id: uuid.UUID | None = None,
    include_icon: bool = False,
) -> dict[uuid.UUID, Whiteboard]:
    """The whiteboards among ``whiteboard_ids`` the caller can open, trashed or not.

    Nothing is looked up beyond the caller's scope (``syna.permissions``).
    """
    if not whiteboard_ids:
        return {}
    scope = permissions.access_scope_cte(principal)
    query = (
        select(Whiteboard)
        .join(
            scope,
            permissions.content_visible(
                principal, scope, Whiteboard.project_id, Whiteboard.level_rank
            ),
        )
        .where(Whiteboard.id.in_(whiteboard_ids))
    )
    if workspace_id is not None:
        query = query.where(Whiteboard.workspace_id == workspace_id)
    if include_icon:
        query = query.options(undefer(Whiteboard.icon))
    return {board.id: board for board in await session.scalars(query)}


async def resolve_whiteboards(
    session: AsyncSession,
    principal: Principal,
    whiteboard_ids: list[uuid.UUID],
    *,
    workspace_id: uuid.UUID,
    deleted: bool = False,
) -> list[PageWhiteboard]:
    """Embedded whiteboards as the caller may see them, in the order given.

    ``AVAILABLE`` with the title, ``REMOVED`` for one in a trash the caller can
    read. Other targets are omitted. With ``deleted``, as the page editor keeps
    them (see :func:`visible_snapshot`), a purged one the caller could have opened
    is ``REMOVED`` too.
    """
    readable = await readable_whiteboards(
        session, principal, whiteboard_ids, workspace_id=workspace_id, include_icon=True
    )
    gone = (
        await _gone(session, principal, Whiteboard, whiteboard_ids, workspace_id=workspace_id)
        if deleted
        else set()
    )
    resolved = []
    for board_id in whiteboard_ids:
        board = readable.get(board_id)
        if board is not None and board.trashed_at is None:
            resolved.append(
                PageWhiteboard(
                    whiteboard_id=board_id,
                    state=ReferenceState.AVAILABLE,
                    project_id=board.project_id,
                    title=board.title,
                    icon=board.icon,
                    level_rank=board.level_rank,
                    version=board.version,
                    has_preview=board.preview_type is not None,
                )
            )
        elif board is not None or board_id in gone:
            resolved.append(PageWhiteboard(whiteboard_id=board_id, state=ReferenceState.REMOVED))
    return resolved


async def resolve(session: AsyncSession, principal: Principal, found: PageAccess) -> PageReferences:
    """The references of a page the caller can open, as the caller may see them.

    Every cited item the caller can read comes with its title, kind, level,
    source link and excerpt. Editors of the
    page also get, for each readable item, how many people who can read the
    page can read it too: a citation few readers can follow is worth a warning.
    """
    stored = await references_of(session, found.page, principal=principal)
    items = [row.target_id for row in stored if row.target_type is ReferenceTarget.MEMORY_ITEM]
    pages = [row.target_id for row in stored if row.target_type is ReferenceTarget.PAGE]
    page = found.page
    # In document order, from the stored content rather than the rows.
    readable = await session.scalar(
        visible_pages(principal).with_only_columns(Page.id).where(Page.id == page.id)
    )
    if readable is None:
        raise ApiError(404, "page.not_found", "Page not found")
    snapshot = (await reading.content(session, page.id)).snapshot
    cited, _ = document.references(snapshot)
    items = list(dict.fromkeys([*items, *sorted(cited)]))
    stored_boards = {
        row.target_id for row in stored if row.target_type is ReferenceTarget.WHITEBOARD
    }
    boards = [
        board_id
        for board_id in document.embedded_whiteboards(snapshot)
        if board_id in stored_boards
    ]
    boards += sorted(stored_boards - set(boards))
    audience = None
    if found.access.role.at_least(Role.EDITOR):
        audience = await access.audience_size(
            session, page.workspace_id, page.project_id, page.level_rank, page.audience_id
        )
    return PageReferences(
        citations=await _citations(session, principal, found, items) if items else [],
        mentions=await resolve_mentions(
            session, principal, pages, workspace_id=page.workspace_id, deleted=True
        ),
        whiteboards=await resolve_whiteboards(
            session, principal, boards, workspace_id=page.workspace_id, deleted=True
        ),
        page_readers=audience,
    )


# --- Backlinks --------------------------------------------------------------


async def backlinks_of(
    session: AsyncSession,
    principal: Principal,
    target: MemoryItem | Page | Whiteboard | Attachment,
) -> list[Page]:
    """The pages that cite a memory item, link to a page, embed a whiteboard or show an
    attachment, among the ones the caller can open.

    Nothing is returned for a target the caller cannot read or that is in the
    trash, and pages the caller cannot open are left out without a trace: there
    is no count of them. The mirror of a page (or of a whiteboard) and the page
    itself are one target: citing one is linking the other. So are a file in
    memory and its attachment: citing the item is showing the file.
    """
    item_ids: list[uuid.UUID] = []
    page_ids: list[uuid.UUID] = []
    board_ids: list[uuid.UUID] = []
    attachment_ids: list[uuid.UUID] = []
    # The page whose rows linking to it through a page property are among its backlinks.
    document: Page | None = None
    if isinstance(target, Attachment):
        try:
            await storage.get_visible(session, principal, target.id)
        except ApiError:
            return []
        attachment_ids.append(target.id)
        item_ids.extend(
            await session.scalars(
                select(MemoryFile.item_id).where(MemoryFile.attachment_id == target.id)
            )
        )
    elif isinstance(target, Whiteboard):
        readable = await readable_whiteboards(session, principal, [target.id])
        if target.id not in readable or readable[target.id].trashed_at is not None:
            return []
        board_ids.append(target.id)
        item_ids.extend(
            await session.scalars(
                select(MemoryItem.id).where(
                    MemoryItem.kind == MemoryKind.PAGE, MemoryItem.external_id == str(target.id)
                )
            )
        )
    elif isinstance(target, MemoryItem):
        reference = (await access.resolve_references(session, principal, [target.id]))[target.id]
        if reference.state is not ReferenceState.AVAILABLE:
            return []
        item_ids.append(target.id)
        attachment_ids.extend(
            await session.scalars(
                select(MemoryFile.attachment_id).where(
                    MemoryFile.item_id == target.id, MemoryFile.attachment_id.is_not(None)
                )
            )
        )
        source = mirrored(target)
        if source.page_id is not None:
            page_ids.append(source.page_id)
            mirror_of = await find_page(session, principal, source.page_id)
            if mirror_of is not None and mirror_of.page.trashed_at is None:
                document = mirror_of.page
        if source.whiteboard_id is not None:
            board_ids.append(source.whiteboard_id)
    else:
        opened = await find_page(session, principal, target.id)
        if opened is None or opened.page.trashed_at is not None:
            return []
        page_ids.append(target.id)
        document = opened.page
        item_ids.extend(
            await session.scalars(
                select(MemoryItem.id).where(
                    MemoryItem.kind == MemoryKind.PAGE, MemoryItem.external_id == str(target.id)
                )
            )
        )
    citing = select(PageReference.page_id).where(
        ~derived.hidden_rules(PageReference.page_id).exists(),
        or_(
            and_(
                PageReference.target_type == ReferenceTarget.MEMORY_ITEM,
                PageReference.target_id.in_(item_ids),
            ),
            and_(
                PageReference.target_type == ReferenceTarget.PAGE,
                PageReference.target_id.in_(page_ids),
            ),
            and_(
                PageReference.target_type == ReferenceTarget.WHITEBOARD,
                PageReference.target_id.in_(board_ids),
            ),
            and_(
                PageReference.target_type == ReferenceTarget.ATTACHMENT,
                PageReference.target_id.in_(attachment_ids),
            ),
        ),
    )
    linking = (
        await _rows_linking(session, document)
        if document is not None and document.kind is PageKind.DOC
        else None
    )
    rows = await session.execute(
        visible_pages(principal)
        .where(
            Page.id.in_(citing) if linking is None else or_(Page.id.in_(citing), linking),
            Page.id.not_in(page_ids),
            Page.trashed_at.is_(None),
        )
        .order_by(Page.updated_at.desc(), Page.id)
    )
    return [row.Page for row in rows]


async def _rows_linking(session: AsyncSession, page: Page) -> Any:
    """A condition on ``Page``: a row of the project whose page property names the page."""
    # The databases package imports the pages one as it loads.
    from syna.databases.models import Database, DatabaseRow
    from syna.databases.properties import PropertyType, Schema

    holder = aliased(Page)
    databases = await session.execute(
        select(Database.id, Database.properties)
        .join(holder, holder.id == Database.id)
        .where(holder.project_id == page.project_id, holder.trashed_at.is_(None))
    )
    wanted = [str(page.id)]
    conditions = [
        and_(holder.parent_id == database_id, DatabaseRow.values.contains({prop.id: wanted}))
        for database_id, properties in databases
        for prop in Schema(properties).active
        if prop.type is PropertyType.PAGE
    ]
    if not conditions:
        return None
    return Page.id.in_(
        select(DatabaseRow.id)
        .join(holder, holder.id == DatabaseRow.id)
        .where(holder.kind == PageKind.ROW, or_(*conditions))
    )


# --- Lookup -----------------------------------------------------------------


async def lookup(
    session: AsyncSession,
    principal: Principal,
    query: str,
    *,
    workspace_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    limit: int,
) -> list[ReferenceCandidate]:
    """Titles containing ``query`` among the memory items and pages the caller can read.

    For the editor, to insert a citation or a page mention while typing: titles
    that start with the query come first. Meant to be replaced by search.
    """
    needle = query.strip()
    if not needle:
        return []
    items = (
        access.readable_items(principal, workspace_id=workspace_id, project_id=project_id)
        .where(
            MemoryItem.kind != MemoryKind.PAGE, MemoryItem.title.icontains(needle, autoescape=True)
        )
        .order_by(
            MemoryItem.title.istartswith(needle, autoescape=True).desc(),
            MemoryItem.occurred_at.desc(),
            MemoryItem.id,
        )
        .limit(limit)
    )
    pages = (
        visible_pages(principal, project_id=project_id)
        .where(Page.trashed_at.is_(None), Page.title.icontains(needle, autoescape=True))
        .order_by(
            Page.title.istartswith(needle, autoescape=True).desc(),
            Page.updated_at.desc(),
            Page.id,
        )
        .limit(limit)
    )
    if workspace_id is not None:
        pages = pages.where(Page.workspace_id == workspace_id)
    found: list[tuple[bool, ReferenceCandidate]] = []
    for item in await session.scalars(items):
        found.append(
            (
                item.title.lower().startswith(needle.lower()),
                ReferenceCandidate(
                    target=ReferenceTarget.MEMORY_ITEM,
                    id=item.id,
                    project_id=item.project_id,
                    title=item.title,
                    level_rank=item.level_rank,
                    item_kind=item.kind,
                ),
            )
        )
    for row in await session.execute(pages):
        page = row.Page
        found.append(
            (
                page.title.lower().startswith(needle.lower()),
                ReferenceCandidate(
                    target=ReferenceTarget.PAGE,
                    id=page.id,
                    project_id=page.project_id,
                    title=page.title,
                    level_rank=page.level_rank,
                    page_kind=page.kind,
                    icon=page.icon,
                ),
            )
        )
    # Stable: within each group the database order (most recent first) is kept.
    found.sort(key=lambda entry: not entry[0])
    return [candidate for _, candidate in found[:limit]]
