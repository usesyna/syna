"""The knowledge graph: queries over pages, memory items, connections and members.

Everything is computed for one reader in one workspace. A node exists only if
the reader can read it; an edge only if the reader can read both ends. Nothing
is counted beyond that, and there are no placeholders: a hidden node is
absent, not grey, because even a grey node would show the shape of what is
hidden. The mirror of a page in the memory is the page itself here: citing the
mirror is linking the page.
"""

import enum
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field

from fastapi import status
from sqlalchemy import (
    CTE,
    Select,
    String,
    and_,
    cast,
    func,
    literal,
    select,
    union,
    union_all,
)
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.connections import service as connections
from syna.connections.models import Connection
from syna.errors import ApiError
from syna.memory import access
from syna.memory.content import excerpt
from syna.memory.models import FactEvidence, MemoryItem, MemoryKind
from syna.pages.models import Page, PageKind, ReferenceTarget
from syna.pages.reading import ActivePageReference as PageReference
from syna.permissions import Principal
from syna.whiteboards.models import Whiteboard, WhiteboardReference
from syna.workspaces import people as known_people
from syna.workspaces.models import Project, WorkspaceMember

# Rows read by one edge query of a neighbourhood: a node with more is cut.
EDGE_QUERY_CAP = 2000
# Nodes in one neighbourhood, whatever the depth.
MAX_NODES = 500
# Nodes in one page of the overview: a client loads a whole workspace in one or two pages.
OVERVIEW_PAGE_MAX = 3000
LABEL_LENGTH = 120


class NodeType(enum.StrEnum):
    PAGE = "page"
    ITEM = "item"
    PROJECT = "project"
    CONNECTION = "connection"
    PERSON = "person"
    WHITEBOARD = "whiteboard"


class EdgeType(enum.StrEnum):
    # A page cites a memory item.
    CITES = "cites"
    # A page links to another page (a mention, or a citation of its mirror), embeds a
    # whiteboard; a whiteboard shows a page, a database or a whiteboard as a card.
    LINKS = "links"
    # A fact was derived from an item or a page.
    EVIDENCE = "evidence"
    # An item belongs to a parent item (a comment to its issue), a row to its database.
    PARENT = "parent"
    # An item was imported by a connection.
    IMPORTED_BY = "imported_by"
    # A page, an item or a whiteboard was written by a member.
    AUTHORED_BY = "authored_by"


type Key = tuple[NodeType, uuid.UUID]


@dataclass(frozen=True, slots=True, order=True)
class Edge:
    source: Key
    target: Key
    type: EdgeType


@dataclass(slots=True)
class Node:
    key: Key
    label: str
    kind: str | None = None
    item_type: str | None = None
    project_id: uuid.UUID | None = None
    level_rank: int | None = None
    degree: int | None = None
    icon: str | None = None


@dataclass(slots=True)
class Graph:
    nodes: list[Node] = field(default_factory=list)
    edges: list[Edge] = field(default_factory=list)
    total: int = 0
    truncated: bool = False
    center: Key | None = None


@dataclass(frozen=True, slots=True)
class Cluster:
    project_id: uuid.UUID
    project_name: str
    node_type: NodeType
    kind: str
    count: int


def parse_key(value: str) -> Key:
    node_type, _, raw = value.partition(":")
    try:
        return NodeType(node_type), uuid.UUID(raw)
    except ValueError as exc:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "graph.invalid_node",
            "A node id is a type and an id, for example page:<uuid>",
        ) from exc


def format_key(key: Key) -> str:
    return f"{key[0]}:{key[1]}"


def _node_not_found() -> ApiError:
    return ApiError(status.HTTP_404_NOT_FOUND, "graph.node_not_found", "Node not found")


# --- What the reader can see ------------------------------------------------


