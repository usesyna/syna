"""Connections over REST: catalog, guided setup, operation, history, actions and webhooks."""

import base64
import logging
import uuid
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from syna_connector_sdk import Capability, ConnectorError, WebhookRequest

from syna import errors, jobs, openapi, permissions
from syna import status as status_page
from syna.auth.principal import Principal, PrincipalDep, SessionPrincipalDep
from syna.connections import engine, registry, rules, service, suggestions, tasks
from syna.connections.errors import ConnectionFailure, problem_of
from syna.connections.models import (
    Connection,
    ConnectionRun,
    ConnectionScope,
    ConnectionState,
    DeliveryStatus,
    RunStatus,
    WebhookDelivery,
)
from syna.connections.schemas import (
    ActionRunOut,
    ActionRunRequest,
    ConnectionAudienceOut,
    ConnectionCreate,
    ConnectionOut,
    ConnectionRunOut,
    ConnectionRunPage,
    ConnectionsOverviewOut,
    ConnectionSyncRequest,
    ConnectionUpdate,
    ConnectorActionSpec,
    ConnectorOut,
    DiscoveredResource,
    DiscoveryOut,
    EstimateOut,
    FiledItemOut,
    InboxRoutingCountsOut,
    InboxRoutingOut,
    InboxRoutingRuleOut,
    InstanceConnectionCreate,
    PendingRuleCountOut,
    ReroutePlanOut,
    RoutedItemOut,
    RoutingCursor,
    RoutingPreviewOut,
    RoutingPreviewRequest,
    RoutingRuleCreate,
    RoutingRuleOrder,
    RoutingRuleOut,
    RoutingRuleUpdate,
    RuleSuggestionOut,
    SetupStepOut,
    UnrestrictedItemOut,
    UnroutedItemFile,
    UnroutedItemOut,
    WaitingCountOut,
    WebhookAck,
    WebhookDeliveryOut,
)
from syna.db import SessionDep
from syna.errors import ApiError
from syna.memory import moves
from syna.memory.schemas import ItemsMoved, MoveDestination

router = APIRouter(tags=["connections"])
logger = logging.getLogger("syna.connections")

#: Largest webhook body read, whatever the connector; a connector may accept less.
MAX_WEBHOOK_BYTES = 16 * 1024 * 1024
MAX_DELIVERIES = 50


async def _out(
    session: AsyncSession, principal: Principal, connections: list[Connection]
) -> list[ConnectionOut]:
    counts = await service.item_counts(
        session, principal, [connection.id for connection in connections]
    )
    return [
        ConnectionOut.of(connection, counts.get(connection.id, 0)) for connection in connections
    ]


async def _one(
    session: AsyncSession, principal: Principal, connection: Connection
) -> ConnectionOut:
    return (await _out(session, principal, [connection]))[0]


# --- Catalog ----------------------------------------------------------------


@router.get("/connectors")
async def list_connectors(_: PrincipalDep) -> list[ConnectorOut]:
    """Connectors installed on this instance, with the forms of their settings."""
    return [
        ConnectorOut.model_validate(registry.describe(connector))
        for _, connector in sorted(registry.get_registry().connectors.items())
    ]


# --- Connections ------------------------------------------------------------


