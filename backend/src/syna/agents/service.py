"""Setting up agents: who may, what they may be given, and who sees them."""

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions
from syna.agents import credential, triggers
from syna.agents.credential import may_run
from syna.agents.models import Agent, AgentPersonSpending, AgentRun
from syna.agents.runner import models_of, spent_this_month, this_month, unavailable
from syna.agents.schemas import (
    AgentCosts,
    AgentCreate,
    AgentDetail,
    AgentList,
    AgentNamed,
    AgentOut,
    AgentSave,
    AgentSchedule,
    AgentSetup,
    Unavailable,
)
from syna.agents.templates import KEYS
from syna.auth.models import User
from syna.databases.access import get_database
from syna.errors import ApiError
from syna.mail import language_of
from syna.messaging import bots
from syna.messaging.integration_models import Bot
from syna.messaging.integration_schemas import BotCreate, BotUpdate
from syna.pages import service as pages
from syna.permissions import Action, Duty, Principal, Role, WorkspaceAccess
from syna.workspaces import hold
from syna.workspaces.models import ConfidentialityLevel, Project
from syna.workspaces.switches import changed_actions

# Agents one workspace may have, and one person who does not administer it.
MAX_AGENTS = 50
MAX_OF_ONE = 10


def _not_found() -> ApiError:
    return ApiError(status.HTTP_404_NOT_FOUND, "agent.not_found", "Agent not found")


def _refused(code: str, message: str) -> ApiError:
    return ApiError(status.HTTP_422_UNPROCESSABLE_CONTENT, code, message)


async def list_agents(session: AsyncSession, workspace_id: uuid.UUID) -> list[tuple[Agent, Bot]]:
    rows = await session.execute(
        select(Agent, Bot)
        .join(Bot, Bot.id == Agent.bot_id)
        .where(Agent.workspace_id == workspace_id)
        .order_by(Bot.name, Agent.id)
        .execution_options(populate_existing=True)
    )
    return [(row.Agent, row.Bot) for row in rows]


async def get_agent(
    session: AsyncSession,
    principal: Principal,
    agent_id: uuid.UUID,
    *,
    manage: bool = False,
    lock: bool = False,
) -> tuple[Agent, Bot, WorkspaceAccess]:
    """The agent, for a member of its workspace, or with ``manage`` for who may change it:
    404 for who is not in the workspace."""
    stmt = select(Agent).where(Agent.id == agent_id).execution_options(populate_existing=True)
    agent = await session.scalar(stmt.with_for_update() if lock else stmt)
    access = (
        await permissions.get_workspace_access(session, principal, agent.workspace_id)
        if agent
        else None
    )
    if agent is None or access is None:
        raise _not_found()
    if manage:
        await ensure_may_manage(session, access, agent)
    return agent, await session.get_one(Bot, agent.bot_id), access


async def may_manage(session: AsyncSession, access: WorkspaceAccess, agent: Agent) -> bool:
    """Admins manage every agent, and who may have agents those that work with their access."""
    return access.role.at_least(Role.ADMIN) or (
        agent.sponsor_id == access.user_id
        and await permissions.is_allowed(session, access, Action.CREATE_AGENTS)
    )


async def ensure_may_manage(session: AsyncSession, access: WorkspaceAccess, agent: Agent) -> None:
    if not await may_manage(session, access, agent):
        permissions.ensure_role(access, Role.ADMIN)


async def may_oversee(session: AsyncSession, access: WorkspaceAccess, agent: Agent) -> bool:
    """Who sees that it runs and what it costs, stops it and limits what it spends."""
    return permissions.has_duty(access, Duty.AI) or await may_manage(session, access, agent)


async def last_runs(session: AsyncSession, agent_ids: list[uuid.UUID]) -> dict[uuid.UUID, datetime]:
    rows = await session.execute(
        select(AgentRun.agent_id, func.max(AgentRun.started_at))
        .where(AgentRun.agent_id.in_(agent_ids), AgentRun.started_at.is_not(None))
        .group_by(AgentRun.agent_id)
    )
    return dict(row._tuple() for row in rows)


def agent_out(
    agent: Agent, bot: Bot, last_run_at: datetime | None, unavailable: Unavailable | None = None
) -> AgentOut:
    return AgentOut(
        id=agent.id,
        bot_id=bot.id,
        user_id=agent.user_id,
        name=bot.name,
        description=bot.description,
        avatar=bot.avatar,
        enabled=agent.enabled,
        pause_reason=agent.pause_reason,  # type: ignore[arg-type]
        on_mention=agent.on_mention,
        last_run_at=last_run_at,
        unavailable=unavailable,
    )


