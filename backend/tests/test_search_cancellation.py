"""Observe an in-flight search on PostgreSQL while its HTTP client goes away."""

import asyncio
import time

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.principal import SESSION_COOKIE
from syna.db import engine
from syna.main import app
from syna.search import service

from .conftest import Api, serve_app


def delay_workspace_lookup(monkeypatch: pytest.MonkeyPatch, seconds: float) -> None:
    original = service._workspaces

    async def slow_lookup(session, principal, workspace_ids):
        await session.execute(
            text("/* search cancellation probe */ SELECT pg_sleep(:s)"), {"s": seconds}
        )
        return await original(session, principal, workspace_ids)

    monkeypatch.setattr(service, "_workspaces", slow_lookup)


async def sleep_age(db: AsyncSession) -> float | None:
    age = await db.scalar(
        text(
            "SELECT extract(epoch FROM clock_timestamp() - query_start)::float8 "
            "FROM pg_stat_activity WHERE datname = current_database() AND state = 'active' "
            "AND query LIKE '/* search cancellation probe */%'"
        )
    )
    # Release the observer's connection and take a fresh activity snapshot next time.
    await db.rollback()
    return age


async def wait_for_sleep(db: AsyncSession) -> float:
    while True:
        sampled = time.monotonic()
        age = await sleep_age(db)
        if age is not None:
            assert engine.pool.checkedout() == 1
            return sampled - age
        await asyncio.sleep(0.01)


async def wait_for_release(db: AsyncSession) -> tuple[float, float]:
    """Sample the tagged statement and the application pool independently."""
    ended = freed = None
    while True:
        age = await sleep_age(db)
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
    path: str, api: Api, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    actor = await api.setup()
    delay_workspace_lookup(monkeypatch, 10)
    assert engine.pool.checkedout() == 0
    # The deadline expires before pg_sleep can finish on its own.
    async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
        request = tasks.create_task(actor.client.get(path, params={"q": "probe"}))
        started = await wait_for_sleep(db)
        aborted = time.monotonic()
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
        ended, freed = await wait_for_release(db)
        assert max(ended, freed) - started < 5
        print(
            f"{path} task cancelled, statement {ended - started:.3f}s, "
            f"pool free {freed - started:.3f}s from statement start "
            f"({freed - aborted:.3f}s after cancellation)"
        )


@pytest.mark.parametrize("path", ["/search", "/search/suggest"])
@pytest.mark.parametrize("disconnect", [False, True], ids=["complete", "disconnect"])
async def test_http_search_eventually_releases_connection(
    path: str, disconnect: bool, api: Api, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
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
        started = await wait_for_sleep(db)
        if disconnect:
            # Cancelling this client closes its socket. Uvicorn owns the server task.
            request.cancel()
            with pytest.raises(asyncio.CancelledError):
                await request
            print(f"{path} client disconnected {time.monotonic() - started:.3f}s into statement")
        ended, freed = await wait_for_release(db)
        if not disconnect:
            assert (await request).status_code == 200
            assert ended - started >= 2
        print(
            f"{path} disconnect={disconnect}, statement {ended - started:.3f}s, "
            f"pool free {freed - started:.3f}s from statement start"
        )
