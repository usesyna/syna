"""Search over REST, the index status of a workspace and its rebuild.

Results, facets and status counts are computed under the caller's access
scope; nothing tells how much is hidden.
"""

import asyncio
import uuid
from collections.abc import Coroutine
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions
from syna import status as status_sections
from syna.auth.principal import PrincipalDep
from syna.db import ONLY_READS, SessionDep
from syna.errors import ApiError
from syna.memory import access
from syna.memory.models import MemoryItem
from syna.permissions import Role, WorkspaceAccess, require_workspace_role
from syna.search import indexing, service
from syna.search.models import EmbeddingState, IndexedItem
from syna.search.schemas import (
    AllWorkspacesSearchParams,
    ReindexRequest,
    SearchIndexStatus,
    SearchPage,
    SearchParams,
    SuggestionOut,
    Suggestions,
    SuggestParams,
)
from syna.workspaces.models import Workspace

router = APIRouter(tags=["search"])

WorkspaceMember = Annotated[WorkspaceAccess, Depends(require_workspace_role())]
WorkspaceAdmin = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.ADMIN))]


async def _unless_abandoned[T](request: Request, work: Coroutine[Any, Any, T]) -> T:
    """What ``work`` returns, stopped when the client goes away first: the statement of a
    search nobody waits for would otherwise run to its end, holding its connection."""

    async def gone() -> None:
        while (await request.receive())["type"] != "http.disconnect":
            pass

    running, leaving = asyncio.create_task(work), asyncio.create_task(gone())
    try:
        await asyncio.wait((running, leaving), return_when=asyncio.FIRST_COMPLETED)
        if not running.done():
            # Nobody receives this: it only ends the request.
            raise ApiError(499, "request.abandoned", "The client closed the request")
        return running.result()
    finally:
        running.cancel()
        leaving.cancel()
        # Cancelling a query takes a round trip: the session closes after it.
        await asyncio.wait((running, leaving))


@router.get("/search", dependencies=ONLY_READS)
async def search_memory(
    request: Request,
    params: Annotated[AllWorkspacesSearchParams, Query()],
    principal: PrincipalDep,
    session: SessionDep,
) -> SearchPage:
    """Search everything the caller can read, in every workspace or the ones given.

    `mode` is `text` when no embedding model could be used: results then match
    words only. Results depend on the caller's access.
    """
    results = await _unless_abandoned(
        request,
        service.search(
            session,
            principal,
            params.q,
            workspace_ids=params.workspace_id,
            project_ids=params.project_id,
            filters=params.filters(),
            limit=params.limit,
            cursor=params.cursor,
            contradictions=True,
        ),
    )
    return SearchPage.of(results)


@router.get("/search/suggest")
async def suggest_memory(
    request: Request,
    params: Annotated[SuggestParams, Query()],
    principal: PrincipalDep,
    session: SessionDep,
) -> Suggestions:
    """Items whose title matches what is being typed, for pickers and the command palette.

    Fast and without a model: every typed word is matched as the beginning of a
    title word. Results depend on the caller's access.
    """
    suggestions = await _unless_abandoned(
        request,
        service.suggest(
            session,
            principal,
            params.q,
            workspace_ids=params.workspace_id,
            project_ids=params.project_id,
            kinds=params.kind,
            limit=params.limit,
        ),
    )
    return Suggestions(items=[SuggestionOut.of(suggestion) for suggestion in suggestions])


@router.get("/workspaces/{workspace_id}/search")
async def search_workspace(
    request: Request,
    workspace_id: uuid.UUID,
    _: WorkspaceMember,
    params: Annotated[SearchParams, Query()],
    principal: PrincipalDep,
    session: SessionDep,
) -> SearchPage:
    """Search one workspace. Results depend on the caller's access."""
    results = await _unless_abandoned(
        request,
        service.search(
            session,
            principal,
            params.q,
            workspace_ids=[workspace_id],
            project_ids=params.project_id,
            filters=params.filters(),
            limit=params.limit,
            cursor=params.cursor,
            contradictions=True,
        ),
    )
    return SearchPage.of(results)


