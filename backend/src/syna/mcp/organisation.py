"""The workspace and project tools of the MCP server.

Each write does what the workspaces API lets the same token do, through
``syna.workspaces.service`` and its checks: a read-write token and the role that
manages what it changes (an admin of the workspace for its icon and for a new project,
an admin of the project for its icon and its name). Nothing about who can read anything
is offered: a new project gets the visibility, the default level and the fact review
mode a person gets when they create one without choosing, and no tool changes them.
"""

import uuid
from typing import Annotated, Self

from fastapi import status
from pydantic import Field, StringConstraints, ValidationError, model_validator
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.auth.models import User
from syna.automations import envelope
from syna.automations.models import AutomationRule
from syna.databases import invited
from syna.errors import ApiError
from syna.mcp.tools import (
    Arguments,
    Call,
    Id,
    McpActor,
    Names,
    Outcome,
    PageIcon,
    ToolError,
    _audit_write,
    _lines,
    _with_icon,
    tool,
)
from syna.pages import project_home
from syna.pages.template_catalog import Language
from syna.permissions import Role
from syna.templates import project_catalog, saved
from syna.templates.models import SavedProjectTemplate
from syna.templates.projects import apply_project_template
from syna.workspaces import people
from syna.workspaces import service as workspaces
from syna.workspaces.models import FactReviewMode, Project, ProjectVisibility
from syna.workspaces.schemas import InvitedPerson, ProjectOut, UseProjectTemplate

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


async def pickable_members(
    session: AsyncSession,
    principal: permissions.Principal,
    workspace_id: uuid.UUID,
    *,
    project_id: uuid.UUID | None = None,
) -> list[tuple[uuid.UUID, str, Role]]:
    """The active, non-guest roster of a workspace or project the caller has checked,
    without who they may not know of."""
    known = await people.seen(session, principal, workspace_id)
    scope = (
        permissions.workspace_members_with_access(workspace_id)
        if project_id is None
        else permissions.workspace_access_overview(workspace_id).where(Project.id == project_id)
    ).subquery()
    rows = await session.execute(
        select(User.id, User.name, scope.c.role)
        .join(scope, scope.c.user_id == User.id)
        .where(people.among(User.id, known))
        .order_by(User.name, User.id)
    )
    return [(user_id, name, role) for user_id, name, role in rows]


class ListMembers(Arguments):
    workspace_id: Id | None = None
    project_id: Id | None = None


@tool(
    "list_members",
    ListMembers,
    target="workspace",
    description=(
        "Give exactly one workspace_id or project_id to list active members by user id, display "
        "name and role. A project lists the people who can access it and their effective project "
        "roles. Use the user ids in person properties when creating or updating database rows. "
        "For who can see the invitations of the workspace, workspace_id also lists the people "
        "invited who have not joined yet (status invited): their ids work in person properties "
        "and in mentions of messages too, and become the account when they join. A mention "
        "reaches them only then, and only if they can open where it is."
    ),
)
async def list_members(call: Call, args: ListMembers) -> Outcome:
    if (args.workspace_id is None) == (args.project_id is None):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "request.invalid",
            "Give exactly one workspace_id or project_id",
        )
    waiting: list[InvitedPerson] = []
    if args.project_id is not None:
        access = await permissions.require_project_access(
            call.session, call.principal, args.project_id
        )
        members = await pickable_members(
            call.session, call.principal, access.workspace_id, project_id=access.project_id
        )
    else:
        assert args.workspace_id is not None
        access = await permissions.require_workspace_access(
            call.session, call.principal, args.workspace_id
        )
        members = await pickable_members(call.session, call.principal, access.workspace_id)
        waiting = await invited.people(call.session, access)
    # What the assistant is given can end up in an answer read by others: no address there.
    told = isinstance(call.actor, McpActor)
    names = {person.id: (told and person.email) or invited.INVITED for person in waiting}
    return Outcome(
        {
            "members": [
                *({"id": user_id, "name": name, "role": role} for user_id, name, role in members),
                *({"id": id_, "name": name, "status": "invited"} for id_, name in names.items()),
            ]
        },
        _lines(
            "Members:",
            [
                *(f"- {name} id={user_id} role={role}" for user_id, name, role in members),
                *(f"- {name} id={id_} status=invited" for id_, name in names.items()),
            ],
            "No members are available.",
        ),
    )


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


class SetProjectHome(Arguments):
    project_id: Id
    page_id: Id | None = Field(
        default=None,
        description="A document or a database of the project. Omit it to go back to the overview.",
    )


