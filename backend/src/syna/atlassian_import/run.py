"""The work of an import, in jobs that can stop at any point and go on later.

The engine for both products. A :class:`Writer` says which :class:`Phase` its import is made
of, in order; the engine walks the items of each and gives the writer one short transaction for
each batch (:class:`Step`). In it the tenancy is locked, as for trash and restore: workspace,
project, then the import. The same transaction moves the cursor of the import, so what is
written and how far it got are saved together: a run killed anywhere goes on from the batch
after the last one that was committed, and ends as if it had never stopped.

What is written has the id its source gives it (:func:`object_id`), so another import of the
same site finds it (:meth:`Step.there`) and adds only what is new. Every element of the source
gets one outcome (:meth:`Step.same`, :meth:`Step.changed`, :meth:`Step.missing`).

Heavy work stays out of the transaction: ``Phase.prepare`` runs before it, some batches ahead,
and hands what takes the processor to other processes (:meth:`Run.compute`).
"""

import asyncio
import contextlib
import functools
import itertools
import logging
import multiprocessing
import os
import pickle
import shutil
import threading
import time
import traceback
import uuid
from collections import defaultdict, deque
from collections.abc import (
    AsyncIterator,
    Awaitable,
    Callable,
    Iterable,
    Iterator,
    Mapping,
    Sequence,
)
from concurrent.futures import Executor, ProcessPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert as upsert
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.atlassian_import import service
from syna.atlassian_import.edition import going_on
from syna.atlassian_import.ids import object_id
from syna.atlassian_import.model import Backup
from syna.atlassian_import.models import (
    AtlassianImport,
    AtlassianObject,
    AtlassianOutcome,
    AtlassianReader,
    OutcomeState,
    Product,
)
from syna.atlassian_import.people import People, accounts_by_address
from syna.atlassian_import.room import require_room
from syna.atlassian_import.service import Failed, State
from syna.auth.models import User
from syna.auth.principal import principal_of_user
from syna.config import get_settings
from syna.db import SessionLocal, engine
from syna.imports.archive import ArchiveRejected
from syna.permissions import Role
from syna.workspaces import hold
from syna.workspaces.models import Workspace

log = logging.getLogger(__name__)

# Deadlock, serialization, and a server that is shutting down or not ready yet.
_ENDED = frozenset({"40P01", "40001", "57P01", "57P02", "57P03"})

# How many times in a row the work may start and bring nothing forward.
MAX_ATTEMPTS = 3
# Batches prepared ahead of the one that is written.
AHEAD = 3
# Seconds of work a run does by itself before it has other processes work for it: they take about
# as long to start.
ALONE_SECONDS = 10
# An import that reads or prepares for long says that it is alive this often.
HEARTBEAT_SECONDS = 60
# What one statement writes at most.
_ROWS = 1000


class Stopped(Exception):
    """The import is not wanted any more, or its workspace is in the trash."""


class _Elsewhere(Exception):
    """Another worker has this import."""


# --- What a product says ----------------------------------------------------


@dataclass(frozen=True, slots=True)
class Phase:
    """One pass over some elements of the source.

    ``items``: these elements, always in the same order. It is read in a thread, and again
    from the start after a stop, past what is written already: give what is cheap to walk (an
    id, a header) and read the rest in ``prepare``.
    ``prepare``: what a batch needs besides, made before its transaction and without it. Its
    result is the last argument of ``write``. It may read the database in a session of its own,
    never write there.
    ``write``: one batch, in one transaction. Nothing in it is there already for this run, but
    an earlier import may have written it (:meth:`Step.there`).
    ``place``: the id in the source of the space or project an item is in. A batch is of one
    place, whose project is locked and active; None locks the workspace alone.
    ``weight``: a batch ends once its items weigh ``size`` together.
    """

    # Kept in the cursor of an import: never rename one an unfinished import may be in.
    name: str
    items: Callable[[], Iterator[Any]]
    write: Callable[["Step", list[Any], Any], Awaitable[None]]
    prepare: Callable[[list[Any]], Awaitable[Any]] | None = None
    place: Callable[[Any], str | None] = lambda _: None
    size: int = 100
    weight: Callable[[Any], int] = lambda _: 1
    # Whether its items are the ``elements`` of the places of the survey, for the progress.
    counted: bool = False


