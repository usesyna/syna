"""Read and write HTML pages through the same access rules as the web editor."""

from pydantic import Field

from syna import permissions
from syna.html_pages import service
from syna.mcp.tools import (
    Arguments,
    Call,
    Id,
    LevelRank,
    Outcome,
    Title,
    ToolError,
    _agent_label,
    _audit_write,
    revision_agent,
    tool,
)
from syna.pages import service as pages
from syna.pages.models import PageKind
from syna.workspaces.models import Role


class CreateHtmlPage(Arguments):
    project_id: Id
    title: Title
    html: str
    parent_id: Id | None = None
    level_rank: LevelRank | None = None


class GetHtmlPage(Arguments):
    id: Id


class UpdateHtmlPage(GetHtmlPage):
    html: str
    base_revision: int | None = Field(
        default=None, ge=0, description="The revision returned by get_html_page."
    )


@tool(
    "create_html_page",
    CreateHtmlPage,
    target="project",
    writes=True,
    description="Create an HTML page from a single HTML document in a project you can edit.",
)
async def create_html_page(call: Call, args: CreateHtmlPage) -> Outcome:
    access = await permissions.require_project_access(
        call.session, call.principal, args.project_id, Role.EDITOR
    )
    page = await pages.create_page(
        call.session,
        call.principal,
        access,
        title=args.title,
        kind=PageKind.HTML,
        icon=None,
        parent_id=args.parent_id,
        level_rank=args.level_rank,
    )
    found = await service.get_page(call.session, call.principal, page.id, Role.EDITOR)
    revision = await service.write(
        call.session,
        found,
        args.html,
        agent_revision=pages.AgentRevision(revision_agent(call), _agent_label(call)),
    )
    await _audit_write(call, workspace_id=page.workspace_id, target_type="page", target_id=page.id)
    return Outcome(
        {"id": page.id, "revision": revision},
        f"Created the HTML page id={page.id} revision={revision}.",
    )


@tool(
    "get_html_page",
    GetHtmlPage,
    target="page",
    description="Read the source and revision of an HTML page you can open.",
)
async def get_html_page(call: Call, args: GetHtmlPage) -> Outcome:
    found = await service.get_page(call.session, call.principal, args.id)
    source, revision = await service.read(call.session, found)
    return Outcome(
        {"id": args.id, "html": source, "revision": revision},
        f"HTML page id={args.id} revision={revision}, its source:\n\n{source}",
    )


@tool(
    "update_html_page",
    UpdateHtmlPage,
    target="page",
    writes=True,
    description=(
        "Replace an HTML page's source. Use the base_revision from get_html_page; "
        "a stale revision fails without writing. The change is recorded in history."
    ),
)
async def update_html_page(call: Call, args: UpdateHtmlPage) -> Outcome:
    if args.base_revision is None:
        raise ToolError("request.invalid", "base_revision is required to replace an HTML page")
    found = await service.get_page(call.session, call.principal, args.id, Role.EDITOR)
    revision = await service.write(
        call.session,
        found,
        args.html,
        base_revision=args.base_revision,
        agent_revision=pages.AgentRevision(revision_agent(call), _agent_label(call)),
    )
    await _audit_write(
        call, workspace_id=found.page.workspace_id, target_type="page", target_id=args.id
    )
    return Outcome(
        {"id": args.id, "revision": revision},
        f"Updated the HTML page id={args.id} revision={revision}.",
    )