@tool(
    "set_project_home",
    SetProjectHome,
    target="project",
    writes=True,
    description=(
        "Choose the page a project you administer opens on, or go back to its overview (omit "
        "page_id). Whoever cannot read the page still gets the overview."
    ),
)
async def set_project_home(call: Call, args: SetProjectHome) -> Outcome:
    access = await permissions.require_project_access(
        call.session, call.principal, args.project_id, Role.ADMIN
    )
    project = await call.session.get_one(Project, access.project_id)
    before = project.home_page_id
    home = await project_home.choose(call.session, call.principal, access, args.page_id)
    await _audit_write(
        call,
        workspace_id=project.workspace_id,
        target_type="project",
        target_id=project.id,
        page_ids=[str(value) for value in (before, home.page_id) if value is not None],
    )
    return await _project_outcome(
        call,
        project,
        access.role,
        "Chose the home page of the project" if home.page_id else "Back to the overview of",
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
    template: str | None = Field(
        default=None,
        max_length=64,
        description="Start from a template: an id from list_project_templates, built-in or "
        "saved from a project. Omit for an empty project.",
    )
    language: Language = Field(default="en", description="The language of a built-in template.")
    skip_automations: bool = Field(
        default=False, description="Leave out the automations of the template."
    )


class ListProjectTemplates(Arguments):
    workspace_id: Id
    language: Language = "en"


@tool(
    "list_project_templates",
    ListProjectTemplates,
    target="workspace",
    description=(
        "List the templates a new project can start from, with their IDs: the built-in ones and, "
        "for the admins of the workspace, those saved from projects, with the pages, databases "
        "and automations you would receive. Pass an ID to create_project."
    ),
)
async def list_project_templates(call: Call, args: ListProjectTemplates) -> Outcome:
    access = await permissions.require_workspace_access(
        call.session, call.principal, args.workspace_id
    )

    async def current() -> list[dict]:
        return [
            {
                "id": item.id,
                "name": item.name,
                "scope": item.scope,
                "description": item.description,
                "pages": [page.title for page in item.pages],
                "databases": [
                    database.title
                    for database in [*([item.database] if item.database else []), *item.databases]
                ],
                "automations": len(item.automations)
                + (len(item.database.automations) if item.database else 0),
                "include_content": item.include_content,
            }
            for item in [
                *project_catalog.catalog(args.language),
                *await saved.catalog(call.session, access),
            ]
        ]

    templates = await current()

    async def check() -> None:
        if await current() != templates:
            raise ToolError(
                "project_template.changed", "The available templates changed: try again"
            )

    call.authorization.guard(check)
    return Outcome(
        {"templates": templates},
        _lines(
            "Project templates:",
            [
                f"- {item['name']} [{item['scope']}] id={item['id']}: "
                f"{len(item['pages'])} pages, {len(item['databases'])} databases, "
                f"{item['automations']} automations"
                for item in templates
            ],
            "No project template you can use.",
        ),
    )


@tool(
    "create_project",
    CreateProject,
    target="workspace",
    writes=True,
    replay={"project": {"id": "project", "workspace": {"id": "workspace"}}},
    description=(
        "Create a project in a workspace that lets you (its settings say who; owners and admins "
        "by default). You administer it. Its default "
        "confidentiality level is the workspace's default (the one of its General project) and "
        "its facts are saved approved. It is visible to the whole workspace, or, started from a "
        "template (list_project_templates), private until a person adds people, with the "
        "template's automations paused. Project visibility, default level and fact review "
        "stay with a person in Syna. Projects have a name and an icon, no description."
    ),
)
async def create_project(call: Call, args: CreateProject) -> Outcome:
    access = await permissions.require_workspace_access(
        call.session, call.principal, args.workspace_id, Role.EDITOR
    )

    async def still_allowed() -> None:
        now = await permissions.require_workspace_access(
            call.session, call.principal, args.workspace_id, Role.EDITOR
        )
        await permissions.ensure_may(call.session, now, permissions.Action.CREATE_PROJECTS)

    call.authorization.guard(still_allowed)
    template = None
    if args.template is not None:
        try:
            template = UseProjectTemplate(
                id=args.template,  # type: ignore[arg-type]
                language=args.language,
                skip=["automations"] if args.skip_automations else [],
            )
        except ValidationError as error:
            raise ApiError(
                404, "project_template.not_found", "Project template not found"
            ) from error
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
        # What a person gets who starts from a template without choosing: people are added
        # once it is ready.
        visibility=ProjectVisibility.PRIVATE if template else ProjectVisibility.WORKSPACE,
        default_level_rank=level if level is not None else workspaces.DEFAULT_PROJECT_LEVEL_RANK,
        fact_review_mode=FactReviewMode.AUTO,
        icon=args.icon,
    )
    if template is not None:
        project_access = await permissions.require_project_access(
            call.session, call.principal, project.id, Role.EDITOR
        )
        await apply_project_template(call.session, call.principal, project_access, template)
        if call.principal.token_id is not None:
            # The rules a template brings keep the limits of the token that wrote them.
            limits = await envelope.of(call.session, call.principal)
            await call.session.execute(
                update(AutomationRule)
                .where(AutomationRule.project_id == project.id, AutomationRule.envelope.is_(None))
                .values(envelope=limits)
            )
    await _audit_write(
        call, workspace_id=project.workspace_id, target_type="project", target_id=project.id
    )
    role = access.role if access.role.at_least(Role.ADMIN) else Role.ADMIN
    return await _project_outcome(call, project, role, "Created the project")


