"""The sync engine: runs connectors and writes what they emit into the memory.

Everything a connection imports, from a pull or from a webhook, goes through
:class:`Writer`, so both follow the same rules: the project, level and audience
of the connection, or of the routing rule that takes a new item (see
``syna.connections.routing``), the top level for items the source restricts,
and a flag for a person when the source stops restricting one.

A run (:func:`run_sync`) holds a lease on its connection so only one runs at a
time. Items are written in the transaction that persists the next checkpoint,
so a run that stops anywhere loses nothing and the next one resumes from the
last checkpoint. When a run ends, :func:`_finish` records its totals in one
audit event and decides when the next one happens.
"""

import dataclasses
import json
import logging
import random
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import aclosing, asynccontextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from pydantic import ValidationError
from sqlalchemy import case, delete, exists, func, or_, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from syna_connector_sdk import (
    Capability,
    Checkpoint,
    Connector,
    Context,
    Item,
    ItemDelete,
    ItemEvent,
    ItemUpsert,
    UnsupportedOperationError,
    WebhookRequest,
    WebhookResponse,
    WebhookResult,
    open_context,
)

from syna import crypto, events, jobs, net, permissions
from syna.audiences.service import delete_audience
from syna.auth.models import User
from syna.auth.principal import principal_of_user
from syna.automations import gradual
from syna.config import get_settings
from syna.connections import registry
from syna.connections.errors import (
    DestinationBlocked,
    EngineError,
    Problem,
    ProblemCode,
    Sentence,
    connector_missing,
    problem_of,
    secrets_unreadable,
)
from syna.connections.models import (
    Connection,
    ConnectionRun,
    ConnectionState,
    DeliveryStatus,
    RestrictedItem,
    RestrictionState,
    RoutedItem,
    RoutingRule,
    RunStatus,
    RunTrigger,
    UnroutedItem,
    WebhookDelivery,
)
from syna.connections.routing import Destination, Hold, Routes
from syna.db import SessionLocal
from syna.files.reader import DocumentReader
from syna.google import connections as google_connections
from syna.memory import service as memory
from syna.memory.content import SourceItem
from syna.memory.models import MemoryItem
from syna.memory.service import UpsertOutcome
from syna.permissions import Role
from syna.workspaces import hold
from syna.workspaces.models import ConfidentialityLevel

logger = logging.getLogger("syna.connections")

#: How long a run owns its connection without reaching a checkpoint.
LEASE = timedelta(minutes=10)
#: Consecutive failed runs after which a connection stops and waits for a person.
MAX_FAILURES = 5
#: Longest wait between two attempts after failures.
MAX_BACKOFF = timedelta(hours=6)
#: Item-level problems kept on a run.
MAX_RUN_ERRORS = 10

Sleep = Callable[[float], Awaitable[None]]


# --- Secrets and context ----------------------------------------------------


def read_secrets(connection: Connection) -> dict[str, str]:
    if not connection.secrets:
        return {}
    try:
        return json.loads(crypto.decrypt(connection.secrets))
    except crypto.DecryptionError:
        raise secrets_unreadable() from None


def write_secrets(connection: Connection, values: Mapping[str, str]) -> None:
    connection.secrets = crypto.encrypt(json.dumps(dict(values))) if values else None
    connection.secret_fields = sorted(values)


def get_connector(connection: Connection) -> Connector:
    connector = registry.get_connector(connection.connector_key)
    if connector is None:
        raise connector_missing(connection.connector_key)
    return connector


def has_capability(connection: Connection, capability: Capability) -> bool:
    connector = registry.get_connector(connection.connector_key)
    return connector is not None and capability in connector.manifest.capabilities


def destination_allowlist() -> net.Allowlist:
    """Where a connection may reach besides public addresses (SYNA_CONNECTOR_ALLOWED_HOSTS)."""
    return net.Allowlist.parse(get_settings().connector_allowed_hosts)


class _GuardedTransport(httpx.AsyncBaseTransport):
    """The transport of every connector request: public addresses and allowed hosts only.

    Every request is checked, the hops of a redirect included, and the address is
    checked again when the connection opens (see ``syna.net``). A client on an
    explicit transport ignores the proxy settings of the environment.
    """

    def __init__(self, allow: net.Allowlist) -> None:
        self._allow = allow
        self._inner = net.guarded_transport(allow)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        try:
            net.check_url(str(request.url), allow=self._allow)
            return await self._inner.handle_async_request(request)
        except net.BlockedDestination:
            raise DestinationBlocked(request.url.host) from None

    async def aclose(self) -> None:
        await self._inner.aclose()


@asynccontextmanager
async def connection_context(
    connection: Connection,
    *,
    cursor: Mapping[str, Any] | None = None,
    persist_cursor: Callable[[], Awaitable[None]] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    sleep: Sleep | None = None,
) -> AsyncIterator[tuple[Connector, Context]]:
    """The connector of a connection and a context with its settings and secrets.

    A connection that signs in with the Google account of its owner gets the credentials of
    that account (``syna.google.connections``) instead of stored secrets. Requests go through
    :class:`_GuardedTransport` unless a test passes its own transport.
    """
    connector = get_connector(connection)
    options: dict[str, Any] = {"transport": transport or _GuardedTransport(destination_allowlist())}
    if sleep is not None:
        options["sleep"] = sleep
    config, secrets = connection.config, read_secrets(connection)
    signed_in = await google_connections.credentials(connection)
    if signed_in is not None:
        config, secrets = signed_in
    async with open_context(
        connector.manifest,
        connection_id=str(connection.id),
        config=config,
        secrets=secrets,
        cursor=dict(cursor or {}),
        persist_cursor=persist_cursor,
        files=DocumentReader(),
        **options,
    ) as ctx:
        yield connector, ctx


# --- Writing what a connection emits ----------------------------------------


@dataclass
class Counts:
    seen: int = 0
    created: int = 0
    updated: int = 0
    deleted: int = 0
    skipped: int = 0
    failed: int = 0
    errors: list[dict[str, Any]] = field(default_factory=list)
    # Where what was written, held or removed is: (project, level, audience) of an item,
    # (workspace, private) of what waits. Only who reads all of it sees the totals.
    items: set[tuple[uuid.UUID, int, uuid.UUID | None]] = field(default_factory=set)
    holds: set[tuple[uuid.UUID, bool]] = field(default_factory=set)
    # Something counted or named has no place that can be told: the totals stay withheld.
    unknown: bool = False

    def copy(self) -> "Counts":
        return Counts(
            **{
                **asdict(self),
                "errors": list(self.errors),
                "items": set(self.items),
                "holds": set(self.holds),
            }
        )

    def reach(self) -> list[dict[str, Any]] | None:
        """Where the run reached, as stored with it (see ``syna.connections.service``);
        None when that cannot be told."""
        if self.unknown:
            return None
        return [
            {
                "project_id": str(project_id),
                "level_rank": level_rank,
                "audience_id": str(audience_id) if audience_id else None,
            }
            for project_id, level_rank, audience_id in sorted(self.items, key=str)
        ] + [
            {"workspace_id": str(workspace_id), "private": private}
            for workspace_id, private in sorted(self.holds, key=str)
        ]

    def fail(self, external_id: str | None, sentence: Sentence) -> None:
        self.failed += 1
        if len(self.errors) < MAX_RUN_ERRORS:
            self.errors.append(
                {
                    "external_id": external_id,
                    "message": sentence.text,
                    "code": sentence.code,
                    "params": dict(sentence.params),
                }
            )


async def top_level_rank(session: AsyncSession, workspace_id: uuid.UUID) -> int:
    return await session.scalar(
        select(func.max(ConfidentialityLevel.rank)).where(
            ConfidentialityLevel.workspace_id == workspace_id
        )
    )


class NotStored(EngineError):
    """An item could not be stored: what was not committed is rolled back and tried again.

    The message names no item: it is shown to whoever sees the connection, who may not be
    allowed to read it. The server log has its external id.
    """

    def __init__(self, external_id: str | None) -> None:
        logger.error("Item %s of the source could not be stored", external_id)
        super().__init__(
            Problem.of(
                ProblemCode.INTERNAL_ERROR,
                "An item of the source could not be stored.",
                "Nothing to do: it is tried again automatically. If it keeps failing, an "
                "operator finds the details in the server log.",
                message_code="connection.item_not_stored",
                fix_code="connection.fix.item_not_stored",
            )
        )


