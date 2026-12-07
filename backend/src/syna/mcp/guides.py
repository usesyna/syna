"""The agent guides on the MCP server (``syna.agent_guides``).

The server instructions, which every client reads when it connects, send the agent to the
base guide of Syna (``syna.agent_base_guide``) first, and say whether the instance has a guide
of its own; ``get_agent_guide`` returns the base guide, then the instance's. The guide of
a project comes with the result of a call that works in that project: one that names it
(``project_id``), loads content of it or shows content of it (a search hit), and with a
resource read of a page or an item of it. The guides
are read inside the call (:func:`collect`), before its final check, so they leave only while
the call is still allowed what it read.

Who has a guide is remembered per reader (:class:`Reader`): the token and the session of the
transport. Without a session id (the server is stateless), two agents with the same token
cannot be told apart, so every result in a project brings its guide. With one, the guide
comes once per session, again once it changed or after :data:`SESSION_IDLE` without a call in
the project. What was sent lives in the memory of each process (:data:`deliveries`); another
process may send a guide once more. A guide that was cleared is followed by a notice that it
was withdrawn: to the readers this process sent it, and, since when it was cleared is kept
with the project, for :data:`WITHDRAWAL_NOTICE` after to every reader that works there and
was not told yet, whichever process sent it the guide (once per session, with every result
without one). ``get_agent_guide`` reads the guides at any time.

A guide is written by the people who manage the place for the agents working there, so it
travels apart from the untrusted text of a result (``content.tool_result``). It reaches only
a token that reaches the project.
"""

import contextlib
import logging
import time
import uuid
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, NamedTuple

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
# For this long after a guide was cleared, the agents working in the project are told.
WITHDRAWAL_NOTICE = timedelta(days=1)


# The longest server instructions: every client reads them whole when it connects.
MAX_INSTRUCTIONS = 1300
# What follows the instructions when the instance has a guide. The guide itself comes only
# from get_agent_guide, after the base guide, so that an agent always reads that one first.
INSTANCE_GUIDE_POINTER = "This instance has a guide of its own: get_agent_guide returns it."


def instructions(fixed: str, guide: str) -> str:
    """The server instructions, and a pointer to the guide of the instance when it has one."""
    return f"{fixed}\n\n{INSTANCE_GUIDE_POINTER}" if guide else fixed


class Reader(NamedTuple):
    """Who reads a result: the token (or the person) and the session of the transport."""

    holder: uuid.UUID
    session_id: str | None = None


def reader(principal: Principal, session_id: str | None) -> Reader:
    return Reader(principal.token_id or principal.user_id, session_id or None)


