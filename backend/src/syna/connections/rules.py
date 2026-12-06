"""Saving routing rules, with the checks they run under (see ``syna.connections.routing``).

Whoever manages a connection manages its rules: workspace admins for a shared
one, its owner for a personal one, instance admins for an instance connection.
The author of a rule must administer its project and be cleared for its level,
which is never below the connection's own level.
A rule into a workspace where its author is not an owner or admin waits until
one of them accepts it; they also list and remove the rules into their workspace.
Saving a rule makes the caller its author and checks everything again, which is
also how a paused rule comes back. Rules decide who reads what a source sends,
so changing them needs a browser session.
"""

import uuid
from collections import Counter
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import aclosing
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, status
from pydantic import ValidationError
from sqlalchemy import Row, case, func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from syna import events, jobs, permissions
from syna.audiences.service import create_audience
from syna.auth.models import User
from syna.auth.principal import Principal
from syna.connections import engine, service, tasks
from syna.connections.models import (
    Connection,
    ConnectionScope,
    ConnectionState,
    RoutedItem,
    RouteState,
    RouteVia,
    RoutingRule,
    UnroutedItem,
)
from syna.connections.routing import (
    Destination,
    Matcher,
    RouteConditions,
    audit,
    reclaim_holds,
    rule_problem,
)
from syna.memory import access as memory_access
from syna.memory.content import Author, SourceItem
from syna.memory.models import MemoryItem, MemoryKind
from syna.permissions import Role
from syna.workspaces.models import ConfidentialityLevel, Project
from syna.workspaces.service import ensure_level_exists

#: Rules one connection may have.
MAX_RULES = 100


def _not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, "Routing rule not found")


def _invalid(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail)


async def _managed(
    session: AsyncSession, principal: Principal, connection_id: uuid.UUID
) -> Connection:
    """A connection whose rules the caller manages, locked against concurrent changes.

    Reading them needs the same: their conditions and destinations describe content and
    workspaces (an instance connection's, only to instance admins in a browser session).
    """
    return await service.get_connection(session, principal, connection_id, manage=True, lock=True)


async def _changed(session: AsyncSession, connection: Connection) -> None:
    """The rules changed: a sync running with the old ones stops before it commits more,
    and what waits is filed again with the new ones."""
    await service.restart_sync(session, connection)
    await jobs.enqueue(
        session,
        tasks.file_waiting,
        connection_id=connection.id,
        idempotency_key=f"connection-file:{connection.id}",
    )


def _ensure_open(connection: Connection) -> None:
    if connection.state is ConnectionState.DISABLED:
        raise HTTPException(status.HTTP_409_CONFLICT, "This connection is being removed")


async def _is_admin(session: AsyncSession, principal: Principal, workspace_id: uuid.UUID) -> bool:
    access = await permissions.get_workspace_access(session, principal, workspace_id)
    return access is not None and access.role.at_least(Role.ADMIN)


async def _target(
    session: AsyncSession,
    principal: Principal,
    connection: Connection,
    rule: RoutingRule,
    project_id: uuid.UUID,
    level_rank: int | None,
    private: bool | None,
    at_least_project_level: bool = False,
) -> None:
    """Point the rule at a project the caller administers, at a level they read.

    Without a level, or with one that is only a floor (a level suggested or shown before),
    the project's level as it is now counts too: read under a lock, so a change of it
    either commits first and is seen, or waits for this."""
    access = await permissions.require_project_access(session, principal, project_id, Role.ADMIN)
    workspace_id = access.workspace_id
    # Never below the connection's own level, when it has one.
    floor = connection.level_rank
    if level_rank is None or at_least_project_level:
        default = await _project_level(session, project_id)
        level_rank = default if level_rank is None else max(level_rank, default)
        if floor is not None:
            level_rank = max(level_rank, floor)
    await ensure_level_exists(session, workspace_id, level_rank)
    permissions.ensure_can_assign_level(access, level_rank)
    if floor is not None and level_rank < floor:
        raise _invalid("A rule cannot file below the level of the connection")
    personal = connection.scope is ConnectionScope.PERSONAL
    if private is None:
        private = personal and connection.audience_id is not None
    if private and not personal:
        raise _invalid("Only a personal connection can keep what it imports private")
    if personal and connection.audience_id is not None and not private:
        raise _invalid("What a private connection imports stays private to its owner")
    audience_id = None
    if private:
        same = [
            audience
            for audience, workspace in (
                (rule.audience_id, rule.workspace_id),
                (connection.audience_id, connection.workspace_id),
            )
            if audience is not None and workspace == workspace_id
        ]
        if same:
            audience_id = same[0]
        else:
            assert connection.owner_id is not None
            audience_id = (await create_audience(session, workspace_id, [connection.owner_id])).id
    accepted = await _is_admin(session, principal, workspace_id)
    rule.workspace_id = workspace_id
    rule.project_id = project_id
    rule.level_rank = level_rank
    rule.audience_id = audience_id
    rule.created_by_id = principal.user_id
    rule.state = RouteState.ACTIVE if accepted else RouteState.PENDING
    rule.state_message = rule.state_message_code = None
    rule.accepted_by_id = principal.user_id if accepted else None
    rule.accepted_at = datetime.now(UTC) if accepted else None


async def _project_level(session: AsyncSession, project_id: uuid.UUID) -> int:
    """The project's level, locked until the transaction ends."""
    level = await session.scalar(
        select(Project.default_level_rank)
        .where(Project.id == project_id)
        .with_for_update(read=True)
    )
    assert level is not None
    return level


