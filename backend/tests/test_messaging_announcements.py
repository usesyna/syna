"""Announcement channels, and the welcome of a channel for who joins it."""

from .conftest import Api, World
from .mcp_support import call, connect, ok
from .messaging import create_channel, join, my_conversations, post
from .test_mcp_conversations import token


async def test_only_managers_start_messages_in_an_announcement_channel(
    api: Api, world: World
) -> None:
    channel = await create_channel(world.editor, world.general, "news", level_rank=0)
    await join(world.viewer, channel)
    url = f"/conversations/{channel['id']}"
    refused = await world.viewer.client.patch(url, json={"managers_post": True})
    assert refused.status_code == 403
    changed = await world.editor.client.patch(url, json={"managers_post": True})
    assert changed.status_code == 200, changed.text
    assert changed.json()["managers_post"] is True

    news = await post(world.editor, channel, "We moved")
    for body in (
        {"body": "Me too"},
        {"body": "Me", "thread_root_id": news["id"], "broadcast": True},
    ):
        answer = await world.viewer.client.post(f"{url}/messages", json=body)
        assert (answer.status_code, answer.json()["code"]) == (403, "conversation.managers_post")
    reply = await post(world.viewer, channel, "Where?", thread_root_id=news["id"])
    assert reply["thread_root_id"] == news["id"]
    # An admin of the project manages its channels.
    await post(world.admin, channel, "Second floor")

    async with connect(await token(api, world.viewer, include_conversations=True)) as client:
        agent = await call(client, "post_message", conversation_id=channel["id"], text="Hello")
        assert agent.error["code"] == "conversation.managers_post"


async def test_who_joins_reads_the_welcome_once(api: Api, world: World) -> None:
    channel = await create_channel(world.editor, world.general, "help", level_rank=0)
    await join(world.admin, channel)
    async with connect(await token(api, world.editor, include_conversations=True)) as client:
        changed = await ok(
            client, "update_channel", conversation_id=channel["id"], welcome="Read the pins first"
        )
    assert changed.data["conversation"]["welcome"] == "Read the pins first"

    await join(world.viewer, channel)
    # Who was already there is not welcomed again.
    for actor, pending in ((world.viewer, True), (world.admin, False), (world.editor, False)):
        mine = (await my_conversations(actor, world.acme))[channel["id"]]
        assert mine["membership"]["welcome_pending"] is pending
    closed = await world.viewer.client.patch(
        f"/conversations/{channel['id']}/preferences", json={"welcome_seen": True}
    )
    assert closed.status_code == 200, closed.text
    assert closed.json()["membership"]["welcome_pending"] is False
