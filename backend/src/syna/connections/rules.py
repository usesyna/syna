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

from syna import events, permissions
from syna.audiences.service import create_audience
from syna.auth.principal import Principal
from syna.connections import service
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
    """A connection whose rules the caller manages, locked against concurrent changes."""
    connection = await session.get(Connection, connection_id)
    if connection is not None and connection.scope is ConnectionScope.INSTANCE:
        if not await permissions.is_instance_admin(session, principal):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Connection not found")
        connection = await session.get(
            Connection, connection_id, with_for_update={"key_share": True}, populate_existing=True
        )
        if connection is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Connection not found")
        return connection
    return await service.get_connection(session, principal, connection_id, manage=True, lock=True)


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
    return rule


async def _own_rule(
    session: AsyncSession, principal: Principal, connection_id: uuid.UUID, rule_id: uuid.UUID
) -> tuple[Connection, RoutingRule]:
    connection = await _managed(session, principal, connection_id)
    rule = await session.get(RoutingRule, rule_id, with_for_update=True, populate_existing=True)
    if rule is None or rule.connection_id != connection.id:
        raise _not_found()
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
        private = rule.audience_id is not None
    before = {"project_id": rule.project_id, "level_rank": rule.level_rank}
    await _target(session, principal, connection, rule, project_id, level_rank, private)
    await session.flush()
    await audit(session, connection, rule, "update", previous=before, state=rule.state)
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
            select(RoutingRule).where(RoutingRule.connection_id == connection.id).with_for_update()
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
    return [rules[rule_id] for rule_id in rule_ids]


async def delete_rule(
    session: AsyncSession, principal: Principal, connection_id: uuid.UUID, rule_id: uuid.UUID
) -> None:
    """Remove a rule: for who manages the connection, and for the owners and admins of the
    workspace it files into. What it filed stays where it is."""
    permissions.ensure_browser_session(principal)
    rule = await session.get(RoutingRule, rule_id, with_for_update=True, populate_existing=True)
    if rule is None or rule.connection_id != connection_id:
        raise _not_found()
    if await _is_admin(session, principal, rule.workspace_id):
        connection = await session.get(Connection, connection_id)
        assert connection is not None
    else:
        connection, rule = await _own_rule(session, principal, connection_id, rule_id)
    await audit(session, connection, rule, "delete")
    await session.delete(rule)
    await session.flush()


async def accept_rule(
    session: AsyncSession, principal: Principal, connection_id: uuid.UUID, rule_id: uuid.UUID
) -> RoutingRule:
    """For an owner or admin of the workspace a pending rule files into: let it file."""
    permissions.ensure_browser_session(principal)
    rule = await session.get(RoutingRule, rule_id, with_for_update=True, populate_existing=True)
    if rule is None or rule.connection_id != connection_id:
        raise _not_found()
    if not await _is_admin(session, principal, rule.workspace_id):
        raise _not_found()
    if rule.state is not RouteState.PENDING or rule.project_id is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "This rule is not waiting to be accepted")
    access = await permissions.require_project_access(session, principal, rule.project_id)
    permissions.ensure_can_assign_level(access, rule.level_rank)
    connection = await session.get(Connection, connection_id)
    assert connection is not None
    _ensure_open(connection)
    rule.state = RouteState.ACTIVE
    rule.accepted_by_id = principal.user_id
    rule.accepted_at = datetime.now(UTC)
    await session.flush()
    await audit(session, connection, rule, "accept")
    return rule
