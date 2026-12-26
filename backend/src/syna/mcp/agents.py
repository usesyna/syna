"""The agents of a workspace over MCP: which there are and what their runs did, read only.

Setting one up, starting, stopping and undoing are for a person in Syna. What a run read and
wrote is told as in the app (``syna.agents.log``): only to a token that reads all of it. An
agent of the workspace has none of these tools itself.
"""

from typing import Any

from pydantic import Field

from syna import permissions
from syna.mcp.tools import Arguments, Call, Id, Outcome, tool


class ListAgents(Arguments):
    workspace_id: Id


class ListAgentRuns(Arguments):
    agent_id: Id
    limit: int = Field(default=20, ge=1, le=50)


class GetAgentRun(Arguments):
    id: Id


def _run_line(run: dict[str, Any]) -> str:
    why = f" ({run['reason']})" if run["reason"] else ""
    model = f", with the model {run['model']}" if run["model"] else ""
    hidden = {
        "no_access": ", content not readable with this token",
        "gone": ", content hidden because something it read no longer exists",
    }.get(run["restricted_because"], "")
    return (
        f"- id={run['id']} {run['created_at']:%Y-%m-%d %H:%M} UTC, started by {run['trigger']}: "
        f"{run['status']}{why}, {run['actions']} changes{model}{hidden}"
    )


@tool(
    "list_agents",
    ListAgents,
    target="agent",
    description="List the agents of a workspace (its automatic members) and whether they are on.",
)
async def list_agents(call: Call, args: ListAgents) -> Outcome:
    from syna.agents import service

    access = await permissions.require_workspace_access(
        call.session, call.principal, args.workspace_id
    )
    shown = await service.shown_agents(call.session, access)
    agents = [agent.model_dump() for agent in shown.agents]
    lines = [
        f"- {agent['name']} id={agent['id']} ({'on' if agent['enabled'] else 'off'}"
        + (f", cannot run now: {agent['unavailable']})" if agent["unavailable"] else ")")
        + (f": {agent['description']}" if agent["description"] else "")
        for agent in agents
    ]
    return Outcome({"agents": agents}, "\n".join(lines) or "No agents.")


@tool(
    "list_agent_runs",
    ListAgentRuns,
    target="agent",
    description=(
        "List the latest runs of an agent of the workspace: when, why it started, how it ended. "
        "Only runs whose content you can read are listed, unless you administer the workspace."
    ),
)
async def list_agent_runs(call: Call, args: ListAgentRuns) -> Outcome:
    from syna.agents import log, service

    agent, _, access = await service.get_agent(call.session, call.principal, args.agent_id)
    page = await log.list_runs(call.session, call.principal, agent, access, limit=args.limit)
    runs = [run.model_dump() for run in page.runs]
    return Outcome(
        {"runs": runs, "has_more": page.has_more},
        "\n".join(_run_line(run) for run in runs) or "No runs.",
    )


@tool(
    "get_agent_run",
    GetAgentRun,
    target="agent_run",
    description=(
        "Read a run of an agent of the workspace: why it started, what it read and changed, its "
        "answer with sources, and what could not be verified."
    ),
)
async def get_agent_run(call: Call, args: GetAgentRun) -> Outcome:
    from syna.agents import log

    run, seen, oversees = await log.find(call.session, call.principal, args.id)
    shown = await log.detail(call.session, call.principal, run, seen=seen, oversees=oversees)
    data = shown.model_dump()
    parts = [_run_line(data)]
    if shown.answer:
        parts.append(shown.answer)
    if shown.sources:
        parts.append(
            "Sources:\n"
            + "\n".join(
                f"[{source.number}] {source.kind} “{source.title or '(untitled)'}” id={source.id}"
                for source in shown.sources
            )
        )
    if shown.changes:
        parts.append(
            "Changes:\n"
            + "\n".join(
                f"- {change.tool}"
                + (" (proposed)" if change.proposed else "")
                + (" (undone)" if change.undone_at else "")
                + (
                    f": {change.target.kind} “{change.target.title or '(untitled)'}” "
                    f"id={change.target.id}"
                    if change.target
                    else ""
                )
                for change in shown.changes
            )
        )
    if shown.verification is not None:
        if not shown.verification.done:
            parts.append("Not verified: the second pass could not run.")
        elif shown.verification.unverified:
            parts.append(
                "Could not verify:\n"
                + "\n".join(f"- {entry}" for entry in shown.verification.unverified)
            )
    return Outcome(data, "\n\n".join(parts))