async def shown_agents(session: AsyncSession, access: WorkspaceAccess) -> AgentList:
    """The agents as a member sees them: those that cannot run are for who oversees them."""
    may_create = await permissions.is_allowed(session, access, Action.CREATE_AGENTS)
    admin = may_create or permissions.has_duty(access, Duty.AI)
    why = {
        entry.model: entry.unavailable for entry in await models_of(session, access.workspace_id)
    }
    found = await list_agents(session, access.workspace_id)
    last = await last_runs(session, [agent.id for agent, _ in found])
    return AgentList(
        agents=[
            agent_out(agent, bot, last.get(agent.id), why[agent.model])
            for agent, bot in found
            if admin or why[agent.model] is None
        ],
        can_manage=may_create,
        yours=await _of_person(session, access) if may_create else None,
        unavailable=why["chat"] if admin and all(why.values()) else None,
    )


async def detail(
    session: AsyncSession, principal: Principal, agent: Agent, bot: Bot, access: WorkspaceAccess
) -> AgentDetail:
    shown = agent_out(agent, bot, (await last_runs(session, [agent.id])).get(agent.id))
    oversees = await may_oversee(session, access, agent)
    if not await may_manage(session, access, agent):
        return AgentDetail(
            **shown.model_dump(),
            can_manage=False,
            costs=await _costs(session, agent) if oversees else None,
        )
    models = await models_of(session, agent.workspace_id)
    shown.unavailable = next(entry.unavailable for entry in models if entry.model == agent.model)
    # An admin is told only of the projects they reach themselves.
    reached = {
        found.project_id
        for found in await permissions.list_project_access(
            session, principal, workspace_id=agent.workspace_id
        )
    }
    projects = await session.execute(
        select(Project.id, Project.name)
        .where(Project.id.in_(set(agent.read_project_ids) & reached))
        .order_by(func.lower(Project.name), Project.id)
    )
    named = [AgentNamed(id=row.id, name=row.name) for row in projects]
    sponsor = await session.get(User, agent.sponsor_id) if agent.sponsor_id else None
    event = agent.event
    if event is not None and not await _event_reached(session, principal, event, reached):
        event = None
    return AgentDetail(
        **shown.model_dump(),
        can_manage=True,
        costs=await _costs(session, agent),
        setup=AgentSetup(
            instructions=agent.instructions,
            template=agent.template,
            sponsor=AgentNamed(id=sponsor.id, name=sponsor.name) if sponsor else None,
            read_projects=named,
            write_project_ids=[i for i in agent.write_project_ids if i in reached],
            hidden_projects=len(agent.read_project_ids) - len(named),
            max_level_rank=agent.max_level_rank,
            abilities=agent.abilities,  # type: ignore[arg-type]
            schedule=AgentSchedule.model_validate(agent.schedule) if agent.schedule else None,
            event=event,  # type: ignore[arg-type]
            model=agent.model,  # type: ignore[arg-type]
            models=models,
            monthly_budget_usd=agent.monthly_budget_usd,
            spent_this_month_usd=await spent_this_month(session, agent.id),
            max_actions=agent.max_actions,
            next_run_at=agent.next_run_at,
        ),
    )


async def _costs(session: AsyncSession, agent: Agent) -> AgentCosts:
    return AgentCosts(
        monthly_budget_usd=agent.monthly_budget_usd,
        spent_this_month_usd=await spent_this_month(session, agent.id),
    )


async def _of_person(session: AsyncSession, access: WorkspaceAccess) -> AgentCosts | None:
    """What the agents of the caller may spend together and have spent, where it is limited."""
    limit = await credential.person_limit(session, access.user_id, access.workspace_id)
    if limit is None:
        return None
    spent = await session.scalar(
        select(AgentPersonSpending.cost_usd).where(
            AgentPersonSpending.workspace_id == access.workspace_id,
            AgentPersonSpending.user_id == access.user_id,
            AgentPersonSpending.month == this_month(),
        )
    )
    return AgentCosts(monthly_budget_usd=Decimal(limit), spent_this_month_usd=spent or Decimal(0))


async def _event_reached(
    session: AsyncSession,
    principal: Principal,
    event: dict[str, Any],
    project_ids: set[uuid.UUID],
) -> bool:
    """Whether what the agent listens to is in one of these projects and the admin reads it."""
    if project_id := event.get("project_id"):
        return uuid.UUID(project_id) in project_ids
    try:
        if page_id := event.get("page_id"):
            page = (await pages.get_page(session, principal, uuid.UUID(page_id))).page
        else:
            page = (await get_database(session, principal, uuid.UUID(event["database_id"]))).page
    except ApiError:
        return False
    return page.project_id in project_ids and page.audience_id is None


