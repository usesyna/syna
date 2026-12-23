"""Views filtered by the page they are shown in: one view of the tasks for every client."""

from .conftest import Api, World
from .database_support import add_property, create_database, create_row, run_query, titles
from .mcp_support import connect, ok


async def _clients(world: World) -> dict:
    clients = await create_database(world.owner, world.general, "Clients", level_rank=0)
    acme = await create_row(world.owner, clients, "Acme", level_rank=0)
    zulu = await create_row(world.owner, clients, "Zulu", level_rank=0)
    secret = await create_row(world.owner, clients, "Secret client", level_rank=20)
    tasks = await create_database(world.owner, world.general, "Tasks", level_rank=0)
    prop = await add_property(world.owner, tasks, "Client", "relation", database_id=clients["id"])
    for title, client in (("Call", acme), ("Invoice", acme), ("Visit", zulu), ("Merge", secret)):
        await create_row(
            world.owner, tasks, title, level_rank=0, values={prop["id"]: [client["id"]]}
        )
    here = {"property": prop["id"], "operator": "contains", "value": "this_page"}
    created = await world.owner.client.post(
        f"/databases/{tasks['id']}/views",
        json={"name": "Of the client", "config": {"filter": {"and": [here]}}},
    )
    assert created.status_code == 201, created.text
    return {
        "clients": clients,
        "acme": acme,
        "zulu": zulu,
        "secret": secret,
        "tasks": tasks,
        "prop": prop,
        "here": here,
        "view": created.json(),
    }


async def test_one_view_shows_the_rows_of_the_page_it_is_in(world: World) -> None:
    made = await _clients(world)
    tasks, view = made["tasks"], made["view"]["id"]
    # Everyone sees the condition as it is: it names no row in particular.
    read = (await world.viewer.client.get(f"/database-views/{view}")).json()
    assert read["config"]["filter"] == {"and": [made["here"]]}
    for actor in (world.owner, world.viewer):
        for client, expected in (("acme", {"Call", "Invoice"}), ("zulu", {"Visit"})):
            shown = await titles(actor, tasks, view_id=view, page_id=made[client]["id"])
            assert set(shown) == expected
    # On the page of the database there is no page to stand for.
    assert await titles(world.owner, tasks, view_id=view) == []
    either = {"or": [made["here"], {"property": "title", "operator": "contains", "value": "a"}]}
    assert await titles(world.owner, tasks, filter=either) == []
    counted = await world.owner.client.post(
        f"/databases/{tasks['id']}/calculations",
        json={
            "view_id": view,
            "page_id": made["acme"]["id"],
            "calculations": {made["prop"]["id"]: "count"},
        },
    )
    assert counted.json()["total"] == 2


async def test_a_page_the_reader_cannot_read_gives_nothing_away(world: World) -> None:
    made = await _clients(world)
    tasks, view = made["tasks"], made["view"]["id"]
    secret = made["secret"]["id"]
    assert await titles(world.owner, tasks, view_id=view, page_id=secret) == ["Merge"]
    unknown = "00000000-0000-4000-8000-000000000000"
    hidden = await run_query(world.viewer, tasks, view_id=view, page_id=secret)
    missing = await run_query(world.viewer, tasks, view_id=view, page_id=unknown)
    assert hidden == missing
    assert hidden["rows"] == []
    assert hidden["total"] == 0


async def test_the_view_of_a_block_stands_for_its_own_page(world: World) -> None:
    made = await _clients(world)
    own = await world.owner.client.post(
        f"/databases/{made['tasks']['id']}/views",
        json={
            "name": "Mine",
            "page_id": made["zulu"]["id"],
            "source_view_id": made["view"]["id"],
        },
    )
    assert own.status_code == 201, own.text
    assert await titles(world.owner, made["tasks"], view_id=own.json()["id"]) == ["Visit"]


