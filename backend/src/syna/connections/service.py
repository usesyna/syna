"""Connections on behalf of a caller: setup, operation, actions and health.

The caller commits changes, except for cursor updates during guided setup. Every function
that takes a ``principal`` decides what that caller may do through ``syna.permissions``:

* a shared connection is managed by the workspace owners and admins, and seen
  (with its actions) by the editors of its target project;
* a personal connection is seen and managed by its owner alone, who must be an
  editor of the workspace;
* an instance connection is seen and managed by instance admins alone, in a
  browser session, whatever its default project.

Anything else is "not found", so a connection never reveals that it exists.
"""

import asyncio
import secrets as random_tokens
import uuid
from collections import Counter
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import httpx
from fastapi import HTTPException, status
from pydantic import ValidationError
from sqlalchemy import CTE, ColumnElement, and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_object_session
from syna_connector_git.remote import parse_url
from syna_connector_sdk import Capability, Connector, Context, Estimate, Resource, Target

from syna import events, jobs, permissions
from syna.audiences.preview import project_readers
from syna.audiences.service import create_audience
from syna.config import get_settings
from syna.connections import engine, registry, routing, tasks
from syna.connections.errors import (
    FROM_CONNECTOR,
    ConnectionFailure,
    EngineError,
    Problem,
    ProblemCode,
    Sentence,
    describe_validation,
    problem_of,
)
from syna.connections.models import (
    Connection,
    ConnectionRun,
    ConnectionScope,
    ConnectionState,
    RestrictedItem,
    RestrictionState,
    RoutedItem,
    RouteState,
    RoutingRule,
    RunStatus,
    RunTrigger,
    UnroutedItem,
)
from syna.errors import ApiError
from syna.memory import access as memory_access
from syna.memory import service as memory
from syna.memory.errors import ItemNotFound
from syna.memory.models import MemoryItem
from syna.permissions import Principal, ProjectAccess, Role
from syna.workspaces import hold
from syna.workspaces.models import Project
from syna.workspaces.service import ensure_level_exists
from syna.workspaces.switches import changed_actions

__all__ = [
    "MAX_SYNC_INTERVAL",
    "MIN_SYNC_INTERVAL",
    "AudiencePreview",
    "Reach",
    "StepOutcome",
    "accept_unrestricted",
    "activate",
    "audience_of",
    "check",
    "check_target",
    "create_connection",
    "delete_connection",
    "discover",
    "estimate",
    "get_connection",
    "health_sentence",
    "instance_admin",
    "item_counts",
    "keep_restricted",
    "list_actions",
    "list_connections",
    "list_instance_connections",
    "list_unrestricted",
    "pause_connection",
    "preview_audience",
    "reads_everything",
    "request_sync",
    "restart_sync",
    "resume_connection",
    "retry_connection",
    "run_action",
    "update_connection",
    "webhook_url",
    "workspace_overview",
]

MIN_SYNC_INTERVAL = 5
MAX_SYNC_INTERVAL = 7 * 24 * 60
DEFAULT_SYNC_INTERVAL = 60
#: Rough pace of a first import, to tell an admin how long it takes.
ITEMS_PER_MINUTE = 500
#: Longest an action may take in the source. The items it changes stay locked meanwhile, so a
#: change of their level waits for it, never longer than this.
ACTION_TIMEOUT_SECONDS = 30


def _not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, "Connection not found")


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail)


def _invalid(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail)


async def _emit(
    session: AsyncSession,
    verb: str,
    connection: Connection,
    *,
    outcome: events.Outcome = "success",
    **metadata: Any,
) -> None:
    """Record a change of a connection. Never its settings or secrets."""
    await events.emit(
        session,
        f"connection.{verb}",
        workspace_id=connection.workspace_id,
        target_type="connection",
        target_id=connection.id,
        outcome=outcome,
        metadata={"connector": connection.connector_key, "scope": connection.scope, **metadata},
    )


def _connector(key: str) -> Connector:
    connector = registry.get_connector(key)
    if connector is None:
        raise _invalid(f"No connector named '{key}' is installed")
    return connector


def webhook_url(connection: Connection) -> str | None:
    if not engine.has_capability(connection, Capability.WEBHOOK):
        return None
    base = get_settings().public_base_url.rstrip("/")
    return f"{base}/api/v1/hooks/{connection.hook_id}"


def _now() -> datetime:
    return datetime.now(UTC)


def _running(connection: Connection) -> bool:
    return connection.lease_until is not None and connection.lease_until > _now()


# --- Access -----------------------------------------------------------------


def _can_see(
    connection: Connection,
    principal: Principal,
    project: ProjectAccess | None,
    audiences: set[uuid.UUID],
) -> bool:
    """Seen like the content it imports (project, level, audience), then by role."""
    if connection.scope is ConnectionScope.INSTANCE or connection.level_rank is None:
        return False  # Instance admins alone: see :func:`get_connection`.
    if project is None or project.clearance_rank < connection.level_rank:
        return False
    if connection.audience_id is not None and connection.audience_id not in audiences:
        return False
    if connection.scope is ConnectionScope.PERSONAL:
        return connection.owner_id == principal.user_id
    return project.role.at_least(Role.EDITOR)


def needs_attention(principal: Principal, scope: CTE) -> ColumnElement[bool]:
    """Condition between ``Connection`` and an access scope: a source the caller sees that is
    stopped by an error, or failing between two attempts."""
    editors = [role for role in Role if role.at_least(Role.EDITOR)]
    return and_(
        permissions.content_visible(
            principal,
            scope,
            Connection.project_id,
            Connection.level_rank,
            audience_id=Connection.audience_id,
        ),
        or_(
            and_(
                Connection.scope == ConnectionScope.PERSONAL,
                Connection.owner_id == principal.user_id,
            ),
            # Instance connections are for instance admins, whatever their default project.
            and_(Connection.scope == ConnectionScope.SHARED, scope.c.role.in_(editors)),
        ),
        or_(
            Connection.state == ConnectionState.ERROR,
            and_(
                Connection.state == ConnectionState.ACTIVE,
                Connection.consecutive_failures > 0,
                or_(Connection.lease_until.is_(None), Connection.lease_until <= func.now()),
            ),
        ),
    )


async def instance_admin(session: AsyncSession, principal: Principal) -> bool:
    """Whether the caller manages instance connections: an instance admin, in a browser
    session, never through a token, whatever it is limited to."""
    return principal.token_id is None and await permissions.is_instance_admin(session, principal)


async def _audiences(session: AsyncSession, principal: Principal) -> set[uuid.UUID]:
    """The audiences whose content the credential reaches."""
    return set(await session.scalars(permissions.audiences_reached(principal)))


async def get_connection(
    session: AsyncSession,
    principal: Principal,
    connection_id: uuid.UUID,
    *,
    manage: bool = False,
    uses: bool = False,
    lock: bool = False,
) -> Connection:
    """A connection the caller can see, or can manage with ``manage``; 404 otherwise.

    ``uses``: to change or start it, which a personal one takes the right to have
    (``Action.PERSONAL_SOURCES``); stopping and removing it does not."""
    connection = await session.get(
        Connection,
        connection_id,
        # Allow an automation's separate receipt transaction to reference the connection.
        with_for_update={"key_share": True} if lock else None,
        populate_existing=lock,
    )
    if connection is None:
        raise _not_found()
    if connection.scope is ConnectionScope.INSTANCE:
        # Its credentials reach every workspace its rules file into, whatever its default
        # project: workspace roles grant nothing on it.
        if not await instance_admin(session, principal):
            raise _not_found()
        return connection
    assert connection.project_id is not None  # Only an instance connection may lack one.
    workspace = await permissions.get_workspace_access(session, principal, connection.workspace_id)
    if workspace is None:
        raise _not_found()
    project = await permissions.get_project_access(session, principal, connection.project_id)
    if not _can_see(connection, principal, project, await _audiences(session, principal)):
        raise _not_found()
    if manage:
        if connection.scope is ConnectionScope.PERSONAL:
            permissions.ensure_role(workspace, Role.EDITOR)
            if uses:
                await permissions.ensure_may(
                    session, workspace, permissions.Action.PERSONAL_SOURCES
                )
        elif not workspace.role.at_least(Role.ADMIN):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, "Only workspace admins manage shared connections"
            )
    return connection


