"""Blocking a person: what it stops, what it leaves alone, and who learns of it."""

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.notifications.models import Notification

from .conftest import Actor, Api, World
from .messaging import create_channel, history, join, mention, my_conversations, open_direct, post
from .search_support import run_jobs
from .test_calls import set_calls
from .test_comments import open_thread, text
from .test_guests import invite_guest
from .test_pages import create as create_page


async def block(actor: Actor, other: Actor | str, status: int = 204) -> dict:
    other_id = other if isinstance(other, str) else other.id
    answer = await actor.client.put(f"/me/blocks/{other_id}")
    assert answer.status_code == status, answer.text
    return answer.json() if answer.content else {}


async def unblock(actor: Actor, other: Actor) -> None:
    answer = await actor.client.delete(f"/me/blocks/{other.id}")
    assert answer.status_code == 204, answer.text


async def blocked(actor: Actor) -> list[str]:
    answer = await actor.client.get("/me/blocks")
    assert answer.status_code == 200, answer.text
    return [person["user_id"] for person in answer.json()]


async def told(actor: Actor) -> list[str]:
    answer = await actor.client.get("/notifications", params={"unread": True})
    assert answer.status_code == 200, answer.text
    return [item["kind"] for item in answer.json()["items"] if item["read_at"] is None]


async def refused(actor: Actor, method: str, path: str, code: str, **body) -> dict:
    answer = await actor.client.request(method, path, json=body)
    assert (answer.status_code, answer.json()["code"]) == (409, code), answer.text
    return answer.json()


@pytest.fixture
async def channel(world: World) -> dict:
    made = await create_channel(world.owner, world.general, "news", level_rank=0)
    for actor in (world.editor, world.viewer):
        await join(actor, made)
    return made


async def test_who_is_blocked_no_longer_writes_nor_calls_and_is_not_told_why(world: World) -> None:
    me, other = world.viewer, world.editor
    await set_calls(
        world.owner, world.acme, calls="rooms", call_link_template="https://meet.example.com/{room}"
    )
    direct = await open_direct(other, world.acme, me)
    written = await post(other, direct, "First")
    mine = await post(me, direct, "Mine")
    before = (await other.client.get(f"/conversations/{direct['id']}")).json()
    await block(me, other)
    assert await blocked(me) == [str(other.id)]
    assert await blocked(other) == []

    path = f"/conversations/{direct['id']}"
    answer = await refused(other, "POST", f"{path}/messages", "message.not_delivered", body="Again")
    assert "block" not in str(answer).lower()
    await refused(other, "POST", f"{path}/calls", "message.not_delivered")
    await refused(
        other, "PATCH", f"/messages/{written['id']}", "message.not_delivered", body="Changed"
    )
    reaction = f"/messages/{mine['id']}/reactions/%F0%9F%91%8D"
    await refused(other, "PUT", reaction, "message.not_delivered")
    # What the conversation says of itself is the same as before.
    seen = await other.client.get(path)
    assert seen.status_code == 200
    assert seen.json() == before
    typing = await other.client.post(f"{path}/typing", json={})
    assert typing.status_code == 204, typing.text

    # Who blocked is told what to do, and still reads what was written.
    await refused(me, "POST", f"{path}/messages", "block.unblock_first", body="Hello")
    assert len((await history(me, direct))["items"]) == 2
    await unblock(me, other)
    await post(other, direct, "Back")
    await post(me, direct, "Welcome")


async def test_a_conversation_is_not_opened_with_who_blocked(world: World) -> None:
    me, other = world.viewer, world.editor
    await block(me, other)
    path = f"/workspaces/{world.acme}/direct-conversations"
    await refused(other, "POST", path, "message.not_delivered", user_ids=[str(me.id)])
    await refused(me, "POST", path, "block.unblock_first", user_ids=[str(other.id)])
    # A group of more people is a place others read too.
    group = await open_direct(other, world.acme, me, world.owner)
    await post(other, group, "All of you")
    assert group["id"] in await my_conversations(me, world.acme)


async def test_nothing_they_write_notifies_on_any_channel(
    world: World, db: AsyncSession, channel: dict
) -> None:
    me, other = world.viewer, world.editor
    direct = await open_direct(other, world.acme, me)
    await post(other, direct, "Before")
    await post(other, channel, f"Hey {mention(me)}")
    assert sorted(await told(me)) == ["direct_message", "mention"]
    await block(me, other)
    # What was waiting is no longer.
    assert await told(me) == []
    before = set(await db.scalars(select(Notification.id).where(Notification.user_id == me.id)))

    page = await create_page(world.owner, world.general, "Plan", level_rank=0)
    root = await post(me, channel, "A question")
    await post(other, channel, "An answer", thread_root_id=root["id"])
    await post(other, channel, f"Again {mention(me)}")
    named = [{"type": "paragraph", "content": [{"type": "mention", "attrs": {"id": str(me.id)}}]}]
    answer = await other.client.post(
        "/comment-threads",
        json={"target_type": "page", "target_id": page["id"], "body": text("Look") + named},
    )
    assert answer.status_code in (201, 422), answer.text
    await run_jobs()
    after = set(await db.scalars(select(Notification.id).where(Notification.user_id == me.id)))
    assert after == before
    # Others are told as ever, and so is who blocked, of what others write.
    await post(world.owner, channel, f"Hey {mention(me)}")
    assert await told(me) == ["mention"]


async def test_access_and_work_are_as_before(world: World, channel: dict) -> None:
    me, other = world.viewer, world.editor
    await block(me, other)
    page = await create_page(other, world.general, "Theirs", level_rank=0)
    assert (await me.client.get(f"/pages/{page['id']}")).status_code == 200
    message = await post(other, channel, "For all")
    [seen] = [m for m in (await history(me, channel))["items"] if m["id"] == message["id"]]
    assert seen["body"] == "For all"
    await open_thread(other, page["id"])


async def test_only_who_one_sees_is_blocked(world: World, api: Api, channel: dict) -> None:
    me = world.viewer
    unknown = await block(me, str(uuid.uuid4()), 404)
    hidden = await block(me, world.outsider, 404)
    assert hidden == unknown
    assert (await block(me, me, 409))["code"] == "block.yourself"
    await block(me, world.editor)
    await block(me, world.editor)
    assert await blocked(me) == [str(world.editor.id)]
    guest = await invite_guest(api, world.owner, world.acme, "guest@example.com", channel)
    assert await block(guest, world.admin, 404) == unknown
    await block(guest, world.editor)
    assert await blocked(guest) == [str(world.editor.id)]


async def test_the_app_blocks_and_a_token_does_not(world: World, api: Api) -> None:
    app = await api.app(world.viewer)
    path = f"/me/blocks/{world.editor.id}"
    assert (await app.put(path)).status_code == 204
    token, _ = await api.token(world.viewer)
    for answer in (
        await token.get("/me/blocks"),
        await token.put(path),
        await token.delete(path),
    ):
        assert answer.status_code == 403
    assert await blocked(world.viewer) == [str(world.editor.id)]