async def list_rules(
    session: AsyncSession, principal: Principal, connection_id: uuid.UUID
) -> list[RoutingRule]:
    """The rules of a connection in the order they are tried."""
    connection = await _managed(session, principal, connection_id)
    return list(
        await session.scalars(
            select(RoutingRule)
            .where(RoutingRule.connection_id == connection.id)
            .order_by(RoutingRule.position, RoutingRule.created_at, RoutingRule.id)
        )
    )


@dataclass(frozen=True, slots=True)
class SeenRule:
    rule: RoutingRule
    # The caller may read what it tests and where it files, as accepting it needs: they
    # can open its project and are cleared for its level. Otherwise they may only remove it.
    readable: bool
    # The caller can open the project it files into.
    project_known: bool


async def _sight(
    session: AsyncSession, principal: Principal
) -> Callable[[RoutingRule], tuple[bool, bool]]:
    """Whether the caller may read a rule into a workspace they administer, and whether they
    can open its project: an admin is not cleared for every project and level there."""
    projects = {
        access.project_id: access
        for access in await permissions.list_project_access(session, principal)
    }

    def sight(rule: RoutingRule) -> tuple[bool, bool]:
        project = projects.get(rule.project_id) if rule.project_id else None
        if project is None:
            return False, False
        return project.clearance_rank >= rule.level_rank, True

    return sight


async def list_workspace_rules(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID
) -> list[SeenRule]:
    """For owners and admins: the rules of any connection that file into their workspace,
    each with what the caller may read of it, as in the Inbox."""
    await permissions.require_workspace_access(session, principal, workspace_id, Role.ADMIN)
    sight = await _sight(session, principal)
    return [
        SeenRule(rule, *sight(rule))
        for rule in await session.scalars(
            select(RoutingRule)
            .where(RoutingRule.workspace_id == workspace_id)
            .order_by(RoutingRule.created_at, RoutingRule.id)
        )
    ]


async def create_rule(
    session: AsyncSession,
    principal: Principal,
    connection_id: uuid.UUID,
    *,
    conditions: RouteConditions,
    project_id: uuid.UUID,
    level_rank: int | None = None,
    private: bool | None = None,
    at_least_project_level: bool = False,
) -> RoutingRule:
    """Add a rule after the others; it applies to the items imported from now on."""
    permissions.ensure_browser_session(principal)
    connection = await _managed(session, principal, connection_id)
    _ensure_open(connection)
    count, last = (
        await session.execute(
            select(func.count(), func.max(RoutingRule.position)).where(
                RoutingRule.connection_id == connection.id
            )
        )
    ).one()
    if count >= MAX_RULES:
        raise _invalid(f"A connection has at most {MAX_RULES} routing rules")
    rule = RoutingRule(
        connection_id=connection.id,
        position=0 if last is None else last + 1,
        conditions=conditions.model_dump(mode="json"),
    )
    await _target(
        session,
        principal,
        connection,
        rule,
        project_id,
        level_rank,
        private,
        at_least_project_level,
    )
    session.add(rule)
    await session.flush()
    await audit(session, connection, rule, "create", state=rule.state)
    await _changed(session, connection)
    return rule


async def _lock_rule(
    session: AsyncSession, connection_id: uuid.UUID, rule_id: uuid.UUID
) -> RoutingRule:
    """The rule, locked after its connection: every change takes the connection first, then
    its rules by id, so two changes never wait for each other in a circle."""
    rule = await session.get(RoutingRule, rule_id, with_for_update=True, populate_existing=True)
    if rule is None or rule.connection_id != connection_id:
        raise _not_found()
    return rule


async def _lock_connection(session: AsyncSession, connection_id: uuid.UUID) -> Connection:
    connection = await session.get(
        Connection, connection_id, with_for_update={"key_share": True}, populate_existing=True
    )
    if connection is None:
        raise _not_found()
    return connection


async def _own_rule(
    session: AsyncSession, principal: Principal, connection_id: uuid.UUID, rule_id: uuid.UUID
) -> tuple[Connection, RoutingRule]:
    connection = await _managed(session, principal, connection_id)
    return connection, await _lock_rule(session, connection.id, rule_id)


async def _target_admin_rule(
    session: AsyncSession, principal: Principal, connection_id: uuid.UUID, rule_id: uuid.UUID
) -> tuple[Connection, RoutingRule] | None:
    """The rule, locked, when the caller administers the workspace it files into; None
    otherwise. Checked again once it is locked: it may have been retargeted meanwhile."""
    workspace_id = await session.scalar(
        select(RoutingRule.workspace_id).where(
            RoutingRule.id == rule_id, RoutingRule.connection_id == connection_id
        )
    )
    if workspace_id is None or not await _is_admin(session, principal, workspace_id):
        return None
    connection = await _lock_connection(session, connection_id)
    rule = await _lock_rule(session, connection.id, rule_id)
    if rule.workspace_id != workspace_id and not await _is_admin(
        session, principal, rule.workspace_id
    ):
        return None
    return connection, rule


def _ensure_seen(
    rule: RoutingRule, expected_updated_at: datetime | None, *, pending: bool = False
) -> None:
    """Decide on the rule as the caller saw it: any change since (its conditions, its target,
    its acceptance) bumps its revision, and they look again."""
    if expected_updated_at is not None and rule.updated_at != expected_updated_at:
        raise HTTPException(status.HTTP_409_CONFLICT, "This rule changed since you saw it")
    if pending and rule.state is not RouteState.PENDING:
        raise HTTPException(status.HTTP_409_CONFLICT, "This rule is not waiting to be accepted")


