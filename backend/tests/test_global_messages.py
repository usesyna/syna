"""The global session view uses each underlying conversation's access and storage."""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from .conftest import Api, Streams, World
from .mcp_support import connect, ok
from .messaging import create_channel, open_direct, post
from .test_exports import build, download, request
from .test_guests import invite_guest
from .test_messaging_memory import mirror_now
from .test_messaging_realtime import bodies, received
from .test_messaging_realtime import connect as connect_streams

BASE = "/global-messages"
LIST = f"{BASE}/conversations"


def thread(conversation):
    return f"{LIST}/{conversation['id']}"


async def data(response, status_code=200):
    assert response.status_code == status_code, response.text
    return response.json()


@pytest.fixture
async def pair(api: Api, world: World):
    other = (await api.create_workspace(world.owner, "Studio"))["id"]
    await api.add(world.owner, other, world.editor)
    a = await open_direct(world.owner, world.acme, world.editor)
    b = await open_direct(world.owner, other, world.editor)
    return other, a, b


async def test_merged_history_list_filters_read_positions_and_write_target(world: World, pair):
    other, a, b = pair
    client = world.viewer.client
    assert (await client.get(f"{thread(a)}/messages")).status_code == 404
    client = world.owner.client
    assert (await data(await client.get(thread(b))))["target"]["id"] == a["id"]
    first = await post(world.editor, a, "first in Acme")
    second = await post(world.editor, b, "second in Studio")
    third = await post(world.editor, a, "third in Acme")

    listing = await data(await client.get(LIST, params={"kind": "direct", "unread_only": True}))
    [row] = listing["items"]
    assert set(row["source_ids"]) == {a["id"], b["id"]}
    assert row["unread_count"] == 3
    assert (await data(await client.get(LIST, params={"kind": "channel"})))["items"] == []
    assert (await data(await client.get(LIST, params={"q": "Studio", "workspace_id": other})))[
        "items"
    ] == [row]
    found = await data(await client.get(f"{thread(b)}/search", params={"q": "Acme"}))
    assert {item["id"] for item in found["items"]} == {first["id"], third["id"]}
    history = f"{thread(b)}/messages"
    page = await data(await client.get(history, params={"limit": 2}))
    assert [item["id"] for item in page["items"]] == [second["id"], third["id"]]
    assert page["has_older"]
    assert not page["has_newer"]
    older = await data(await client.get(history, params={"before": second["id"]}))
    assert [item["id"] for item in older["items"]] == [first["id"]]
    later = await data(await client.get(history, params={"after": first["id"]}))
    assert [item["id"] for item in later["items"]] == [second["id"], third["id"]]
    around = await data(await client.get(history, params={"around": second["id"], "limit": 2}))
    assert [item["id"] for item in around["items"]] == [first["id"], second["id"]]
    sent = await data(await client.post(history, json={"body": "sent from either alias"}), 201)
    assert sent["conversation_id"] == a["id"]
    assert (
        await client.put(
            f"{thread(a)}/read", json={"positions": {a["id"]: third["seq"], b["id"]: second["seq"]}}
        )
    ).status_code == 204
    assert (await data(await client.get(LIST, params={"unread_only": True})))["items"] == []


async def test_loss_of_access_hides_sources_private_channels_and_clearance(
    api: Api, world: World, pair
):
    other, a, b = pair
    hidden = await post(world.owner, b, "hidden studio history")
    await post(world.owner, a, "visible history")
    high = await create_channel(world.owner, world.general, "high clearance", level_rank=20)
    private = await create_channel(world.owner, world.general, "private channel", is_private=True)
    assert (
        await world.owner.client.delete(f"/workspaces/{other}/members/{world.editor.id}")
    ).status_code == 204
    client = world.editor.client
    assert (await client.get(thread(b))).status_code == 404
    assert (await client.get(thread(private))).status_code == 404
    assert (await client.get(thread(high))).status_code == 404
    result = await data(await client.get(f"{thread(a)}/messages"))
    assert [item["body"] for item in result["items"]] == ["visible history"]
    assert (
        await client.get(f"{thread(a)}/messages", params={"before": hidden["id"]})
    ).status_code == 404
    assert (
        await data(await client.get(f"{BASE}/people/{world.owner.id}/workspaces-in-common"))
    ) == [
        {"id": world.acme, "name": "Acme", "slug": "acme", "role": "owner"},
        {"id": world.other, "name": "Other", "slug": "other", "role": "owner"},
    ]
    found = await data(await client.get(f"{thread(a)}/search", params={"q": "hidden"}))
    assert found["items"] == []
    extras = await api.create_workspace(world.owner, "Owned only")
    assert (await data(await client.get(LIST, params={"workspace_id": extras["id"]})))[
        "items"
    ] == []


