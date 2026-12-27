"""What happens to what people already made when a workspace no longer lets them make it.

Who may do what is in the settings (``syna.workspaces.settings``) and checked by
``permissions.ensure_may`` and ``permissions.may``. Restricting it either stops what the
people who may not any more have going, or leaves it going (``WorkspaceSettings.kept``, by
person): it still takes everything else it took, and starting or changing it takes the right.
Applications never go on.

What stops, stops for good, whatever the settings say later: who has it turns it on again.
Applications aside, whose access works again when it is allowed again.
"""

import uuid
from collections.abc import Callable, Mapping
from typing import Any

from pydantic import BaseModel
from sqlalchemy import ColumnElement, and_, case, func, literal, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna import permissions
from syna.workspaces.models import (
    Action,
    Project,
    ProjectMember,
    Role,
    Workspace,
    WorkspaceMember,
)
from syna.workspaces.settings import WorkspaceSettings, get_settings

# What each of the people who may do it has going: the id of the thing, and the person.
type Going = dict[Action, dict[Any, uuid.UUID]]


class Stopping(BaseModel):
    """What stops, or can be left, when an action is restricted."""

    action: Action
    people: int
    # For applications, the people whose applications stop.
    things: int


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
    public: Going,
    *,
    keep: bool,
) -> WorkspaceSettings:
    """Leave going what of ``before`` the new settings stop, when ``keep``, and of what was
    ``public`` (:func:`confirmed`) also what nobody opens now, as in the trash."""
    # What was left going by an earlier choice is chosen again with this one.
    updated.kept = {action: ids for action, ids in updated.kept.items() if action not in before}
    workspace.settings = updated.model_dump(mode="json")
    await session.flush()
    if keep:
        stopped = await stopping(session, workspace.id, before)
        stopped |= await stopping_public(session, workspace, public, keep=True)
        for action, things in stopped.items():
            if things and action is not Action.CONNECT_APPS:
                updated.kept[action] = sorted({user_id for user_id in things.values() if user_id})
        workspace.settings = updated.model_dump(mode="json")
        await session.flush()
    return updated


async def stopping_public(
    session: AsyncSession, workspace: Workspace, public: Going, *, keep: bool = False
) -> Going:
    """What stops for good of what was ``public`` (:func:`confirmed`), with the settings as they
    are now. With nothing public any more, also what its people could not have open already,
    which with ``keep`` stays as it is."""
    if Action.PUBLISH not in public:
        return {}
    was = public[Action.PUBLISH]
    if not keep and get_settings(workspace).public_links == "off":
        was = await _published(session, workspace.id, _any)
    now = await _published(session, workspace.id, _let_publish)
    return {Action.PUBLISH: {key: was[key] for key in was.keys() - now.keys()}}


async def ended(
    session: AsyncSession, workspace: Workspace, before: Going, public: Going, *, keep: bool
) -> dict[str, list[uuid.UUID]]:
    """What stops for good, by kind, once the settings are changed: of what was going, and of
    what was ``public`` (:func:`confirmed`) also what nobody opens now, as in the trash."""
    found: dict[str, list[uuid.UUID]] = {}
    for things in (await stopping_public(session, workspace, public, keep=keep)).values():
        for kind, thing in sorted(things):
            found.setdefault(kind, []).append(thing)
    if sources := before.get(Action.PERSONAL_SOURCES):
        found["source"] = sorted(sources.keys() - await _sources(session, workspace.id))
    return found


async def confirmed(session: AsyncSession, workspace_id: uuid.UUID, before: Going) -> Going:
    """When who may publish changes, what is published by whom the settings let."""
    if Action.PUBLISH not in before:
        return {}
    return {Action.PUBLISH: await _published(session, workspace_id, _let_publish)}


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
            from syna.sharing.content import publishing_access

            return await _published(session, workspace_id, publishing_access, in_trash=False)
        case Action.PERSONAL_SOURCES:
            return await _sources(session, workspace_id)
        case Action.CREATE_AGENTS:
            return await _agents(session, workspace_id)
        case Action.CONNECT_APPS:
            return await _apps(session, workspace_id)
        case Action.CREATE_PROJECTS | Action.EXPORT | Action.GUESTS:
            # What was done stays: projects, files, and guests in their conversations.
            return {}


def _any(workspace_id, project_id, user_id, level_rank) -> ColumnElement[bool]:
    return true()


def _let_publish(workspace_id, project_id, user_id, level_rank) -> ColumnElement[bool]:
    """Whether the settings let the person publish in the project, also where they do not now
    for another reason: a project in the trash, a person suspended, or who only reads by now."""
    member, place = aliased(WorkspaceMember), aliased(ProjectMember)
    role = (
        select(
            case(
                (member.role.in_((Role.OWNER, Role.ADMIN)), member.role),
                (place.role == Role.ADMIN, place.role),
                else_=literal(Role.EDITOR, member.role.type),
            )
        )
        .outerjoin(place, and_(place.project_id == project_id, place.user_id == member.user_id))
        .where(member.workspace_id == workspace_id, member.user_id == user_id)
        .correlate_except(member, place)
        .scalar_subquery()
    )
    role = func.coalesce(role, literal(Role.EDITOR, member.role.type))
    return permissions.may(Action.PUBLISH, workspace_id, user_id, role, kept=True)


async def _published(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    counts: Callable[..., ColumnElement[bool]],
    *,
    in_trash: bool = True,
) -> dict[Any, uuid.UUID]:
    """The links, sites and forms on the web that count, of who confirmed them."""
    from syna.databases.models import DatabaseForm, DatabaseView
    from syna.pages.models import Page
    from syna.sharing.models import PublicLink, PublicLinkStatus
    from syna.sites.models import PublicSite

    found: dict[Any, uuid.UUID] = {}
    for kind, stmt, project_id, confirmed_by_id, level_rank in (
        (
            "link",
            select(PublicLink.id, PublicLink.confirmed_by_id).where(
                PublicLink.workspace_id == workspace_id,
                PublicLink.status == PublicLinkStatus.ACTIVE,
            ),
            PublicLink.project_id,
            PublicLink.confirmed_by_id,
            PublicLink.level_rank,
        ),
        (
            "site",
            select(PublicSite.id, PublicSite.confirmed_by_id)
            .join(Project, Project.id == PublicSite.project_id)
            .where(Project.workspace_id == workspace_id, PublicSite.published_at.is_not(None)),
            PublicSite.project_id,
            PublicSite.confirmed_by_id,
            PublicSite.level_rank,
        ),
        (
            "form",
            select(DatabaseForm.id, DatabaseForm.confirmed_by_id)
            .join(DatabaseView, DatabaseView.id == DatabaseForm.id)
            .join(Page, Page.id == DatabaseView.database_id)
            .where(
                Page.workspace_id == workspace_id,
                DatabaseForm.confirmed_digest.is_not(None),
                true() if in_trash else Page.trashed_at.is_(None),
            ),
            Page.project_id,
            DatabaseForm.confirmed_by_id,
            Page.level_rank,
        ),
    ):
        stmt = stmt.where(counts(workspace_id, project_id, confirmed_by_id, level_rank))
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