async def update_rule(
    session: AsyncSession,
    principal: Principal,
    connection_id: uuid.UUID,
    rule_id: uuid.UUID,
    changes: Mapping[str, Any],
) -> RoutingRule:
    """Change the conditions or the target of a rule.

    Keys: ``conditions``, ``project_id``, ``level_rank``, ``private``,
    ``at_least_project_level``. The caller becomes its author and the target is checked
    again, so a paused rule can come back.
    """
    permissions.ensure_browser_session(principal)
    connection, rule = await _own_rule(session, principal, connection_id, rule_id)
    _ensure_open(connection)
    if changes.get("conditions") is not None:
        rule.conditions = RouteConditions.model_validate(changes["conditions"]).model_dump(
            mode="json"
        )
    project_id = changes.get("project_id") or rule.project_id
    if project_id is None:
        raise _invalid("Choose the project the rule files into")
    level_rank = changes.get("level_rank")
    if level_rank is None and project_id == rule.project_id:
        level_rank = rule.level_rank
    private = changes.get("private")
    if private is None:
        # What a rule keeps for the owner stays theirs wherever it now files, and a
        # connection made private since keeps its rules private when they are saved again:
        # only an explicit change shares it.
        private = rule.audience_id is not None or connection.audience_id is not None
    before = {"project_id": rule.project_id, "level_rank": rule.level_rank}
    at_least = bool(changes.get("at_least_project_level"))
    await _target(session, principal, connection, rule, project_id, level_rank, private, at_least)
    await session.flush()
    await audit(session, connection, rule, "update", previous=before, state=rule.state)
    await _changed(session, connection)
    return rule


async def reorder_rules(
    session: AsyncSession,
    principal: Principal,
    connection_id: uuid.UUID,
    rule_ids: Sequence[uuid.UUID],
) -> list[RoutingRule]:
    """Put the rules in this order: every rule of the connection, once."""
    permissions.ensure_browser_session(principal)
    connection = await _managed(session, principal, connection_id)
    _ensure_open(connection)
    rules = {
        rule.id: rule
        for rule in await session.scalars(
            select(RoutingRule)
            .where(RoutingRule.connection_id == connection.id)
            .order_by(RoutingRule.id)
            .with_for_update()
        )
    }
    if len(rule_ids) != len(rules) or set(rule_ids) != set(rules):
        raise _invalid("List every rule of the connection once")
    for position, rule_id in enumerate(rule_ids):
        rules[rule_id].position = position
    await session.flush()
    await events.emit(
        session,
        "connection.rule_reorder",
        workspace_id=connection.workspace_id,
        target_type="connection",
        target_id=connection.id,
        metadata={"rule_ids": [str(rule_id) for rule_id in rule_ids]},
    )
    await _changed(session, connection)
    return [rules[rule_id] for rule_id in rule_ids]


async def delete_rule(
    session: AsyncSession,
    principal: Principal,
    connection_id: uuid.UUID,
    rule_id: uuid.UUID,
    *,
    expected_updated_at: datetime | None = None,
    pending: bool = False,
) -> None:
    """Remove a rule: for who manages the connection, and for the owners and admins of the
    workspace it files into. What it filed stays where it is. A refusal names the revision
    it refuses and holds only while the rule still waits to be accepted."""
    permissions.ensure_browser_session(principal)
    if pending and expected_updated_at is None:
        raise _invalid("A refusal names the revision of the rule it refuses")
    found = await _target_admin_rule(session, principal, connection_id, rule_id)
    connection, rule = found or await _own_rule(session, principal, connection_id, rule_id)
    _ensure_seen(rule, expected_updated_at, pending=pending)
    await audit(session, connection, rule, "delete")
    await reclaim_holds(session, connection, rule)
    await session.delete(rule)
    await session.flush()
    await _changed(session, connection)


async def accept_rule(
    session: AsyncSession,
    principal: Principal,
    connection_id: uuid.UUID,
    rule_id: uuid.UUID,
    *,
    expected_updated_at: datetime,
) -> RoutingRule:
    """For an owner or admin of the workspace a pending rule files into: let it file, as it
    is in the revision they saw."""
    permissions.ensure_browser_session(principal)
    found = await _target_admin_rule(session, principal, connection_id, rule_id)
    if found is None:
        raise _not_found()
    connection, rule = found
    _ensure_seen(rule, expected_updated_at)
    if rule.state is not RouteState.PENDING or rule.project_id is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "This rule is not waiting to be accepted")
    access = await permissions.require_project_access(session, principal, rule.project_id)
    permissions.ensure_can_assign_level(access, rule.level_rank)
    _ensure_open(connection)
    rule.state = RouteState.ACTIVE
    rule.accepted_by_id = principal.user_id
    rule.accepted_at = datetime.now(UTC)
    await session.flush()
    await audit(session, connection, rule, "accept")
    await _changed(session, connection)
    return rule


# --- Previews ---------------------------------------------------------------

#: Latest items a preview of conditions looks at.
PREVIEW_ITEMS = 100
PREVIEW_EXAMPLES = 5


async def rule_audience(
    session: AsyncSession, principal: Principal, connection_id: uuid.UUID, rule_id: uuid.UUID
) -> service.AudiencePreview:
    """Who reads what a rule files, for who manages the connection and can open the
    project it files into; 404 for anyone else, who must not learn who reads there."""
    connection = await _managed(session, principal, connection_id)
    rule = await session.get(RoutingRule, rule_id)
    if rule is None or rule.connection_id != connection.id or rule.project_id is None:
        raise _not_found()
    if await permissions.get_project_access(session, principal, rule.project_id) is None:
        raise _not_found()
    return await service.audience_of(
        session,
        rule.workspace_id,
        rule.project_id,
        rule.level_rank,
        owner_id=connection.owner_id if rule.audience_id is not None else None,
        rule_id=rule.id,
    )


