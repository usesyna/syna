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

The person and the token answer ``revoked``; the content ``changed``, which the
caller answers like a target that does not exist. For a write, the person's
memberships, their account and the token stay share-locked until the call ends:
a suspension, a change of clearance or a revocation either came first and is
seen, or waits for the write.
"""

import functools
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Literal

from sqlalchemy import event, inspect, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapper, ORMExecuteState, Session, UOWTransaction

from syna import permissions
from syna.audiences.models import AudienceMember
from syna.auth.models import User
from syna.auth.principal import Principal, principal_of_token
from syna.workspaces.models import ProjectMember, Role, WorkspaceMember

# The columns access to a content row depends on, when its table has them.
_ACCESS_COLUMNS = ("project_id", "level_rank", "audience_id", "trashed_at", "review_status")

type Refusal = Literal["revoked", "changed"]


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


@dataclass(eq=False)
class Authorization:
    """What a call was allowed when it started, and the content it has loaded since."""

    scope: _Scope | None = None
    # (class, primary key) -> the access columns as the call first loaded them.
    loaded: dict[tuple[type, Any], dict[str, Any]] = field(default_factory=dict)
    # Tables the call changed with statements or deleted from: their rows are its own business.
    written: set[str] = field(default_factory=set)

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
        content: bool = True,
    ) -> Refusal | None:
        """Whether the call is still allowed what it started with; ``lock`` for a write,
        ``content`` to compare the content it loaded too."""
        if principal.token_id is None:
            return None
        if lock:
            await _lock_person(session, principal.user_id)
        if await principal_of_token(session, principal.token_id, lock=lock) != principal:
            return "revoked"
        if self.scope is not None and self._lost(await _scope(session, principal)):
            return "revoked"
        if content and await self._content_changed(session):
            return "changed"
        return None

    def _lost(self, now: _Scope) -> bool:
        """Whether the person lost something they reached when the call started: a workspace
        or a project gone, or a role or clearance lower in one. What they gained meanwhile
        (a project, a promotion, a higher clearance) does not matter, nor a conversation the
        call itself left."""
        assert self.scope is not None
        audiences = self.scope.audiences
        if AudienceMember.__tablename__ in self.written:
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

    def rebase(self) -> None:
        """Forget the content loaded so far: for a tool that reads again what it returns and
        leaves out what changed (``ask``), after expiring the session."""
        self.loaded.clear()

    def _loaded(self, session: Session, instance: object) -> None:
        state = inspect(instance)
        columns = _access_columns(state.mapper)
        key = (state.mapper.class_, state.identity)
        if columns and key not in self.loaded:
            self.loaded[key] = {name: state.dict[name] for name in columns if name in state.dict}

    def _flushed(self, session: Session, context: UOWTransaction) -> None:
        """What the call changed itself is the new reference."""
        for instance in session.dirty:
            state = inspect(instance)
            key = (state.mapper.class_, state.identity)
            if key in self.loaded:
                self.loaded[key] = {
                    name: state.dict[name] for name in self.loaded[key] if name in state.dict
                }
        for instance in session.deleted:
            state = inspect(instance)
            self.loaded.pop((state.mapper.class_, state.identity), None)
            if not _access_columns(state.mapper):
                self.written.add(state.mapper.local_table.name)

    def _executed(self, state: ORMExecuteState) -> None:
        if state.is_update or state.is_delete:
            name = getattr(getattr(state.statement, "table", None), "name", None)
            if name:
                self.written.add(name)

    async def _content_changed(self, session: AsyncSession) -> bool:
        by_class: dict[type, dict[Any, dict[str, Any]]] = defaultdict(dict)
        for (cls, identity), values in self.loaded.items():
            by_class[cls][identity[0]] = values
        for cls, rows in by_class.items():
            mapper = inspect(cls)
            if mapper.local_table.name in self.written:
                continue
            columns = _access_columns(mapper)
            [primary_key] = mapper.primary_key
            current = {
                row[0]: dict(zip(columns, row[1:], strict=True))
                for row in await session.execute(
                    select(primary_key, *(mapper.columns[name] for name in columns)).where(
                        primary_key.in_(list(rows))
                    )
                )
            }
            for identity, values in rows.items():
                now = current.get(identity)
                if now is None or any(now[name] != value for name, value in values.items()):
                    return True
        return False