async def list_connections(
    session: AsyncSession, principal: Principal, *, workspace_id: uuid.UUID | None = None
) -> list[Connection]:
    """The connections the caller can see, in one workspace or in all of theirs.

    For other domains too: automations and MCP list what a caller may act through.
    """
    workspaces = {
        access.workspace_id: access
        for access in await permissions.list_workspace_access(session, principal)
        if workspace_id is None or access.workspace_id == workspace_id
    }
    if not workspaces:
        return []
    projects = await _project_access(session, principal, workspace_id)
    audiences = await _audiences(session, principal)
    rows = await session.scalars(
        select(Connection)
        .where(Connection.workspace_id.in_(workspaces))
        .order_by(Connection.created_at, Connection.id)
    )
    admin: bool | None = None
    seen = []
    for connection in rows:
        if connection.scope is ConnectionScope.INSTANCE:
            if admin is None:
                admin = await instance_admin(session, principal)
            if admin:
                seen.append(connection)
        elif _can_see(connection, principal, projects.get(connection.project_id), audiences):
            seen.append(connection)
    return seen


async def list_instance_connections(
    session: AsyncSession, principal: Principal
) -> list[Connection]:
    """For instance admins: every instance connection, whatever its workspace."""
    if not await instance_admin(session, principal):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This action requires an instance admin")
    return list(
        await session.scalars(
            select(Connection)
            .where(Connection.scope == ConnectionScope.INSTANCE)
            .order_by(Connection.created_at, Connection.id)
        )
    )


async def _project_access(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID | None
) -> dict[uuid.UUID, ProjectAccess]:
    return {
        access.project_id: access
        for access in await permissions.list_project_access(
            session, principal, workspace_id=workspace_id
        )
    }


# --- Settings ---------------------------------------------------------------


def _single_choice(connector: Connector, config: dict[str, Any]) -> dict[str, Any]:
    """A wizard writes the chosen resources as a list; a field that takes one keeps a string."""
    field = connector.manifest.discovery_field
    value = config.get(field) if field else None
    if not isinstance(value, list) or len(value) != 1:
        return config
    if (
        connector.manifest.config_model.model_json_schema()["properties"][field].get("type")
        == "string"
    ):
        return {**config, field: value[0]}
    return config


def chosen_resources(connector: Connector | None, config: Mapping[str, Any]) -> set[str]:
    """The ids saved in the discovery field: a list of them, or one id as a string."""
    field = connector.manifest.discovery_field if connector else None
    value = config.get(field) if field else None
    if not value:
        return set()
    return {value} if isinstance(value, str) else set(value)


def _validate_config(connector: Connector, config: Mapping[str, Any] | None) -> dict[str, Any]:
    try:
        model = connector.manifest.config_model.model_validate(
            _single_choice(connector, dict(config or {}))
        )
    except ValidationError as exc:
        raise _invalid(describe_validation(exc)) from None
    return model.model_dump(mode="json")


def _apply_secrets(
    connection: Connection, connector: Connector, updates: Mapping[str, str | None]
) -> list[str]:
    """Set (or clear, with None or an empty value) secret fields. Returns the changed names."""
    known = connector.manifest.secrets_model.model_fields
    unknown = sorted(set(updates) - set(known))
    if unknown:
        raise _invalid(f"Unknown secret fields: {', '.join(unknown)}")
    try:
        values = engine.read_secrets(connection)
    except EngineError:
        values = {}  # Unreadable with the current key: the new values replace them.
    for name, value in updates.items():
        if value:
            values[name] = value
        else:
            values.pop(name, None)
    engine.write_secrets(connection, values)
    return sorted(updates)


async def _default_project(session: AsyncSession, workspace_id: uuid.UUID) -> uuid.UUID:
    return await session.scalar(
        select(Project.id).where(Project.workspace_id == workspace_id, Project.is_default)
    )


async def _target(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | None,
    level_rank: int | None,
) -> tuple[uuid.UUID, int]:
    """Where a connection may import: a project the caller edits, a level within clearance."""
    project_id = project_id or await _default_project(session, workspace_id)
    access = await permissions.require_project_access(session, principal, project_id, Role.EDITOR)
    if access.workspace_id != workspace_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    if level_rank is None:
        level_rank = await session.scalar(
            select(Project.default_level_rank).where(Project.id == project_id)
        )
    await ensure_level_exists(session, workspace_id, level_rank)
    permissions.ensure_can_assign_level(access, level_rank)
    return project_id, level_rank


async def check_target(
    session: AsyncSession,
    principal: Principal,
    connection: Connection,
    project_id: uuid.UUID | None,
    level_rank: int | None,
) -> None:
    """Refuse a target the caller could not give the connection (for previews)."""
    await _target(
        session,
        principal,
        connection.workspace_id,
        project_id or connection.project_id,
        connection.level_rank if level_rank is None else level_rank,
    )


def _interval(minutes: int | None) -> int:
    minutes = DEFAULT_SYNC_INTERVAL if minutes is None else minutes
    if not MIN_SYNC_INTERVAL <= minutes <= MAX_SYNC_INTERVAL:
        raise _invalid(
            f"The sync interval must be between {MIN_SYNC_INTERVAL} and {MAX_SYNC_INTERVAL} minutes"
        )
    return minutes


async def create_connection(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    *,
    connector_key: str,
    name: str,
    scope: ConnectionScope,
    project_id: uuid.UUID | None = None,
    level_rank: int | None = None,
    private: bool | None = None,
    sync_interval_minutes: int | None = None,
    config: Mapping[str, Any] | None = None,
    secrets: Mapping[str, str | None] | None = None,
) -> Connection:
    """Create a connection in the draft state.

    A shared connection needs a workspace admin; a personal one an editor, and
    it keeps what it imports for its owner alone unless ``private=False``. The
    project defaults to the default project of the workspace and the level to
    the project's; the caller must edit the project and be cleared for the level.

    An instance connection needs an instance admin in a browser session who
    administers ``workspace_id``, its fallback: what no rule takes goes to
    ``project_id`` when given, and otherwise waits there, unrouted.
    """
    instance = scope is ConnectionScope.INSTANCE
    if instance:
        permissions.ensure_browser_session(principal)
        if not await instance_admin(session, principal):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, "Instance connections are created by instance admins"
            )
    minimum = Role.EDITOR if scope is ConnectionScope.PERSONAL else Role.ADMIN
    access = await permissions.require_workspace_access(session, principal, workspace_id, minimum)
    if scope is ConnectionScope.PERSONAL:
        await permissions.ensure_may(session, access, permissions.Action.PERSONAL_SOURCES)
    connector = _connector(connector_key)
    if scope is not ConnectionScope.PERSONAL and private:
        raise _invalid("Only a personal connection can keep what it imports private")
    target: tuple[uuid.UUID | None, int | None] = (None, None)
    if not instance or project_id is not None:
        target = await _target(session, principal, workspace_id, project_id, level_rank)
    project_id, level_rank = target
    personal = scope is ConnectionScope.PERSONAL
    connection = Connection(
        workspace_id=workspace_id,
        project_id=project_id,
        level_rank=level_rank,
        scope=scope,
        owner_id=principal.user_id if personal else None,
        created_by_id=principal.user_id,
        connector_key=connector_key,
        name=name,
        config=_validate_config(connector, config),
        sync_interval_minutes=_interval(sync_interval_minutes),
        hook_id=random_tokens.token_urlsafe(32),
        state=ConnectionState.DRAFT,
        cursor={},
        secret_fields=[],
    )
    if personal and private is not False:
        audience = await create_audience(session, workspace_id, [principal.user_id])
        connection.audience_id = audience.id
    _apply_secrets(connection, connector, secrets or {})
    session.add(connection)
    await session.flush()
    await _emit(
        session,
        "create",
        connection,
        project_id=project_id,
        level_rank=level_rank,
        private=connection.audience_id is not None,
    )
    return connection