@dataclass(frozen=True, slots=True)
class Preview:
    checked: int
    # What the conditions take, once the rules tried before them took theirs.
    matched: int
    # What they would match but a rule tried before takes first.
    taken_first: int
    examples: list[str]


async def preview_conditions(
    session: AsyncSession,
    principal: Principal,
    connection_id: uuid.UUID,
    conditions: RouteConditions,
    *,
    rule_id: uuid.UUID | None = None,
) -> Preview:
    """How the conditions fare on the latest items of the connection the caller reads,
    and on the items that wait which the caller may see (in a browser session only: what
    waits is in no agent's reach), with a few titles of what they take. The rules tried
    before them take their items first: every rule for new conditions, those above it for
    the rule ``rule_id``."""
    connection = await _managed(session, principal, connection_id)
    matcher = Matcher.of(conditions)
    earlier: list[Matcher | None] = []
    for rule in await session.scalars(
        select(RoutingRule)
        .where(RoutingRule.connection_id == connection.id)
        .order_by(RoutingRule.position, RoutingRule.created_at, RoutingRule.id)
    ):
        if rule.id == rule_id:
            break
        try:
            earlier.append(Matcher.of(rule.conditions))
        except ValidationError:
            earlier.append(None)  # Unreadable: it takes everything.
    items = await session.scalars(
        memory_access.readable_items(principal)
        .where(MemoryItem.connection_id == connection.id)
        .order_by(MemoryItem.created_at.desc(), MemoryItem.id.desc())
        .limit(PREVIEW_ITEMS)
    )
    sources = [(_as_source(item), item.title or item.item_type) for item in items]
    rows = (
        (
            await session.execute(
                select(UnroutedItem, Connection)
                .join(Connection, Connection.id == UnroutedItem.connection_id)
                .where(UnroutedItem.connection_id == connection.id)
                .order_by(UnroutedItem.created_at.desc(), UnroutedItem.id.desc())
                .limit(PREVIEW_ITEMS)
            )
        ).all()
        if principal.token_id is None
        else []
    )
    for waiting in await _floors(session, principal, rows):
        source = SourceItem.model_validate(waiting.item.item)
        sources.append((source, source.title or source.type))
    matched: list[str] = []
    taken_first = 0
    for source, title in sources:
        if not matcher.matches(source):
            continue
        if any(rule is None or rule.matches(source) for rule in earlier):
            taken_first += 1
        else:
            matched.append(title)
    return Preview(len(sources), len(matched), taken_first, matched[:PREVIEW_EXAMPLES])


def _as_source(item: MemoryItem) -> SourceItem:
    return SourceItem(
        type=item.item_type,
        title=item.title,
        body=item.body,
        labels=tuple(item.labels or ()),
        author=Author(name=item.author_name, external_id=item.author_external_id)
        if item.author_name or item.author_external_id
        else None,
        metadata=dict(item.meta or {}),
    )


# --- The routing log ----------------------------------------------------------

#: Latest routed items listed at once.
ROUTED_ITEMS = 100


async def routed_items(
    session: AsyncSession, principal: Principal, connection_id: uuid.UUID
) -> list[Row[Any]]:
    """Where the latest items of the connection went when they were imported, and what
    sent them there, for who manages it: only the items the caller can read, newest first.
    Where an item was filed is told only when the caller can read that project too."""
    connection = await service.get_connection(session, principal, connection_id, manage=True)
    filed = permissions.access_scope_cte(principal)
    rows = await session.execute(
        memory_access.readable_items(principal)
        .join(RoutedItem, RoutedItem.item_id == MemoryItem.id)
        .outerjoin(filed, filed.c.project_id == RoutedItem.project_id)
        .with_only_columns(
            MemoryItem.id.label("item_id"),
            MemoryItem.item_type,
            MemoryItem.title,
            MemoryItem.url,
            MemoryItem.workspace_id,
            MemoryItem.project_id,
            MemoryItem.level_rank,
            MemoryItem.created_at,
            RoutedItem.via,
            RoutedItem.rule_id,
            case((filed.c.project_id.is_not(None), RoutedItem.workspace_id)).label(
                "filed_workspace_id"
            ),
            filed.c.project_id.label("filed_project_id"),
            maintain_column_froms=True,
        )
        .where(MemoryItem.connection_id == connection.id)
        .order_by(MemoryItem.created_at.desc(), MemoryItem.id.desc())
        .limit(ROUTED_ITEMS)
    )
    return list(rows)


# --- Re-routing what was imported --------------------------------------------

#: Items one re-routing plan proposes to move at once; the rest comes in the next plan.
MAX_REROUTE = 1000
REROUTE_EXAMPLES = 3

#: Where a rule files: workspace, project, level, and whether for the owner alone.
_Place = tuple[uuid.UUID, uuid.UUID, int, bool]


@dataclass(slots=True)
class Reroute:
    """Imported items the rules now file in another project of the same workspace."""

    workspace_id: uuid.UUID
    source_project_id: uuid.UUID
    target_project_id: uuid.UUID
    # The level of the rule that now takes them: the move raises what is below it.
    level_rank: int
    item_ids: list[uuid.UUID]
    examples: list[str]


