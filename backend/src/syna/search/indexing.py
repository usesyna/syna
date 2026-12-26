"""Keeping the index in step with the memory.

Text: in the transaction of the change
--------------------------------------
:func:`on_memory_event` subscribes to the memory events that can change what
an item says or whether it may be embedded (create, update, restore, approve,
raise and lower level). It calls :func:`index_item` inside the transaction of
the change, so an item is found by full text as soon as it is committed and
the index can never be ahead of, or lost behind, a committed change. Chunks
whose title and text did not change keep their row and their vector.

Nothing is done for trash and purge: queries read ``trashed_at`` from the item,
and a purge deletes the chunks with the item (``ON DELETE CASCADE``).

The entry of an item (``search_indexed_items``) records the hash of what its
chunks were built from (the item's content hash, its summary and its labels, see
:func:`source_hash`) and the ``INDEX_VERSION``. The body is chunked; the
summary an automation wrote is one more chunk; the labels are part of every
chunk's text vector. Whatever bypasses the events
(a bulk SQL update, a failure of the subscriber, a new version) is caught by
:func:`sweep`, which rebuilds the entries that disagree with their item.

Embeddings: in the worker
-------------------------
The entry carries ``embedding_state``. An item whose level is within the
workspace's external processing ceiling, in a workspace with an embedding
model, becomes ``pending`` and the job ``search.embed_pending`` of its
workspace is enqueued (at most one waits per workspace). The job embeds the
chunks that have no vector of the current model, batch after batch, through
``syna.llm.embed`` (which records the usage), and sets ``embedded``. Above the
ceiling an item is ``above_ceiling``: its text is never sent and the vectors it
may have had are dropped. Once the vectors of an item are written,
``memory_item.embed`` is emitted (not audited) in that transaction. The job
sends one provider request at a time and checks each just before it leaves: it
reads the ceiling and the items again and keeps those rows locked until the
provider answers, so a raise, a trash or a lower ceiling waits for the request
in flight (at most ``REQUEST_TIMEOUT_SECONDS``) and stops whatever was not sent
yet. The request
and the writing of its vectors never wait for a lock a change holds (the
request is tried again a moment later, the entry is left for the next batch),
so a change never ends in a deadlock with them. Retryable
provider errors are retried with backoff by the job, then by the sweeper; a
refusal that retrying cannot fix (a rejected key) sets ``failed`` with the
reason, retried hourly or when the model changes.

Same model
----------
A query compares vectors of the workspace's current model and dimensions only.
:func:`reconcile_embeddings` runs when the embedding model or the ceiling of a
workspace changes, and hourly for changes made in the environment: entries
with vectors of another model become ``pending`` again. Until they are
re-embedded, search uses full text plus what already has current vectors.
"""

import asyncio
import hashlib
import logging
import time
import uuid
from datetime import timedelta

from psycopg.errors import LockNotAvailable
from sqlalchemy import (
    ColumnElement,
    Select,
    and_,
    case,
    delete,
    exists,
    func,
    insert,
    literal,
    or_,
    select,
    update,
)
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from syna import derived, events, jobs, llm, permissions
from syna.db import SessionLocal
from syna.llm import config as llm_config
from syna.llm import providers as llm_providers
from syna.llm import settings as llm_settings
from syna.memory.access import CONVERSATION_SOURCE_TYPE
from syna.memory.models import MemoryItem
from syna.search.models import EmbeddingState, IndexedItem, MemoryChunk
from syna.search.text import chunk_hash, chunk_text, document_vector, embedding_input
from syna.workspaces.models import Project, Workspace
from syna.workspaces.settings import get_settings

logger = logging.getLogger("syna.search")

# Bump when chunking or text analysis changes: older entries are rebuilt.
# 2: the summary and the labels are indexed.
INDEX_VERSION = 2

EMBED_TASK = "search.embed_pending"
INDEX_TASK = "search.index_stale"
RECONCILE_TASK = "search.reconcile_embeddings"

ITEMS_PER_BATCH = 32
CHUNKS_PER_BATCH = 256
# A job hands over to a fresh one after this long, so one workspace cannot hold a worker.
JOB_BUDGET_SECONDS = 60
# The items of a request stay locked while it is in flight: a change of their
# level waits for it, never longer than this.
REQUEST_TIMEOUT_SECONDS = 30
# A request that found its items locked by a change is tried again after this long.
BUSY_RETRY_SECONDS = 0.5
SWEEP_LIMIT = 200
# Pending this long means its job was lost or gave up.
PENDING_GRACE = timedelta(minutes=10)
FAILED_RETRY_AFTER = timedelta(hours=1)

