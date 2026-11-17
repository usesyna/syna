"""Whether a tool call is still allowed what it read or is about to write.

A request is authenticated when it arrives (``syna.mcp.server``), but a call can
last: it waits for a room, a lock or a model. When the call starts,
:meth:`Authorization.start` notes what the token allowed; right before a result
leaves, and inside the critical section right before a write is stored or
broadcast, :meth:`Authorization.verify` reads it all again from the database and
compares:

* the token: it still authenticates (not revoked, not expired, its owner active)
  with the same restrictions (``Principal``);
* the person: nothing lost of their reach in every project
  (``permissions.access_scope``: membership, status, role, clearance, project
  membership and visibility, the two-step requirement), of their workspaces,
  guests included, and of their audiences (``permissions.audiences_reached``),
  apart from a conversation the call itself left. Rows are compared by workspace and
  project: suspended, a lower role or clearance, a project or a channel left, the
  account deactivated: the call is refused; what they gained (a project, a promotion,
  a higher clearance) does not matter;
* the content the call loaded: every row of a content table (one with a project
  and a level) keeps the columns access to it depends on (project, level,
  audience, trash, review status), apart from the changes the call made itself.
  The values a row was first loaded with are kept apart from what the call wrote:
  while its writes stand, the database must hold what the call left; after its
  rollback (a refusal), what the call first loaded. A statement that changes a
  table compares the rows of it the call loaded right before it runs.

The person and the token answer ``revoked``; the content ``changed``, which the
caller answers like a target that does not exist. For a write, the person's
memberships, their account and the token stay share-locked until the call ends:
a suspension, a change of clearance or a revocation either came first and is
seen, or waits for the write.
"""

import functools
import uuid
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, Literal

from sqlalchemy import Select, event, inspect, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapper, ORMExecuteState, Session, UOWTransaction

from syna import permissions
from syna.audiences.models import AudienceMember
from syna.auth.models import User
from syna.auth.principal import Principal, principal_of_token
from syna.workspaces.models import ProjectMember, Role, WorkspaceMember

# The columns access to a content row depends on, when its table has them.
_ACCESS_COLUMNS = (
    "project_id",
    "level_rank",
    "audience_id",
    "is_private",
    "trashed_at",
    "review_status",
)

# ``busy``: what an answer was computed from changed; the same call can be made again.
type Refusal = Literal["revoked", "changed", "busy"]


@functools.cache
def _access_columns(mapper: Mapper[Any]) -> tuple[str, ...]:
    """The access columns of a content table; none for a table that is not content."""
    keys = {attr.key for attr in mapper.column_attrs}
    if not {"project_id", "level_rank"} <= keys or len(mapper.primary_key) != 1:
        return ()
    return tuple(key for key in _ACCESS_COLUMNS if key in keys)


# What a scope row grants: its role and its clearance.
type _Grant = tuple[Role, int]


@dataclass(frozen=True, slots=True)
class _Scope:
    # (workspace, project) -> grant, and workspace -> grant.
    projects: dict[tuple[uuid.UUID, uuid.UUID], _Grant]
    workspaces: dict[uuid.UUID, _Grant]
    audiences: frozenset[uuid.UUID]


async def _scope(session: AsyncSession, principal: Principal) -> _Scope:
    projects = await session.execute(permissions.access_scope(principal))
    workspaces = await session.execute(permissions.workspace_scope(principal, guests=True))
    audiences = await session.scalars(permissions.audiences_reached(principal))
    return _Scope(
        {(row.workspace_id, row.project_id): _grant(row) for row in projects},
        {row.workspace_id: _grant(row) for row in workspaces},
        frozenset(audiences),
    )


def _grant(row: Any) -> _Grant:
    return Role(row.role), row.clearance_rank


def _kept[K](before: dict[K, _Grant], now: dict[K, _Grant]) -> bool:
    """Whether every row of ``before`` is still there with at least its role and clearance."""
    for key, (role, clearance) in before.items():
        current = now.get(key)
        if current is None or not current[0].at_least(role) or current[1] < clearance:
            return False
    return True


