"""Agents of a workspace: their setup, their runs and the undoing of what they changed."""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from syna.agents import log, service, triggers
from syna.agents.runner import unavailable
from syna.agents.schemas import (
    AgentCreate,
    AgentDetail,
    AgentEnabled,
    AgentList,
    AgentRunDetail,
    AgentRunOut,
    AgentRunPage,
    AgentSave,
    AgentTemplateOut,
)
from syna.agents.templates import templates
from syna.auth.principal import PrincipalDep, SessionPrincipalDep
from syna.auth.schemas import Language
from syna.db import SessionDep
from syna.errors import ApiError, responses
from syna.permissions import Role, WorkspaceAccess, require_workspace_role

router = APIRouter(tags=["agents"])

AsWorkspaceMember = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.VIEWER))]
AsWorkspaceAdmin = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.ADMIN))]


@router.get("/workspaces/{workspace_id}/agents")
async def list_workspace_agents(access: AsWorkspaceMember, session: SessionDep) -> AgentList:
    """The agents of the workspace: every member sees which there are and whether they work.
    Where they cannot run, `unavailable` tells admins why and the others see none."""
    reason = await unavailable(session, access.workspace_id)
    if reason is not None and not access.role.at_least(Role.ADMIN):
        return AgentList(agents=[], can_manage=False, unavailable=None)
    found = await service.list_agents(session, access.workspace_id)
    last = await service.last_runs(session, [agent.id for agent, _ in found])
    return AgentList(
        agents=[service.agent_out(agent, bot, last.get(agent.id)) for agent, bot in found],
        can_manage=access.role.at_least(Role.ADMIN),
        unavailable=reason,  # type: ignore[arg-type]
    )


@router.get("/workspaces/{workspace_id}/agent-templates")
async def list_agent_templates(
    _: AsWorkspaceAdmin,
    language: Annotated[Language, Query(description="Of the texts, the instructions too.")] = "en",
) -> list[AgentTemplateOut]:
    """The ready examples an admin may start from."""
    return templates(language)


@router.post(
    "/workspaces/{workspace_id}/agents",
    status_code=status.HTTP_201_CREATED,
    responses=responses(409, 422),
)
async def create_workspace_agent(
    payload: AgentCreate,
    access: AsWorkspaceAdmin,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> AgentDetail:
    """Set up an agent (admins). It is off until it is turned on, and works with the access of
    the admin who set it up, within the projects, the level and the limits given."""
    agent, bot = await service.create(session, principal, access, payload)
    await session.commit()
    return await service.detail(session, principal, agent, bot, access)


@router.get("/agents/{agent_id}", responses=responses(404))
async def get_workspace_agent(
    agent_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> AgentDetail:
    """An agent; `setup` for the admins of its workspace."""
    agent, bot, access = await service.get_agent(session, principal, agent_id)
    return await service.detail(session, principal, agent, bot, access)


@router.put("/agents/{agent_id}", responses=responses(404, 409, 422))
async def save_workspace_agent(
    agent_id: uuid.UUID, payload: AgentSave, principal: SessionPrincipalDep, session: SessionDep
) -> AgentDetail:
    """Change an agent (admins): who saves it becomes the admin whose access it works with. A
    run going on is stopped."""
    agent, bot, access = await service.get_agent(
        session, principal, agent_id, Role.ADMIN, lock=True
    )
    await service.save(session, principal, agent, bot, payload)
    await session.commit()
    return await service.detail(session, principal, agent, bot, access)


@router.put("/agents/{agent_id}/enabled", responses=responses(404, 409))
async def turn_workspace_agent(
    agent_id: uuid.UUID, payload: AgentEnabled, principal: SessionPrincipalDep, session: SessionDep
) -> AgentDetail:
    """Turn an agent on, with the access of who does it, or off: a run going on stops at
    once."""
    agent, bot, access = await service.get_agent(
        session, principal, agent_id, Role.ADMIN, lock=True
    )
    await service.set_enabled(session, principal, agent, payload.enabled)
    await session.commit()
    return await service.detail(session, principal, agent, bot, access)


@router.delete(
    "/agents/{agent_id}", status_code=status.HTTP_204_NO_CONTENT, responses=responses(404)
)
async def delete_workspace_agent(
    agent_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> None:
    """Remove an agent and its log. What it wrote stays."""
    agent, bot, _ = await service.get_agent(session, principal, agent_id, Role.ADMIN, lock=True)
    await service.delete(session, principal, agent, bot)
    await session.commit()


# --- Runs -------------------------------------------------------------------------------------


@router.get("/agents/{agent_id}/runs", responses=responses(404))
async def list_workspace_agent_runs(
    agent_id: uuid.UUID,
    principal: PrincipalDep,
    session: SessionDep,
    before: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = log.PAGE_SIZE,
) -> AgentRunPage:
    """The runs whose content the caller may read, the latest first. An admin also sees that
    the others happened (`restricted`), without what they read or wrote."""
    agent, _, access = await service.get_agent(session, principal, agent_id)
    return await log.list_runs(session, principal, agent, access, before=before, limit=limit)


@router.post(
    "/agents/{agent_id}/runs",
    status_code=status.HTTP_202_ACCEPTED,
    responses=responses(404, 409, 429),
)
async def start_workspace_agent(
    agent_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> AgentRunOut:
    """Start an agent by hand (admins); it waits for the run going on, if any."""
    agent, _, _ = await service.get_agent(session, principal, agent_id, Role.ADMIN, lock=True)
    if not agent.enabled:
        raise ApiError(status.HTTP_409_CONFLICT, "agent.off", "Turn the agent on first")
    if (reason := await unavailable(session, agent.workspace_id)) is not None:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "agent.unavailable",
            "Agents cannot run here now",
            params={"reason": reason},
        )
    run = await triggers.queue(session, agent, "manual", asked_by_id=principal.user_id)
    assert run is not None
    if run.status == "limited":
        await session.rollback()
        raise ApiError(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "agent.rate_limited",
            "This agent started too many times in the last hour",
        )
    await session.commit()
    return AgentRunOut(**log._out(run, reads=False, admin=True))


@router.get("/agent-runs/{run_id}", responses=responses(404))
async def get_workspace_agent_run(
    run_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> AgentRunDetail:
    """A run: why it started, what it read and changed, its answer and what could not be
    verified, for who may read all of it."""
    run, reads, admin = await log.find(session, principal, run_id)
    return await log.detail(session, principal, run, reads=reads, admin=admin)


@router.post(
    "/agent-runs/{run_id}/stop",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(404),
)
async def stop_workspace_agent_run(
    run_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> None:
    """Stop a run at once (admins): it writes nothing from then on."""
    run, _, admin = await log.find(session, principal, run_id)
    if not admin:
        raise ApiError(
            status.HTTP_403_FORBIDDEN, "agent_run.cannot_stop", "Only an admin can stop a run"
        )
    await triggers.stop(session, [run.id])
    await session.commit()


@router.post("/agent-runs/{run_id}/changes/{index}/undo", responses=responses(403, 404, 409))
async def undo_workspace_agent_change(
    run_id: uuid.UUID, index: int, principal: SessionPrincipalDep, session: SessionDep
) -> AgentRunDetail:
    """Undo a change with the caller's own access, unless someone changed the same thing
    since (409 `agent_change.changed_since`)."""
    await log.undo(session, principal, run_id, index)
    run, reads, admin = await log.find(session, principal, run_id)
    return await log.detail(session, principal, run, reads=reads, admin=admin)