async def test_guest_is_scoped_and_remaining_member_sees_read_only(api: Api, world: World):
    channel = await create_channel(world.owner, world.general, "welcome", level_rank=0)
    guest = await invite_guest(api, world.owner, world.acme, "global-guest@example.com", channel)
    dm = await open_direct(world.owner, world.acme, guest)
    await post(world.owner, dm, "guest history")
    hidden = await open_direct(world.owner, world.acme, world.editor)
    ids = {
        item["conversation"]["id"] for item in (await data(await guest.client.get(LIST)))["items"]
    }
    assert ids == {channel["id"], dm["id"]}
    assert (await guest.client.get(thread(hidden))).status_code == 404
    assert (
        await data(await guest.client.get(f"{BASE}/people/{world.editor.id}/workspaces-in-common"))
    ) == []
    shared = await data(
        await guest.client.get(f"{BASE}/people/{world.owner.id}/workspaces-in-common")
    )
    assert [space["id"] for space in shared] == [world.acme]
    await data(
        await world.owner.client.patch(
            f"/workspaces/{world.acme}/members/{guest.id}", json={"status": "suspended"}
        )
    )
    assert (await guest.client.get(thread(dm))).status_code == 404
    assert not (await data(await world.owner.client.get(thread(dm))))["writable"]
    assert (
        await world.owner.client.delete(f"/workspaces/{world.acme}/members/{guest.id}")
    ).status_code == 204
    assert (await guest.client.get(thread(dm))).status_code in {401, 404}
    assert not (await data(await world.owner.client.get(thread(dm))))["writable"]
    assert (
        await world.owner.client.post(f"{thread(dm)}/messages", json={"body": "no"})
    ).status_code == 409
    assert (
        await world.owner.client.post(f"/conversations/{dm['id']}/messages", json={"body": "no"})
    ).status_code == 409


async def test_scoped_token_and_mcp_never_merge_other_workspaces(api: Api, world: World, pair):
    _, a, b = pair
    await post(world.editor, a, "inside token workspace")
    await post(world.editor, b, "outside token workspace")
    client, token = await api.token(
        world.owner, workspace_id=world.acme, include_conversations=True
    )
    page = await data(await client.get(f"{thread(a)}/messages"))
    assert [item["body"] for item in page["items"]] == ["inside token workspace"]
    assert (await client.get(thread(b))).status_code == 404
    async with connect(token["token"]) as mcp:
        result = await ok(mcp, "read_conversation", conversation_id=a["id"])
        assert "inside token workspace" in result.dump()
        assert "outside token workspace" not in result.dump()


async def test_quietest_underlying_preference_and_per_source_pins(world: World, pair):
    _, a, b = pair
    viewer, sender = world.owner.client, world.editor.client
    await data(await viewer.patch(f"/conversations/{b['id']}/preferences", json={"muted": True}))
    assert (await data(await viewer.get(thread(a))))["muted_in"] == "Studio"
    muted = await post(world.editor, a, "muted across spaces")
    assert (await data(await viewer.get("/messaging/notifications")))["items"] == []
    await data(await sender.put(f"/messages/{muted['id']}/pin"))
    assert [item["id"] for item in await data(await viewer.get(f"{thread(b)}/pins"))] == [
        muted["id"]
    ]
    assert await data(await viewer.get(f"/conversations/{b['id']}/pins")) == []
    assert (await data(await viewer.patch(f"{thread(a)}/preferences", json={"muted": False})))[
        "muted_in"
    ] is None
    await post(world.editor, b, "notifications restored")
    assert len((await data(await viewer.get("/messaging/notifications")))["items"]) == 1


async def test_open_uses_shared_workspace_and_reuses_existing_group(api: Api, world: World, pair):
    other, a, _ = pair
    member = await api.join(world.owner, other, "group@example.com")
    await api.add(world.owner, world.acme, member)
    owner = world.owner.client
    payload = {"user_ids": [str(world.editor.id), str(member.id)], "current_workspace_id": other}
    opened = await data(await owner.post(f"{BASE}/direct", json=payload))
    assert opened["target"]["workspace_id"] == other
    assert opened["group_workspaces"] == ["Acme", "Studio"]
    assert len(opened["sources"]) == 1
    reopened = await data(
        await owner.post(
            f"{BASE}/direct",
            json={
                "user_ids": list(reversed(payload["user_ids"])),
                "current_workspace_id": world.acme,
            },
        )
    )
    assert reopened["id"] == opened["id"]
    legacy = await open_direct(world.owner, world.acme, member, world.editor)
    await post(world.owner, legacy, "group history in Acme")
    await post(world.owner, opened["target"], "group history in Studio")
    merged = await data(await owner.get(thread(legacy)))
    assert {source["conversation_id"] for source in merged["sources"]} == {
        legacy["id"],
        opened["id"],
    }
    assert merged["target"]["workspace_id"] == other
    dm = await data(await owner.get(thread(a)))
    assert legacy["id"] not in {source["conversation_id"] for source in dm["sources"]}

    missing = await api.create_workspace(world.owner, "Owner only")
    fallback = await data(
        await owner.post(
            f"{BASE}/direct",
            json={"user_ids": [str(member.id)], "current_workspace_id": missing["id"]},
        )
    )
    assert fallback["target"]["workspace_id"] == world.acme