@dataclass(frozen=True, slots=True)
class ReroutePlan:
    checked: int
    groups: list[Reroute]
    # Beyond what one plan proposes: they come in the next one.
    more: int
    # The rules now file them in another workspace: an item never changes workspace.
    elsewhere: int
    # They stay where they are: what now takes them cannot file, would keep them for the
    # owner alone, files where the caller cannot move them, or nothing takes them.
    kept: int


async def reroute_plan(
    session: AsyncSession, principal: Principal, connection_id: uuid.UUID
) -> ReroutePlan:
    """Where the rules as they are now would file what the connection already imported,
    for who manages it: the top-level items the caller reads that they would put in another
    project of the same workspace, grouped by where they are and where they would go.

    Nothing moves here: each group is moved with the move of imported items, with its
    confirmation and audit, and its trees, facts and checks. Only what the caller may move
    is proposed: they edit both projects and are cleared for the level it ends at.
    """
    connection = await service.get_connection(session, principal, connection_id, manage=True)
    # The first rule that takes an item decides, as for a new one; None files nowhere.
    places: list[tuple[Matcher | None, _Place | None]] = []
    for rule in await session.scalars(
        select(RoutingRule)
        .where(RoutingRule.connection_id == connection.id)
        .order_by(RoutingRule.position, RoutingRule.created_at, RoutingRule.id)
    ):
        try:
            matcher: Matcher | None = Matcher.of(rule.conditions)
        except ValidationError:
            places.append((None, None))  # Unreadable: it takes everything, and files nothing.
            continue
        place = None
        if (
            rule.state is RouteState.ACTIVE
            and rule.project_id is not None
            and await rule_problem(session, rule, connection) is None
        ):
            place = (
                rule.workspace_id,
                rule.project_id,
                rule.level_rank,
                rule.audience_id is not None,
            )
        places.append((matcher, place))
    default = _default_place(connection)
    access = {
        project.project_id: project
        for project in await permissions.list_project_access(session, principal)
        if project.role.at_least(Role.EDITOR)
    }
    groups: dict[tuple[uuid.UUID, uuid.UUID, int], Reroute] = {}
    checked = proposed = more = elsewhere = kept = 0
    items = await session.stream_scalars(
        memory_access.readable_items(principal)
        .where(
            MemoryItem.connection_id == connection.id,
            MemoryItem.kind == MemoryKind.SOURCE,
            MemoryItem.source_type != memory_access.CONVERSATION_SOURCE_TYPE,
            MemoryItem.parent_id.is_(None),
        )
        .order_by(MemoryItem.created_at.desc(), MemoryItem.id.desc())
        .execution_options(yield_per=500)
    )
    async for item in items:
        checked += 1
        source = _as_source(item)
        taken = next(
            (place for matcher, place in places if matcher is None or matcher.matches(source)),
            default,
        )
        if taken is None:
            kept += 1
            continue
        workspace_id, project_id, level_rank, private = taken
        if project_id == item.project_id:
            continue
        if workspace_id != item.workspace_id:
            elsewhere += 1
            continue
        target = access.get(project_id)
        if (
            private
            or item.audience_id is not None
            or item.project_id not in access
            or target is None
            or target.clearance_rank < max(level_rank, item.level_rank)
        ):
            kept += 1
            continue
        if proposed >= MAX_REROUTE:
            more += 1
            continue
        proposed += 1
        key = (item.project_id, project_id, level_rank)
        group = groups.get(key)
        if group is None:
            group = groups[key] = Reroute(
                workspace_id, item.project_id, project_id, level_rank, [], []
            )
        group.item_ids.append(item.id)
        if len(group.examples) < REROUTE_EXAMPLES:
            group.examples.append(item.title or item.item_type)
    return ReroutePlan(checked, list(groups.values()), more, elsewhere, kept)


def _default_place(connection: Connection) -> _Place | None:
    """Where what no rule takes goes: the connection's own project, when it has one."""
    if connection.project_id is None or connection.level_rank is None:
        return None
    return (
        connection.workspace_id,
        connection.project_id,
        connection.level_rank,
        connection.audience_id is not None,
    )


# --- Items waiting for a destination ----------------------------------------

#: Waiting items listed at once, newest first.
MAX_WAITING = 200


@dataclass(frozen=True, slots=True)
class Waiting:
    item: UnroutedItem
    connection: Connection
    # The clearance needed to see it: the lowest level it may be filed at, or the top one
    # when nothing says.
    floor: int
    # The lowest level a person may file it at.
    minimum: int
    # Only the owner of the connection sees it and files it, for themselves alone.
    private: bool