@dataclass(slots=True)
class _Reader:
    principal: Principal
    workspace_id: uuid.UUID
    scope: CTE
    connections: set[uuid.UUID]
    people: set[uuid.UUID]
    projects: dict[uuid.UUID, str]
    project_id: uuid.UUID | None = None

    def pages(self) -> Select:
        """Ids of the pages the reader can open, outside the trash."""
        stmt = (
            select(Page.id)
            .join(
                self.scope,
                permissions.content_visible(
                    self.principal,
                    self.scope,
                    Page.project_id,
                    Page.level_rank,
                    audience_id=Page.audience_id,
                ),
            )
            .where(Page.workspace_id == self.workspace_id, Page.trashed_at.is_(None))
        )
        if self.project_id is not None:
            stmt = stmt.where(Page.project_id == self.project_id)
        return stmt

    def items(self) -> Select:
        """Ids of the memory items the reader can read, page mirrors excepted."""
        stmt = (
            select(MemoryItem.id)
            .join(self.scope, access.readable(self.principal, self.scope))
            .where(MemoryItem.kind != MemoryKind.PAGE)
        )
        if self.project_id is not None:
            stmt = stmt.where(MemoryItem.project_id == self.project_id)
        return stmt

    def mirrors(self) -> Select:
        """``(item_id, page_id)`` of the mirrors of the pages the reader can open."""
        return (
            select(MemoryItem.id.label("item_id"), Page.id.label("page_id"))
            .join(Page, cast(Page.id, String) == MemoryItem.external_id)
            .where(MemoryItem.kind == MemoryKind.PAGE, Page.id.in_(self.pages()))
        )

    def whiteboards(self) -> Select:
        """Ids of the whiteboards the reader can open, outside the trash."""
        stmt = (
            select(Whiteboard.id)
            .join(
                self.scope,
                permissions.content_visible(
                    self.principal, self.scope, Whiteboard.project_id, Whiteboard.level_rank
                ),
            )
            .where(Whiteboard.workspace_id == self.workspace_id, Whiteboard.trashed_at.is_(None))
        )
        if self.project_id is not None:
            stmt = stmt.where(Whiteboard.project_id == self.project_id)
        return stmt

    def board_mirrors(self) -> Select:
        """``(item_id, board_id)`` of the mirrors of the whiteboards the reader can open."""
        return (
            select(MemoryItem.id.label("item_id"), Whiteboard.id.label("board_id"))
            .join(Whiteboard, cast(Whiteboard.id, String) == MemoryItem.external_id)
            .where(MemoryItem.kind == MemoryKind.PAGE, Whiteboard.id.in_(self.whiteboards()))
        )

    def item_targets(self) -> Select:
        """Ids of the memory items an edge may lead to: readable items and visible mirrors."""
        mirrors, boards = self.mirrors().subquery(), self.board_mirrors().subquery()
        return (
            union(self.items(), select(mirrors.c.item_id), select(boards.c.item_id))
            .subquery()
            .select()
        )


async def reader(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    *,
    project_id: uuid.UUID | None = None,
) -> _Reader:
    """The graph a caller may see in a workspace (404 without access to it)."""
    await permissions.require_workspace_access(session, principal, workspace_id)
    projects = {
        row.id: row.name
        for row in await session.execute(
            select(Project.id, Project.name).where(
                Project.id.in_(
                    [
                        project.project_id
                        for project in await permissions.list_project_access(
                            session, principal, workspace_id=workspace_id
                        )
                    ]
                )
            )
        )
    }
    if project_id is not None and project_id not in projects:
        raise ApiError(status.HTTP_404_NOT_FOUND, "project.not_found", "Project not found")
    visible_connections = {
        connection.id
        for connection in await connections.list_connections(
            session, principal, workspace_id=workspace_id
        )
    }
    people = set(
        await session.scalars(
            select(WorkspaceMember.user_id).where(WorkspaceMember.workspace_id == workspace_id)
        )
    )
    return _Reader(
        principal=principal,
        workspace_id=workspace_id,
        scope=permissions.access_scope_cte(principal, workspace_id=workspace_id),
        connections=visible_connections,
        people=people,
        projects=projects,
        project_id=project_id,
    )


async def _visible(session: AsyncSession, r: _Reader, keys: Iterable[Key]) -> dict[Key, Key]:
    """Map every key the reader may see to its node key (a page mirror to its page)."""
    keys = set(keys)
    page_ids = {key[1] for key in keys if key[0] is NodeType.PAGE}
    board_ids = {key[1] for key in keys if key[0] is NodeType.WHITEBOARD}
    item_ids = {key[1] for key in keys if key[0] is NodeType.ITEM}
    mirrored = {
        row.id: uuid.UUID(row.external_id)
        for row in await session.execute(
            select(MemoryItem.id, MemoryItem.external_id).where(
                MemoryItem.id.in_(item_ids), MemoryItem.kind == MemoryKind.PAGE
            )
        )
    }
    pages = set(
        await session.scalars(
            select(Page.id).where(
                Page.id.in_(page_ids | set(mirrored.values())), Page.id.in_(r.pages())
            )
        )
    )
    boards = set(
        await session.scalars(
            select(Whiteboard.id).where(
                Whiteboard.id.in_(board_ids | set(mirrored.values())),
                Whiteboard.id.in_(r.whiteboards()),
            )
        )
    )
    items = set(
        await session.scalars(
            select(MemoryItem.id).where(
                MemoryItem.id.in_(item_ids - mirrored.keys()), MemoryItem.id.in_(r.items())
            )
        )
    )
    allowed = {
        NodeType.PAGE: pages,
        NodeType.WHITEBOARD: boards,
        NodeType.ITEM: items,
        NodeType.CONNECTION: r.connections,
        NodeType.PERSON: r.people,
        NodeType.PROJECT: r.projects.keys(),
    }
    visible: dict[Key, Key] = {}
    for key in keys:
        node_type, node_id = key
        if node_id in allowed[node_type]:
            visible[key] = key
        elif node_type is NodeType.ITEM and mirrored.get(node_id) in pages:
            visible[key] = (NodeType.PAGE, mirrored[node_id])
        elif node_type is NodeType.ITEM and mirrored.get(node_id) in boards:
            visible[key] = (NodeType.WHITEBOARD, mirrored[node_id])
    return visible


