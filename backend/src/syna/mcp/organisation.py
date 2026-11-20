"""The workspace and project tools of the MCP server: icons, creating and renaming projects.

Each tool does what the workspaces API lets the same token do, through
``syna.workspaces.service`` and its checks: a read-write token and the role that
manages what it changes (an admin of the workspace for its icon and for a new project,
an admin of the project for its icon and its name). Nothing about who can read anything
is offered: a new project gets the visibility, the default level and the fact review
mode a person gets when they create one without choosing, and no tool changes them.
"""

from typing import Annotated

from pydantic import Field, StringConstraints
from sqlalchemy import select

from syna import permissions
from syna.mcp.tools import (
    Arguments,
    Call,
    Id,
    Names,
    Outcome,
    PageIcon,
    _audit_write,
    _with_icon,
    tool,
)
from syna.permissions import Role
from syna.workspaces import service as workspaces
from syna.workspaces.models import FactReviewMode, Project, ProjectVisibility
from syna.workspaces.schemas import ProjectOut

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]

# --- Icons -------------------------------------------------------------------


class SetWorkspaceIcon(Arguments):
    workspace_id: Id
    icon: PageIcon | None = Field(
        default=None, description="A standard emoji such as 🚀. Omit it to remove the icon."
    )


@tool(
    "set_workspace_icon",
    SetWorkspaceIcon,
    target="workspace",
    writes=True,
    description=(
        "Set the icon of a workspace you administer to a standard emoji, or remove it (omit "
        "icon). It shows wherever the workspace is named."
    ),
)
async def set_workspace_icon(call: Call, args: SetWorkspaceIcon) -> Outcome:
    access = await permissions.require_workspace_access(
        call.session, call.principal, args.workspace_id, Role.ADMIN
    )
    workspace = await workspaces.get_workspace(call.session, access.workspace_id)
    await workspaces.update_workspace(
        call.session, workspace, name=None, slug=None, icon=args.icon, icon_set=True
    )
    await _audit_write(
        call, workspace_id=workspace.id, target_type="workspace", target_id=workspace.id
    )
    return Outcome(
        {"workspace": {"id": workspace.id, "name": workspace.name, "icon": workspace.icon}},
        f"{'Set the icon of' if args.icon else 'Removed the icon of'} the workspace: "
        f"{_with_icon(workspace.icon, workspace.name)}",
    )


class SetProjectIcon(Arguments):
    project_id: Id
    icon: PageIcon | None = Field(
        default=None, description="A standard emoji such as 📚. Omit it to remove the icon."
    )


@tool(
    "set_project_icon",
    SetProjectIcon,
    target="project",
    writes=True,
    description=(
        "Set the icon of a project you administer to a standard emoji, or remove it (omit "
        "icon). It shows wherever the project is named."
    ),
)
async def set_project_icon(call: Call, args: SetProjectIcon) -> Outcome:
    access = await permissions.require_project_access(
        call.session, call.principal, args.project_id, Role.ADMIN
    )
    project, _, _ = await workspaces.update_project(
        call.session,
        access,
        name=None,
        visibility=None,
        default_level_rank=None,
        fact_review_mode=None,
        icon=args.icon,
        icon_set=True,
    )
    await _audit_write(
        call, workspace_id=project.workspace_id, target_type="project", target_id=project.id
    )
    return await _project_outcome(
        call,
        project,
        access.role,
        f"{'Set the icon of' if args.icon else 'Removed the icon of'} the project",
    )


async def _project_outcome(call: Call, project: Project, role: Role, action: str) -> Outcome:
    names = await Names.load(call.session, [project.workspace_id], [project.id])
    out = workspaces.project_out(project, role)
    return Outcome(
        {"project": _project_summary(out, names)},
        f"{action}: {names.workspaces.get(project.workspace_id)} / "
        f"{_with_icon(project.icon, project.name)} id={project.id}",
    )


def _project_summary(project: ProjectOut, names: Names) -> dict:
    return {
        "id": project.id,
        "name": project.name,
        "icon": project.icon,
        "workspace": {
            "id": project.workspace_id,
            "name": names.workspaces.get(project.workspace_id),
        },
        "role": project.role,
        "visibility": project.visibility,
        "is_default": project.is_default,
        "default_level": names.level(project.workspace_id, project.default_level_rank),
        "fact_review_mode": project.fact_review_mode,
    }


# --- Creating and renaming ------------------------------------------------------


class CreateProject(Arguments):
    workspace_id: Id
    name: Name
    icon: PageIcon | None = Field(
        default=None, description="A standard emoji for the project, such as 📚. Omit for none."
    )


@tool(
    "create_project",
    CreateProject,
    target="workspace",
    writes=True,
    description=(
        "Create a project in a workspace you administer (owner or admin). It is visible to the "
        "whole workspace, its default confidentiality level is the workspace's default (the one "
        "of its General project) and its facts are saved approved: no tool changes visibility, "
        "level or fact review, which stay with a person in Syna. Projects have a name and an "
        "icon, no description."
    ),
)
async def create_project(call: Call, args: CreateProject) -> Outcome:
    access = await permissions.require_workspace_access(
        call.session, call.principal, args.workspace_id, Role.ADMIN
    )
    # What a person gets who creates a project without choosing: the level of the workspace's
    # default project, which the API form starts from too.
    level = await call.session.scalar(
        select(Project.default_level_rank).where(
            Project.workspace_id == access.workspace_id, Project.is_default
        )
    )
    project = await workspaces.create_project(
        call.session,
        access,
        name=args.name,
        slug=None,
        visibility=ProjectVisibility.WORKSPACE,
        default_level_rank=level if level is not None else workspaces.DEFAULT_PROJECT_LEVEL_RANK,
        fact_review_mode=FactReviewMode.AUTO,
        icon=args.icon,
    )
    await _audit_write(
        call, workspace_id=project.workspace_id, target_type="project", target_id=project.id
    )
    return await _project_outcome(call, project, access.role, "Created the project")


class RenameProject(Arguments):
    project_id: Id
    name: Name


@tool(
    "rename_project",
    RenameProject,
    target="project",
    writes=True,
    description=(
        "Rename a project you administer. Its address (slug) stays as it is, and so does "
        "everything in it."
    ),
)
async def rename_project(call: Call, args: RenameProject) -> Outcome:
    access = await permissions.require_project_access(
        call.session, call.principal, args.project_id, Role.ADMIN
    )
    project, _, _ = await workspaces.update_project(
        call.session,
        access,
        name=args.name,
        visibility=None,
        default_level_rank=None,
        fact_review_mode=None,
    )
    await _audit_write(
        call, workspace_id=project.workspace_id, target_type="project", target_id=project.id
    )
    return await _project_outcome(call, project, access.role, "Renamed the project")