class Writer:
    """What is particular of a product. One for each, without state: what a run needs is on
    the :class:`Run`."""

    product: ClassVar[Product]
    # The kinds of :class:`AtlassianObject` in the order they are taken out: what hangs from
    # another first.
    undo_order: ClassVar[tuple[str, ...]] = ()

    def survey(self, backup: Backup) -> dict[str, Any]:
        """What is in the backup, for the admin to choose from, in a thread: ``places`` and
        ``counts`` at least. The engine adds ``people`` and ``lost``."""
        raise NotImplementedError

    async def prepare(self, session: AsyncSession, run: "Run") -> None:
        """Read what the phases need of the workspace, before they start: ``run.give`` hands
        some of it to the functions of :meth:`Run.read`."""

    def phases(self, run: "Run") -> Sequence[Phase]:
        raise NotImplementedError

    async def undo(
        self, session: AsyncSession, kind: str, objects: list[AtlassianObject]
    ) -> set[uuid.UUID]:
        """Take these out, in the transaction of the caller. Returns the ids of the objects left
        because somebody changed them since: they stay, as things of the workspace."""
        raise NotImplementedError


# --- One batch --------------------------------------------------------------


@dataclass(slots=True)
class Step:
    """A transaction of a run, and what it says of the source. Committed by the engine."""

    session: AsyncSession
    run: "Run"
    # The id in the source of the space or project the batch is in.
    place: str | None = None
    now: datetime = field(default_factory=lambda: datetime.now(UTC))
    _outcomes: dict[uuid.UUID, dict[str, Any]] = field(default_factory=dict)
    _objects: dict[uuid.UUID, dict[str, Any]] = field(default_factory=dict)

    # The report: one state for each element, the last one said. The detail is one argument, and
    # not named ones: its keys are those of whoever says it, such as the kind of a link.

    def same(
        self,
        kind: str,
        source_id: str,
        target_id: uuid.UUID | None = None,
        detail: Mapping[str, Any] | None = None,
    ) -> None:
        self._outcome(OutcomeState.SAME, kind, source_id, None, target_id, detail)

    def changed(
        self,
        kind: str,
        source_id: str,
        code: str,
        target_id: uuid.UUID | None = None,
        detail: Mapping[str, Any] | None = None,
    ) -> None:
        self._outcome(OutcomeState.CHANGED, kind, source_id, code, target_id, detail)

    def missing(
        self, kind: str, source_id: str, code: str, detail: Mapping[str, Any] | None = None
    ) -> None:
        self._outcome(OutcomeState.MISSING, kind, source_id, code, None, detail)

    def _outcome(
        self,
        state: OutcomeState,
        kind: str,
        source_id: str,
        code: str | None,
        target_id: uuid.UUID | None,
        detail: Mapping[str, Any] | None,
    ) -> None:
        id = uuid.uuid5(self.run.id, f"{kind}:{source_id}")
        self._outcomes[id] = {
            "id": id,
            "import_id": self.run.id,
            "kind": kind,
            "source_id": source_id[:255],
            "place": self.place,
            "target_id": target_id,
            "state": state,
            "code": code,
            "detail": dict(detail) if detail else None,
        }

    # What is in the workspace now.

    def made(
        self,
        kind: str,
        source_id: str,
        target_id: uuid.UUID | None = None,
        mark: dict[str, Any] | None = None,
    ) -> uuid.UUID:
        """Say that this import made it, after what holds it: undoing it takes it out, unless
        ``mark`` tells the writer that somebody changed it. Returns the id of what was made."""
        id = self.run.id_of(kind, source_id)
        self._objects[id] = {
            "id": id,
            "workspace_id": self.run.workspace_id,
            "site": self.run.site,
            "kind": kind,
            "source_id": source_id,
            "target_id": target_id or id,
            "import_id": self.run.id,
            # ``n``: its turn in the step, for :func:`remove`.
            "mark": {**(mark or {}), "n": len(self._objects)},
        }
        return target_id or id

    async def there(self, kind: str, source_ids: Iterable[str]) -> dict[str, uuid.UUID]:
        """Of these elements, those an import of this site brought in before: their ids here."""
        return await there(self.session, self.run, kind, source_ids)

    async def flush(self) -> None:
        for model, rows, changes in (
            (AtlassianOutcome, self._outcomes, ("place", "target_id", "state", "code", "detail")),
            (AtlassianObject, self._objects, ("target_id", "import_id", "mark")),
        ):
            for batch in itertools.batched(rows.values(), _ROWS):
                stmt = upsert(model)
                await self.session.execute(
                    stmt.on_conflict_do_update(
                        index_elements=["id"], set_={name: stmt.excluded[name] for name in changes}
                    ),
                    list(batch),
                )
            rows.clear()


