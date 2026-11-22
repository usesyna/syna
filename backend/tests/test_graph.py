"""The knowledge graph: every edge type, depth and bounds, and what each reader may see.

Acme's General project has the default level 10: owner (everything), admin
(20), editor (10), viewer (0). Secret is private to the owner and the admin.
"""

import secrets
import uuid
from dataclasses import dataclass

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audiences import service as audiences
from syna.connections.models import Connection, ConnectionScope
from syna.graph import service
from syna.memory import service as memory
from syna.memory.content import SourceItem, excerpt
from syna.memory.models import FactOrigin, MemoryItem
from syna.messaging import tasks as messaging_tasks

from .conftest import Actor, Api, World
from .database_support import create_database, create_row
from .messaging import create_channel, post
from .test_database_view_block import view_block
from .test_page_memory import create, mirror_of, note, settle
from .test_two_step_domains import require_two_step
from .test_whiteboards import create as create_board
from .test_whiteboards import mirror_of as board_mirror
from .test_whiteboards_embedding import embed, store


@dataclass
class Scene:
    a: str
    b: str
    d: str
    hidden_page: str
    s1: str
    s2: str
    s3: str
    fact: str
    private: str
    connection: str


async def source(
    db: AsyncSession, connection: Connection, external_id: str, level_rank: int, parent=None
) -> str:
    result = await memory.upsert_source_item(
        db,
        connection_id=connection.id,
        project_id=connection.project_id,
        level_rank=level_rank,
        source_type="github",
        item=SourceItem(
            external_id=external_id,
            type="issue",
            title=f"Issue {external_id}",
            parent_external_id=parent,
        ),
    )
    return str(result.item.id)


@pytest.fixture
async def scene(db: AsyncSession, world: World) -> Scene:
    owner = world.owner
    connection = Connection(
        workspace_id=uuid.UUID(world.acme),
        project_id=uuid.UUID(world.general),
        level_rank=0,
        scope=ConnectionScope.SHARED,
        connector_key="github",
        name="GitHub",
        hook_id=secrets.token_hex(16),
        created_by_id=owner.id,
    )
    db.add(connection)
    await db.flush()
    s1 = await source(db, connection, "1", 0)
    s2 = await source(db, connection, "2", 0, parent="1")
    s3 = await source(db, connection, "3", 30, parent="1")
    await db.commit()

    a = await create(owner, world.general, "Page A", level_rank=0)
    b = await create(owner, world.general, "Page B", level_rank=0)
    d = await create(owner, world.general, "Page D", level_rank=0)
    hidden_page = await create(owner, world.general, "Restricted page", level_rank=20)
    private = await note(owner, world.general, "Private conversation", level_rank=0)
    audience = await audiences.create_audience(db, uuid.UUID(world.acme), [owner.id])
    await memory.set_audience(db, [uuid.UUID(private["id"])], audience.id)
    mirror_b = await mirror_of(db, b["id"])
    mirror_d = await mirror_of(db, d["id"])
    fact = await memory.create_fact(
        db,
        None,
        body="Issue 1 is described in page B",
        evidence_ids=[uuid.UUID(s1), mirror_b.id],
        origin=FactOrigin.AUTO,
    )
    await db.commit()
    await settle(
        a["id"],
        [("cite", s1), ("mention", b["id"]), ("cite", mirror_d.id), ("cite", private["id"])],
    )
    await settle(hidden_page["id"], [("mention", a["id"])])
    return Scene(
        a=a["id"],
        b=b["id"],
        d=d["id"],
        hidden_page=hidden_page["id"],
        s1=s1,
        s2=s2,
        s3=s3,
        fact=str(fact.id),
        private=private["id"],
        connection=str(connection.id),
    )


async def around(actor: Actor, world: World, node: str, expect: int = 200, **params) -> dict:
    response = await actor.client.get(f"/workspaces/{world.acme}/graph/nodes/{node}", params=params)
    assert response.status_code == expect, response.text
    return response.json()


async def overview(actor: Actor, workspace: str, expect: int = 200, **params) -> dict:
    response = await actor.client.get(f"/workspaces/{workspace}/graph", params=params)
    assert response.status_code == expect, response.text
    return response.json()


def ids(graph: dict) -> set[str]:
    return {node["id"] for node in graph["nodes"]}


def edges(graph: dict) -> set[tuple[str, str, str]]:
    return {(edge["source"], edge["target"], edge["type"]) for edge in graph["edges"]}