MEMORY_ACTIONS = frozenset(
    f"memory_item.{verb}"
    for verb in ("create", "update", "restore", "approve", "raise_level", "lower_level")
)
WORKSPACE_ACTIONS = frozenset({"workspace.change_models", "workspace.change_settings"})


# --- Model and ceiling of a workspace --------------------------------------


async def current_model(session: AsyncSession, workspace: Workspace) -> tuple[str, int] | None:
    """The embedding model and dimensions of a workspace, or None without one."""
    try:
        model_config = await llm_settings.resolve(session, workspace, "embedding")
    except llm.NotConfigured:
        return None
    return model_config.model, llm_config.embedding_dimensions()


def ceiling_of(workspace: Workspace) -> int | None:
    return get_settings(workspace).external_processing_max_rank


def _above(level_rank: int, ceiling: int | None) -> bool:
    return ceiling is not None and level_rank > ceiling


# --- Text -------------------------------------------------------------------


# Between the summary and the labels in :func:`source_hash`.
_LABELS_MARK = "\x1f"


def source_hash(item: MemoryItem) -> str:
    """What the chunks are built from: the item's content hash, its summary and its labels.

    Labels an automation assigns leave the content hash alone, so they count here
    for the index to pick them up at once; without labels the hash is as before.
    """
    labels = f"{_LABELS_MARK}{' '.join(item.labels)}" if item.labels else ""
    return hashlib.sha256(f"{item.content_hash}{item.summary or ''}{labels}".encode()).hexdigest()


def _source_hash_sql() -> ColumnElement[str]:
    """:func:`source_hash` computed by the database, for the sweeper."""
    labels = case(
        (
            func.cardinality(MemoryItem.labels) > 0,
            literal(_LABELS_MARK).concat(func.array_to_string(MemoryItem.labels, " ")),
        ),
        else_="",
    )
    text = MemoryItem.content_hash.concat(func.coalesce(MemoryItem.summary, "")).concat(labels)
    return func.encode(func.sha256(func.convert_to(text, "UTF8")), "hex")


def _pieces(item: MemoryItem) -> list[str]:
    """The body in chunks, then the summary an automation wrote, as a chunk of its own."""
    if item.source_type == CONVERSATION_SOURCE_TYPE and not item.body:
        # Its messages are found in their threads (``memory.access.emptied``).
        return []
    pieces = chunk_text(item.body)
    summary = (item.summary or "").strip()
    return [*pieces, summary] if summary else pieces


async def _rebuild_chunks(session: AsyncSession, item: MemoryItem, *, refresh: bool) -> None:
    """Make the chunks match the item; unchanged chunks keep their row and vector."""
    title = item.title or ""
    labels = " ".join(item.labels or ())
    reusable: dict[str, list[uuid.UUID]] = {}
    for chunk_id, digest in await session.execute(
        select(MemoryChunk.id, MemoryChunk.content_hash).where(MemoryChunk.item_id == item.id)
    ):
        reusable.setdefault(digest, []).append(chunk_id)
    new_rows = []
    for ordinal, body in enumerate(_pieces(item)):
        digest = chunk_hash(title, body, labels)
        if reusable.get(digest):
            values: dict = {"ordinal": ordinal}
            if refresh:
                values["search_vector"] = document_vector(title, body, labels)
            await session.execute(
                update(MemoryChunk).where(MemoryChunk.id == reusable[digest].pop()).values(values)
            )
            continue
        new_rows.append(
            {
                "item_id": item.id,
                "ordinal": ordinal,
                "body": body,
                "content_hash": digest,
                "search_vector": document_vector(title, body, labels),
            }
        )
    leftover = [chunk_id for ids in reusable.values() for chunk_id in ids]
    if leftover:
        await session.execute(delete(MemoryChunk).where(MemoryChunk.id.in_(leftover)))
    if new_rows:
        await session.execute(insert(MemoryChunk).values(new_rows))


def _mark_pending(entry: IndexedItem) -> None:
    entry.embedding_state = EmbeddingState.PENDING
    entry.embedding_requested_at = func.now()
    entry.embedding_attempts = 0
    entry.embedding_error = None


async def _clear_vectors(session: AsyncSession, item_ids: Select | list[uuid.UUID]) -> None:
    await session.execute(
        update(MemoryChunk)
        .where(MemoryChunk.item_id.in_(item_ids), MemoryChunk.embedding_model.is_not(None))
        .values(embedding=None, embedding_model=None, embedding_dimensions=None)
    )


