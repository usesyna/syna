"""Comments on the realtime stream: small events to the people who can read the target."""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from .conftest import Streams, World
from .test_comments import note, open_thread, page, reply, text
from .test_messaging_realtime import connect, received, types

LIVE = {
    "comment_thread.created",
    "comment_thread.resolved",
    "comment_thread.reopened",
    "comment_thread.deleted",
    "comment.created",
    "comment.updated",
    "comment.deleted",
}


def live(frames: list[dict]) -> list[dict]:
    return [frame for frame in frames if frame["type"] in LIVE]


async def test_every_change_of_a_thread_is_announced_with_ids_and_versions_only(
    world: World, streams: Streams, db: AsyncSession
) -> None:
    target = await page(world.owner, world.general, "Plan", level_rank=0)
    connected = await connect(streams, world.viewer, world.editor, world.outsider)

    created = await open_thread(world.editor, target["id"], text("Secret question"))
    thread_id = created["thread"]["id"]
    first = created["thread"]["comments"][0]["id"]
    second = (await reply(world.viewer, thread_id, text("An answer")))["comment"]["id"]
    edited = await world.viewer.client.patch(f"/comments/{second}", json={"body": text("Better")})
    assert edited.status_code == 200
    resolved = await world.editor.client.post(f"/comment-threads/{thread_id}/resolve")
    assert resolved.status_code == 200
    reopened = await world.editor.client.post(f"/comment-threads/{thread_id}/reopen")
    assert reopened.status_code == 200
    await world.viewer.client.put(f"/comments/{second}/reactions/👍")
    assert (await world.viewer.client.delete(f"/comments/{second}")).status_code == 204
    assert (await world.editor.client.delete(f"/comments/{first}")).status_code == 204
    frames = await received(db, connected)

    assert types(live(frames["viewer"])) == [
        "comment_thread.created",
        "comment.created",
        "comment.updated",
        "comment_thread.resolved",
        "comment_thread.reopened",
        "comment.deleted",
        "comment_thread.deleted",
    ]
    assert types(live(frames["editor"])) == types(live(frames["viewer"]))
    assert live(frames["outsider"]) == []
    version = (await world.editor.client.get(f"/pages/{target['id']}")).json()["version"]
    ids = {"target_type": "page", "target_id": target["id"], "target_version": version}
    data = [frame["data"] for frame in live(frames["viewer"])]
    assert data[0] == {**ids, "thread_id": thread_id, "comment_id": first}
    assert data[1] == {**ids, "thread_id": thread_id, "comment_id": second}
    assert data[2] == {**ids, "thread_id": thread_id, "comment_id": second}
    assert data[3] == {**ids, "thread_id": thread_id, "comment_id": None}
    assert data[5] == {**ids, "thread_id": thread_id, "comment_id": second}
    assert data[6] == {**ids, "thread_id": thread_id, "comment_id": first}
    # Ids and versions: never a word of what was written.
    assert "question" not in str(frames["viewer"])
    assert "Better" not in str(frames["viewer"])
    assert {frame["workspace_id"] for frame in live(frames["viewer"])} == {world.acme}


async def test_the_readers_of_a_memory_item_receive_its_comment_events_and_nobody_else(
    world: World, streams: Streams, db: AsyncSession
) -> None:
    item = await note(world.owner, world.general, "Board notes", level_rank=20)
    connected = await connect(streams, world.admin, world.editor, world.viewer)

    created = await open_thread(world.admin, item["id"], target_type="memory_item")
    frames = await received(db, connected)

    assert types(live(frames["admin"])) == ["comment_thread.created"]
    assert live(frames["admin"])[0]["data"] == {
        "target_type": "memory_item",
        "target_id": item["id"],
        "target_version": None,
        "thread_id": created["thread"]["id"],
        "comment_id": created["thread"]["comments"][0]["id"],
    }
    assert live(frames["editor"]) == []
    assert live(frames["viewer"]) == []


async def test_access_is_checked_again_when_an_event_is_delivered(
    world: World, streams: Streams, db: AsyncSession
) -> None:
    target = await page(world.owner, world.general, level_rank=0)
    thread = (await open_thread(world.editor, target["id"]))["thread"]
    reader = await streams.connect(world.viewer)

    raised = await world.owner.client.put(f"/pages/{target['id']}/level", json={"level_rank": 20})
    assert raised.status_code == 200, raised.text
    await reply(world.admin, thread["id"], text("Only for the cleared"))
    seen = await received(db, {"viewer": reader})
    assert live(seen["viewer"]) == []

    # Back in the trash, nobody hears about it any more.
    await world.owner.client.put(
        f"/pages/{target['id']}/level", json={"level_rank": 0, "confirm_lowering": True}
    )
    reader = await streams.connect(world.editor)
    assert (await world.owner.client.delete(f"/pages/{target['id']}")).status_code == 204
    await reply(world.owner, thread["id"], text("In the trash"), expect=404)
    assert live((await received(db, {"editor": reader}))["editor"]) == []


@pytest.mark.parametrize("action", ["reaction", "refused"])
async def test_reactions_and_refused_changes_announce_nothing(
    world: World, streams: Streams, db: AsyncSession, action: str
) -> None:
    target = await page(world.owner, world.general, level_rank=0)
    thread = (await open_thread(world.editor, target["id"]))["thread"]
    reader = await streams.connect(world.viewer)

    if action == "reaction":
        comment = thread["comments"][0]["id"]
        assert (await world.viewer.client.put(f"/comments/{comment}/reactions/👍")).is_success
    else:
        refused = await world.viewer.client.patch(
            f"/comments/{thread['comments'][0]['id']}", json={"body": text("not mine")}
        )
        assert refused.status_code == 403
        await reply(
            world.viewer,
            thread["id"],
            [{"type": "userMention", "attrs": {"userId": "x"}}],
            expect=422,
        )

    assert live((await received(db, {"viewer": reader}))["viewer"]) == []