async def test_a_page_links_cites_and_has_an_author(world: World, scene: Scene) -> None:
    graph = await around(world.editor, world, f"page:{scene.a}")

    a = f"page:{scene.a}"
    assert graph["center"] == a
    assert edges(graph) == {
        (a, f"item:{scene.s1}", "cites"),
        (a, f"page:{scene.b}", "links"),
        (a, f"page:{scene.d}", "links"),
        (a, f"person:{world.owner.id}", "authored_by"),
    }
    assert graph["total_neighbours"] == 4
    labels = {node["id"]: node["label"] for node in graph["nodes"]}
    assert labels[f"person:{world.owner.id}"] == "Olivia Owner"
    assert labels[f"item:{scene.s1}"] == "Issue 1"

    # The owner also reads the restricted page and the private conversation.
    as_owner = await around(world.owner, world, a)
    assert as_owner["total_neighbours"] == 6
    assert (f"page:{scene.hidden_page}", a, "links") in edges(as_owner)
    assert (a, f"item:{scene.private}", "cites") in edges(as_owner)


async def test_an_untitled_node_is_named_by_the_start_of_its_body(
    world: World, scene: Scene, db: AsyncSession
) -> None:
    body = "Renewal\n\nof the   contract " + "with Acme and its terms. " * 4000
    fact = await memory.create_fact(
        db, None, body=body, evidence_ids=[uuid.UUID(scene.s1)], origin=FactOrigin.AUTO
    )
    await db.commit()

    graph = await around(world.editor, world, f"item:{scene.s1}")

    labels = {node["id"]: node["label"] for node in graph["nodes"]}
    assert labels[f"item:{fact.id}"] == excerpt(body, service.LABEL_LENGTH)
    assert labels[f"item:{fact.id}"].startswith("Renewal of the contract with Acme")


async def test_an_item_has_evidence_parents_and_its_connection(world: World, scene: Scene) -> None:
    s1 = f"item:{scene.s1}"
    graph = await around(world.editor, world, s1)

    assert edges(graph) == {
        (f"page:{scene.a}", s1, "cites"),
        (f"item:{scene.fact}", s1, "evidence"),
        (f"item:{scene.s2}", s1, "parent"),
        (s1, f"connection:{scene.connection}", "imported_by"),
    }
    connection = next(node for node in graph["nodes"] if node["type"] == "connection")
    assert (connection["label"], connection["kind"]) == ("GitHub", "github")

    fact = await around(world.editor, world, f"item:{scene.fact}")
    assert edges(fact) == {
        (f"item:{scene.fact}", s1, "evidence"),
        (f"item:{scene.fact}", f"page:{scene.b}", "evidence"),
    }
    imported = await around(world.editor, world, f"connection:{scene.connection}")
    assert ids(imported) == {f"connection:{scene.connection}", s1, f"item:{scene.s2}"}

    # The admin (clearance 20) still does not read the level 30 child.
    as_admin = await around(world.admin, world, s1)
    assert f"item:{scene.s3}" not in ids(as_admin)
    as_owner = await around(world.owner, world, s1)
    assert (f"item:{scene.s3}", s1, "parent") in edges(as_owner)


async def test_a_page_mirror_is_the_page(world: World, scene: Scene, db: AsyncSession) -> None:
    mirror = await mirror_of(db, scene.d)

    graph = await around(world.editor, world, f"item:{mirror.id}")

    assert graph["center"] == f"page:{scene.d}"
    assert (f"page:{scene.a}", f"page:{scene.d}", "links") in edges(graph)
    assert not any(node["id"] == f"item:{mirror.id}" for node in graph["nodes"])


async def test_depth_and_paging_of_a_neighbourhood(world: World, scene: Scene) -> None:
    a = f"page:{scene.a}"
    first = await around(world.editor, world, a, limit=2)
    second = await around(world.editor, world, a, limit=2, offset=2)

    assert first["total_neighbours"] == second["total_neighbours"] == 4
    assert len(ids(first) - {a}) == len(ids(second) - {a}) == 2
    assert (ids(first) | ids(second)) == ids(await around(world.editor, world, a))

    deep = await around(world.editor, world, a, depth=2)
    assert f"item:{scene.fact}" in ids(deep)
    assert f"item:{scene.s2}" in ids(deep)
    assert f"connection:{scene.connection}" in ids(deep)
    assert (f"item:{scene.fact}", f"page:{scene.b}", "evidence") in edges(deep)
    assert f"item:{scene.s3}" not in ids(deep)
    assert f"page:{scene.hidden_page}" not in ids(deep)

    narrow = await around(world.editor, world, a, depth=2, limit=1)
    assert narrow["truncated"] is True
    assert len(ids(narrow)) <= 3
    await around(world.editor, world, a, 422, depth=3)