async def there(
    session: AsyncSession, run: "Run", kind: str, source_ids: Iterable[str]
) -> dict[str, uuid.UUID]:
    ids = [run.id_of(kind, source_id) for source_id in source_ids]
    rows = await session.execute(
        select(AtlassianObject.source_id, AtlassianObject.target_id).where(
            AtlassianObject.id.in_(ids)
        )
    )
    return {row.source_id: row.target_id for row in rows}


# --- The run ----------------------------------------------------------------


class Source:
    """The backup as a function of :meth:`Run.read` finds it, and what it keeps of it from one
    call to the next."""

    def __init__(self, backup: Backup, context: Any = None) -> None:
        self.backup = backup
        self.context = context
        self._made: dict[Any, Any] = {}

    def once[T](self, make: Callable[[Backup, Any], T]) -> T:
        """``make(backup, context)``, the first time."""
        if make not in self._made:
            self._made[make] = make(self.backup, self.context)
        return self._made[make]


# Of the process that reads for a run.
_source: Source | None = None


def _open_source(place: service.Place, context: Path) -> None:
    global _source
    end_with_parent()
    _source = Source(place.open(), pickle.loads(context.read_bytes()))


def end_with_parent() -> None:
    """End this process as soon as the one that started it is gone, however it went: who works
    for it would wait for the next thing to do for ever."""
    parent = multiprocessing.parent_process()
    if parent is not None:

        def follow() -> None:
            parent.join()
            os._exit(1)

        threading.Thread(target=follow, daemon=True).start()


def _read[T](work: Callable[..., T], *arguments: Any) -> T:
    return work(_source, *arguments)


