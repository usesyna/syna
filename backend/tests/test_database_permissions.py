"""Databases under access control: nothing a caller cannot read leaks through rows,
counts, groups, relations, rollups, formulas, exports or plain text."""

import asyncio
import json
import uuid
from copy import deepcopy
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from syna.config import get_settings
from syna.databases import compute
from syna.databases import rows as rows_service
from syna.databases.models import Database
from syna.pages import service as pages_service

from .conftest import Actor, Api, World, wait_until_blocked
from .database_support import (
    add_property,
    create_database,
    create_row,
    get_row,
    option_id,
    run_query,
    titles,
    update_row,
)


async def raise_level(world: World, row: dict, level: int) -> None:
    response = await world.owner.client.put(f"/pages/{row['id']}/level", json={"level_rank": level})
    assert response.status_code == 200, response.text


@pytest.fixture
async def mixed(world: World) -> dict:
    """A public database (level 0) with two public rows and one raised to Restricted (20)."""
    database = await create_database(world.owner, world.general, "Deals", level_rank=0)
    stage = await add_property(
        world.owner, database, "Stage", "select", options=[{"name": "Open"}, {"name": "Won"}]
    )
    amount = await add_property(world.owner, database, "Amount", "number")
    public = await create_row(
        world.owner, database, "Lemonade stand", values={stage["id"]: "Open", amount["id"]: 5}
    )
    other = await create_row(
        world.owner, database, "Bake sale", values={stage["id"]: "Won", amount["id"]: 7}
    )
    secret = await create_row(
        world.owner, database, "Acquire Globex", values={stage["id"]: "Won", amount["id"]: 900}
    )
    await raise_level(world, secret, 20)
    return {
        "database": database,
        "stage": stage,
        "amount": amount,
        "public": public,
        "other": other,
        "secret": secret,
    }


# --- A raised row inside a readable database --------------------------------


async def test_a_low_clearance_member_never_sees_a_raised_row(world: World, mixed: dict) -> None:
    database, secret = mixed["database"], mixed["secret"]
    viewer = world.viewer

    result = await run_query(viewer, database, group_by=mixed["stage"]["id"])
    assert [row["title"] for row in result["rows"]] == ["Lemonade stand", "Bake sale"]
    assert result["total"] == 2
    won = option_id(mixed["stage"], "Won")
    assert {g["key"]: g["count"] for g in result["groups"]}[won] == 1
    # Even a filter aimed at the hidden row finds nothing and counts nothing.
    aimed = await run_query(
        viewer,
        database,
        filter={"property": mixed["amount"]["id"], "operator": "greater_than", "value": 100},
    )
    assert (aimed["rows"], aimed["total"]) == ([], 0)
    assert await titles(viewer, database, search="Globex") == []

    for response in (
        await viewer.client.get(f"/database-rows/{secret['id']}"),
        await viewer.client.get(f"/database-rows/{secret['id']}/text"),
        await viewer.client.get(f"/pages/{secret['id']}"),
    ):
        assert response.status_code == 404
    export = await viewer.client.get(f"/databases/{database['id']}/export")
    assert "Globex" not in export.text
    assert export.text.count("\n") == 3

    # The admin (clearance 20) sees it.
    assert (await run_query(world.admin, database))["total"] == 3


async def test_editors_cannot_touch_rows_they_cannot_read(world: World, mixed: dict) -> None:
    database, secret, public = mixed["database"], mixed["secret"], mixed["public"]
    editor = world.editor.client  # clearance 10
    base = f"/databases/{database['id']}/rows"

    for response in (
        await editor.patch(
            f"/database-rows/{secret['id']}", json={"base_version": 0, "title": "x"}
        ),
        await editor.delete(f"/database-rows/{secret['id']}"),
        await editor.post(f"/database-rows/{secret['id']}/duplicate"),
        await editor.post(f"/database-rows/{public['id']}/move", json={"before_id": secret["id"]}),
        await editor.post(f"{base}/bulk-trash", json={"row_ids": [public["id"], secret["id"]]}),
        await editor.post(
            f"{base}/bulk-update",
            json={"row_ids": [secret["id"]], "values": {mixed["amount"]["id"]: 1}},
        ),
    ):
        assert response.status_code == 404, response.text
    # Nothing was changed on the way.
    assert (await get_row(world.owner, secret))["title"] == "Acquire Globex"
    assert (await get_row(world.owner, public))["version"] == 0
    # Creating a row above one's clearance is refused.
    above = await editor.post(base, json={"title": "x", "level_rank": 20})
    assert above.status_code == 403


async def test_raising_a_row_is_individual(world: World, mixed: dict) -> None:
    database = mixed["database"]
    row = await create_row(world.editor, database, "Mine")
    assert row["level_rank"] == 0
    raised = await world.editor.client.put(f"/pages/{row['id']}/level", json={"level_rank": 10})
    assert raised.json()["page"]["level_rank"] == 10
    below = await world.editor.client.put(f"/pages/{database['id']}/level", json={"level_rank": 10})
    # The two public rows follow the database; the raised ones already are at least there.
    assert below.json()["raised_descendants"] == 2
    # A row cannot be less confidential than its database.
    lower = await world.owner.client.put(f"/pages/{row['id']}/level", json={"level_rank": 0})
    assert lower.status_code == 409