async def test_hidden_nodes_are_not_found(world: World, scene: Scene, db: AsyncSession) -> None:
    for node in (
        f"page:{scene.hidden_page}",
        f"item:{scene.private}",
        f"item:{scene.s3}",
        f"person:{world.outsider.id}",
        f"page:{uuid.uuid4()}",
    ):
        await around(world.editor, world, node, 404)
    await around(world.editor, world, "page:not-a-uuid", 422)
    await around(world.editor, world, f"project:{world.general}", 422)
    # The viewer cannot see shared connections: neither the node nor its edges.
    await around(world.viewer, world, f"connection:{scene.connection}", 404)
    as_viewer = await around(world.viewer, world, f"item:{scene.s1}")
    assert not any(node["type"] == "connection" for node in as_viewer["nodes"])
    # An outsider of the workspace gets nothing at all.
    await around(world.outsider, world, f"page:{scene.a}", 404)
    response = await world.outsider.client.get(f"/workspaces/{world.acme}/graph")
    assert response.status_code == 404


async def test_what_a_conversation_mirrors_is_a_node_only_for_who_reads_it(
    api: Api, world: World, db: AsyncSession
) -> None:
    public = await create_channel(world.editor, world.general, "Launch", level_rank=0)
    private = await create_channel(world.editor, world.general, "Reorg", is_private=True)
    nodes = {}
    for name, conversation in (("public", public), ("private", private)):
        await post(world.editor, conversation, f"the falcon of the {name} channel")
        await messaging_tasks.sync_memory.func(conversation_id=conversation["id"])
        item_id = await db.scalar(
            select(MemoryItem.id).where(MemoryItem.connection_id == uuid.UUID(conversation["id"]))
        )
        nodes[name] = f"item:{item_id}"
    plain, _ = await api.token(world.editor)
    opted, _ = await api.token(world.editor, include_conversations=True)

    async def reached(client: AsyncClient) -> set[str]:
        found = set()
        for name, node in nodes.items():
            response = await client.get(f"/workspaces/{world.acme}/graph/nodes/{node}")
            assert response.status_code in (200, 404), response.text
            if response.status_code == 200:
                found.add(name)
        whole = await client.get(f"/workspaces/{world.acme}/graph", params={"limit": 200})
        assert {name for name, node in nodes.items() if node in ids(whole.json())} <= found
        return found

    assert await reached(world.editor.client) == {"public", "private"}
    # No role opens a private channel; a token needs the conversations option for any of it.
    assert await reached(world.owner.client) == {"public"}
    assert await reached(world.viewer.client) == {"public"}
    assert await reached(opted) == {"public", "private"}
    assert await reached(plain) == set()


async def test_people_appear_only_as_members_of_the_workspace(
    world: World, scene: Scene, db: AsyncSession
) -> None:
    await db.execute(
        update(MemoryItem)
        .where(MemoryItem.id == uuid.UUID(scene.s2))
        .values(author_user_id=world.outsider.id)
    )
    await db.execute(
        update(MemoryItem)
        .where(MemoryItem.id == uuid.UUID(scene.s1))
        .values(author_user_id=world.viewer.id)
    )
    await db.commit()

    graph = await around(world.editor, world, f"item:{scene.s2}")
    assert not any(node["type"] == "person" for node in graph["nodes"])
    s1 = await around(world.editor, world, f"item:{scene.s1}")
    assert (f"item:{scene.s1}", f"person:{world.viewer.id}", "authored_by") in edges(s1)
    person = await around(world.editor, world, f"person:{world.viewer.id}")
    assert ids(person) == {f"person:{world.viewer.id}", f"item:{scene.s1}"}