@router.get("/workspaces/{workspace_id}/search/status")
async def get_search_status(
    workspace_id: uuid.UUID, _: WorkspaceAdmin, principal: PrincipalDep, session: SessionDep
) -> SearchIndexStatus:
    """Whether search understands meaning in this workspace, and how far indexing is.

    Counts cover active items the caller can read.
    """
    workspace = await session.get(Workspace, workspace_id)
    target = await indexing.current_model(session, workspace)
    scope = permissions.access_scope_cte(principal, workspace_id=workspace_id)
    readable_entries = (
        select(IndexedItem)
        .join(MemoryItem, MemoryItem.id == IndexedItem.item_id)
        .join(scope, access.readable(principal, scope))
        .subquery()
    )
    counts = dict(
        (
            await session.execute(
                select(readable_entries.c.embedding_state, func.count()).group_by(
                    readable_entries.c.embedding_state
                )
            )
        ).all()
    )
    last_error = await session.scalar(
        select(readable_entries.c.embedding_error)
        .where(readable_entries.c.embedding_error.is_not(None))
        .order_by(readable_entries.c.embedding_requested_at.desc())
        .limit(1)
    )
    return SearchIndexStatus(
        semantic="available" if target else "not_configured",
        model=target[0] if target else None,
        last_error=last_error,
        **{state.value: counts.get(state, 0) for state in EmbeddingState},
    )


@router.post("/workspaces/{workspace_id}/search/reindex", status_code=status.HTTP_202_ACCEPTED)
async def reindex_workspace(
    workspace_id: uuid.UUID, _: WorkspaceAdmin, payload: ReindexRequest, session: SessionDep
) -> None:
    """Rebuild the search index of the workspace in the background."""
    await indexing.request_reindex(session, workspace_id, embeddings=payload.embeddings)
    await events.emit(
        session,
        "search.reindex",
        workspace_id=workspace_id,
        target_type="workspace",
        target_id=workspace_id,
        metadata={"embeddings": payload.embeddings},
    )
    await session.commit()


# --- Status page of the instance admin --------------------------------------


def _minutes_since(moment: datetime | None) -> int:
    return int((datetime.now(UTC) - moment).total_seconds() // 60) if moment else 0


async def search_index_section(session: AsyncSession) -> dict[str, Any]:
    """Embedding backlog and failures across the instance, without any content."""
    pending_for_embedding = (IndexedItem.embedding_state == EmbeddingState.PENDING) & (
        indexing.active_embedding_item()
    )
    counts = dict(
        (
            await session.execute(
                select(IndexedItem.embedding_state, func.count())
                .where(IndexedItem.embedding_state != EmbeddingState.PENDING)
                .group_by(IndexedItem.embedding_state)
            )
        ).all()
    )
    pending, oldest = (
        await session.execute(
            select(func.count(), func.min(IndexedItem.embedding_requested_at))
            .join(MemoryItem, MemoryItem.id == IndexedItem.item_id)
            .where(pending_for_embedding)
        )
    ).one()
    failed = counts.get(EmbeddingState.FAILED, 0)
    errors = (
        await session.execute(
            select(IndexedItem.embedding_error, func.count())
            .join(MemoryItem, MemoryItem.id == IndexedItem.item_id)
            .where(
                or_(IndexedItem.embedding_state == EmbeddingState.FAILED, pending_for_embedding),
                IndexedItem.embedding_error.is_not(None),
            )
            .group_by(IndexedItem.embedding_error)
            .order_by(func.count().desc())
            .limit(5)
        )
    ).all()
    sentences = []
    if pending:
        sentences.append(
            f"{pending} item(s) wait for semantic indexing; the oldest for "
            f"{_minutes_since(oldest)} minute(s)."
        )
    if failed:
        sentences.append(
            f"{failed} item(s) could not be indexed for meaning; they are retried every hour "
            "and when the embedding model changes."
        )
    sentences += [f"{count} item(s): {message}" for message, count in errors]
    return {
        "pending": pending,
        "failed": failed,
        "embedded": counts.get(EmbeddingState.EMBEDDED, 0),
        "above_ceiling": counts.get(EmbeddingState.ABOVE_CEILING, 0),
        "not_configured": counts.get(EmbeddingState.NOT_CONFIGURED, 0),
        "oldest_pending_at": oldest.isoformat() if oldest else None,
        "errors": [{"message": message, "items": count} for message, count in errors],
        "summary": " ".join(sentences) or "Semantic indexing is up to date.",
    }


status_sections.register_section("search_index", search_index_section)