async def _floors(
    session: AsyncSession, principal: Principal, rows: Sequence[tuple[UnroutedItem, Connection]]
) -> list[Waiting]:
    """What the caller may see of these: the content of an item that waits has no level
    yet, so it is shown to the admins of its workspace cleared for the lowest level it may
    be filed at there (the top one when the source restricts it, or when nothing says),
    and, when it was held private or its connection or the rule that holds it keeps it
    private now, to the owner of the connection alone. That level is the highest of what
    the item was held with, the connection's level now and the level of its rule now, when
    it files there."""
    accesses: dict[uuid.UUID, Any] = {}
    tops: dict[uuid.UUID, int] = {}
    sends: dict[uuid.UUID, bool] = {}
    rules = {
        rule.id: rule
        for rule in await session.scalars(
            select(RoutingRule).where(
                RoutingRule.id.in_({row.rule_id for row, _ in rows if row.rule_id})
            )
        )
    }
    seen = []
    for row, connection in rows:
        workspace_id = row.workspace_id
        if workspace_id not in accesses:
            accesses[workspace_id] = await permissions.get_workspace_access(
                session, principal, workspace_id
            )
            tops[workspace_id] = await engine.top_level_rank(session, workspace_id)
        access = accesses[workspace_id]
        if access is None or not access.role.at_least(Role.ADMIN):
            continue
        rule = rules.get(row.rule_id) if row.rule_id else None
        # The strictest of what it was held with and what its connection and rule keep now:
        # a rule made private since keeps what it holds for the owner before any job runs.
        private = (
            row.private
            or connection.audience_id is not None
            or (rule is not None and rule.audience_id is not None)
        )
        if private and connection.owner_id != principal.user_id:
            continue
        if rule is not None and not row.home and workspace_id != connection.workspace_id:
            # Held where its rule files: only while that rule may still send it there.
            if rule.id not in sends:
                sends[rule.id] = (
                    rule.state is not RouteState.PAUSED
                    and await rule_problem(session, rule, connection) is None
                )
            if not sends[rule.id]:
                continue
        levels = [
            level for level in (row.min_level_rank, connection.level_rank) if level is not None
        ]
        if rule is not None and rule.workspace_id == workspace_id:
            levels.append(rule.level_rank)
        # A level asked for in another workspace counts up to the top one of this one.
        top = tops[workspace_id]
        minimum = top if row.restricted else min(max(levels, default=0), top)
        floor = top if row.restricted or not levels else minimum
        if access.clearance_rank >= floor:
            seen.append(Waiting(row, connection, floor, minimum, private))
    return seen


async def list_waiting(
    session: AsyncSession,
    principal: Principal,
    *,
    workspace_id: uuid.UUID | None = None,
    connection_id: uuid.UUID | None = None,
) -> list[Waiting]:
    """Items waiting for a destination, in a workspace or of a connection, that the caller
    could file: see :func:`_floors`. Only in a browser session: what waits is in no
    memory, search or agent."""
    permissions.ensure_browser_session(principal)
    stmt = select(UnroutedItem, Connection).join(
        Connection, Connection.id == UnroutedItem.connection_id
    )
    if workspace_id is not None:
        await permissions.require_workspace_access(session, principal, workspace_id, Role.ADMIN)
        stmt = stmt.where(UnroutedItem.workspace_id == workspace_id)
    if connection_id is not None:
        connection = await service.get_connection(session, principal, connection_id)
        stmt = stmt.where(UnroutedItem.connection_id == connection.id)
    return await _visible(session, principal, stmt)


async def get_waiting(
    session: AsyncSession, principal: Principal, waiting_id: uuid.UUID
) -> Waiting:
    """An item waiting for a destination, for who could file it (see :func:`_floors`), however
    old; 404 for anyone else. Only in a browser session, as :func:`list_waiting`."""
    permissions.ensure_browser_session(principal)
    rows = (await session.execute(_waiting_rows().where(UnroutedItem.id == waiting_id))).all()
    seen = await _floors(session, principal, rows)
    if not seen:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Item not found")
    return seen[0]


async def every_waiting(
    session: AsyncSession, principal: Principal, connection_id: uuid.UUID
) -> AsyncIterator[list[Waiting]]:
    """Every item of a connection waiting for a destination that the caller could file, in
    batches, newest first, for what must weigh them all; as :func:`list_waiting`."""
    permissions.ensure_browser_session(principal)
    connection = await service.get_connection(session, principal, connection_id)
    async with aclosing(
        _batches(
            session, principal, _waiting_rows().where(UnroutedItem.connection_id == connection.id)
        )
    ) as batches:
        async for batch in batches:
            yield batch


#: A position in a list read newest first: after this creation time and id.
After = tuple[datetime, uuid.UUID]


async def _batches(
    session: AsyncSession,
    principal: Principal,
    stmt: Any,
    *,
    after: After | None = None,
    payload: bool = True,
) -> AsyncIterator[list[Waiting]]:
    """What the caller may see of these rows (see :func:`_floors`), newest first, read in
    batches, each after the last row of the one before: rows hidden from them never crowd
    out older ones they may see. Without ``payload`` the content of the items is not read,
    for what only counts them."""
    if not payload:
        stmt = stmt.options(defer(UnroutedItem.item))
    while True:
        batch = stmt
        if after is not None:
            batch = batch.where(tuple_(UnroutedItem.created_at, UnroutedItem.id) < after)
        rows = (
            await session.execute(
                batch.order_by(UnroutedItem.created_at.desc(), UnroutedItem.id.desc()).limit(
                    MAX_WAITING
                )
            )
        ).all()
        yield await _floors(session, principal, rows)
        if len(rows) < MAX_WAITING:
            return
        after = (rows[-1][0].created_at, rows[-1][0].id)


async def _visible(
    session: AsyncSession,
    principal: Principal,
    stmt: Any,
    *,
    limit: int | None = None,
    after: After | None = None,
) -> list[Waiting]:
    """The newest of these rows the caller may see, up to ``limit`` (``MAX_WAITING``
    unless given), after ``after``."""
    limit = MAX_WAITING if limit is None else limit
    seen: list[Waiting] = []
    async with aclosing(_batches(session, principal, stmt, after=after)) as batches:
        async for batch in batches:
            seen.extend(batch)
            if len(seen) >= limit:
                break
    return seen[:limit]


async def _count[K](
    session: AsyncSession, principal: Principal, stmt: Any, key: Callable[[Waiting], K]
) -> Counter[K]:
    """How many of these rows the caller may see, by ``key``, without reading what the items
    hold nor keeping them."""
    counts: Counter[K] = Counter()
    async with aclosing(_batches(session, principal, stmt, payload=False)) as batches:
        async for batch in batches:
            counts.update(key(one) for one in batch)
    return counts