async def update_connection(
    session: AsyncSession,
    principal: Principal,
    connection_id: uuid.UUID,
    changes: Mapping[str, Any],
) -> Connection:
    """Change the name, interval, settings, secrets or target of a connection.

    Keys: ``name``, ``sync_interval_minutes``, ``config``, ``secrets`` (a map of
    field to value, None clears), ``project_id``, ``level_rank``, ``private``, and for
    an instance connection ``workspace_id``, its fallback; an explicit None project
    leaves it without a default, so what no rule takes waits to be sorted.
    New settings make the next sync a full one. A new target applies to what is
    imported from then on; it is audited with the audience before and after.
    Either stops a running sync before its next write: what it had not committed
    yet is imported again by the sync that follows, with the new settings.
    """
    connection = await get_connection(
        session, principal, connection_id, manage=True, uses=True, lock=True
    )
    if connection.state is ConnectionState.DISABLED:
        raise _conflict("This connection is being removed")
    connector = _connector(connection.connector_key)
    changed: list[str] = []
    if "name" in changes and changes["name"] != connection.name:
        connection.name = changes["name"]
        changed.append("name")
    if changes.get("sync_interval_minutes") not in (None, connection.sync_interval_minutes):
        connection.sync_interval_minutes = _interval(changes["sync_interval_minutes"])
        changed.append("sync_interval_minutes")
    if "config" in changes:
        config = _validate_config(connector, changes["config"])
        if config != connection.config:
            _reset_sync_cursor(connection, new_url=config.get("url"))
            connection.config = config
            engine.release_lease(connection)
            changed.append("config")
            if connection.state is ConnectionState.ACTIVE:
                await _schedule_now(session, connection, RunTrigger.MANUAL)
    secret_changes: list[str] = []
    if changes.get("secrets"):
        secret_changes = _apply_secrets(connection, connector, changes["secrets"])
        changed.append("secrets")
    if changes.get("workspace_id") not in (None, connection.workspace_id):
        await _move_fallback(session, principal, connection, changes["workspace_id"])
    if {"project_id", "level_rank", "private"} & changes.keys():
        await _retarget(session, principal, connection, changes)
    await session.flush()
    if changed:
        await _emit(session, "update", connection, changed=changed, secrets=secret_changes)
    return connection


async def make_instance(
    session: AsyncSession, principal: Principal, connection_id: uuid.UUID
) -> Connection:
    """Make a shared connection an instance one, for an instance admin in a browser session
    who manages it, that is administers its workspace.

    Nothing it imported moves and nothing is synced again: its workspace becomes its
    fallback and its project and level where what no rule takes goes, as before. Its
    credentials then reach every workspace its rules file into, so from now on only
    instance admins manage it; a rule whose author is not one pauses on the next run.
    A personal connection stays its owner's.
    """
    permissions.ensure_browser_session(principal)
    connection = await get_connection(session, principal, connection_id, manage=True, lock=True)
    if connection.scope is ConnectionScope.INSTANCE:
        raise _conflict("This connection is already an instance connection")
    if connection.scope is ConnectionScope.PERSONAL:
        raise _invalid("A personal connection stays with its owner")
    if connection.state is ConnectionState.DISABLED:
        raise _conflict("This connection is being removed")
    if not await instance_admin(session, principal):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Only instance admins make an instance connection"
        )
    connection.scope = ConnectionScope.INSTANCE
    await session.flush()
    await _emit(
        session,
        "make_instance",
        connection,
        project_id=connection.project_id,
        level_rank=connection.level_rank,
    )
    return connection


async def _move_fallback(
    session: AsyncSession, principal: Principal, connection: Connection, workspace_id: uuid.UUID
) -> None:
    """Make another workspace the fallback of an instance connection, for an instance admin
    who administers it: what no rule takes goes there from now on, without a default
    project unless one is given with it. What already waits stays where it waits."""
    if connection.scope is not ConnectionScope.INSTANCE:
        raise _invalid("Only an instance connection can change its workspace")
    permissions.ensure_browser_session(principal)
    await permissions.require_workspace_access(session, principal, workspace_id, Role.ADMIN)
    previous = connection.workspace_id
    connection.workspace_id = workspace_id
    connection.project_id = connection.level_rank = None
    if engine.release_lease(connection) and connection.state is ConnectionState.ACTIVE:
        await _schedule_now(session, connection, RunTrigger.MANUAL)
    await session.flush()
    await _emit(session, "move_fallback", connection, **{"from": previous, "to": workspace_id})


async def _file_waiting(session: AsyncSession, connection: Connection) -> None:
    """A new default target: what waits for no rule may go there now."""
    await jobs.enqueue(
        session,
        tasks.file_waiting,
        connection_id=connection.id,
        idempotency_key=f"connection-file:{connection.id}",
    )


async def _retarget(
    session: AsyncSession, principal: Principal, connection: Connection, changes: Mapping
) -> None:
    if connection.scope is ConnectionScope.INSTANCE and (
        "project_id" in changes and changes["project_id"] is None
    ):
        # No default project any more: what no rule takes waits to be sorted.
        if connection.project_id is None:
            return
        permissions.ensure_browser_session(principal)
        before = {"project_id": connection.project_id, "level_rank": connection.level_rank}
        connection.project_id = connection.level_rank = None
        if engine.release_lease(connection) and connection.state is ConnectionState.ACTIVE:
            await _schedule_now(session, connection, RunTrigger.MANUAL)
        await session.flush()
        await _emit(session, "retarget", connection, **{"from": before, "to": None})
        return
    project_id = changes.get("project_id") or connection.project_id
    level_rank = changes.get("level_rank")
    if level_rank is None:
        level_rank = connection.level_rank if project_id == connection.project_id else None
    project_id, level_rank = await _target(
        session, principal, connection.workspace_id, project_id, level_rank
    )
    private = changes.get("private")
    if private is None:
        private = connection.audience_id is not None
    if private and connection.scope is ConnectionScope.SHARED:
        raise _invalid("Only a personal connection can keep what it imports private")
    was_private = connection.audience_id is not None
    if (project_id, level_rank, private) == (
        connection.project_id,
        connection.level_rank,
        was_private,
    ):
        return
    if (
        (was_private and not private)
        or connection.level_rank is None
        or level_rank < connection.level_rank
        or project_id != connection.project_id
    ):
        # What it imports from now on may reach other people.
        permissions.ensure_browser_session(principal)
    before = None if connection.project_id is None else await preview_audience(session, connection)
    after = await preview_audience(
        session, connection, project_id=project_id, level_rank=level_rank, private=private
    )
    if private and not was_private:
        audience = await create_audience(session, connection.workspace_id, [connection.owner_id])
        connection.audience_id = audience.id
        # Its rules that file for the project stop at once: what they take waits.
        for rule in await session.scalars(
            select(RoutingRule)
            .where(RoutingRule.connection_id == connection.id, RoutingRule.audience_id.is_(None))
            .order_by(RoutingRule.id)
            .with_for_update()
        ):
            problem = routing.privacy_problem(rule, connection)
            if problem is not None and rule.state is not RouteState.PAUSED:
                await routing.pause_rule(session, connection, rule, problem)
    elif not private:
        connection.audience_id = None
    metadata = {
        "from": {"project_id": connection.project_id, "level_rank": connection.level_rank},
        "to": {"project_id": project_id, "level_rank": level_rank},
        "private": {"from": was_private, "to": private},
        "audience_before": before.total if before else 0,
        "audience_after": after.total,
        "gained": after.total - (before.total if before else 0),
    }
    connection.project_id, connection.level_rank = project_id, level_rank
    if engine.release_lease(connection) and connection.state is ConnectionState.ACTIVE:
        # The sync that was running stops; another goes on with the new target.
        await _schedule_now(session, connection, RunTrigger.MANUAL)
    await session.flush()
    await _emit(session, "retarget", connection, **metadata)
    await _file_waiting(session, connection)


