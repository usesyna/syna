"""The page organising and history tools of the MCP server.

Each tool does what the pages API lets the same token do, through ``syna.pages.service``
and its checks: reading needs a page the token can open, everything else a read-write
token and the editor role in the page's project. Nothing about who can read a page is
offered: no level change, no sharing, no purge, and a move that lets more people read the
page or its sub-pages is refused with the API's ``page.widening_confirmation_required``
(only a person at a browser confirms it). Restoring a revision stays with the people of
the workspace.
"""

import uuid
from typing import Any

from pydantic import Field

from syna.db import after_outer_commit
from syna.mcp.tools import (
    Arguments,
    Call,
    Id,
    Names,
    Outcome,
    PageIcon,
    _audit_write,
    _page_line,
    _page_summary,
    tool,
)
from syna.pages import service
from syna.pages.models import Page
from syna.pages.realtime import rooms
from syna.permissions import Role

type Json = dict[str, Any]


async def _fresh(call: Call, page_id: uuid.UUID) -> Page:
    """The page as it is now, after a change made in this transaction."""
    return (await service.get_page(call.session, call.principal, page_id)).page


async def _names(call: Call, page: Page) -> Names:
    return await Names.load(call.session, [page.workspace_id], [page.project_id])


def _recheck_after_commit(call: Call, page_ids: list[uuid.UUID]) -> None:
    """People who have a page open are checked again once the change is committed."""
    if page_ids:
        after_outer_commit(
            call.session, f"pages-recheck:{page_ids[0]}", lambda: rooms.recheck(page_ids)
        )


# --- Icon ----------------------------------------------------------------------


class SetPageIcon(Arguments):
    id: Id
    icon: PageIcon | None = Field(
        default=None, description="A standard emoji such as 📄. Omit it to remove the icon."
    )


@tool(
    "set_page_icon",
    SetPageIcon,
    target="page",
    writes=True,
    description=(
        "Set the icon of a page you can edit to a standard emoji, or remove it (omit icon). "
        "Pages can also get an icon when created (create_page)."
    ),
)
async def set_page_icon(call: Call, args: SetPageIcon) -> Outcome:
    found = await service.get_page(
        call.session, call.principal, args.id, Role.EDITOR, in_trash=False
    )
    await service.update_page(call.session, found, {"icon": args.icon})
    await _audit_write(
        call, workspace_id=found.page.workspace_id, target_type="page", target_id=args.id
    )
    page = await _fresh(call, args.id)
    names = await _names(call, page)
    return Outcome(
        {"page": _page_summary(page, names)},
        f"{'Set the icon of' if args.icon else 'Removed the icon of'} the page: "
        f"{_page_line(page, names)}",
    )


# --- Moving --------------------------------------------------------------------


class MovePage(Arguments):
    id: Id
    parent_id: Id | None = Field(
        default=None,
        description=(
            "The page to put it under, in the target project. Omit it for the top level: to "
            "reorder a sub-page among its siblings, give its current parent again."
        ),
    )
    project_id: Id | None = Field(
        default=None, description="Another project of the same workspace. Omit to stay."
    )
    before_id: Id | None = Field(
        default=None,
        description=(
            "The sibling (a page, or a whiteboard under the parent) to place it before. Omit to "
            "place it last."
        ),
    )


@tool(
    "move_page",
    MovePage,
    target="page",
    writes=True,
    description=(
        "Move a page with its sub-pages under another page or to the top level, in its project "
        "or another one of the workspace where you can write, or reorder it among its siblings "
        "(before_id). Under a more confidential page it takes the page's level. A move to "
        "another project that lets more people read the page or its sub-pages is refused with "
        "page.widening_confirmation_required: only a person can confirm it, in Syna. A row "
        "stays in its database."
    ),
)
async def move_page(call: Call, args: MovePage) -> Outcome:
    found = await service.get_page(
        call.session, call.principal, args.id, Role.EDITOR, in_trash=False
    )
    origin = (found.page.project_id, found.page.parent_id)
    affected, _ = await service.move_page(
        call.session,
        call.principal,
        found,
        project_id=args.project_id,
        parent_id=args.parent_id,
        before_id=args.before_id,
    )
    _recheck_after_commit(call, affected)
    await _audit_write(
        call,
        workspace_id=found.page.workspace_id,
        target_type="page",
        target_id=args.id,
        from_project_id=origin[0],
        from_parent_page_id=origin[1],
    )
    page = await _fresh(call, args.id)
    names = await _names(call, page)
    return Outcome(
        {"page": _page_summary(page, names)}, f"Moved the page: {_page_line(page, names)}"
    )
