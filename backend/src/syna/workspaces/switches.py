"""What happens to what people already made when a workspace no longer lets them make it.

Who may do what is in the settings (``syna.workspaces.settings``) and checked by
``permissions.ensure_may`` and ``permissions.may``. Restricting it either stops what the
people who may not any more have going, or leaves it going (``WorkspaceSettings.kept``, by
person): it still takes everything else it took, and starting or changing it takes the right.
Applications never go on.
"""

import uuid
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.workspaces.models import Action, Workspace, WorkspaceMember
from syna.workspaces.settings import WorkspaceSettings

# What each of the people who may do it has going: the id of the thing, and the person.
type Going = dict[Action, dict[Any, uuid.UUID]]


class Stopping(BaseModel):
    """What stops, or can be left, when an action is restricted."""

    action: Action
    people: int
    # For applications, the people whose applications stop.
    things: int


def kept_people(workspace: Workspace, action: Action) -> set[uuid.UUID]:
    kept = (workspace.settings.get("kept") or {}).get(action.value, ())
    return {uuid.UUID(user_id) for user_id in kept}


def changed_actions(changes: Mapping[str, dict[str, Any]]) -> list[Action]:
    """The actions a change of the settings (``workspace.change_settings``) is about."""
    groups = changes.get("allowed_groups") or {"from": {}, "to": {}}
    return [
        action
        for action in Action
        if action.value in changes or groups["from"].get(action) != groups["to"].get(action)
    ]


async def going(
    session: AsyncSession, workspace: Workspace, changes: Mapping[str, dict[str, Any]]
) -> Going:
    """What is going now of the actions these changes of the settings are about."""
    return {
        action: await _going(session, workspace.id, action) for action in changed_actions(changes)
    }


async def stopping(session: AsyncSession, workspace_id: uuid.UUID, before: Going) -> Going:
    """What of ``before`` may no longer go, with the settings as they are now."""
    stopped: Going = {}
    for action, things in before.items():
        if things:
            still = await _going(session, workspace_id, action)
            stopped[action] = {key: things[key] for key in things.keys() - still.keys()}
    return stopped


async def settle(
    session: AsyncSession,
    workspace: Workspace,
    updated: WorkspaceSettings,
    before: Going,
    *,
    keep: bool,
) -> WorkspaceSettings:
    """Leave going what of ``before`` the new settings stop, when ``keep``."""
    # What was left going by an earlier choice is chosen again with this one.
    updated.kept = {action: ids for action, ids in updated.kept.items() if action not in before}
    workspace.settings = updated.model_dump(mode="json")
    await session.flush()
    if keep:
        stopped = await stopping(session, workspace.id, before)
        for action, things in stopped.items():
            if things and action is not Action.CONNECT_APPS:
                updated.kept[action] = sorted(set(things.values()))
        workspace.settings = updated.model_dump(mode="json")
        await session.flush()
    return updated


def counted(stopped: Going) -> list[Stopping]:
    return [
        Stopping(action=action, people=len(set(things.values())), things=len(things))
        for action, things in stopped.items()
        if things
    ]


async def _going(
    session: AsyncSession, workspace_id: uuid.UUID, action: Action
) -> dict[Any, uuid.UUID]:
    match action:
        case Action.PUBLISH:
            return await _published(session, workspace_id)
        case Action.PERSONAL_SOURCES:
            return await _sources(session, workspace_id)
        case Action.CREATE_AGENTS:
            return await _agents(session, workspace_id)
        case Action.CONNECT_APPS:
            return await _apps(session, workspace_id)
        case Action.CREATE_PROJECTS | Action.EXPORT | Action.GUESTS:
            # What was done stays: projects, files, and guests in their conversations.
            return {}