async def move_project_connections(
    session: AsyncSession,
    source_id: uuid.UUID,
    target_id: uuid.UUID,
    user_id: uuid.UUID | None,
    *,
    workspace_id: uuid.UUID | None = None,
    ranks: dict[int, int] | None = None,
) -> None:
    """Move feeds with their existing items, and restart any sync using the old target."""
    stmt = select(Connection).where(Connection.project_id == source_id)
    if user_id is not None:
        stmt = stmt.where(Connection.owner_id.is_(None) | (Connection.owner_id == user_id))
    connections = await session.scalars(
        stmt.order_by(Connection.id)
        # A worker may already hold the connection and be waiting for the workspace.
        .with_for_update(key_share=True, nowait=True)
        .execution_options(populate_existing=True)
    )
    for connection in connections:
        connection.project_id = target_id
        if workspace_id is not None:
            assert ranks is not None
            connection.workspace_id = workspace_id
            connection.level_rank = ranks[connection.level_rank]
        was_running = engine.release_lease(connection)
        if (
            connection.state is ConnectionState.ACTIVE
            and not await engine.pause_if_owner_lost(session, connection)
            and was_running
        ):
            await _schedule_now(session, connection, RunTrigger.MANUAL)
    await session.flush()


# --- Audience preview -------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AudiencePreview:
    """Who reads what a connection imports, computed like every read is: where its own
    target sends it (``rule_id`` None: what no routing rule takes), or where a rule does."""

    workspace_id: uuid.UUID
    rule_id: uuid.UUID | None
    project_id: uuid.UUID
    level_rank: int
    private: bool
    total: int
    by_role: dict[str, int]
    # (clearance rank, level name, count); the rank is None for owners (unlimited).
    by_clearance: list[tuple[int | None, str, int]]
    top_level_rank: int
    top_level_name: str
    # How many of them read the items the source restricts, kept at the top level.
    restricted_total: int
    sentence: str


async def preview_audience(
    session: AsyncSession,
    connection: Connection,
    *,
    project_id: uuid.UUID | None = None,
    level_rank: int | None = None,
    private: bool | None = None,
) -> AudiencePreview:
    """The audience of the connection's own target, or of the target given instead (for a
    retarget): what no routing rule takes. Raises 409 when there is none."""
    project_id = project_id or connection.project_id
    level_rank = connection.level_rank if level_rank is None else level_rank
    if project_id is None or level_rank is None:
        raise _conflict("This connection has no default project: what no rule takes waits")
    private = (connection.audience_id is not None) if private is None else private
    return await audience_of(
        session,
        connection.workspace_id,
        project_id,
        level_rank,
        owner_id=connection.owner_id if private else None,
    )


async def audience_of(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    level_rank: int,
    *,
    owner_id: uuid.UUID | None = None,
    rule_id: uuid.UUID | None = None,
) -> AudiencePreview:
    """Who reads a project at a level, or only ``owner_id`` among them (private)."""
    private = owner_id is not None
    readers = await project_readers(
        session, workspace_id, project_id, level_rank, among={owner_id} if private else None
    )
    return AudiencePreview(
        workspace_id=workspace_id,
        rule_id=rule_id,
        project_id=project_id,
        level_rank=level_rank,
        private=private,
        total=readers.total,
        by_role=readers.by_role,
        by_clearance=readers.by_clearance,
        top_level_rank=readers.top_level_rank,
        top_level_name=readers.top_level_name,
        restricted_total=readers.restricted_total,
        sentence=_audience_sentence(
            private,
            readers.total,
            readers.by_role,
            readers.top_level_name,
            readers.restricted_total,
        ),
    )


def _people(count: int) -> str:
    return f"{count} {'person' if count == 1 else 'people'}"


def _audience_sentence(
    private: bool, total: int, by_role: Mapping[str, int], top_name: str, restricted: int
) -> str:
    if private:
        if total:
            return "Only the owner of this connection will be able to read what it imports."
        return (
            "Nobody will be able to read what this connection imports: its owner cannot "
            "read this project at this level."
        )
    if not total:
        return "Nobody can read this project at this level yet."
    roles = ", ".join(
        f"{count} {role}{'s' if count != 1 else ''}" for role, count in by_role.items()
    )
    return (
        f"{_people(total)} will be able to read what this connection imports ({roles}). "
        f"Items the source marks as restricted are kept at {top_name}: "
        f"{_people(restricted)} can read those."
    )


# --- Guided setup -----------------------------------------------------------


_CHECK_CHANGED = "The connection changed while it was checked; check it again"


@dataclass(frozen=True, slots=True)
class StepOutcome:
    """Result of a setup step: ok, or a problem with a stable code."""

    ok: bool
    message: str
    code: ProblemCode | None = None
    fix: str | None = None
    resources: list[Resource] | None = None
    estimate: Estimate | None = None
    # The code of the sentences (FROM_CONNECTOR when a connector wrote them) and their values.
    message_code: str = FROM_CONNECTOR
    fix_code: str | None = None
    params: Mapping[str, Any] = field(default_factory=dict)
    checked_host_key: str | None = None

    @classmethod
    def failed(cls, problem: Problem) -> "StepOutcome":
        return cls(
            ok=False,
            message=problem.message,
            code=problem.code,
            fix=problem.fix,
            message_code=problem.message_code,
            fix_code=problem.fix_code,
            params=problem.params,
        )


@asynccontextmanager
async def _setup_context(
    connection: Connection, transport: httpx.AsyncBaseTransport | None
) -> AsyncIterator[tuple[Connector, Context]]:
    config = connection.config
    expected_cursor = connection.cursor
    session = async_object_session(connection)

    async def persist_cursor() -> None:
        nonlocal expected_cursor
        assert session is not None
        await session.refresh(connection, ["state", "config", "cursor"], with_for_update=True)
        pin = ctx.cursor["ssh_host_key"]
        current_pin = connection.cursor.get("ssh_host_key")
        expected_pin = expected_cursor.get("ssh_host_key")
        if connection.config != config or current_pin not in (expected_pin, pin):
            await session.commit()
            raise _conflict(_CHECK_CHANGED)
        connection.cursor = {**connection.cursor, "ssh_host_key": pin}
        await session.commit()
        # Account for our write alone when saving the rest of a draft cursor.
        expected_cursor = {**expected_cursor, "ssh_host_key": pin}

    async with engine.connection_context(
        connection, cursor=expected_cursor, persist_cursor=persist_cursor, transport=transport
    ) as (connector, ctx):
        try:
            yield connector, ctx
        finally:
            if connection.state is ConnectionState.DRAFT and ctx.cursor != expected_cursor:
                assert session is not None
                # Setup can overlap activation or a settings edit during the remote call.
                await session.refresh(
                    connection, ["state", "config", "cursor"], with_for_update=True
                )
                if (
                    connection.state is ConnectionState.DRAFT
                    and connection.config == config
                    and connection.cursor == expected_cursor
                ):
                    connection.cursor = dict(ctx.cursor)
                await session.commit()


async def check(
    connection: Connection, *, transport: httpx.AsyncBaseTransport | None = None
) -> StepOutcome:
    """Do the credentials and the settings work? Asks the connector, with few requests."""
    try:
        async with _setup_context(connection, transport) as (connector, ctx):
            result = await connector.check(ctx)
    except HTTPException:
        raise
    except Exception as exc:
        return StepOutcome.failed(problem_of(exc))
    if not result.ok:
        return StepOutcome(
            ok=False,
            message=result.message,
            code=ProblemCode.CHECK_FAILED,
            fix=result.fix,
            fix_code=FROM_CONNECTOR if result.fix else None,
        )
    return StepOutcome(
        ok=True, message=result.message, checked_host_key=ctx.cursor.get("ssh_host_key")
    )


