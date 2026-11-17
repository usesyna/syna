"""Projects of the sample company and the people who are members of it."""

from sqlalchemy import select

from syna import permissions
from syna.auth.models import User
from syna.sample.content import MEMBERSHIPS, OWNER, SampleContext
from syna.workspaces import invites
from syna.workspaces import service as workspaces
from syna.workspaces.models import FactReviewMode, Project, ProjectVisibility, Role
from syna.workspaces.schemas import InviteProject


async def add_projects(context: SampleContext) -> None:
    session, workspace = context.session, context.workspace
    owner = await permissions.require_workspace_access(
        session, context.principal(OWNER), workspace.id, Role.OWNER
    )
    # The default levels have English names: a workspace in another language renames them.
    names = context.data["workspace"].get("levels", {})
    for level in await workspaces.list_levels(session, workspace.id):
        if level.rank in names:
            await workspaces.update_level(
                session, workspace.id, level.id, name=names[level.rank], color=None
            )
    context.projects["general"] = await session.scalar(
        select(Project.id).where(Project.workspace_id == workspace.id, Project.is_default)
    )
    for spec in context.data["workspace"]["projects"]:
        project = await workspaces.create_project(
            session,
            owner,
            name=spec["name"],
            slug=None,
            visibility=ProjectVisibility(spec.get("visibility", "workspace")),
            default_level_rank=spec.get("default_level", 10),
            fact_review_mode=FactReviewMode(spec.get("fact_review", "auto")),
        )
        context.projects[spec["key"]] = project.id


async def add_members(context: SampleContext) -> None:
    """Invite the other personas with their role, clearance and projects; they accept."""
    session = context.session
    owner_id = context.user(OWNER)
    owner = await permissions.require_workspace_access(
        session, context.principal(OWNER), context.workspace.id, Role.OWNER
    )
    for persona, membership in MEMBERSHIPS.items():
        user_id = context.people.get(persona)
        if user_id is None or user_id == owner_id:
            continue
        user = await session.get_one(User, user_id)
        result = await invites.create_invites(
            session,
            owner,
            emails=[user.email],
            role=membership.role,
            clearance_rank=membership.clearance_rank,
            projects=[
                InviteProject(project_id=context.projects[key], role=role)
                for key, role in membership.projects.items()
            ],
        )
        invite = await invites.get_pending_invite(session, result.invites[0].token, lock=True)
        await invites.accept_invite(session, invite, user)
