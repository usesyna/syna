"""Knowledge graph: the overview of a workspace or project, and the neighbourhood of a node."""

import uuid
from collections.abc import AsyncIterator
from typing import Annotated, Self

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.principal import PrincipalDep
from syna.db import SessionLocal
from syna.errors import responses
from syna.graph import service
from syna.graph.service import EdgeType, NodeType

router = APIRouter(tags=["graph"])


async def _snapshot() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        yield session


GraphSession = Annotated[AsyncSession, Depends(_snapshot)]


class GraphNode(BaseModel):
    id: str = Field(description="`<type>:<uuid>`, the id used by edges and neighbourhoods.")
    type: NodeType
    ref_id: uuid.UUID = Field(
        description="The id of the page, whiteboard, item, project, connection or user."
    )
    label: str = Field(description="Title, name, or the start of the text of an untitled item.")
    kind: str | None = Field(
        description="Pages: doc, database, row. Whiteboards: whiteboard. Items: source or fact. "
        "Connections: the connector (github, jira...)."
    )
    item_type: str | None = Field(description="Items: issue, pull_request, note, file...")
    project_id: uuid.UUID | None = Field(description="For clustering by project.")
    level_rank: int | None
    icon: str | None = Field(default=None, description="The emoji of a whiteboard.")
    degree: int | None = Field(description="Overview only: visible edges of the node.")

    @classmethod
    def of(cls, node: service.Node) -> Self:
        return cls(
            id=service.format_key(node.key),
            type=node.key[0],
            ref_id=node.key[1],
            label=node.label,
            kind=node.kind,
            item_type=node.item_type,
            project_id=node.project_id,
            level_rank=node.level_rank,
            degree=node.degree,
            icon=node.icon,
        )


class GraphEdge(BaseModel):
    source: str
    target: str
    type: EdgeType

    @classmethod
    def of(cls, edge: service.Edge) -> Self:
        return cls(
            source=service.format_key(edge.source),
            target=service.format_key(edge.target),
            type=edge.type,
        )


class GraphCluster(BaseModel):
    project_id: uuid.UUID
    project_name: str
    node_type: NodeType
    kind: str
    count: int = Field(description="Nodes you can read, with or without edges.")


class GraphNeighbourhood(BaseModel):
    center: str
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    total_neighbours: int = Field(description="Visible neighbours of the center, for paging.")
    offset: int
    limit: int
    truncated: bool = Field(description="Some neighbours of neighbours were left out.")


class GraphOverview(BaseModel):
    nodes: list[GraphNode] = Field(description="The most connected nodes, by degree.")
    edges: list[GraphEdge] = Field(
        description="Edges among the nodes of this page and of the earlier pages."
    )
    clusters: list[GraphCluster]
    total_nodes: int = Field(description="Nodes with at least one visible edge.")
    offset: int
    limit: int


@router.get("/workspaces/{workspace_id}/graph", responses=responses(404))
async def get_graph_overview(
    workspace_id: uuid.UUID,
    principal: PrincipalDep,
    session: GraphSession,
    project_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=service.OVERVIEW_PAGE_MAX)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> GraphOverview:
    """The most connected nodes of the workspace, or of one project, with clusters.

    Up to 3000 nodes come in one page, enough for the whole graph of most
    workspaces. Ask for the next nodes with `offset`: the edges returned connect them to
    the nodes already received. Only what you can read is part of the graph.
    """
    reader = await service.reader(session, principal, workspace_id, project_id=project_id)
    graph = await service.overview(session, reader, limit=limit, offset=offset)
    clusters = await service.clusters(session, reader)
    return GraphOverview(
        nodes=[GraphNode.of(node) for node in graph.nodes],
        edges=[GraphEdge.of(edge) for edge in graph.edges],
        clusters=[
            GraphCluster(
                project_id=cluster.project_id,
                project_name=cluster.project_name,
                node_type=cluster.node_type,
                kind=cluster.kind,
                count=cluster.count,
            )
            for cluster in clusters
        ],
        total_nodes=graph.total,
        offset=offset,
        limit=limit,
    )


@router.get("/workspaces/{workspace_id}/graph/nodes/{node_id}", responses=responses(404))
async def get_graph_neighbourhood(
    workspace_id: uuid.UUID,
    node_id: str,
    principal: PrincipalDep,
    session: GraphSession,
    depth: Annotated[int, Query(ge=1, le=2)] = 1,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> GraphNeighbourhood:
    """A node and its neighbours (`limit` from `offset`), and theirs with `depth=2`.

    `node_id` is `page:<uuid>`, `whiteboard:<uuid>`, `item:<uuid>`,
    `connection:<uuid>` or `person:<uuid>`. A node you cannot read is not found.
    """
    key = service.parse_key(node_id)
    reader = await service.reader(session, principal, workspace_id)
    graph = await service.neighbourhood(
        session, reader, key, depth=depth, limit=limit, offset=offset
    )
    return GraphNeighbourhood(
        center=service.format_key(graph.center) if graph.center else node_id,
        nodes=[GraphNode.of(node) for node in graph.nodes],
        edges=[GraphEdge.of(edge) for edge in graph.edges],
        total_neighbours=graph.total,
        offset=offset,
        limit=limit,
        truncated=graph.truncated,
    )