class SaveProjectTemplateArgs(Arguments):
    project_id: Id | None = Field(default=None, description="Save this project as a new template.")
    template_id: Id | None = Field(
        default=None,
        description="Or change this saved template: with refresh, from its project as it is now.",
    )
    name: Name | None = Field(default=None, description="Needed for a new template.")
    description: str | None = Field(default=None, max_length=500)
    refresh: bool = Field(
        default=False, description="With template_id: save its project again, as it is now."
    )
    include_content: bool | None = Field(
        default=None,
        description="Also the text of the pages, the rows and their files. Never from a "
        "private project.",
    )
    include_automations: bool | None = Field(
        default=None, description="Also the rules; new projects get them paused."
    )
    include_skills: bool | None = Field(
        default=None, description="Also the skills; new projects get them as drafts to approve."
    )

    @model_validator(mode="after")
    def _one_target(self) -> Self:
        if (self.project_id is None) == (self.template_id is None):
            raise ValueError("Give either project_id or template_id")
        if self.project_id is not None and (self.name is None or self.refresh):
            raise ValueError("A new template needs a name, and takes no refresh")
        choices = (self.include_content, self.include_automations, self.include_skills)
        if (
            self.template_id is not None
            and not self.refresh
            and any(choice is not None for choice in choices)
        ):
            raise ValueError("What a template includes changes with refresh")
        return self


@tool(
    "save_project_template",
    SaveProjectTemplateArgs,
    target="project_template",
    writes=True,
    description=(
        "Save a project as a template of its workspace, or change a saved one: its name, its "
        "description or, with refresh, what it holds. It keeps the pages, the databases with "
        "their properties, views, forms and row templates and, if asked, the text and rows, the "
        "rules and the skills. What points inside the project points at the copies in each new "
        "project; people and what is outside are left out. For the admins of the workspace. "
        "Start a project from it with create_project."
    ),
)
async def save_project_template(call: Call, args: SaveProjectTemplateArgs) -> Outcome:
    if args.project_id is not None:
        access = await permissions.require_project_access(
            call.session, call.principal, args.project_id, Role.EDITOR
        )
        out = await saved.save_template(
            call.session,
            call.principal,
            access,
            saved.SaveProjectTemplate(
                name=args.name or "",
                description=args.description or "",
                include_content=bool(args.include_content),
                include_automations=bool(args.include_automations),
                include_skills=bool(args.include_skills),
            ),
        )
        workspace_id = access.workspace_id
    else:
        assert args.template_id is not None
        if args.refresh:
            out = await saved.refresh_template(
                call.session,
                call.principal,
                args.template_id,
                saved.RefreshProjectTemplate(
                    include_content=args.include_content,
                    include_automations=args.include_automations,
                    include_skills=args.include_skills,
                ),
            )
        if not args.refresh or args.name is not None or args.description is not None:
            out = await saved.update_template(
                call.session,
                call.principal,
                args.template_id,
                saved.UpdateProjectTemplate(name=args.name, description=args.description),
            )
        workspace_id = (
            await call.session.get_one(SavedProjectTemplate, args.template_id)
        ).workspace_id
    await _audit_write(
        call, workspace_id=workspace_id, target_type="project_template", target_id=out.id
    )
    return Outcome(
        {"template": out.model_dump(mode="json")},
        f"Saved the project template {out.name} id={out.id}: {out.pages} pages, "
        f"{out.databases} databases, {out.rows} rows, {out.automations} automations, "
        f"{out.skills} skills",
    )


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
