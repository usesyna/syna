"""The agent guides on the MCP server (``syna.agent_guides``).

The guide of the instance follows the server instructions (:func:`instructions`), which
every client reads when it connects. The guide of a project comes with the first result of
a call that works in that project: one that names it (``project_id``) or loads content of
it, read inside the call before its final check (:func:`collect`). It comes again after
:data:`SESSION_IDLE` without a call in the project, or once it has changed: the server keeps
no sessions, so a pause stands for a new one. What was sent is
remembered per token in the memory of each process (:data:`deliveries`); another process
may send a guide once more. ``get_agent_guide`` reads both guides at any time.

A guide is written by the people who manage the place for the agents working there, so it
travels apart from the untrusted text of a result (``content.tool_result``). It reaches only
a token that reaches the project.
"""

import contextlib
import logging
import time
import uuid
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from syna import agent_guides, permissions
from syna.auth.principal import Principal
from syna.mcp.content import Guide
from syna.mcp.tools import Arguments, Call, Id, Outcome, tool
from syna.workspaces.models import Project

logger = logging.getLogger(__name__)

# Without a call in a project for this long, the next one brings its guide again.
SESSION_IDLE = 3600.0
# Guides one result brings at most; the others come with the next results.
MAX_PER_RESULT = 3


def instructions(fixed: str, guide: str) -> str:
    """The server instructions, with the guide of the instance after them when it has one."""
    if not guide:
        return fixed
    return f"{fixed}\n\n{Guide(guide).text()}"


class Deliveries:
    """When each token last worked in each project, and the guide it was sent there."""

    _PRUNE_THRESHOLD = 10_000

    def __init__(self) -> None:
        self._sent: dict[tuple[uuid.UUID, uuid.UUID], tuple[float, str]] = {}

    def due(self, holder: uuid.UUID, guide: Guide) -> bool:
        assert guide.project_id is not None
        sent = self._sent.get((holder, guide.project_id))
        return (
            sent is None or time.monotonic() - sent[0] >= SESSION_IDLE or sent[1] != guide.markdown
        )

    def note(self, holder: uuid.UUID, guide: Guide) -> None:
        """Remember that ``holder`` works in the project of ``guide`` and has it."""
        assert guide.project_id is not None
        now = time.monotonic()
        if len(self._sent) >= self._PRUNE_THRESHOLD:
            self._sent = {
                key: value for key, value in self._sent.items() if now - value[0] < SESSION_IDLE
            }
        self._sent[(holder, guide.project_id)] = (now, guide.markdown)

    def clear(self) -> None:
        self._sent.clear()


deliveries = Deliveries()


def _holder(principal: Principal) -> uuid.UUID:
    return principal.token_id or principal.user_id


async def project_guides(
    session: AsyncSession, principal: Principal, project_ids: Iterable[uuid.UUID]
) -> list[Guide]:
    """The guides of those projects that have one and that ``principal`` reaches."""
    ids = set(project_ids)
    if not ids:
        return []
    reachable = permissions.access_scope(principal).subquery()
    rows = await session.execute(
        select(Project.id, Project.name, Project.agent_guide)
        .join(reachable, reachable.c.project_id == Project.id)
        .where(Project.id.in_(ids), Project.agent_guide != "")
        .order_by(Project.name, Project.id)
    )
    return [Guide(markdown, project_id, name) for project_id, name, markdown in rows]


def worked_in(call: Call, arguments: Mapping[str, Any] | None) -> set[uuid.UUID]:
    """The projects a call worked in: the one it names and those of the content it loaded."""
    rows = call.authorization.loaded.values()
    projects = {row["project_id"] for row in rows if row.get("project_id") is not None}
    named = (arguments or {}).get("project_id")
    if isinstance(named, str):
        with contextlib.suppress(ValueError):
            projects.add(uuid.UUID(named))
    return projects


async def collect(
    call: Call, arguments: Mapping[str, Any] | None, outcome: Outcome | None = None
) -> list[Guide]:
    """The guides of the projects ``call`` worked in, read in the call before its final
    check. Those ``outcome`` brings already are left out. A failure to read them costs only
    the guides: the call, a write it made included, goes on."""
    project_ids = worked_in(call, arguments)
    if outcome is not None:
        project_ids -= {guide.project_id for guide in outcome.guides}
    if not project_ids:
        return []
    try:
        async with call.session.begin_nested():
            return await project_guides(call.session, call.principal, project_ids)
    except SQLAlchemyError:
        logger.exception("Reading the agent guides of a call failed")
        return []


def deliver(principal: Principal, found: Sequence[Guide]) -> list[Guide]:
    """The guides of ``found`` that this token is still to read."""
    holder = _holder(principal)
    due: list[Guide] = []
    for guide in found:
        if deliveries.due(holder, guide):
            if len(due) == MAX_PER_RESULT:
                # Left to the next result: not noted as sent.
                continue
            due.append(guide)
        deliveries.note(holder, guide)
    return due


class GetAgentGuide(Arguments):
    project_id: Id | None = Field(default=None, description="Also read the guide of this project.")


@tool(
    "get_agent_guide",
    GetAgentGuide,
    target="project",
    description=(
        "Read the agent guides: the one of this instance (also in the server instructions) "
        "and, with project_id, the one of that project (also sent with your first result "
        "in it). The people who manage them write there where things live and how they work."
    ),
)
async def get_agent_guide(call: Call, args: GetAgentGuide) -> Outcome:
    guides: list[Guide] = []
    found: list[Guide] = []
    instance = await agent_guides.instance_guide(call.session)
    if instance:
        guides.append(Guide(instance))
    lines = ["Instance: " + ("guide below." if instance else "no guide.")]
    if args.project_id is not None:
        await permissions.require_project_access(call.session, call.principal, args.project_id)
        found = await project_guides(call.session, call.principal, [args.project_id])
        for guide in found:
            deliveries.note(_holder(call.principal), guide)
        guides += found
        lines.append(f"Project {args.project_id}: " + ("guide below." if found else "no guide."))
    data = {
        "instance_guide": instance,
        "project_guide": found[0].markdown if found else None,
    }
    return Outcome(data, "\n".join(lines), tuple(guides))
