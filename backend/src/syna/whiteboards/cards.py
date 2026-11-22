"""Cards on whiteboards: what each card stands for, for each reader, and the boards that show
a page, a database or a whiteboard.

A card carries only the kind and id of its target (``syna.whiteboards.document``).
Everything else is resolved here against the access scope of whoever reads the
board, at every request: a level raised, a membership removed or a target
trashed shows at once. A target the reader cannot open, of another workspace or
that does not exist gets one answer, with nothing in it but what the card holds.
"""

import uuid
from typing import Any

from sqlalchemy import case, func, literal, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, undefer

from syna import derived, limits, permissions
from syna.memory.access import ReferenceState
from syna.memory.content import excerpt
from syna.pages.models import DOCUMENT_KINDS, Page, PageKind, ReferenceTarget
from syna.pages.schemas import PageBacklink, PageBreadcrumb
from syna.pages.service import visible_pages
from syna.permissions import Principal
from syna.whiteboards import document
from syna.whiteboards.models import Whiteboard, WhiteboardReference
from syna.whiteboards.schemas import WhiteboardCard, WhiteboardCards
from syna.whiteboards.service import visible_whiteboards
from syna.workspaces.models import Project, Role

__all__ = ["backlink", "boards_showing", "resolve", "resolve_cards"]

EXCERPT_LENGTH = 240


async def _paths(
    session: AsyncSession, principal: Principal, starts: set[uuid.UUID]
) -> dict[uuid.UUID, list[PageBreadcrumb]]:
    """For each page of ``starts``, the page and its ancestors the caller can open, root first.

    One query for all of them: a board with many cards does not cost a query per card.
    """
    if not starts:
        return {}
    ancestors = (
        select(
            Page.id.label("start"),
            Page.id.label("node"),
            Page.parent_id.label("parent"),
            literal(0).label("depth"),
        )
        .where(Page.id.in_(starts))
        .cte("card_ancestors", recursive=True)
    )
    parent = aliased(Page)
    ancestors = ancestors.union_all(
        select(ancestors.c.start, parent.id, parent.parent_id, ancestors.c.depth + 1).join(
            ancestors, parent.id == ancestors.c.parent
        )
    )
    scope = permissions.access_scope_cte(principal)
    rows = await session.execute(
        select(ancestors.c.start, Page.id, Page.title, Page.icon)
        .select_from(Page)
        .join(ancestors, ancestors.c.node == Page.id)
        .join(
            scope,
            permissions.content_visible(
                principal, scope, Page.project_id, Page.level_rank, audience_id=Page.audience_id
            ),
        )
        .order_by(ancestors.c.start, ancestors.c.depth.desc())
    )
    paths: dict[uuid.UUID, list[PageBreadcrumb]] = {}
    for row in rows:
        paths.setdefault(row.start, []).append(
            PageBreadcrumb(id=row.id, title=row.title, icon=row.icon)
        )
    return paths


async def resolve_cards(
    session: AsyncSession,
    principal: Principal,
    cards: list[document.Card],
    *,
    workspace_id: uuid.UUID,
) -> list[WhiteboardCard]:
    """The targets of ``cards`` as the caller may see them, in the order given."""
    page_ids = [card.id for card in cards if card.kind != "whiteboard"]
    board_ids = [card.id for card in cards if card.kind == "whiteboard"]
    found: dict[uuid.UUID, dict[str, Any]] = {}
    parents: dict[uuid.UUID, uuid.UUID] = {}
    if page_ids:
        rows = await session.execute(
            visible_pages(principal)
            .add_columns(
                case(
                    (
                        ~derived.hidden_rules(Page.id).exists(),
                        func.left(Page.content_text, EXCERPT_LENGTH * 2),
                    )
                ).label("text")
            )
            .where(Page.id.in_(page_ids), Page.workspace_id == workspace_id)
        )
        for row in rows:
            page: Page = row.Page
            found[page.id] = {
                "kind": "database" if page.kind is PageKind.DATABASE else "page",
                "trashed": page.trashed_at is not None,
                "title": page.title,
                "icon": page.icon,
                "level_rank": page.level_rank,
                "project_id": page.project_id,
                "updated_at": page.updated_at,
                "excerpt": (excerpt(row.text, EXCERPT_LENGTH) or None)
                if page.kind in DOCUMENT_KINDS
                else None,
                "can_restore": row.role.at_least(Role.EDITOR),
            }
            if page.parent_id is not None:
                parents[page.id] = page.parent_id
    if board_ids:
        rows = await session.execute(
            visible_whiteboards(principal)
            .options(undefer(Whiteboard.icon))
            .where(Whiteboard.id.in_(board_ids), Whiteboard.workspace_id == workspace_id)
        )
        for row in rows:
            board: Whiteboard = row.Whiteboard
            found[board.id] = {
                "kind": "whiteboard",
                "trashed": board.trashed_at is not None,
                "title": board.title,
                "icon": board.icon if board.trashed_at is None else None,
                "level_rank": board.level_rank,
                "project_id": board.project_id,
                "updated_at": board.updated_at,
                "excerpt": None,
                "can_restore": row.role.at_least(Role.EDITOR),
            }
            if board.parent_page_id is not None:
                parents[board.id] = board.parent_page_id
    projects = {
        row.id: row.name
        for row in await session.execute(
            select(Project.id, Project.name).where(
                Project.id.in_({fields["project_id"] for fields in found.values()})
            )
        )
    }
    paths = await _paths(session, principal, set(parents.values()))
    resolved = []
    for card in cards:
        fields = found.get(card.id)
        if fields is None:
            continue
        trashed = fields.pop("trashed")
        can_restore = fields.pop("can_restore") and trashed
        resolved.append(
            WhiteboardCard(
                id=card.id,
                state=ReferenceState.REMOVED if trashed else ReferenceState.AVAILABLE,
                project_name=projects.get(fields["project_id"]),
                breadcrumbs=paths.get(parents[card.id], []) if card.id in parents else [],
                can_restore=can_restore,
                **fields,
            )
        )
    return resolved