async def test_the_overview_ranks_by_visible_degree(world: World, scene: Scene) -> None:
    graph = await overview(world.editor, world.acme)

    a, s1 = f"page:{scene.a}", f"item:{scene.s1}"
    degrees = {node["id"]: node["degree"] for node in graph["nodes"]}
    # Page A: B, D, S1, its author; the restricted page and the private item do not count.
    assert degrees[a] == 4
    assert degrees[s1] == 4
    hidden = {f"page:{scene.hidden_page}", f"item:{scene.private}", f"item:{scene.s3}"}
    assert not hidden & set(degrees)
    assert graph["total_nodes"] == len(degrees)
    assert [node["degree"] for node in graph["nodes"]] == sorted(degrees.values(), reverse=True)
    assert edges(graph) >= {(a, s1, "cites"), (f"item:{scene.s2}", s1, "parent")}

    pages = {
        cluster["kind"]: cluster["count"]
        for cluster in graph["clusters"]
        if cluster["node_type"] == "page"
    }
    assert pages == {"doc": 3}
    as_owner = await overview(world.owner, world.acme)
    owner_pages = {
        cluster["kind"]: cluster["count"]
        for cluster in as_owner["clusters"]
        if cluster["node_type"] == "page" and cluster["project_id"] == world.general
    }
    assert owner_pages == {"doc": 4}
    assert as_owner["total_nodes"] > graph["total_nodes"]

    # Paging: the edges of the second page reach back to the first one.
    first = await overview(world.editor, world.acme, limit=2)
    second = await overview(world.editor, world.acme, limit=2, offset=2)
    seen = ids(first) | ids(second)
    assert all(edge[0] in seen and edge[1] in seen for edge in edges(second))
    assert any((edge[0] in ids(first)) != (edge[1] in ids(first)) for edge in edges(second))
    assert not edges(first) & edges(second)


async def test_the_whole_overview_comes_in_one_page_up_to_the_ceiling(
    world: World, scene: Scene
) -> None:
    whole = await overview(world.editor, world.acme, limit=service.OVERVIEW_PAGE_MAX)
    assert len(whole["nodes"]) == whole["total_nodes"]
    first = await overview(world.editor, world.acme, limit=3)
    assert [node["id"] for node in first["nodes"]] == [node["id"] for node in whole["nodes"][:3]]
    assert first["total_nodes"] == whole["total_nodes"]
    # Past the end: nothing, and still the same total.
    beyond = await overview(world.editor, world.acme, offset=whole["total_nodes"])
    assert (beyond["nodes"], beyond["total_nodes"]) == ([], whole["total_nodes"])

    response = await world.editor.client.get(
        f"/workspaces/{world.acme}/graph", params={"limit": service.OVERVIEW_PAGE_MAX + 1}
    )
    assert response.status_code == 422


async def test_a_hub_counts_only_the_leaves_its_reader_can_read(
    world: World, scene: Scene, db: AsyncSession
) -> None:
    """The client folds the leaves of a hub into one node: what it counts is what is returned."""
    connection = await db.get(Connection, uuid.UUID(scene.connection))
    assert connection is not None
    visible = [await source(db, connection, f"leaf-{n}", 0) for n in range(12)]
    hidden = [await source(db, connection, f"secret-{n}", 30) for n in range(5)]
    await db.commit()
    hub = f"connection:{scene.connection}"

    graph = await overview(world.editor, world.acme, limit=service.OVERVIEW_PAGE_MAX)

    leaves = {edge[0] for edge in edges(graph) if edge[1] == hub and edge[2] == "imported_by"}
    assert leaves >= {f"item:{item}" for item in visible}
    assert not leaves & {f"item:{item}" for item in hidden}
    assert not ids(graph) & {f"item:{item}" for item in hidden}
    degrees = {node["id"]: node["degree"] for node in graph["nodes"]}
    assert degrees[hub] == len(leaves)
    # The owner reads the level 30 items: the same hub has more leaves for them.
    as_owner = await overview(world.owner, world.acme, limit=service.OVERVIEW_PAGE_MAX)
    owner_degrees = {node["id"]: node["degree"] for node in as_owner["nodes"]}
    assert owner_degrees[hub] == degrees[hub] + len(hidden) + 1


async def test_a_project_overview_stays_in_the_project(world: World, scene: Scene) -> None:
    await overview(world.editor, world.acme, 404, project_id=world.secret)
    secret = await create(world.owner, world.secret, "Secret plan", level_rank=0)
    await settle(secret["id"], [("mention", scene.a)])

    graph = await overview(world.admin, world.acme, project_id=world.secret)

    assert ids(graph) == {f"page:{secret['id']}", f"person:{world.owner.id}"}
    general = await overview(world.admin, world.acme, project_id=world.general)
    assert f"page:{secret['id']}" not in ids(general)