async def test_a_rollup_cannot_refer_to_the_page_it_is_shown_in(world: World) -> None:
    made = await _clients(world)
    back = await add_property(
        world.owner, made["clients"], "Tasks", "relation", database_id=made["tasks"]["id"]
    )
    refused = await world.owner.client.post(
        f"/databases/{made['clients']['id']}/properties",
        json={
            "name": "Open tasks",
            "type": "rollup",
            "config": {
                "relation_property_id": back["id"],
                "target_property_id": "title",
                "function": "count",
                "filter": made["here"],
            },
        },
    )
    assert refused.status_code == 422, refused.text


async def test_an_agent_makes_the_view_and_reads_it_for_a_page(api: Api, world: World) -> None:
    made = await _clients(world)
    database_id = made["tasks"]["id"]
    _, token = await api.token(world.owner)
    async with connect(token["token"]) as client:
        created = await ok(
            client,
            "create_view",
            database_id=database_id,
            name="By agent",
            config={
                "locked": True,
                "filter": {"property": "Client", "operator": "contains", "value": "this_page"},
            },
        )
        target = {"database_id": database_id, "view_id": created.data["view"]["id"]}
        rows = await ok(client, "query_database", **target, page_id=made["acme"]["id"])
        sums = await ok(
            client,
            "calculate_database",
            **target,
            page_id=made["zulu"]["id"],
            calculations={"Client": "count"},
        )
        nowhere = await ok(client, "query_database", **target)
    assert {row["title"] for row in rows.data["rows"]} == {"Call", "Invoice"}
    assert sums.data["total"] == 1
    assert nowhere.data["rows"] == []


async def test_a_view_follows_the_page_through_the_related_rows(world: World) -> None:
    """Decisions name a job, and list the client of that job with a rollup."""
    made = await _clients(world)
    jobs = await create_database(world.owner, world.general, "Jobs", level_rank=0)
    client = await add_property(
        world.owner, jobs, "Client", "relation", database_id=made["clients"]["id"]
    )
    decisions = await create_database(world.owner, world.general, "Decisions", level_rank=0)
    job = await add_property(world.owner, decisions, "Job", "relation", database_id=jobs["id"])
    listed = await add_property(
        world.owner,
        decisions,
        "Client",
        "rollup",
        relation_property_id=job["id"],
        target_property_id=client["id"],
        function="show_unique",
    )
    for name, owner, level in (
        ("Tool", "acme", 0),
        ("Course", "acme", 0),
        ("Audit", "zulu", 0),
        ("Merger", "acme", 20),
    ):
        row = await create_row(
            world.owner, jobs, name, level_rank=level, values={client["id"]: [made[owner]["id"]]}
        )
        await create_row(
            world.owner, decisions, f"On {name}", level_rank=0, values={job["id"]: [row["id"]]}
        )
    await create_row(world.owner, decisions, "On nothing", level_rank=0)
    here = {"property": listed["id"], "operator": "contains", "value": "this_page"}

    async def shown(actor, page: str, **leaf) -> set[str]:
        page_id = made[page]["id"]
        return set(await titles(actor, decisions, filter={**here, **leaf}, page_id=page_id))

    assert await shown(world.owner, "acme") == {"On Tool", "On Course", "On Merger"}
    assert await shown(world.owner, "zulu") == {"On Audit"}
    # A job the reader cannot read is no way to its client, nor is a client they cannot read.
    assert await shown(world.viewer, "acme") == {"On Tool", "On Course"}
    assert await shown(world.viewer, "secret") == set()
    left = await shown(world.owner, "acme", operator="does_not_contain")
    assert left == {"On Audit", "On nothing"}
    assert await titles(world.owner, decisions, filter=here) == []


async def test_text_that_reads_this_page_stays_text(world: World) -> None:
    notes = await create_database(world.owner, world.general, "Notes", level_rank=0)
    await create_row(world.owner, notes, "this_page", level_rank=0)
    leaf = {"property": "title", "operator": "equals", "value": "this_page"}
    assert await titles(world.owner, notes, filter=leaf) == ["this_page"]
