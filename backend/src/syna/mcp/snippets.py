"""Snippets (``syna.snippets``): the reusable texts of the person and of a workspace."""

from pydantic import Field

from syna import permissions
from syna.mcp.tools import Arguments, Call, Id, Outcome, _audit_write, _one_line, tool
from syna.permissions import Role
from syna.snippets import service


class ListSnippets(Arguments):
    workspace_id: Id


@tool(
    "list_snippets",
    ListSnippets,
    target="workspace",
    description=(
        "The reusable texts of a workspace: yours (personal) and those every member reads "
        "(workspace), with the Markdown of each. Use one when asked for it by name."
    ),
)
async def list_snippets(call: Call, args: ListSnippets) -> Outcome:
    access = await permissions.require_workspace_access(
        call.session, call.principal, args.workspace_id
    )
    permissions.ensure_role(access, Role.VIEWER)
    found = await service.list_snippets(call.session, call.principal, access)
    parts = [
        f"## {_one_line(snippet.name)} [{snippet.scope}] id={snippet.id}\n{snippet.body}"
        for snippet in found
    ]
    return Outcome(
        {"snippets": [snippet.model_dump(mode="json") for snippet in found]},
        "\n\n".join(["Snippets:", *parts]) if found else "No snippet.",
    )


class SaveSnippet(Arguments):
    workspace_id: Id
    snippet_id: Id | None = Field(default=None, description="Change this one. Omit to add one.")
    name: service.SnippetName
    body: service.SnippetBody
    scope: service.Scope = Field(
        default="personal",
        description="For a new one: `personal`, or `workspace` for every member (admins only).",
    )


@tool(
    "save_snippet",
    SaveSnippet,
    target="workspace",
    writes=True,
    description=(
        "Keep a text the person will insert again in pages and messages, or give an existing "
        "snippet this name and text. Those of the workspace are kept by its admins."
    ),
)
async def save_snippet(call: Call, args: SaveSnippet) -> Outcome:
    access = await permissions.require_workspace_access(
        call.session, call.principal, args.workspace_id
    )
    permissions.ensure_role(access, Role.VIEWER)
    if args.snippet_id is None:
        snippet = await service.create(
            call.session,
            call.principal,
            access,
            service.SnippetCreate(name=args.name, body=args.body, scope=args.scope),
        )
    else:
        snippet = await service.get(call.session, call.principal, access, args.snippet_id)
        await service.update(
            call.session, snippet, service.SnippetIn(name=args.name, body=args.body)
        )
    saved = service.out(access, snippet)
    # A person's own snippet is in the log as something of theirs, without its name.
    personal = saved.scope == "personal"
    await _audit_write(
        call,
        workspace_id=access.workspace_id,
        target_type="user" if personal else "snippet",
        target_id=access.user_id if personal else saved.id,
    )
    return Outcome(
        {"snippet": saved.model_dump(mode="json")},
        f"Saved the {saved.scope} snippet {_one_line(saved.name)} id={saved.id}",
    )
