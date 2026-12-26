"""Database engine, session factory and declarative base.

Transactions are explicit: service functions add and flush, the route handler
(or job) that owns the unit of work calls ``session.commit()``. A session that
is closed without a commit rolls back. Work that must wait until a change is
visible to other sessions goes through :func:`after_outer_commit`.
"""

import enum
import re
import uuid
import weakref
from collections.abc import AsyncIterator, Callable, Collection, Iterator
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime
from typing import Annotated, Any

from fastapi import Depends
from psycopg import Error as PsycopgError
from psycopg.pq import TransactionStatus
from sqlalchemy import (
    ARRAY,
    BigInteger,
    Column,
    ColumnElement,
    DateTime,
    DefaultClause,
    Enum,
    MetaData,
    Select,
    Table,
    Uuid,
    any_,
    bindparam,
    func,
    inspect,
    text,
)
from sqlalchemy import event as sqlalchemy_event
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, SessionTransaction, mapped_column
from sqlalchemy.schema import CreateColumn

from syna.config import get_settings

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def matches_ids(
    column: Any, ids: Collection[uuid.UUID] | Collection[str] | Select
) -> ColumnElement[bool]:
    """Whether a column is one of these ids, as one array: a statement takes at most 65,535
    parameters, and a database may have more rows than that. A query is matched as it is."""
    if isinstance(ids, Select):
        return column.in_(ids)
    return column == any_(bindparam(None, list(ids), type_=ARRAY(column.type)))


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    # Fetch server-generated values (ids, timestamps) with RETURNING on insert and
    # update, so attributes never trigger a lazy load in async code.
    __mapper_args__ = {"eager_defaults": True}

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, server_default=text("gen_random_uuid()"), sort_order=-1
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), sort_order=100
    )


class UpdatedAtMixin:
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), sort_order=101
    )


class ChangeStamp:
    """Monotonic revision and writer transaction of a stored object."""

    change_seq: Mapped[int | None] = mapped_column(BigInteger)
    change_xid: Mapped[int | None] = mapped_column(BigInteger)


class ChangeSequence(ChangeStamp):
    """Positions, writer transaction and publication times for the recent changes feed."""

    created_change_seq: Mapped[int | None] = mapped_column(BigInteger)
    change_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_change_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


async def has_change_writers(session: AsyncSession) -> bool:
    """Older data migrations run content withdrawals on their own connection."""
    if not isinstance(session.bind, AsyncConnection):
        return True
    columns = await session.bind.run_sync(lambda conn: inspect(conn).get_columns("pages"))
    return any(column["name"] == "updated_level_rank" for column in columns)


@contextmanager
def lend_current_schema(connection: Connection) -> Iterator[None]:
    """Give today's models the tables and columns that later revisions add.

    A data migration that runs application code reads and writes through the
    current models, which may map more than its revision has. What is missing
    exists only while the block runs and is dropped afterwards with whatever was
    written there; the later revisions add it as usual. On a schema at head
    this does nothing.
    """
    from syna import derived, models

    inspector = inspect(connection)
    present = set(inspector.get_table_names())
    mapped = [
        table
        for table in Base.metadata.sorted_tables
        if models.include_name(table.name, "table", {})
    ]
    tables = [table for table in mapped if table.name not in present]
    columns = []
    for table in mapped:
        if table.name not in present:
            continue
        existing = {column["name"] for column in inspector.get_columns(table.name)}
        for column in table.columns:
            if column.name not in existing:
                default = column.server_default
                lent = Column(
                    column.name,
                    column.type,
                    server_default=default.arg if isinstance(default, DefaultClause) else None,
                )
                Table(table.name, MetaData(), lent)
                columns.append(lent)
    preparer = connection.dialect.identifier_preparer
    Base.metadata.create_all(connection, tables=tables)
    # The views of the tenancy of inputs come later too: lent empty, as no input is recorded yet.
    views = [
        table
        for table in (derived.item_inputs, derived.block_inputs)
        if table.name not in set(inspector.get_view_names())
    ]
    for view in views:
        selected = ", ".join(f"NULL::uuid AS {preparer.quote(column.name)}" for column in view.c)
        connection.execute(
            text(f"CREATE VIEW {preparer.quote(view.name)} AS SELECT {selected} WHERE false")
        )
    if columns:
        _fire_deferred_triggers(connection)
    for column in columns:
        spec = CreateColumn(column).compile(dialect=connection.dialect)
        connection.execute(text(f"ALTER TABLE {preparer.format_table(column.table)} ADD {spec}"))
    yield
    if columns:
        _fire_deferred_triggers(connection)
    for column in columns:
        connection.execute(
            text(
                f"ALTER TABLE {preparer.format_table(column.table)}"
                f" DROP COLUMN {preparer.format_column(column)}"
            )
        )
    for view in views:
        connection.execute(text(f"DROP VIEW {preparer.quote(view.name)}"))
    Base.metadata.drop_all(connection, tables=tables)