def source_name(connection: Connection, principal: Principal) -> str | None:
    """The name of the connection, or None for a personal connection of someone else: its
    name is theirs, as is what it says about them."""
    if connection.scope is ConnectionScope.PERSONAL and connection.owner_id != principal.user_id:
        return None
    return connection.name


@dataclass(frozen=True, slots=True)
class PendingRule:
    rule: RoutingRule
    connection: Connection
    # Null for a personal connection of someone else: its name is theirs.
    connection_name: str | None
    author_name: str | None
    # What the rule holds in its workspace until it is accepted, among what the caller
    # may see of it.
    waiting: int
    # The caller may read what it tests and where it files, as accepting it needs: they
    # can open its project and are cleared for its level. Otherwise they may only refuse it.
    readable: bool
    # The caller can open the project it files into.
    project_known: bool


#: Items to sort, and rules to accept, listed at once in the Inbox.
INBOX_PAGE = 50


@dataclass(frozen=True, slots=True)
class Decisions:
    items: list[Waiting]
    rules: list[PendingRule]
    # Where the next page of each starts; None when there is no more.
    items_after: After | None
    rules_after: After | None


async def _administered(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID | None = None
) -> list[uuid.UUID]:
    """The workspaces the caller owns or administers, or that one among them. None for a
    token: what waits is in no memory, search or agent."""
    if principal.token_id is not None:
        return []
    return [
        access.workspace_id
        for access in await permissions.list_workspace_access(session, principal)
        if access.role.at_least(Role.ADMIN)
        and (workspace_id is None or access.workspace_id == workspace_id)
    ]


def _waiting_rows() -> Any:
    return select(UnroutedItem, Connection).join(
        Connection, Connection.id == UnroutedItem.connection_id
    )


def _pending_rules(admin: Sequence[uuid.UUID]) -> Any:
    return (
        select(RoutingRule, Connection, User.name)
        .join(Connection, Connection.id == RoutingRule.connection_id)
        .outerjoin(User, User.id == RoutingRule.created_by_id)
        .where(
            RoutingRule.state == RouteState.PENDING,
            RoutingRule.workspace_id.in_(admin),
            Connection.state != ConnectionState.DISABLED,
        )
    )


async def awaiting_decision(
    session: AsyncSession,
    principal: Principal,
    *,
    workspace_id: uuid.UUID | None = None,
    items_after: After | None = None,
    rules_after: After | None = None,
    items: bool = True,
    rules: bool = True,
) -> Decisions:
    """What waits for a routing decision of the caller, in the workspaces they own or
    administer (or in one of them), newest first, a page at a time: the items there they
    could file, and the rules into them that wait to be accepted. Only in a browser
    session: what waits is in no memory, search or agent."""
    admin = await _administered(session, principal, workspace_id)
    waiting: list[Waiting] = []
    pending: list[PendingRule] = []
    next_items = next_rules = None
    if admin and items:
        waiting = await _visible(
            session,
            principal,
            _waiting_rows().where(UnroutedItem.workspace_id.in_(admin)),
            limit=INBOX_PAGE + 1,
            after=items_after,
        )
        if len(waiting) > INBOX_PAGE:
            waiting = waiting[:INBOX_PAGE]
            next_items = (waiting[-1].item.created_at, waiting[-1].item.id)
    if admin and rules:
        stmt = _pending_rules(admin)
        if rules_after is not None:
            stmt = stmt.where(tuple_(RoutingRule.created_at, RoutingRule.id) < rules_after)
        found = list(
            (
                await session.execute(
                    stmt.order_by(RoutingRule.created_at.desc(), RoutingRule.id.desc()).limit(
                        INBOX_PAGE + 1
                    )
                )
            ).all()
        )
        if len(found) > INBOX_PAGE:
            found = found[:INBOX_PAGE]
            next_rules = (found[-1][0].created_at, found[-1][0].id)
        pending = await _pending(session, principal, found)
    return Decisions(waiting, pending, next_items, next_rules)


async def _pending(
    session: AsyncSession, principal: Principal, found: Sequence[Any]
) -> list[PendingRule]:
    if not found:
        return []
    # What each rule holds where it files, counted only where the caller may see it.
    held = await _count(
        session,
        principal,
        _waiting_rows()
        .join(RoutingRule, RoutingRule.id == UnroutedItem.rule_id)
        .where(
            RoutingRule.id.in_([rule.id for rule, _, _ in found]),
            UnroutedItem.workspace_id == RoutingRule.workspace_id,
        ),
        lambda one: one.item.rule_id,
    )
    sight = await _sight(session, principal)
    pending = []
    for rule, connection, author in found:
        readable, project_known = sight(rule)
        pending.append(
            PendingRule(
                rule,
                connection,
                source_name(connection, principal),
                author,
                held.get(rule.id, 0),
                readable=readable,
                project_known=project_known,
            )
        )
    return pending


@dataclass(frozen=True, slots=True)
class DecisionCounts:
    # By workspace and connection: the items there the caller could file.
    items: Counter[tuple[uuid.UUID, uuid.UUID]]
    # By workspace: the rules into it that wait to be accepted.
    rules: Counter[uuid.UUID]


