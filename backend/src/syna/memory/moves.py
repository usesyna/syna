"""Move existing imports between the projects of a workspace.

A connection keeps sending what it imports next to its configured project: only what it
imported so far moves. Items imported through the ingest API stay where they are, since
their project is part of how a retried ingest finds them again.
"""

import uuid

from fastapi import status
from sqlalchemy import and_, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna import events, permissions
from syna.comments.models import Comment, CommentThread
from syna.connections.models import Connection, RestrictedItem
from syna.db import matches_ids
from syna.errors import ApiError
from syna.memory import access, listing, service
from syna.memory.errors import ItemNotFound
from syna.memory.models import MemoryItem, MemoryItemInputs, MemoryKind
from syna.memory.schemas import ItemFilters, MoveImportedItems
from syna.pages import dependencies
from syna.pages.models import ContentDependency, Page
from syna.workspaces.models import ConfidentialityLevel
from syna.workspaces.service import ensure_level_exists


def _imported():
    # Conversation mirrors also have a connection_id and must stay with their conversation.
    return and_(
        MemoryItem.kind == MemoryKind.SOURCE,
        MemoryItem.source_type != access.CONVERSATION_SOURCE_TYPE,
        MemoryItem.connection_id.is_not(None),
    )


async def _selection(session, principal, source, request):
    filters = ItemFilters(
        **(request.filters.model_dump() if request.filters else {}),
        project_id=source.project_id,
        workspace_id=source.workspace_id,
    )
    stmt = listing.filtered_items(principal, filters).where(_imported())
    if request.item_ids is not None:
        stmt = stmt.where(matches_ids(MemoryItem.id, request.item_ids))
    elif request.connection_id is not None:
        stmt = stmt.where(MemoryItem.connection_id == request.connection_id)
    selected = set(await session.scalars(stmt.with_only_columns(MemoryItem.id)))
    if request.item_ids is not None and selected != request.item_ids:
        raise ItemNotFound()
    return selected


async def move_connection_items(
    session: AsyncSession,
    principal: permissions.Principal,
    connection_id: uuid.UUID,
    target_id: uuid.UUID,
) -> int:
    """Move the readable imports of a connection from every project of its workspace."""
    permissions.ensure_browser_session(principal)
    target = await service._project_for_write(session, principal, target_id)
    connection = await session.get(Connection, connection_id)
    if connection is None or connection.workspace_id != target.workspace_id:
        raise _other_workspace()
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
    # In the order of the projects, so that two moves wait for each other without deadlock.
    for project_id in list(projects):
        total += await move_imported_items(session, principal, project_id, request)
    return total


