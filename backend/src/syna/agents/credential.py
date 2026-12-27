"""The access one run of an agent has, and how it ends.

A run works with a token of the person behind the agent, made for that run alone: nobody ever
sees its value, it is left out of their tokens and it expires with the run. It is
narrowed to the projects and level of the agent and, when a person asked for the run, to
what that person reaches too. Everything that checks a token therefore checks the run: the
person removed or suspended, their role or clearance lowered, a project closed to them. What
it reaches beyond projects is narrower than theirs (``permissions.audiences_reached``).

The agents of who does not administer the workspace read only the projects where that person
writes, and together spend at most what the workspace gives each of them
(:func:`person_limit`).

Deleting the token ends the run at once: a write already waiting for its last check is
refused with it, and one that passed it is finished first. It happens in the change that takes
something the run uses away from who asked for it, and by itself when that comes to its end.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions
from syna.agents.models import Agent, AgentRun
from syna.agents.schemas import RunReason
from syna.auth.models import PersonalAccessToken, User
from syna.auth.principal import Principal, principal_of_token, principal_of_user
from syna.auth.token_locks import lock_tokens_for_change
from syna.permissions import Action, ProjectAccess, Role, WorkspaceAccess
from syna.security import PAT_PREFIX, hash_token, new_token
from syna.workspaces.models import ProjectMember, Workspace, WorkspaceMember
from syna.workspaces.settings import get_settings


class Refused(Exception):
    """Why a run cannot start. ``pauses``: the agent stops starting by itself too."""

    def __init__(self, reason: RunReason, *, pauses: str | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.pauses = pauses


@dataclass(frozen=True, slots=True)
class Reach:
    """Where a run reads and writes, resolved when it starts."""

    sponsor_id: uuid.UUID
    read: tuple[uuid.UUID, ...]
    write: frozenset[uuid.UUID]
    max_level_rank: int


async def _projects(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID
) -> dict[uuid.UUID, ProjectAccess]:
    found = await permissions.list_project_access(session, principal, workspace_id=workspace_id)
    return {access.project_id: access for access in found}


def _editors(accesses: dict[uuid.UUID, ProjectAccess]) -> set[uuid.UUID]:
    return {key for key, access in accesses.items() if access.role.at_least(Role.EDITOR)}


async def may_run(session: AsyncSession, user_id: uuid.UUID, workspace_id: uuid.UUID) -> bool:
    """Whether agents may work here with the access of this person: they may have agents
    (``Action.CREATE_AGENTS``), or could when these were left going."""
    access = await _access(session, user_id, workspace_id)
    return access is not None and await permissions.is_allowed(
        session, access, Action.CREATE_AGENTS, kept=True
    )


async def _access(
    session: AsyncSession, user_id: uuid.UUID, workspace_id: uuid.UUID
) -> WorkspaceAccess | None:
    principal = await principal_of_user(session, user_id)
    return await permissions.get_workspace_access(session, principal, workspace_id)


async def person_limit(
    session: AsyncSession, user_id: uuid.UUID, workspace_id: uuid.UUID
) -> int | None:
    """The dollars all the agents of a person may spend here in a month; None for who
    administers the workspace."""
    access = await _access(session, user_id, workspace_id)
    if access is not None and access.role.at_least(Role.ADMIN):
        return None
    workspace = await session.get_one(Workspace, workspace_id, populate_existing=True)
    return get_settings(workspace).agents_monthly_usd


async def open_to_agents(
    session: AsyncSession, principal: Principal, access: WorkspaceAccess
) -> dict[uuid.UUID, ProjectAccess]:
    """The projects the agents of a person may work in."""
    found = await _projects(session, principal, access.workspace_id)
    if access.role.at_least(Role.ADMIN):
        return found
    return {key: found[key] for key in _editors(found)}


async def reach_of(session: AsyncSession, agent: Agent, asked_by_id: uuid.UUID | None) -> Reach:
    """What a run of ``agent`` reaches now; :class:`Refused` when it may not run."""
    sponsor = await session.get(User, agent.sponsor_id) if agent.sponsor_id else None
    if sponsor is None or not sponsor.is_active:
        raise Refused("access_changed", pauses="admin_lost")
    principal = await principal_of_user(session, sponsor.id)
    if not await may_run(session, sponsor.id, agent.workspace_id):
        raise Refused("access_changed", pauses="admin_lost")
    access = await permissions.require_workspace_access(session, principal, agent.workspace_id)
    accesses = await open_to_agents(session, principal, access)
    read = [project_id for project_id in agent.read_project_ids if project_id in accesses]
    if not read:
        raise Refused("access_changed", pauses="access_lost")
    write = set(agent.write_project_ids) & set(read) & _editors(accesses)
    level = min([agent.max_level_rank, *(accesses[key].clearance_rank for key in read)])
    if asked_by_id is not None and asked_by_id != sponsor.id:
        asker = await principal_of_user(session, asked_by_id)
        theirs = await _projects(session, asker, agent.workspace_id)
        read = [project_id for project_id in read if project_id in theirs]
        if not read:
            raise Refused("no_access")
        write &= _editors(theirs)
        level = min([level, *(theirs[key].clearance_rank for key in read)])
    return Reach(sponsor.id, tuple(read), frozenset(write), level)


async def _lasts_until(
    session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID, reach: Reach
) -> datetime | None:
    """When something the run uses of the access of who asked for it comes to its end."""
    ends = await session.scalars(
        select(WorkspaceMember.valid_until)
        .where(WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.user_id == user_id)
        .union_all(
            select(ProjectMember.valid_until).where(
                ProjectMember.user_id == user_id, ProjectMember.project_id.in_(reach.read)
            )
        )
    )
    return min((end for end in ends if end is not None), default=None)


async def issue(
    session: AsyncSession,
    agent: Agent,
    run: AgentRun,
    reach: Reach,
    *,
    name: str,
    lasts: timedelta,
) -> Principal:
    """The credential of the run, stored with it; the caller commits."""
    await session.execute(
        select(User.id).where(User.id == reach.sponsor_id).with_for_update(read=True)
    )
    expires_at = datetime.now(UTC) + lasts
    if run.asked_by_id is not None and (
        end := await _lasts_until(session, agent.workspace_id, run.asked_by_id, reach)
    ):
        expires_at = min(expires_at, end)
    token = PersonalAccessToken(
        user_id=reach.sponsor_id,
        name=name,
        # The value is dropped here: nobody can call with it.
        token_hash=hash_token(new_token(PAT_PREFIX)),
        workspace_id=agent.workspace_id,
        read_only=False,
        expires_at=expires_at,
        project_ids=sorted(reach.read),
        max_level_rank=reach.max_level_rank,
        include_conversations="conversations" in agent.abilities,
    )
    session.add(token)
    await session.flush()
    run.token_id = token.id
    await session.flush()
    principal = await principal_of_token(session, token.id)
    if principal is None:
        raise Refused("access_changed", pauses="admin_lost")
    return principal


async def revoke(session: AsyncSession, run_ids: list[uuid.UUID]) -> None:
    """End the credentials of these runs: waits for a write past its last check, and refuses
    the others. The caller commits."""
    tokens = await lock_tokens_for_change(
        session,
        select(PersonalAccessToken).where(
            PersonalAccessToken.id.in_(
                select(AgentRun.token_id).where(
                    AgentRun.id.in_(run_ids), AgentRun.token_id.is_not(None)
                )
            )
        ),
    )
    for token in tokens:
        await session.delete(token)
    await session.flush()
    await session.execute(
        update(AgentRun)
        .where(AgentRun.id.in_(run_ids))
        .values(token_id=None)
        .execution_options(synchronize_session=False)
    )


async def _follow_access(session: AsyncSession, event: events.Event) -> None:
    """End the runs asked for by people who reach less now, and those of the agents of such
    people, in the change itself. What they
    may still write is compared with all the agent writes: in doubt the run stops."""
    if event.action == "access.settled":
        people = event.payload["access_user_ids"]
    else:
        people = [uuid.UUID(str(event.target_id))]
    going = select(AgentRun, Agent, PersonalAccessToken).where(
        AgentRun.agent_id == Agent.id,
        AgentRun.token_id == PersonalAccessToken.id,
        or_(AgentRun.asked_by_id.in_(people), Agent.sponsor_id.in_(people)),
    )
    if event.workspace_id is not None:
        going = going.where(AgentRun.workspace_id == event.workspace_id)
    lost = []
    for run, agent, token in (await session.execute(going)).all():
        read = set(token.project_ids or ())
        try:
            alone = await reach_of(session, agent, None)
            now = await reach_of(session, agent, run.asked_by_id)
        except Refused:
            lost.append(run.id)
            continue
        if (
            not read <= set(now.read)
            or not alone.write & read <= now.write
            or now.max_level_rank < (token.max_level_rank or 0)
        ):
            lost.append(run.id)
    if lost:
        await revoke(session, lost)


events.subscribe(_follow_access, actions=["access.settled", "member.remove", "user.deactivate"])