# --- Edges of a set of nodes ------------------------------------------------


@dataclass(slots=True)
class _Raw:
    edges: list[Edge] = field(default_factory=list)
    capped: bool = False

    async def add(self, session: AsyncSession, stmt: Select, make) -> None:
        rows = (await session.execute(stmt.limit(EDGE_QUERY_CAP))).all()
        self.capped = self.capped or len(rows) == EDGE_QUERY_CAP
        self.edges.extend(make(row) for row in rows)


async def _raw_edges(session: AsyncSession, r: _Reader, frontier: set[Key]) -> _Raw:
    """Every edge touching the frontier whose far end the reader may see.

    The far end is filtered here, so that the cap counts visible rows only (a cut
    neighbourhood must not hint at hidden ones), and mapped by :func:`_visible`.
    """
    pages = [key[1] for key in frontier if key[0] is NodeType.PAGE]
    boards = [key[1] for key in frontier if key[0] is NodeType.WHITEBOARD]
    items = [key[1] for key in frontier if key[0] is NodeType.ITEM]
    conns = [key[1] for key in frontier if key[0] is NodeType.CONNECTION]
    people = [key[1] for key in frontier if key[0] is NodeType.PERSON]
    raw = _Raw()
    page, item = NodeType.PAGE, NodeType.ITEM
    targets = r.item_targets()
    known_people = list(r.people)
    readable_reference = (
        and_(
            PageReference.target_type == ReferenceTarget.PAGE,
            PageReference.target_id.in_(r.pages()),
        )
        | and_(
            PageReference.target_type == ReferenceTarget.MEMORY_ITEM,
            PageReference.target_id.in_(targets),
        )
        | and_(
            PageReference.target_type == ReferenceTarget.WHITEBOARD,
            PageReference.target_id.in_(r.whiteboards()),
        )
    )
    if pages:
        mirrors = select(MemoryItem.id).where(
            MemoryItem.kind == MemoryKind.PAGE,
            MemoryItem.external_id.in_([str(page_id) for page_id in pages]),
        )
        await raw.add(
            session,
            select(PageReference.page_id, PageReference.target_type, PageReference.target_id)
            .where(PageReference.page_id.in_(pages), readable_reference)
            .order_by(PageReference.id),
            lambda row: _reference(row),
        )
        await raw.add(
            session,
            select(PageReference.page_id, PageReference.target_type, PageReference.target_id)
            .where(
                PageReference.page_id.in_(r.pages()),
                (
                    and_(
                        PageReference.target_type == ReferenceTarget.PAGE,
                        PageReference.target_id.in_(pages),
                    )
                    | and_(
                        PageReference.target_type == ReferenceTarget.MEMORY_ITEM,
                        PageReference.target_id.in_(mirrors),
                    )
                ),
            )
            .order_by(PageReference.id),
            lambda row: _reference(row),
        )
        await raw.add(
            session,
            select(FactEvidence.fact_id, FactEvidence.source_id)
            .where(FactEvidence.source_id.in_(mirrors), FactEvidence.fact_id.in_(r.items()))
            .order_by(FactEvidence.id),
            lambda row: Edge((item, row.fact_id), (item, row.source_id), EdgeType.EVIDENCE),
        )
        await raw.add(
            session,
            select(Page.id, Page.created_by_id).where(
                Page.id.in_(pages), Page.created_by_id.in_(known_people)
            ),
            lambda row: Edge(
                (page, row.id), (NodeType.PERSON, row.created_by_id), EdgeType.AUTHORED_BY
            ),
        )
        # Rows and their database, both ways.
        await raw.add(
            session,
            select(Page.id, Page.parent_id)
            .where(
                Page.kind == PageKind.ROW,
                (Page.id.in_(pages) & Page.parent_id.in_(r.pages()))
                | (Page.parent_id.in_(pages) & Page.id.in_(r.pages())),
            )
            .order_by(Page.position, Page.id),
            lambda row: Edge((page, row.id), (page, row.parent_id), EdgeType.PARENT),
        )
        # The whiteboards that show these pages as cards.
        await raw.add(
            session,
            select(
                WhiteboardReference.whiteboard_id,
                WhiteboardReference.target_type,
                WhiteboardReference.target_id,
            )
            .where(
                WhiteboardReference.target_type == ReferenceTarget.PAGE,
                WhiteboardReference.target_id.in_(pages),
                WhiteboardReference.whiteboard_id.in_(r.whiteboards()),
            )
            .order_by(WhiteboardReference.id),
            lambda row: _card(row),
        )
        # The whiteboards kept under these pages.
        await raw.add(
            session,
            select(Whiteboard.id, Whiteboard.parent_page_id)
            .where(Whiteboard.parent_page_id.in_(pages), Whiteboard.id.in_(r.whiteboards()))
            .order_by(Whiteboard.position, Whiteboard.id),
            lambda row: Edge(
                (NodeType.WHITEBOARD, row.id), (page, row.parent_page_id), EdgeType.PARENT
            ),
        )
    if boards:
        board_mirrors = select(MemoryItem.id).where(
            MemoryItem.kind == MemoryKind.PAGE,
            MemoryItem.external_id.in_([str(board_id) for board_id in boards]),
        )
        await raw.add(
            session,
            select(PageReference.page_id, PageReference.target_type, PageReference.target_id)
            .where(
                and_(
                    PageReference.target_type == ReferenceTarget.MEMORY_ITEM,
                    PageReference.target_id.in_(board_mirrors),
                )
                | and_(
                    PageReference.target_type == ReferenceTarget.WHITEBOARD,
                    PageReference.target_id.in_(boards),
                ),
                PageReference.page_id.in_(r.pages()),
            )
            .order_by(PageReference.id),
            lambda row: _reference(row),
        )
        # Their cards, and the whiteboards that show them as cards.
        await raw.add(
            session,
            select(
                WhiteboardReference.whiteboard_id,
                WhiteboardReference.target_type,
                WhiteboardReference.target_id,
            )
            .where(
                (
                    WhiteboardReference.whiteboard_id.in_(boards)
                    & (
                        and_(
                            WhiteboardReference.target_type == ReferenceTarget.PAGE,
                            WhiteboardReference.target_id.in_(r.pages()),
                        )
                        | and_(
                            WhiteboardReference.target_type == ReferenceTarget.WHITEBOARD,
                            WhiteboardReference.target_id.in_(r.whiteboards()),
                        )
                    )
                )
                | (
                    (WhiteboardReference.target_type == ReferenceTarget.WHITEBOARD)
                    & WhiteboardReference.target_id.in_(boards)
                    & WhiteboardReference.whiteboard_id.in_(r.whiteboards())
                )
            )
            .order_by(WhiteboardReference.id),
            lambda row: _card(row),
        )
        await raw.add(
            session,
            select(Whiteboard.id, Whiteboard.parent_page_id).where(
                Whiteboard.id.in_(boards), Whiteboard.parent_page_id.in_(r.pages())
            ),
            lambda row: Edge(
                (NodeType.WHITEBOARD, row.id), (page, row.parent_page_id), EdgeType.PARENT
            ),
        )
        await raw.add(
            session,
            select(FactEvidence.fact_id, FactEvidence.source_id)
            .where(FactEvidence.source_id.in_(board_mirrors), FactEvidence.fact_id.in_(r.items()))
            .order_by(FactEvidence.id),
            lambda row: Edge((item, row.fact_id), (item, row.source_id), EdgeType.EVIDENCE),
        )
        await raw.add(
            session,
            select(Whiteboard.id, Whiteboard.created_by_id).where(
                Whiteboard.id.in_(boards), Whiteboard.created_by_id.in_(known_people)
            ),
            lambda row: Edge(
                (NodeType.WHITEBOARD, row.id),
                (NodeType.PERSON, row.created_by_id),
                EdgeType.AUTHORED_BY,
            ),
        )
    if items:
        await raw.add(
            session,
            select(PageReference.page_id, PageReference.target_type, PageReference.target_id)
            .where(
                PageReference.target_type == ReferenceTarget.MEMORY_ITEM,
                PageReference.target_id.in_(items),
                PageReference.page_id.in_(r.pages()),
            )
            .order_by(PageReference.id),
            lambda row: _reference(row),
        )
        await raw.add(
            session,
            select(FactEvidence.fact_id, FactEvidence.source_id)
            .where(FactEvidence.fact_id.in_(items), FactEvidence.source_id.in_(targets))
            .order_by(FactEvidence.id),
            lambda row: Edge((item, row.fact_id), (item, row.source_id), EdgeType.EVIDENCE),
        )
        await raw.add(
            session,
            select(FactEvidence.fact_id, FactEvidence.source_id)
            .where(FactEvidence.source_id.in_(items), FactEvidence.fact_id.in_(r.items()))
            .order_by(FactEvidence.id),
            lambda row: Edge((item, row.fact_id), (item, row.source_id), EdgeType.EVIDENCE),
        )
        await raw.add(
            session,
            select(MemoryItem.id, MemoryItem.parent_id)
            .where(
                MemoryItem.parent_id.is_not(None),
                (MemoryItem.id.in_(items) | MemoryItem.parent_id.in_(items)),
                MemoryItem.id.in_(r.items()),
                MemoryItem.parent_id.in_(r.items()),
            )
            .order_by(MemoryItem.occurred_at.desc(), MemoryItem.id),
            lambda row: Edge((item, row.id), (item, row.parent_id), EdgeType.PARENT),
        )
        for column, target, edge_type, known in (
            (MemoryItem.connection_id, NodeType.CONNECTION, EdgeType.IMPORTED_BY, r.connections),
            (MemoryItem.author_user_id, NodeType.PERSON, EdgeType.AUTHORED_BY, r.people),
        ):
            await raw.add(
                session,
                select(MemoryItem.id, column.label("target")).where(
                    MemoryItem.id.in_(items), column.in_(list(known))
                ),
                lambda row, target=target, edge_type=edge_type: Edge(
                    (item, row.id), (target, row.target), edge_type
                ),
            )
    if conns:
        await raw.add(
            session,
            select(MemoryItem.id, MemoryItem.connection_id)
            .where(MemoryItem.connection_id.in_(conns), MemoryItem.id.in_(r.items()))
            .order_by(MemoryItem.occurred_at.desc(), MemoryItem.id),
            lambda row: Edge(
                (item, row.id), (NodeType.CONNECTION, row.connection_id), EdgeType.IMPORTED_BY
            ),
        )
    if people:
        await raw.add(
            session,
            select(Page.id, Page.created_by_id)
            .where(Page.created_by_id.in_(people), Page.id.in_(r.pages()))
            .order_by(Page.updated_at.desc(), Page.id),
            lambda row: Edge(
                (page, row.id), (NodeType.PERSON, row.created_by_id), EdgeType.AUTHORED_BY
            ),
        )
        await raw.add(
            session,
            select(MemoryItem.id, MemoryItem.author_user_id)
            .where(MemoryItem.author_user_id.in_(people), MemoryItem.id.in_(r.items()))
            .order_by(MemoryItem.occurred_at.desc(), MemoryItem.id),
            lambda row: Edge(
                (item, row.id), (NodeType.PERSON, row.author_user_id), EdgeType.AUTHORED_BY
            ),
        )
        await raw.add(
            session,
            select(Whiteboard.id, Whiteboard.created_by_id)
            .where(Whiteboard.created_by_id.in_(people), Whiteboard.id.in_(r.whiteboards()))
            .order_by(Whiteboard.updated_at.desc(), Whiteboard.id),
            lambda row: Edge(
                (NodeType.WHITEBOARD, row.id),
                (NodeType.PERSON, row.created_by_id),
                EdgeType.AUTHORED_BY,
            ),
        )
    return raw