class Run:
    """An import at work: what a writer needs besides its own state."""

    def __init__(
        self, row: AtlassianImport, workspace: Workspace, backup: Backup, place: service.Place
    ) -> None:
        assert row.site is not None
        assert row.created_by_id is not None
        self.id = row.id
        self.workspace_id = row.workspace_id
        self.slug = workspace.slug
        self.site = row.site
        self.product = row.product
        # Who started it: never an author, never a reader for that.
        self.started_by: uuid.UUID = row.created_by_id
        # Of the few words an import adds: that of who started it.
        self.language = "en"
        self.backup = backup
        self._source = Source(backup)
        self._place = place
        self.choices: dict[str, Any] = row.choices
        # {source id of a space or project: {"project_id", "level_rank", ...}}.
        self.targets: dict[str, dict[str, Any]] = {
            key: target for key, target in row.targets.items() if not target.get("skipped")
        }
        self.cursor: dict[str, Any] = dict(row.cursor)
        # Where it went on from after a stop, for the log; {} from the start.
        self.resumed: dict[str, Any] = dict(row.cursor)
        self.total = (row.progress or {}).get("total", 0)
        self.done = (row.progress or {}).get("done", 0)
        # The space or project the run is in.
        self.at: str | None = (row.progress or {}).get("place")
        self.people: People
        # The groups the backup only names that the admin matched: ``service.matched_groups``.
        self.groups: dict[str, dict[str, uuid.UUID]] = {}
        self._pool: Executor | None = None
        self._starting = asyncio.Lock()
        # Seconds of work done without them.
        self._spent = 0.0

    def id_of(self, kind: str, source_id: str) -> uuid.UUID:
        """The id of an element of the source here, the same in every import of its site."""
        return object_id(self.workspace_id, self.site, kind, source_id)

    def project_id(self, place: str) -> uuid.UUID:
        return uuid.UUID(self.targets[place]["project_id"])

    async def compute[T](self, work: Callable[..., T], *arguments: Sequence[Any]) -> list[T]:
        """``map(work, *arguments)`` in other processes: ``work`` is a function of a module, and
        what it takes and gives back can be pickled. In a thread when there is one process, or
        little to do."""
        pool = await self._others()
        if pool is None:
            return await self._here(lambda: list(map(work, *arguments)))
        loop = asyncio.get_running_loop()
        return await asyncio.gather(
            *(loop.run_in_executor(pool, work, *one) for one in zip(*arguments, strict=True))
        )

    async def read[T](self, work: Callable[..., T], *arguments: Sequence[Any]) -> list[T]:
        """As :meth:`compute`, of a function that takes the backup too: ``work(source, ...)``.
        Each process has it open, so that what it reads does not travel."""
        if await self._others() is None:
            return await self._here(
                lambda: [work(self._source, *one) for one in zip(*arguments, strict=True)]
            )
        return await self.compute(functools.partial(_read, work), *arguments)

    def once[T](self, make: Callable[[Backup, Any], T]) -> T:
        """As :meth:`Source.once`, for the writer itself."""
        return self._source.once(make)

    def give(self, context: Any) -> None:
        """What the functions of :meth:`read` find in ``Source.context``: something that can be
        pickled. Called once, by ``Writer.prepare``."""
        self._source.context = context

    async def _here[T](self, work: Callable[[], T]) -> T:
        begun = time.monotonic()
        try:
            return await asyncio.to_thread(work)
        finally:
            self._spent += time.monotonic() - begun

    async def _others(self) -> Executor | None:
        """The processes that work for this one, once there was enough to do for the time they
        take to start: what is in a small backup is done before."""
        processes = get_settings().atlassian_import_processes
        if self._pool is not None or processes == 1 or self._spent < ALONE_SECONDS:
            return self._pool
        async with self._starting:
            if self._pool is not None:
                return self._pool
            # In a file and not in ``initargs``, which are written to each process from here
            # and wait, with all that runs in this one, until it has started and reads them.
            context = self._place.index.with_name("context")
            await asyncio.to_thread(lambda: context.write_bytes(pickle.dumps(self._source.context)))
            self._pool = ProcessPoolExecutor(
                processes,
                # Not a copy of this process, which has threads and connections.
                mp_context=multiprocessing.get_context("spawn"),
                initializer=_open_source,
                initargs=(self._place, context),
            )
            return self._pool

    async def _stop(self) -> None:
        """Returns once the other processes are gone: one that is still starting opens the files
        of the work folder, and what comes next may remove it."""
        if self._pool is not None:
            await asyncio.to_thread(self._pool.shutdown, wait=True, cancel_futures=True)

    @asynccontextmanager
    async def step(
        self, place: str | None = None, *, cursor: dict[str, Any] | None = None, done: int = 0
    ) -> AsyncIterator[Step]:
        """A transaction of the run. Writers get theirs from the engine: this is for what is
        outside of a phase."""
        moved = self.cursor if cursor is None else cursor
        # Who watches it is told of the pages, not of what each phase counts.
        progress = {
            "phase": moved.get("phase"),
            "place": place or self.at,
            "done": self.done + done,
            "total": self.total,
        }
        async with SessionLocal() as session:
            project_id = self.project_id(place) if place is not None else None
            if not await permissions.lock_active_tenancy(session, self.workspace_id, project_id):
                raise Stopped
            advanced = await session.execute(
                update(AtlassianImport)
                .where(
                    AtlassianImport.id == self.id,
                    AtlassianImport.state == State.RUNNING,
                    # Nobody else went on with it.
                    AtlassianImport.cursor == self.cursor,
                )
                .values(state_changed_at=func.now(), cursor=moved, progress=progress, attempts=0)
                .execution_options(synchronize_session=False)
            )
            if not advanced.rowcount:
                raise Stopped
            step = Step(session, self, place)
            yield step
            await step.flush()
            await session.commit()
        self.cursor, self.done, self.at = moved, self.done + done, place or self.at

    async def everything(self, phases: Sequence[Phase]) -> None:
        names = [phase.name for phase in phases]
        assert len(set(names)) == len(names)
        at = self.cursor.get("phase")
        start = names.index(at) if at in names else 0
        for phase in phases[start:]:
            written = self.cursor.get("items", 0) if self.cursor.get("phase") == phase.name else 0
            # Closed here also when a step fails: what was being prepared ahead stops with it.
            async with contextlib.aclosing(self._batches(phase, written)) as batches:
                async for place, batch, prepared in batches:
                    written += len(batch)
                    cursor = {"phase": phase.name, "items": written}
                    done = len(batch) if phase.counted else 0
                    async with self.step(place, cursor=cursor, done=done) as step:
                        await phase.write(step, batch, prepared)

    async def _batches(
        self, phase: Phase, written: int
    ) -> AsyncIterator[tuple[str | None, list[Any], Any]]:
        """The batches of a phase after what is written, each with what it needs, prepared some
        ahead."""
        items = await asyncio.to_thread(phase.items)
        batches = _batches(phase, itertools.islice(items, written, None))
        ahead: deque[asyncio.Task[tuple[str | None, list[Any], Any]]] = deque()

        async def prepared(place: str | None, batch: list[Any]) -> tuple[str | None, list, Any]:
            return place, batch, await phase.prepare(batch) if phase.prepare else None

        try:
            while True:
                while len(ahead) < AHEAD:
                    found = await asyncio.to_thread(next, batches, None)
                    if found is None:
                        break
                    ahead.append(asyncio.ensure_future(prepared(*found)))
                if not ahead:
                    return
                yield await ahead.popleft()
        finally:
            for task in ahead:
                task.cancel()
            await asyncio.gather(*ahead, return_exceptions=True)


