"""Observe an in-flight search on PostgreSQL while its HTTP client goes away."""

import asyncio
import time
from collections.abc import AsyncIterator

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from syna.auth.principal import SESSION_COOKIE
from syna.db import engine
from syna.main import app
from syna.search import service

from .conftest import (
    TEST_DATABASE_URL,
    Api,
    require_connected_to_test_database,
    serve_app,
)


def delay_workspace_lookup(monkeypatch: pytest.MonkeyPatch, seconds: float) -> None:
    original = service._workspaces

    async def slow_lookup(session, principal, workspace_ids):
        await session.execute(
            text("/* search cancellation probe */ SELECT pg_sleep(:s)"), {"s": seconds}
        )
        return await original(session, principal, workspace_ids)

    monkeypatch.setattr(service, "_workspaces", slow_lookup)


@pytest.fixture
async def observer() -> AsyncIterator[AsyncConnection]:
    """A connection outside the application pool, so a pool of one cannot starve it.

    It is autocommit, so every query takes a fresh pg_stat_activity snapshot.
    """
    own_engine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    try:
        async with own_engine.connect() as conn:
            conn = await conn.execution_options(isolation_level="AUTOCOMMIT")
            current = await conn.scalar(text("SELECT current_database()"))
            require_connected_to_test_database(current, "the search cancellation observer")
            yield conn
    finally:
        await own_engine.dispose()


async def sleep_age(conn: AsyncConnection) -> float | None:
    return await conn.scalar(
        text(
            "SELECT extract(epoch FROM clock_timestamp() - query_start)::float8 "
            "FROM pg_stat_activity WHERE datname = current_database() AND state = 'active' "
            "AND query LIKE '/* search cancellation probe */%'"
        )
    )


async def wait_for_sleep(conn: AsyncConnection) -> float:
    while True:
        sampled = time.monotonic()
        age = await sleep_age(conn)
        if age is not None:
            # The observer is not part of the application pool: only the search holds a slot.
            assert engine.pool.checkedout() == 1
            return sampled - age
        await asyncio.sleep(0.01)


async def wait_for_release(conn: AsyncConnection) -> tuple[float, float]:
    """Sample the tagged statement and the application pool independently."""
    ended = freed = None
    while True:
        age = await sleep_age(conn)
        sampled = time.monotonic()
        if age is None and ended is None:
            ended = sampled
        if engine.pool.checkedout() == 0 and freed is None:
            freed = sampled
        if ended is not None and freed is not None:
            return ended, freed
        await asyncio.sleep(0.01)


@pytest.mark.parametrize("path", ["/search", "/search/suggest"])
async def test_request_task_cancellation_releases_search(
    path: str, api: Api, observer: AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    actor = await api.setup()
    delay_workspace_lookup(monkeypatch, 10)
    assert engine.pool.checkedout() == 0
    # The deadline expires before pg_sleep can finish on its own.
    async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
        request = tasks.create_task(actor.client.get(path, params={"q": "probe"}))
        started = await wait_for_sleep(observer)
        # Observe from the moment of cancellation, alongside the request teardown.
        released = tasks.create_task(wait_for_release(observer))
        aborted = time.monotonic()
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
        torn_down = time.monotonic()
        ended, freed = await released
        assert max(ended, freed) - started < 5
        print(
            f"{path} task cancelled, statement {ended - started:.3f}s, "
            f"pool free {freed - started:.3f}s from statement start "
            f"({freed - aborted:.3f}s after cancellation, "
            f"request teardown {torn_down - aborted:.3f}s)"
        )


@pytest.mark.parametrize("path", ["/search", "/search/suggest"])
@pytest.mark.parametrize("disconnect", [False, True], ids=["complete", "disconnect"])
async def test_http_search_eventually_releases_connection(
    path: str,
    disconnect: bool,
    api: Api,
    observer: AsyncConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    actor = await api.setup()
    delay_workspace_lookup(monkeypatch, 2)
    cookies = {SESSION_COOKIE: actor.client.cookies[SESSION_COOKIE]}
    async with (
        serve_app(app) as address,
        AsyncClient(
            base_url=address.replace("ws:", "http:") + "/api/v1", cookies=cookies
        ) as client,
        asyncio.timeout(8),
        asyncio.TaskGroup() as tasks,
    ):
        assert engine.pool.checkedout() == 0
        request = tasks.create_task(client.get(path, params={"q": "probe"}))
        started = await wait_for_sleep(observer)
        released = tasks.create_task(wait_for_release(observer))
        if disconnect:
            # Cancelling this client closes its socket. Uvicorn owns the server task.
            request.cancel()
            with pytest.raises(asyncio.CancelledError):
                await request
            print(f"{path} client disconnected {time.monotonic() - started:.3f}s into statement")
        ended, freed = await released
        # Observed: the server does not cancel the statement when the socket closes, so the
        # connection stays held for the full ~2 s sleep and is freed right after it. Stopping
        # earlier would need a disconnect watcher on every search request; the hold is
        # bounded by the statement itself, so no server change was made. Both timestamps
        # are checked against the statement start: the polls may see the two events in
        # either order, so only the release lag is bounded.
        assert 2 <= ended - started < 3.5
        assert 2 <= freed - started < 4.5
        if not disconnect:
            assert (await request).status_code == 200
        print(
            f"{path} disconnect={disconnect}, statement {ended - started:.3f}s, "
            f"pool free {freed - started:.3f}s from statement start"
        )