def _reference(row) -> Edge:
    source = (NodeType.PAGE, row.page_id)
    if row.target_type is ReferenceTarget.PAGE:
        return Edge(source, (NodeType.PAGE, row.target_id), EdgeType.LINKS)
    if row.target_type is ReferenceTarget.WHITEBOARD:
        return Edge(source, (NodeType.WHITEBOARD, row.target_id), EdgeType.LINKS)
    return Edge(source, (NodeType.ITEM, row.target_id), EdgeType.CITES)


def _card(row) -> Edge:
    target = NodeType.WHITEBOARD if row.target_type is ReferenceTarget.WHITEBOARD else NodeType.PAGE
    return Edge((NodeType.WHITEBOARD, row.whiteboard_id), (target, row.target_id), EdgeType.LINKS)


async def _edges(session: AsyncSession, r: _Reader, frontier: set[Key]) -> tuple[list[Edge], bool]:
    """The visible edges touching the frontier, mirrors turned into their pages."""
    raw = await _raw_edges(session, r, frontier)
    visible = await _visible(
        session, r, {key for edge in raw.edges for key in (edge.source, edge.target)}
    )
    edges = set()
    for edge in raw.edges:
        source, target = visible.get(edge.source), visible.get(edge.target)
        if source is None or target is None or source == target:
            continue
        edge_type = edge.type
        if edge_type is EdgeType.CITES and target[0] in (NodeType.PAGE, NodeType.WHITEBOARD):
            edge_type = EdgeType.LINKS
        edges.add(Edge(source, target, edge_type))
    return sorted(edges), raw.capped


