"""Collect access token usage in memory and persist it outside requests."""

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import case, func, text, update
from sqlalchemy.exc import DBAPIError, SQLAlchemyError

from syna.auth.models import PersonalAccessToken
from syna.db import SessionLocal
from syna.errors import is_lock_unavailable

logger = logging.getLogger(__name__)
FLUSH_INTERVAL = 15.0


@dataclass(slots=True)
class _Usage:
    # Bot rotation keeps the row id and clears last_used_at. Only uses of the
    # credential still on the row may update that timestamp.
    last_used: dict[str, datetime] = field(default_factory=dict)
    calls: int = 0
    last_client: str | None = None


_pending: dict[uuid.UUID, _Usage] = {}
_flush_lock = asyncio.Lock()


def record_token_use(token_id: uuid.UUID, token_hash: str) -> None:
    _pending.setdefault(token_id, _Usage()).last_used[token_hash] = datetime.now(UTC)


def record_mcp_call(token_id: uuid.UUID, client_name: str | None) -> None:
    usage = _pending.setdefault(token_id, _Usage())
    usage.calls += 1
    usage.last_client = client_name[:120] if client_name else None


async def _persist(token_id: uuid.UUID, usage: _Usage) -> None:
    token = PersonalAccessToken
    stmt = update(token).where(token.id == token_id)
    if usage.last_used:
        used = case(usage.last_used, value=token.token_hash)
        stmt = stmt.values(last_used_at=func.greatest(token.last_used_at, used))
    if usage.calls:
        stmt = stmt.values(
            mcp_calls=token.mcp_calls + usage.calls, last_mcp_client=usage.last_client
        )
    else:
        stmt = stmt.where(token.token_hash.in_(usage.last_used))
    async with SessionLocal.begin() as session:
        # A busy token can be retried independently of the rest of the batch.
        await session.execute(text("SET LOCAL lock_timeout = '250ms'"))
        await session.execute(stmt)


async def flush_token_usage() -> None:
    """Persist one snapshot of the buffer, retaining failed writes for the next round."""
    async with _flush_lock:
        batch = _pending.copy()
        _pending.clear()
        try:
            for token_id, usage in list(batch.items()):
                try:
                    await _persist(token_id, usage)
                except SQLAlchemyError as exc:
                    if isinstance(exc, DBAPIError) and is_lock_unavailable(exc):
                        continue
                    logger.exception("Could not flush access token usage")
                    break
                del batch[token_id]
        finally:
            for token_id, usage in batch.items():
                newer = _pending.setdefault(token_id, usage)
                if newer is not usage:
                    usage.last_used.update(newer.last_used)
                    if newer.calls:
                        usage.last_client = newer.last_client
                    usage.calls += newer.calls
                    _pending[token_id] = usage


async def _run(stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), FLUSH_INTERVAL)
        except TimeoutError:
            await _flush_safely()


async def _flush_safely() -> None:
    try:
        await flush_token_usage()
    except Exception:
        logger.exception("Could not flush access token usage")


@asynccontextmanager
async def running() -> AsyncIterator[None]:
    stop = asyncio.Event()
    task = asyncio.create_task(_run(stop))
    try:
        yield
    finally:
        stop.set()
        await task
        await _flush_safely()