def _batches(phase: Phase, items: Iterator[Any]) -> Iterator[tuple[str | None, list[Any]]]:
    for place, those in itertools.groupby(items, phase.place):
        batch, weight = [], 0
        for item in those:
            batch.append(item)
            weight += phase.weight(item)
            if weight >= phase.size:
                yield place, batch
                batch, weight = [], 0
        if batch:
            yield place, batch


# --- Jobs -------------------------------------------------------------------


@asynccontextmanager
async def _alone(import_id: uuid.UUID, work: str = "atlassian_import") -> AsyncIterator[None]:
    """One worker at a time has an import, for as long as its connection lasts."""
    async with engine.connect() as connection:
        await connection.execution_options(isolation_level="AUTOCOMMIT")
        key = {"key": f"{work}:{import_id}"}
        lock = text("SELECT pg_try_advisory_lock(hashtextextended(:key, 0))")
        if not await connection.scalar(lock, key):
            raise _Elsewhere
        try:
            yield
        finally:
            await connection.execute(
                text("SELECT pg_advisory_unlock(hashtextextended(:key, 0))"), key
            )


@asynccontextmanager
async def _alive(import_id: uuid.UUID, state: State) -> AsyncIterator[None]:
    """Say that the work goes on while it reads for long, or it would be started again."""

    async def beat() -> None:
        while True:
            await asyncio.sleep(HEARTBEAT_SECONDS)
            async with SessionLocal() as session:
                await service.advance(session, import_id, state)
                await session.commit()

    task = asyncio.ensure_future(beat())
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


