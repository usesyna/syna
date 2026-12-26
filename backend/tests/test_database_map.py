"""The map of the databases of a project: what it draws, and for whom."""

import uuid

import pytest
from sqlalchemy import update

from syna.auth.principal import principal_of_token
from syna.databases.project_map import database_map
from syna.db import SessionLocal
from syna.mcp import tools
from syna.mcp.invoke import invoke
from syna.pages.models import Page

from .conftest import Actor, Api, World
from .database_support import add_property, create_database, create_row
from .mcp_support import call, connect, ok
from .test_mcp_databases import _fresh_rate_limit, token  # noqa: F401
from .test_sharing import page


async def read_map(actor: Actor, project_id: str) -> dict:
    response = await actor.client.get(f"/projects/{project_id}/databases/map")
    assert response.status_code == 200, response.text
    return response.json()


def by_title(found: dict) -> dict[str, dict]:
    return {database["title"]: database for database in found["databases"]}


async def test_the_map_draws_columns_rows_and_relations(world: World) -> None:
    deals = await create_database(world.owner, world.general, "Deals", level_rank=0)
    clients = await create_database(world.owner, world.general, "Clients", level_rank=0)
    abroad = await create_database(world.owner, world.secret, "Abroad", level_rank=0)
    both = await add_property(
        world.owner, deals, "Client", "relation", database_id=clients["id"], two_way=True
    )
    parent = await add_property(world.owner, deals, "Parent", "relation", database_id=deals["id"])
    away = await add_property(world.owner, deals, "Branch", "relation", database_id=abroad["id"])
    for title in ("One", "Two"):
        await create_row(world.owner, deals, title)

    found = await read_map(world.owner, world.general)

    drawn = by_title(found)
    assert list(drawn) == ["Clients", "Deals", "Abroad"]
    assert (drawn["Deals"]["rows"], drawn["Clients"]["rows"]) == (2, 0)
    assert [(c["name"], c["type"]) for c in drawn["Deals"]["columns"]][1:] == [
        ("Client", "relation"),
        ("Parent", "relation"),
        ("Branch", "relation"),
    ]
    # Of another project only the name.
    assert (drawn["Abroad"]["columns"], drawn["Abroad"]["rows"]) == ([], None)
    assert drawn["Abroad"]["project_id"] == world.secret
    # The two ends of a relation that goes both ways are one line, whichever comes first.
    ends = {
        frozenset(
            (
                (line["database_id"], line["property_id"]),
                (line["to_database_id"], line["to_property_id"]),
            )
        )
        for line in found["relations"]
    }
    assert len(found["relations"]) == 3
    assert ends == {
        frozenset(
            ((deals["id"], both["id"]), (clients["id"], both["config"]["related_property_id"]))
        ),
        frozenset(((deals["id"], parent["id"]), (deals["id"], None))),
        frozenset(((deals["id"], away["id"]), (abroad["id"], None))),
    }
    assert found["has_more"] is False


async def test_what_a_person_may_not_open_is_not_on_the_map(api: Api, world: World) -> None:
    deals = await create_database(world.owner, world.general, "Deals", level_rank=0)
    salaries = await create_database(world.owner, world.general, "Salaries", level_rank=10)
    abroad = await create_database(world.owner, world.secret, "Abroad", level_rank=0)
    gone = await create_database(world.owner, world.general, "Gone", level_rank=0)
    for name, target in (("Pay", salaries), ("Branch", abroad), ("Old", gone)):
        await add_property(world.owner, deals, name, "relation", database_id=target["id"])
    assert (await world.owner.client.delete(f"/pages/{gone['id']}")).status_code == 204
    await create_row(world.owner, deals, "Open", level_rank=0)
    await create_row(world.owner, deals, "Reserved", level_rank=10)
    trashed = await create_row(world.owner, deals, "Trashed", level_rank=0)
    await world.owner.client.delete(f"/database-rows/{trashed['id']}")

    everything = await read_map(world.owner, world.general)
    assert list(by_title(everything)) == ["Deals", "Salaries", "Abroad"]
    assert by_title(everything)["Deals"]["rows"] == 2

    response = await world.viewer.client.get(f"/projects/{world.general}/databases/map")
    found = response.json()
    assert list(by_title(found)) == ["Deals"]
    assert by_title(found)["Deals"]["rows"] == 1
    # The columns are those of the table; nothing says what is at the other end.
    assert found["relations"] == []
    for hidden in (salaries, abroad, gone):
        assert hidden["id"] not in response.text
        assert hidden["title"] not in response.text

    # The editor reads level 10 but is not in the private project.
    editors = await read_map(world.editor, world.general)
    assert list(by_title(editors)) == ["Deals", "Salaries"]
    assert len(editors["relations"]) == 1

    for actor, project in ((world.viewer, world.secret), (world.outsider, world.general)):
        refused = await actor.client.get(f"/projects/{project}/databases/map")
        assert refused.status_code == 404

    # An agent sees exactly what its person does.
    async with connect(await token(api, world.viewer)) as client:
        seen = await ok(client, "map_databases", project_id=world.general)
        assert [(d["title"], d["rows"]) for d in seen.data["databases"]] == [("Deals", 1)]
        assert seen.data["relations"] == []
        assert "Salaries" not in seen.dump()
        assert "Abroad" not in seen.dump()
        refused = await call(client, "map_databases", project_id=world.secret)
        assert refused.error