async def move_imported_items(
    session: AsyncSession,
    principal: permissions.Principal,
    source_id: uuid.UUID,
    request: MoveImportedItems,
) -> int:
    """Move the selected imports, their whole trees and the facts resting only on them.

    Needs a browser session and the editor role in both projects of the same workspace.
    Nothing moves unless everything can: every related item must be manageable by the
    caller, no item is tied to an audience, no evidence is left behind, and no level goes
    down. Returns how many items moved, facts included.
    """
    permissions.ensure_browser_session(principal)
    target_id = request.target_project_id
    if source_id == target_id:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "memory.move_self", "Choose another project"
        )
    source = await service._project_for_write(session, principal, source_id)
    target = await service._project_for_write(session, principal, target_id)
    if source.workspace_id != target.workspace_id:
        raise _other_workspace()
    await permissions.lock_membership(session, principal, source.workspace_id)
    # Membership could have changed while waiting for the lock.
    source = await permissions.require_project_access(
        session, principal, source_id, permissions.Role.EDITOR
    )
    target = await permissions.require_project_access(
        session, principal, target_id, permissions.Role.EDITOR
    )
    # Moves out of one project run one after the other: their item locks cannot cross.
    await session.execute(
        select(func.pg_advisory_xact_lock(func.hashtextextended(f"memory-move:{source_id}", 0)))
    )
    selected = await _selection(session, principal, source, request)
    if not selected:
        return 0

    scope = permissions.access_scope_cte(principal, project_id=source_id)
    reachable = select(MemoryItem.id).join(scope, access.manageable(principal, scope))
    sources = await _tree_levels(session, selected, reachable)
    # Shared with other moves, exclusive with a removal: a purge decides what it deletes
    # after the move, or the move sees that it was asked for. Taken after the items, which
    # an import holds before it updates its connection.
    removing = await session.scalars(
        select(Connection.remove_requested_at)
        .where(
            Connection.id.in_(
                select(MemoryItem.connection_id).where(matches_ids(MemoryItem.id, sources))
            )
        )
        .order_by(Connection.id)
        .with_for_update(read=True)
    )
    if any(at is not None for at in removing):
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "memory.move_removing",
            "The connection of these imports is being removed with them",
        )
    await _keep_restricted_at_top(session, source.workspace_id, sources)
    if request.level_rank is not None:
        await ensure_level_exists(session, source.workspace_id, request.level_rank)
        for item_id, rank in sources.items():
            sources[item_id] = max(rank, request.level_rank)
    plan = await service.plan_sources_move(
        session, source.workspace_id, source_id, target_id, sources, {}
    )
    if plan.staying:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "memory.move_evidence",
            "The selection cannot move with all its evidence and access restrictions",
        )
    if await session.scalar(
        select(MemoryItem.id)
        .where(matches_ids(MemoryItem.id, plan.levels), MemoryItem.id.not_in(reachable))
        .limit(1)
    ):
        raise _no_access()
    levels = plan.levels
    permissions.ensure_can_assign_level(target, max(levels.values()))
    # A saved copy with a dependency must not expose text that moved out of its audience.
    # Ordinary citations are references and keep resolving by id under the reader's access.
    moved_ids = list(levels)
    if await session.scalar(
        select(
            exists().where(
                ~matches_ids(ContentDependency.target_id, levels),
                # A comment goes with the item it is on.
                ContentDependency.target_id.not_in(
                    select(Comment.id)
                    .join(CommentThread, CommentThread.id == Comment.thread_id)
                    .where(matches_ids(CommentThread.target_id, levels))
                ),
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
            status.HTTP_409_CONFLICT,
            "memory.move_dependency",
            "The move would separate saved content from its sources",
        )
    for item_id in await session.scalars(
        select(MemoryItem.id).where(
            matches_ids(MemoryItem.id, levels), dependencies.has_inputs_shown(MemoryItem.id)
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

    moved = await service.move_project_items(session, source_id, target_id, item_levels=levels)
    await _link_parents(session, target_id, moved)
    await service.publish_project_move(session, moved, source_id)
    await events.emit(
        session,
        "project.moved_imported_items",
        workspace_id=source.workspace_id,
        target_type="project",
        target_id=source_id,
        metadata={
            "target_project_id": target_id,
            "moved": len(moved),
            "item_ids": moved,
            "level_rank": request.level_rank,
        },
    )
    return len(moved)


async def _tree_levels(session, selected, reachable):
    """The selected roots and everything below them, at their levels, locked."""
    # A child whose parent was never imported is a root: it is linked to nothing stored.
    roots = set(
        await session.scalars(
            select(MemoryItem.id).where(
                matches_ids(MemoryItem.id, selected), MemoryItem.parent_id.is_(None)
            )
        )
    )
    ids = roots.union(await service._descendant_ids(session, roots))
    if not selected <= ids:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "memory.move_parent",
            "Select the top-level parent to move this item",
        )
    # One lock order for the whole tree.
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
        raise _no_access()
    if any(row.audience_id is not None for row in rows):
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "memory.move_private",
            "Items restricted to an audience must stay in their project",
        )
    # A descendant may have acquired a child while we waited for its row lock.
    if any(
        row.id not in roots and row.parent_id not in ids for row in rows
    ) or await session.scalar(
        select(
            exists().where(matches_ids(MemoryItem.parent_id, ids), ~matches_ids(MemoryItem.id, ids))
        )
    ):
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "memory.move_changed",
            "The item tree changed. Select the items again",
        )
    return {row.id: row.level_rank for row in rows}


async def _keep_restricted_at_top(session, workspace_id, sources):
    """Items their source restricts go at the current top level, with what derives from them:
    a level added above the one they had since the last import must not leave them below."""
    restricted = list(
        await session.scalars(
            select(RestrictedItem.item_id).where(matches_ids(RestrictedItem.item_id, sources))
        )
    )
    if not restricted:
        return
    top = await session.scalar(
        select(func.max(ConfidentialityLevel.rank)).where(
            ConfidentialityLevel.workspace_id == workspace_id
        )
    )
    for item_id in restricted:
        sources[item_id] = max(sources[item_id], top)


async def _link_parents(session, target_id, moved):
    """Link what waits for a parent in the destination, as an import links what arrives:
    a moved item to a parent already there, and an item there to a parent that moved in."""
    parent = aliased(MemoryItem)
    moved_parent = aliased(MemoryItem)
    await session.execute(
        update(MemoryItem)
        .where(
            MemoryItem.project_id == target_id,
            MemoryItem.parent_id.is_(None),
            MemoryItem.parent_external_id.is_not(None),
            MemoryItem.connection_id.is_not(None),
            or_(
                matches_ids(MemoryItem.id, moved),
                exists().where(
                    matches_ids(moved_parent.id, moved),
                    moved_parent.connection_id == MemoryItem.connection_id,
                    moved_parent.external_id == MemoryItem.parent_external_id,
                ),
            ),
        )
        .values(
            parent_id=select(parent.id)
            .where(
                parent.connection_id == MemoryItem.connection_id,
                parent.external_id == MemoryItem.parent_external_id,
                parent.project_id == target_id,
            )
            .scalar_subquery(),
            updated_at=MemoryItem.updated_at,
        )
        .execution_options(synchronize_session=False)
    )


def _other_workspace():
    return ApiError(
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "memory.move_workspace",
        "Imported items move only between projects of the same workspace",
    )


def _no_access():
    return ApiError(
        status.HTTP_403_FORBIDDEN,
        "memory.move_access",
        "Moving this selection requires access to every related item",
    )