async def _start(import_id: uuid.UUID, state: State) -> None:
    async with SessionLocal() as session:
        row = await session.get(AtlassianImport, import_id, with_for_update=True)
        if row is None or row.state is not state:
            raise Stopped
        if row.attempts >= MAX_ATTEMPTS:
            raise Failed("gave_up")
        row.attempts += 1
        row.state_changed_at = datetime.now(UTC)
        await session.commit()


async def _fail(import_id: uuid.UUID, state: State, reason: str) -> None:
    async with SessionLocal() as session:
        row = await session.get(AtlassianImport, import_id, with_for_update=True)
        if row is None or row.state is not state:
            return
        # A removal that stopped may only be a removal again: what is gone does not come back.
        service.set_state(row, State.REMOVE_FAILED if state is State.REMOVING else State.FAILED)
        row.error = reason
        await session.flush()
        await service.log_step(session, row, "fail", reason=reason)
        await session.commit()


def _ended_by_the_database(exc: DBAPIError) -> bool:
    """Whether the transaction was fine and Postgres ended it for what others were doing: a
    deadlock is settled by ending one of the two, whoever is right."""
    return exc.connection_invalidated or getattr(exc.orig, "sqlstate", None) in _ENDED


type _Work = Callable[[uuid.UUID], Awaitable[None]]


async def _until_it_ends(import_id: uuid.UUID, state: State, work: _Work) -> None:
    while True:
        await _start(import_id, state)
        try:
            async with _alive(import_id, state):
                await work(import_id)
            return
        except DBAPIError as exc:
            if not _ended_by_the_database(exc):
                raise
        # From the last batch that was saved, as after a stop. ``_start`` gives up when it
        # brings nothing forward.
        await asyncio.sleep(1)


async def _tidy(import_id: uuid.UUID) -> None:
    """Of an import nobody wanted any more while its backup was read, the folder it was read in:
    only now does nobody look for its files."""
    async with SessionLocal() as session:
        state = await session.scalar(
            select(AtlassianImport.state).where(AtlassianImport.id == import_id)
        )
    if state in (None, State.CANCELLED):
        folder = service.work_folder(import_id)
        await asyncio.to_thread(shutil.rmtree, folder, ignore_errors=True)


async def _hand_over(import_id: uuid.UUID, state: State) -> None:
    """Start what somebody asked for meanwhile, as to take out what was coming in: its own job
    found the import at work in this one, and left."""
    async with SessionLocal() as session:
        row = await session.get(AtlassianImport, import_id)
        if row is not None and row.state is not state and row.state in service.TASKS:
            await service.enqueue(session, row)
            await session.commit()


def _work(state: State) -> Callable[[_Work], _Work]:
    """A job on an import in this state. Why it stopped, when not by itself, is recorded on
    the import."""

    def wrap(work: _Work) -> _Work:
        @functools.wraps(work)
        async def job(import_id: uuid.UUID) -> None:
            try:
                async with _alone(import_id):
                    try:
                        await _until_it_ends(import_id, state, work)
                    finally:
                        await _tidy(import_id)
            except _Elsewhere:
                return
            except Stopped:
                # It stopped by itself, as when the workspace goes to the trash: no attempt.
                async with SessionLocal() as session:
                    await session.execute(
                        update(AtlassianImport)
                        .where(AtlassianImport.id == import_id)
                        .values(attempts=0)
                    )
                    await session.commit()
            except Failed as exc:
                await _fail(import_id, state, str(exc))
            except ArchiveRejected as exc:
                await _fail(import_id, state, exc.code.rpartition(".")[2])
            except Exception as exc:
                # Where and what kind, not its words: the database quotes the row it refuses.
                kind = type(getattr(exc, "orig", None) or exc).__name__
                where = "".join(traceback.format_tb(exc.__traceback__))
                log.error("Import %s failed while %s: %s\n%s", import_id, state, kind, where)
                await _fail(import_id, state, "unexpected")
            await _hand_over(import_id, state)

        return job

    return wrap