# --- Nodes ------------------------------------------------------------------


async def _nodes(session: AsyncSession, r: _Reader, keys: Iterable[Key]) -> dict[Key, Node]:
    """Labels and attributes of keys already known to be visible."""
    by_type: dict[NodeType, set[uuid.UUID]] = {node_type: set() for node_type in NodeType}
    for node_type, node_id in keys:
        by_type[node_type].add(node_id)
    nodes: dict[Key, Node] = {}
    if by_type[NodeType.PAGE]:
        for row in await session.execute(
            select(Page.id, Page.title, Page.kind, Page.project_id, Page.level_rank).where(
                Page.id.in_(by_type[NodeType.PAGE]), Page.id.in_(r.pages())
            )
        ):
            key = (NodeType.PAGE, row.id)
            nodes[key] = Node(key, row.title, row.kind, None, row.project_id, row.level_rank)
    if by_type[NodeType.WHITEBOARD]:
        for row in await session.execute(
            select(
                Whiteboard.id,
                Whiteboard.title,
                Whiteboard.project_id,
                Whiteboard.level_rank,
                Whiteboard.icon,
            ).where(
                Whiteboard.id.in_(by_type[NodeType.WHITEBOARD]), Whiteboard.id.in_(r.whiteboards())
            )
        ):
            key = (NodeType.WHITEBOARD, row.id)
            nodes[key] = Node(
                key, row.title, "whiteboard", None, row.project_id, row.level_rank, icon=row.icon
            )
    if by_type[NodeType.ITEM]:
        for row in await session.execute(
            select(
                MemoryItem.id,
                MemoryItem.title,
                # Only the start of a body can become a label: a body can be a million characters.
                func.left(MemoryItem.body, 4 * LABEL_LENGTH).label("body"),
                MemoryItem.kind,
                MemoryItem.item_type,
                MemoryItem.project_id,
                MemoryItem.level_rank,
            ).where(MemoryItem.id.in_(by_type[NodeType.ITEM]), MemoryItem.id.in_(r.items()))
        ):
            key = (NodeType.ITEM, row.id)
            label = row.title or excerpt(row.body, LABEL_LENGTH)
            nodes[key] = Node(key, label, row.kind, row.item_type, row.project_id, row.level_rank)
    if by_type[NodeType.CONNECTION]:
        for row in await session.execute(
            select(
                Connection.id, Connection.name, Connection.connector_key, Connection.project_id
            ).where(Connection.id.in_(by_type[NodeType.CONNECTION]))
        ):
            key = (NodeType.CONNECTION, row.id)
            nodes[key] = Node(key, row.name, row.connector_key, None, row.project_id)
    if by_type[NodeType.PERSON]:
        named = await known_people.names(session, r.principal, by_type[NodeType.PERSON])
        for user_id, name in named.items():
            key = (NodeType.PERSON, user_id)
            nodes[key] = Node(key, name)
    for project_id in by_type[NodeType.PROJECT]:
        key = (NodeType.PROJECT, project_id)
        nodes[key] = Node(key, r.projects[project_id], project_id=project_id)
    return nodes