class Writer:
    """Applies item events of one connection through the memory service.

    Each event runs in a savepoint. An item the source sends invalid is counted
    as failed and the others go on; its stored version, if any, counts as seen so
    that a sweep keeps it, and goes up to the top level at once when the source
    now restricts it. Any other failure raises :class:`NotStored`, so the caller
    rolls back what it has not committed and tries it all again later: nothing
    is skipped for good. The caller owns the transaction, and calls :meth:`release`
    once it ends: the routing rules are loaded again, their authors checked again,
    in each transaction that writes.

    A connection that routes (see ``syna.connections.routing``) sends a new item where
    its rules decide, and keeps one they cannot place yet waiting as an unrouted item
    (counted as skipped). An item already imported keeps its place either way. The
    writers of one item, from a pull and from a webhook, take turns on it, so it is
    either imported or waiting, never both.
    """

    def __init__(
        self, connection: Connection, top_rank: int, seen_at: datetime, *, first: bool = False
    ) -> None:
        self.connection = connection
        self.connection_id = connection.id
        self.workspace_id = connection.workspace_id
        self.project_id = connection.project_id
        self.level_rank = connection.level_rank
        self.audience_id = connection.audience_id
        self.source_type = connection.connector_key
        self.seen_at = seen_at
        self.routes: Routes | None = None
        self.counts = Counts()
        #: Part of a first or full import: none of its items starts the rules at once.
        self.first = first
        self._import = gradual.Import()
        self._prepared = False
        self._has_restrictions: bool | None = None

    @classmethod
    async def of(
        cls,
        session: AsyncSession,
        connection: Connection,
        seen_at: datetime,
        *,
        first: bool = False,
    ) -> "Writer":
        top_rank = await top_level_rank(session, connection.workspace_id)
        return cls(connection, top_rank, seen_at, first=first)

    def large_import(self) -> gradual.Import | None:
        """The large import the next item belongs to, if the run has become one."""
        written = self.counts.created + self.counts.updated
        return self._import if self.first or written >= gradual.AT_ONCE else None

    def release(self) -> None:
        """The transaction ended: the next write loads the rules and checks them again."""
        self._prepared = False
        self._has_restrictions = None

    async def prepare(self, session: AsyncSession) -> Routes | None:
        if not self._prepared:
            self.routes = await Routes.load(session, self.connection)
            self._prepared = True
        return self.routes

    async def _top(self, session: AsyncSession, workspace_id: uuid.UUID | None = None) -> int:
        """The top level now: one added while the import runs is above the one it began with."""
        return await top_level_rank(session, workspace_id or self.workspace_id)

    async def apply(self, session: AsyncSession, event: ItemEvent) -> None:
        self.counts.seen += 1
        external_id = None
        if isinstance(event, ItemUpsert):
            external_id = event.item.external_id
        elif isinstance(event, ItemDelete):
            external_id = event.external_id
        try:
            await self.prepare(session)
            with gradual.importing(self.large_import()):
                async with session.begin_nested():
                    await self._apply(session, event)
        except Exception as exc:
            logger.exception("Could not store an item of connection %s", self.connection_id)
            raise NotStored(external_id) from exc

    async def _apply(self, session: AsyncSession, event: ItemEvent) -> None:
        if isinstance(event, ItemUpsert):
            try:
                source = storable(event.item)
            except ValidationError as exc:
                self.counts.fail(event.item.external_id, _invalid_item(exc))
                await self._invalid(session, event.item)
            else:
                await self._upsert(session, event.item, source)
        elif isinstance(event, ItemDelete):
            await self._delete(session, event.external_id, prefix=event.prefix)
        else:
            raise TypeError(f"not an item event: {type(event).__name__}")

    async def _lock_item(self, session: AsyncSession, external_id: str) -> None:
        """Take turns with the other writers of this item until the transaction ends."""
        key = f"connection-item:{self.connection_id}:{external_id}"
        await session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0))))

    async def _lock_family(
        self, session: AsyncSession, external_id: str, parent_external_id: str | None
    ) -> None:
        """Take turns with the writers of the item and of its parent, the parent first as
        every writer does: a child that starts waiting for its parent and that parent
        arriving never miss each other."""
        if parent_external_id is not None and parent_external_id != external_id:
            await self._lock_item(session, parent_external_id)
        await self._lock_item(session, external_id)

    async def _invalid(self, session: AsyncSession, item: Item) -> None:
        """The source still has the item, although its new version cannot be stored.

        The stored version stays and counts as seen; when the source now restricts the
        item, it goes up at once, so it is never more readable than the source says.
        """
        await self._lock_item(session, item.external_id)
        stored = (
            await session.execute(
                update(MemoryItem)
                .where(
                    MemoryItem.connection_id == self.connection_id,
                    MemoryItem.external_id == item.external_id,
                )
                .values(last_seen_at=self.seen_at, updated_at=MemoryItem.updated_at)
                .returning(
                    MemoryItem.id,
                    MemoryItem.workspace_id,
                    MemoryItem.project_id,
                    MemoryItem.level_rank,
                    MemoryItem.audience_id,
                )
            )
        ).one_or_none()
        if stored is not None:
            level_rank = stored.level_rank
            if item.restricted:
                level_rank = max(level_rank, await self._top(session, stored.workspace_id))
                await self._restrict(session, stored.id, level_rank)
            self.counts.items.add((stored.project_id, level_rank, stored.audience_id))
        waiting = (
            await session.execute(
                update(UnroutedItem)
                .where(
                    UnroutedItem.connection_id == self.connection_id,
                    UnroutedItem.external_id == item.external_id,
                )
                .values(
                    last_seen_at=self.seen_at,
                    restricted=UnroutedItem.restricted | item.restricted,
                    source_restricted=UnroutedItem.source_restricted | item.restricted,
                )
                .returning(UnroutedItem.workspace_id, UnroutedItem.private)
            )
        ).all()
        self.counts.holds.update(tuple(row) for row in waiting)
        if stored is None and not waiting:
            # Seen for the first time, and named among the errors of the run.
            if self.routes is None:
                # It would go to the connection's own target, restricted or not.
                assert self.project_id is not None
                top_rank = await self._top(session)
                self.counts.items.add((self.project_id, top_rank, self.audience_id))
            else:
                # Where the rules would send it cannot be told: nobody reads the details.
                self.counts.unknown = True

    async def _upsert(self, session: AsyncSession, item: Item, source: SourceItem) -> None:
        latest = sticky = item.restricted
        if self.routes is None:
            top_rank = await self._top(session)
            assert self.project_id is not None
            assert self.level_rank is not None
            result = await memory.upsert_source_item(
                session,
                connection_id=self.connection_id,
                project_id=self.project_id,
                level_rank=top_rank if item.restricted else self.level_rank,
                source_type=self.source_type,
                item=source,
                seen_at=self.seen_at,
                audience_id=self.audience_id,
            )
        else:
            routed = await self._routed(session, self.routes, item, source)
            if routed is None:
                return
            result, latest, sticky = routed
        self._count(result)
        await self._after_write(session, result, latest, sticky)

    def _count(self, result: memory.UpsertResult) -> None:
        if result.outcome is UpsertOutcome.CREATED:
            self.counts.created += 1
        elif result.outcome is UpsertOutcome.UPDATED:
            self.counts.updated += 1
        else:
            self.counts.skipped += 1

    async def _after_write(
        self, session: AsyncSession, result: memory.UpsertResult, restricted: bool, kept: bool
    ) -> None:
        """Restrict what the source restricts, at the top level of the workspace the item is
        in (the stored one, whoever wrote it first). ``restricted``: the latest version is;
        ``kept``: it was restricted while it waited, and stays so until a person agrees to
        lower it. A version older than the stored one changes nothing."""
        stored = result.item
        level_rank = stored.level_rank
        if result.outcome is not UpsertOutcome.STALE:
            if restricted or kept:
                level_rank = max(level_rank, await self._top(session, stored.workspace_id))
                await self._restrict(session, stored.id, level_rank)
            if not restricted and (kept or await self._any_restriction(session)):
                await self._flag_lifted(session, stored.id)
        self.counts.items.add((stored.project_id, level_rank, stored.audience_id))

    async def _routed(
        self, session: AsyncSession, routes: Routes, item: Item, source: SourceItem
    ) -> tuple[memory.UpsertResult, bool, bool] | None:
        """Write the item where it is or where the rules send it; None when it waits.

        Returns whether the latest version the source sent is restricted, and whether the
        item was restricted while it waited. Both follow the order of the versions: an older
        delivery than what waits changes neither."""
        await self._lock_family(session, item.external_id, _parent_of(source))
        stored = (
            await session.execute(
                select(
                    MemoryItem.id,
                    MemoryItem.workspace_id,
                    MemoryItem.project_id,
                    MemoryItem.level_rank,
                    MemoryItem.audience_id,
                    MemoryItem.source_updated_at,
                ).where(
                    MemoryItem.connection_id == self.connection_id,
                    MemoryItem.external_id == item.external_id,
                )
            )
        ).one_or_none()
        held = await self._held(session, item.external_id)
        if stored is not None:
            if held is not None:
                await session.delete(held)
            restricted_at = await session.scalar(
                select(RestrictedItem.source_updated_at).where(RestrictedItem.item_id == stored.id)
            )
            if _stale(source, restricted_at):
                # Older than a version the source restricted, whose content was withheld:
                # it changes nothing, and lifts nothing.
                await session.execute(
                    update(MemoryItem)
                    .where(MemoryItem.id == stored.id)
                    .values(last_seen_at=self.seen_at, updated_at=MemoryItem.updated_at)
                )
                self.counts.items.add((stored.project_id, stored.level_rank, stored.audience_id))
                self.counts.skipped += 1
                return None
            if (
                item.restricted
                and stored.workspace_id != self.workspace_id
                and not _stale(source, stored.source_updated_at)
            ):
                # A rule filed it in another workspace, where what the source restricts
                # never goes: the copy there keeps its content and rises to the top level.
                await session.execute(
                    update(MemoryItem)
                    .where(MemoryItem.id == stored.id)
                    .values(last_seen_at=self.seen_at, updated_at=MemoryItem.updated_at)
                )
                top_rank = await self._top(session, stored.workspace_id)
                await self._restrict(session, stored.id, top_rank, source.updated_at)
                self.counts.items.add(
                    (stored.project_id, max(stored.level_rank, top_rank), stored.audience_id)
                )
                self.counts.skipped += 1
                return None
            # Imported already: it keeps its place, its level and its audience.
            result = await memory.upsert_source_item(
                session,
                connection_id=self.connection_id,
                project_id=stored.project_id,
                level_rank=stored.level_rank,
                source_type=self.source_type,
                item=source,
                seen_at=self.seen_at,
                audience_id=stored.audience_id,
            )
            return result, item.restricted, False
        latest = item.restricted
        if held is not None and _older(source, held):
            # An older delivery than what waits: what waits stays the content.
            source = SourceItem.model_validate(held.item)
            latest = held.source_restricted
        kept = latest or (held is not None and held.restricted)
        decision = self._guard(await routes.decide(session, source), kept, held)
        if isinstance(decision, Hold):
            await self._hold(session, source, decision, kept, latest, held)
            return None
        return await self._create(session, source, decision, kept), latest, kept

    async def _held(self, session: AsyncSession, external_id: str) -> UnroutedItem | None:
        return await session.scalar(
            select(UnroutedItem)
            .where(
                UnroutedItem.connection_id == self.connection_id,
                UnroutedItem.external_id == external_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )

    def _guard(
        self, decision: Destination | Hold, restricted: bool, held: UnroutedItem | None
    ) -> Destination | Hold:
        """What the rules decided, within the limits of where the item already waits.

        An item that waits in a workspace is filed there or nowhere: a later rule never
        moves it to another one, nor below the level or outside the privacy it waits with.
        What the source restricts never leaves the workspace of the connection through a
        rule: it waits there for a person.
        """
        # Where the connection keeps what it cannot place: where the item already waits for
        # that reason, even once the fallback moved, or the connection's workspace.
        home = held.workspace_id if held is not None and held.home else self.workspace_id
        pinned = (
            held is not None
            and not held.awaiting_parent
            # Held back in the connection's workspace while its rule could not file: the
            # rule goes on once it is saved again.
            and not (held.rule_id is not None and held.rule_id == decision.rule_id and held.home)
        )
        if isinstance(decision, Destination):
            # Restricted or not, never below the floor or outside the privacy it waits with.
            if held is not None and _below(decision, held):
                return _waits(held.workspace_id, held.rule_id, decision)
            if pinned and decision.workspace_id != held.workspace_id:
                return _waits(held.workspace_id, held.rule_id, decision)
            if restricted and decision.workspace_id != home:
                return _waits(home, decision.rule_id, decision)
            return decision
        if decision.awaiting_parent:
            return replace(decision, workspace_id=home)
        if restricted:
            return _waits(home, decision.rule_id, decision)
        if pinned and decision.workspace_id != held.workspace_id:
            return _waits(held.workspace_id, held.rule_id, decision)
        if decision.workspace_id == self.workspace_id:
            return replace(decision, workspace_id=home)
        return decision

    async def _create(
        self, session: AsyncSession, source: SourceItem, destination: Destination, restricted: bool
    ) -> memory.UpsertResult:
        assert source.external_id is not None
        top_rank = await self._top(session, destination.workspace_id)
        result = await memory.upsert_source_item(
            session,
            connection_id=self.connection_id,
            project_id=destination.project_id,
            level_rank=top_rank if restricted else destination.level_rank,
            source_type=self.source_type,
            item=source,
            seen_at=self.seen_at,
            audience_id=destination.audience_id,
        )
        if result.outcome is UpsertOutcome.CREATED:
            session.add(
                RoutedItem(
                    item_id=result.item.id,
                    connection_id=self.connection_id,
                    rule_id=destination.rule_id,
                    via=destination.via,
                    level_rank=destination.level_rank,
                    workspace_id=result.item.workspace_id,
                    project_id=result.item.project_id,
                )
            )
        await session.execute(
            delete(UnroutedItem).where(
                UnroutedItem.connection_id == self.connection_id,
                UnroutedItem.external_id == source.external_id,
            )
        )
        await session.flush()
        await self._adopt(session, source.external_id)
        return result

    async def _hold(
        self,
        session: AsyncSession,
        source: SourceItem,
        hold: Hold,
        restricted: bool,
        latest: bool,
        held: UnroutedItem | None,
    ) -> None:
        """Keep the item out of the memory until a person or a rule files it."""
        assert source.external_id is not None
        if held is None:
            held = UnroutedItem(connection_id=self.connection_id, external_id=source.external_id)
            session.add(held)
        self._place(held, hold.workspace_id)
        held.rule_id = hold.rule_id
        held.awaiting_parent = hold.awaiting_parent
        held.parent_external_id = source.parent_external_id
        held.item = source.model_dump(mode="json")
        held.source_updated_at = source.updated_at
        held.restricted = restricted
        held.source_restricted = latest
        held.last_seen_at = self.seen_at
        await self._keep_floor(session, held, hold)
        await session.flush()
        self.counts.skipped += 1
        self.counts.holds.add((held.workspace_id, held.private))
        if not hold.awaiting_parent:
            # The children waiting for it wait with it, at its floor and privacy too.
            await session.execute(
                update(UnroutedItem)
                .where(
                    UnroutedItem.connection_id == self.connection_id,
                    UnroutedItem.parent_external_id == source.external_id,
                    UnroutedItem.awaiting_parent,
                )
                .values(
                    # What the source restricts stays where the connection keeps it.
                    workspace_id=case(
                        (UnroutedItem.restricted, UnroutedItem.workspace_id),
                        else_=hold.workspace_id,
                    ),
                    home=case((UnroutedItem.restricted, UnroutedItem.home), else_=held.home),
                    rule_id=hold.rule_id,
                    awaiting_parent=False,
                    min_level_rank=func.greatest(UnroutedItem.min_level_rank, held.min_level_rank),
                    private=UnroutedItem.private | held.private,
                )
            )

    def _place(self, held: UnroutedItem, workspace_id: uuid.UUID) -> None:
        """Where the item waits now, and whether that is where the connection keeps what it
        cannot place (see :meth:`_guard`)."""
        held.home = workspace_id == self.workspace_id or (
            bool(held.home) and held.workspace_id == workspace_id
        )
        held.workspace_id = workspace_id

    async def _keep_floor(self, session: AsyncSession, held: UnroutedItem, hold: Hold) -> None:
        """Raise the floor and the privacy the item waits with to what held it and to the
        connection's own; they never go down. A level asked for elsewhere is kept up to the
        top level of the workspace it waits in."""
        levels = [held.min_level_rank, hold.level_rank, self.level_rank]
        floor = max((level for level in levels if level is not None), default=None)
        if floor is not None:
            floor = min(floor, await self._top(session, held.workspace_id))
        held.min_level_rank = floor
        held.private = bool(held.private) or hold.private or self.audience_id is not None

    async def _adopt(self, session: AsyncSession, external_id: str) -> None:
        """The parent some items waited for is imported: they follow it now."""
        children = await session.scalars(
            select(UnroutedItem.external_id)
            .where(
                UnroutedItem.connection_id == self.connection_id,
                UnroutedItem.parent_external_id == external_id,
                UnroutedItem.awaiting_parent,
            )
            .order_by(UnroutedItem.external_id)
        )
        for child in list(children):
            await self.file_waiting(session, child, awaiting=True)

    async def file_waiting(
        self, session: AsyncSession, external_id: str, *, awaiting: bool = False
    ) -> bool:
        """Route an item that waits, from the content it was kept with; True once filed.

        ``awaiting``: one waiting for its parent; otherwise one waiting for a rule or a
        person.
        """
        routes = await self.prepare(session)
        if routes is None:
            return False
        parent = await session.scalar(
            select(UnroutedItem.parent_external_id).where(
                UnroutedItem.connection_id == self.connection_id,
                UnroutedItem.external_id == external_id,
            )
        )
        await self._lock_family(session, external_id, parent)
        held = await self._held(session, external_id)
        if held is None or held.awaiting_parent is not awaiting:
            return False  # Filed or deleted meanwhile, or waiting for something else now.
        source = SourceItem.model_validate(held.item)
        restricted, latest = held.restricted, held.source_restricted
        decision = self._guard(await routes.decide(session, source), restricted, held)
        if isinstance(decision, Hold):
            if not (decision.awaiting_parent and held.awaiting_parent):
                self._place(held, decision.workspace_id)
                held.rule_id = decision.rule_id
                held.awaiting_parent = decision.awaiting_parent
            await self._keep_floor(session, held, decision)
            await session.flush()
            return False
        result = await self._create(session, source, decision, restricted)
        self._count(result)
        await self._after_write(session, result, latest, restricted)
        return True

    async def lock_waiting(
        self, session: AsyncSession, waiting_id: uuid.UUID
    ) -> UnroutedItem | None:
        """An item that waits, locked like every writer of it locks it; None once gone."""
        external_id = await session.scalar(
            select(UnroutedItem.external_id).where(
                UnroutedItem.id == waiting_id, UnroutedItem.connection_id == self.connection_id
            )
        )
        if external_id is None:
            return None
        await self._lock_item(session, external_id)
        held = await self._held(session, external_id)
        return held if held is not None and held.id == waiting_id else None

    async def file_to(
        self, session: AsyncSession, external_id: str, destination: Destination
    ) -> MemoryItem | None:
        """File an item that waits where a person chose; None when it no longer waits."""
        await self.prepare(session)
        await self._lock_item(session, external_id)
        held = await self._held(session, external_id)
        if held is None:
            return None
        restricted, latest = held.restricted, held.source_restricted
        result = await self._create(
            session, SourceItem.model_validate(held.item), destination, restricted
        )
        await self._after_write(session, result, latest, restricted)
        return result.item

    async def _delete(self, session: AsyncSession, external_id: str, *, prefix: bool) -> None:
        if prefix:
            own = MemoryItem.external_id.startswith(external_id, autoescape=True)
            parent = MemoryItem.parent_external_id.startswith(external_id, autoescape=True)
        else:
            own = MemoryItem.external_id == external_id
            parent = MemoryItem.parent_external_id == external_id
        # Where what goes was: descendants share the project of their root.
        places = await session.execute(
            select(MemoryItem.project_id, func.max(MemoryItem.level_rank), MemoryItem.audience_id)
            .where(MemoryItem.connection_id == self.connection_id, or_(own, parent))
            .group_by(MemoryItem.project_id, MemoryItem.audience_id)
        )
        self.counts.items.update(tuple(row) for row in places)
        removed = await memory.delete_source_item(
            session, connection_id=self.connection_id, external_id=external_id, prefix=prefix
        )
        removed += await _drop_unrouted(
            session, self.connection_id, external_id, prefix=prefix, holds=self.counts.holds
        )
        if removed:
            self.counts.deleted += 1
        else:
            self.counts.skipped += 1

    async def _any_restriction(self, session: AsyncSession) -> bool:
        if self._has_restrictions is None:
            self._has_restrictions = await session.scalar(
                select(exists().where(RestrictedItem.connection_id == self.connection_id))
            )
        return self._has_restrictions

    async def _restrict(
        self,
        session: AsyncSession,
        item_id: uuid.UUID,
        top_rank: int,
        version: datetime | None = None,
    ) -> None:
        """Keep the item at the top level of its workspace, whatever level it had before.

        ``version``: when the source changed the restricted version, kept even when its
        content is not, so that no older version lifts the restriction."""
        await memory.restrict_source_item(session, item_id, top_rank)
        statement = insert(RestrictedItem).values(
            connection_id=self.connection_id,
            item_id=item_id,
            state=RestrictionState.RESTRICTED,
            source_updated_at=version,
        )
        await session.execute(
            statement.on_conflict_do_update(
                index_elements=[RestrictedItem.item_id],
                set_={
                    "state": RestrictionState.RESTRICTED,
                    "lifted_at": None,
                    # NULLs aside: the latest version seen restricted.
                    "source_updated_at": func.greatest(
                        RestrictedItem.source_updated_at, statement.excluded.source_updated_at
                    ),
                },
            )
        )
        self._has_restrictions = True

    async def _flag_lifted(self, session: AsyncSession, item_id: uuid.UUID) -> None:
        """The source no longer restricts it: never lower it here, ask a person."""
        await session.execute(
            update(RestrictedItem)
            .where(
                RestrictedItem.item_id == item_id,
                RestrictedItem.state == RestrictionState.RESTRICTED,
            )
            .values(state=RestrictionState.LIFTED, lifted_at=func.now())
        )


def _waits(
    workspace_id: uuid.UUID, rule_id: uuid.UUID | None, decision: Destination | Hold
) -> Hold:
    """A hold instead of what was decided, with the level and the privacy it asked for."""
    if isinstance(decision, Hold):
        level_rank, private = decision.level_rank, decision.private
    else:
        level_rank, private = decision.level_rank, decision.audience_id is not None
    return Hold(workspace_id, rule_id, level_rank=level_rank, private=private)


def _parent_of(source: SourceItem) -> str | None:
    """The parent a writer of the item takes turns with: none for a scope of the source."""
    return None if source.parent_is_scope else source.parent_external_id


def _below(destination: Destination, held: UnroutedItem) -> bool:
    """Whether a destination is below the level, or outside the privacy, an item waits with."""
    if held.private and destination.audience_id is None:
        return True
    return held.min_level_rank is not None and destination.level_rank < held.min_level_rank


def _older(source: SourceItem, held: UnroutedItem) -> bool:
    """Whether the source sent an older version than the one that waits."""
    return _stale(source, held.source_updated_at)


def _stale(source: SourceItem, kept: datetime | None) -> bool:
    """Whether the source sent an older version than the one kept."""
    return source.updated_at is not None and kept is not None and source.updated_at < kept


async def _drop_unrouted(
    session: AsyncSession,
    connection_id: uuid.UUID,
    external_id: str,
    *,
    prefix: bool,
    holds: set[tuple[uuid.UUID, bool]],
) -> int:
    """The source deleted an item: what waits of it, and of its children, goes too."""
    if prefix:
        own = UnroutedItem.external_id.startswith(external_id, autoescape=True)
        parent = UnroutedItem.parent_external_id.startswith(external_id, autoescape=True)
    else:
        own = UnroutedItem.external_id == external_id
        parent = UnroutedItem.parent_external_id == external_id
    dropped = (
        await session.execute(
            delete(UnroutedItem)
            .where(UnroutedItem.connection_id == connection_id, or_(own, parent))
            .returning(UnroutedItem.workspace_id, UnroutedItem.private)
        )
    ).all()
    holds.update((row.workspace_id, row.private) for row in dropped)
    return len(dropped)


def _limit(column: Any) -> int:
    return column.property.columns[0].type.length


_URL_LIMIT = _limit(MemoryItem.url)
_AUTHOR_LIMIT = _limit(MemoryItem.author_name)
_AUTHOR_ID_LIMIT = _limit(MemoryItem.author_external_id)
_LABEL_LIMIT = MemoryItem.labels.property.columns[0].type.item_type.length


def storable(item: Item) -> SourceItem:
    """The item as the memory stores it; raises ``ValidationError`` when it cannot be.

    What only describes the item is fitted to what storage keeps instead of failing it:
    a link too long to keep is dropped, a long author name or label is cut, an author id
    too long to keep is dropped, and NUL characters leave the title and the body. Its
    identity, type and parent are never changed: those make the item invalid.
    """
    data = item.model_dump()
    if data["url"] is not None and len(data["url"]) > _URL_LIMIT:
        data["url"] = None
    if author := data["author"]:
        author["name"] = author["name"][:_AUTHOR_LIMIT]
        if author["external_id"] is not None and len(author["external_id"]) > _AUTHOR_ID_LIMIT:
            author["external_id"] = None
    data["labels"] = tuple(label[:_LABEL_LIMIT] for label in data["labels"])
    for key in ("title", "body"):
        if data[key]:
            data[key] = data[key].replace("\x00", "")
    return SourceItem.model_validate(data)


def _invalid_item(exc: ValidationError) -> Sentence:
    fields = sorted({".".join(str(part) for part in error["loc"]) for error in exc.errors()} - {""})
    return Sentence(
        "connection.item.invalid",
        f"This item could not be stored: invalid {', '.join(fields) or 'content'}.",
        {"fields": fields},
    )


# --- Runs -------------------------------------------------------------------


@dataclass
class _Run:
    """What a run needs once its first transaction is over."""

    id: uuid.UUID
    connection: Connection
    token: uuid.UUID
    cursor: dict[str, Any]
    trigger: RunTrigger
    full: bool
    started_at: datetime


class _Stop(Exception):
    """The run lost its lease or its connection is no longer active."""

    def __init__(self, status: RunStatus, sentence: Sentence) -> None:
        super().__init__(sentence.text)
        self.status = status
        self.sentence = sentence

    @property
    def message(self) -> str:
        return self.sentence.text


#: The connector has nothing to pull with these settings: it only receives webhooks.
_NOTHING_TO_PULL = _Stop(
    RunStatus.SUCCEEDED,
    Sentence(
        "connection.run.nothing_to_pull",
        "Nothing to import: with its current settings, this connection only receives the "
        "changes its source sends.",
    ),
)


def _now() -> datetime:
    return datetime.now(UTC)


def next_scheduled(connection: Connection, now: datetime | None = None) -> datetime | None:
    """The next regular sync: the interval plus a little jitter, so runs spread out."""
    if not has_capability(connection, Capability.PULL):
        return None
    interval = timedelta(minutes=connection.sync_interval_minutes)
    jitter = min(interval * 0.1, timedelta(minutes=5)) * random.random()
    return (now or _now()) + interval + jitter


def _backoff(failures: int, retry_after: float | None) -> timedelta:
    delay = min(timedelta(minutes=4 ** max(failures - 1, 0)), MAX_BACKOFF)
    if retry_after is not None:
        delay = max(delay, timedelta(seconds=retry_after))
    return delay * random.uniform(1.0, 1.1)


OWNER_NOT_ALLOWED = Sentence(
    "connection.state.owner_not_allowed",
    "Paused because this workspace no longer lets its owner connect sources of their own.",
)


async def owner_problem(session: AsyncSession, connection: Connection) -> Sentence | None:
    """Why the owner of a personal connection can no longer feed it, or None."""
    if connection.owner_id is None:
        return None
    active = await session.scalar(select(User.is_active).where(User.id == connection.owner_id))
    principal = await principal_of_user(session, connection.owner_id)
    access = await permissions.get_project_access(session, principal, connection.project_id)
    if (
        not active
        or access is None
        or not access.role.at_least(Role.EDITOR)
        or access.clearance_rank < connection.level_rank
    ):
        return Sentence(
            "connection.state.owner_cannot_add",
            "Paused because its owner can no longer add content to the target project "
            "at this level.",
        )
    workspace = await permissions.get_workspace_access(session, principal, connection.workspace_id)
    if workspace is not None and not workspace.role.at_least(Role.EDITOR):
        # Somebody who writes in this project alone: what they connected goes on.
        workspace = dataclasses.replace(workspace, role=Role.EDITOR)
    if workspace is None or not await permissions.is_allowed(
        session, workspace, permissions.Action.PERSONAL_SOURCES, kept=True
    ):
        return OWNER_NOT_ALLOWED
    return None


async def target_is_active(session: AsyncSession, connection: Connection) -> bool:
    return await permissions.lock_active_tenancy(
        session, connection.workspace_id, connection.project_id
    )


async def pause_if_owner_lost(session: AsyncSession, connection: Connection) -> bool:
    """Pause a personal connection whose owner can no longer feed it; True when paused.

    Checked when a pull starts and when a webhook delivery is accepted or applied.
    """
    problem = await owner_problem(session, connection)
    if problem is None:
        return False
    await pause(session, connection, problem, reason="owner_access")
    return True


async def pause_unfit_owners(
    workspace_id: uuid.UUID,
    *,
    owner_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
) -> None:
    """After a change of permissions: pause the personal connections their owners can no
    longer feed, among those of ``owner_id`` or targeting ``project_id``."""
    async with SessionLocal() as session:
        stmt = select(Connection).where(
            Connection.workspace_id == workspace_id,
            permissions.active_tenancy(Connection.workspace_id, Connection.project_id),
            Connection.owner_id.is_not(None),
            Connection.state.in_((ConnectionState.ACTIVE, ConnectionState.ERROR)),
        )
        if owner_id is not None:
            stmt = stmt.where(Connection.owner_id == owner_id)
        if project_id is not None:
            stmt = stmt.where(Connection.project_id == project_id)
        for connection in await session.scalars(stmt.with_for_update()):
            if await target_is_active(session, connection):
                await pause_if_owner_lost(session, connection)
        await session.commit()


async def _start(connection_id: uuid.UUID, trigger: RunTrigger, force: bool) -> _Run | None:
    """Take the lease and open a run, or return None when the connection is not due."""
    token = uuid.uuid4()
    now = _now()
    async with SessionLocal() as session:
        conditions = [
            Connection.id == connection_id,
            Connection.state == ConnectionState.ACTIVE,
            permissions.active_tenancy(Connection.workspace_id, Connection.project_id),
            or_(Connection.lease_until.is_(None), Connection.lease_until < func.now()),
        ]
        if not force:
            conditions.append(Connection.next_sync_at <= func.now())
        connection = await session.scalar(
            update(Connection)
            .where(*conditions)
            .values(lease_token=token, lease_until=func.now() + LEASE)
            .returning(Connection)
            .execution_options(synchronize_session=False)
        )
        if connection is None or not await target_is_active(session, connection):
            return None
        if not has_capability(connection, Capability.PULL):
            connection.lease_token = connection.lease_until = connection.next_sync_at = None
            await session.commit()
            return None
        if await pause_if_owner_lost(session, connection):
            connection.lease_token = connection.lease_until = None
            await session.commit()
            return None
        await session.execute(
            update(ConnectionRun)
            .where(
                ConnectionRun.connection_id == connection.id,
                ConnectionRun.status == RunStatus.RUNNING,
            )
            .values(
                status=RunStatus.INTERRUPTED,
                finished_at=func.now(),
                message=(
                    "Stopped before the end because the worker running it stopped. "
                    "The next import resumes where it left off."
                ),
                message_code="connection.run.worker_stopped",
                message_params={},
            )
        )
        # A Git cursor can retain just the host pin when a full import is requested.
        pin_only = connection.connector_key == "git" and connection.cursor.keys() == {
            "ssh_host_key"
        }
        if (not connection.cursor or pin_only) and connection.full_sync_started_at is None:
            connection.full_sync_started_at = now
        run = ConnectionRun(
            connection_id=connection.id,
            workspace_id=connection.workspace_id,
            trigger=trigger,
            full=connection.full_sync_started_at is not None,
            reach=[],
        )
        session.add(run)
        await session.commit()
        return _Run(run.id, connection, token, dict(connection.cursor), trigger, run.full, now)


async def _checkpoint(
    session: AsyncSession, run: _Run, cursor: Mapping[str, Any], counts: Counts
) -> None:
    """Persist the items written so far with the cursor that follows them, atomically."""
    connection = await session.scalar(
        select(Connection)
        .where(Connection.id == run.connection.id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    if connection is None or connection.lease_token != run.token:
        await session.rollback()
        raise _lost(connection.lease_token if connection else None)
    if not await target_is_active(session, connection):
        await session.rollback()
        raise _lost(None)
    if connection.state is not ConnectionState.ACTIVE:
        await session.rollback()
        raise _Stop(
            RunStatus.CANCELLED,
            Sentence("connection.run.paused", "Stopped because the connection was paused."),
        )
    connection.cursor = dict(cursor)
    connection.lease_until = _now() + LEASE
    await session.execute(
        update(ConnectionRun).where(ConnectionRun.id == run.id).values(**_run_counts(counts))
    )
    await session.commit()


def _lost(token: uuid.UUID | None) -> _Stop:
    """Why a run no longer owns its connection: new settings (see ``release_lease``) or a
    run that took over after its lease expired."""
    if token is None:
        return _Stop(
            RunStatus.INTERRUPTED,
            Sentence(
                "connection.run.settings_changed",
                "Stopped because the settings of the connection changed. "
                "A new import starts with them.",
            ),
        )
    return _Stop(
        RunStatus.INTERRUPTED,
        Sentence(
            "connection.run.taken_over",
            "Stopped because another import of this connection took over.",
        ),
    )


async def _ensure_lease(session: AsyncSession, run: _Run) -> None:
    """Before a write: stop early when the connection changed hands or settings.

    Not under a lock: the checkpoint checks again under one before anything is committed.
    """
    token = await session.scalar(
        select(Connection.lease_token).where(Connection.id == run.connection.id)
    )
    if token != run.token or not await target_is_active(session, run.connection):
        await session.rollback()
        raise _lost(token)


def release_lease(connection: Connection) -> bool:
    """New settings or target: a running sync stops at its next write or checkpoint and
    its pending items are rolled back. Returns whether a sync was running."""
    running = connection.lease_token is not None
    connection.lease_token = connection.lease_until = None
    return running


def _run_counts(counts: Counts) -> dict[str, Any]:
    return {
        "seen": counts.seen,
        "created": counts.created,
        "updated": counts.updated,
        "deleted": counts.deleted,
        "skipped": counts.skipped,
        "failed": counts.failed,
        "errors": counts.errors,
        "reach": counts.reach(),
    }


async def run_sync(
    connection_id: uuid.UUID,
    *,
    trigger: RunTrigger = RunTrigger.SCHEDULE,
    force: bool = False,
    transport: httpx.AsyncBaseTransport | None = None,
    sleep: Sleep | None = None,
) -> uuid.UUID | None:
    """Run one sync of an active connection and return the id of the run.

    What the worker calls, and what tests and the sample data call to sync
    inline (``force=True`` runs it even when it is not due). Returns None when
    the connection is not active, not due, or already being synced.
    """
    run = await _start(connection_id, trigger, force)
    if run is None:
        return None
    committed = Counts()
    async with SessionLocal() as session:
        writer = await Writer.of(session, run.connection, run.started_at, first=run.full)
        await session.commit()
        cursor = run.cursor
        outcome: Problem | _Stop | None = None
        try:
            async with (
                connection_context(
                    run.connection, cursor=cursor, transport=transport, sleep=sleep
                ) as (connector, ctx),
                aclosing(connector.pull(ctx)) as stream,
            ):
                async for event in stream:
                    if isinstance(event, Checkpoint):
                        await _checkpoint(session, run, event.cursor, writer.counts)
                        writer.release()
                        cursor = event.cursor
                        committed = writer.counts.copy()
                    else:
                        await _ensure_lease(session, run)
                        await writer.apply(session, event)
            # Items after the last checkpoint are kept; the cursor stays where it was.
            await _checkpoint(session, run, cursor, writer.counts)
            committed = writer.counts.copy()
        except _Stop as stop:
            outcome = stop
        except UnsupportedOperationError:
            await session.rollback()
            outcome = _NOTHING_TO_PULL
        except Exception as exc:
            await session.rollback()
            outcome = problem_of(exc)
    await _finish(run, committed, outcome)
    return run.id


async def _finish(run: _Run, counts: Counts, outcome: Problem | _Stop | None) -> None:
    """Close the run, release the lease, plan the next one and audit the totals."""
    now = _now()
    async with SessionLocal() as session:
        connection = await session.get(Connection, run.connection.id, with_for_update=True)
        record = await session.get(ConnectionRun, run.id, with_for_update=True)
        if connection is None or record is None:
            return  # Removed meanwhile, with its runs.
        owns = connection.lease_token == run.token
        if not await target_is_active(session, connection):
            outcome = _lost(None)
        if (
            outcome is None
            and owns
            and connection.full_sync_started_at is not None
            and counts.failed == 0
        ):
            seen_before = connection.full_sync_started_at
            counts = counts.copy()
            # Where what the source no longer has was, like the run's own removals.
            counts.items.update(
                tuple(row)
                for row in await session.execute(
                    select(
                        MemoryItem.project_id,
                        func.max(MemoryItem.level_rank),
                        MemoryItem.audience_id,
                    )
                    .where(
                        MemoryItem.connection_id == connection.id,
                        MemoryItem.trashed_at.is_(None),
                        or_(
                            MemoryItem.last_seen_at.is_(None),
                            MemoryItem.last_seen_at < seen_before,
                        ),
                    )
                    .group_by(MemoryItem.project_id, MemoryItem.audience_id)
                )
            )
            counts.deleted += await memory.sweep_connection(
                session, connection_id=connection.id, seen_before=seen_before
            )
            forgotten = await session.execute(
                delete(UnroutedItem)
                .where(
                    UnroutedItem.connection_id == connection.id,
                    UnroutedItem.last_seen_at < seen_before,
                )
                .returning(UnroutedItem.workspace_id, UnroutedItem.private)
            )
            counts.holds.update((row.workspace_id, row.private) for row in forgotten)
            connection.full_sync_started_at = None
        values = _run_counts(counts)
        if outcome is None:
            message = summary_sentence(values)
            values.update(
                status=RunStatus.SUCCEEDED,
                message=message.text,
                message_code=message.code,
                message_params=dict(message.params),
            )
            connection.last_success_at = now
            connection.consecutive_failures = 0
            clear_error(connection)
            if owns:
                connection.next_sync_at = next_scheduled(connection, now)
        elif outcome is _NOTHING_TO_PULL:
            values.update(_stopped(outcome))
            connection.full_sync_started_at = None
            connection.consecutive_failures = 0
            clear_error(connection)
            if owns:
                # Not scheduled again: new settings schedule a sync (see the service).
                connection.next_sync_at = None
        elif isinstance(outcome, _Stop):
            values.update(_stopped(outcome))
        else:
            values.update(
                status=RunStatus.FAILED,
                error_code=outcome.code,
                message=outcome.message,
                message_code=outcome.message_code,
                message_params=dict(outcome.params),
            )
            if owns:
                _record_failure(connection, outcome, now)
        if owns:
            connection.lease_token = connection.lease_until = None
        for key, value in values.items():
            setattr(record, key, value)
        record.finished_at = now
        await session.flush()
        await events.emit(
            session,
            "connection.sync",
            workspace_id=connection.workspace_id,
            target_type="connection",
            target_id=connection.id,
            outcome="failure" if isinstance(outcome, Problem) else "success",
            # No totals: they count items some readers of the audit log cannot see.
            metadata={
                "run_id": run.id,
                "trigger": run.trigger,
                "full": run.full,
                "status": record.status,
                "error_code": record.error_code,
            },
        )
        await session.commit()


def _stopped(stop: _Stop) -> dict[str, Any]:
    return {
        "status": stop.status,
        "message": stop.sentence.text,
        "message_code": stop.sentence.code,
        "message_params": dict(stop.sentence.params),
    }


def clear_error(connection: Connection) -> None:
    """Forget the last error: a run succeeded, or the connection is tried again."""
    connection.error_code = connection.error_message = connection.error_fix = None
    connection.error_message_code = connection.error_fix_code = None
    connection.error_params = {}


def _record_failure(connection: Connection, problem: Problem, now: datetime) -> None:
    if problem.code is ProblemCode.RATE_LIMITED and problem.retry_after is not None:
        # A pause the source asked for, however often: it does not add up to the failures
        # that stop the connection.
        connection.consecutive_failures = max(connection.consecutive_failures, 1)
    else:
        connection.consecutive_failures += 1
    connection.error_code = problem.code
    connection.error_message = problem.message
    connection.error_fix = problem.fix
    connection.error_message_code = problem.message_code
    connection.error_fix_code = problem.fix_code
    connection.error_params = dict(problem.params)
    if problem.needs_attention:
        connection.state = ConnectionState.ERROR
        connection.next_sync_at = None
    elif problem.code is ProblemCode.RATE_LIMITED:
        # The source asked to wait: what it says is honoured, and progress is kept,
        # so this never stops the connection.
        if problem.retry_after is not None:
            delay = timedelta(seconds=problem.retry_after) * random.uniform(1.0, 1.05)
        else:
            delay = _backoff(connection.consecutive_failures, None)
        connection.next_sync_at = now + delay
    elif connection.consecutive_failures >= MAX_FAILURES:
        connection.state = ConnectionState.ERROR
        connection.next_sync_at = None
        connection.error_message = (
            f"The last {connection.consecutive_failures} imports failed. "
            f"The last one said: {problem.message}"
        )
        connection.error_fix = (
            "Check the connection settings and that the source is reachable, then retry."
        )
        connection.error_message_code = "connection.repeated_failures"
        connection.error_fix_code = "connection.fix.check_source_reachable"
        connection.error_params = {
            "count": connection.consecutive_failures,
            "last_message": problem.message,
            "last_message_code": problem.message_code,
            "last_params": dict(problem.params),
        }
    else:
        connection.next_sync_at = now + _backoff(
            connection.consecutive_failures, problem.retry_after
        )


def summary(values: Mapping[str, Any]) -> str:
    """What a run or a delivery did, in a sentence."""
    return summary_sentence(values).text


def summary_sentence(values: Mapping[str, Any]) -> Sentence:
    """:func:`summary` with its code and the totals it states."""
    parts = [
        f"{values[key]} {word}"
        for key, word in (("created", "new"), ("updated", "updated"), ("deleted", "removed"))
        if values[key]
    ]
    text = f"Items: {_join(parts)}." if parts else "No changes."
    if values["failed"]:
        text += f" {values['failed']} could not be stored."
    return Sentence(
        "connection.run.summary",
        text,
        {key: values[key] for key in ("created", "updated", "deleted", "failed")},
    )


def _join(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}"


async def pause(
    session: AsyncSession, connection: Connection, sentence: Sentence, *, reason: str
) -> None:
    """Stop the syncs of a connection; for people and for the trust rules alike."""
    connection.state = ConnectionState.PAUSED
    connection.state_message = sentence.text
    connection.state_message_code = sentence.code
    connection.next_sync_at = None
    await session.flush()
    await events.emit(
        session,
        "connection.pause",
        workspace_id=connection.workspace_id,
        target_type="connection",
        target_id=connection.id,
        metadata={"reason": reason},
    )


async def due_connections(session: AsyncSession, *, limit: int = 500) -> list[uuid.UUID]:
    """Active connections whose next sync is due and that no run holds."""
    rows = await session.execute(
        select(Connection.id, Connection.connector_key)
        .where(
            Connection.state == ConnectionState.ACTIVE,
            permissions.active_tenancy(Connection.workspace_id, Connection.project_id),
            Connection.next_sync_at <= func.now(),
            or_(Connection.lease_until.is_(None), Connection.lease_until < func.now()),
        )
        .order_by(Connection.next_sync_at)
        .limit(limit)
    )
    return [row.id for row in rows if registry.get_connector(row.connector_key) is not None]


# --- Webhooks ---------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Received:
    status: DeliveryStatus
    # The delivery to apply in the background, when there is something to apply.
    delivery: uuid.UUID | None = None
    # What the connector wants the source to receive instead of the acknowledgement.
    response: WebhookResponse | None = None


def _encode(event: ItemEvent) -> dict[str, Any]:
    if isinstance(event, ItemUpsert):
        return {"upsert": event.item.model_dump(mode="json")}
    if event.prefix:
        return {"delete": event.external_id, "prefix": True}
    return {"delete": event.external_id}


def _decode(raw: Mapping[str, Any]) -> ItemEvent:
    if "upsert" in raw:
        return ItemUpsert(Item.model_validate(raw["upsert"]))
    return ItemDelete(raw["delete"], prefix=bool(raw.get("prefix")))


# Rejected requests recorded per connection and hour; the others are only answered.
REJECTED_DELIVERIES_PER_HOUR = 20


async def _recent_rejections(session: AsyncSession, connection_id: uuid.UUID) -> int:
    recent = (
        select(WebhookDelivery.id)
        .where(
            WebhookDelivery.connection_id == connection_id,
            WebhookDelivery.status == DeliveryStatus.REJECTED,
            WebhookDelivery.created_at > func.now() - timedelta(hours=1),
        )
        .limit(REJECTED_DELIVERIES_PER_HOUR)
        .subquery()
    )
    return await session.scalar(select(func.count()).select_from(recent))


async def _duplicate_delivery(
    session: AsyncSession,
    connection_id: uuid.UUID,
    event_count: int,
    response: WebhookResponse | None = None,
) -> Received:
    session.add(
        WebhookDelivery(
            connection_id=connection_id,
            # Its events were never applied: where they would go is not known.
            reach=None if event_count else [],
            status=DeliveryStatus.DUPLICATE,
            event_count=event_count,
            message="Already received: ignored.",
            message_code="connection.delivery.duplicate",
        )
    )
    await session.flush()
    return Received(DeliveryStatus.DUPLICATE, response=response)


def _delivery_values(result: WebhookResult) -> dict[str, Any]:
    pending = bool(result.events)
    return {
        # Where what it carries goes is known once it is applied.
        "reach": None if pending else [],
        "status": DeliveryStatus.PENDING if pending else DeliveryStatus.PROCESSED,
        "events": [_encode(event) for event in result.events] if pending else None,
        "event_count": len(result.events),
        "replay_key": result.replay_key[:255] if result.replay_key else None,
        "processed_at": None if pending else func.now(),
        "message": None if pending else "Nothing to import.",
        "message_code": None if pending else "connection.delivery.nothing_to_import",
    }


async def receive_webhook(
    session: AsyncSession, connection: Connection, request: WebhookRequest
) -> Received:
    """Authenticate a request with the connector and queue what it carries.

    Raises ``WebhookRejectedError`` (and other connector errors) after recording
    the rejected delivery; the caller commits in every case. A delivery whose
    identifier or replay key was received before is recorded as a duplicate, and the
    connector may ask whether it is one before doing work for it.
    """

    async def received(delivery_id: str | None, replay_key: str | None) -> bool:
        keys = _receipt_keys(delivery_id, replay_key)
        return bool(keys) and bool(
            await session.scalar(
                select(exists().where(WebhookDelivery.connection_id == connection.id, or_(*keys)))
            )
        )

    request = replace(request, received=received)

    delivery = (
        insert(WebhookDelivery)
        .values(connection_id=connection.id, reach=[])
        # Either the identifier or the replay key seen before.
        .on_conflict_do_nothing()
        .returning(WebhookDelivery.id)
    )
    stored = None
    try:
        async with connection_context(connection, cursor=connection.cursor) as (connector, ctx):
            early_id = None
            if type(connector).authenticate_webhook is not Connector.authenticate_webhook:
                early_id = await connector.authenticate_webhook(ctx, request)
            if early_id:
                async with session.begin_nested():
                    stored = await session.scalar(
                        delivery.values(delivery_id=early_id[:255], status=DeliveryStatus.PROCESSED)
                    )
                    if stored is None:
                        count = await session.scalar(
                            select(WebhookDelivery.event_count).where(
                                WebhookDelivery.connection_id == connection.id,
                                WebhookDelivery.delivery_id == early_id[:255],
                            )
                        )
                        return await _duplicate_delivery(session, connection.id, count or 0)
                    result = await connector.handle_webhook(ctx, request)
                    if await received(None, result.replay_key):
                        return await _duplicate_delivery(session, connection.id, 0)
                    await session.execute(
                        update(WebhookDelivery)
                        .where(WebhookDelivery.id == stored)
                        .values(**_delivery_values(result))
                    )
            else:
                result = await connector.handle_webhook(ctx, request)
    except Exception as exc:
        problem = problem_of(exc)
        # Anyone can send requests to the address: a few rejections an hour show the cause.
        if await _recent_rejections(session, connection.id) < REJECTED_DELIVERIES_PER_HOUR:
            session.add(
                WebhookDelivery(
                    connection_id=connection.id,
                    reach=[],
                    status=DeliveryStatus.REJECTED,
                    message=problem.message,
                    message_code=problem.message_code,
                    message_params=dict(problem.params),
                )
            )
            await session.flush()
        raise
    if stored is None:
        seen = await received(result.delivery_id, result.replay_key)
        if seen and result.delivery_id and result.replay_key:
            # A receipt kept before replay keys, by its delivery id alone, learns the key of
            # what was signed: that body under another identifier is a replay as well.
            await session.execute(
                update(WebhookDelivery)
                .where(
                    WebhookDelivery.connection_id == connection.id,
                    WebhookDelivery.delivery_id == result.delivery_id[:255],
                    WebhookDelivery.replay_key.is_(None),
                    ~exists().where(
                        WebhookDelivery.connection_id == connection.id,
                        WebhookDelivery.replay_key == result.replay_key[:255],
                    ),
                )
                .values(replay_key=result.replay_key[:255])
            )
        if not seen:
            stored = await session.scalar(
                delivery.values(
                    delivery_id=result.delivery_id[:255] if result.delivery_id else None,
                    **_delivery_values(result),
                )
            )
        if stored is None:
            return await _duplicate_delivery(
                session, connection.id, len(result.events), result.response
            )
    if not result.events:
        return Received(DeliveryStatus.PROCESSED, response=result.response)
    return Received(DeliveryStatus.PENDING, stored, result.response)


async def queue_events(
    session: AsyncSession,
    connection: Connection,
    events: list[ItemEvent],
    *,
    delivery_id: str | None,
) -> uuid.UUID | None:
    """Queue items Syna received for a connection by itself (mail sent to a capture
    address), as a delivery the worker applies like a webhook's. The caller commits.

    None when a delivery with the same identifier was received before: it is dropped.
    """
    stored = await session.scalar(
        insert(WebhookDelivery)
        .values(
            connection_id=connection.id,
            delivery_id=delivery_id[:255] if delivery_id else None,
            **_delivery_values(WebhookResult(events=events)),
        )
        .on_conflict_do_nothing()
        .returning(WebhookDelivery.id)
    )
    if stored is not None and events:
        await jobs.enqueue(
            session,
            "connections.apply_delivery",
            delivery_id=stored,
            idempotency_key=f"connection-delivery:{stored}",
        )
    return stored


async def record_refusal(session: AsyncSession, connection: Connection, sentence: Sentence) -> None:
    """Show why something Syna received for a connection by itself was refused, among its
    deliveries, a few times an hour at most."""
    if await _recent_rejections(session, connection.id) < REJECTED_DELIVERIES_PER_HOUR:
        session.add(
            WebhookDelivery(
                connection_id=connection.id,
                reach=[],
                status=DeliveryStatus.REJECTED,
                message=sentence.text,
                message_code=sentence.code,
                message_params=dict(sentence.params),
            )
        )
        await session.flush()


def _receipt_keys(delivery_id: str | None, replay_key: str | None) -> list[Any]:
    """What tells a delivery received before: its identifier, or its replay key, also where
    a receipt kept before replay keys recorded that key as its identifier."""
    keys = []
    if delivery_id:
        keys.append(WebhookDelivery.delivery_id == delivery_id[:255])
    if replay_key:
        keys.append(WebhookDelivery.replay_key == replay_key[:255])
        keys.append(WebhookDelivery.delivery_id == replay_key[:255])
    return keys


async def apply_delivery(delivery_id: uuid.UUID) -> None:
    """Write what an accepted delivery carries, through the same path as a sync."""
    async with SessionLocal() as session:
        delivery = await session.scalar(
            select(WebhookDelivery)
            .where(
                WebhookDelivery.id == delivery_id, WebhookDelivery.status == DeliveryStatus.PENDING
            )
            .with_for_update(skip_locked=True)
        )
        if delivery is None:
            # Applied already (or by another worker): its import may still have to be noted,
            # when the worker stopped between the two.
            await _note_delivered(session, delivery_id)
            return
        # A share lock: a change of its target or of its rules waits until what this
        # delivery writes with the current ones is committed, or this waits for it.
        connection = await session.scalar(
            select(Connection)
            .where(Connection.id == delivery.connection_id)
            .with_for_update(read=True)
        )
        if connection is not None and not await target_is_active(session, connection):
            return  # Pending deliveries are retried after restore.
        if (
            connection is None
            or connection.state not in (ConnectionState.ACTIVE, ConnectionState.ERROR)
            or await pause_if_owner_lost(session, connection)
        ):
            delivery.processed_at = _now()
            delivery.status = DeliveryStatus.DROPPED
            delivery.events = None
            delivery.message = "Not imported: the connection was paused or removed meanwhile."
            delivery.message_code = "connection.delivery.dropped"
            await session.commit()
            return
        writer = await Writer.of(session, connection, _now())
        try:
            async with session.begin_nested():
                for raw in delivery.events or []:
                    try:
                        event = _decode(raw)
                    except (ValidationError, KeyError, TypeError):
                        writer.counts.fail(
                            None,
                            Sentence("connection.item.unreadable", "This item could not be read."),
                        )
                        continue
                    await writer.apply(session, event)
        except NotStored as failure:
            # Kept pending with its content: the sweeper applies it again until it expires.
            delivery.message = f"{failure.problem.message} The delivery is tried again later."
            delivery.message_code = "connection.delivery.retry_later"
            delivery.message_params = {
                "cause": failure.problem.message,
                "cause_code": failure.problem.message_code,
            }
            await session.commit()
            return
        counts = writer.counts
        delivery.processed_at = _now()
        delivery.status = DeliveryStatus.PROCESSED
        delivery.events = None
        delivery.reach = counts.reach()
        done = summary_sentence(_run_counts(counts))
        delivery.message = done.text
        delivery.message_code = done.code
        delivery.message_params = dict(done.params)
        await session.commit()
        await _note_delivered(session, delivery_id)


async def _note_delivered(session: AsyncSession, delivery_id: uuid.UUID) -> None:
    """A source that sends its items has no runs: its last import is its last delivery
    applied. Written apart, once the share lock of the delivery is released, so that two
    deliveries never wait for each other; from what the delivery keeps, so that it can be
    written again."""
    processed = (
        select(WebhookDelivery.processed_at)
        .where(
            WebhookDelivery.id == delivery_id,
            WebhookDelivery.connection_id == Connection.id,
            WebhookDelivery.status == DeliveryStatus.PROCESSED,
        )
        .scalar_subquery()
    )
    await session.execute(
        update(Connection)
        .where(
            Connection.id
            == select(WebhookDelivery.connection_id)
            .where(WebhookDelivery.id == delivery_id)
            .scalar_subquery(),
            processed.is_not(None),
        )
        .values(last_success_at=func.greatest(Connection.last_success_at, processed))
        .execution_options(synchronize_session=False)
    )
    await session.commit()


async def pending_deliveries(session: AsyncSession, older_than: timedelta) -> list[uuid.UUID]:
    rows = await session.scalars(
        select(WebhookDelivery.id)
        .join(Connection, Connection.id == WebhookDelivery.connection_id)
        .where(
            permissions.active_tenancy(Connection.workspace_id, Connection.project_id),
            WebhookDelivery.status == DeliveryStatus.PENDING,
            WebhookDelivery.created_at < func.now() - older_than,
        )
        .limit(500)
    )
    return list(rows)


# --- Items waiting for a destination ---------------------------------------

#: Items one call files at most; the job runs again for the rest.
FILE_BATCH = 200


#: Where a pass over what waits goes on: the creation time and id of the last item seen.
WaitingCursor = tuple[datetime, uuid.UUID]


async def file_waiting(
    connection_id: uuid.UUID, *, after: WaitingCursor | None = None
) -> tuple[int, WaitingCursor | None]:
    """File what waits for a rule or for no rule and the rules may now place, from the
    content kept with it, after a rule was accepted, saved or reordered. What waits for
    a parent waits for it, or for a person.

    Items are looked at in the order they started waiting, after ``after``. Returns how
    many were filed and, when some are left, where the next call goes on: items that keep
    waiting are never looked at twice in one pass.
    """
    async with SessionLocal() as session:
        connection = await session.scalar(
            select(Connection).where(Connection.id == connection_id).with_for_update(read=True)
        )
        if (
            connection is None
            or connection.state is ConnectionState.DISABLED
            or not await target_is_active(session, connection)
            or await owner_problem(session, connection) is not None
        ):
            return 0, None
        waiting = select(UnroutedItem.external_id, UnroutedItem.created_at, UnroutedItem.id).where(
            UnroutedItem.connection_id == connection.id, ~UnroutedItem.awaiting_parent
        )
        if after is not None:
            waiting = waiting.where(
                tuple_(UnroutedItem.created_at, UnroutedItem.id) > tuple_(*after)
            )
        batch = (
            await session.execute(
                waiting.order_by(UnroutedItem.created_at, UnroutedItem.id).limit(FILE_BATCH + 1)
            )
        ).all()
        writer = await Writer.of(session, connection, _now(), first=after is not None)
        filed = 0
        for row in batch[:FILE_BATCH]:
            with gradual.importing(writer.large_import()):
                async with session.begin_nested():
                    filed += await writer.file_waiting(session, row.external_id)
        await session.commit()
        if len(batch) <= FILE_BATCH:
            return filed, None
        last = batch[FILE_BATCH - 1]
        return filed, (last.created_at, last.id)


# --- Removal ----------------------------------------------------------------


async def remove_connection(connection_id: uuid.UUID) -> bool:
    """Purge what a connection imported, then delete it. False when it is not being removed."""
    async with SessionLocal() as session:
        connection = await session.scalar(
            select(Connection).where(Connection.id == connection_id).with_for_update()
        )
        if (
            connection is None
            or connection.remove_requested_at is None
            or not await target_is_active(session, connection)
            or await hold.is_held(session, connection.workspace_id)
        ):
            return False
        purged = await memory.purge_connection_items(session, connection.id)
        audience_id, workspace_id = connection.audience_id, connection.workspace_id
        # Audiences of its owner in the other workspaces its rules filed into.
        audiences = {audience_id} | set(
            await session.scalars(
                select(RoutingRule.audience_id).where(RoutingRule.connection_id == connection.id)
            )
        )
        await session.delete(connection)
        await session.flush()
        for audience in audiences - {None}:
            await delete_audience(session, audience)
        await events.emit(
            session,
            "connection.purge",
            workspace_id=workspace_id,
            target_type="connection",
            target_id=connection_id,
            metadata={"purged": purged},
        )
        await session.commit()
        return True


async def removals_due(session: AsyncSession, older_than: timedelta) -> list[uuid.UUID]:
    rows = await session.scalars(
        select(Connection.id).where(
            Connection.remove_requested_at < func.now() - older_than,
            permissions.active_tenancy(Connection.workspace_id, Connection.project_id),
        )
    )
    return list(rows)


async def _resume(session: AsyncSession, event: events.Event) -> None:
    connections = select(Connection.id).where(
        Connection.workspace_id == event.workspace_id,
        permissions.active_tenancy(Connection.workspace_id, Connection.project_id),
    )
    if event.action == "project.restore":
        connections = connections.where(Connection.project_id == event.target_id)
    for delivery_id in await session.scalars(
        select(WebhookDelivery.id).where(
            WebhookDelivery.connection_id.in_(connections),
            WebhookDelivery.status == DeliveryStatus.PENDING,
        )
    ):
        await jobs.enqueue(
            session,
            "connections.apply_delivery",
            delivery_id=delivery_id,
            idempotency_key=f"connection-delivery:{delivery_id}",
        )
    for connection_id in await session.scalars(
        connections.where(
            Connection.state == ConnectionState.ACTIVE, Connection.next_sync_at <= func.now()
        )
    ):
        await jobs.enqueue(
            session,
            "connections.sync",
            connection_id=connection_id,
            idempotency_key=f"connection-sync:{connection_id}",
        )


events.subscribe(_resume, actions=("project.restore", "workspace.restore"))