async def test_pages_and_favourites_use_the_same_readable_rows(world: World, pair):
    _, a, b = pair
    client = world.owner.client
    channel = await create_channel(world.owner, world.general, "release", level_rank=0)
    await post(world.editor, a, "waiting direct")
    await data(
        await client.post(
            f"/workspaces/{world.acme}/favourites",
            json={"kind": "conversation", "target_id": channel["id"]},
        ),
        201,
    )
    first = await data(await client.get(LIST, params={"sidebar": True, "limit": 1}))
    assert [row["conversation"]["id"] for row in first["items"]] == [channel["id"]]
    second = await data(
        await client.get(LIST, params={"sidebar": True, "limit": 1, "cursor": first["next_cursor"]})
    )
    [direct] = second["items"]
    assert set(direct["source_ids"]) == {a["id"], b["id"]}
    assert direct["unread_count"] == 1
    assert second["next_cursor"] is None
    first = await data(await client.get(LIST, params={"limit": 1}))
    second = await data(await client.get(LIST, params={"limit": 1, "cursor": first["next_cursor"]}))
    assert first["items"][0]["conversation"]["id"] != second["items"][0]["conversation"]["id"]


async def test_a_global_read_does_not_move_a_later_read_position_back(world: World, pair):
    _, a, b = pair
    client = world.owner.client
    first = await post(world.editor, a, "first")
    await post(world.editor, b, "on another source")
    page = await data(await client.get(f"{thread(b)}/messages"))
    assert page["positions"][a["id"]] == first["seq"]
    later = await post(world.editor, a, "later")
    assert (
        await client.put(f"{thread(a)}/read", json={"positions": {a["id"]: later["seq"]}})
    ).status_code == 204
    assert (
        await client.put(f"{thread(b)}/read", json={"positions": page["positions"]})
    ).status_code == 204
    result = await data(await client.get(thread(a)))
    assert all(source["unread_count"] == 0 for source in result["sources"])


async def test_global_reads_keep_workspace_mirrors_and_exports_separate(world: World, pair):
    other, a, b = pair
    owner = world.owner.client
    first = await post(world.editor, a, "kestrels in acme")
    hidden = await post(world.editor, b, "nightjars in studio")
    await mirror_now(a, b)
    merged = await data(await owner.get(f"{thread(a)}/messages"))
    assert [item["id"] for item in merged["items"]] == [first["id"], hidden["id"]]
    archive = await download(world.owner, await build(await request(world.owner, world.acme)))
    items = archive.read("memory/items.jsonl")
    assert b"kestrels in acme" in items
    assert b"nightjars in studio" not in items
    settings = await owner.patch(
        f"/workspaces/{other}/settings", json={"index_direct_messages": False}
    )
    assert settings.status_code == 200
    assert [
        item["id"] for item in (await data(await owner.get(f"{thread(a)}/messages")))["items"]
    ] == [first["id"], hidden["id"]]
    assert (await world.editor.client.delete(f"/messages/{hidden['id']}")).status_code == 204
    assert [
        item["id"] for item in (await data(await owner.get(f"{thread(a)}/messages")))["items"]
    ] == [first["id"]]


async def test_global_posts_keep_per_conversation_realtime_access(
    world: World, pair, streams: Streams, db: AsyncSession
):
    other, a, b = pair
    connected = await connect_streams(streams, world.owner, world.editor, world.admin)
    await post(world.editor, b, "Studio before revocation")
    assert (
        await world.owner.client.delete(f"/workspaces/{other}/members/{world.editor.id}")
    ).status_code == 204
    sent = await data(
        await world.editor.client.post(
            f"{thread(a)}/messages", json={"body": "Acme after revocation"}
        ),
        201,
    )
    assert sent["conversation_id"] == a["id"]
    frames = await received(db, connected)
    assert bodies(frames["owner"])[-2:] == ["Studio before revocation", "Acme after revocation"]
    assert bodies(frames["editor"])[-1:] == ["Acme after revocation"]
    assert bodies(frames["admin"]) == []