async def test_a_cut_neighbourhood_never_hints_at_hidden_edges(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = world.owner
    page = await create(owner, world.general, "Public page", level_rank=0)
    hidden = [await note(owner, world.general, f"Hidden {n}", level_rank=30) for n in range(3)]
    await settle(page["id"], [("cite", item["id"]) for item in hidden])
    monkeypatch.setattr(service, "EDGE_QUERY_CAP", 2)

    graph = await around(world.viewer, world, f"page:{page['id']}")

    assert ids(graph) == {f"page:{page['id']}", f"person:{owner.id}"}
    assert graph["truncated"] is False
    assert graph["total_neighbours"] == 1


async def test_whiteboards_and_database_rows_are_nodes(world: World, db: AsyncSession) -> None:
    owner = world.owner
    board = await create_board(owner, world.general, "Architecture", level_rank=0, icon="🏗️")
    hidden_board = await create_board(owner, world.general, "Reorg", level_rank=30, icon="🔐")
    customers = await create_database(owner, world.general, "Customers", level_rank=0)
    row = await create_row(owner, customers, "Acme Corp")
    hidden_row = await create_row(owner, customers, "Hidden Corp", level_rank=30)
    page = await create(owner, world.general, "Overview", level_rank=0)
    mirrors = [(await board_mirror(db, item)).id for item in (board, hidden_board)]
    await settle(page["id"], [("cite", mirror) for mirror in mirrors])

    graph = await around(world.editor, world, f"page:{page['id']}")

    assert (f"page:{page['id']}", f"whiteboard:{board['id']}", "links") in edges(graph)
    assert f"whiteboard:{hidden_board['id']}" not in ids(graph)
    node = next(node for node in graph["nodes"] if node["type"] == "whiteboard")
    assert (node["label"], node["kind"], node["icon"]) == ("Architecture", "whiteboard", "🏗️")
    database = await around(world.editor, world, f"page:{customers['id']}")
    assert edges(database) >= {(f"page:{row['id']}", f"page:{customers['id']}", "parent")}
    assert f"page:{hidden_row['id']}" not in ids(database)
    await around(world.editor, world, f"whiteboard:{hidden_board['id']}", 404)

    whole = await overview(world.editor, world.acme)
    assert f"whiteboard:{board['id']}" in ids(whole)

    def boards(graph: dict) -> list[int]:
        return [c["count"] for c in graph["clusters"] if c["node_type"] == "whiteboard"]

    assert boards(whole) == [1]
    assert boards(await overview(world.owner, world.acme)) == [2]


async def test_nested_and_embedded_whiteboards_and_databases_are_linked_for_who_reads_them(
    world: World,
) -> None:
    owner = world.owner
    page = await create(owner, world.general, "Overview", level_rank=0)
    nested = await create_board(
        owner, world.general, "Sketch", level_rank=0, parent_page_id=page["id"]
    )
    hidden_nested = await create_board(
        owner, world.general, "Reorg", level_rank=30, parent_page_id=page["id"]
    )
    shown = await create_board(owner, world.general, "Architecture", level_rank=0)
    hidden_shown = await create_board(owner, world.general, "Layoffs", level_rank=30)
    customers = await create_database(owner, world.general, "Customers", level_rank=0)
    payroll = await create_database(owner, world.general, "Payroll", level_rank=30)
    await store(
        page["id"],
        embed(shown["id"]),
        embed(hidden_shown["id"]),
        view_block(customers["id"]),
        view_block(payroll["id"]),
    )
    me = f"page:{page['id']}"
    visible = {
        (f"whiteboard:{nested['id']}", me, "parent"),
        (me, f"whiteboard:{shown['id']}", "links"),
        (me, f"page:{customers['id']}", "links"),
    }
    hidden = {
        (f"whiteboard:{hidden_nested['id']}", me, "parent"),
        (me, f"whiteboard:{hidden_shown['id']}", "links"),
        (me, f"page:{payroll['id']}", "links"),
    }

    def content_edges(graph: dict) -> set[tuple[str, str, str]]:
        return {edge for edge in edges(graph) if edge[2] != "authored_by"}

    assert content_edges(await around(world.editor, world, me)) == visible
    assert content_edges(await around(owner, world, me)) == visible | hidden
    assert content_edges(await overview(world.editor, world.acme)) == visible
    assert content_edges(await overview(owner, world.acme)) == visible | hidden
    # From the other end: the board leads back to its page and to the page that shows it.
    assert (f"whiteboard:{nested['id']}", me, "parent") in edges(
        await around(world.editor, world, f"whiteboard:{nested['id']}")
    )
    assert (me, f"whiteboard:{shown['id']}", "links") in edges(
        await around(world.editor, world, f"whiteboard:{shown['id']}")
    )
    await around(world.editor, world, f"whiteboard:{hidden_nested['id']}", 404)


async def test_a_workspace_that_requires_two_step_verification(world: World) -> None:
    await require_two_step(world)

    held = await world.editor.client.get(f"/workspaces/{world.acme}/graph")

    assert (held.status_code, held.json()["code"]) == (403, "workspace.two_step_required")
    assert (await world.owner.client.get(f"/workspaces/{world.acme}/graph")).status_code == 200