# --- Neighbourhood ----------------------------------------------------------


async def neighbourhood(
    session: AsyncSession, r: _Reader, center: Key, *, depth: int, limit: int, offset: int
) -> Graph:
    """A node, its neighbours (``limit`` of them from ``offset``) and, at depth 2, theirs.

    ``total`` counts the visible neighbours of the center, for paging. At depth
    2 every neighbour adds at most ``limit`` nodes of its own, and the whole
    graph stops at :data:`MAX_NODES` (``truncated``).
    """
    if center[0] is NodeType.PROJECT:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "graph.project_node",
            "A project is opened as an overview: use the project_id of the overview",
        )
    center = (await _visible(session, r, [center])).get(center)
    if center is None:
        raise _node_not_found()
    edges, truncated = await _edges(session, r, {center})
    neighbours = sorted({edge.target if edge.source == center else edge.source for edge in edges})
    graph = Graph(total=len(neighbours), truncated=truncated, center=center)
    selected = {center, *neighbours[offset : offset + limit]}
    kept = {edge for edge in edges if edge.source in selected and edge.target in selected}
    if depth > 1 and len(selected) > 1:
        frontier = selected - {center}
        more, capped = await _edges(session, r, frontier)
        graph.truncated = graph.truncated or capped
        added: dict[Key, int] = {}
        for edge in more:
            near, far = (
                (edge.source, edge.target)
                if edge.source in frontier
                else (edge.target, edge.source)
            )
            if far not in selected:
                if added.get(near, 0) >= limit or len(selected) >= MAX_NODES:
                    graph.truncated = True
                    continue
                added[near] = added.get(near, 0) + 1
                selected.add(far)
            kept.add(edge)
        kept = {edge for edge in kept if edge.source in selected and edge.target in selected}
    nodes = await _nodes(session, r, selected)
    graph.nodes = [nodes[key] for key in sorted(selected) if key in nodes]
    if len(nodes) != len(selected):
        raise _node_not_found()
    graph.edges = sorted(e for e in kept if e.source in nodes and e.target in nodes)
    return graph


