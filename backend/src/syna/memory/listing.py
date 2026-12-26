"""Selection shared by the Memory list and project-scoped bulk moves."""

from fastapi import status
from sqlalchemy import and_, func, select

from syna import permissions
from syna.errors import ApiError
from syna.memory import access
from syna.memory.models import MemoryItem, MemoryKind, ReviewStatus
from syna.memory.schemas import ItemFilters
from syna.search import service as search_service


async def search_page(session, principal, filters: ItemFilters):
    assert filters.q is not None
    if filters.review_status not in (None, ReviewStatus.APPROVED):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "memory.search_needs_approved",
            "Search only finds approved facts: look for the others without q",
        )
    return await search_service.search(
        session,
        principal,
        filters.q,
        workspace_ids=[filters.workspace_id] if filters.workspace_id else None,
        project_ids=[filters.project_id] if filters.project_id else None,
        filters=search_service.SearchFilters(
            kinds=(filters.kind,) if filters.kind else (),
            source_types=(filters.source_type,) if filters.source_type else (),
            author_user_id=filters.author_user_id,
            author=filters.author,
            since=filters.since,
            until=filters.until,
            verified_only=filters.verified is True,
            unverified_only=filters.verified is False,
            item_types=(filters.item_type,) if filters.item_type else (),
            parent_id=filters.parent_id,
            level_rank=filters.level_rank,
        ),
        limit=filters.limit,
        cursor=filters.cursor,
    )


def search_items(principal, filters: ItemFilters, hit_ids):
    stmt = access.readable_items(
        principal, project_id=filters.project_id, workspace_id=filters.workspace_id
    ).where(MemoryItem.id.in_(hit_ids))
    # Search has no label filter, so apply it to the hits under the current access rules.
    return (
        stmt.where(MemoryItem.labels.contains([filters.label]))
        if filters.label is not None
        else stmt
    )


def filtered_items(principal, filters: ItemFilters):
    scope = permissions.access_scope_cte(
        principal, workspace_id=filters.workspace_id, project_id=filters.project_id
    )
    if filters.review_status in (None, ReviewStatus.APPROVED):
        visible = access.readable(principal, scope)
    else:
        visible = and_(access.manageable(principal, scope), MemoryItem.trashed_at.is_(None))
    equal = {
        MemoryItem.kind: filters.kind,
        MemoryItem.source_type: filters.source_type,
        MemoryItem.item_type: filters.item_type,
        MemoryItem.author_user_id: filters.author_user_id,
        MemoryItem.parent_id: filters.parent_id,
        MemoryItem.review_status: filters.review_status,
        MemoryItem.level_rank: filters.level_rank,
    }
    stmt = (
        select(MemoryItem)
        .join(scope, visible)
        .where(
            ~access.emptied(),
            *(column == value for column, value in equal.items() if value is not None),
        )
    )
    if filters.author is not None:
        stmt = stmt.where(func.lower(MemoryItem.author_name) == filters.author.lower())
    if filters.verified is not None:
        stmt = stmt.where(
            MemoryItem.kind == MemoryKind.FACT, MemoryItem.verified.is_(filters.verified)
        )
    if filters.label is not None:
        stmt = stmt.where(MemoryItem.labels.contains([filters.label]))
    if filters.since is not None:
        stmt = stmt.where(MemoryItem.occurred_at >= filters.since)
    if filters.until is not None:
        stmt = stmt.where(MemoryItem.occurred_at < filters.until)
    return stmt