async def raise_without_committing(db: AsyncSession, owner: Actor, row: dict, level: int) -> None:
    """Raise a row in a transaction the test keeps open: it holds the lock of the tree."""
    found = await pages_service.get_page(db, owner.principal, uuid.UUID(row["id"]))
    await pages_service.change_level(
        db, owner.principal, found, level, confirm_lowering=False, dry_run=False
    )


async def test_a_value_update_waiting_for_a_level_change_is_checked_again(
    world: World, db: AsyncSession
) -> None:
    database = await create_database(world.owner, world.general, "Deals", level_rank=0)
    amount = await add_property(world.owner, database, "Amount", "number")
    row = await create_row(world.owner, database, "Acquire Globex")
    await raise_without_committing(db, world.owner, row, 30)

    writing = asyncio.create_task(
        world.editor.client.patch(
            f"/database-rows/{row['id']}", json={"base_version": 0, "values": {amount["id"]: 5}}
        )
    )
    await wait_until_blocked(writing)
    await db.commit()

    assert (await writing).status_code == 404
    stored = await get_row(world.owner, row)
    assert (stored["version"], stored["values"][amount["id"]]) == (0, None)


async def test_a_bulk_update_waiting_for_a_level_change_is_checked_again(
    world: World, db: AsyncSession
) -> None:
    database = await create_database(world.owner, world.general, "Deals", level_rank=0)
    amount = await add_property(world.owner, database, "Amount", "number")
    public = await create_row(world.owner, database, "Lemonade stand")
    secret = await create_row(world.owner, database, "Acquire Globex")
    await raise_without_committing(db, world.owner, secret, 30)

    writing = asyncio.create_task(
        world.editor.client.post(
            f"/databases/{database['id']}/rows/bulk-update",
            json={"row_ids": [public["id"], secret["id"]], "values": {amount["id"]: 5}},
        )
    )
    await wait_until_blocked(writing)
    await db.commit()

    assert (await writing).status_code == 404
    for row in (public, secret):
        assert (await get_row(world.owner, row))["values"][amount["id"]] is None


# --- Other projects, workspaces, tokens -------------------------------------


async def test_strangers_get_not_found(world: World, api: Api, anonymous: AsyncClient) -> None:
    secret_db = await create_database(world.owner, world.secret, "Board minutes", level_rank=0)
    row = await create_row(world.owner, secret_db, "Layoffs")
    view = secret_db["views"][0]
    # Another workspace, a private project without membership, a token limited to another project.
    limited, _ = await api.token(world.owner, project_ids=[world.general])
    strangers = [world.outsider.client, world.editor.client, limited]
    for client in strangers:
        for response in (
            await client.get(f"/databases/{secret_db['id']}"),
            await client.post(f"/databases/{secret_db['id']}/query", json={}),
            await client.get(f"/databases/{secret_db['id']}/export"),
            await client.get(f"/databases/{secret_db['id']}/views"),
            await client.get(f"/database-rows/{row['id']}"),
            await client.get(f"/database-rows/{row['id']}/text"),
            await client.patch(f"/database-views/{view['id']}", json={"name": "x"}),
            await client.post(
                f"/databases/{secret_db['id']}/import", json={"csv": "Name\nx", "dry_run": False}
            ),
            await client.post(
                f"/databases/{secret_db['id']}/properties", json={"name": "x", "type": "text"}
            ),
        ):
            assert response.status_code == 404, response.text
    assert (await anonymous.get(f"/databases/{secret_db['id']}")).status_code == 401
    listed = (await world.editor.client.get(f"/workspaces/{world.acme}/databases")).json()
    assert "Board minutes" not in [item["title"] for item in listed]
    assert (
        await world.outsider.client.get(f"/workspaces/{world.acme}/databases")
    ).status_code == 404


async def test_a_view_or_template_out_of_reach_answers_like_one_that_does_not_exist(
    world: World, api: Api
) -> None:
    """Addressed by their own id, they say nothing about the database they belong to."""
    secret_db = await create_database(world.owner, world.secret, "Board minutes", level_rank=0)
    view = secret_db["views"][0]
    created = await world.owner.client.post(
        f"/databases/{secret_db['id']}/templates", json={"name": "Minutes"}
    )
    assert created.status_code == 201, created.text
    template = created.json()
    limited, _ = await api.token(world.owner, project_ids=[world.general])

    def calls(client: AsyncClient, view_id: str, template_id: str) -> list:
        return [
            client.patch(f"/database-views/{view_id}", json={"name": "x"}),
            client.post(f"/database-views/{view_id}/move", json={"before_id": None}),
            client.delete(f"/database-views/{view_id}"),
            client.patch(f"/database-templates/{template_id}", json={"name": "x"}),
            client.delete(f"/database-templates/{template_id}"),
        ]

    for client in (world.outsider.client, world.editor.client, limited):
        hidden = [await request for request in calls(client, view["id"], template["id"])]
        missing = [await request for request in calls(client, str(uuid.uuid4()), str(uuid.uuid4()))]
        for unreachable, unknown in zip(hidden, missing, strict=True):
            assert unreachable.status_code == unknown.status_code == 404, unreachable.text
            assert unreachable.json() == unknown.json(), unreachable.request.url
    # Nothing was changed, and who reaches the database keeps the precise answers.
    detail = (await world.owner.client.get(f"/databases/{secret_db['id']}")).json()
    assert [item["name"] for item in detail["views"]] == [view["name"]]
    assert [item["name"] for item in detail["templates"]] == ["Minutes"]