# --- Overview ---------------------------------------------------------------


def _edge(s_type: NodeType, s_id, t_type: NodeType, t_id, edge_type: EdgeType) -> Select:
    return select(
        literal(s_type.value, String).label("s_type"),
        s_id.label("s_id"),
        literal(t_type.value, String).label("t_type"),
        t_id.label("t_id"),
        literal(edge_type.value, String).label("type"),
    )


def _edge_sql(r: _Reader) -> CTE:
    """Every visible edge as ``(s_type, s_id, t_type, t_id, type)``."""
    pages, items, mirrors = r.pages(), r.items(), r.mirrors().subquery("mirrors")
    boards = r.board_mirrors().subquery("board_mirrors")
    page, item, person = NodeType.PAGE, NodeType.ITEM, NodeType.PERSON
    board = NodeType.WHITEBOARD
    links = EdgeType.LINKS
    people = list(r.people)
    selects = [
        _edge(page, PageReference.page_id, item, PageReference.target_id, EdgeType.CITES).where(
            PageReference.target_type == ReferenceTarget.MEMORY_ITEM,
            PageReference.page_id.in_(pages),
            PageReference.target_id.in_(items),
        ),
        _edge(page, PageReference.page_id, page, PageReference.target_id, EdgeType.LINKS).where(
            PageReference.target_type == ReferenceTarget.PAGE,
            PageReference.page_id.in_(pages),
            PageReference.target_id.in_(pages),
            PageReference.target_id != PageReference.page_id,
        ),
        _edge(page, PageReference.page_id, page, mirrors.c.page_id, EdgeType.LINKS)
        .join(mirrors, mirrors.c.item_id == PageReference.target_id)
        .where(
            PageReference.target_type == ReferenceTarget.MEMORY_ITEM,
            PageReference.page_id.in_(pages),
            mirrors.c.page_id != PageReference.page_id,
        ),
        _edge(item, FactEvidence.fact_id, item, FactEvidence.source_id, EdgeType.EVIDENCE).where(
            FactEvidence.fact_id.in_(items), FactEvidence.source_id.in_(items)
        ),
        _edge(item, FactEvidence.fact_id, page, mirrors.c.page_id, EdgeType.EVIDENCE)
        .join(mirrors, mirrors.c.item_id == FactEvidence.source_id)
        .where(FactEvidence.fact_id.in_(items)),
        _edge(item, MemoryItem.id, item, MemoryItem.parent_id, EdgeType.PARENT).where(
            MemoryItem.id.in_(items), MemoryItem.parent_id.in_(items)
        ),
        _edge(page, Page.id, person, Page.created_by_id, EdgeType.AUTHORED_BY).where(
            Page.id.in_(pages), Page.created_by_id.in_(people)
        ),
        _edge(item, MemoryItem.id, person, MemoryItem.author_user_id, EdgeType.AUTHORED_BY).where(
            MemoryItem.id.in_(items), MemoryItem.author_user_id.in_(people)
        ),
        _edge(page, Page.id, page, Page.parent_id, EdgeType.PARENT).where(
            Page.kind == PageKind.ROW, Page.id.in_(pages), Page.parent_id.in_(pages)
        ),
        _edge(page, PageReference.page_id, board, boards.c.board_id, EdgeType.LINKS)
        .join(boards, boards.c.item_id == PageReference.target_id)
        .where(
            PageReference.target_type == ReferenceTarget.MEMORY_ITEM,
            PageReference.page_id.in_(pages),
        ),
        _edge(page, PageReference.page_id, board, PageReference.target_id, EdgeType.LINKS).where(
            PageReference.target_type == ReferenceTarget.WHITEBOARD,
            PageReference.page_id.in_(pages),
            PageReference.target_id.in_(r.whiteboards()),
        ),
        _edge(
            board, WhiteboardReference.whiteboard_id, page, WhiteboardReference.target_id, links
        ).where(
            WhiteboardReference.target_type == ReferenceTarget.PAGE,
            WhiteboardReference.whiteboard_id.in_(r.whiteboards()),
            WhiteboardReference.target_id.in_(pages),
        ),
        _edge(
            board, WhiteboardReference.whiteboard_id, board, WhiteboardReference.target_id, links
        ).where(
            WhiteboardReference.target_type == ReferenceTarget.WHITEBOARD,
            WhiteboardReference.whiteboard_id.in_(r.whiteboards()),
            WhiteboardReference.target_id.in_(r.whiteboards()),
            WhiteboardReference.target_id != WhiteboardReference.whiteboard_id,
        ),
        _edge(board, Whiteboard.id, page, Whiteboard.parent_page_id, EdgeType.PARENT).where(
            Whiteboard.id.in_(r.whiteboards()), Whiteboard.parent_page_id.in_(pages)
        ),
        _edge(item, FactEvidence.fact_id, board, boards.c.board_id, EdgeType.EVIDENCE)
        .join(boards, boards.c.item_id == FactEvidence.source_id)
        .where(FactEvidence.fact_id.in_(items)),
        _edge(board, Whiteboard.id, person, Whiteboard.created_by_id, EdgeType.AUTHORED_BY).where(
            Whiteboard.id.in_(r.whiteboards()), Whiteboard.created_by_id.in_(people)
        ),
    ]
    if r.connections:
        selects.append(
            _edge(
                item,
                MemoryItem.id,
                NodeType.CONNECTION,
                MemoryItem.connection_id,
                EdgeType.IMPORTED_BY,
            ).where(MemoryItem.id.in_(items), MemoryItem.connection_id.in_(list(r.connections)))
        )
    return union(*selects).cte("edges")