def _fire_deferred_triggers(connection: Connection) -> None:
    """Run the deferred triggers already queued: PostgreSQL alters no table that has some.

    They stay immediate until the migration commits, as in the revision that alters
    the tables of the change feed (668d24a45437): another revision of the same
    transaction may already have made them so.
    """
    names = connection.scalars(
        text(
            "SELECT DISTINCT quote_ident(conname) FROM pg_constraint"
            " WHERE condeferred AND connamespace = current_schema()::regnamespace"
        )
    ).all()
    if names:
        connection.execute(text(f"SET CONSTRAINTS {', '.join(names)} IMMEDIATE"))


def string_enum(enum_cls: type[enum.StrEnum], name: str, length: int = 16) -> Enum:
    """String column restricted to the enum values by a CHECK constraint."""
    return Enum(
        enum_cls,
        name=name,
        native_enum=False,
        length=length,
        create_constraint=True,
        values_callable=lambda cls: [member.value for member in cls],
    )


@asynccontextmanager
async def local_setting(session: AsyncSession, name: str, value: str) -> AsyncIterator[None]:
    """A setting of PostgreSQL for the statements inside, then what it was before."""
    previous = await session.scalar(text("SELECT current_setting(:name)"), {"name": name})
    change = text("SELECT set_config(:name, :value, true)")
    await session.execute(change, {"name": name, "value": value})
    yield
    # On failure, rolling back the transaction or savepoint restores the local setting.
    await session.execute(change, {"name": name, "value": previous})


@asynccontextmanager
async def lock_timeout(session: AsyncSession, duration: str) -> AsyncIterator[None]:
    async with local_setting(session, "lock_timeout", duration):
        yield


_AFTER_COMMIT = "syna_after_outer_commit"


def after_outer_commit(session: AsyncSession, key: str, callback: Callable[[], None]) -> None:
    """Call ``callback`` once the outermost transaction of ``session`` is committed.

    Releasing a savepoint is not a commit: the callback waits for the outer
    transaction, and is dropped if that one rolls back. A callback registered
    again under the same ``key`` before then runs once.
    """
    pending: dict[str, Callable[[], None]] | None = session.info.get(_AFTER_COMMIT)
    if pending is None:
        pending = session.info[_AFTER_COMMIT] = {}
        sqlalchemy_event.listen(session.sync_session, "after_commit", _run_after_commit)
        sqlalchemy_event.listen(session.sync_session, "after_transaction_end", _drop_after_end)
    pending.setdefault(key, callback)


def _run_after_commit(session: Session) -> None:
    if session.in_nested_transaction():
        return
    pending = session.info[_AFTER_COMMIT]
    callbacks = list(pending.values())
    pending.clear()
    for callback in callbacks:
        callback()


def _drop_after_end(session: Session, transaction: SessionTransaction) -> None:
    # After a commit the callbacks already ran; after a rollback they must not.
    if transaction.parent is None:
        session.info[_AFTER_COMMIT].clear()


_COMMIT_SENT: "weakref.WeakSet[Connection]" = weakref.WeakSet()


def _note_commit_sent(connection: Connection) -> None:
    # Fires right before COMMIT is sent: from here its outcome may be unknown.
    _COMMIT_SENT.add(connection)


# Statements a connection keeps prepared. Home alone repeats 20, which take 20 MB of the memory
# of PostgreSQL in each connection.
PREPARED_STATEMENTS = 50