async def test_read_only_tokens_read_but_never_write(world: World, api: Api) -> None:
    database = await create_database(world.editor, world.general)
    row = await create_row(world.editor, database, "Row")
    reader, _ = await api.token(world.editor, read_only=True)

    assert (await reader.get(f"/databases/{database['id']}/query")).status_code == 200
    searched = await reader.get(
        f"/databases/{database['id']}/query", params={"q": '{"search": "Row", "limit": 1}'}
    )
    assert [row["title"] for row in searched.json()["rows"]] == ["Row"]
    garbage = await reader.get(f"/databases/{database['id']}/query", params={"q": "{"})
    assert garbage.status_code == 422
    assert (await reader.get(f"/database-rows/{row['id']}")).status_code == 200
    for response in (
        await reader.post(f"/databases/{database['id']}/rows", json={"title": "x"}),
        await reader.patch(f"/database-rows/{row['id']}", json={"base_version": 0, "title": "x"}),
        await reader.post(f"/databases/{database['id']}/import", json={"csv": "Name\nx"}),
    ):
        assert response.status_code == 403


async def test_a_token_capped_at_a_level_sees_less(world: World, api: Api, mixed: dict) -> None:
    capped, _ = await api.token(world.owner, max_level_rank=0)
    response = await capped.post(f"/databases/{mixed['database']['id']}/query", json={})
    assert [row["title"] for row in response.json()["rows"]] == ["Lemonade stand", "Bake sale"]


# --- Relations, rollups and formulas towards hidden rows --------------------


@pytest.fixture
async def linked(world: World) -> dict:
    """Tasks (level 10) related to Projects: one readable, one raised to 30, one in a private
    project database the editor cannot reach."""
    projects = await create_database(world.owner, world.general, "Projects", level_rank=10)
    budget = await add_property(world.owner, projects, "Budget", "number")
    done = await add_property(world.owner, projects, "Done", "checkbox")
    alpha = await create_row(world.owner, projects, "Alpha", values={budget["id"]: 10})
    falcon = await create_row(
        world.owner, projects, "Project Falcon", values={budget["id"]: 1000, done["id"]: True}
    )
    await raise_level(world, falcon, 30)
    tasks = await create_database(world.owner, world.general, "Tasks", level_rank=10)
    relation = await add_property(
        world.owner,
        tasks,
        "Project",
        "relation",
        database_id=projects["id"],
        two_way=True,
        related_property_name="Tasks",
    )
    task = await create_row(
        world.owner, tasks, "Plan", values={relation["id"]: [alpha["id"], falcon["id"]]}
    )
    lonely = await create_row(
        world.owner, tasks, "Only secret", values={relation["id"]: [falcon["id"]]}
    )
    rollups = {
        name: await add_property(
            world.owner,
            tasks,
            name,
            "rollup",
            relation_property_id=relation["id"],
            target_property_id=target,
            function=function,
        )
        for name, target, function in (
            ("Count", "title", "count"),
            ("Sum", budget["id"], "sum"),
            ("Names", "title", "show_original"),
            ("Checked", done["id"], "percent_checked"),
        )
    }
    names = await add_property(
        world.owner, tasks, "Formula", "formula", expression='format(prop("Project"))'
    )
    size = await add_property(
        world.owner, tasks, "Size", "formula", expression='length(prop("Project"))'
    )
    return {
        "projects": projects,
        "tasks": tasks,
        "relation": relation,
        "alpha": alpha,
        "falcon": falcon,
        "task": task,
        "lonely": lonely,
        "rollups": rollups,
        "names": names,
        "size": size,
    }


async def test_rollup_filter_only_counts_readable_matches(world: World, linked: dict) -> None:
    prop = await add_property(
        world.owner,
        linked["tasks"],
        "Matching",
        "rollup",
        relation_property_id=linked["relation"]["id"],
        target_property_id="title",
        function="count",
        filter={"property": "title", "operator": "ends_with", "value": "falcon"},
    )
    for actor, expected in ((world.owner, 1), (world.editor, 0)):
        values = (await get_row(actor, linked["task"]))["values"]
        assert values[prop["id"]] == {"type": "number", "value": expected}