async def overview(session: AsyncSession, r: _Reader, *, limit: int, offset: int) -> Graph:
    """The ``limit`` most connected nodes from ``offset`` (degree counted on visible edges).

    The edges returned are those between the nodes of this page and the nodes
    of the earlier pages, so a client can grow the picture page by page.
    Nodes without any visible edge are only counted in the clusters.
    """
    edges = _edge_sql(r)
    ends = union_all(
        select(edges.c.s_type.label("node_type"), edges.c.s_id.label("node_id")),
        select(edges.c.t_type, edges.c.t_id),
    ).subquery()
    degrees = (
        select(ends.c.node_type, ends.c.node_id, func.count().label("degree"))
        .group_by(ends.c.node_type, ends.c.node_id)
        .subquery()
    )
    ranked = select(
        degrees,
        func.row_number()
        .over(order_by=(degrees.c.degree.desc(), degrees.c.node_type, degrees.c.node_id))
        .label("rank"),
    ).cte("ranked")
    end = offset + limit
    # The total rides along with the page, so the edges are walked once for both.
    counted = select(ranked, func.count().over().label("total")).subquery()
    rows = (
        await session.execute(
            select(counted)
            .where(counted.c.rank > offset, counted.c.rank <= end)
            .order_by(counted.c.rank)
        )
    ).all()
    if rows:
        total = rows[0].total
    else:
        total = await session.scalar(select(func.count()).select_from(ranked)) or 0
    source, target = ranked.alias("source_rank"), ranked.alias("target_rank")
    edge_rows = (
        await session.execute(
            select(edges)
            .join(
                source,
                and_(source.c.node_type == edges.c.s_type, source.c.node_id == edges.c.s_id),
            )
            .join(
                target,
                and_(target.c.node_type == edges.c.t_type, target.c.node_id == edges.c.t_id),
            )
            .where(
                source.c.rank <= end,
                target.c.rank <= end,
                (source.c.rank > offset) | (target.c.rank > offset),
            )
        )
    ).all()
    keys = [(NodeType(row.node_type), row.node_id) for row in rows]
    nodes = await _nodes(session, r, keys)
    if len(nodes) != len(keys):
        raise _node_not_found()
    for row, key in zip(rows, keys, strict=True):
        nodes[key].degree = row.degree
    return Graph(
        nodes=[nodes[key] for key in keys],
        edges=sorted(
            Edge(
                (NodeType(row.s_type), row.s_id),
                (NodeType(row.t_type), row.t_id),
                EdgeType(row.type),
            )
            for row in edge_rows
        ),
        total=total,
    )


async def clusters(session: AsyncSession, r: _Reader) -> list[Cluster]:
    """How many visible pages and items each project holds, by kind."""
    found = []
    for node_type, model, ids in (
        (NodeType.PAGE, Page, r.pages()),
        (NodeType.ITEM, MemoryItem, r.items()),
    ):
        rows = await session.execute(
            select(model.project_id, model.kind, func.count())
            .where(model.id.in_(ids))
            .group_by(model.project_id, model.kind)
            .order_by(model.project_id, model.kind)
        )
        found.extend(
            Cluster(project_id, r.projects[project_id], node_type, str(kind), count)
            for project_id, kind, count in rows
            if project_id in r.projects
        )
    rows = await session.execute(
        select(Whiteboard.project_id, func.count())
        .where(Whiteboard.id.in_(r.whiteboards()))
        .group_by(Whiteboard.project_id)
        .order_by(Whiteboard.project_id)
    )
    found.extend(
        Cluster(project_id, r.projects[project_id], NodeType.WHITEBOARD, "whiteboard", count)
        for project_id, count in rows
        if project_id in r.projects
    )
    return found
