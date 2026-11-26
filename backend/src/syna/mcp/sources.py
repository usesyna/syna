"""The source tools of the MCP server: read the connections that feed a project.

Read only. A source is a connection (``syna.connections``): the tools list and read the
ones the connections API lets the same token see, which are those of the Sources tab of a
project (the shared sources of a project where the person edits, and their own personal
ones, within the token's workspace, projects and level). They say how a source is doing in
plain language: its state, when it last succeeded, when it runs next and its last error,
as the tab shows them. Nothing about its credentials comes with it: no secret, no
setting that names a secret, and not the webhook address, whose last part is one. Agents
never set up, run, pause or change a source: external systems are never modified.
"""

from pydantic import Field
from pydantic_core import to_json

from syna import permissions
from syna.connections import registry, service
from syna.connections.models import Connection, ConnectionState
from syna.connections.schemas import ConnectionOut
from syna.mcp.tools import (
    Arguments,
    Call,
    Id,
    Names,
    Outcome,
    _lines,
    tool,
)

# --- Reading ---------------------------------------------------------------------------


def _settings(connection: Connection) -> dict:
    """The settings of a source without any that names a secret of its connector."""
    connector = registry.get_connector(connection.connector_key)
    secret = set(connection.secret_fields)
    if connector is not None:
        secret |= set(connector.manifest.secrets_model.model_fields)
    return {key: value for key, value in connection.config.items() if key not in secret}


def _source(out: ConnectionOut, connection: Connection, names: Names) -> dict:
    health = out.health
    problem = health.problem
    running = health.running
    return {
        "id": connection.id,
        "name": connection.name,
        "connector": connection.connector_key,
        "connector_name": out.connector_name,
        "scope": connection.scope,
        **names.where(connection.workspace_id, connection.project_id),
        "level": names.level(connection.workspace_id, connection.level_rank),
        "state": connection.state,
        "status": health.sentence,
        "running": running,
        "last_success_at": health.last_success_at,
        # Only an active source runs again: a paused or stopped one has no next run.
        "next_run_at": (
            health.next_sync_at
            if connection.state is ConnectionState.ACTIVE and not running
            else None
        ),
        "sync_interval_minutes": connection.sync_interval_minutes,
        "consecutive_failures": health.consecutive_failures,
        "last_error": (
            {"code": problem.code, "message": problem.message, "fix": problem.fix}
            if problem is not None and connection.state is not ConnectionState.DRAFT
            else None
        ),
        "item_count": health.item_count,
        "untrusted": True,
    }


def _line(source: dict, names: Names, connection: Connection) -> str:
    place = names.place(connection.workspace_id, connection.project_id)
    level = names.level_name(connection.workspace_id, connection.level_rank)
    parts = [f"{source['name']} [{source['connector']}, {place}, {level}] id={source['id']}"]
    parts.append(f"{source['state']}: {source['status']}")
    if source["last_success_at"]:
        parts.append(f"last success {source['last_success_at'].isoformat()}")
    if source["next_run_at"]:
        parts.append(f"next run {source['next_run_at'].isoformat()}")
    if source["running"]:
        parts.append("running now")
    if source["consecutive_failures"]:
        parts.append(f"{source['consecutive_failures']} failures in a row")
    error = source["last_error"]
    if error:
        parts.append(
            f"last error: {error['message']}" + (f" {error['fix']}" if error["fix"] else "")
        )
    return "; ".join(parts)


class ListSources(Arguments):
    workspace_id: Id | None = Field(
        default=None, description="Only the sources of this workspace. Omit for all of them."
    )
    project_id: Id | None = Field(default=None, description="Only the sources of this project.")


@tool(
    "list_sources",
    ListSources,
    target="source",
    description=(
        "List the sources (connections to GitHub, Jira, Slack and other tools) that feed "
        "projects, as the Sources tab shows them: state, how they are doing, last success, "
        "next run and last error with what to do about it. Only sources of projects where you "
        "can edit, and your own personal ones, are listed. Read only: no secret comes with "
        "them."
    ),
)
async def list_sources(call: Call, args: ListSources) -> Outcome:
    workspace_id = args.workspace_id
    if args.project_id is not None:
        access = await permissions.require_project_access(
            call.session, call.principal, args.project_id
        )
        workspace_id = access.workspace_id
    elif workspace_id is not None:
        await permissions.require_workspace_access(call.session, call.principal, workspace_id)
    connections = [
        connection
        for connection in await service.list_connections(
            call.session, call.principal, workspace_id=workspace_id
        )
        if args.project_id is None or connection.project_id == args.project_id
    ]
    return await _outcome(call, connections, "Sources:", "No source is reachable here.")


async def _outcome(call: Call, connections: list[Connection], header: str, empty: str) -> Outcome:
    counts = await service.item_counts(call.session, call.principal, [c.id for c in connections])
    names = await Names.load(
        call.session,
        {c.workspace_id for c in connections},
        {c.project_id for c in connections},
    )
    sources, lines = [], []
    for connection in connections:
        source = _source(
            ConnectionOut.of(connection, counts.get(connection.id, 0)), connection, names
        )
        sources.append(source)
        lines.append(f"- {_line(source, names, connection)}")
    return Outcome({"sources": sources}, _lines(header, lines, empty))


class GetSource(Arguments):
    id: Id = Field(description="The id of a source, as list_sources returns it.")


@tool(
    "get_source",
    GetSource,
    target="source",
    description=(
        "Read one source: its state, how it is doing in plain language, when it last "
        "succeeded, when it runs next, its last error and what to do about it, how often it "
        "runs, how many of its items you can read, and its settings (what it imports, never "
        "a secret). Read only."
    ),
)
async def get_source(call: Call, args: GetSource) -> Outcome:
    connection = await service.get_connection(call.session, call.principal, args.id)
    counts = await service.item_counts(call.session, call.principal, [connection.id])
    names = await Names.load(call.session, [connection.workspace_id], [connection.project_id])
    source = _source(ConnectionOut.of(connection, counts.get(connection.id, 0)), connection, names)
    source["settings"] = _settings(connection)
    text = (
        f"{_line(source, names, connection)}\n"
        f"Items you can read: {source['item_count']}; runs every "
        f"{source['sync_interval_minutes']} minutes\n"
        f"Settings: {to_json(source['settings']).decode()}"
    )
    return Outcome({"source": source}, text)