async def _validated(
    session: AsyncSession,
    principal: Principal,
    access: WorkspaceAccess,
    payload: AgentSave,
    model: str,
) -> None:
    """Refuse what the caller does not reach themselves: an agent never has more; and a change
    from ``model`` to one it could not work with."""
    workspace_id = access.workspace_id
    if payload.model not in (None, model):
        models = await models_of(session, workspace_id)
        reason = next(entry.unavailable for entry in models if entry.model == payload.model)
        if reason in ("no_model", "no_tools"):
            raise _refused(
                "agent.model_unavailable", "The model is not configured, or takes no tools"
            )
    accesses = await credential.open_to_agents(session, principal, access)
    if not set(payload.read_project_ids) <= accesses.keys():
        raise _refused("agent.project_not_reached", "You do not have access to every project")
    if not all(
        accesses[project_id].role.at_least(Role.EDITOR) for project_id in payload.write_project_ids
    ):
        raise _refused("agent.project_not_editable", "You cannot write in every project chosen")
    known = await session.scalar(
        select(ConfidentialityLevel.rank).where(
            ConfidentialityLevel.workspace_id == workspace_id,
            ConfidentialityLevel.rank == payload.max_level_rank,
        )
    )
    highest = max(accesses[project_id].clearance_rank for project_id in payload.read_project_ids)
    if known is None or payload.max_level_rank > highest:
        raise _refused("agent.level_above", "The level is above what you may read")
    if payload.event is not None and not await _event_reached(
        session,
        principal,
        payload.event.model_dump(mode="json"),
        set(payload.read_project_ids),
    ):
        raise _refused(
            "agent.event_not_reached", "What starts the agent must be in a project it reads"
        )


def _apply(agent: Agent, principal: Principal, payload: AgentSave) -> list[str]:
    """The names of what changed. Whoever saves becomes the person behind the agent."""
    values: dict[str, Any] = {
        "instructions": payload.instructions,
        "read_project_ids": payload.read_project_ids,
        "write_project_ids": payload.write_project_ids,
        "max_level_rank": payload.max_level_rank,
        "abilities": list(payload.abilities),
        "schedule": payload.schedule.model_dump(mode="json") if payload.schedule else None,
        "event": payload.event.model_dump(mode="json") if payload.event else None,
        "on_mention": payload.on_mention,
        "model": payload.model or agent.model,
        "monthly_budget_usd": payload.monthly_budget_usd,
        "max_actions": payload.max_actions,
        "sponsor_id": principal.user_id,
    }
    changed = [name for name, value in values.items() if getattr(agent, name) != value]
    for name in changed:
        setattr(agent, name, values[name])
    return changed


def _schedule(agent: Agent) -> None:
    agent.next_run_at = (
        AgentSchedule.model_validate(agent.schedule).next_after(datetime.now(UTC))
        if agent.enabled and agent.schedule
        else None
    )


async def _emit(session: AsyncSession, action: str, agent: Agent, **metadata: object) -> None:
    bot = await session.get_one(Bot, agent.bot_id)
    await events.emit(
        session,
        action,
        workspace_id=agent.workspace_id,
        target_type="agent",
        target_id=agent.id,
        metadata={"name": bot.name, **metadata},
    )


async def create(
    session: AsyncSession, principal: Principal, access: WorkspaceAccess, payload: AgentCreate
) -> tuple[Agent, Bot]:
    """A new agent, off until it is turned on."""
    permissions.ensure_browser_session(principal)
    await permissions.ensure_may(session, access, Action.CREATE_AGENTS)
    if payload.template is not None and payload.template not in KEYS:
        raise _refused("agent.unknown_template", "There is no such example")
    await _validated(session, principal, access, payload, "chat")
    # One at a time in a workspace: who counts sees the agents made just before.
    key = f"agents:{access.workspace_id}"
    await session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0))))
    count, mine = (
        await session.execute(
            select(func.count(), func.count().filter(Agent.sponsor_id == principal.user_id)).where(
                Agent.workspace_id == access.workspace_id
            )
        )
    ).one()
    admin = access.role.at_least(Role.ADMIN)
    if count >= MAX_AGENTS or (not admin and mine >= MAX_OF_ONE):
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "agent.too_many",
            "There are too many agents",
            params={"max": MAX_AGENTS if count >= MAX_AGENTS else MAX_OF_ONE},
        )
    bot = await bots.create_bot(
        session,
        access,
        BotCreate(name=payload.name, description=payload.description, avatar=payload.avatar),
    )
    agent = Agent(
        workspace_id=access.workspace_id,
        bot_id=bot.id,
        user_id=bot.user_id,
        template=payload.template,
        language=payload.language
        or language_of((await session.get_one(User, principal.user_id)).language),
        enabled=False,
        model="chat",
    )
    _apply(agent, principal, payload)
    session.add(agent)
    await session.flush()
    await _emit(
        session,
        "agent.create",
        agent,
        template=payload.template,
        write_projects=len(agent.write_project_ids),
        abilities=agent.abilities,
        model=agent.model,
    )
    return agent, bot