async def _published(session: AsyncSession, workspace_id: uuid.UUID) -> dict[Any, uuid.UUID]:
    from syna.databases.models import DatabaseForm, DatabaseView
    from syna.pages.models import Page
    from syna.sharing.content import publishing_access
    from syna.sharing.models import PublicLink, PublicLinkStatus
    from syna.sites.models import PublicSite
    from syna.workspaces.models import Project

    found: dict[Any, uuid.UUID] = {}
    for kind, stmt in (
        (
            "link",
            select(PublicLink.id, PublicLink.confirmed_by_id).where(
                PublicLink.workspace_id == workspace_id,
                PublicLink.status == PublicLinkStatus.ACTIVE,
                publishing_access(
                    workspace_id,
                    PublicLink.project_id,
                    PublicLink.confirmed_by_id,
                    PublicLink.level_rank,
                ),
            ),
        ),
        (
            "site",
            select(PublicSite.id, PublicSite.confirmed_by_id)
            .join(Project, Project.id == PublicSite.project_id)
            .where(
                Project.workspace_id == workspace_id,
                PublicSite.published_at.is_not(None),
                publishing_access(
                    workspace_id,
                    PublicSite.project_id,
                    PublicSite.confirmed_by_id,
                    PublicSite.level_rank,
                ),
            ),
        ),
        (
            "form",
            select(DatabaseForm.id, DatabaseForm.confirmed_by_id)
            .join(DatabaseView, DatabaseView.id == DatabaseForm.id)
            .join(Page, Page.id == DatabaseView.database_id)
            .where(
                Page.workspace_id == workspace_id,
                Page.trashed_at.is_(None),
                DatabaseForm.confirmed_digest.is_not(None),
                publishing_access(
                    workspace_id, Page.project_id, DatabaseForm.confirmed_by_id, Page.level_rank
                ),
            ),
        ),
    ):
        found |= {(kind, thing): user_id for thing, user_id in await session.execute(stmt)}
    return found


async def _sources(session: AsyncSession, workspace_id: uuid.UUID) -> dict[Any, uuid.UUID]:
    from syna.connections import engine
    from syna.connections.models import Connection, ConnectionState

    connections = await session.scalars(
        select(Connection).where(
            Connection.workspace_id == workspace_id,
            Connection.owner_id.is_not(None),
            Connection.state.in_((ConnectionState.ACTIVE, ConnectionState.ERROR)),
        )
    )
    return {
        connection.id: connection.owner_id
        for connection in connections.all()
        if connection.owner_id and await engine.owner_problem(session, connection) is None
    }


async def _agents(session: AsyncSession, workspace_id: uuid.UUID) -> dict[Any, uuid.UUID]:
    from syna.agents import credential
    from syna.agents.models import Agent

    agents = await session.scalars(
        select(Agent).where(
            Agent.workspace_id == workspace_id, Agent.enabled, Agent.sponsor_id.is_not(None)
        )
    )
    return {
        agent.id: agent.sponsor_id
        for agent in agents.all()
        if agent.sponsor_id and await credential.may_run(session, agent.sponsor_id, workspace_id)
    }


async def _apps(session: AsyncSession, workspace_id: uuid.UUID) -> dict[Any, uuid.UUID]:
    """The people with a token that reaches the workspace, those of the runs of agents aside."""
    from syna.agents.models import AgentRun
    from syna.auth.models import PersonalAccessToken

    people = await session.scalars(
        select(WorkspaceMember.user_id).where(
            permissions.HAS_ACCESS,
            WorkspaceMember.workspace_id == workspace_id,
            permissions.may(
                Action.CONNECT_APPS, workspace_id, WorkspaceMember.user_id, WorkspaceMember.role
            ),
            select(PersonalAccessToken.id)
            .where(
                PersonalAccessToken.user_id == WorkspaceMember.user_id,
                or_(
                    PersonalAccessToken.workspace_id.is_(None),
                    PersonalAccessToken.workspace_id == workspace_id,
                ),
                or_(
                    PersonalAccessToken.expires_at.is_(None),
                    PersonalAccessToken.expires_at > func.now(),
                ),
                PersonalAccessToken.id.not_in(
                    select(AgentRun.token_id).where(AgentRun.token_id.is_not(None))
                ),
            )
            .exists(),
        )
    )
    return {user_id: user_id for user_id in people}
