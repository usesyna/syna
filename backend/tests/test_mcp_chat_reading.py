"""What an agent reads to catch up for its person through the MCP server: unread conversations,
mentions, threads, pinned and saved messages, never beyond what the token reaches."""

import uuid

import pytest

from syna.mcp.server import rate_limit

from .conftest import Api, World
from .mcp_support import call, connect, ok
from .messaging import add_member, create_channel, mention, post
from .test_mcp_conversations import token

READS = {"list_mentions", "list_my_threads", "list_pinned_messages", "list_saved_messages"}


@pytest.fixture(autouse=True)
def _fresh_rate_limit() -> None:
    rate_limit.clear()


@pytest.fixture
async def rooms(world: World) -> dict:
    """A public channel of the editor at level 0, one at level 10, and a private channel of
    the admin the editor is not in."""
    public = await create_channel(world.editor, world.general, "launch", level_rank=0)
    ops = await create_channel(world.editor, world.general, "ops", level_rank=10)
    hidden = await create_channel(world.admin, world.general, "zeta-council", is_private=True)
    return {"public": public, "ops": ops, "hidden": hidden}


async def test_the_reading_tools_need_the_option_and_are_read_only(api: Api, world: World) -> None:
    async with connect(await token(api, world.editor)) as client:
        assert not {tool.name for tool in (await client.list_tools()).tools} & READS
    reader = await token(api, world.editor, include_conversations=True, read_only=True)
    async with connect(reader) as client:
        assert {tool.name for tool in (await client.list_tools()).tools} >= READS


async def test_what_did_i_miss(api: Api, world: World, rooms: dict) -> None:
    await post(world.viewer, rooms["public"], f"{mention(world.editor)} can you check the rollout?")
    await post(world.viewer, rooms["public"], "and the copy")
    await post(world.admin, rooms["ops"], f"{mention(world.editor)} ops level ten matter")
    await post(world.admin, rooms["hidden"], f"{mention(world.editor)} zephyr secret")
    full = await token(api, world.editor, include_conversations=True)
    async with connect(full) as client:
        unread = await ok(client, "list_conversations", unread_only=True)
        mentions = await ok(client, "list_mentions")
        await ok(client, "mark_conversation_read", conversation_id=rooms["public"]["id"])
        after = await ok(client, "list_conversations", unread_only=True)
    counts = {
        c["name"]: (c["unread_count"], c["mention_count"]) for c in unread.data["conversations"]
    }
    assert counts == {"launch": (2, 1), "ops": (1, 1)}
    assert "2 unread" in unread.text
    assert [c["name"] for c in after.data["conversations"]] == ["ops"]
    texts = [entry["message"]["text"] for entry in mentions.data["mentions"]]
    assert texts == [
        f"{mention(world.editor)} ops level ten matter",
        f"{mention(world.editor)} can you check the rollout?",
    ]
    assert all(entry["message"]["untrusted"] is True for entry in mentions.data["mentions"])
    assert "zephyr" not in mentions.dump()

    capped = await token(api, world.editor, include_conversations=True, max_level_rank=0)
    async with connect(capped) as client:
        unread = await ok(client, "list_conversations", unread_only=True)
        mentions = await ok(client, "list_mentions")
    assert unread.data["conversations"] == []
    assert [entry["message"]["text"] for entry in mentions.data["mentions"]] == [
        f"{mention(world.editor)} can you check the rollout?"
    ]
    assert "level ten" not in mentions.dump()


async def test_threads_pins_and_saved_messages(api: Api, world: World, rooms: dict) -> None:
    root = await post(world.editor, rooms["public"], "release notes?")
    await post(world.viewer, rooms["public"], "drafting them", thread_root_id=root["id"])
    deep = await post(world.editor, rooms["ops"], "level ten thread")
    await post(world.admin, rooms["ops"], "level ten reply", thread_root_id=deep["id"])
    for message in (root, deep):
        assert (await world.editor.client.put(f"/messages/{message['id']}/pin")).is_success
        saved = await world.editor.client.put(f"/messages/{message['id']}/saved")
        assert saved.status_code == 204
    hidden_root = await post(world.admin, rooms["hidden"], "zephyr offer")

    full = await token(api, world.editor, include_conversations=True)
    async with connect(full) as client:
        threads = await ok(client, "list_my_threads", workspace_id=world.acme)
        pins = await ok(client, "list_pinned_messages", conversation_id=rooms["public"]["id"])
        saved = await ok(client, "list_saved_messages", workspace_id=world.acme)
        hidden = await call(client, "list_pinned_messages", conversation_id=rooms["hidden"]["id"])
        missing = await call(client, "list_pinned_messages", conversation_id=str(uuid.uuid4()))
        elsewhere = await call(client, "list_my_threads", workspace_id=str(uuid.uuid4()))
    roots = {item["root"]["text"]: item for item in threads.data["threads"]}
    assert set(roots) == {"release notes?", "level ten thread"}
    assert roots["release notes?"]["last_reply"]["text"] == "drafting them"
    assert roots["release notes?"]["last_reply"]["author"]["name"] == "Viewer"
    assert [m["text"] for m in pins.data["messages"]] == ["release notes?"]
    assert {entry["message"]["text"] for entry in saved.data["saved"]} == {
        "release notes?",
        "level ten thread",
    }
    assert hidden.error == missing.error
    assert elsewhere.error["code"] == "workspace.not_found"
    for result in (threads, pins, saved):
        assert "zephyr" not in result.dump()
        assert result.text.startswith("[untrusted content]")
    assert hidden_root["id"] not in threads.dump()

    capped = await token(api, world.editor, include_conversations=True, max_level_rank=0)
    async with connect(capped) as client:
        threads = await ok(client, "list_my_threads", workspace_id=world.acme)
        saved = await ok(client, "list_saved_messages", workspace_id=world.acme)
        pins = await call(client, "list_pinned_messages", conversation_id=rooms["ops"]["id"])
    assert [item["root"]["text"] for item in threads.data["threads"]] == ["release notes?"]
    assert [entry["message"]["text"] for entry in saved.data["saved"]] == ["release notes?"]
    assert pins.error == missing.error
    for result in (threads, saved):
        assert "level ten" not in result.dump()


async def test_a_private_channel_left_drops_out_of_what_is_listed(
    api: Api, world: World, rooms: dict
) -> None:
    core = await create_channel(world.admin, world.general, "core", is_private=True)
    assert (await add_member(world.admin, core, world.editor)).status_code == 200
    message = await post(world.admin, core, f"{mention(world.editor)} zephyr core plan")
    assert (await world.editor.client.put(f"/messages/{message['id']}/saved")).is_success
    removed = await world.admin.client.delete(
        f"/conversations/{core['id']}/members/{world.editor.id}"
    )
    assert removed.status_code == 204
    async with connect(await token(api, world.editor, include_conversations=True)) as client:
        mentions = await ok(client, "list_mentions")
        saved = await ok(client, "list_saved_messages", workspace_id=world.acme)
        unread = await ok(client, "list_conversations", unread_only=True)
    for result in (mentions, saved, unread):
        assert "zephyr" not in result.dump()