async def visible_scene(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID, scene
):
    elements = scene.get("elements") or []
    wanted = document.cards(elements)
    if not wanted:
        return scene
    visible = {
        entry.id
        for entry in await resolve_cards(session, principal, wanted, workspace_id=workspace_id)
    }
    return {
        **scene,
        "elements": [
            element
            for element in elements
            if (card := document.card_of(element)) is None or card.id in visible
        ],
    }


async def resolve(
    session: AsyncSession, principal: Principal, board: Whiteboard
) -> WhiteboardCards:
    """The cards of a whiteboard the caller can open, from its stored scene.

    At most ``limits.WHITEBOARD_CARDS_RESOLVED`` distinct targets per call, in the
    order of their first card: a scene is written by clients, and a board with
    thousands of cards must not turn one read into thousands of lookups.
    """
    scene = await session.scalar(
        visible_whiteboards(principal)
        .with_only_columns(Whiteboard.content_json)
        .where(Whiteboard.id == board.id, Whiteboard.trashed_at.is_(None))
    )
    elements = (scene or {}).get("elements")
    cards = document.cards(elements if isinstance(elements, list) else [])
    limit = limits.WHITEBOARD_CARDS_RESOLVED
    visible = await resolve_cards(session, principal, cards, workspace_id=board.workspace_id)
    return WhiteboardCards(cards=visible[:limit], truncated=len(visible) > limit)


async def boards_showing(
    session: AsyncSession, principal: Principal, target: Page | Whiteboard
) -> list[Whiteboard]:
    """The whiteboards with a card for ``target`` that the caller can open, most recently
    changed first; none while the target is in the trash.

    The caller must be able to read ``target``. Boards the caller cannot open are
    left out without a trace, and a board does not show up among its own.
    """
    if target.trashed_at is not None:
        return []
    kind = ReferenceTarget.WHITEBOARD if isinstance(target, Whiteboard) else ReferenceTarget.PAGE
    showing = select(WhiteboardReference.whiteboard_id).where(
        WhiteboardReference.target_type == kind, WhiteboardReference.target_id == target.id
    )
    rows = await session.execute(
        visible_whiteboards(principal)
        .options(undefer(Whiteboard.icon))
        .where(
            Whiteboard.id.in_(showing),
            Whiteboard.id != target.id,
            Whiteboard.workspace_id == target.workspace_id,
            Whiteboard.trashed_at.is_(None),
        )
        .order_by(Whiteboard.updated_at.desc(), Whiteboard.id)
    )
    return [row.Whiteboard for row in rows]


def backlink(board: Whiteboard) -> PageBacklink:
    """A whiteboard with a card for a target, in the shape of the target's backlinks."""
    return PageBacklink(
        id=board.id,
        project_id=board.project_id,
        kind=PageKind.WHITEBOARD,
        title=board.title,
        icon=board.icon,
        level_rank=board.level_rank,
        updated_at=board.updated_at,
    )
