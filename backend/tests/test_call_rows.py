"""The register of calls: a row for each call started where many people read."""

from .conftest import Api, World
from .mcp_support import connect, ok
from .messaging import create_channel, open_direct
from .test_calls import JITSI, set_calls


async def register(world: World, **config) -> dict:
    made = await world.owner.client.post(
        f"/projects/{world.general}/databases", json={"title": "Calls", "level_rank": 0}
    )
    assert made.status_code == 201, made.text
    database = made.json()
    for name, kind, extra in (
        ("When", "date", {}),
        ("Client", "relation", {"config": config}),
    ):
        if kind == "relation" and not config:
            continue
        added = await world.owner.client.post(
            f"/databases/{database['id']}/properties", json={"name": name, "type": kind, **extra}
        )
        assert added.is_success, added.text
    await set_calls(
        world.owner,
        world.acme,
        calls="rooms",
        call_link_template=JITSI,
        call_database_id=database["id"],
        time_zone="Europe/Rome",
    )
    return (await world.owner.client.get(f"/databases/{database['id']}")).json()


async def start(actor, conversation: dict) -> dict:
    response = await actor.client.post(f"/conversations/{conversation['id']}/calls", json={})
    assert response.status_code == 201, response.text
    return response.json()


def named(database: dict, name: str) -> str:
    return next(prop["id"] for prop in database["properties"] if prop["name"] == name)


async def test_a_call_in_a_channel_gets_its_row(api: Api, world: World) -> None:
    database = await register(world)
    channel = await create_channel(world.owner, world.general, "sales", level_rank=20)
    message = await start(world.owner, channel)
    [row_id] = message["row_ids"]
    row = (await world.owner.client.get(f"/database-rows/{row_id}")).json()
    assert row["title"].startswith("Call: sales, ")
    assert row["level_rank"] == 20
    assert row["values"][named(database, "When")]["start"][:10] in message["created_at"]
    _, token = await api.token(world.owner, include_conversations=True)
    async with connect(token["token"]) as client:
        found = await ok(client, "list_calls", workspace_id=str(world.acme))
        [entry] = found.data["calls"]
        assert (entry["message_id"], entry["row_ids"]) == (message["id"], [row_id])
        later = await ok(client, "list_calls", since="2100-01-01T00:00:00+00:00")
        assert later.data["calls"] == []


async def test_a_call_in_the_chat_of_a_row_is_linked_to_it(world: World) -> None:
    clients = await world.owner.client.post(
        f"/projects/{world.general}/databases", json={"title": "Clients", "level_rank": 0}
    )
    client = await world.owner.client.post(
        f"/databases/{clients.json()['id']}/rows", json={"title": "Rossi"}
    )
    assert client.is_success, client.text
    database = await register(world, database_id=clients.json()["id"])
    chat = await world.editor.client.post(f"/rows/{client.json()['id']}/conversation")
    assert chat.is_success, chat.text
    message = await start(world.editor, chat.json())
    row = (await world.editor.client.get(f"/database-rows/{message['row_ids'][0]}")).json()
    linked = str(row["values"][named(database, "Client")])
    assert client.json()["id"] in linked


async def test_private_calls_and_people_who_cannot_write_leave_no_row(world: World) -> None:
    database = await register(world)
    direct = await open_direct(world.owner, world.acme, world.editor)
    private = await create_channel(
        world.owner, world.general, "board", level_rank=0, is_private=True
    )
    for place in (direct, private):
        assert (await start(world.owner, place))["row_ids"] == []
    trashed = await world.owner.client.delete(f"/pages/{database['id']}")
    assert trashed.is_success, trashed.text
    channel = await create_channel(world.owner, world.general, "sales", level_rank=0)
    started = await start(world.owner, channel)
    assert started["row_ids"] == []
    assert started["call"]["url"]


async def test_the_register_is_a_database_of_the_workspace(world: World) -> None:
    page = await world.owner.client.post(
        f"/projects/{world.general}/pages", json={"title": "Doc", "level_rank": 0}
    )
    refused = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"call_database_id": page.json()["id"]}
    )
    assert refused.status_code == 404
