"""The access one run of an agent has, and how it ends.

A run works with a token of the admin behind the agent, made for that run alone: nobody ever
sees its value, it is left out of the admin's tokens and it expires with the run. It is
narrowed to the projects and level of the agent and, when a person asked for the run, to
what that person reaches too. Everything that checks a token therefore checks the run: the
admin removed or suspended, their role or clearance lowered, a project closed to them. What
it reaches beyond projects is narrower than the admin's (``permissions.audiences_reached``).

Deleting the token ends the run at once: a write already waiting for its last check is
refused with it, and one that passed it is finished first.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.agents.models import Agent, AgentRun
from syna.agents.schemas import RunReason
from syna.auth.models import PersonalAccessToken, User
from syna.auth.principal import Principal, principal_of_token, principal_of_user
from syna.auth.token_locks import lock_tokens_for_change
from syna.permissions import ProjectAccess, Role
from syna.security import PAT_PREFIX, hash_token, new_token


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


async def reach_of(session: AsyncSession, agent: Agent, asked_by_id: uuid.UUID | None) -> Reach:
    """What a run of ``agent`` reaches now; :class:`Refused` when it may not run."""
    sponsor = await session.get(User, agent.sponsor_id) if agent.sponsor_id else None
    if sponsor is None or not sponsor.is_active:
        raise Refused("access_changed", pauses="admin_lost")
    principal = await principal_of_user(session, sponsor.id)
    workspace = await permissions.get_workspace_access(session, principal, agent.workspace_id)
    if workspace is None or not workspace.role.at_least(Role.ADMIN):
        raise Refused("access_changed", pauses="admin_lost")
    accesses = await _projects(session, principal, agent.workspace_id)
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
    token = PersonalAccessToken(
        user_id=reach.sponsor_id,
        name=name,
        # The value is dropped here: nobody can call with it.
        token_hash=hash_token(new_token(PAT_PREFIX)),
        workspace_id=agent.workspace_id,
        read_only=False,
        expires_at=datetime.now(UTC) + lasts,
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