async def save(
    session: AsyncSession,
    principal: Principal,
    access: WorkspaceAccess,
    agent: Agent,
    bot: Bot,
    payload: AgentSave,
) -> None:
    """Change an agent. A run going on with what it was before is stopped."""
    permissions.ensure_browser_session(principal)
    await _validated(session, principal, access, payload, agent.model)
    await bots.update_bot(
        session,
        bot,
        BotUpdate(name=payload.name, description=payload.description, avatar=payload.avatar),
    )
    before = agent.model
    changed = _apply(agent, principal, payload)
    if not changed:
        return
    _schedule(agent)
    await session.flush()
    await triggers.stop_agent(session, agent.id)
    model = {"model": {"from": before, "to": agent.model}} if "model" in changed else {}
    await _emit(session, "agent.update", agent, changed=changed, **model)


async def set_enabled(
    session: AsyncSession,
    principal: Principal,
    access: WorkspaceAccess,
    agent: Agent,
    enabled: bool,
) -> None:
    """Turn an agent on or off, stopping it at once. An admin who turns on the agent of
    somebody else leaves it theirs, while they may have agents: it never gains the access of
    the admin in passing."""
    permissions.ensure_browser_session(principal)
    others = agent.sponsor_id is not None and agent.sponsor_id != principal.user_id
    if not enabled and others and agent.pause_reason != "stopped":
        # Also one that is off already: who made it cannot turn it on again.
        agent.pause_reason = "stopped"
    elif enabled == agent.enabled:
        return
    if enabled:
        if agent.pause_reason == "stopped" and not access.role.at_least(Role.ADMIN):
            raise ApiError(
                status.HTTP_403_FORBIDDEN,
                "agent.stopped_by_admin",
                "Somebody who looks after agents stopped this one: ask an admin",
            )
        if (reason := await unavailable(session, agent)) is not None:
            raise ApiError(
                status.HTTP_409_CONFLICT,
                "agent.unavailable",
                "Agents cannot run here now",
                params={"reason": reason},
            )
        if not others or not await _keeps_its_person(session, agent):
            agent.sponsor_id = principal.user_id
        agent.pause_reason = None
    agent.enabled = enabled
    _schedule(agent)
    await session.flush()
    if not enabled:
        await triggers.stop_agent(session, agent.id)
    await _emit(session, "agent.enable" if enabled else "agent.disable", agent)


async def _keeps_its_person(session: AsyncSession, agent: Agent) -> bool:
    assert agent.sponsor_id is not None
    sponsor = await session.get(User, agent.sponsor_id)
    return (
        sponsor is not None
        and sponsor.is_active
        and await may_run(session, sponsor.id, agent.workspace_id)
    )


async def set_budget(
    session: AsyncSession, principal: Principal, agent: Agent, monthly_budget_usd: Decimal
) -> None:
    """The most it may spend in a month: nothing else of it changes, nor who is behind it."""
    permissions.ensure_browser_session(principal)
    before = agent.monthly_budget_usd
    if before == monthly_budget_usd:
        return
    agent.monthly_budget_usd = monthly_budget_usd
    await session.flush()
    await _emit(
        session,
        "agent.change_budget",
        agent,
        **{"from": str(before), "to": str(monthly_budget_usd)},
    )


async def _on_settings(session: AsyncSession, event: events.Event) -> None:
    """The agents of who may no longer have them pause at once, unless they were left going."""
    if Action.CREATE_AGENTS not in changed_actions(event.metadata.get("changes", {})):
        return
    assert event.workspace_id is not None
    for agent, _ in await list_agents(session, event.workspace_id):
        if (
            agent.enabled
            and agent.sponsor_id is not None
            and not await may_run(session, agent.sponsor_id, agent.workspace_id)
        ):
            agent.enabled, agent.pause_reason, agent.next_run_at = False, "admin_lost", None
            await session.flush()
            await triggers.stop_agent(session, agent.id)
            await _emit(session, "agent.pause", agent, reason="admin_lost")


events.subscribe(_on_settings, actions=["workspace.change_settings"])


async def delete(session: AsyncSession, principal: Principal, agent: Agent, bot: Bot) -> None:
    """Remove an agent with its log. What it wrote stays, under its name."""
    permissions.ensure_browser_session(principal)
    await hold.ensure_not_held(session, agent.workspace_id)
    await triggers.stop_agent(session, agent.id)
    await _emit(session, "agent.delete", agent)
    await session.delete(agent)
    await session.flush()
    # Its account signs what it posted: kept, out of use, and its name free again.
    await bots.update_bot(
        session, bot, BotUpdate(name=f"{bot.name[:60]} ({datetime.now(UTC):%Y-%m-%d %H:%M})")
    )
    await bots.retire_agent(session, principal, bot)
