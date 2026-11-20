"""The workspace and project tools of the MCP server: icons.

Each tool does what the workspaces API lets the same token do, through
``syna.workspaces.service`` and its checks: a read-write token and the role that
manages what it changes (an admin of the workspace for its icon, an admin of the
project for its own). Nothing about who can read anything is offered.
"""

from pydantic import Field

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
from syna.workspaces.models import Project
from syna.workspaces.schemas import ProjectOut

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
        "is_default": project.is_default,
        "default_level": names.level(project.workspace_id, project.default_level_rank),
        "fact_review_mode": project.fact_review_mode,
    }