@_work(State.ANALYZING)
async def analyze(import_id: uuid.UUID) -> None:
    async with SessionLocal() as session:
        row = await session.get(AtlassianImport, import_id)
        if row is None or row.state is not State.ANALYZING:
            return
        async with service.open_backup(session, row) as (backup, place):
            accounts = await accounts_by_address(session, row.workspace_id)
            # Nothing is held open in the database while the backup is read.
            await session.commit()
            writer = service.writer(Product(backup.product))
            analysis = await asyncio.to_thread(service.survey, writer, backup, place, accounts)
            product, site = Product(backup.product), service.site_of(backup, analysis)
        await service.lock(session, row)
        if row.state is not State.ANALYZING:
            return
        row.product, row.site, row.analysis = product, site, analysis
        # What was chosen before the backup was read again in another way stays.
        if not row.choices["places"] and not row.choices["people"]:
            row.choices = await service.propose(session, row)
        service.set_state(row, State.ANALYZED)
        await session.commit()


@_work(State.RUNNING)
async def run(import_id: uuid.UUID) -> None:
    async with SessionLocal() as session:
        row = await session.get(AtlassianImport, import_id)
        if row is None or row.state is not State.RUNNING:
            return
        await _require_admin(session, row)
        workspace = await session.get_one(Workspace, row.workspace_id)
        async with service.open_backup(session, row) as (backup, place):
            work = Run(row, workspace, backup, place)
            work.groups = await service.matched_groups(session, row)
            work.people = await service.people_of(session, row, backup, work.groups)
            by = await session.get_one(User, work.started_by)
            work.language = row.choices.get("language") or by.language or "en"
            writer = service.writer(row.product)
            row.edition = going_on(row.edition)
            await writer.prepare(session, work)
            await session.commit()
            try:
                if not work.cursor:
                    await require_room(_file_bytes(row))
                await work.everything(writer.phases(work))
            finally:
                await work._stop()
        await service.lock(session, row)
        if row.state is not State.RUNNING:
            return
        row.report = await count(session, row.id)
        await service.finish(session, row)
        await session.commit()


def _file_bytes(row: AtlassianImport) -> int:
    """What the files of the projects this import makes take in the storage. Of a place that is
    here from before, most of them are too."""
    made = {key for key, target in row.targets.items() if target.get("created")}
    places = (row.analysis or {}).get("places", ())
    return sum(place.get("file_bytes", 0) for place in places if place["id"] in made)


async def prove(import_id: uuid.UUID) -> None:
    """Make the document of parity of an import that ended, and then let its backup go. What
    goes wrong here is written down, and leaves the import as it is."""
    try:
        async with _alone(import_id, "atlassian_parity"), _alive(import_id, State.DONE):
            await _prove(import_id)
    except _Elsewhere:
        return
    except Exception as exc:
        kind = type(getattr(exc, "orig", None) or exc).__name__
        where = "".join(traceback.format_tb(exc.__traceback__))
        log.error("Import %s has no parity document: %s\n%s", import_id, kind, where)
        async with SessionLocal() as session:
            row = await session.get(AtlassianImport, import_id, with_for_update=True)
            if row is not None and _proving(row):
                row.parity = {"state": "failed"}
                await session.commit()


def _proving(row: AtlassianImport) -> bool:
    return row.state is State.DONE and (row.parity or {}).get("state") == "making"


async def _prove(import_id: uuid.UUID) -> None:
    from syna.atlassian_import import parity

    async with SessionLocal() as session:
        row = await session.get(AtlassianImport, import_id, with_for_update=True)
        if row is None or not _proving(row):
            return
        attempts = row.parity.get("attempts", 0)
        if attempts >= MAX_ATTEMPTS:
            raise Failed("gave_up")
        row.parity = {**row.parity, "attempts": attempts + 1}
        user = await session.get(User, row.created_by_id) if row.created_by_id else None
        own = user.language if user is not None else None
        language = row.choices.get("language") or own or "en"
        path, files = await service.local_backup(session, row)
        await session.commit()
        folder = service.work_folder(import_id) / "parity"
        await asyncio.to_thread(shutil.rmtree, folder, ignore_errors=True)
        await parity.make(import_id, path, folder, parity.About(language=language), apart=files)
        together = Path(
            await asyncio.to_thread(shutil.make_archive, str(folder), "zip", str(folder))
        )
        await service.lock(session, row)
        if not _proving(row):
            return
        await service.keep_parity(session, row, together)
        await session.commit()