async def discover(
    connection: Connection, *, transport: httpx.AsyncBaseTransport | None = None
) -> StepOutcome:
    """What the credentials can import, for the admin to choose from."""
    try:
        async with _setup_context(connection, transport) as (connector, ctx):
            resources = await connector.discover(ctx)
    except Exception as exc:
        return StepOutcome.failed(problem_of(exc))
    count = len(resources)
    message = (
        f"Found {count} thing{'s' if count != 1 else ''} this connection can import."
        if count
        else "The credentials work but give access to nothing to import."
    )
    return StepOutcome(
        ok=True,
        message=message,
        resources=resources,
        message_code="connection.check.discovered" if count else "connection.check.nothing_found",
        params={"count": count},
    )


async def estimate(
    connection: Connection, *, transport: httpx.AsyncBaseTransport | None = None
) -> StepOutcome:
    """How much a first import brings in and how long it takes, roughly."""
    try:
        async with _setup_context(connection, transport) as (connector, ctx):
            result = await connector.estimate(ctx)
    except Exception as exc:
        return StepOutcome.failed(problem_of(exc))
    if result is None:
        return StepOutcome(
            ok=True,
            message="The size of the first import cannot be estimated in advance.",
            message_code="connection.check.estimate_unknown",
        )
    minutes = max(1, -(-result.items // ITEMS_PER_MINUTE))
    message = (
        f"About {result.items} item{'s' if result.items != 1 else ''}; the first import "
        f"should take about {minutes} minute{'s' if minutes != 1 else ''}."
    )
    if result.note:
        message += f" {result.note}"
    return StepOutcome(
        ok=True,
        message=message,
        estimate=result,
        message_code="connection.check.estimate",
        params={"items": result.items, "minutes": minutes, "note": result.note or None},
    )


async def activate(
    session: AsyncSession,
    principal: Principal,
    connection_id: uuid.UUID,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    schedule: bool = True,
) -> Connection:
    """Check the connection once more and start it: the first sync is a full one.

    Without ``schedule`` no sync is queued or due: the caller runs the one it
    wants inline (the sample data, against a fake service).
    """
    connection = await get_connection(session, principal, connection_id, manage=True, uses=True)
    if connection.state is not ConnectionState.DRAFT:
        raise _conflict("Only a connection being set up can be activated")
    config = connection.config
    outcome = await check(connection, transport=transport)
    if not outcome.ok:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"{outcome.message} {outcome.fix}" if outcome.fix else outcome.message,
        )
    connection = await get_connection(
        session, principal, connection_id, manage=True, uses=True, lock=True
    )
    if connection.state is not ConnectionState.DRAFT:
        raise _conflict("Only a connection being set up can be activated")
    pin = connection.cursor.get("ssh_host_key")
    if connection.config != config or pin != outcome.checked_host_key:
        raise _conflict(_CHECK_CHANGED)
    connection.state = ConnectionState.ACTIVE
    connection.cursor = {"ssh_host_key": pin} if connection.connector_key == "git" and pin else {}
    if schedule:
        await _schedule_now(session, connection, RunTrigger.ACTIVATE)
    else:
        connection.next_sync_at = None
        await session.flush()
    await _emit(session, "activate", connection)
    return connection


# --- Operation --------------------------------------------------------------


async def restart_sync(session: AsyncSession, connection: Connection) -> None:
    """Stop the sync running with what just changed; another goes on with the change."""
    if engine.release_lease(connection) and connection.state is ConnectionState.ACTIVE:
        await _schedule_now(session, connection, RunTrigger.MANUAL)
    await session.flush()


async def _schedule_now(session: AsyncSession, connection: Connection, trigger: RunTrigger) -> None:
    if not engine.has_capability(connection, Capability.PULL):
        connection.next_sync_at = None
        await session.flush()
        return
    connection.next_sync_at = _now()
    await session.flush()
    await jobs.enqueue(
        session,
        tasks.sync,
        connection_id=connection.id,
        trigger=trigger,
        idempotency_key=f"connection-sync:{connection.id}",
    )


def _ssh_endpoint(url: str) -> tuple[str, int] | None:
    if url.lower().startswith(("http://", "https://")):
        return None
    remote = parse_url(url)
    return remote.host, remote.port


def _reset_sync_cursor(connection: Connection, *, new_url: str | None = None) -> None:
    # Keep an established Git connection recognizable even if its pin is only in the cache.
    cursor = {}
    if connection.connector_key == "git" and connection.cursor:
        endpoint = _ssh_endpoint(connection.config["url"])
        pin = connection.cursor.get("ssh_host_key")
        same_endpoint = new_url is None or endpoint == _ssh_endpoint(new_url)
        if same_endpoint and (pin or endpoint is not None):
            cursor = {"ssh_host_key": pin}
    connection.cursor = cursor
    connection.full_sync_started_at = None


async def request_sync(
    session: AsyncSession, principal: Principal, connection_id: uuid.UUID, *, full: bool = False
) -> Connection:
    """Sync now; ``full`` imports everything again and removes what the source no longer has."""
    connection = await get_connection(session, principal, connection_id, manage=True, lock=True)
    if connection.state is not ConnectionState.ACTIVE:
        raise _conflict("Only an active connection can be synced")
    if not engine.has_capability(connection, Capability.PULL):
        raise _conflict("This connection receives changes from its webhook only")
    if _running(connection):
        raise _conflict("An import of this connection is already running")
    if full:
        _reset_sync_cursor(connection)
    await _schedule_now(session, connection, RunTrigger.MANUAL)
    await _emit(session, "request_sync", connection, full=full)
    return connection


async def pause_connection(
    session: AsyncSession, principal: Principal, connection_id: uuid.UUID
) -> Connection:
    connection = await get_connection(session, principal, connection_id, manage=True, lock=True)
    if connection.state not in (ConnectionState.ACTIVE, ConnectionState.ERROR):
        raise _conflict("Only an active connection can be paused")
    await engine.pause(
        session,
        connection,
        Sentence(
            "connection.state.paused_manually",
            "Paused: nothing is imported until someone resumes it.",
        ),
        reason="manual",
    )
    return connection


async def resume_connection(
    session: AsyncSession, principal: Principal, connection_id: uuid.UUID
) -> Connection:
    connection = await get_connection(
        session, principal, connection_id, manage=True, uses=True, lock=True
    )
    if connection.state is not ConnectionState.PAUSED:
        raise _conflict("Only a paused connection can be resumed")
    problem = await engine.owner_problem(session, connection)
    if problem is not None:
        raise _conflict(problem.text)
    connection.state = ConnectionState.ACTIVE
    connection.state_message = connection.state_message_code = None
    await _schedule_now(session, connection, RunTrigger.MANUAL)
    await _emit(session, "resume", connection)
    return connection


async def retry_connection(
    session: AsyncSession, principal: Principal, connection_id: uuid.UUID
) -> Connection:
    """Try again after an error, once its cause is fixed."""
    connection = await get_connection(session, principal, connection_id, manage=True, lock=True)
    if connection.state not in (ConnectionState.ACTIVE, ConnectionState.ERROR):
        raise _conflict("Only an active or failed connection can be retried")
    if _running(connection):
        raise _conflict("An import of this connection is already running")
    connection.state = ConnectionState.ACTIVE
    connection.consecutive_failures = 0
    engine.clear_error(connection)
    await _schedule_now(session, connection, RunTrigger.RETRY)
    await _emit(session, "retry", connection)
    return connection


async def _ensure_can_purge(
    session: AsyncSession, principal: Principal, connection: Connection
) -> None:
    """Its imports may have been moved to projects the caller does not edit: a purge would
    delete what they cannot manage."""
    projects = await session.scalars(
        select(MemoryItem.project_id)
        .where(MemoryItem.connection_id == connection.id)
        .distinct()
        .order_by(MemoryItem.project_id)
    )
    for project_id in projects:
        access = await permissions.get_project_access(session, principal, project_id)
        if access is None or not access.role.at_least(Role.EDITOR):
            raise ApiError(
                status.HTTP_403_FORBIDDEN,
                "connection.purge_needs_access",
                "Some imports of this connection are in projects you cannot edit: keep them",
            )


async def delete_connection(
    session: AsyncSession,
    principal: Principal,
    connection_id: uuid.UUID,
    *,
    items: Literal["keep", "purge"],
) -> None:
    """Remove a connection, keeping what it imported or purging it.

    Kept items stay where they are, with their level and audience. A purge
    runs in the background: the connection is disabled at once and goes away
    with its items when the job is done.
    """
    connection = await get_connection(session, principal, connection_id, manage=True, lock=True)
    if connection.remove_requested_at is not None:
        raise _conflict("This connection is already being removed")
    if _running(connection):
        raise _conflict("An import of this connection is running: pause it first")
    if items == "purge":
        await hold.ensure_not_held(session, connection.workspace_id)
        await _ensure_can_purge(session, principal, connection)
    await _emit(session, "delete", connection, items=items)
    if items == "keep":
        await session.delete(connection)
        await session.flush()
        return
    connection.state = ConnectionState.DISABLED
    connection.state_message = "Being removed with everything it imported."
    connection.state_message_code = "connection.state.being_removed"
    connection.next_sync_at = None
    connection.remove_requested_at = _now()
    await session.flush()
    await jobs.enqueue(
        session,
        tasks.remove,
        connection_id=connection.id,
        idempotency_key=f"connection-remove:{connection.id}",
    )


# --- Actions ----------------------------------------------------------------


async def list_actions(
    session: AsyncSession, principal: Principal, connection_id: uuid.UUID
) -> list[dict[str, Any]]:
    """The write-back actions of a connection, with their input and output schemas."""
    connection = await get_connection(session, principal, connection_id)
    connector = registry.get_connector(connection.connector_key)
    return [action.describe() for action in connector.actions()] if connector else []


async def run_action(
    session: AsyncSession,
    principal: Principal,
    connection_id: uuid.UUID,
    name: str,
    data: Mapping[str, Any],
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Run a write-back action and return its output as JSON.

    The single entry point for the interface, automations and MCP. The caller
    must see the connection (so read at its level; the owner for a personal
    one; an instance admin for an instance connection) and edit its default
    project, when it has one. An action that changes an existing object also
    needs a caller who can read the item imported for it and edit the project
    that item is in, wherever a rule filed it (see :func:`_require_target`);
    that item stays locked until the caller commits,
    and the source has ``ACTION_TIMEOUT_SECONDS`` to finish. Every attempt that
    reaches the connector is audited (``connection.run_action``); a failure
    raises ``ConnectionFailure`` carrying the problem, after the failure event is
    emitted, so the caller commits before letting it through.
    """
    connection = await get_connection(session, principal, connection_id, lock=True)
    if connection.project_id is not None:
        await permissions.require_project_access(
            session, principal, connection.project_id, Role.EDITOR
        )
    if (
        connection.state not in (ConnectionState.ACTIVE, ConnectionState.ERROR)
        or await engine.owner_problem(session, connection) is not None
    ):
        raise _conflict("Actions are available once the connection is active")
    connector = registry.get_connector(connection.connector_key)
    spec = next(
        (spec for spec in (connector.actions() if connector else ()) if spec.name == name), None
    )
    if spec is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, f"This connection has no action named '{name}'"
        )
    try:
        payload = spec.input_model.model_validate(dict(data))
    except ValidationError as exc:
        raise _invalid(describe_validation(exc)) from None
    await _require_target(session, principal, connection, spec.targets(payload))
    try:
        async with asyncio.timeout(ACTION_TIMEOUT_SECONDS):
            async with engine.connection_context(connection, transport=transport) as (
                connector,
                ctx,
            ):
                output = await connector.run_action(ctx, name, payload)
    except Exception as exc:
        problem = _late() if isinstance(exc, TimeoutError) else problem_of(exc)
        await _emit(
            session,
            "run_action",
            connection,
            action=name,
            outcome="failure",
            error_code=problem.code,
        )
        raise ConnectionFailure(problem) from None
    await _emit(session, "run_action", connection, action=name)
    return output.model_dump(mode="json")


def _late() -> Problem:
    return Problem.of(
        ProblemCode.SOURCE_UNAVAILABLE,
        "The source did not answer in time.",
        "Check in the source whether the change was made before trying again.",
        message_code="connection.source_timeout",
        fix_code="connection.fix.check_the_change",
    )


def _target_not_found() -> ApiError:
    return ApiError(
        status.HTTP_404_NOT_FOUND,
        "connection.action_target_not_found",
        "Not found in what this connection imported",
    )


def _matches(target: Target) -> ColumnElement[bool]:
    conditions = []
    if target.external_id is not None:
        conditions.append(MemoryItem.external_id == target.external_id)
    if target.title is not None:
        conditions.append(func.lower(MemoryItem.title) == target.title.lower())
    if target.type is not None:
        conditions.append(MemoryItem.item_type == target.type)
    for key, value in (target.metadata or {}).items():
        if isinstance(value, str):
            conditions.append(func.lower(MemoryItem.meta[key].astext) == value.lower())
        else:
            conditions.append(MemoryItem.meta.contains({key: value}))
    return and_(*conditions)


async def _require_target(
    session: AsyncSession,
    principal: Principal,
    connection: Connection,
    targets: Sequence[Target],
) -> None:
    """The object an action changes must be an item of this connection the caller reads,
    in a project the caller edits: routing may have filed it far from the connection's
    own project, where the caller may only read.

    Not imported and not readable are the same answer, given before the source
    is asked anything, so an action never reveals what the caller cannot see; an item
    the caller reads but may not change is refused as such.
    The matched items are locked (``FOR SHARE``) before they are checked and stay
    locked until the caller's transaction ends: a raise of their level waiting
    for the lock is applied after the action, and one that got there first is
    seen by the check.
    """
    if not targets:
        return
    found = list(
        await session.scalars(
            select(MemoryItem.id)
            .where(
                MemoryItem.connection_id == connection.id,
                or_(*(_matches(target) for target in targets)),
            )
            .order_by(MemoryItem.id)
            .with_for_update(read=True)
        )
    )
    if not found:
        raise _target_not_found()
    for item_id in found:
        try:
            item = await memory_access.get_readable(session, principal, item_id)
        except ItemNotFound:
            raise _target_not_found() from None
        await permissions.require_project_access(session, principal, item.project_id, Role.EDITOR)


# --- Items the source no longer restricts -----------------------------------


async def list_unrestricted(
    session: AsyncSession, principal: Principal, connection_id: uuid.UUID
) -> list[tuple[RestrictedItem, MemoryItem, int | None]]:
    """Items kept at the top level whose source no longer restricts them, each with the
    level accepting it would lower it to (see :func:`accept_unrestricted`), None when it
    would stay where it is.

    Only those the caller can read are listed, wherever its rules filed them: their
    titles are content.
    """
    connection = await get_connection(session, principal, connection_id, manage=True)
    lifted = {
        restriction.item_id: restriction
        for restriction in await session.scalars(
            select(RestrictedItem).where(
                RestrictedItem.connection_id == connection.id,
                RestrictedItem.state == RestrictionState.LIFTED,
            )
        )
    }
    items = await session.scalars(
        memory_access.readable_items(principal).where(
            MemoryItem.connection_id == connection.id, MemoryItem.id.in_(lifted)
        )
    )
    found = list(items)
    routed: dict[uuid.UUID, int] = {
        row.item_id: row.level_rank
        for row in await session.execute(
            select(RoutedItem.item_id, RoutedItem.level_rank).where(
                RoutedItem.item_id.in_([item.id for item in found])
            )
        )
    }
    rows = [
        (lifted[item.id], item, _given_level(connection, routed.get(item.id), item))
        for item in found
    ]
    return sorted(rows, key=lambda row: (row[0].lifted_at, row[0].id), reverse=True)


def _given_level(connection: Connection, routed: int | None, item: MemoryItem) -> int | None:
    """The level an item was given before its source restricted it: the one of the rule
    that filed it, otherwise the connection's; None when it is not below where it is."""
    level_rank = connection.level_rank if routed is None else routed
    return level_rank if level_rank is not None and level_rank < item.level_rank else None


async def _lifted(
    session: AsyncSession, principal: Principal, connection_id: uuid.UUID, item_id: uuid.UUID
) -> tuple[Connection, RestrictedItem]:
    connection = await get_connection(session, principal, connection_id, manage=True)
    restriction = await session.scalar(
        select(RestrictedItem)
        .where(
            RestrictedItem.connection_id == connection.id,
            RestrictedItem.item_id == item_id,
            RestrictedItem.state == RestrictionState.LIFTED,
        )
        .with_for_update()
    )
    if restriction is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Memory item not found")
    return connection, restriction


async def accept_unrestricted(
    session: AsyncSession, principal: Principal, connection_id: uuid.UUID, item_id: uuid.UUID
) -> MemoryItem:
    """Lower the item to the level it was given, through the audited lowering: the one of
    the routing rule that filed it, otherwise the one of the connection."""
    permissions.ensure_browser_session(principal)
    connection, restriction = await _lifted(session, principal, connection_id, item_id)
    item, _ = await memory_access.get_manageable(session, principal, item_id)
    routed = await session.scalar(
        select(RoutedItem.level_rank).where(RoutedItem.item_id == item_id)
    )
    level_rank = _given_level(connection, routed, item)
    if level_rank is not None:
        await memory.lower_level(session, principal, item_id, level_rank)
    await session.delete(restriction)
    await session.flush()
    await _emit(session, "accept_unrestricted", connection, item_id=item_id)
    return item


async def keep_restricted(
    session: AsyncSession, principal: Principal, connection_id: uuid.UUID, item_id: uuid.UUID
) -> None:
    """Keep the item at the top level; the flag goes away until the source restricts it again."""
    connection, restriction = await _lifted(session, principal, connection_id, item_id)
    await memory_access.get_manageable(session, principal, item_id)
    restriction.state = RestrictionState.KEPT
    await session.flush()
    await _emit(session, "keep_restricted", connection, item_id=item_id)


# --- Health -----------------------------------------------------------------


def health_sentence(connection: Connection) -> str:
    """The state of a connection, for an admin who never reads logs."""
    return health(connection).text


def health(connection: Connection) -> Sentence:
    """:func:`health_sentence` with its code and the values it states."""
    match connection.state:
        case ConnectionState.DRAFT:
            return Sentence(
                "connection.health.draft",
                "Setup is not finished: check the connection, then activate it.",
            )
        case ConnectionState.DISABLED | ConnectionState.PAUSED:
            if connection.state_message:
                return Sentence(
                    connection.state_message_code or FROM_CONNECTOR, connection.state_message
                )
            return Sentence("connection.health.paused", "Paused: nothing is imported.")
        case ConnectionState.ERROR:
            fix = f" {connection.error_fix}" if connection.error_fix else ""
            return Sentence(
                "connection.health.stopped",
                f"Stopped: {connection.error_message}{fix}",
                _problem_values(connection),
            )
    if _running(connection):
        return Sentence("connection.health.importing", "Importing now.")
    if connection.consecutive_failures:
        return Sentence(
            "connection.health.last_failed",
            f"The last import failed: {connection.error_message} It is retried automatically.",
            _problem_values(connection),
        )
    if not engine.has_capability(connection, Capability.PULL):
        return Sentence(
            "connection.health.ready", "Ready: changes arrive as the source sends them."
        )
    if connection.last_success_at is None:
        return Sentence("connection.health.waiting", "Waiting for the first import.")
    return Sentence("connection.health.up_to_date", "Up to date.")


def _problem_values(connection: Connection) -> dict[str, Any]:
    """The sentences of the last error by code, as the health sentence states them."""
    return {
        "message": connection.error_message,
        "message_code": connection.error_message_code or FROM_CONNECTOR,
        "fix": connection.error_fix,
        "fix_code": connection.error_fix_code,
        "problem_params": dict(connection.error_params or {}),
    }


async def reads_everything(
    session: AsyncSession, principal: Principal, connection: Connection
) -> bool:
    """Whether the caller reads whatever the connection may import, wherever it goes: the
    items its source restricts included (kept at the top level of the workspace), what its
    rules file into other projects and workspaces, what waits there for a destination, and
    everything it has imported, wherever it went then.

    Only they see totals and source ids in its history: those count and name items
    others may not know exist. When that cannot be established, the details are withheld.
    The audience is checked when the connection is loaded; what it imported for another
    target is read through the caller's access and credential like any item.
    """
    audiences = await _audiences(session, principal)
    if connection.project_id is not None and not await _reads(
        session,
        principal,
        connection.project_id,
        await engine.top_level_rank(session, connection.workspace_id),
    ):
        return False
    for project_id, level_rank, audience_id, workspace_id in await session.execute(
        select(
            RoutingRule.project_id,
            RoutingRule.level_rank,
            RoutingRule.audience_id,
            RoutingRule.workspace_id,
        ).where(RoutingRule.connection_id == connection.id)
    ):
        if audience_id is not None and audience_id not in audiences:
            return False
        if workspace_id == connection.workspace_id:
            # What the source restricts stays in this workspace, at its top level.
            level_rank = await engine.top_level_rank(session, workspace_id)
        if project_id is not None and not await _reads(session, principal, project_id, level_rank):
            return False
    for workspace_id in await session.scalars(
        select(UnroutedItem.workspace_id)
        .where(UnroutedItem.connection_id == connection.id)
        .distinct()
    ):
        # What waits has no level yet: those who could file it anywhere there read it.
        access = await permissions.get_workspace_access(session, principal, workspace_id)
        if (
            access is None
            or not access.role.at_least(Role.ADMIN)
            or access.clearance_rank < await engine.top_level_rank(session, workspace_id)
        ):
            return False
    scope = permissions.access_scope_cte(principal)
    out_of_reach = await session.scalar(
        select(MemoryItem.id)
        .outerjoin(scope, memory_access.reachable(principal, scope))
        .where(MemoryItem.connection_id == connection.id, scope.c.project_id.is_(None))
        .limit(1)
    )
    return out_of_reach is None


class Reach:
    """Whether the caller reads where a run or a delivery reached, as recorded with it.

    The connection's rules and items today say nothing of where an old run filed or held
    what it counted: a rule removed since, items forgotten since. So the totals of a run
    or a delivery are shown only to a caller who also reads every place recorded with it,
    and to nobody when none is recorded.
    """

    def __init__(self, session: AsyncSession, principal: Principal, connection: Connection):
        self.session = session
        self.principal = principal
        self.connection = connection
        self._audiences: set[uuid.UUID] | None = None
        self._seen: dict[tuple[Any, ...], bool] = {}

    async def covers(self, reach: list[dict[str, Any]] | None) -> bool:
        if reach is None:
            return False
        for place in reach:
            key = tuple(sorted((name, str(value)) for name, value in place.items()))
            if key not in self._seen:
                self._seen[key] = await self._reads(place)
            if not self._seen[key]:
                return False
        return True

    async def _reads(self, place: Mapping[str, Any]) -> bool:
        try:
            if "workspace_id" in place:
                return await self._reads_held(uuid.UUID(place["workspace_id"]), place["private"])
            audience_id = place.get("audience_id")
            if audience_id is not None:
                if self._audiences is None:
                    self._audiences = await _audiences(self.session, self.principal)
                if uuid.UUID(audience_id) not in self._audiences:
                    return False
            return await _reads(
                self.session, self.principal, uuid.UUID(place["project_id"]), place["level_rank"]
            )
        except (KeyError, TypeError, ValueError):
            return False

    async def _reads_held(self, workspace_id: uuid.UUID, private: bool) -> bool:
        """What waits is read by the admins of its workspace cleared for all of it there,
        the owner alone for what is private."""
        if private and self.connection.owner_id != self.principal.user_id:
            return False
        access = await permissions.get_workspace_access(self.session, self.principal, workspace_id)
        return (
            access is not None
            and access.role.at_least(Role.ADMIN)
            and access.clearance_rank >= await engine.top_level_rank(self.session, workspace_id)
        )


async def _reads(
    session: AsyncSession, principal: Principal, project_id: uuid.UUID, level_rank: int
) -> bool:
    access = await permissions.get_project_access(session, principal, project_id)
    return access is not None and access.clearance_rank >= level_rank


async def item_counts(
    session: AsyncSession, principal: Principal, connection_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, int]:
    """Items each connection imported that the caller can read (the trash excluded)."""
    if not connection_ids:
        return {}
    readable = (
        memory_access.readable_items(principal)
        .where(MemoryItem.connection_id.in_(connection_ids))
        .subquery()
    )
    rows = await session.execute(
        select(readable.c.connection_id, func.count()).group_by(readable.c.connection_id)
    )
    return dict(rows.all())


@dataclass(frozen=True, slots=True)
class WorkspaceOverview:
    shared: dict[str, int]
    personal: dict[str, int]
    attention: list[Connection]
    failed_runs_24h: int


async def workspace_overview(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID
) -> WorkspaceOverview:
    """For admins: shared connections by state and those that need attention.

    Only connections within the caller's projects and clearance count. Personal
    connections are only counted: they belong to their owners.
    """
    await permissions.require_workspace_access(session, principal, workspace_id, Role.ADMIN)
    projects = await _project_access(session, principal, workspace_id)
    audiences = await _audiences(session, principal)
    connections = [
        connection
        for connection in await session.scalars(
            select(Connection)
            .where(Connection.workspace_id == workspace_id)
            .order_by(Connection.created_at, Connection.id)
        )
        if connection.project_id in projects
        and projects[connection.project_id].clearance_rank >= connection.level_rank
    ]
    shared = [
        c
        for c in connections
        if c.scope is ConnectionScope.SHARED
        and _can_see(c, principal, projects[c.project_id], audiences)
    ]
    failed = await session.scalar(
        select(func.count())
        .select_from(ConnectionRun)
        .where(
            ConnectionRun.connection_id.in_([c.id for c in shared]),
            ConnectionRun.status == RunStatus.FAILED,
            ConnectionRun.created_at > _now() - timedelta(hours=24),
        )
    )
    return WorkspaceOverview(
        shared=dict(Counter(str(c.state) for c in shared)),
        personal=dict(
            Counter(str(c.state) for c in connections if c.scope is ConnectionScope.PERSONAL)
        ),
        attention=[
            c
            for c in shared
            if c.state is ConnectionState.ERROR
            or (c.state is ConnectionState.ACTIVE and c.consecutive_failures)
        ],
        failed_runs_24h=failed,
    )


# --- Trust rules ------------------------------------------------------------


async def _pause_for_owner(session: AsyncSession, event: events.Event) -> None:
    """A deactivated, removed or suspended owner pauses their personal connections."""
    if event.target_id is None:
        return
    if event.action == "member.change_status" and event.metadata.get("to") != "suspended":
        return
    stmt = select(Connection).where(
        Connection.owner_id == uuid.UUID(event.target_id),
        Connection.state.in_((ConnectionState.ACTIVE, ConnectionState.ERROR)),
    )
    if event.action != "user.deactivate":
        stmt = stmt.where(Connection.workspace_id == event.workspace_id)
    for connection in await session.scalars(stmt.with_for_update()):
        await engine.pause(
            session,
            connection,
            Sentence(
                "connection.state.owner_lost_access",
                "Paused because its owner no longer has access.",
            ),
            reason=event.action,
        )


events.subscribe(
    _pause_for_owner,
    actions=("user.deactivate", "member.remove", "member.change_status", "member.end_stay"),
)


async def _check_owners(session: AsyncSession, event: events.Event) -> None:
    """A change of what a person reaches: removal, suspension, deactivation, a change of
    role, clearance, project access or instance admin role. Owners who can no longer feed
    their personal connections see them paused, once the change is committed.

    In the transaction of the change, every connection whose writers rely on the grants
    concerned is locked, and its running sync loses its lease: the connections of an
    owner concerned, and those filing through rules whose authors it concerns, on either
    side. A webhook delivery or a filing of what waits holds a share lock on its
    connection while it writes, so the change waits for what was decided with the old
    grants to commit, and the next writer checks them again after it; a sync stops before
    its next write and commits nothing more. A workspace that starts requiring two-step
    verification concerns every person in it.
    """
    if event.action == "workspace.change_settings":
        changes = event.metadata.get("changes", {})
        if not (
            changes.get("require_two_step", {}).get("to")
            or permissions.Action.PERSONAL_SOURCES in changed_actions(changes)
        ):
            return
        user_id = project_id = None
    elif event.action == "member.change_access":
        # Of many people at once: every connection of the workspace is looked at.
        user_id = project_id = None
    elif event.target_type == "user":
        user_id, project_id = event.target_id, None
    else:
        user_id, project_id = event.metadata.get("user_id"), event.target_id
    if user_id is None and event.workspace_id is None:
        return
    owned = select(Connection.id).where(Connection.owner_id.is_not(None))
    concerned = select(RoutingRule.connection_id)
    if event.workspace_id is not None:
        in_workspace = select(Connection.id).where(Connection.workspace_id == event.workspace_id)
        owned = owned.where(Connection.workspace_id == event.workspace_id)
        concerned = concerned.where(
            or_(
                RoutingRule.workspace_id == event.workspace_id,
                RoutingRule.connection_id.in_(in_workspace),
            )
        )
    if user_id is not None:
        owned = owned.where(Connection.owner_id == uuid.UUID(str(user_id)))
        concerned = concerned.where(RoutingRule.created_by_id == uuid.UUID(str(user_id)))
    if project_id is not None:
        project = uuid.UUID(str(project_id))
        owned = owned.where(Connection.project_id == project)
        concerned = concerned.where(
            or_(
                RoutingRule.project_id == project,
                RoutingRule.connection_id.in_(
                    select(Connection.id).where(Connection.project_id == project)
                ),
            )
        )
    locked = list(
        await session.scalars(
            select(Connection.id)
            .where(or_(Connection.id.in_(owned), Connection.id.in_(concerned)))
            .order_by(Connection.id)
            .with_for_update(key_share=True)
        )
    )
    if locked:
        await session.execute(
            update(Connection)
            .where(Connection.id.in_(locked), Connection.lease_token.is_not(None))
            .values(lease_token=None, lease_until=None)
            .execution_options(synchronize_session=False)
        )
    # Here and not in the job: they stay so also if the workspace lets them again before it.
    for connection in await session.scalars(
        select(Connection)
        .where(Connection.id.in_(event.payload.get("stopped", {}).get("source", ())))
        .order_by(Connection.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ):
        await engine.pause(session, connection, engine.OWNER_NOT_ALLOWED, reason="owner_access")
    if event.workspace_id is None:
        return  # A deactivated account pauses its connections (see _pause_for_owner).
    await jobs.enqueue(
        session,
        tasks.check_owners,
        workspace_id=event.workspace_id,
        user_id=user_id,
        project_id=project_id,
        idempotency_key=f"connection-owners:{event.workspace_id}:{user_id}:{project_id}",
    )


events.subscribe(
    _check_owners,
    actions=(
        "member.change_access",
        "member.change_role",
        "member.change_projects",
        "member.change_clearance",
        "member.change_status",
        "member.remove",
        "project_member.change_role",
        "project_member.remove",
        "project.change_visibility",
        "workspace.change_settings",
        "user.deactivate",
        "user.revoke_instance_admin",
    ),
)
