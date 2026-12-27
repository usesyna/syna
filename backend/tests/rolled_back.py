"""Requests that leave nothing behind: each is undone, with all it wrote.

A test can so ask hundreds of changes of one company, each of them as if it were the first,
and count what each wrote.
"""

from collections import Counter
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from unittest.mock import patch

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from syna.db import SessionLocal, engine
from syna.pages import realtime

_WRITTEN = text(
    "SELECT relname, n_tup_ins, n_tup_upd, n_tup_del FROM pg_stat_xact_user_tables "
    "WHERE n_tup_ins + n_tup_upd + n_tup_del > 0"
)


class Undone:
    def __init__(self, connection: AsyncConnection) -> None:
        self.connection = connection

    @asynccontextmanager
    async def step(self) -> AsyncIterator[None]:
        """What is asked inside is undone at the end."""
        point = await self.connection.begin_nested()
        try:
            yield
        finally:
            # First what a session of the request left open inside, whether or not it can be.
            while (left := self.connection.get_nested_transaction()) not in (None, point):
                with suppress(DBAPIError):
                    await left.rollback()
            await point.rollback()

    async def written(self) -> Counter:
        """How many rows of each table were written since the beginning, undone or not."""
        found: Counter = Counter()
        for table, *counts in (await self.connection.execute(_WRITTEN)).all():
            found.update({(table, kind): n for kind, n in zip("iud", counts, strict=True)})
        return found


async def _silent(*_: object) -> None:
    """In place of what is told to the other processes from a task of its own: two sessions at
    the same time cannot share a connection."""


_open = AsyncSession.connection


async def _connection(session: AsyncSession, **_: object) -> AsyncConnection:
    """The isolation of a transaction is chosen before it begins, and this one began long ago:
    nobody else writes in it."""
    return await _open(session)


@asynccontextmanager
async def undone() -> AsyncIterator[Undone]:
    """Every session opened inside works on one connection, whose transaction never commits."""
    async with engine.connect() as connection:
        outer = await connection.begin()
        # With an id of its own, the transaction is not taken for one that only reads.
        await connection.execute(text("SELECT pg_current_xact_id()"))
        SessionLocal.configure(bind=connection, join_transaction_mode="create_savepoint")
        try:
            with (
                patch.object(realtime, "announce_access_changed", _silent),
                patch.object(AsyncSession, "connection", _connection),
            ):
                yield Undone(connection)
        finally:
            SessionLocal.configure(bind=engine, join_transaction_mode="conditional_savepoint")
            await outer.rollback()
