"""The conversation of a database row: whoever can open the row reads it, and nobody else."""

import pytest

from syna.mcp.server import rate_limit

from .conftest import Actor, Api, World
from .database_support import create_database
from .mcp_support import call, connect, ok
from .messaging import history, post


@pytest.fixture(autouse=True)
def _fresh_rate_limit() -> None:
    rate_limit.clear()


async def new_row(world: World, title: str = "Acme", **body) -> dict:
    database = await create_database(world.owner, world.general, "Clients", level_rank=0)
    made = await world.owner.client.post(
        f"/databases/{database['id']}/rows", json={"title": title, **body}
    )
    assert made.status_code == 201, made.text
    return made.json()


async def chat(actor: Actor, row: dict, expect: int = 200) -> dict:
    response = await actor.client.post(f"/rows/{row['id']}/conversation")
    assert response.status_code == expect, response.text
    return response.json()


async def reads(actor: Actor, conversation: dict) -> int:
    return (await actor.client.get(f"/conversations/{conversation['id']}")).status_code


async def test_a_row_has_one_conversation_that_its_readers_share(world: World) -> None:
    row = await new_row(world)
    url = f"/rows/{row['id']}/conversation"
    assert (await world.viewer.client.get(url)).json() is None
    opened = await chat(world.editor, row)
    assert (opened["name"], opened["page_id"], opened["level_rank"]) == ("Acme", row["id"], 0)
    assert (await chat(world.viewer, row))["id"] == opened["id"]
    await post(world.viewer, opened, "They called")
    assert [m["body"] for m in (await history(world.editor, opened))["items"] if m["body"]] == [
        "They called"
    ]
    await chat(world.outsider, row, expect=404)
    assert await reads(world.outsider, opened) == 404
    # It is found from its row, not among the channels, and takes its new name.
    channels = await world.editor.client.get(f"/workspaces/{world.acme}/channels")
    assert opened["id"] not in {item["id"] for item in channels.json()}
    await world.owner.client.patch(f"/pages/{row['id']}", json={"title": "Acme Spa"})
    assert (await chat(world.viewer, row))["name"] == "Acme Spa"
    # Its access is the one of the row: it is not a setting.
    changed = await world.owner.client.patch(
        f"/conversations/{opened['id']}", json={"level_rank": 20}
    )
    assert (changed.status_code, changed.json()["code"]) == (409, "conversation.of_row")


async def test_the_conversation_closes_with_its_row(world: World) -> None:
    row = await new_row(world)
    opened = await chat(world.editor, row)
    await post(world.editor, opened, "Before")
    raised = await world.owner.client.put(
        f"/pages/{row['id']}/level", json={"level_rank": 30}
    )
    assert raised.status_code == 200, raised.text
    for actor in (world.editor, world.viewer, world.owner):
        assert await reads(actor, opened) == 404
    await chat(world.editor, row, expect=404)
    assert (await chat(world.owner, row))["level_rank"] == 30
    assert await reads(world.owner, opened) == 200
    assert await reads(world.editor, opened) == 404

    other = await new_row(world, "Gone")
    talk = await chat(world.editor, other)
    trashed = await world.owner.client.delete(f"/pages/{other['id']}")
    assert trashed.is_success, trashed.text
    assert await reads(world.owner, talk) == 404


async def test_only_rows_have_one_and_only_tokens_with_conversations_reach_it(
    api: Api, world: World
) -> None:
    page = await world.owner.client.post(
        f"/projects/{world.general}/pages", json={"title": "Doc", "level_rank": 0}
    )
    assert (await chat(world.owner, page.json(), 409))["code"] == "conversation.not_a_row"
    row = await new_row(world)
    _, token = await api.token(world.editor, include_conversations=True)
    async with connect(token["token"]) as client:
        opened = await ok(client, "open_row_conversation", row_id=row["id"])
        found = opened.data["conversation"]
        await ok(client, "post_message", conversation_id=found["id"], text="From an agent")
        refused = await call(client, "open_row_conversation", row_id=page.json()["id"])
        assert refused.error["code"] == "conversation.not_a_row"
    assert found["row_id"] == row["id"]
    assert (await history(world.viewer, found))["items"]
    _, plain = await api.token(world.editor)
    async with connect(plain["token"]) as client:
        assert (await call(client, "open_row_conversation", row_id=row["id"])).error
