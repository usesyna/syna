"""Messages forwarded to another conversation, and rows made from messages."""

import pytest

from syna.mcp.server import rate_limit

from .conftest import Actor, Api, World
from .database_support import create_database
from .mcp_support import connect, ok
from .messaging import add_member, create_channel, history, open_direct, post


@pytest.fixture(autouse=True)
def _fresh_rate_limit() -> None:
    rate_limit.clear()


async def forward(actor: Actor, message: dict, conversation: dict, expect: int = 201, **body):
    response = await actor.client.post(
        f"/messages/{message['id']}/forward", json={"conversation_id": conversation["id"], **body}
    )
    assert response.status_code == expect, response.text
    return response.json()


async def make_row(actor: Actor, message: dict, database: dict, expect: int = 201, **body):
    response = await actor.client.post(
        f"/messages/{message['id']}/rows", json={"database_id": database["id"], **body}
    )
    assert response.status_code == expect, response.text
    return response.json()


async def test_a_forwarded_message_quotes_the_original_until_it_is_deleted(world: World) -> None:
    here = await create_channel(world.owner, world.general, "here", level_rank=0)
    there = await create_channel(world.owner, world.general, "there", level_rank=0)
    said = await post(world.editor, here, f"Ship on [[user:{world.owner.id}]] desk")
    sent = await forward(world.owner, said, there, body="Look")
    assert sent["body"] == "Look"
    quote = sent["forwarded"]
    assert quote["message_id"] == said["id"]
    assert quote["body"].startswith("Ship on @")
    assert "[[user:" not in quote["body"]
    # Forwarded again without a word of its own, it still quotes the first one.
    bare = await forward(world.owner, said, there)
    again = await forward(world.owner, bare, here)
    assert again["forwarded"]["message_id"] == said["id"]
    assert (await world.editor.client.delete(f"/messages/{said['id']}")).status_code == 204
    shown = [item for item in (await history(world.viewer, there))["items"] if item["forwarded"]]
    assert [item["forwarded"]["body"] for item in shown] == [None, None]


async def test_a_message_is_not_forwarded_where_it_is_less_confidential(world: World) -> None:
    secret = await create_channel(world.owner, world.general, "secret", level_rank=20)
    low = await create_channel(world.owner, world.general, "low", level_rank=0)
    said = await post(world.owner, secret, "The merger")
    refused = await forward(world.owner, said, low, expect=409)
    assert refused["code"] == "message.forward_lower"
    assert (await forward(world.owner, said, secret, expect=409))["code"] == "message.forward_same"
    await forward(world.editor, said, low, expect=404)
    direct = await open_direct(world.owner, world.acme, world.admin)
    await forward(world.owner, said, direct)
    await forward(world.viewer, await post(world.owner, low, "x"), direct, expect=404)


async def test_a_row_made_from_a_message_quotes_it_and_shows_under_it(world: World) -> None:
    channel = await create_channel(world.owner, world.general, "work", level_rank=10)
    tasks = await create_database(world.owner, world.general, "Tasks", level_rank=0)
    said = await post(world.owner, channel, "Send the offer\n\nBy Friday")
    made = await make_row(world.editor, said, tasks)
    [row_id] = made["row_ids"]
    row = (await world.editor.client.get(f"/database-rows/{row_id}")).json()
    assert (row["title"], row["level_rank"]) == ("Send the offer", 10)
    content = (await world.editor.client.get(f"/pages/{row_id}/content")).json()
    assert "By Friday" in content["text"]
    assert f"/messages/{channel['id']}?message={said['id']}" in str(content["content"])
    # Only those who read the row learn of it.
    secret = await create_database(world.owner, world.general, "Secret", level_rank=20)
    await make_row(world.owner, said, secret, title="Hidden")
    assert len((await world.owner.client.get(f"/messages/{said['id']}")).json()["row_ids"]) == 2
    seen = (await world.editor.client.get(f"/messages/{said['id']}")).json()
    assert seen["row_ids"] == [row_id]
    low = await create_channel(world.owner, world.general, "low", level_rank=0)
    await make_row(world.viewer, await post(world.owner, low, "x"), tasks, expect=403)
    await make_row(world.editor, said, secret, expect=404)


async def test_a_row_of_a_private_conversation_needs_its_reader(world: World) -> None:
    private = await create_channel(world.owner, world.general, "p", level_rank=0, is_private=True)
    tasks = await create_database(world.owner, world.general, "Tasks", level_rank=0)
    said = await post(world.owner, private, "Only us")
    await make_row(world.editor, said, tasks, expect=404)
    await add_member(world.owner, private, world.editor)
    assert (await make_row(world.editor, said, tasks, title="Mine"))["row_ids"]


async def test_an_agent_forwards_and_makes_rows(api: Api, world: World) -> None:
    here = await create_channel(world.owner, world.general, "here", level_rank=0)
    there = await create_channel(world.owner, world.general, "there", level_rank=0)
    tasks = await create_database(world.owner, world.general, "Tasks", level_rank=0)
    said = await post(world.owner, here, "Call the client")
    _, token = await api.token(world.editor, include_conversations=True)
    async with connect(token["token"]) as client:
        sent = await ok(
            client, "forward_message", message_id=said["id"], conversation_id=there["id"]
        )
        assert sent.data["message"]["forwarded"]["text"] == "Call the client"
        made = await ok(
            client, "create_row_from_message", message_id=said["id"], database_id=tasks["id"]
        )
        read = await ok(client, "get_message", message_id=said["id"])
        assert read.data["message"]["row_ids"] == [made.data["row_id"]]
