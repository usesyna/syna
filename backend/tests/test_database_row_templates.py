"""Templates made from a row: new rows start with its page, embedded views included."""

import pytest

from syna.mcp.server import rate_limit

from .conftest import Actor, Api, World
from .database_support import add_property, create_database, create_row
from .mcp_support import call, connect, ok
from .test_database_block_views import block_view, shown_views
from .test_database_view_block import view_block
from .test_page_duplicate import content_of
from .test_whiteboards_embedding import store


@pytest.fixture(autouse=True)
def _fresh_rate_limit() -> None:
    rate_limit.clear()


async def _blocks(actor: Actor, page_id: str) -> dict:
    return (await content_of(actor, page_id))["content"] or {}


async def _model(world: World) -> dict:
    clients = await create_database(world.owner, world.general, "Clients", level_rank=0)
    tasks = await create_database(world.owner, world.general, "Tasks", level_rank=0)
    model = await create_row(world.owner, clients, "Model client", icon="🏢", level_rank=0)
    await store(model["id"], view_block(tasks["id"], tasks["views"][0]["id"]))
    return {"clients": clients, "tasks": tasks, "model": model}


async def test_a_row_starts_with_the_page_of_its_template(world: World) -> None:
    made = await _model(world)
    clients, view_id = made["clients"], made["tasks"]["views"][0]["id"]
    saved = await world.editor.client.post(
        f"/database-rows/{made['model']['id']}/template", json={"name": "Client"}
    )
    assert saved.status_code == 201, saved.text
    template = saved.json()
    assert (template["has_content"], template["icon"], template["title"]) == (True, "🏢", "")
    row = await create_row(world.editor, clients, "Acme", template_id=template["id"])
    assert [block["viewId"] for block in shown_views(await _blocks(world.editor, row["id"]))] == [
        view_id
    ]
    # The template keeps its page when the row changes, until it is saved again.
    await store(
        made["model"]["id"], view_block(made["tasks"]["id"], view_id), view_block(clients["id"])
    )
    again = await create_row(world.editor, clients, "Zulu", template_id=template["id"])
    assert len(shown_views(await _blocks(world.editor, again["id"]))) == 1
    renewed = await world.editor.client.post(
        f"/database-rows/{made['model']['id']}/template", json={"template_id": template["id"]}
    )
    assert renewed.json()["id"] == template["id"]
    latest = await create_row(world.editor, clients, "Yankee", template_id=template["id"])
    assert len(shown_views(await _blocks(world.editor, latest["id"]))) == 2


async def test_the_own_view_of_a_row_stays_with_it(world: World) -> None:
    made = await _model(world)
    own = await block_view(world.owner, made["tasks"], made["model"]["id"])
    await store(made["model"]["id"], view_block(made["tasks"]["id"], own["id"]))
    saved = await world.owner.client.post(
        f"/database-rows/{made['model']['id']}/template", json={"name": "Client"}
    )
    row = await create_row(world.owner, made["clients"], "Acme", template_id=saved.json()["id"])
    [block] = shown_views(await _blocks(world.owner, row["id"]))
    assert not block.get("viewId")


async def test_a_row_fewer_people_read_is_no_template(world: World) -> None:
    clients = await create_database(world.owner, world.general, "Clients", level_rank=0)
    secret = await create_row(world.owner, clients, "Secret", level_rank=20)
    refused = await world.owner.client.post(
        f"/database-rows/{secret['id']}/template", json={"name": "Client"}
    )
    assert refused.status_code == 409, refused.text
    hidden = await world.editor.client.post(
        f"/database-rows/{secret['id']}/template", json={"name": "Client"}
    )
    assert hidden.status_code == 404, hidden.text


async def test_an_agent_saves_a_template_and_starts_rows_from_it(api: Api, world: World) -> None:
    made = await _model(world)
    clients = made["clients"]
    await add_property(world.owner, clients, "City", "text")
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        saved = await ok(client, "save_row_template", row_id=made["model"]["id"], name="Client")
        template = saved.data["template"]
        listed = await ok(client, "get_database", id=clients["id"])
        assert listed.data["templates"] == [template]
        rows = await ok(
            client,
            "create_rows",
            database_id=clients["id"],
            rows=[
                {"title": "Acme", "values": {"City": "Como"}, "template_id": template["id"]},
                {"title": "Plain"},
            ],
        )
        first, plain = [row["id"] for row in rows.data["rows"]]
        page = await ok(client, "get_page", id=first)
        assert f"syna://database/{made['tasks']['id']}/views/" in page.data["markdown"]
    assert shown_views(await _blocks(world.editor, first))
    assert not shown_views(await _blocks(world.editor, plain))
    read = (await world.editor.client.get(f"/database-rows/{first}")).json()
    assert read["icon"] == "🏢"


async def test_an_agent_gives_a_template_the_values_its_rows_start_with(
    api: Api, world: World
) -> None:
    made = await _model(world)
    clients = made["clients"]
    await add_property(world.owner, clients, "City", "text")
    await add_property(world.owner, clients, "Owner", "person")
    _, token = await api.token(world.editor)
    model = made["model"]["id"]
    async with connect(token["token"]) as client:
        saved = await ok(
            client,
            "save_row_template",
            row_id=model,
            name="Monday",
            title="Weekly review",
            values={"City": "Como", "Owner": [str(world.editor.id)]},
        )
        template = saved.data["template"]["id"]
        # Another page for the same template keeps what its rows start with.
        await ok(client, "save_row_template", row_id=model, template_id=template)
        made_rows = await ok(
            client, "create_rows", database_id=clients["id"], rows=[{"template_id": template}]
        )
        row = await ok(client, "get_row", row_id=made_rows.data["rows"][0]["id"])
        assert row.data["row"]["title"] == "Weekly review"
        assert "Como" in row.text
        read = (await world.editor.client.get(f"/database-rows/{row.data['row']['id']}")).json()
        assert [str(world.editor.id)] in read["values"].values()
        await ok(client, "save_row_template", row_id=model, template_id=template, values={})
        made_rows = await ok(
            client, "create_rows", database_id=clients["id"], rows=[{"template_id": template}]
        )
        bare = await ok(client, "get_row", row_id=made_rows.data["rows"][0]["id"])
        assert "Como" not in bare.text
        wrong = await call(
            client, "save_row_template", row_id=model, name="Wrong", values={"Town": "Como"}
        )
        assert "Town" in wrong.error["message"]


async def test_a_property_says_when_the_page_shows_it(api: Api, world: World) -> None:
    clients = await create_database(world.editor, world.general, "Clients", level_rank=0)
    prop = await add_property(world.editor, clients, "Notes", "text")
    assert prop["on_page"] == "auto"
    url = f"/databases/{clients['id']}/properties/{prop['id']}"
    hidden = await world.editor.client.patch(url, json={"on_page": "hidden"})
    assert hidden.json()["on_page"] == "hidden"
    renamed = await world.editor.client.patch(url, json={"name": "Remarks"})
    assert renamed.json()["on_page"] == "hidden"
    assert (await world.editor.client.patch(url, json={"on_page": "never"})).status_code == 422
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        await ok(
            client,
            "update_property",
            database_id=clients["id"],
            property="Remarks",
            on_page="when_filled",
        )
        read = await ok(client, "get_database", id=clients["id"])
        shown = next(item for item in read.data["properties"] if item["id"] == prop["id"])
        assert shown["on_page"] == "when_filled"