async def count_decisions(session: AsyncSession, principal: Principal) -> DecisionCounts:
    """How many decisions of :func:`awaiting_decision` wait, in full, without reading what
    the items hold: by workspace and source for the items, by workspace for the rules."""
    admin = await _administered(session, principal)
    if not admin:
        return DecisionCounts(Counter(), Counter())
    items = await _count(
        session,
        principal,
        _waiting_rows().where(UnroutedItem.workspace_id.in_(admin)),
        lambda one: (one.item.workspace_id, one.item.connection_id),
    )
    rules = Counter(
        dict(
            (
                await session.execute(
                    _pending_rules(admin)
                    .with_only_columns(RoutingRule.workspace_id, func.count())
                    .group_by(RoutingRule.workspace_id)
                )
            ).all()
        )
    )
    return DecisionCounts(items, rules)


async def file_waiting_item(
    session: AsyncSession,
    principal: Principal,
    waiting_id: uuid.UUID,
    *,
    project_id: uuid.UUID,
    level_rank: int | None = None,
    at_least_project_level: bool = False,
) -> MemoryItem:
    """File an item that waits into a project of the workspace it waits in.

    For an admin of that workspace who may see it, administers the project and is
    cleared for the level, never below the lowest one it may be filed at; what the
    source restricts goes to the top level. A level that is only a floor (one suggested
    before) rises to the project's level as it is now, and to that lowest one. A private
    connection's item stays its owner's. Audited in the workspace.

    The connection, then the item, are locked before anything is decided: a change of
    the connection's level, privacy or rules, or another writer of the item, either
    commits first and is seen, or waits for this.
    """
    permissions.ensure_browser_session(principal)
    not_found = HTTPException(status.HTTP_404_NOT_FOUND, "Item not found")
    found = (
        await session.execute(
            select(UnroutedItem.connection_id, UnroutedItem.workspace_id).where(
                UnroutedItem.id == waiting_id
            )
        )
    ).one_or_none()
    if found is None:
        raise not_found
    connection_id, workspace_id = found
    # The caller's grants there stay as they are until this is committed: taken before the
    # connection, as a change of grants takes them before the connections it concerns.
    await permissions.lock_membership(session, principal, workspace_id)
    # Like a delivery: a change of the connection's target or rules waits for this.
    connection = await session.scalar(
        select(Connection)
        .where(Connection.id == connection_id)
        .with_for_update(read=True)
        .execution_options(populate_existing=True)
    )
    if connection is None:
        raise not_found
    writer = await engine.Writer.of(session, connection, datetime.now(UTC))
    # The rules are checked, and paused if need be, before the item is taken.
    await writer.prepare(session)
    row = await writer.lock_waiting(session, waiting_id)
    if row is not None and row.workspace_id != workspace_id:
        # Moved meanwhile, back to where its connection keeps it.
        await permissions.lock_membership(session, principal, row.workspace_id)
    seen = await _floors(session, principal, [(row, connection)] if row is not None else [])
    if not seen:
        raise not_found
    waiting = seen[0]
    if connection.state is ConnectionState.DISABLED:
        raise HTTPException(status.HTTP_409_CONFLICT, "This connection is being removed")
    workspace_id = waiting.item.workspace_id
    access = await permissions.require_project_access(session, principal, project_id, Role.ADMIN)
    if access.workspace_id != workspace_id:
        raise _invalid("An item that waits in a workspace is filed in that workspace")
    # Neither the project nor its workspace goes to the trash, nor does the project's level
    # change, before this is committed.
    if not await permissions.lock_active_tenancy(session, workspace_id, project_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    if level_rank is None or at_least_project_level:
        default = await _project_level(session, project_id)
        level_rank = default if level_rank is None else max(level_rank, default)
        if level_rank < waiting.minimum:
            # The first level of the workspace at or above the minimum.
            level_rank = await _level_from(session, workspace_id, waiting.minimum)
    if level_rank < waiting.minimum:
        raise _invalid("This item cannot be filed below the level of its connection")
    await ensure_level_exists(session, workspace_id, level_rank)
    permissions.ensure_can_assign_level(access, level_rank)
    audience_id = None
    if waiting.private:
        audience_id = await _owner_audience(session, connection, waiting.item, workspace_id)
    item = await writer.file_to(
        session,
        waiting.item.external_id,
        Destination(workspace_id, project_id, level_rank, audience_id, RouteVia.MANUAL),
    )
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Item not found")
    await events.emit(
        session,
        "connection.file_waiting",
        workspace_id=workspace_id,
        target_type="connection",
        target_id=connection.id,
        metadata={
            "item_id": item.id,
            "connector": connection.connector_key,
            "project_id": project_id,
            "level_rank": item.level_rank,
        },
    )
    return item


async def _level_from(session: AsyncSession, workspace_id: uuid.UUID, rank: int) -> int:
    found = await session.scalar(
        select(func.min(ConfidentialityLevel.rank)).where(
            ConfidentialityLevel.workspace_id == workspace_id, ConfidentialityLevel.rank >= rank
        )
    )
    if found is None:
        raise _invalid("This workspace has no level this item may be filed at")
    return found


async def _owner_audience(
    session: AsyncSession, connection: Connection, item: UnroutedItem, workspace_id: uuid.UUID
) -> uuid.UUID:
    """The audience of the connection's owner alone in that workspace: the connection's, or
    its rule's, or a new one."""
    if connection.audience_id is not None and connection.workspace_id == workspace_id:
        return connection.audience_id
    if item.rule_id is not None:
        rule = await session.get(RoutingRule, item.rule_id)
        if rule is not None and rule.audience_id is not None and rule.workspace_id == workspace_id:
            return rule.audience_id
    assert connection.owner_id is not None  # Only a personal connection keeps items private.
    return (await create_audience(session, workspace_id, [connection.owner_id])).id