async def count(session: AsyncSession, import_id: uuid.UUID) -> dict[str, dict[str, int]]:
    """The outcomes of an import, by kind and state."""
    found: dict[str, dict[str, int]] = defaultdict(dict)
    for kind, state, number in await session.execute(
        select(AtlassianOutcome.kind, AtlassianOutcome.state, func.count())
        .where(AtlassianOutcome.import_id == import_id)
        .group_by(AtlassianOutcome.kind, AtlassianOutcome.state)
    ):
        found[kind][state.value] = number
    return dict(found)


async def _require_admin(session: AsyncSession, row: AtlassianImport) -> None:
    """Whoever confirmed it may still do what they asked for."""
    if row.created_by_id is None:
        raise Failed("not_allowed")
    principal = await principal_of_user(session, row.created_by_id)
    access = await permissions.get_workspace_access(session, principal, row.workspace_id)
    if access is None or not access.role.at_least(Role.ADMIN):
        raise Failed("not_allowed")
    levels = {target["level_rank"] for target in row.targets.values()}
    if levels and max(levels) > access.clearance_rank:
        raise Failed("not_allowed")


# --- Removing ---------------------------------------------------------------

REMOVE_BATCH = 200


@_work(State.REMOVING)
async def remove(import_id: uuid.UUID) -> None:
    """Take out what the import made, a batch at a time, and leave what somebody changed."""
    async with SessionLocal() as session:
        row = await session.get(AtlassianImport, import_id)
        if row is None or row.state is not State.REMOVING:
            return
        writer = service.writer(row.product)
        kept = dict(row.report.get("kept", {}))
        await session.commit()
        for kind in writer.undo_order:
            while True:
                left = await _remove_some(row, writer, kind, kept)
                if not left:
                    break
        await service.lock(session, row)
        if row.state is not State.REMOVING:
            return
        await service.removed(session, row, kept)
        await session.commit()


async def _remove_some(
    row: AtlassianImport, writer: Writer, kind: str, kept: dict[str, int]
) -> bool:
    async with SessionLocal() as session:
        await hold.wait_for_changes(session, [row.workspace_id])
        if not await service.advance(session, row.id, State.REMOVING, attempts=0):
            raise Stopped
        if await hold.is_held(session, row.workspace_id):
            raise Stopped
        # The last ones first: what is inside before what holds it.
        objects = list(
            await session.scalars(
                select(AtlassianObject)
                .where(AtlassianObject.import_id == row.id, AtlassianObject.kind == kind)
                .order_by(
                    AtlassianObject.created_at.desc(),
                    AtlassianObject.mark["n"].as_integer().desc().nulls_last(),
                    AtlassianObject.id,
                )
                .limit(REMOVE_BATCH)
            )
        )
        if not objects:
            return False
        ids = [one.id for one in objects]
        left = await writer.undo(session, kind, objects)
        if left:
            kept[kind] = kept.get(kind, 0) + len(left)
            await service.advance(
                session, row.id, State.REMOVING, report={**row.report, "kept": kept}
            )
        # What stays is of the workspace now, and of no import: a new one finds it there.
        await session.execute(
            update(AtlassianObject).where(AtlassianObject.id.in_(left)).values(import_id=None)
        )
        await session.execute(
            delete(AtlassianObject).where(
                AtlassianObject.id.in_(ids), AtlassianObject.id.not_in(left)
            )
        )
        await session.commit()
        return True


__all__ = [
    "AtlassianReader",
    "Failed",
    "Phase",
    "Run",
    "Step",
    "Stopped",
    "Writer",
    "analyze",
    "count",
    "prove",
    "remove",
    "run",
    "there",
]