async def test_rollup_filter_hides_unreadable_reference_operands(
    world: World, linked: dict
) -> None:
    tasks, projects = linked["tasks"], linked["projects"]
    peers = await add_property(
        world.owner, projects, "Peers", "relation", database_id=projects["id"]
    )
    secret = linked["falcon"]["id"]
    await update_row(world.owner, linked["alpha"], values={peers["id"]: [secret]})
    prop = await add_property(
        world.owner,
        tasks,
        "Matching",
        "rollup",
        relation_property_id=linked["relation"]["id"],
        target_property_id="title",
        function="count",
        filter={"property": peers["id"], "operator": "contains", "value": secret},
    )
    for actor, expected in ((world.owner, 1), (world.editor, 0)):
        values = (await get_row(actor, linked["task"]))["values"]
        assert values[prop["id"]] == {"type": "number", "value": expected}
    db_url = f"/databases/{tasks['id']}"
    visible = (await world.editor.client.get(db_url)).json()
    config = next(item["config"] for item in visible["properties"] if item["id"] == prop["id"])
    assert config["filter"]["value"] == "(hidden row)"
    url = f"{db_url}/properties/{prop['id']}"
    saved = await world.editor.client.patch(url, json={"config": config})
    assert saved.status_code == 200
    assert secret not in saved.text
    assert (await get_row(world.owner, linked["task"]))["values"][prop["id"]]["value"] == 1
    await world.owner.client.patch(
        url, json={"config": {"filter": {"property": peers["id"], "operator": "is_empty"}}}
    )
    assert (await get_row(world.editor, linked["task"]))["values"][prop["id"]]["value"] == 1


async def test_relations_and_rollups_only_use_readable_rows(world: World, linked: dict) -> None:
    rollups = linked["rollups"]
    mine = (await get_row(world.editor, linked["task"]))["values"]
    assert mine[linked["relation"]["id"]] == [
        {"id": linked["alpha"]["id"], "title": "Alpha", "icon": None}
    ]
    assert mine[rollups["Count"]["id"]] == {"type": "number", "value": 1}
    assert mine[rollups["Sum"]["id"]] == {"type": "number", "value": 10}
    assert mine[rollups["Names"]["id"]] == {"type": "list", "value": ["Alpha"]}
    assert mine[rollups["Checked"]["id"]] == {"type": "number", "value": 0}
    assert mine[linked["names"]["id"]] == {"type": "text", "value": "Alpha"}
    assert mine[linked["size"]["id"]] == {"type": "number", "value": 1}
    assert "Falcon" not in str(mine)

    owner = (await get_row(world.owner, linked["task"]))["values"]
    assert owner[rollups["Count"]["id"]] == {"type": "number", "value": 2}
    assert owner[rollups["Sum"]["id"]]["value"] == 1010

    # A cell pointing only at hidden rows looks empty, and filters agree with what is shown.
    lonely = (await get_row(world.editor, linked["lonely"]))["values"]
    assert lonely[linked["relation"]["id"]] == []
    assert lonely[rollups["Count"]["id"]]["value"] == 0
    relation_id = linked["relation"]["id"]
    empty = {"property": relation_id, "operator": "is_empty"}
    assert await titles(world.editor, linked["tasks"], filter=empty) == ["Only secret"]
    assert await titles(world.owner, linked["tasks"], filter=empty) == []
    aimed = {"property": relation_id, "operator": "contains", "value": linked["falcon"]["id"]}
    assert await titles(world.editor, linked["tasks"], filter=aimed) == []
    assert await titles(world.owner, linked["tasks"], filter=aimed) == ["Plan", "Only secret"]
    # Sorting or filtering on a rollup works on the readable values too.
    big = {"property": rollups["Sum"]["id"], "operator": "greater_than", "value": 100}
    assert await titles(world.editor, linked["tasks"], filter=big) == []
    # The other side of the two-way relation in the hidden row is not reachable either.
    assert (
        await world.editor.client.get(f"/database-rows/{linked['falcon']['id']}")
    ).status_code == 404
    # Exported text only holds readable titles.
    export = await world.editor.client.get(f"/databases/{linked['tasks']['id']}/export")
    assert "Falcon" not in export.text


async def test_list_formulas_only_read_readable_related_rows(world: World, linked: dict) -> None:
    budgets = await add_property(
        world.owner,
        linked["tasks"],
        "Budgets",
        "formula",
        expression='prop("Project").map(current.prop("Budget")).sum()',
    )
    found = await add_property(
        world.owner,
        linked["tasks"],
        "Done project",
        "formula",
        expression='prop("Project").find(current.prop("Done"))',
    )

    mine = (await get_row(world.editor, linked["task"]))["values"]
    assert mine[budgets["id"]] == {"type": "number", "value": 10}
    assert mine[found["id"]] == {"type": "empty", "value": None}
    owner = (await get_row(world.owner, linked["task"]))["values"]
    assert owner[budgets["id"]] == {"type": "number", "value": 1010}
    assert owner[found["id"]] == {"type": "text", "value": "Project Falcon"}
    # Only hidden rows read exactly like no rows.
    lonely = (await get_row(world.editor, linked["lonely"]))["values"]
    assert lonely[budgets["id"]] == {"type": "number", "value": 0}
    export = await world.editor.client.get(f"/databases/{linked['tasks']['id']}/export")
    assert "1010" not in export.text
    assert "Falcon" not in export.text


