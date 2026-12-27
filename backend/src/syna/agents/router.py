"""Agents of a workspace: their setup, their runs and the undoing of what they changed."""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from syna import permissions
from syna.agents import log, service, triggers
from syna.agents.runner import unavailable
from syna.agents.schemas import (
    AgentBudget,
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
from syna.permissions import (
    Action,
    Duty,
    Role,
    WorkspaceAccess,
    require_may,
    require_workspace_role,
)

router = APIRouter(tags=["agents"])

AsWorkspaceMember = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.VIEWER))]
MayCreate = Annotated[WorkspaceAccess, Depends(require_may(Action.CREATE_AGENTS))]


@router.get("/workspaces/{workspace_id}/agents")
async def list_workspace_agents(access: AsWorkspaceMember, session: SessionDep) -> AgentList:
    """The agents of the workspace: every member sees which there are and whether they work.
    Where they cannot run, `unavailable` tells admins why and the others see none."""
    return await service.shown_agents(session, access)


@router.get("/workspaces/{workspace_id}/agent-templates")
async def list_agent_templates(
    _: MayCreate,
    language: Annotated[Language, Query(description="Of the texts, the instructions too.")] = "en",
) -> list[AgentTemplateOut]:
    """The ready examples to start from, for who may create agents."""
    return templates(language)


@router.post(
    "/workspaces/{workspace_id}/agents",
    status_code=status.HTTP_201_CREATED,
    responses=responses(409, 422),
)
async def create_workspace_agent(
    payload: AgentCreate,
    access: MayCreate,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> AgentDetail:
    """Set up an agent (who the workspace lets: ``create_agents``). It is off until it is
    turned on, and works with the access of who set it up, within the projects, the level and
    the limits given."""
    agent, bot = await service.create(session, principal, access, payload)
    await session.commit()
    return await service.detail(session, principal, agent, bot, access)


@router.get("/agents/{agent_id}", responses=responses(404))
async def get_workspace_agent(
    agent_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> AgentDetail:
    """An agent; `setup` for who may change it."""
    agent, bot, access = await service.get_agent(session, principal, agent_id)
    return await service.detail(session, principal, agent, bot, access)


@router.put("/agents/{agent_id}", responses=responses(404, 409, 422))
async def save_workspace_agent(
    agent_id: uuid.UUID, payload: AgentSave, principal: SessionPrincipalDep, session: SessionDep
) -> AgentDetail:
    """Change an agent (admins, and who may create agents, of theirs): who saves it becomes the
    person whose access it works with. A
    run going on is stopped."""
    agent, bot, access = await service.get_agent(
        session, principal, agent_id, manage=True, lock=True
    )
    await service.save(session, principal, access, agent, bot, payload)
    await session.commit()
    return await service.detail(session, principal, agent, bot, access)


@router.put("/agents/{agent_id}/enabled", responses=responses(403, 404, 409))
async def turn_workspace_agent(
    agent_id: uuid.UUID, payload: AgentEnabled, principal: SessionPrincipalDep, session: SessionDep
) -> AgentDetail:
    """Turn an agent on, or off: a run going on stops at once. It works with the access of who
    turns it on, unless that is an admin and the person behind it may still have agents. Off
    also for who looks after AI and costs. One an admin stopped is turned on by an admin."""
    agent, bot, access = await service.get_agent(session, principal, agent_id, lock=True)
    if payload.enabled or not await service.may_oversee(session, access, agent):
        await service.ensure_may_manage(session, access, agent)
    await service.set_enabled(session, principal, access, agent, payload.enabled)
    await session.commit()
    return await service.detail(session, principal, agent, bot, access)


@router.put("/agents/{agent_id}/budget", responses=responses(404))
async def limit_workspace_agent(
    agent_id: uuid.UUID, payload: AgentBudget, principal: SessionPrincipalDep, session: SessionDep
) -> AgentDetail:
    """Change the most an agent may spend in a month: who may change it, and who looks after
    AI and costs."""
    agent, bot, access = await service.get_agent(session, principal, agent_id, lock=True)
    if not await service.may_oversee(session, access, agent):
        permissions.ensure_duty(access, Duty.AI)
    await service.set_budget(session, principal, agent, payload.monthly_budget_usd)
    await session.commit()
    return await service.detail(session, principal, agent, bot, access)


@router.delete(
    "/agents/{agent_id}", status_code=status.HTTP_204_NO_CONTENT, responses=responses(404)
)
async def delete_workspace_agent(
    agent_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> None:
    """Remove an agent and its log. What it wrote stays."""
    agent, bot, _ = await service.get_agent(session, principal, agent_id, manage=True, lock=True)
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
    """Start an agent by hand (who may change it); it waits for the run going on, if any."""
    agent, _, _ = await service.get_agent(session, principal, agent_id, manage=True, lock=True)
    if not agent.enabled:
        raise ApiError(status.HTTP_409_CONFLICT, "agent.off", "Turn the agent on first")
    if (reason := await unavailable(session, agent)) is not None:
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
    return AgentRunOut(**log._out(run, seen="no_access", oversees=True))


@router.get("/agent-runs/{run_id}", responses=responses(404))
async def get_workspace_agent_run(
    run_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> AgentRunDetail:
    """A run: why it started, what it read and changed, its answer and what could not be
    verified, for who may read all of it."""
    run, seen, oversees = await log.find(session, principal, run_id)
    return await log.detail(session, principal, run, seen=seen, oversees=oversees)


@router.post(
    "/agent-runs/{run_id}/stop",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(404),
)
async def stop_workspace_agent_run(
    run_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> None:
    """Stop a run at once (who oversees the agent): it writes nothing from then on."""
    run, _, oversees = await log.find(session, principal, run_id)
    if not oversees:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "agent_run.cannot_stop",
            "Only an admin or who looks after the agent can stop a run",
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
    run, seen, oversees = await log.find(session, principal, run_id)
    return await log.detail(session, principal, run, seen=seen, oversees=oversees)
