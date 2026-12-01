"""Move existing imports without changing a connection's destination for future imports."""

import uuid

from sqlalchemy import and_, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions
from syna.connections.models import RestrictedItem
from syna.errors import ApiError, raise_on_unique
from syna.memory import access, listing, service
from syna.memory.errors import ItemNotFound
from syna.memory.models import MemoryItem, MemoryItemInputs, MemoryKind
from syna.memory.schemas import ItemFilters, MoveImportedItems
from syna.memory.service import matches_ids
from syna.pages import dependencies
from syna.pages.models import ContentDependency, Page
from syna.workspaces.models import ConfidentialityLevel


def _imported():
    # Conversation mirrors also have a connection_id and must stay with their conversation.
    return and_(
        MemoryItem.kind == MemoryKind.SOURCE,
        MemoryItem.source_type != access.CONVERSATION_SOURCE_TYPE,
        or_(
            MemoryItem.connection_id.is_not(None),
            MemoryItem.source_type == service.INGEST_SOURCE_TYPE,
        ),
    )


async def _selection(session, principal, source, request):
    filters = ItemFilters(
        **(request.filters.model_dump() if request.filters else {}),
        project_id=source.project_id,
        workspace_id=source.workspace_id,
        limit=200,
    )
    stmt = listing.filtered_items(principal, filters).where(_imported())
    if request.item_ids is not None:
        stmt = stmt.where(matches_ids(MemoryItem.id, request.item_ids))
    elif request.connection_id is not None:
        stmt = stmt.where(MemoryItem.connection_id == request.connection_id)
    elif filters.q and filters.q.strip():
        found = set()
        while True:
            page = await listing.search_page(session, principal, filters)
            found.update(hit.item_id for hit in page.hits)
            if not page.next_cursor:
                break
            filters.cursor = page.next_cursor
        stmt = listing.search_items(principal, filters, found).where(_imported())
    selected = set(
        await session.scalars(
            stmt.with_only_columns(MemoryItem.id)
            .order_by(MemoryItem.id)
            .with_for_update(of=MemoryItem)
        )
    )
    if request.item_ids is not None and selected != request.item_ids:
        raise ItemNotFound()
    return selected


async def move_connection_items(
    session: AsyncSession,
    principal: permissions.Principal,
    connection_id: uuid.UUID,
    target_id: uuid.UUID,
) -> int:
    await service._project_for_write(session, principal, target_id)
    projects = await session.scalars(
        access.readable_items(principal)
        .with_only_columns(MemoryItem.project_id)
        .where(
            MemoryItem.connection_id == connection_id,
            MemoryItem.project_id != target_id,
            _imported(),
        )
        .distinct()
        .order_by(MemoryItem.project_id)
    )
    request = MoveImportedItems(connection_id=connection_id, target_project_id=target_id)
    total = 0
    for project_id in projects:
        total += await move_imported_items(session, principal, project_id, request)
    return total