@router.get("/workspaces/{workspace_id}/connections")
async def list_connections(
    workspace_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> list[ConnectionOut]:
    """Shared connections for admins and for the editors of their project; the caller's own
    personal connections."""
    await permissions.require_workspace_access(session, principal, workspace_id)
    return await _out(
        session,
        principal,
        await service.list_connections(session, principal, workspace_id=workspace_id),
    )


@router.post("/workspaces/{workspace_id}/connections", status_code=status.HTTP_201_CREATED)
async def create_connection(
    workspace_id: uuid.UUID, payload: ConnectionCreate, principal: PrincipalDep, session: SessionDep
) -> ConnectionOut:
    """Start the guided setup: the connection is created as a draft."""
    connection = await service.create_connection(
        session,
        principal,
        workspace_id,
        connector_key=payload.connector,
        name=payload.name,
        scope=payload.scope,
        project_id=payload.project_id,
        level_rank=payload.level_rank,
        private=payload.private,
        sync_interval_minutes=payload.sync_interval_minutes,
        config=payload.config,
        secrets=payload.secrets,
    )
    await session.commit()
    return await _one(session, principal, connection)


@router.get("/instance/connections")
async def list_instance_connections(
    principal: PrincipalDep, session: SessionDep
) -> list[ConnectionOut]:
    """For instance admins, in a browser session: the connections they manage for the whole
    instance, whose routing rules file into any workspace."""
    return await _out(
        session, principal, await service.list_instance_connections(session, principal)
    )


@router.post("/instance/connections", status_code=status.HTTP_201_CREATED)
async def create_instance_connection(
    payload: InstanceConnectionCreate, principal: PrincipalDep, session: SessionDep
) -> ConnectionOut:
    """For instance admins, in a browser session: start the guided setup of an instance
    connection, as a draft, with a fallback workspace they administer."""
    connection = await service.create_connection(
        session,
        principal,
        payload.workspace_id,
        connector_key=payload.connector,
        name=payload.name,
        scope=ConnectionScope.INSTANCE,
        project_id=payload.project_id,
        level_rank=payload.level_rank,
        sync_interval_minutes=payload.sync_interval_minutes,
        config=payload.config,
        secrets=payload.secrets,
    )
    await session.commit()
    return await _one(session, principal, connection)


@router.get("/workspaces/{workspace_id}/connections/overview")
async def get_connections_overview(
    workspace_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> ConnectionsOverviewOut:
    """For workspace admins: connections by state and the shared ones needing attention."""
    overview = await service.workspace_overview(session, principal, workspace_id)
    return ConnectionsOverviewOut(
        shared=overview.shared,
        personal=overview.personal,
        attention=await _out(session, principal, overview.attention),
        failed_runs_24h=overview.failed_runs_24h,
    )


@router.get("/connections/{connection_id}")
async def get_connection(
    connection_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> ConnectionOut:
    return await _one(
        session, principal, await service.get_connection(session, principal, connection_id)
    )


@router.patch("/connections/{connection_id}")
async def update_connection(
    connection_id: uuid.UUID,
    payload: ConnectionUpdate,
    principal: PrincipalDep,
    session: SessionDep,
) -> ConnectionOut:
    """Change the settings, the secrets or the target of a connection.

    A new target applies to what is imported from now on; preview its audience
    first with the audience endpoint.
    """
    connection = await service.update_connection(
        session, principal, connection_id, payload.model_dump(exclude_unset=True)
    )
    await session.commit()
    return await _one(session, principal, connection)


@router.post(
    "/connections/{connection_id}/make-instance",
    openapi_extra=openapi.SESSION_ONLY,
    responses=errors.responses(403, 404, 409, 422),
)
async def make_instance_connection(
    connection_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> ConnectionOut:
    """For an instance admin who administers its workspace: make a shared connection an
    instance one. Its rules and what it imported stay; what no rule takes keeps going to
    its project. From then on only instance admins manage it. Existing connections change
    only when asked."""
    connection = await service.make_instance(session, principal, connection_id)
    await session.commit()
    return await _one(session, principal, connection)


@router.delete("/connections/{connection_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_connection(
    connection_id: uuid.UUID,
    items: Annotated[
        Literal["keep", "purge"],
        Query(description="Keep what the connection imported, or remove it for good."),
    ],
    principal: PrincipalDep,
    session: SessionDep,
) -> None:
    await service.delete_connection(session, principal, connection_id, items=items)
    await session.commit()


# --- Guided setup -----------------------------------------------------------


async def _manageable(
    session: AsyncSession, principal: PrincipalDep, connection_id: uuid.UUID
) -> Connection:
    connection = await service.get_connection(session, principal, connection_id, manage=True)
    # Network calls follow: no transaction stays open meanwhile.
    await session.commit()
    return connection


@router.post("/connections/{connection_id}/memory/items/move", openapi_extra=openapi.SESSION_ONLY)
async def move_connection_imports(
    connection_id: uuid.UUID, payload: MoveDestination, principal: PrincipalDep, session: SessionDep
) -> ItemsMoved:
    """Move readable imports from every source project, including earlier connection targets."""
    await service.get_connection(session, principal, connection_id, manage=True, lock=True)
    moved = await moves.move_connection_items(
        session, principal, connection_id, payload.target_project_id
    )
    await session.commit()
    return ItemsMoved(moved=moved)


@router.post("/connections/{connection_id}/check")
async def check_connection(
    connection_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> SetupStepOut:
    """Do the credentials and the settings work?"""
    connection = await _manageable(session, principal, connection_id)
    return SetupStepOut.of(await service.check(connection))


@router.post("/connections/{connection_id}/discover")
async def discover_connection(
    connection_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> DiscoveryOut:
    """What the credentials can import. Save the chosen ids in the field named by `field`."""
    connection = await _manageable(session, principal, connection_id)
    outcome = await service.discover(connection)
    connector = registry.get_connector(connection.connector_key)
    field = connector.manifest.discovery_field if connector else None
    chosen = service.chosen_resources(connector, connection.config)
    return DiscoveryOut.of(
        outcome,
        field=field,
        resources=[
            DiscoveredResource(**resource.model_dump(), selected=resource.id in chosen)
            for resource in outcome.resources or []
        ],
    )


@router.post("/connections/{connection_id}/estimate")
async def estimate_connection(
    connection_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> EstimateOut:
    """How much the first import brings in, and roughly how long it takes."""
    connection = await _manageable(session, principal, connection_id)
    outcome = await service.estimate(connection)
    items = outcome.estimate.items if outcome.estimate else None
    return EstimateOut.of(
        outcome,
        items=items,
        minutes=max(1, -(-items // service.ITEMS_PER_MINUTE)) if items is not None else None,
        note=outcome.estimate.note if outcome.estimate else None,
    )


@router.get("/connections/{connection_id}/audience")
async def preview_connection_audience(
    connection_id: uuid.UUID,
    principal: PrincipalDep,
    session: SessionDep,
    project_id: uuid.UUID | None = None,
    level_rank: int | None = None,
    private: bool | None = None,
) -> ConnectionAudienceOut:
    """Who will be able to read what the connection imports.

    Pass `project_id`, `level_rank` or `private` to preview a new target before
    saving it.
    """
    connection = await service.get_connection(session, principal, connection_id, manage=True)
    if project_id is not None or level_rank is not None:
        await service.check_target(session, principal, connection, project_id, level_rank)
    preview = await service.preview_audience(
        session, connection, project_id=project_id, level_rank=level_rank, private=private
    )
    return ConnectionAudienceOut.of(preview)


@router.post("/connections/{connection_id}/activate")
async def activate_connection(
    connection_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> ConnectionOut:
    """Check once more and start: the first import begins right away."""
    connection = await service.activate(session, principal, connection_id)
    await session.commit()
    return await _one(session, principal, connection)


# --- Operation --------------------------------------------------------------


@router.post("/connections/{connection_id}/sync")
async def sync_connection(
    connection_id: uuid.UUID,
    payload: ConnectionSyncRequest,
    principal: PrincipalDep,
    session: SessionDep,
) -> ConnectionOut:
    """Sync now, or import everything again with `full`."""
    connection = await service.request_sync(session, principal, connection_id, full=payload.full)
    await session.commit()
    return await _one(session, principal, connection)


@router.post("/connections/{connection_id}/pause")
async def pause_connection(
    connection_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> ConnectionOut:
    connection = await service.pause_connection(session, principal, connection_id)
    await session.commit()
    return await _one(session, principal, connection)


@router.post("/connections/{connection_id}/resume")
async def resume_connection(
    connection_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> ConnectionOut:
    connection = await service.resume_connection(session, principal, connection_id)
    await session.commit()
    return await _one(session, principal, connection)


@router.post("/connections/{connection_id}/retry")
async def retry_connection(
    connection_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> ConnectionOut:
    """Try again after an error, once its cause is fixed."""
    connection = await service.retry_connection(session, principal, connection_id)
    await session.commit()
    return await _one(session, principal, connection)


def _encode_cursor(started_at: datetime, run_id: uuid.UUID) -> str:
    return base64.urlsafe_b64encode(f"{started_at.isoformat()}|{run_id}".encode()).decode()


def _decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        started_at, run_id = base64.urlsafe_b64decode(cursor.encode()).decode().split("|")
        return datetime.fromisoformat(started_at), uuid.UUID(run_id)
    except ValueError:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Invalid cursor") from None


@router.get("/connections/{connection_id}/runs")
async def list_connection_runs(
    connection_id: uuid.UUID,
    principal: PrincipalDep,
    session: SessionDep,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> ConnectionRunPage:
    """Sync runs, most recent first.

    Totals, item errors and summaries that count items are given only to callers who can
    read everything the connection may import and every place the run reached; others
    get when each run happened and its outcome.
    """
    connection = await service.get_connection(session, principal, connection_id, manage=True)
    full = await service.reads_everything(session, principal, connection)
    reach = service.Reach(session, principal, connection)
    stmt = select(ConnectionRun).where(ConnectionRun.connection_id == connection.id)
    if cursor is not None:
        stmt = stmt.where(
            tuple_(ConnectionRun.created_at, ConnectionRun.id) < tuple_(*_decode_cursor(cursor))
        )
    runs = list(
        await session.scalars(
            stmt.order_by(ConnectionRun.created_at.desc(), ConnectionRun.id.desc()).limit(limit + 1)
        )
    )
    page = runs[:limit]
    return ConnectionRunPage(
        items=[
            ConnectionRunOut.of(run, full=full and await reach.covers(run.reach)) for run in page
        ],
        next_cursor=_encode_cursor(page[-1].created_at, page[-1].id) if len(runs) > limit else None,
    )


@router.get("/connections/{connection_id}/deliveries")
async def list_webhook_deliveries(
    connection_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> list[WebhookDeliveryOut]:
    """The most recent webhook requests received, with their status only.

    How many items each carried, and what applying it did, only for callers who can read
    everything the connection may import.
    """
    connection = await service.get_connection(session, principal, connection_id, manage=True)
    full = await service.reads_everything(session, principal, connection)
    reach = service.Reach(session, principal, connection)
    deliveries = await session.scalars(
        select(WebhookDelivery)
        .where(WebhookDelivery.connection_id == connection.id)
        .order_by(WebhookDelivery.created_at.desc(), WebhookDelivery.id.desc())
        .limit(MAX_DELIVERIES)
    )
    return [
        WebhookDeliveryOut.of(delivery, full=full and await reach.covers(delivery.reach))
        for delivery in deliveries
    ]


# --- Actions ----------------------------------------------------------------


@router.get("/connections/{connection_id}/actions")
async def list_connection_actions(
    connection_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> list[ConnectorActionSpec]:
    """Write-back actions, with the schemas of their input and output."""
    return [
        ConnectorActionSpec.model_validate(action)
        for action in await service.list_actions(session, principal, connection_id)
    ]


@router.post("/connections/{connection_id}/actions/{action}")
async def run_connection_action(
    connection_id: uuid.UUID,
    action: str,
    payload: ActionRunRequest,
    principal: PrincipalDep,
    session: SessionDep,
) -> ActionRunOut:
    """Run an action in the source (editors of the target project; the owner if personal)."""
    try:
        output = await service.run_action(session, principal, connection_id, action, payload.input)
    except ConnectionFailure:
        await session.commit()  # The failed attempt is audited too.
        raise
    await session.commit()
    return ActionRunOut(action=action, output=output)


# --- Items the source no longer restricts -----------------------------------


@router.get("/connections/{connection_id}/unrestricted")
async def list_unrestricted_items(
    connection_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> list[UnrestrictedItemOut]:
    """Items kept at the top level although the source no longer restricts them.

    Only the items the caller can read are listed. Results depend on your access.
    """
    rows = await service.list_unrestricted(session, principal, connection_id)
    return [UnrestrictedItemOut.of(*row) for row in rows]


@router.post(
    "/connections/{connection_id}/unrestricted/{item_id}/accept",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def accept_unrestricted_item(
    connection_id: uuid.UUID, item_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> None:
    """Lower the item to the level of the connection. Audited as a level lowering."""
    await service.accept_unrestricted(session, principal, connection_id, item_id)
    await session.commit()


@router.post(
    "/connections/{connection_id}/unrestricted/{item_id}/keep",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def keep_restricted_item(
    connection_id: uuid.UUID, item_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> None:
    """Keep the item at the top level."""
    await service.keep_restricted(session, principal, connection_id, item_id)
    await session.commit()


# --- Routing rules ----------------------------------------------------------


@router.get("/connections/{connection_id}/routing-rules")
async def list_routing_rules(
    connection_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> list[RoutingRuleOut]:
    """The rules that choose where new items go, in the order they are tried.

    The first rule that matches an item wins; what none takes goes to the connection's
    own project, or waits unrouted when it has none.
    """
    return [
        RoutingRuleOut.of(rule)
        for rule in await rules.list_rules(session, principal, connection_id)
    ]


@router.post("/connections/{connection_id}/routing-rules", status_code=status.HTTP_201_CREATED)
async def create_routing_rule(
    connection_id: uuid.UUID,
    payload: RoutingRuleCreate,
    principal: PrincipalDep,
    session: SessionDep,
) -> RoutingRuleOut:
    """Add a rule after the others. It applies to items imported from now on, and waits
    for an owner or admin of the target workspace unless you are one."""
    rule = await rules.create_rule(
        session,
        principal,
        connection_id,
        conditions=payload.conditions,
        project_id=payload.project_id,
        level_rank=payload.level_rank,
        private=payload.private,
        at_least_project_level=payload.at_least_project_level,
    )
    await session.commit()
    return RoutingRuleOut.of(rule)


@router.post("/connections/{connection_id}/routing-rules/preview")
async def preview_routing_conditions(
    connection_id: uuid.UUID,
    payload: RoutingPreviewRequest,
    principal: PrincipalDep,
    session: SessionDep,
) -> RoutingPreviewOut:
    """How conditions fare on the latest items of the connection you can read, before
    saving a rule: a rule that would take none of them is worth a second look."""
    preview = await rules.preview_conditions(
        session, principal, connection_id, payload.conditions, rule_id=payload.rule_id
    )
    return RoutingPreviewOut(
        checked=preview.checked,
        matched=preview.matched,
        taken_first=preview.taken_first,
        examples=preview.examples,
    )


@router.get("/connections/{connection_id}/routing-rules/suggestions")
async def suggest_routing_rules(
    connection_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> list[RuleSuggestionOut]:
    """Rules worth adding, from the items that wait and where the items sharing a field of
    the source with them already are. Nothing is saved: add one to make it a rule. Results
    depend on your access."""
    return [
        RuleSuggestionOut.of(found)
        for found in await suggestions.suggest_rules(session, principal, connection_id)
    ]


@router.get("/connections/{connection_id}/routing-rules/{rule_id}/audience")
async def preview_routing_rule_audience(
    connection_id: uuid.UUID, rule_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> ConnectionAudienceOut:
    """Who reads what the rule files, for those who can open its project."""
    preview = await rules.rule_audience(session, principal, connection_id, rule_id)
    return ConnectionAudienceOut.of(preview)


@router.put("/connections/{connection_id}/routing-rules/order")
async def reorder_routing_rules(
    connection_id: uuid.UUID,
    payload: RoutingRuleOrder,
    principal: PrincipalDep,
    session: SessionDep,
) -> list[RoutingRuleOut]:
    ordered = await rules.reorder_rules(session, principal, connection_id, payload.rule_ids)
    await session.commit()
    return [RoutingRuleOut.of(rule) for rule in ordered]


@router.patch("/connections/{connection_id}/routing-rules/{rule_id}")
async def update_routing_rule(
    connection_id: uuid.UUID,
    rule_id: uuid.UUID,
    payload: RoutingRuleUpdate,
    principal: PrincipalDep,
    session: SessionDep,
) -> RoutingRuleOut:
    """Change a rule; you become its author and its target is checked again."""
    rule = await rules.update_rule(
        session, principal, connection_id, rule_id, payload.model_dump(exclude_unset=True)
    )
    await session.commit()
    return RoutingRuleOut.of(rule)


@router.delete(
    "/connections/{connection_id}/routing-rules/{rule_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_routing_rule(
    connection_id: uuid.UUID,
    rule_id: uuid.UUID,
    principal: PrincipalDep,
    session: SessionDep,
    expected_updated_at: Annotated[
        datetime | None,
        Query(
            description=(
                "The revision you saw: 409 when the rule changed since. Required for a refusal."
            )
        ),
    ] = None,
    pending: Annotated[
        bool, Query(description="A refusal: 409 unless the rule still waits to be accepted.")
    ] = False,
) -> None:
    """What the rule filed stays where it is."""
    await rules.delete_rule(
        session,
        principal,
        connection_id,
        rule_id,
        expected_updated_at=expected_updated_at,
        pending=pending,
    )
    await session.commit()


@router.post("/connections/{connection_id}/routing-rules/{rule_id}/accept")
async def accept_routing_rule(
    connection_id: uuid.UUID,
    rule_id: uuid.UUID,
    principal: PrincipalDep,
    session: SessionDep,
    expected_updated_at: Annotated[
        datetime,
        Query(description="The revision you saw: 409 when the rule changed since."),
    ],
) -> RoutingRuleOut:
    """For owners and admins of the workspace a pending rule files into, as they saw it."""
    rule = await rules.accept_rule(
        session, principal, connection_id, rule_id, expected_updated_at=expected_updated_at
    )
    await session.commit()
    return RoutingRuleOut.of(rule)


@router.get("/workspaces/{workspace_id}/routing-rules")
async def list_workspace_routing_rules(
    workspace_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> list[RoutingRuleOut]:
    """For owners and admins: the rules of any connection that file into this workspace. One
    whose project or level is beyond your access is listed without what it tests."""
    return [
        RoutingRuleOut.seen(found.rule, readable=found.readable, project_known=found.project_known)
        for found in await rules.list_workspace_rules(session, principal, workspace_id)
    ]


# --- The routing log ----------------------------------------------------------


@router.get("/connections/{connection_id}/routed-items", responses=errors.responses(403, 404))
async def list_routed_items(
    connection_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> list[RoutedItemOut]:
    """Where the latest items of the connection went when they were imported, and which
    rule sent them there, newest first. Results depend on your access."""
    return [
        RoutedItemOut.of(row) for row in await rules.routed_items(session, principal, connection_id)
    ]


# --- Re-routing what was imported ----------------------------------------------


@router.get("/connections/{connection_id}/reroute", responses=errors.responses(403, 404))
async def plan_reroute(
    connection_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> ReroutePlanOut:
    """After the rules change: the imported items they would now file in another project of
    the same workspace, among those you can read and move. Nothing moves here; move each
    group with the move of imported items of its project. Results depend on your access."""
    return ReroutePlanOut.of(await rules.reroute_plan(session, principal, connection_id))


# --- Items waiting for a destination ----------------------------------------


@router.get("/workspaces/{workspace_id}/unrouted-items")
async def list_workspace_unrouted_items(
    workspace_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> list[UnroutedItemOut]:
    """For admins: items of any connection waiting in this workspace for a destination.

    Only those the caller could file are listed. Results depend on your access.
    """
    waiting = await rules.list_waiting(session, principal, workspace_id=workspace_id)
    return await UnroutedItemOut.many(session, principal, waiting)


@router.get("/connections/{connection_id}/unrouted-items")
async def list_connection_unrouted_items(
    connection_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> list[UnroutedItemOut]:
    """Items of this connection waiting for a destination, in the workspaces where the
    caller could file them. Results depend on your access."""
    waiting = await rules.list_waiting(session, principal, connection_id=connection_id)
    return await UnroutedItemOut.many(session, principal, waiting)


@router.get("/me/inbox/routing")
async def inbox_routing(
    principal: SessionPrincipalDep,
    session: SessionDep,
    workspace_id: uuid.UUID | None = None,
    cursor: str | None = None,
) -> InboxRoutingOut:
    """What waits for a routing decision of yours, in the workspaces you own or administer
    (or in the one given): items no rule could file that you could, each with a suggestion
    when there is a pattern, and rules into these workspaces that wait for you to accept
    them. Newest first, a page of each at a time."""
    position = RoutingCursor.decode(cursor) if cursor is not None else None
    found = await rules.awaiting_decision(
        session,
        principal,
        workspace_id=workspace_id,
        items_after=position.items if position else None,
        rules_after=position.rules if position else None,
        items=position is None or position.items is not None,
        rules=position is None or position.rules is not None,
    )
    more = found.items_after is not None or found.rules_after is not None
    return InboxRoutingOut(
        items=await UnroutedItemOut.many(session, principal, found.items),
        rules=[InboxRoutingRuleOut.of(one) for one in found.rules],
        next_cursor=RoutingCursor(items=found.items_after, rules=found.rules_after).encode()
        if more
        else None,
    )


@router.get("/me/inbox/routing/counts")
async def inbox_routing_counts(
    principal: SessionPrincipalDep, session: SessionDep
) -> InboxRoutingCountsOut:
    """How many routing decisions wait for you, in full and without their content: for the
    counts of the Inbox and of the sources."""
    counts = await rules.count_decisions(session, principal)
    return InboxRoutingCountsOut(
        items=[
            WaitingCountOut(workspace_id=workspace_id, connection_id=connection_id, count=count)
            for (workspace_id, connection_id), count in sorted(counts.items.items())
        ],
        rules=[
            PendingRuleCountOut(workspace_id=workspace_id, count=count)
            for workspace_id, count in sorted(counts.rules.items())
        ],
    )


@router.get("/unrouted-items/{unrouted_id}", responses=errors.responses(403, 404))
async def get_unrouted_item(
    unrouted_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> UnroutedItemOut:
    """An item waiting for a destination, however old, for those who could file it. Results
    depend on your access."""
    waiting = await rules.get_waiting(session, principal, unrouted_id)
    [found] = await UnroutedItemOut.many(session, principal, [waiting])
    return found


@router.post("/unrouted-items/{unrouted_id}/file")
async def file_unrouted_item(
    unrouted_id: uuid.UUID,
    payload: UnroutedItemFile,
    principal: PrincipalDep,
    session: SessionDep,
) -> FiledItemOut:
    """File an item that waits into a project of the workspace where it waits."""
    item = await rules.file_waiting_item(
        session,
        principal,
        unrouted_id,
        project_id=payload.project_id,
        level_rank=payload.level_rank,
        at_least_project_level=payload.at_least_project_level,
    )
    await session.commit()
    return FiledItemOut(item_id=item.id, project_id=item.project_id, level_rank=item.level_rank)


# --- Webhooks ---------------------------------------------------------------


async def _read_body(request: Request) -> bytes | None:
    """The body, or None when it is larger than the limit."""
    declared = request.headers.get("content-length")
    if declared and declared.isascii() and declared.isdigit() and int(declared) > MAX_WEBHOOK_BYTES:
        return None
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_WEBHOOK_BYTES:
            return None
    return bytes(body)


@router.post(
    "/hooks/{hook_id}",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=WebhookAck,
    responses=errors.responses(401, 404, 413, 422),
)
async def receive_webhook(hook_id: str, request: Request, session: SessionDep) -> Response:
    """Public endpoint where a source pushes its changes. Authenticated by the connector
    (signature or shared secret); the work happens in the background."""
    body = await _read_body(request)
    if body is None:
        raise ApiError(
            status.HTTP_413_CONTENT_TOO_LARGE, "webhook.too_large", "The request is too large"
        )
    connection = await session.scalar(
        select(Connection)
        .where(
            Connection.hook_id == hook_id,
            Connection.state.in_((ConnectionState.ACTIVE, ConnectionState.ERROR)),
            permissions.active_tenancy(Connection.workspace_id, Connection.project_id),
        )
        .with_for_update()
    )
    if (
        connection is None
        or not engine.has_capability(connection, Capability.WEBHOOK)
        or not await engine.target_is_active(session, connection)
    ):
        raise ApiError(status.HTTP_404_NOT_FOUND, "webhook.not_found", "Not found")
    if await engine.pause_if_owner_lost(session, connection):
        await session.commit()
        # Answered as for any paused connection.
        raise ApiError(status.HTTP_404_NOT_FOUND, "webhook.not_found", "Not found")
    webhook = WebhookRequest(
        body=body, headers=dict(request.headers), query=dict(request.query_params)
    )
    try:
        received = await engine.receive_webhook(session, connection, webhook)
    except ConnectorError as exc:
        await session.commit()
        problem = problem_of(exc)
        raise ApiError(
            getattr(exc, "status_code", status.HTTP_422_UNPROCESSABLE_CONTENT),
            "webhook.rejected",
            problem.message,
            params={"reason": problem.code.value},
        ) from None
    except Exception as exc:
        await session.commit()
        problem_of(exc)  # Logs it.
        raise ApiError(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "webhook.failed",
            "The request could not be processed",
        ) from None
    if received.delivery is not None:
        await jobs.enqueue(
            session,
            tasks.apply_delivery,
            delivery_id=received.delivery,
            idempotency_key=f"connection-delivery:{received.delivery}",
        )
    await session.commit()
    if received.response is not None:
        answer = received.response
        return Response(answer.body, answer.status_code, media_type=answer.content_type)
    if received.status is DeliveryStatus.DUPLICATE:
        return JSONResponse(WebhookAck(status="duplicate").model_dump(), status_code=200)
    return Response(
        WebhookAck(status="accepted").model_dump_json(),
        status_code=status.HTTP_202_ACCEPTED,
        media_type="application/json",
    )


# --- Status page ------------------------------------------------------------


async def _status_section(session: AsyncSession) -> dict[str, Any]:
    """Health of every connection of the instance, counted: no names, no content."""
    states = dict(
        (
            await session.execute(select(Connection.state, func.count()).group_by(Connection.state))
        ).all()
    )
    running = await session.scalar(select(func.count()).where(Connection.lease_until > func.now()))
    overdue = await session.scalar(
        select(func.count()).where(
            Connection.state == ConnectionState.ACTIVE,
            Connection.next_sync_at < func.now() - timedelta(hours=1),
        )
    )
    failed = await session.scalar(
        select(func.count()).where(
            ConnectionRun.status == RunStatus.FAILED,
            ConnectionRun.created_at > func.now() - timedelta(hours=24),
        )
    )
    pending = await session.scalar(
        select(func.count()).where(WebhookDelivery.status == DeliveryStatus.PENDING)
    )
    installed = registry.get_registry()
    return {
        "by_state": {str(state): count for state, count in states.items()},
        "running": running,
        "overdue": overdue,
        "failed_runs_24h": failed,
        "pending_deliveries": pending,
        "connectors": sorted(installed.connectors),
        "unusable_connectors": [
            {"entry_point": failure.entry_point, "reason": failure.reason}
            for failure in installed.failures
        ],
    }


status_page.register_section("connections", _status_section)