async def enqueue_embedding(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    await jobs.enqueue(
        session,
        EMBED_TASK,
        workspace_id=workspace_id,
        idempotency_key=f"{EMBED_TASK}:{workspace_id}",
    )


async def _plan_embedding(
    session: AsyncSession, item: MemoryItem, entry: IndexedItem, *, rebuilt: bool
) -> None:
    workspace = await session.get(Workspace, item.workspace_id)
    if _above(item.level_rank, ceiling_of(workspace)):
        if entry.embedding_state is not EmbeddingState.ABOVE_CEILING:
            await _clear_vectors(session, [item.id])
        entry.embedding_state = EmbeddingState.ABOVE_CEILING
        entry.embedding_error = None
        return
    if await current_model(session, workspace) is None:
        if rebuilt or entry.embedding_state is not EmbeddingState.EMBEDDED:
            entry.embedding_state = EmbeddingState.NOT_CONFIGURED
            entry.embedding_error = None
        return
    if rebuilt or entry.embedding_state in (
        EmbeddingState.NOT_CONFIGURED,
        EmbeddingState.ABOVE_CEILING,
    ):
        _mark_pending(entry)
    if entry.embedding_state is EmbeddingState.PENDING and item.trashed_at is None:
        await enqueue_embedding(session, item.workspace_id)


async def index_item(session: AsyncSession, item_id: uuid.UUID) -> None:
    """Bring the index of one item in line with it. Idempotent; the caller commits."""
    item = await session.scalar(
        select(MemoryItem).where(MemoryItem.id == item_id).with_for_update()
    )
    if item is None:
        return
    entry = await session.scalar(
        select(IndexedItem).where(IndexedItem.item_id == item_id).with_for_update()
    )
    stale = (
        entry is None
        or entry.content_hash != source_hash(item)
        or entry.index_version != INDEX_VERSION
    )
    if stale:
        await _rebuild_chunks(
            session, item, refresh=entry is None or entry.index_version != INDEX_VERSION
        )
        if entry is None:
            entry = IndexedItem(item_id=item.id, embedding_state=EmbeddingState.PENDING)
            session.add(entry)
        entry.content_hash = source_hash(item)
        entry.index_version = INDEX_VERSION
    await _plan_embedding(session, item, entry, rebuilt=stale)
    await session.flush()


async def on_memory_event(session: AsyncSession, event: events.Event) -> None:
    """Subscriber: index the item in the transaction of its change.

    A failure here never fails the change: it is logged, and the sweeper
    repairs the entry later. Until then the item has no chunks: chunks of its
    previous text never stay searchable beside its new one.
    """
    if event.target_id is None:
        return
    item_id = uuid.UUID(event.target_id)
    # The change's own pending writes must not end up inside the savepoint below.
    await session.flush()
    try:
        async with session.begin_nested():
            await index_item(session, item_id)
    except Exception:
        logger.exception("Could not index memory item %s; the sweeper will retry", item_id)
        # Without an entry, the sweeper rebuilds the chunks.
        await session.execute(delete(MemoryChunk).where(MemoryChunk.item_id == item_id))
        await session.execute(delete(IndexedItem).where(IndexedItem.item_id == item_id))


async def on_workspace_event(session: AsyncSession, event: events.Event) -> None:
    """Subscriber: a new embedding model or ceiling means reconciling the workspace."""
    if event.workspace_id is None:
        return
    if event.action == "workspace.change_models":
        relevant = event.metadata.get("slot") == "embedding"
    else:
        relevant = "external_processing_max_rank" in event.metadata.get("changes", {})
    if relevant:
        await _enqueue_reconcile(session, event.workspace_id)


async def _enqueue_reconcile(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    await jobs.enqueue(
        session,
        RECONCILE_TASK,
        workspace_id=workspace_id,
        idempotency_key=f"{RECONCILE_TASK}:{workspace_id}",
    )


def _stale_items(workspace_id: uuid.UUID | None, limit: int) -> Select:
    """Items whose entry is missing or disagrees with them, locked; locked rows are skipped."""
    stmt = (
        select(MemoryItem.id)
        .outerjoin(IndexedItem, IndexedItem.item_id == MemoryItem.id)
        .where(
            or_(
                IndexedItem.id.is_(None),
                IndexedItem.content_hash != _source_hash_sql(),
                IndexedItem.index_version != INDEX_VERSION,
            )
        )
        .order_by(MemoryItem.updated_at, MemoryItem.id)
        .limit(limit)
        .with_for_update(of=MemoryItem, skip_locked=True)
    )
    if workspace_id is not None:
        stmt = stmt.where(MemoryItem.workspace_id == workspace_id)
    return stmt


async def index_stale(session: AsyncSession, *, workspace_id: uuid.UUID | None, limit: int) -> int:
    """Rebuild up to ``limit`` stale entries. Returns how many; the caller commits."""
    item_ids = list(await session.scalars(_stale_items(workspace_id, limit)))
    for item_id in item_ids:
        await index_item(session, item_id)
    return len(item_ids)


async def drain_stale(workspace_id: uuid.UUID | None) -> None:
    """Rebuild every stale entry (of one workspace or all), in batches; hand over when long."""
    deadline = time.monotonic() + JOB_BUDGET_SECONDS
    while time.monotonic() < deadline:
        async with SessionLocal() as session:
            done = await index_stale(session, workspace_id=workspace_id, limit=SWEEP_LIMIT)
            await session.commit()
        if done < SWEEP_LIMIT:
            return
    async with SessionLocal() as session:
        await enqueue_reindex(session, workspace_id)
        await session.commit()


async def enqueue_reindex(session: AsyncSession, workspace_id: uuid.UUID | None) -> None:
    key = f"{INDEX_TASK}:{workspace_id or 'all'}"
    await jobs.enqueue(session, INDEX_TASK, workspace_id=workspace_id, idempotency_key=key)


async def request_reindex(
    session: AsyncSession, workspace_id: uuid.UUID | None = None, *, embeddings: bool = False
) -> None:
    """Rebuild the index of a workspace (or of the instance) in the worker.

    With ``embeddings``, vectors are dropped and computed again; otherwise the
    chunks that do not change keep theirs. The caller commits.
    """
    items = select(MemoryItem.id)
    if workspace_id is not None:
        items = items.where(MemoryItem.workspace_id == workspace_id)
    await session.execute(
        update(IndexedItem).where(IndexedItem.item_id.in_(items)).values(index_version=0)
    )
    if embeddings:
        await _clear_vectors(session, items)
    await enqueue_reindex(session, workspace_id)


# --- Embeddings -------------------------------------------------------------


class _Busy(Exception):
    """Rows a request must lock are held by a change in progress."""


async def _set_state(
    session: AsyncSession, entry_ids: list[uuid.UUID], state: EmbeddingState, **values: object
) -> None:
    if entry_ids:
        await session.execute(
            update(IndexedItem)
            .where(IndexedItem.id.in_(entry_ids))
            .values(embedding_state=state, **values)
        )


def _active_item():
    return permissions.active_project(MemoryItem.project_id) & derived.active_item(MemoryItem.id)


def active_embedding_item() -> ColumnElement[bool]:
    """Whether an item and its inputs are active for the embedding worker."""
    return MemoryItem.trashed_at.is_(None) & _active_item()


def embedded_as_it_reads() -> ColumnElement[bool]:
    """Whether every vector of an item is that of its text as it reads now: an item
    edited since is not, until its chunks are built and embedded again."""
    return (
        select(IndexedItem.id)
        .where(
            IndexedItem.item_id == MemoryItem.id,
            IndexedItem.content_hash == _source_hash_sql(),
            IndexedItem.index_version == INDEX_VERSION,
            IndexedItem.embedding_state == EmbeddingState.EMBEDDED,
        )
        .exists()
    )


async def _resume_embeddings(session: AsyncSession, event: events.Event) -> None:
    if event.workspace_id is None:
        return
    await _enqueue_reconcile(session, event.workspace_id)
    if await session.scalar(_pending_of(event.workspace_id).limit(1)):
        await enqueue_embedding(session, event.workspace_id)


events.subscribe(_resume_embeddings, actions=("workspace.restore", "project.restore"))


def _pending_of(workspace_id: uuid.UUID) -> Select:
    return (
        select(IndexedItem.id)
        .join(MemoryItem, MemoryItem.id == IndexedItem.item_id)
        .where(
            MemoryItem.workspace_id == workspace_id,
            active_embedding_item(),
            IndexedItem.embedding_state == EmbeddingState.PENDING,
        )
    )


def _free(entry_ids: Select | list[uuid.UUID]) -> Select:
    """Those of the given entries that no change is updating, locked in id order.

    The job never waits for an entry: a change of level holds it while taking
    its other rows in its own order. What is skipped is left to that change,
    or to the next batch.
    """
    return (
        select(IndexedItem.id, IndexedItem.item_id)
        .where(IndexedItem.id.in_(entry_ids))
        .order_by(IndexedItem.id)
        .with_for_update(skip_locked=True)
    )


async def _free_entries(
    session: AsyncSession, entry_ids: list[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """Lock the entries of :func:`_free` and return the item of each."""
    return {row.id: row.item_id for row in await session.execute(_free(entry_ids))}


async def _put_above_ceiling(session: AsyncSession, entry_ids: list[uuid.UUID]) -> bool:
    """Drop the vectors of the items of these entries, then mark them above the ceiling.

    Returns whether some were left for the next batch: the entries a change is
    updating, and the items one of whose vectors a change holds. The chunks are
    never waited for either: a purge deletes the chunks of an item before its
    entry, and would wait for the entry held here while this waited for them.
    An item left out keeps its state with its vectors: it is marked only once
    they are gone.
    """
    free = await _free_entries(session, entry_ids)
    # No vector is added meanwhile: the job writes them holding the entry.
    with_vector = (
        await session.execute(
            select(MemoryChunk.id, MemoryChunk.item_id).where(
                MemoryChunk.item_id.in_(list(free.values())),
                MemoryChunk.embedding_model.is_not(None),
            )
        )
    ).all()
    free_chunks = set(
        await session.scalars(
            select(MemoryChunk.id)
            .where(MemoryChunk.id.in_([chunk.id for chunk in with_vector]))
            .with_for_update(skip_locked=True)
        )
    )
    held = {chunk.item_id for chunk in with_vector if chunk.id not in free_chunks}
    done = {entry_id: item_id for entry_id, item_id in free.items() if item_id not in held}
    await _clear_vectors(session, list(done.values()))
    await _set_state(session, list(done), EmbeddingState.ABOVE_CEILING, embedding_error=None)
    return len(done) < len(entry_ids)


async def _set_all_pending(
    session: AsyncSession, workspace_id: uuid.UUID, state: EmbeddingState, error: str | None
) -> None:
    free = _free(_pending_of(workspace_id)).with_only_columns(IndexedItem.id)
    await session.execute(
        update(IndexedItem)
        .where(IndexedItem.id.in_(free))
        .values(embedding_state=state, embedding_error=error, embedding_requested_at=func.now())
    )


async def _embed_request(
    workspace_id: uuid.UUID, chunks: list, model: str, dimensions: int
) -> dict[uuid.UUID, tuple[list[float] | None, str, int]]:
    """Embed chunks in one provider request: vector, model and dimensions of each chunk sent.

    The workspace and the items are read again and locked (``FOR SHARE``) until
    the provider has answered. A level change, a trash or a new ceiling updates
    those rows, so it waits for the request in flight, and the request carries
    only what may be sent at that moment. Chunks of items that may no longer be
    sent, or that are gone, are missing from the result.

    The locks are never waited for: a change in progress holds some of those
    rows and may be about to wait for others the request would hold. The
    request raises :class:`_Busy` instead, without sending anything.
    """
    async with SessionLocal() as session:
        try:
            workspace = await session.scalar(
                select(Workspace)
                .where(Workspace.id == workspace_id)
                .with_for_update(read=True, nowait=True)
            )
            if workspace is None or workspace.trashed_at is not None:
                return {}
            ids = {chunk.item_id for chunk in chunks}
            projects = (
                select(MemoryItem.project_id)
                .where(MemoryItem.id.in_(ids))
                .union(
                    select(derived.item_inputs.c.project_id).where(
                        derived.item_inputs.c.item_id.in_(ids)
                    )
                )
            )
            await session.execute(
                select(Project.id)
                .where(Project.id.in_(projects))
                .order_by(Project.id)
                .with_for_update(read=True, nowait=True)
            )
            ceiling = ceiling_of(workspace)
            items = {
                row.id: row
                for row in await session.execute(
                    select(MemoryItem.id, MemoryItem.title, MemoryItem.level_rank)
                    .where(
                        MemoryItem.id.in_(ids),
                        active_embedding_item(),
                    )
                    .order_by(MemoryItem.id)
                    .with_for_update(read=True, nowait=True)
                )
                if not _above(row.level_rank, ceiling)
            }
        except OperationalError as error:
            if isinstance(error.orig, LockNotAvailable):
                raise _Busy from None
            raise
        # Read after the locks: the chunks as they are now.
        rows = await session.execute(
            select(MemoryChunk.id, MemoryChunk.item_id, MemoryChunk.body).where(
                MemoryChunk.id.in_([chunk.id for chunk in chunks]),
                MemoryChunk.item_id.in_(list(items)),
            )
        )
        received: dict[uuid.UUID, tuple[list[float] | None, str, int]] = {}
        texts, targets, levels = [], [], []
        for row in rows:
            text = embedding_input(items[row.item_id].title or "", row.body)
            if text:
                texts.append(text)
                targets.append(row.id)
                levels.append(items[row.item_id].level_rank)
            else:
                received[row.id] = (None, model, dimensions)
        if texts:
            try:
                async with asyncio.timeout(REQUEST_TIMEOUT_SECONDS):
                    result = await llm.embed(
                        texts,
                        feature="search.index",
                        max_level_rank=max(levels),
                        workspace_id=workspace_id,
                    )
            except TimeoutError:
                raise llm.ProviderError(
                    "The provider did not answer in time", retryable=True
                ) from None
            for chunk_id, vector in zip(targets, result.vectors, strict=True):
                received[chunk_id] = (vector, result.model, result.dimensions)
        await session.commit()
    return received


async def _active_entries(
    session: AsyncSession, workspace_id: uuid.UUID, entry_ids: list[uuid.UUID]
) -> list[uuid.UUID]:
    if not await permissions.lock_active_tenancy(session, workspace_id, None):
        return []
    return list(
        await session.scalars(_pending_of(workspace_id).where(IndexedItem.id.in_(entry_ids)))
    )


async def _embed_batch(workspace_id: uuid.UUID) -> bool:
    """Embed one batch of pending items of a workspace. False when nothing is left."""
    async with SessionLocal() as session:
        if not await permissions.lock_active_tenancy(session, workspace_id, None):
            return False
        workspace = await session.get_one(Workspace, workspace_id)
        target = await current_model(session, workspace)
        ceiling = ceiling_of(workspace)
        rows = (
            await session.execute(
                select(
                    IndexedItem.id,
                    IndexedItem.content_hash,
                    MemoryItem.id.label("item_id"),
                    MemoryItem.level_rank,
                )
                .join(MemoryItem, MemoryItem.id == IndexedItem.item_id)
                .where(
                    MemoryItem.workspace_id == workspace_id,
                    active_embedding_item(),
                    IndexedItem.embedding_state == EmbeddingState.PENDING,
                )
                .order_by(IndexedItem.embedding_requested_at, IndexedItem.id)
                .limit(ITEMS_PER_BATCH)
            )
        ).all()
        if not rows:
            return False
        if target is None:
            await _set_all_pending(session, workspace_id, EmbeddingState.NOT_CONFIGURED, None)
            await session.commit()
            return False
        model, dimensions = target
        above = [row.id for row in rows if _above(row.level_rank, ceiling)]
        # What a change is updating waits for the next batch, after a pause.
        busy = bool(above) and await _put_above_ceiling(session, above)
        eligible = {row.item_id: row for row in rows if not _above(row.level_rank, ceiling)}
        chunks = (
            await session.execute(
                select(MemoryChunk.id, MemoryChunk.item_id)
                .where(
                    MemoryChunk.item_id.in_(list(eligible)),
                    or_(
                        MemoryChunk.embedding_model.is_distinct_from(model),
                        MemoryChunk.embedding_dimensions.is_distinct_from(dimensions),
                    ),
                )
                .order_by(MemoryChunk.item_id, MemoryChunk.ordinal)
            )
        ).all()
        # Whole items only, as many as fit in a batch (at least one).
        by_item: dict[uuid.UUID, list] = {item_id: [] for item_id in eligible}
        for chunk in chunks:
            by_item[chunk.item_id].append(chunk)
        batch: dict[uuid.UUID, list] = {}
        size = 0
        for item_id, item_chunks in by_item.items():
            if batch and size + len(item_chunks) > CHUNKS_PER_BATCH:
                break
            batch[item_id] = item_chunks
            size += len(item_chunks)
        await session.commit()

    entry_ids = [eligible[item_id].id for item_id in batch]
    pending = [chunk for item_chunks in batch.values() for chunk in item_chunks]
    received: dict[uuid.UUID, tuple[list[float] | None, str, int]] = {}
    # One provider request at a time, each checked just before it leaves.
    per_request = llm_providers.EMBEDDING_BATCH_SIZE
    for start in range(0, len(pending), per_request):
        try:
            received |= await _embed_request(
                workspace_id, pending[start : start + per_request], model, dimensions
            )
        except _Busy:
            # A change of these items goes first; what was not sent stays pending.
            busy = True
            break
        except llm.NotConfigured:
            async with SessionLocal() as session:
                if await _active_entries(session, workspace_id, entry_ids):
                    await _set_all_pending(
                        session, workspace_id, EmbeddingState.NOT_CONFIGURED, None
                    )
                await session.commit()
            return False
        except llm.CeilingExceeded:
            async with SessionLocal() as session:
                active = await _active_entries(session, workspace_id, entry_ids)
                left = await _put_above_ceiling(session, active)
                await session.commit()
            if left:
                await asyncio.sleep(BUSY_RETRY_SECONDS)
            return True
        except llm.ProviderError as error:
            async with SessionLocal() as session:
                active = await _active_entries(session, workspace_id, entry_ids)
                if not active:
                    return True
                free = await _free_entries(session, active)
                await session.execute(
                    update(IndexedItem)
                    .where(IndexedItem.id.in_(list(free)))
                    .values(
                        embedding_attempts=IndexedItem.embedding_attempts + 1,
                        embedding_error=str(error),
                        embedding_requested_at=func.now(),
                    )
                )
                if not error.retryable:
                    await _set_all_pending(session, workspace_id, EmbeddingState.FAILED, str(error))
                await session.commit()
            if error.retryable:
                raise
            return False

    async with SessionLocal() as session:
        entry_ids = await _active_entries(session, workspace_id, entry_ids)
        # Entries a change is updating are left for the next batch, never waited for.
        current = {
            entry.id: entry
            for entry in await session.scalars(
                select(IndexedItem)
                .where(IndexedItem.id.in_(entry_ids))
                .with_for_update(skip_locked=True)
            )
        }
        # The chunks are never waited for either: a purge deletes the chunks of an item
        # before its entry, and would wait for the entry held here while this waited for them.
        free_chunks = set(
            await session.scalars(
                select(MemoryChunk.id)
                .where(MemoryChunk.id.in_(list(received)))
                .with_for_update(skip_locked=True)
            )
        )
        written = set()
        for item_id in batch:
            entry = current.get(eligible[item_id].id)
            # Changed meanwhile, or not sent in full: its new chunks wait for the next batch.
            if (
                entry is None
                or entry.embedding_state is not EmbeddingState.PENDING
                or entry.content_hash != eligible[item_id].content_hash
                or any(chunk.id not in received for chunk in batch[item_id])
            ):
                continue
            if any(chunk.id not in free_chunks for chunk in batch[item_id]):
                busy = True
                continue
            written.add(item_id)
            entry.embedding_state = EmbeddingState.EMBEDDED
            entry.embedding_error = None
            entry.embedding_attempts = 0
        for item_id in written:
            for chunk in batch[item_id]:
                vector, chunk_model, chunk_dimensions = received[chunk.id]
                await session.execute(
                    update(MemoryChunk)
                    .where(MemoryChunk.id == chunk.id)
                    .values(
                        embedding=vector,
                        embedding_model=chunk_model,
                        embedding_dimensions=chunk_dimensions,
                    )
                )
        # A signal for what compares items by their vectors, in this transaction.
        for item_id, kind in await session.execute(
            select(MemoryItem.id, MemoryItem.kind).where(MemoryItem.id.in_(written))
        ):
            await events.emit(
                session,
                "memory_item.embed",
                workspace_id=workspace_id,
                target_type="memory_item",
                target_id=item_id,
                metadata={"kind": kind},
                audit=False,
            )
        await session.commit()
    if busy:
        await asyncio.sleep(BUSY_RETRY_SECONDS)
    return True


async def embed_pending(workspace_id: uuid.UUID) -> None:
    """The job of a workspace: embed its pending items, then hand over if some remain."""
    deadline = time.monotonic() + JOB_BUDGET_SECONDS
    while time.monotonic() < deadline:
        if not await _embed_batch(workspace_id):
            return
    async with SessionLocal() as session:
        await enqueue_embedding(session, workspace_id)
        await session.commit()


async def reconcile_embeddings(session: AsyncSession, workspace_id: uuid.UUID) -> bool:
    """Align the embedding states of a workspace with its model and ceiling. The caller commits.

    Above the ceiling, the rows of an item are taken in the order of a change:
    the item, its entry, its chunks. An item a change holds is never waited for
    (that change may be about to wait for rows held here): it keeps its state
    with its vectors, and the result says that some were left, to reconcile
    again once the caller has committed.
    """
    if not await permissions.lock_active_tenancy(session, workspace_id, None):
        return False
    workspace = await session.get_one(Workspace, workspace_id)
    ceiling = ceiling_of(workspace)
    target = await current_model(session, workspace)
    in_workspace = (MemoryItem.workspace_id == workspace_id) & _active_item()
    left = False
    if ceiling is not None:
        # Above the ceiling with a vector, or not marked so.
        unaligned = select(MemoryItem.id).where(
            in_workspace,
            MemoryItem.level_rank > ceiling,
            or_(
                exists().where(
                    MemoryChunk.item_id == MemoryItem.id, MemoryChunk.embedding_model.is_not(None)
                ),
                exists().where(
                    IndexedItem.item_id == MemoryItem.id,
                    IndexedItem.embedding_state != EmbeddingState.ABOVE_CEILING,
                ),
            ),
        )
        free = unaligned.order_by(MemoryItem.id).limit(SWEEP_LIMIT)
        while item_ids := list(
            await session.scalars(free.with_for_update(read=True, skip_locked=True))
        ):
            await session.execute(
                update(IndexedItem)
                .where(
                    IndexedItem.item_id.in_(item_ids),
                    IndexedItem.embedding_state != EmbeddingState.ABOVE_CEILING,
                )
                .values(embedding_state=EmbeddingState.ABOVE_CEILING, embedding_error=None)
            )
            await _clear_vectors(session, item_ids)
        left = bool(await session.scalar(select(unaligned.exists())))
    within = select(MemoryItem.id).where(in_workspace)
    if ceiling is not None:
        within = within.where(MemoryItem.level_rank <= ceiling)
    if target is None:
        await session.execute(
            update(IndexedItem)
            .where(
                IndexedItem.item_id.in_(within),
                IndexedItem.embedding_state.in_(
                    [EmbeddingState.PENDING, EmbeddingState.FAILED, EmbeddingState.ABOVE_CEILING]
                ),
            )
            .values(embedding_state=EmbeddingState.NOT_CONFIGURED, embedding_error=None)
        )
        return left
    model, dimensions = target
    outdated = exists().where(
        MemoryChunk.item_id == IndexedItem.item_id,
        or_(
            MemoryChunk.embedding_model.is_distinct_from(model),
            MemoryChunk.embedding_dimensions.is_distinct_from(dimensions),
        ),
    )
    marked = await session.execute(
        update(IndexedItem)
        .where(
            IndexedItem.item_id.in_(within),
            or_(
                IndexedItem.embedding_state.in_(
                    [
                        EmbeddingState.NOT_CONFIGURED,
                        EmbeddingState.ABOVE_CEILING,
                        EmbeddingState.FAILED,
                    ]
                ),
                and_(IndexedItem.embedding_state == EmbeddingState.EMBEDDED, outdated),
            ),
        )
        .values(
            embedding_state=EmbeddingState.PENDING,
            embedding_requested_at=func.now(),
            embedding_attempts=0,
            embedding_error=None,
        )
    )
    pending = marked.rowcount or await session.scalar(select(exists(_pending_of(workspace_id))))
    if pending:
        await enqueue_embedding(session, workspace_id)
    return left


async def reconcile_workspace(workspace_id: uuid.UUID) -> None:
    """The job of a workspace whose model or ceiling changed: reconcile it, again while a
    change holds items above the ceiling, then hand over if some remain."""
    deadline = time.monotonic() + JOB_BUDGET_SECONDS
    while time.monotonic() < deadline:
        async with SessionLocal() as session:
            left = await reconcile_embeddings(session, workspace_id)
            await session.commit()
        if not left:
            return
        await asyncio.sleep(BUSY_RETRY_SECONDS)
    async with SessionLocal() as session:
        await _enqueue_reconcile(session, workspace_id)
        await session.commit()


async def reconcile_all() -> None:
    """Reconcile every workspace that has indexed items, each in its own transaction."""
    async with SessionLocal() as session:
        workspace_ids = list(
            await session.scalars(
                select(MemoryItem.workspace_id)
                .join(IndexedItem, IndexedItem.item_id == MemoryItem.id)
                .distinct()
            )
        )
    for workspace_id in workspace_ids:
        async with SessionLocal() as session:
            if await reconcile_embeddings(session, workspace_id):
                await _enqueue_reconcile(session, workspace_id)
            await session.commit()


async def sweep(session: AsyncSession) -> int:
    """Repair what the events missed and re-enqueue embeddings whose job was lost."""
    repaired = await index_stale(session, workspace_id=None, limit=SWEEP_LIMIT)
    retried = await session.scalars(
        update(IndexedItem)
        .where(
            IndexedItem.item_id == MemoryItem.id,
            IndexedItem.embedding_state == EmbeddingState.FAILED,
            _active_item(),
            IndexedItem.embedding_requested_at < func.now() - FAILED_RETRY_AFTER,
        )
        .values(embedding_state=EmbeddingState.PENDING, embedding_requested_at=func.now())
        .returning(MemoryItem.workspace_id)
    )
    workspaces = set(retried.all())
    lost = (
        select(MemoryItem.workspace_id)
        .join(IndexedItem, IndexedItem.item_id == MemoryItem.id)
        .where(
            active_embedding_item(),
            IndexedItem.embedding_state == EmbeddingState.PENDING,
            IndexedItem.embedding_requested_at < func.now() - PENDING_GRACE,
        )
    )
    workspaces |= set(await session.scalars(lost.distinct()))
    for workspace_id in workspaces:
        await enqueue_embedding(session, workspace_id)
    return repaired + len(workspaces)