async def test_rows_limited_to_people_are_counted_for_each(world: World) -> None:
    deals = await create_database(world.owner, world.general, "Deals", level_rank=0)
    owner = await add_property(world.owner, deals, "Owner", "person")
    await create_row(world.owner, deals, "Theirs", values={owner["id"]: [str(world.viewer.id)]})
    await create_row(world.owner, deals, "Nobody's")
    limited = await world.owner.client.patch(
        f"/databases/{deals['id']}", json={"restricted_by": [owner["id"]]}
    )
    assert limited.is_success, limited.text

    for actor, rows in ((world.owner, 2), (world.viewer, 1)):
        assert by_title(await read_map(actor, world.general))["Deals"]["rows"] == rows


@pytest.mark.parametrize("moved", ["Accounts", "Deals"])
async def test_a_database_that_leaves_meanwhile_takes_only_its_own_count(
    world: World, moved: str
) -> None:
    ids = {}
    for title in ("Accounts", "Deals"):
        database = await create_database(world.owner, world.general, title, level_rank=0)
        await create_row(world.owner, database, "Row", level_rank=0)
        ids[title] = uuid.UUID(database["id"])

    async with SessionLocal() as session, SessionLocal() as other:
        execute = session.execute

        async def after_the_move(statement, *args, **kwargs):
            if "count(" in str(statement):
                # To a project the reader does not open, after the databases were listed.
                await other.execute(
                    update(Page)
                    .where((Page.id == ids[moved]) | (Page.parent_id == ids[moved]))
                    .values(project_id=uuid.UUID(world.secret))
                )
                await other.commit()
            return await execute(statement, *args, **kwargs)

        session.execute = after_the_move
        found = await database_map(session, world.viewer.principal, uuid.UUID(world.general))
    counts = {database.title: database.rows for database in found.databases}
    assert counts == {"Accounts": 1, "Deals": 1} | {moved: 0}


async def test_a_database_made_as_a_page_is_on_the_map(world: World) -> None:
    # Its schema is stored by the first change: until then it has the default one.
    loose = await page(world.owner, world.general, "Loose", kind="database")
    await page(world.owner, world.general, "Row", kind="row", parent_id=loose["id"])
    deals = await create_database(world.owner, world.general, "Deals")
    await add_property(world.owner, deals, "Loose", "relation", database_id=loose["id"])

    found = await read_map(world.owner, world.general)

    drawn = by_title(found)["Loose"]
    assert ([column["type"] for column in drawn["columns"]], drawn["rows"]) == (["title"], 1)
    assert [line["to_database_id"] for line in found["relations"]] == [loose["id"]]


async def test_a_relation_that_goes_both_ways_does_so_across_projects(
    api: Api, world: World
) -> None:
    deals = await create_database(world.owner, world.general, "Deals", level_rank=0)
    abroad = await create_database(world.owner, world.secret, "Abroad", level_rank=0)
    both = await add_property(
        world.owner, deals, "Branch", "relation", database_id=abroad["id"], two_way=True
    )

    found = await read_map(world.owner, world.general)

    [line] = found["relations"]
    assert line["to_property_id"] == both["config"]["related_property_id"]
    assert by_title(found)["Abroad"]["columns"] == []
    async with connect(await token(api, world.owner)) as client:
        assert (
            "Deals . Branch <-> Abroad"
            in (await ok(client, "map_databases", project_id=world.general)).text
        )
    # Once the other end is gone, it goes one way.
    other = both["config"]["related_property_id"]
    removed = await world.owner.client.delete(f"/databases/{abroad['id']}/properties/{other}")
    assert removed.is_success, removed.text
    [line] = (await read_map(world.owner, world.general))["relations"]
    assert line["to_property_id"] is None


async def test_the_rows_a_map_counts_are_held_and_checked_again(api: Api, world: World) -> None:
    deals = await create_database(world.owner, world.general, "Deals", level_rank=0)
    await create_row(world.owner, deals, "Open", level_rank=0)
    reserved = uuid.UUID((await create_row(world.owner, deals, "Reserved", level_rank=10))["id"])
    _, created = await api.token(world.editor)
    async with SessionLocal() as session:
        principal = await principal_of_token(session, uuid.UUID(created["id"]))
    assert principal is not None
    arguments = {"project_id": world.general}

    actor = tools.AssistantActor(uuid.uuid4())
    read = await invoke(principal, actor, "map_databases", arguments)
    assert read.error is None, read.error and read.error.message
    assert read.computed[(Page, (reserved,))]["level_rank"] == 10

    async def raise_row(call: tools.Call, outcome: tools.Outcome) -> tuple:
        raised = await world.owner.client.put(f"/pages/{reserved}/level", json={"level_rank": 20})
        assert raised.status_code == 200, raised.text
        return ()

    refused = await invoke(principal, tools.MCP, "map_databases", arguments, after=raise_row)
    assert refused.outcome is None
    assert (refused.error and refused.error.code) == "server.busy"
