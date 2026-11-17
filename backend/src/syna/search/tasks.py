"""Background work of the search index (see ``syna.search.indexing``)."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from syna import jobs
from syna.search import indexing


@jobs.task(indexing.EMBED_TASK)
async def embed_pending(workspace_id: str) -> None:
    await indexing.embed_pending(uuid.UUID(workspace_id))


@jobs.task(indexing.INDEX_TASK)
async def index_stale(workspace_id: str | None = None) -> None:
    await indexing.drain_stale(uuid.UUID(workspace_id) if workspace_id else None)


@jobs.task(indexing.RECONCILE_TASK)
async def reconcile_embeddings(workspace_id: str) -> None:
    await indexing.reconcile_workspace(uuid.UUID(workspace_id))


@jobs.periodic("search.reconcile_all", cron="23 * * * *")
async def reconcile_all() -> None:
    """Catch model changes made in the environment, which emit no event."""
    await indexing.reconcile_all()


@jobs.sweeper("search.sweep_index")
async def sweep_index(session: AsyncSession) -> int:
    return await indexing.sweep(session)