def _set_up(connection: Any, _record: object) -> None:
    connection.driver_connection.prepared_max = PREPARED_STATEMENTS
    # Compiling a statement pays off in reports that run for seconds. Here it takes most of
    # the time of what would answer at once: 150 ms to count 100,000 rows read in 15.
    cursor = connection.cursor()
    try:
        cursor.execute("SET jit = off")
    finally:
        cursor.close()
    connection.commit()


_LASTING = "syna_lasting"
_CONNECTION = "syna_connection"
_ONLY_READS = "syna_only_reads"
# What a transaction that writes nothing may send. Not a change of a setting that outlives it,
# nor a notification, which leaves no trace before the end.
_READS = re.compile(r"\s*(SELECT|WITH|SHOW|SET LOCAL|SAVEPOINT|RELEASE SAVEPOINT)\b")
_LASTS = re.compile(r"pg_notify|set_config\((?!(?:[^()]|\(\w+\))*, true\))")


def _note_begin(connection: Connection) -> None:
    connection.info.pop(_LASTING, None)


def _note_lasting(connection: Connection, _cursor: Any, statement: str, *_: Any) -> None:
    if not _READS.match(statement) or _LASTS.search(statement):
        connection.info[_LASTING] = True


class _SyncSession(Session):
    """Of :class:`ReadingSession`, to listen to those alone."""


class ReadingSession(AsyncSession):
    """A session that can keep its reads prepared (:func:`only_reads`).

    The driver has PostgreSQL prepare the statements a connection repeats, and forgets all of
    them at every ROLLBACK, which is how a session closed without a commit ends: each screen
    was planned again from nothing, which took longer than answering it. Where a request is
    known to only read, its transaction is committed on the connection instead, unless it
    wrote or sent anything that is not a read. The session itself never commits: what was
    changed in it and not saved is still dropped.
    """

    sync_session_class = _SyncSession

    async def close(self) -> None:
        connection: Connection | None = self.sync_session.info.pop(_CONNECTION, None)
        try:
            if (
                connection is not None
                and self.sync_session.info.get(_ONLY_READS)
                and connection.in_transaction()
            ):
                await _end_reads(connection)
        finally:
            await super().close()


async def _end_reads(connection: Connection) -> None:
    if connection.closed or connection.invalidated:
        # Lost, or left in the middle of a statement by a task that was cancelled.
        return
    driver = connection.connection.driver_connection
    if (
        driver is None
        or driver.info.transaction_status != TransactionStatus.INTRANS
        or connection.info.get(_LASTING)
    ):
        return
    try:
        # A transaction has an id once it has written or locked a row, whoever did it.
        cursor = await driver.execute("SELECT pg_current_xact_id_if_assigned() IS NULL")
        if (await cursor.fetchone())[0]:
            await driver.commit()
    except PsycopgError:
        # Rolled back by the session, as everything else.
        return


def _note_connection(session: Session, _transaction: Any, connection: Connection) -> None:
    session.info[_CONNECTION] = connection


sqlalchemy_event.listen(_SyncSession, "after_begin", _note_connection)


def make_engine(pool_size: int, max_overflow: int) -> AsyncEngine:
    engine = create_async_engine(
        get_settings().database_url,
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_timeout=10,
        # The connection used last: its statements are prepared already.
        pool_use_lifo=True,
        # An error is logged: what people wrote is in the parameters.
        hide_parameters=True,
    )
    sqlalchemy_event.listen(engine.sync_engine, "commit", _note_commit_sent)
    sqlalchemy_event.listen(engine.sync_engine, "connect", _set_up)
    sqlalchemy_event.listen(engine.sync_engine, "begin", _note_begin)
    sqlalchemy_event.listen(engine.sync_engine, "before_cursor_execute", _note_lasting)
    return engine


_settings = get_settings()
engine = make_engine(_settings.db_pool_size, _settings.db_max_overflow)
SessionLocal = async_sessionmaker(engine, class_=ReadingSession, expire_on_commit=False)


async def get_session() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]


def only_reads(session: SessionDep) -> None:
    """For the routes that open a screen (``dependencies=ONLY_READS``): they change nothing,
    nor call anything that does, so their statements stay prepared for the next."""
    session.sync_session.info[_ONLY_READS] = True


ONLY_READS = [Depends(only_reads)]
