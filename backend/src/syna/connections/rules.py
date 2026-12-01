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
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, jobs, permissions
from syna.audiences.service import create_audience
from syna.auth.principal import Principal
from syna.connections import service, tasks
from syna.connections.models import (
    Connection,
    ConnectionScope,
    ConnectionState,
    RouteState,
    RoutingRule,
)
from syna.connections.routing import RouteConditions, audit
from syna.permissions import Role
from syna.workspaces.models import Project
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
        idempotency_key=f"connection-file:{connection.id}:False",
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
) -> None:
    """Point the rule at a project the caller administers, at a level they read."""
    access = await permissions.require_project_access(session, principal, project_id, Role.ADMIN)
    workspace_id = access.workspace_id
    # Never below the connection's own level, when it has one.
    floor = connection.level_rank
    if level_rank is None:
        level_rank = await session.scalar(
            select(Project.default_level_rank).where(Project.id == project_id)
        )
        assert level_rank is not None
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


async def list_workspace_rules(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID
) -> list[RoutingRule]:
    """For owners and admins: the rules of any connection that file into their workspace."""
    await permissions.require_workspace_access(session, principal, workspace_id, Role.ADMIN)
    return list(
        await session.scalars(
            select(RoutingRule)
            .where(RoutingRule.workspace_id == workspace_id)
            .order_by(RoutingRule.created_at, RoutingRule.id)
        )
    )


async def create_rule(
    session: AsyncSession,
    principal: Principal,
    connection_id: uuid.UUID,
    *,
    conditions: RouteConditions,
    project_id: uuid.UUID,
    level_rank: int | None = None,
    private: bool | None = None,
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
    await _target(session, principal, connection, rule, project_id, level_rank, private)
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


async def update_rule(
    session: AsyncSession,
    principal: Principal,
    connection_id: uuid.UUID,
    rule_id: uuid.UUID,
    changes: Mapping[str, Any],
) -> RoutingRule:
    """Change the conditions or the target of a rule.

    Keys: ``conditions``, ``project_id``, ``level_rank``, ``private``. The caller becomes
    its author and the target is checked again, so a paused rule can come back.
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
    if private is None and project_id == rule.project_id:
        # A connection made private since keeps its rules private when they are saved again.
        private = rule.audience_id is not None or connection.audience_id is not None
    before = {"project_id": rule.project_id, "level_rank": rule.level_rank}
    await _target(session, principal, connection, rule, project_id, level_rank, private)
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
    session: AsyncSession, principal: Principal, connection_id: uuid.UUID, rule_id: uuid.UUID
) -> None:
    """Remove a rule: for who manages the connection, and for the owners and admins of the
    workspace it files into. What it filed stays where it is."""
    permissions.ensure_browser_session(principal)
    found = await _target_admin_rule(session, principal, connection_id, rule_id)
    connection, rule = found or await _own_rule(session, principal, connection_id, rule_id)
    await audit(session, connection, rule, "delete")
    await session.delete(rule)
    await session.flush()
    await _changed(session, connection)


async def accept_rule(
    session: AsyncSession, principal: Principal, connection_id: uuid.UUID, rule_id: uuid.UUID
) -> RoutingRule:
    """For an owner or admin of the workspace a pending rule files into: let it file."""
    permissions.ensure_browser_session(principal)
    found = await _target_admin_rule(session, principal, connection_id, rule_id)
    if found is None:
        raise _not_found()
    connection, rule = found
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