class Deliveries:
    """When each reader last got the guide of each project, and which guide it was ("" once
    it was told the guide was withdrawn)."""

    _PRUNE_THRESHOLD = 10_000

    def __init__(self) -> None:
        self._sent: dict[tuple[Reader, uuid.UUID], tuple[float, str]] = {}

    def _recent(self, reader: Reader, project_id: uuid.UUID) -> tuple[float, str] | None:
        sent = self._sent.get((reader, project_id))
        if sent is None or time.monotonic() - sent[0] >= SESSION_IDLE:
            return None
        return sent

    def due(self, reader: Reader, guide: Guide) -> bool:
        """Whether ``guide`` (an empty one: the notice that it was withdrawn) goes to ``reader``."""
        assert guide.project_id is not None
        sent = self._recent(reader, guide.project_id)
        if not guide.markdown:
            if sent is not None and sent[1]:
                return True
            withdrawn = guide.withdrawn_at
            if withdrawn is None or datetime.now(UTC) - withdrawn >= WITHDRAWAL_NOTICE:
                return False
            # Who had the guide may have got it from another process, or before its record
            # here expired.
            return reader.session_id is None or sent is None
        return reader.session_id is None or sent is None or sent[1] != guide.markdown

    def note(self, reader: Reader, guide: Guide) -> None:
        """Remember that ``reader`` works in the project of ``guide`` and was sent it."""
        assert guide.project_id is not None
        markdown = guide.markdown
        now = time.monotonic()
        if len(self._sent) >= self._PRUNE_THRESHOLD:
            kept = {
                key: value for key, value in self._sent.items() if now - value[0] < SESSION_IDLE
            }
            if len(kept) >= self._PRUNE_THRESHOLD // 2:
                newest = sorted(kept.items(), key=lambda item: item[1][0])
                kept = dict(newest[-(self._PRUNE_THRESHOLD // 2) :])
            self._sent = kept
        self._sent[(reader, guide.project_id)] = (now, markdown)

    def clear(self) -> None:
        self._sent.clear()


deliveries = Deliveries()


async def project_guides(
    session: AsyncSession, principal: Principal, project_ids: Iterable[uuid.UUID]
) -> list[Guide]:
    """The guides of those projects that ``principal`` reaches, an empty one for a project
    without a guide."""
    ids = set(project_ids)
    if not ids:
        return []
    reachable = permissions.access_scope(principal).subquery()
    rows = await session.execute(
        select(Project.id, Project.name, Project.agent_guide, Project.agent_guide_withdrawn_at)
        .join(reachable, reachable.c.project_id == Project.id)
        .where(Project.id.in_(ids))
        .distinct()
        .order_by(Project.name, Project.id)
    )
    return [
        Guide(markdown, project_id, name, withdrawn_at)
        for project_id, name, markdown, withdrawn_at in rows
    ]


def worked_in(call: Call, arguments: Mapping[str, Any] | None) -> set[uuid.UUID]:
    """The projects a call worked in: the one it names, those of the content it loaded and
    those of the content it shows without loading it (search hits)."""
    rows = [*call.authorization.loaded.values(), *call.authorization.seen.values()]
    projects = {row["project_id"] for row in rows if row.get("project_id") is not None}
    named = (arguments or {}).get("project_id")
    for project in named if isinstance(named, list) else [named]:
        if isinstance(project, str):
            with contextlib.suppress(ValueError):
                projects.add(uuid.UUID(project))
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


def deliver(reader: Reader, found: Sequence[Guide], given: Sequence[Guide] = ()) -> list[Guide]:
    """The guides of ``found`` to send ``reader`` now, the notices of withdrawn ones last;
    ``given`` were sent already (``get_agent_guide``). Every project of the result that is
    due brings its guide: an agent never holds a hit without the guide of its project."""
    for guide in given:
        if guide.project_id is not None:
            deliveries.note(reader, guide)
    due = [guide for guide in found if deliveries.due(reader, guide)]
    due.sort(key=lambda guide: not guide.markdown)
    for guide in due:
        deliveries.note(reader, guide)
    return due


class GetAgentGuide(Arguments):
    project_id: Id | None = Field(default=None, description="Also read the guide of this project.")
    base: bool = Field(
        default=True, description="Include the base guide of Syna; false once you have read it."
    )


@tool(
    "get_agent_guide",
    GetAgentGuide,
    target="project",
    description=(
        "Read the agent guides, in order: the base guide of Syna (how to work with pages, "
        "databases, memory, skills and automations, and its rules), the full guide of this "
        "instance and, with project_id, the one of that project (also sent with your results "
        "in it). The people who manage the instance and the project write there where things "
        "live and how they work."
    ),
)
async def get_agent_guide(call: Call, args: GetAgentGuide) -> Outcome:
    guides: list[Guide] = []
    found: list[Guide] = []
    base = agent_guides.base_guide() if args.base else None
    if base:
        guides.append(Guide(base, base=True))
    instance = await agent_guides.instance_guide(call.session)
    if instance:
        guides.append(Guide(instance))
    lines = ["Base guide of Syna: below."] if base else []
    lines.append("Instance: " + ("guide below." if instance else "no guide."))
    if args.project_id is not None:
        await permissions.require_project_access(call.session, call.principal, args.project_id)
        found = [
            guide
            for guide in await project_guides(call.session, call.principal, [args.project_id])
            if guide.markdown
        ]
        guides += found
        lines.append(f"Project {args.project_id}: " + ("guide below." if found else "no guide."))
    data = {
        "base_guide": base,
        "instance_guide": instance,
        "project_guide": found[0].markdown if found else None,
    }
    return Outcome(data, "\n".join(lines), tuple(guides))
