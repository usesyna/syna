"""The threads a person takes part in or follows, across the conversations they can read."""

import pytest

from .conftest import Actor, Api, World
from .messaging import add_member, create_channel, history, join, open_direct, post


@pytest.fixture
async def peer(api: Api, world: World) -> Actor:
    return await api.join(world.owner, world.acme, "peer@example.com", clearance_rank=10)


async def my_threads(actor: Actor, workspace_id: str, expect: int = 200, **params) -> dict:
    response = await actor.client.get(f"/workspaces/{workspace_id}/threads", params=params)
    assert response.status_code == expect, response.text
    return response.json()


def roots(page: dict) -> list[str]:
    return [item["root"]["body"] for item in page["items"]]


async def test_my_threads_are_the_ones_i_take_part_in_or_follow_newest_activity_first(
    world: World, peer: Actor
) -> None:
    channel = await create_channel(world.editor, world.general, "launch")
    await join(peer, channel)
    await join(world.admin, channel)
    mine = await post(world.editor, channel, "my plan")
    theirs = await post(peer, channel, "their plan")
    other = await post(peer, channel, "a plan nobody follows")
    await post(peer, channel, "no replies at all")
    await post(world.admin, channel, "first answer", thread_root_id=theirs["id"])
    await post(world.editor, channel, "I join in", thread_root_id=theirs["id"])
    await post(peer, channel, "a reply on mine", thread_root_id=mine["id"])
    await post(peer, channel, "a quiet one", thread_root_id=other["id"])
    assert (await world.admin.client.put(f"/messages/{other['id']}/follow")).status_code == 204
    await post(peer, channel, "latest", thread_root_id=mine["id"])

    page = await my_threads(world.editor, world.acme)

    # The editor wrote one root and replied in the other; the admin only follows the third.
    assert roots(page) == ["my plan", "their plan"]
    assert page["next_cursor"] is None
    first = page["items"][0]
    assert first["conversation_id"] == channel["id"]
    assert (first["reply_count"], first["following"]) == (2, True)
    assert first["last_reply"]["body"] == "latest"
    assert first["last_reply_at"] == first["last_reply"]["created_at"]
    assert roots(await my_threads(world.admin, world.acme)) == [
        "a plan nobody follows",
        "their plan",
    ]
    assert roots(await my_threads(world.viewer, world.acme)) == []
    # Not the ones of another workspace.
    assert (await my_threads(world.outsider, world.acme, expect=404))["code"]


async def test_unread_counts_are_the_replies_still_to_read_and_stop_when_the_thread_is_read(
    world: World, peer: Actor
) -> None:
    channel = await create_channel(world.editor, world.general, "launch")
    await join(peer, channel)
    mine = await post(world.editor, channel, "my plan")
    await post(peer, channel, "one", thread_root_id=mine["id"])
    await post(peer, channel, "two", thread_root_id=mine["id"])
    await post(world.editor, channel, "my own reply", thread_root_id=mine["id"])

    [thread] = (await my_threads(world.editor, world.acme))["items"]
    assert thread["unread_count"] == 2
    [theirs] = (await my_threads(peer, world.acme))["items"]
    assert theirs["unread_count"] == 1

    read = await world.editor.client.post(
        "/messaging/notifications/read", json={"thread_root_id": mine["id"]}
    )
    assert read.status_code == 200
    [thread] = (await my_threads(world.editor, world.acme))["items"]
    assert thread["unread_count"] == 0


async def test_stopping_to_follow_leaving_and_losing_the_conversation_remove_the_thread(
    world: World, peer: Actor
) -> None:
    channel = await create_channel(world.editor, world.general, "launch")
    private = await create_channel(world.editor, world.general, "reorg", is_private=True)
    await add_member(world.editor, private, peer)
    direct = await open_direct(world.editor, world.acme, peer)
    for conversation in (channel, private, direct):
        root = await post(world.editor, conversation, f"root of {conversation['id']}")
        await post(peer, conversation, "a reply", thread_root_id=root["id"])
    assert len((await my_threads(peer, world.acme))["items"]) == 3

    root_id = (await history(peer, channel))["items"][-1]["id"]
    assert (await peer.client.delete(f"/messages/{root_id}/follow")).status_code == 204
    assert len((await my_threads(peer, world.acme))["items"]) == 2

    removed = await world.editor.client.delete(f"/conversations/{private['id']}/members/{peer.id}")
    assert removed.status_code == 204
    page = await my_threads(peer, world.acme)
    assert [item["conversation_id"] for item in page["items"]] == [direct["id"]]
    assert private["id"] not in str(page)


async def test_threads_are_paged_and_closed_to_tokens_without_conversations(
    world: World, api: Api
) -> None:
    channel = await create_channel(world.editor, world.general, "launch")
    for n in range(5):
        root = await post(world.editor, channel, f"root {n}")
        await post(world.editor, channel, "reply", thread_root_id=root["id"])

    first = await my_threads(world.editor, world.acme, limit=2)
    second = await my_threads(world.editor, world.acme, limit=2, cursor=first["next_cursor"])
    third = await my_threads(world.editor, world.acme, limit=2, cursor=second["next_cursor"])

    assert roots(first) + roots(second) + roots(third) == [f"root {n}" for n in (4, 3, 2, 1, 0)]
    assert (len(first["items"]), len(third["items"]), third["next_cursor"]) == (2, 1, None)
    client, _ = await api.token(world.editor)
    response = await client.get(f"/workspaces/{world.acme}/threads")
    assert response.json() == {"items": [], "next_cursor": None}
    client, _ = await api.token(world.editor, include_conversations=True)
    response = await client.get(f"/workspaces/{world.acme}/threads")
    assert len(response.json()["items"]) == 5