async def _lock_person(session: AsyncSession, user_id: uuid.UUID) -> None:
    """Share-lock what the person's access rests on until the transaction ends."""
    await session.execute(select(User.id).where(User.id == user_id).with_for_update(read=True))
    await session.execute(
        select(WorkspaceMember.id)
        .where(WorkspaceMember.user_id == user_id)
        .with_for_update(read=True)
    )
    await session.execute(
        select(ProjectMember.id).where(ProjectMember.user_id == user_id).with_for_update(read=True)
    )


type _Key = tuple[type, Any]
type _Values = dict[str, Any]


@dataclass(eq=False)
class Authorization:
    """What a call was allowed when it started, and the content it has loaded since."""

    scope: _Scope | None = None
    # (class, primary key) -> the access columns as the call first loaded them, before it
    # changed anything of them.
    loaded: dict[_Key, _Values] = field(default_factory=dict)
    # (class, primary key) -> the access columns as the call itself left them; None: it
    # deleted the row. What it compares with while its writes stand.
    written_rows: dict[_Key, _Values | None] = field(default_factory=dict)
    # Tables the call changed with statements or deleted from.
    written: set[str] = field(default_factory=set)
    # A row the call loaded had changed already when the call changed its table.
    stale: bool = False
    # Statements that read, under the person's access as it is when they run, the rows an
    # answer was made from; what they read then; the refusal when they read otherwise.
    rechecks: list[tuple[Select[Any], frozenset[tuple[Any, ...]], Refusal]] = field(
        default_factory=list
    )

    async def start(self, session: AsyncSession, principal: Principal) -> Refusal | None:
        """Note what the token allows now and follow what the session loads from here on."""
        sync = session.sync_session
        event.listen(sync, "loaded_as_persistent", self._loaded)
        event.listen(sync, "after_flush", self._flushed)
        event.listen(sync, "do_orm_execute", self._executed)
        if principal.token_id is None:
            return None
        if await principal_of_token(session, principal.token_id) != principal:
            return "revoked"
        self.scope = await _scope(session, principal)
        return None

    async def verify(
        self,
        session: AsyncSession,
        principal: Principal,
        *,
        lock: bool = False,
        rolled_back: bool = False,
    ) -> Refusal | None:
        """Whether the call is still allowed what it started with; ``lock`` for a write.
        ``rolled_back`` after the call's writes were undone (a refusal): the content it
        loaded is compared with what it was first loaded with."""
        if principal.token_id is None:
            return None
        if lock:
            await _lock_person(session, principal.user_id)
        if await principal_of_token(session, principal.token_id, lock=lock) != principal:
            return "revoked"
        if self.scope is not None and self._lost(await _scope(session, principal), rolled_back):
            return "revoked"
        if await self._content_changed(session, rolled_back):
            return "changed"
        for query, rows, refusal in self.rechecks:
            if frozenset(tuple(row) for row in await session.execute(query)) != rows:
                return refusal
        return None

    def _lost(self, now: _Scope, rolled_back: bool) -> bool:
        """Whether the person lost something they reached when the call started: a workspace
        or a project gone, or a role or clearance lower in one. What they gained meanwhile
        (a project, a promotion, a higher clearance) does not matter, nor a conversation the
        call itself left (while that stands)."""
        assert self.scope is not None
        audiences = self.scope.audiences
        if AudienceMember.__tablename__ in self.written and not rolled_back:
            audiences = frozenset()
        return not (
            _kept(self.scope.projects, now.projects)
            and _kept(self.scope.workspaces, now.workspaces)
            and audiences <= now.audiences
        )

    # --- The content the call depends on ---------------------------------------

    def follow(self, cls: type, identity: Any, **access: Any) -> None:
        """Follow a content row the call returns without loading it (a search hit, a row
        of a query), with the access columns it was read with."""
        self.loaded.setdefault((cls, (identity,)), access)

    def recheck(
        self, query: Select[Any], rows: Iterable[tuple[Any, ...]], refusal: Refusal = "changed"
    ) -> None:
        """An answer made from rows read as plain values (search hits) leaves only if
        ``query``, which applies the person's access as it is when it runs, reads exactly
        ``rows`` with the final check."""
        self.rechecks.append((query, frozenset(rows), refusal))

    async def fingerprint(
        self, session: AsyncSession, query: Select[Any], refusal: Refusal = "busy"
    ) -> None:
        """Read ``query`` now, before an answer is computed from what it selects (the rows a
        total counts), and again with the final check: the answer leaves only if it reads
        the same then."""
        rows = [tuple(row) for row in await session.execute(query)]
        self.recheck(query, rows, refusal)

    def rebase(self) -> None:
        """Forget the content loaded so far: for a tool that reads again what it returns and
        leaves out what changed (``ask``), after expiring the session."""
        self.loaded.clear()
        self.written_rows.clear()
        self.rechecks.clear()

    def _loaded(self, session: Session, instance: object) -> None:
        state = inspect(instance)
        columns = _access_columns(state.mapper)
        key = (state.mapper.class_, state.identity)
        if not columns or key in self.loaded or key in self.written_rows:
            return
        values = {name: state.dict[name] for name in columns if name in state.dict}
        if state.mapper.local_table.name in self.written:
            # Loaded after the call changed its table: what the call left, not what was there.
            self.written_rows[key] = values
        else:
            self.loaded[key] = values

    def _flushed(self, session: Session, context: UOWTransaction) -> None:
        """What the call changed itself is what it compares with while its writes stand."""
        for instance in session.dirty:
            state = inspect(instance)
            key = (state.mapper.class_, state.identity)
            reference = self.written_rows.get(key) or self.loaded.get(key)
            if reference is not None:
                self.written_rows[key] = {
                    name: state.dict[name] for name in reference if name in state.dict
                }
        for instance in session.deleted:
            state = inspect(instance)
            self.written_rows[(state.mapper.class_, state.identity)] = None
            if not _access_columns(state.mapper):
                self.written.add(state.mapper.local_table.name)

    def _executed(self, state: ORMExecuteState) -> Any:
        """A statement that changes a table: the rows of it the call loaded are compared
        before it runs (a row the statement changes stays locked by it from then on), and
        what they hold after it is what the call compares with afterwards."""
        if not (state.is_update or state.is_delete):
            return None
        name = getattr(getattr(state.statement, "table", None), "name", None)
        if not name:
            return None
        self.written.add(name)
        rows = {
            key: values
            for key, values in self._references(rolled_back=False).items()
            if inspect(key[0]).local_table.name == name
        }
        if not rows:
            return None
        if _differ(rows, _current_sync(state.session, rows)):
            self.stale = True
        result = state.invoke_statement()
        after = _current_sync(state.session, rows)
        for key in rows:
            self.written_rows[key] = after.get(key)
        return result

    def _references(self, *, rolled_back: bool) -> dict[_Key, _Values]:
        """The values each row the call depends on should still hold."""
        if rolled_back:
            return dict(self.loaded)
        references = {**self.loaded, **self.written_rows}
        return {key: values for key, values in references.items() if values is not None}

    async def _content_changed(self, session: AsyncSession, rolled_back: bool) -> bool:
        if self.stale and not rolled_back:
            return True
        rows = self._references(rolled_back=rolled_back)
        return bool(rows) and _differ(rows, await session.run_sync(_current_sync, rows))


def _current_sync(session: Session, rows: dict[_Key, _Values]) -> dict[_Key, _Values]:
    """The access columns of these rows as the database holds them now; a row gone is left
    out. One query per table."""
    by_class: dict[type, list[Any]] = defaultdict(list)
    for cls, identity in rows:
        by_class[cls].append(identity[0])
    current: dict[_Key, _Values] = {}
    for cls, identities in by_class.items():
        mapper = inspect(cls)
        columns = _access_columns(mapper)
        [primary_key] = mapper.primary_key
        for row in session.execute(
            select(primary_key, *(mapper.columns[name] for name in columns)).where(
                primary_key.in_(identities)
            )
        ):
            current[(cls, (row[0],))] = dict(zip(columns, row[1:], strict=True))
    return current


def _differ(rows: dict[_Key, _Values], current: dict[_Key, _Values]) -> bool:
    for key, values in rows.items():
        now = current.get(key)
        if now is None or any(now[name] != value for name, value in values.items()):
            return True
    return False