async def test_a_relation_to_hidden_rows_reads_exactly_like_an_empty_one(
    world: World, linked: dict
) -> None:
    empty = await create_row(world.owner, linked["tasks"], "Nothing linked")
    computed = [
        prop["id"] for prop in (*linked["rollups"].values(), linked["names"], linked["size"])
    ]

    def cells(row: dict) -> dict:
        return {key: row["values"][key] for key in [linked["relation"]["id"], *computed]}

    lonely = await get_row(world.editor, linked["lonely"])
    assert cells(lonely) == cells(await get_row(world.editor, empty))
    queried = {row["id"]: row for row in (await run_query(world.editor, linked["tasks"]))["rows"]}
    assert cells(queried[linked["lonely"]["id"]]) == cells(queried[empty["id"]])


async def test_relations_into_a_private_project_stay_hidden(world: World) -> None:
    vault = await create_database(world.owner, world.secret, "Vault", level_rank=0)
    amount = await add_property(world.owner, vault, "Amount", "number")
    gold = await create_row(world.owner, vault, "Gold bars")
    tasks = await create_database(world.owner, world.general, "Tasks", level_rank=0)
    relation = await add_property(world.owner, tasks, "Asset", "relation", database_id=vault["id"])
    count = await add_property(
        world.owner,
        tasks,
        "Assets",
        "rollup",
        relation_property_id=relation["id"],
        target_property_id="title",
        function="count",
        filter={"property": amount["id"], "operator": "is_empty"},
    )
    task = await create_row(world.owner, tasks, "Count", values={relation["id"]: [gold["id"]]})

    values = (await get_row(world.editor, task))["values"]
    assert values[relation["id"]] == []
    assert values[count["id"]] == {"type": "number", "value": 0}
    removed = await world.owner.client.delete(f"/databases/{vault['id']}/properties/{amount['id']}")
    assert removed.status_code == 200
    assert "no longer exists" in (await get_row(world.owner, task))["values"][count["id"]]["error"]
    assert (await get_row(world.editor, task))["values"][count["id"]] == values[count["id"]]
    # The editor cannot add a relation to the vault either.
    refused = await world.editor.client.patch(
        f"/database-rows/{task['id']}",
        json={"base_version": 0, "values": {relation["id"]: [gold["id"]]}},
    )
    assert refused.status_code == 422
    # Nor create a relation property pointing at it.
    blocked = await world.editor.client.post(
        f"/databases/{tasks['id']}/properties",
        json={"name": "Peek", "type": "relation", "config": {"database_id": vault["id"]}},
    )
    assert blocked.status_code == 422
    vault_url = f"/pages/{vault['id']}"
    assert (await world.owner.client.delete(vault_url)).status_code == 204
    assert (await world.owner.client.post(f"{vault_url}/purge")).status_code == 204
    assert (await get_row(world.editor, task))["values"][count["id"]] == values[count["id"]]


async def test_updates_keep_the_links_the_caller_cannot_see(world: World, linked: dict) -> None:
    beta = await create_row(world.owner, linked["projects"], "Beta")
    relation_id = linked["relation"]["id"]

    await update_row(world.editor, linked["task"], {relation_id: [beta["id"]]})

    editor_view = (await get_row(world.editor, linked["task"]))["values"][relation_id]
    assert [item["title"] for item in editor_view] == ["Beta"]
    owner_view = (await get_row(world.owner, linked["task"]))["values"][relation_id]
    assert sorted(item["title"] for item in owner_view) == ["Beta", "Project Falcon"]
    # The two-way side of the hidden row still points back to the task.
    falcon = (await get_row(world.owner, linked["falcon"]))["values"]
    tasks_prop = next(key for key, value in falcon.items() if isinstance(value, list))
    assert linked["task"]["id"] in [item["id"] for item in falcon[tasks_prop]]


