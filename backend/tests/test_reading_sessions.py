"""How a session that saved nothing ends: nothing of it stays, but the statements prepared by
a request known to only read."""

import asyncio
from collections.abc import Callable

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError

from syna.auth.models import User
from syna.db import ReadingSession, SessionLocal, engine, only_reads

from .conftest import World

PREPARED = text("SELECT count(*) FROM pg_prepared_statements")


@pytest.fixture(params=[False, True], ids=["any", "only reads"])
def opened(request: pytest.FixtureRequest) -> Callable[[], ReadingSession]:
    """A session as any request has it, and as one that says it only reads."""

    def session() -> ReadingSession:
        made = SessionLocal()
        if request.param:
            only_reads(made)
        return made

    return session


@pytest.mark.parametrize("known", [False, True])
async def test_statements_stay_prepared_after_a_request_known_to_only_read(
    world: World, known: bool
) -> None:
    names = select(User.name).where(User.id == world.editor.id)
    for _ in range(8):
        async with SessionLocal() as session:
            if known:
                only_reads(session)
            await session.scalar(names)
    async with SessionLocal() as session:
        kept = text("SELECT count(*) FROM pg_prepared_statements WHERE statement LIKE :like")
        assert await session.scalar(kept, {"like": "SELECT users.name%"}) == int(known)


async def test_home_keeps_its_statements_prepared(world: World) -> None:
    for _ in range(8):
        assert (await world.editor.client.get("/me/home")).status_code == 200
    async with SessionLocal() as session:
        assert await session.scalar(PREPARED) > 5


async def test_a_setting_not_saved_is_dropped(opened: Callable[[], ReadingSession]) -> None:
    changes = ("SET search_path = pg_catalog", "SELECT set_config('search_path', 'x', false)")
    for change in changes:
        async with SessionLocal() as session:
            before = await session.scalar(text("SHOW search_path"))
        async with opened() as session:
            await session.execute(text(change))
        async with SessionLocal() as session:
            assert await session.scalar(text("SHOW search_path")) == before


async def test_what_was_not_saved_is_dropped(
    world: World, opened: Callable[[], ReadingSession]
) -> None:
    async def name() -> str | None:
        async with SessionLocal() as session:
            return await session.scalar(select(User.name).where(User.id == world.editor.id))

    before = await name()
    async with opened() as session:
        # Changed on the object only: no statement was sent.
        (await session.get_one(User, world.editor.id)).name = "Changed"
    assert await name() == before
    async with opened() as session:
        await session.execute(update(User).where(User.id == world.editor.id).values(name="Sent"))
    assert await name() == before
    async with opened() as session:
        # By a statement that reads at first sight.
        changed = "WITH changed AS (UPDATE users SET name = 'Hidden' RETURNING 1) SELECT 1"
        await session.execute(text(changed))
    assert await name() == before
    async with opened() as session:
        async with session.begin_nested():
            (await session.get_one(User, world.editor.id)).name = "Nested"
        await session.scalar(select(User.name))
    assert await name() == before


async def test_a_job_deferred_without_saving_is_dropped(
    world: World, opened: Callable[[], ReadingSession]
) -> None:
    waiting = text("SELECT count(*) FROM procrastinate_jobs")
    async with opened() as session:
        before = await session.scalar(waiting)
        raw = await (await session.connection()).get_raw_connection()
        await raw.driver_connection.execute(
            "SELECT procrastinate_defer_jobs_v1(ARRAY[ROW('default', 'nothing', 0, NULL, NULL,"
            " '{}'::jsonb, NULL)::procrastinate_job_to_defer_v1])"
        )
        assert await session.scalar(waiting) == before + 1
    async with SessionLocal() as session:
        assert await session.scalar(waiting) == before


async def test_a_notification_not_saved_reaches_nobody(
    opened: Callable[[], ReadingSession],
) -> None:
    async with engine.connect() as connection:
        listener = (await connection.get_raw_connection()).driver_connection
        await listener.execute("LISTEN reading_sessions")
        await listener.commit()
        async with opened() as session:
            await session.execute(select(func.pg_notify("reading_sessions", "dropped")))
        async with SessionLocal() as session:
            # Without the session seeing the statement.
            raw = await (await session.connection()).get_raw_connection()
            await raw.driver_connection.execute("NOTIFY reading_sessions, 'dropped'")
        async with SessionLocal() as session:
            await session.execute(select(func.pg_notify("reading_sessions", "sent")))
            await session.commit()
        async with asyncio.timeout(5):
            async for notification in listener.notifies():
                assert notification.payload == "sent"
                break
        await listener.execute("UNLISTEN reading_sessions")
        await listener.commit()


async def test_a_session_after_a_failed_statement_still_closes(world: World) -> None:
    async with SessionLocal() as session:
        with pytest.raises(DBAPIError, match="division by zero"):
            await session.execute(text("SELECT 1 / 0"))
    async with SessionLocal() as session:
        assert await session.scalar(select(User.id).where(User.id == world.editor.id))


async def test_a_session_cancelled_in_a_statement_still_closes() -> None:
    closed = asyncio.Event()

    async def wait() -> None:
        async with SessionLocal() as session:
            try:
                await session.execute(text("SELECT pg_sleep(30)"))
            finally:
                await session.close()
                closed.set()

    task = asyncio.create_task(wait())
    await asyncio.sleep(0.5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 10)
    assert closed.is_set()