async def move_imported_items(
    session: AsyncSession,
    principal: permissions.Principal,
    source_id: uuid.UUID,
    request: MoveImportedItems,
) -> int:
    target_id = request.target_project_id
    if source_id == target_id:
        raise ApiError(422, "memory.move_self", "Choose another project")
    source = await service._project_for_write(session, principal, source_id)
    target = await service._project_for_write(session, principal, target_id)
    for workspace_id in sorted({source.workspace_id, target.workspace_id}):
        await permissions.lock_membership(session, principal, workspace_id)
    # Membership could have changed while waiting for the locks.
    source = await permissions.require_project_access(
        session, principal, source_id, permissions.Role.EDITOR
    )
    target = await permissions.require_project_access(
        session, principal, target_id, permissions.Role.EDITOR
    )
    selected = await _selection(session, principal, source, request)
    if not selected:
        return 0

    scope = permissions.access_scope_cte(principal, project_id=source_id)
    reachable = select(MemoryItem.id).join(scope, access.manageable(principal, scope))
    sources = await _tree_levels(session, selected, reachable)
    mapping = {}
    if source.workspace_id != target.workspace_id:
        mapping = await _transfer_ranks(session, source.workspace_id, target.workspace_id, sources)
    plan = await service.plan_sources_move(
        session,
        source.workspace_id,
        source_id,
        target_id,
        sources,
        {},
        target_workspace_id=target.workspace_id,
        target_ranks=mapping,
    )
    if plan.staying:
        raise ApiError(
            409,
            "memory.move_evidence",
            "The selection cannot move with all its evidence and access restrictions",
        )
    if await session.scalar(
        select(MemoryItem.id)
        .where(matches_ids(MemoryItem.id, plan.levels), MemoryItem.id.not_in(reachable))
        .limit(1)
    ):
        raise ApiError(
            403, "memory.move_access", "Moving this selection requires access to every related item"
        )
    levels = plan.levels
    if source.workspace_id != target.workspace_id:
        if any(rank not in mapping for rank in levels.values()):
            raise _level_conflict()
        levels = {item_id: mapping[rank] for item_id, rank in levels.items()}
    permissions.ensure_can_assign_level(target, max(levels.values()))
    # A saved copy with a dependency must not expose text that moved out of its audience.
    # Ordinary citations are references and keep resolving by id under the reader's access.
    moved_ids = list(levels)
    if await session.scalar(
        select(
            exists().where(
                ~matches_ids(ContentDependency.target_id, levels),
                ContentDependency.source_ids.overlap(moved_ids),
            )
            | exists().where(Page.source_ids.overlap(moved_ids))
            | exists().where(
                matches_ids(MemoryItemInputs.id, levels),
                or_(MemoryItemInputs.unknown, ~MemoryItemInputs.input_ids.contained_by(moved_ids)),
            )
            | exists().where(
                ~matches_ids(MemoryItemInputs.id, levels),
                MemoryItemInputs.input_ids.overlap(moved_ids),
            )
        )
    ):
        raise ApiError(
            409, "memory.move_dependency", "The move would separate saved content from its sources"
        )
    for item_id in await session.scalars(
        select(MemoryItem.id).where(
            matches_ids(MemoryItem.id, levels), dependencies.has_inputs(MemoryItem.id)
        )
    ):
        await dependencies.check_place(
            session,
            principal,
            item_id,
            target.workspace_id,
            target_id,
            levels[item_id],
            arriving=levels,
        )

    with raise_on_unique(
        {
            "uq_memory_items_ingest_external_id": lambda: ApiError(
                409, "memory.move_duplicate", "A matching import already exists in the destination"
            )
        }
    ):
        moved = await service.move_project_items(
            session, source_id, target_id, workspace_id=target.workspace_id, item_levels=levels
        )
    await service.publish_project_move(session, moved, source_id)
    await events.emit(
        session,
        "project.moved_imported_items",
        workspace_id=source.workspace_id,
        target_type="project",
        target_id=source_id,
        metadata={
            "target_project_id": target_id,
            "target_workspace_id": target.workspace_id,
            "moved": len(moved),
            "item_ids": moved,
        },
    )
    return len(moved)


async def _tree_levels(session, selected, reachable):
    roots = set(
        await session.scalars(
            select(MemoryItem.id).where(
                matches_ids(MemoryItem.id, selected),
                MemoryItem.parent_id.is_(None),
                MemoryItem.parent_external_id.is_(None),
            )
        )
    )
    ids = roots.union(await service._descendant_ids(session, roots))
    if not selected <= ids:
        raise ApiError(409, "memory.move_parent", "Select the top-level parent to move this item")
    rows = (
        await session.execute(
            select(
                MemoryItem.id,
                MemoryItem.parent_id,
                MemoryItem.level_rank,
                MemoryItem.audience_id,
            )
            .where(matches_ids(MemoryItem.id, ids), MemoryItem.id.in_(reachable), _imported())
            .order_by(MemoryItem.id)
            .with_for_update(of=MemoryItem)
        )
    ).all()
    if len(rows) != len(ids):
        raise ApiError(
            403, "memory.move_access", "Moving this selection requires access to every related item"
        )
    if any(row.audience_id is not None for row in rows):
        raise ApiError(
            409, "memory.move_private", "Items restricted to an audience must stay in their project"
        )
    # A descendant may have acquired a child while we waited for its row lock.
    if any(
        row.id not in roots and row.parent_id not in ids for row in rows
    ) or await session.scalar(
        select(
            exists().where(matches_ids(MemoryItem.parent_id, ids), ~matches_ids(MemoryItem.id, ids))
        )
    ):
        raise ApiError(409, "memory.move_changed", "The item tree changed. Select the items again")

    return {row.id: row.level_rank for row in rows}


async def _transfer_ranks(session, source_workspace, target_workspace, sources):
    """Use the next equal or higher destination rank, as for a whole-project transfer."""
    rows = (
        await session.execute(
            select(ConfidentialityLevel.workspace_id, ConfidentialityLevel.rank)
            .where(ConfidentialityLevel.workspace_id.in_((source_workspace, target_workspace)))
            .order_by(ConfidentialityLevel.rank)
            .with_for_update(read=True)
        )
    ).all()
    destination = [rank for workspace, rank in rows if workspace == target_workspace]
    mapping = {}
    for workspace, rank in rows:
        if workspace == source_workspace:
            mapped = next((level for level in destination if level >= rank), None)
            if mapped is not None:
                mapping[rank] = mapped
    if not set(sources.values()) <= mapping.keys():
        raise _level_conflict()
    # Items marked restricted by their connector must stay at the top after moving.
    highest = destination[-1]
    restricted = await session.scalars(
        select(RestrictedItem.item_id).where(matches_ids(RestrictedItem.item_id, sources))
    )
    for item_id in restricted:
        sources[item_id] = highest
    mapping[highest] = highest
    return mapping


def _level_conflict():
    return ApiError(
        409, "memory.move_level", "The destination has no sufficiently high confidentiality level"
    )