async def test_templates_only_show_and_apply_the_links_the_caller_can_read(
    world: World, linked: dict
) -> None:
    tasks, relation_id = linked["tasks"], linked["relation"]["id"]
    alpha, falcon = linked["alpha"]["id"], linked["falcon"]["id"]
    created = await world.owner.client.post(
        f"/databases/{tasks['id']}/templates",
        json={"name": "Linked", "values": {relation_id: [alpha, falcon]}},
    )
    assert created.status_code == 201, created.text
    template = created.json()
    url = f"/database-templates/{template['id']}"

    async def stored_for(client: AsyncClient) -> dict:
        detail = (await client.get(f"/databases/{tasks['id']}")).json()
        listed = (await client.get(f"/databases/{tasks['id']}/templates")).json()
        assert detail["templates"][0]["values"] == listed[0]["values"]
        return listed[0]["values"]

    assert await stored_for(world.editor.client) == {relation_id: [alpha]}
    assert "Falcon" not in str(await stored_for(world.editor.client))
    assert falcon not in str(await stored_for(world.editor.client))
    assert await stored_for(world.owner.client) == {relation_id: [alpha, falcon]}

    # Applying it only links what the person applying it can read.
    row = await create_row(world.editor, tasks, "From template", template_id=template["id"])
    owner_view = (await get_row(world.owner, row))["values"][relation_id]
    assert [item["title"] for item in owner_view] == ["Alpha"]

    # Editing it keeps the links the editor cannot see.
    edited = await world.editor.client.patch(url, json={"values": {relation_id: []}})
    assert edited.status_code == 200, edited.text
    assert edited.json()["values"] == {}
    assert await stored_for(world.owner.client) == {relation_id: [falcon]}
    full = await create_row(world.owner, tasks, "Owner copy", template_id=template["id"])
    owner_view = (await get_row(world.owner, full))["values"][relation_id]
    assert [item["title"] for item in owner_view] == ["Project Falcon"]


async def _template_values(actor: Actor, database: dict) -> dict:
    listed = await actor.client.get(f"/databases/{database['id']}/templates")
    assert listed.status_code == 200, listed.text
    return listed.json()[0]["values"]


async def test_a_retyped_relation_does_not_expose_the_links_of_a_template(
    world: World, linked: dict, db: AsyncSession
) -> None:
    tasks, relation_id = linked["tasks"], linked["relation"]["id"]
    alpha, falcon = linked["alpha"]["id"], linked["falcon"]["id"]
    created = await world.owner.client.post(
        f"/databases/{tasks['id']}/templates",
        json={"name": "Linked", "values": {relation_id: [alpha, falcon]}},
    )
    assert created.status_code == 201, created.text

    conversion_url = f"/databases/{tasks['id']}/properties/{relation_id}/convert"
    preview = await world.owner.client.post(conversion_url, json={"type": "text", "dry_run": True})
    assert preview.status_code == 200, preview.text
    assert set(preview.json()["affected_rollups"]) == set(linked["rollups"])
    refused = await world.owner.client.post(conversion_url, json={"type": "text"})
    assert refused.status_code == 409
    converted = await world.owner.client.post(
        conversion_url,
        json={
            "type": "text",
            "preview_token": preview.json()["preview_token"],
            "confirm_loss": True,
        },
    )
    assert converted.status_code == 200, converted.text
    task = await get_row(world.editor, linked["task"])
    queried = await run_query(world.editor, tasks, search="Plan")
    for rollup in linked["rollups"].values():
        error = {"error": "The relation of this rollup no longer exists"}
        assert task["values"][rollup["id"]] == error
        assert queried["rows"][0]["values"][rollup["id"]] == error
    # The template's cell is converted with the rows': a relation does not survive as text.
    assert falcon not in str(await _template_values(world.editor, tasks))
    assert await _template_values(world.owner, tasks) == {}
    stored = await db.scalar(
        text("SELECT values FROM database_templates WHERE id = :id"), {"id": created.json()["id"]}
    )
    assert stored == {}

    # A cell left from before, holding the old ids, does not fit a text property: never shown.
    await db.execute(
        text("UPDATE database_templates SET values = CAST(:values AS jsonb) WHERE id = :id"),
        {"values": json.dumps({relation_id: [alpha, falcon]}), "id": created.json()["id"]},
    )
    await db.commit()
    assert await _template_values(world.editor, tasks) == {}
    row = await create_row(world.editor, tasks, "From template", template_id=created.json()["id"])
    assert falcon not in str(await get_row(world.owner, row))


async def test_a_removed_property_does_not_expose_its_template_value(
    world: World, db: AsyncSession
) -> None:
    database = await create_database(world.owner, world.general, "Deals", level_rank=10)
    plan = await add_property(world.owner, database, "Plan", "text")
    created = await world.owner.client.post(
        f"/databases/{database['id']}/templates",
        json={"name": "Deal", "values": {plan["id"]: "Acquire Globex"}},
    )
    assert created.status_code == 201, created.text
    template_id = created.json()["id"]

    deleted = await world.owner.client.delete(
        f"/databases/{database['id']}/properties/{plan['id']}"
    )
    assert deleted.status_code == 200, deleted.text
    assert await _template_values(world.editor, database) == {}
    # Restored within the retention, the value comes back.
    await world.owner.client.post(f"/databases/{database['id']}/properties/{plan['id']}/restore")
    assert await _template_values(world.editor, database) == {plan["id"]: "Acquire Globex"}

    # Past the retention the property leaves the schema, and its template cells with it.
    await world.owner.client.delete(f"/databases/{database['id']}/properties/{plan['id']}")
    await db.execute(
        text(
            "UPDATE databases SET properties = (SELECT jsonb_agg(CASE WHEN p ->> 'id' = :pid "
            "THEN jsonb_set(p, '{deleted_at}', to_jsonb(CAST(:old AS text))) ELSE p END) "
            "FROM jsonb_array_elements(properties) p) WHERE id = :id"
        ),
        {"pid": plan["id"], "old": "2020-01-01T00:00:00+00:00", "id": database["id"]},
    )
    await db.commit()
    await add_property(world.owner, database, "Other", "text")
    schema = (await world.owner.client.get(f"/databases/{database['id']}")).json()
    assert plan["id"] not in str(schema["properties"])
    stored = await db.scalar(
        text("SELECT values FROM database_templates WHERE id = :id"), {"id": template_id}
    )
    assert stored == {}

    # A value for a property the schema does not know is never shown.
    await db.execute(
        text("UPDATE database_templates SET values = CAST(:values AS jsonb) WHERE id = :id"),
        {"values": json.dumps({plan["id"]: "Acquire Globex"}), "id": template_id},
    )
    await db.commit()
    assert await _template_values(world.editor, database) == {}


async def test_duplicates_only_copy_what_the_caller_sees(world: World, linked: dict) -> None:
    response = await world.editor.client.post(f"/database-rows/{linked['task']['id']}/duplicate")
    copy = response.json()
    owner_view = (await get_row(world.owner, copy))["values"][linked["relation"]["id"]]
    assert [item["title"] for item in owner_view] == ["Alpha"]


async def test_plain_text_for_indexing_stays_within_the_row_audience(
    world: World, linked: dict, db: AsyncSession
) -> None:
    # Without a principal the text only holds the row's own values: nothing it reads
    # from related rows, which could be raised or moved without the text following.
    text = await rows_service.row_text(db, uuid.UUID(linked["task"]["id"]))
    assert text == "Plan"
    owner_text = (
        await world.owner.client.get(f"/database-rows/{linked['task']['id']}/text")
    ).json()
    assert "Project Falcon" in owner_text["text"]


async def test_group_counts_only_count_readable_rows(world: World, linked: dict) -> None:
    status_ = await add_property(world.owner, linked["projects"], "Status", "status")
    result = await run_query(world.editor, linked["projects"], group_by=status_["id"])
    # The rows existed before the property: they are in the "no value" group.
    assert {g["key"]: g["count"] for g in result["groups"]}[None] == 1
    assert result["total"] == 1
    owner = await run_query(world.owner, linked["projects"], group_by=status_["id"])
    assert {g["key"]: g["count"] for g in owner["groups"]}[None] == 2


# --- Files ------------------------------------------------------------------


@pytest.fixture
def storage_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "blobs"
    monkeypatch.setattr(get_settings(), "storage_dir", root)
    return root


async def test_files_above_clearance_are_hidden_and_kept(world: World, storage_dir: Path) -> None:
    async def upload(name: str, level: int) -> str:
        response = await world.owner.client.post(
            f"/projects/{world.general}/attachments",
            files={"file": (name, b"data", "text/plain")},
            data={"level_rank": str(level)},
        )
        assert response.status_code == 201, response.text
        return response.json()["id"]

    open_file, secret_file = await upload("plan.txt", 10), await upload("salaries.txt", 30)
    database = await create_database(world.owner, world.general, level_rank=10)
    files = await add_property(world.owner, database, "Files", "files")
    row = await create_row(
        world.owner, database, "Docs", values={files["id"]: [open_file, secret_file]}
    )

    cell = (await get_row(world.editor, row))["values"][files["id"]]
    assert [item["file_name"] for item in cell] == ["plan.txt"]
    refused = await world.editor.client.patch(
        f"/database-rows/{row['id']}",
        json={"base_version": 0, "values": {files["id"]: [secret_file]}},
    )
    assert refused.status_code == 422
    await update_row(world.editor, row, {files["id"]: []})
    owner_cell = (await get_row(world.owner, row))["values"][files["id"]]
    assert [item["file_name"] for item in owner_cell] == ["salaries.txt"]
    empty = {"property": files["id"], "operator": "is_empty"}
    assert await titles(world.editor, database, filter=empty) == ["Docs"]
    assert await titles(world.owner, database, filter=empty) == []


async def test_rollup_subpages_respect_private_and_published_audiences(
    world: World, linked: dict, db: AsyncSession
) -> None:
    from syna.databases.compute import Computer, Reader

    parent = linked["alpha"]["id"]
    children = await add_property(world.owner, linked["projects"], "Children", "sub_pages")
    response = await world.owner.client.post(
        f"/projects/{world.general}/pages",
        json={"parent_id": parent, "private": True, "title": "Private child"},
    )
    assert response.status_code == 201, response.text
    config = {
        "relation_property_id": linked["relation"]["id"],
        "target_property_id": children["id"],
    }
    names = await add_property(
        world.owner, linked["tasks"], "Children", "rollup", function="show_unique", **config
    )
    count = await add_property(
        world.owner,
        linked["tasks"],
        "With children",
        "rollup",
        function="count",
        filter={"property": children["id"], "operator": "is_not_empty"},
        **config,
    )
    for actor, expected in ((world.editor, []), (world.owner, ["Private child"])):
        cells = (await get_row(actor, linked["task"]))["values"]
        assert cells[names["id"]]["value"] == expected
        assert cells[count["id"]]["value"] == len(expected)
    # Even the owner reads only the confirmed pages when computing a publication.
    computer = Computer(db, Reader(world.owner.principal, published_pages=[uuid.UUID(parent)]))
    await computer.load_rows([uuid.UUID(parent)])
    assert await computer.readable_subpages(computer.rows[uuid.UUID(parent)]) == []


async def test_rollup_text_uuids_are_literal_regardless_of_page_existence(
    world: World, linked: dict, db: AsyncSession
) -> None:
    notes = await add_property(world.editor, linked["projects"], "Notes", "text")
    operands = [linked["falcon"]["id"], str(uuid.uuid4())]
    roll = await add_property(
        world.editor,
        linked["tasks"],
        "Literal UUIDs",
        "rollup",
        relation_property_id=linked["relation"]["id"],
        target_property_id="title",
        function="count",
        filter={
            "or": [
                {"property": notes["id"], "operator": "contains", "value": value}
                for value in operands
            ]
        },
    )
    response = await world.editor.client.get(f"/databases/{linked['tasks']['id']}")
    shown = next(item for item in response.json()["properties"] if item["id"] == roll["id"])
    assert [leaf["value"] for leaf in shown["config"]["filter"]["or"]] == operands

    # Before operand types were saved, either UUID might have named a converted reference.
    database = await db.get(Database, uuid.UUID(linked["tasks"]["id"]))
    properties = deepcopy(database.properties)
    stored = next(item for item in properties if item["id"] == roll["id"])
    for leaf in stored["config"]["filter"]["or"]:
        del leaf["reference"]
    database.properties = properties
    await db.commit()
    response = await world.editor.client.get(f"/databases/{linked['tasks']['id']}")
    shown = next(item for item in response.json()["properties"] if item["id"] == roll["id"])
    assert [leaf["value"] for leaf in shown["config"]["filter"]["or"]] == ["(hidden row)"] * 2
    prop_url = f"/databases/{linked['tasks']['id']}/properties/{roll['id']}"
    kept = shown["config"]["filter"]["or"][1]
    replacement = {"property": notes["id"], "operator": "contains", "value": "repaired"}
    invalid = await world.owner.client.patch(
        prop_url, json={"config": {"filter": {"or": [{**replacement, "value": 42}, kept]}}}
    )
    assert invalid.status_code == 422
    assert "expected text" in invalid.json()["detail"]
    fixed = await world.owner.client.patch(
        prop_url, json={"config": {"filter": {"or": [replacement, kept]}}}
    )
    assert fixed.status_code == 200, fixed.text
    assert fixed.json()["config"]["filter"]["or"] == [replacement, kept]
    assert all(value not in fixed.text + invalid.text for value in operands)
    await db.refresh(database)
    stored = next(item for item in database.properties if item["id"] == roll["id"])
    assert stored["config"]["filter"]["or"][1]["value"] == operands[1]


@pytest.mark.parametrize("operator", ["is_empty", "does_not_contain"])
async def test_hidden_rollup_references_cost_the_same_as_empty(
    world: World,
    db: AsyncSession,
    operator: str,
) -> None:
    database = await create_database(world.owner, world.general, "Links", level_rank=0)
    links = await add_property(
        world.owner, database, "Peers", "relation", database_id=database["id"]
    )
    hidden = await create_row(world.owner, database, "Hidden", level_rank=20)
    empty = await create_row(world.owner, database, "Empty")
    linked = await create_row(world.owner, database, "Linked", values={links["id"]: [hidden["id"]]})
    parents = [
        await create_row(world.owner, database, "Parent", values={links["id"]: [item["id"]]})
        for item in (empty, linked)
    ]
    prop = await add_property(
        world.owner,
        database,
        "Matching",
        "rollup",
        relation_property_id=links["id"],
        target_property_id="title",
        function="count",
        filter={"property": links["id"], "operator": operator, "value": hidden["id"]},
    )
    boundary = 2 + compute.MAX_RELATIONS + (compute.MAX_RELATIONS if operator == "is_empty" else 1)
    for budget in (3, boundary - 1, boundary):
        for parent in parents:
            computer = compute.Computer(db, compute.Reader(world.editor.principal))
            row_id = uuid.UUID(parent["id"])
            await computer.load_rows([row_id])
            schema = await computer.schema(uuid.UUID(database["id"]))
            computer.budget = budget
            cell = await computer.cell(computer.rows[row_id], schema, schema.require(prop["id"]))
            if budget == boundary:
                assert cell == {"type": "number", "value": 1}
            else:
                assert cell["code"] == "too_large"
