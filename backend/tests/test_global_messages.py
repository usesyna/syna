"""The global session view uses each underlying conversation's access and storage."""

import asyncio
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.models import SessionMethod
from syna.auth.service import create_session
from syna.messaging import global_messages
from syna.messaging.models import Message
from syna.workspaces.models import Workspace

from .conftest import SESSION_COOKIE, Actor, Api, Streams, World
from .mcp_support import connect, ok
from .messaging import add_member, create_channel, open_direct, post
from .test_calls import JITSI, set_calls
from .test_exports import build, download, request
from .test_guests import invite_guest
from .test_messaging_memory import mirror_now
from .test_messaging_messages import (
    storage_dir,  # noqa: F401
    upload,
)
from .test_messaging_realtime import bodies, received
from .test_messaging_realtime import connect as connect_streams
from .test_pages import create as create_page
from .test_scheduled_messages import later, schedule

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


@pytest.mark.parametrize("surface", ["messages", "pins", "previews"])
async def test_message_reads_recheck_workspace_access_after_source_resolution(
    world, pair, monkeypatch, surface
):
    other, acme, studio = pair
    await post(world.owner, acme, "still visible")
    reached, resume = asyncio.Event(), asyncio.Event()
    name = "_previews" if surface == "previews" else "sources"
    original = getattr(global_messages, name)

    async def paused(*args, **kwargs):
        if surface == "previews":
            assert studio["id"] in {str(source) for source in args[2]}
            reached.set()
            await resume.wait()
            return await original(*args, **kwargs)
        result = await original(*args, **kwargs)
        assert {str(source.conversation.id) for source in result} == {acme["id"], studio["id"]}
        reached.set()
        await resume.wait()
        return result

    monkeypatch.setattr(global_messages, name, paused)
    path = LIST if surface == "previews" else f"{thread(acme)}/{surface}"
    async with asyncio.TaskGroup() as tasks:
        pending = tasks.create_task(world.editor.client.get(path))
        try:
            await asyncio.wait_for(reached.wait(), timeout=5)
            assert (
                await world.owner.client.delete(f"/workspaces/{other}/members/{world.editor.id}")
            ).status_code == 204
            secret = await post(world.owner, studio, "posted after revocation")
            await data(await world.owner.client.put(f"/messages/{secret['id']}/pin"))
        finally:
            resume.set()
    response = pending.result()
    result = await data(response)
    assert "posted after revocation" not in response.text
    if surface == "messages":
        assert [message["body"] for message in result["items"]] == ["still visible"]
        assert studio["id"] not in result["positions"]
    if surface == "pins":
        assert result == []
    if surface == "previews":
        assert [row["preview"] for row in result["items"]] == ["still visible"]


async def test_global_search_matches_redacted_guest_text_before_pagination(api, world):
    channel = await create_channel(world.owner, world.general, "welcome search", level_rank=0)
    guest = await invite_guest(api, world.owner, world.acme, "searchguest@example.com", channel)
    page = await create_page(world.owner, world.general, "Copperfield", private=True)
    older = await post(world.owner, channel, "Copperfield public match")
    newer = await post(world.owner, channel, f"Read [Copperfield](/pages/{page['id']}) today")
    client = guest.client
    path = f"{thread(channel)}/search"
    result = await data(await client.get(path, params={"q": "Copperfield", "limit": 1}))
    assert [message["id"] for message in result["items"]] == [older["id"]]
    assert not result["has_more"]
    assert (await data(await client.get(path, params={"q": "Copperfield", "offset": 1})))[
        "items"
    ] == []
    result = await data(await client.get(path, params={"q": "today -Copperfield"}))
    assert [(message["id"], message["body"]) for message in result["items"]] == [
        (newer["id"], "Read  today")
    ]


@pytest.mark.parametrize("guest_peer", [False, True], ids=["member", "guest"])
async def test_write_target_excludes_workspace_that_peer_lost(api, world, guest_peer):
    other = (await api.create_workspace(world.owner, "Studio"))["id"]
    if guest_peer:
        project = (await api.default_project(world.owner, other))["id"]
        channel = await create_channel(world.owner, project, "welcome", level_rank=0)
        peer = await invite_guest(api, world.owner, other, "routingguest@example.com", channel)
        await api.add(world.owner, world.acme, peer)
    else:
        peer = world.editor
        await api.add(world.owner, other, peer)
    acme = await open_direct(world.owner, world.acme, peer)
    studio = await open_direct(world.owner, other, peer)
    await post(world.owner, acme, "acme older")
    await post(world.owner, studio, "studio newer")
    client = world.owner.client
    assert (await client.delete(f"/workspaces/{other}/members/{peer.id}")).status_code == 204
    result = await data(await client.get(thread(studio)))
    assert result["writable"]
    assert result["target"]["id"] == acme["id"]
    result = await data(
        await client.post(
            f"{BASE}/direct", json={"user_ids": [str(peer.id)], "current_workspace_id": other}
        )
    )
    assert result["target"]["id"] == acme["id"]
    sent = await data(
        await client.post(f"{thread(studio)}/messages", json={"body": "shared now"}), 201
    )
    assert sent["conversation_id"] == acme["id"]
    assert [
        item["body"]
        for item in (await data(await peer.client.get(f"{thread(acme)}/messages")))["items"]
    ] == ["acme older", "shared now"]


async def test_send_starts_new_source_when_only_a_shared_workspace_remains(api, world):
    studio = (await api.create_workspace(world.owner, "Studio"))["id"]
    await api.add(world.owner, studio, world.editor)
    old = await open_direct(world.owner, studio, world.editor)
    await post(world.owner, old, "Studio history")
    client = world.owner.client
    assert (
        await client.delete(f"/workspaces/{studio}/members/{world.editor.id}")
    ).status_code == 204
    result = await data(await client.get(thread(old)))
    assert result["writable"]
    assert result["needs_destination"]
    assert len(result["sources"]) == 1
    sent = await data(await client.post(f"{thread(old)}/messages", json={"body": "Acme now"}), 201)
    assert sent["conversation_id"] != old["id"]
    result = await data(await client.get(thread(old)))
    assert result["target"]["workspace_id"] == world.acme
    assert result["target"]["id"] == sent["conversation_id"]
    assert sent["from_global"] is True


async def test_guest_workspace_filter_requires_readable_contact(api, world):
    other = (await api.create_workspace(world.owner, "Studio"))["id"]
    await api.add(world.owner, other, world.editor)
    project = (await api.default_project(world.owner, other))["id"]
    channel = await create_channel(world.owner, project, "welcome", level_rank=0)
    guest = await invite_guest(api, world.owner, other, "filterguest@example.com", channel)
    await api.add(world.owner, world.acme, guest)
    direct = await open_direct(guest, world.acme, world.editor)
    client = guest.client
    common = await data(await client.get(f"{BASE}/people/{world.editor.id}/workspaces-in-common"))
    assert [space["id"] for space in common] == [world.acme]
    params = {"workspace_id": other, "kind": "direct"}
    assert (await data(await client.get(LIST, params=params)))["items"] == []

    await data(await add_member(world.owner, channel, world.editor))
    [row] = (await data(await client.get(LIST, params=params)))["items"]
    assert row["conversation"]["id"] == direct["id"]
    assert row["common_workspace_count"] == 2


async def test_active_sso_session_includes_two_step_workspace_in_mute(db, world, pair):
    other, acme, studio = pair
    password_client = world.editor.client
    assert (await data(await password_client.get(thread(acme))))["muted_in"] is None
    workspace = await db.get(Workspace, uuid.UUID(other))
    workspace.settings = {**workspace.settings, "require_two_step": True}
    token = await create_session(db, world.editor.id, method=SessionMethod.OIDC)
    await db.commit()
    assert (await password_client.post("/auth/logout")).status_code == 204
    password_client.cookies.set(SESSION_COOKIE, token)
    await data(
        await password_client.patch(
            f"/conversations/{studio['id']}/preferences", json={"muted": True}
        )
    )
    assert (await data(await password_client.get(thread(acme))))["muted_in"] == "Studio"
    await post(world.owner, acme, "muted for the active SSO session")
    assert (await data(await password_client.get("/messaging/notifications")))["items"] == []
    await data(
        await password_client.patch(
            f"/conversations/{studio['id']}/preferences", json={"muted": False}
        )
    )
    await post(world.owner, acme, "notifications restored")
    assert len((await data(await password_client.get("/messaging/notifications")))["items"]) == 1


async def test_write_target_skips_workspace_the_peer_cannot_enter_with_two_step(db, world, pair):
    studio_id, acme, studio = pair
    await post(world.editor, acme, "Acme history")
    await post(world.editor, studio, "Last message was in Studio")
    workspace = await db.get(Workspace, uuid.UUID(studio_id))
    workspace.settings = {**workspace.settings, "require_two_step": True}
    token = await create_session(db, world.owner.id, method=SessionMethod.OIDC)
    await db.commit()
    client = world.owner.client
    client.cookies.clear()
    client.cookies.set(SESSION_COOKIE, token)
    info = await data(await client.get(thread(studio)))
    assert info["target"]["id"] == acme["id"]
    assert {source["conversation_id"] for source in info["sources"]} == {studio["id"], acme["id"]}
    sent = await data(
        await client.post(f"{thread(studio)}/messages", json={"body": "Peer can read"}), 201
    )
    assert sent["conversation_id"] == acme["id"]


async def test_attachment_destination_conflict_leaves_the_original_upload_pending(world, pair):
    _, acme, studio = pair
    await post(world.editor, studio, "older in Studio")
    latest = await post(world.editor, acme, "latest in Acme")
    owner = world.owner.client
    original = await data(await upload(world.owner, acme), 201)
    assert (await world.editor.client.delete(f"/messages/{latest['id']}")).status_code == 204

    path = f"{thread(acme)}/messages"
    result = await data(
        await owner.post(
            path,
            json={
                "body": "with a file",
                "attachment_conversation_id": acme["id"],
                "attachment_ids": [original["id"]],
            },
        ),
        409,
    )
    assert result["code"] == "conversation.write_target_changed"
    assert (
        await owner.get(f"/conversations/{acme['id']}/attachments/{original['id']}/content")
    ).content == b"figures"
    assert all(
        message["body"] != "with a file" for message in (await data(await owner.get(path)))["items"]
    )
    replacement = await data(await upload(world.owner, studio), 201)
    sent = await data(
        await owner.post(
            path,
            json={
                "body": "with a file",
                "attachment_conversation_id": studio["id"],
                "attachment_ids": [replacement["id"]],
            },
        ),
        201,
    )
    assert sent["conversation_id"] == studio["id"]
    assert [attachment["id"] for attachment in sent["attachments"]] == [replacement["id"]]


async def test_global_mark_all_reads_each_allowed_source(world, pair):
    _, acme, studio = pair
    await post(world.editor, acme, "from Acme")
    await post(world.editor, studio, "from Studio")
    client = world.owner.client
    listing = await data(await client.get(LIST, params={"limit": 1}))
    assert listing["unread_direct"] == 1
    assert (await client.put(f"{BASE}/read")).status_code == 204
    info = await data(await client.get(thread(acme)))
    assert all(source["last_read_seq"] == source["last_seq"] for source in info["sources"])
    assert (await data(await client.get(LIST)))["unread_direct"] == 0


async def test_sidebar_total_includes_unread_outside_the_selected_workspace(api, world, pair):
    studio, _, _ = pair
    project = (await api.default_project(world.owner, studio))["id"]
    channel = await create_channel(world.owner, project, "in Studio", level_rank=0)
    await post(world.editor, channel, "Unread in Studio")
    result = await data(
        await world.owner.client.get(LIST, params={"sidebar": True, "workspace_id": world.acme})
    )
    assert result["items"] == []
    assert result["unread_channel"] == 0
    assert result["unread_total"] == 1


async def test_merge_summary_counts_history_and_pins_and_only_own_scheduled_messages(world, pair):
    _, acme, studio = pair
    owner = world.owner.client
    pinned = await post(world.editor, studio, "Studio pin")
    await post(world.editor, acme, "Acme history")
    await data(await owner.put(f"/messages/{pinned['id']}/pin"))
    await schedule(world.owner, acme, "my scheduled message")
    await schedule(world.editor, studio, "someone else's scheduled message")

    info = await data(await owner.get(thread(acme)))
    assert {source["workspace_name"]: source["message_count"] for source in info["sources"]} == {
        "Acme": 1,
        "Studio": 1,
    }
    assert info["pinned_count"] == 1
    assert info["scheduled_count"] == 1


async def test_password_delivery_uses_its_readable_sources_with_sso_also_active(
    api, db, world, pair, streams
):
    other, acme, studio = pair
    workspace = await db.get_one(Workspace, uuid.UUID(other))
    workspace.settings = {**workspace.settings, "require_two_step": True}
    token = await create_session(db, world.editor.id, method=SessionMethod.OIDC)
    await db.commit()
    sso = api.client()
    sso.cookies.set(SESSION_COOKIE, token)
    await data(await sso.patch(f"/conversations/{studio['id']}/preferences", json={"muted": True}))
    assert (await data(await sso.get(thread(acme))))["muted_in"] == "Studio"

    password = world.editor.client
    assert (await data(await password.get(thread(acme))))["muted_in"] is None
    sso_actor = Actor(sso, world.editor.id, world.editor.email)
    connected = {
        "password": await streams.connect(world.editor),
        "sso": await streams.connect(sso_actor),
    }
    await post(world.owner, acme, "Notify the password session")
    [notice] = (await data(await password.get("/notifications")))["items"]
    assert notice["excerpt"] == "Notify the password session"
    assert (await data(await sso.get("/notifications"))) == {
        "items": [],
        "has_more": False,
        "unread_count": 0,
    }
    assert (await data(await sso.get("/notifications/counts")))["total"] == 0
    assert (await data(await password.get("/notifications/counts")))["total"] == 1
    frames = await received(db, connected)
    assert sum(frame["type"] == "notification.created" for frame in frames["password"]) == 1
    assert all(frame["type"] != "notification.created" for frame in frames["sso"])


async def test_remaining_group_members_can_send_after_workspace_departure(world):
    group = await open_direct(world.owner, world.acme, world.admin, world.editor)
    client = world.owner.client
    assert (
        await client.delete(f"/workspaces/{world.acme}/members/{world.editor.id}")
    ).status_code == 204

    for remaining in (world.owner, world.admin):
        result = await data(await remaining.client.get(thread(group)))
        assert result["writable"]
        assert not result["needs_destination"]
    result = await data(
        await world.admin.client.post(f"{thread(group)}/messages", json={"body": "Still a group"}),
        201,
    )
    assert result["conversation_id"] == group["id"]
    assert (await world.editor.client.get(thread(group))).status_code in (401, 404)


async def test_group_send_skips_newer_source_missing_a_listed_participant(api, world):
    other = (await api.create_workspace(world.owner, "Studio"))["id"]
    for person in (world.admin, world.editor):
        await api.add(world.owner, other, person)
    acme = await open_direct(world.owner, world.acme, world.admin, world.editor)
    studio = await open_direct(world.owner, other, world.admin, world.editor)
    await post(world.owner, acme, "Earlier")
    await post(world.owner, studio, "Latest")

    client = world.owner.client
    assert (await data(await client.get(thread(acme))))["target"]["id"] == studio["id"]
    assert (
        await client.delete(f"/workspaces/{other}/members/{world.editor.id}")
    ).status_code == 204
    info = await data(await client.get(thread(studio)))
    assert {person["user_id"] for person in info["participants"]} == {
        str(person.id) for person in (world.owner, world.admin, world.editor)
    }
    assert info["target"]["id"] == acme["id"]
    sent = await data(
        await client.post(f"{thread(studio)}/messages", json={"body": "For everyone"}), 201
    )
    assert sent["conversation_id"] == acme["id"]
    assert (await data(await world.editor.client.get(f"/messages/{sent['id']}")))["body"] == (
        "For everyone"
    )


async def test_attachment_target_is_resolved_again_if_peer_leaves_before_lock(
    world, pair, monkeypatch
):
    studio_id, acme, studio = pair
    await post(world.owner, acme, "First source")
    await post(world.owner, studio, "Current destination")
    file = await data(await upload(world.owner, studio), 201)
    client = world.owner.client
    path = f"{thread(acme)}/messages"
    reached, resume = asyncio.Event(), asyncio.Event()
    original_lock = global_messages.lock_person

    async def pause_before_lock(session, user_id, workspace_id):
        if str(workspace_id) == studio_id:
            reached.set()
            await resume.wait()
        await original_lock(session, user_id, workspace_id)

    monkeypatch.setattr(global_messages, "lock_person", pause_before_lock)
    async with asyncio.TaskGroup() as tasks:
        pending = tasks.create_task(
            client.post(
                path,
                json={
                    "body": "With a file",
                    "attachment_ids": [file["id"]],
                    "attachment_conversation_id": studio["id"],
                },
            )
        )
        try:
            await asyncio.wait_for(reached.wait(), 5)
            assert (
                await client.delete(f"/workspaces/{studio_id}/members/{world.editor.id}")
            ).status_code == 204
        finally:
            resume.set()

    assert (await data(pending.result(), 409))["code"] == "conversation.write_target_changed"
    replacement = await data(await upload(world.owner, acme), 201)
    sent = await data(
        await client.post(
            path,
            json={
                "body": "With a file",
                "attachment_ids": [replacement["id"]],
                "attachment_conversation_id": acme["id"],
            },
        ),
        201,
    )
    assert sent["conversation_id"] == acme["id"]


async def test_global_schedule_creates_a_writable_source_after_guest_departure(api, world):
    studio = (await api.create_workspace(world.owner, "Studio"))["id"]
    channel = await create_channel(world.owner, world.general, "welcome schedule", level_rank=0)
    guest = await invite_guest(api, world.owner, world.acme, "scheduledguest@example.com", channel)
    await api.add(world.owner, studio, guest)
    direct = await open_direct(world.owner, world.acme, guest)
    client = world.owner.client
    assert (await client.delete(f"/workspaces/{world.acme}/members/{guest.id}")).status_code == 204

    scheduled = await data(
        await client.post(
            f"{thread(direct)}/scheduled-messages", json={"body": "Later", "send_at": later()}
        ),
        201,
    )
    assert scheduled["workspace_id"] == studio
    assert scheduled["conversation_id"] != direct["id"]
    assert (await data(await client.get(thread(direct))))["target"]["id"] == scheduled[
        "conversation_id"
    ]


async def test_new_message_requires_the_selected_workspace_when_creating(api, db, world):
    studio = (await api.create_workspace(world.owner, "Studio"))["id"]
    await api.add(world.owner, studio, world.editor)
    workspace = await db.get_one(Workspace, uuid.UUID(studio))
    workspace.settings = {**workspace.settings, "require_two_step": True}
    token = await create_session(db, world.owner.id, method=SessionMethod.OIDC)
    await db.commit()
    verified = api.client()
    verified.cookies.set(SESSION_COOKIE, token)
    payload = {
        "user_ids": [str(world.editor.id)],
        "current_workspace_id": studio,
        "require_current_workspace": True,
    }
    await data(await verified.post(f"{BASE}/direct", json=payload), 404)
    assert (await data(await verified.get(LIST)))["items"] == []

    existing = await open_direct(world.owner, world.acme, world.editor)
    assert (await data(await verified.post(f"{BASE}/direct", json=payload)))["target"][
        "id"
    ] == existing["id"]


async def test_global_history_keeps_provenance_for_messages_from_before_merge(api, db, world):
    first = await open_direct(world.owner, world.acme, world.editor)
    client = world.owner.client
    early = await data(
        await client.post(f"{thread(first)}/messages", json={"body": "Before merge"}), 201
    )
    assert not early["from_global"]
    old_message = await db.get_one(Message, uuid.UUID(early["id"]))
    old_message.integration = {"from_global": True}
    await db.commit()

    studio = (await api.create_workspace(world.owner, "Studio"))["id"]
    await api.add(world.owner, studio, world.editor)
    await open_direct(world.owner, studio, world.editor)
    merged = await data(
        await client.post(f"{thread(first)}/messages", json={"body": "After merge"}), 201
    )
    page = await data(await client.get(f"{thread(first)}/messages"))
    assert {item["id"]: item["from_global"] for item in page["items"]} == {
        early["id"]: False,
        merged["id"]: True,
    }


async def test_global_message_provenance_is_scoped_to_each_reader(api, db, world, pair, streams):
    studio_id, acme, studio = pair
    workspace = await db.get_one(Workspace, uuid.UUID(studio_id))
    workspace.settings = {**workspace.settings, "require_two_step": True}
    sender_client = api.client()
    sender_client.cookies.set(
        SESSION_COOKIE, await create_session(db, world.owner.id, method=SessionMethod.OIDC)
    )
    await db.commit()
    sender = Actor(sender_client, world.owner.id, world.owner.email)
    connected = await connect_streams(streams, sender, world.editor)
    sent = await data(
        await sender_client.post(f"{thread(acme)}/messages", json={"body": "Visible in Acme"}),
        201,
    )
    assert sent["conversation_id"] == acme["id"]
    assert sent["from_global"]

    reader = world.editor.client
    assert (await reader.get(thread(studio))).status_code == 404
    for path in (f"{thread(acme)}/messages", f"/conversations/{acme['id']}/messages"):
        [message] = (await data(await reader.get(path)))["items"]
        assert message["id"] == sent["id"]
        assert not message["from_global"]
    assert not (await data(await reader.get(f"/messages/{sent['id']}")))["from_global"]
    frames = await received(db, connected)
    for actor in (sender, world.editor):
        [message] = [
            frame["data"]["message"]
            for frame in frames[actor.email.split("@")[0]]
            if frame["type"] == "message.created"
        ]
        assert message["from_global"] is (actor is sender)

    verified_reader = api.client()
    verified_reader.cookies.set(
        SESSION_COOKIE, await create_session(db, world.editor.id, method=SessionMethod.OIDC)
    )
    await db.commit()
    sent_without_studio = await data(
        await world.owner.client.post(
            f"{thread(acme)}/messages", json={"body": "Sent without Studio access"}
        ),
        201,
    )
    assert not sent_without_studio["from_global"]
    seen = await data(await verified_reader.get(f"/messages/{sent_without_studio['id']}"))
    assert seen["from_global"]


async def test_group_draft_identity_and_legacy_keys_follow_membership_history(api, world):
    other = (await api.create_workspace(world.owner, "Studio"))["id"]
    for person in (world.admin, world.editor):
        await api.add(world.owner, other, person)
    acme = await open_direct(world.owner, world.acme, world.admin, world.editor)
    studio = await open_direct(world.owner, other, world.admin, world.editor)
    reader = world.editor.client
    initial = await data(await reader.get(thread(studio)))
    assert (await data(await reader.get(thread(acme))))["draft_identity"] == initial[
        "draft_identity"
    ]
    assert (
        await world.owner.client.delete(f"/workspaces/{other}/members/{world.editor.id}")
    ).status_code == 204
    await data(await add_member(world.owner, acme, world.viewer, confirm_widening=True))
    changed = await data(await reader.get(thread(acme)))
    assert changed["draft_identity"] == initial["draft_identity"]
    assert [source["conversation_id"] for source in changed["sources"]] == [acme["id"]]
    before = {str(person.id) for person in (world.owner, world.admin, world.editor)}
    assert {frozenset(people) for people in changed["draft_participant_sets"]} == {
        frozenset(before),
        frozenset(before | {str(world.viewer.id)}),
    }


async def test_group_draft_identity_survives_losing_either_of_two_merged_histories(api, world):
    other = (await api.create_workspace(world.owner, "Studio"))["id"]
    for person in (world.admin, world.editor, world.viewer):
        await api.add(world.owner, other, person)
    acme = await open_direct(world.owner, world.acme, world.admin, world.editor)
    studio = await open_direct(world.owner, other, world.editor, world.viewer)
    await data(await add_member(world.owner, acme, world.viewer, confirm_widening=True))
    await data(await add_member(world.owner, studio, world.admin, confirm_widening=True))
    reader = world.editor.client
    original = await data(await reader.get(thread(acme)))
    assert len(original["sources"]) == 2
    assert (await data(await reader.get(thread(studio))))["draft_identity"] == original[
        "draft_identity"
    ]
    assert (
        await world.owner.client.delete(f"/workspaces/{world.acme}/members/{world.editor.id}")
    ).status_code == 204
    remaining = await data(await reader.get(thread(studio)))
    assert [source["conversation_id"] for source in remaining["sources"]] == [studio["id"]]
    assert remaining["draft_identity"] == original["draft_identity"]


async def test_group_draft_identity_survives_merging_with_a_two_person_source(api, world):
    other = (await api.create_workspace(world.owner, "Studio"))["id"]
    for person in (world.admin, world.editor):
        await api.add(world.owner, other, person)
    group = await open_direct(world.owner, other, world.admin, world.editor)
    reader = world.editor.client
    before = await data(await reader.get(thread(group)))
    direct = await open_direct(world.owner, world.acme, world.editor)
    await post(world.owner, direct, "Make the two-person source the write target")
    assert (
        await world.owner.client.delete(f"/conversations/{group['id']}/members/{world.admin.id}")
    ).status_code == 204
    merged = await data(await reader.get(thread(group)))
    assert merged["target"]["id"] == direct["id"]
    assert merged["draft_identity"] == before["draft_identity"]
    assert (
        await world.owner.client.delete(f"/workspaces/{other}/members/{world.editor.id}")
    ).status_code == 204
    assert (await data(await reader.get(thread(direct))))["draft_identity"] == before[
        "draft_identity"
    ]


async def test_the_list_shows_the_last_message_as_plain_text_with_its_author(world):
    channel = await create_channel(world.owner, world.general, "plans")
    await add_member(world.owner, channel, world.editor)
    page = await create_page(world.owner, world.general, "Opening *plan*")
    private = await create_page(world.owner, world.general, "Salaries", private=True)
    people = await data(await world.owner.client.get(f"/workspaces/{world.acme}/members"))
    editor = next(person for person in people if person["user_id"] == str(world.editor.id))
    await post(
        world.owner,
        channel,
        f"**Hi** [[user:{world.editor.id}]], see [[page:{page['id']}]] in "
        f"[[channel:{channel['id']}]] and [the notes](https://example.com)[[page:{private['id']}]]"
        "\n\n- one\n- `two`",
    )
    [row] = (await data(await world.editor.client.get(LIST, params={"kind": "channel"})))["items"]
    assert row["preview"] == (
        f"Hi @{editor['name']}, see Opening *plan* in #plans and the notes one two"
    )
    assert "Salaries" not in str(row)
    assert (row["preview_kind"], row["preview_author_id"]) == ("text", str(world.owner.id))
    assert row["preview_author"]


async def test_the_list_says_when_the_last_message_is_only_files(world, storage_dir):  # noqa: F811
    channel = await create_channel(world.owner, world.general, "pictures")
    file = (await upload(world.owner, channel)).json()
    await post(world.owner, channel, "", attachment_ids=[file["id"]])
    [row] = (await data(await world.owner.client.get(LIST, params={"kind": "channel"})))["items"]
    assert (row["preview"], row["preview_kind"]) == (None, "files")


async def test_a_conversation_opens_at_a_date(world, db):
    channel = await create_channel(world.owner, world.general, "diary")
    written = [await post(world.owner, channel, f"day {day}") for day in range(3)]
    for day, message in enumerate(written):
        row = await db.get(Message, uuid.UUID(message["id"]))
        row.created_at = datetime(2026, 5, 1 + day * 2, 9, tzinfo=UTC)
    await db.commit()

    async def at(moment: str, actor=world.owner, status_code: int = 200):
        response = await actor.client.get(
            f"{thread(channel)}/message-at", params={"moment": moment}
        )
        return (await data(response, status_code)).get("message_id")

    assert await at("2026-01-01T00:00:00Z") == written[0]["id"]
    assert await at("2026-05-02T00:00:00+02:00") == written[1]["id"]
    # After the last one: the end of the history.
    assert await at("2026-08-01T00:00:00Z") == written[2]["id"]
    await at("2026-08-01T00:00:00", status_code=422)
    assert (
        await world.outsider.client.get(
            f"{thread(channel)}/message-at", params={"moment": "2026-01-01T00:00:00Z"}
        )
    ).status_code == 404


async def last_preview(actor, conversation: dict) -> tuple[str | None, str | None]:
    rows = (await data(await actor.client.get(LIST)))["items"]
    [row] = [row for row in rows if row["conversation"]["id"] == conversation["id"]]
    return row["preview"], row["preview_kind"]


async def test_a_preview_names_to_a_guest_only_who_they_share_a_conversation_with(
    api: Api, world: World
):
    channel = await create_channel(world.owner, world.general, "partners", level_rank=0)
    guest = await invite_guest(api, world.owner, world.acme, "reader@example.com", channel)
    created = await world.owner.client.post(
        f"/workspaces/{world.acme}/mention-groups",
        json={"name": "secret-team", "member_ids": [str(world.editor.id)]},
    )
    group = await data(created, 201)
    await post(
        world.owner,
        channel,
        f"Ask [[user:{world.editor.id}]], [[group:{group['id']}]] or [[user:{world.owner.id}]]",
    )
    people = await data(await world.owner.client.get(f"/workspaces/{world.acme}/members"))
    names = {person["user_id"]: person["name"] for person in people}
    editor, owner = names[str(world.editor.id)], names[str(world.owner.id)]
    assert await last_preview(world.owner, channel) == (
        f"Ask @{editor}, @secret-team or @{owner}",
        "text",
    )
    assert await last_preview(guest, channel) == (f"Ask @someone, @group or @{owner}", "text")


async def test_a_preview_never_names_someone_outside_its_workspace(world: World):
    channel = await create_channel(world.owner, world.general, "ids")
    await post(world.owner, channel, f"See [[user:{world.outsider.id}]]")
    assert await last_preview(world.owner, channel) == ("See @someone", "text")


async def test_a_preview_survives_a_body_that_spells_its_own_markers(world):
    channel = await create_channel(world.owner, world.general, "markers")
    await post(world.owner, channel, f"a &#xE000;7&#xE001; b &#xE000;{'9' * 5000}&#xE001; c")
    text, kind = await last_preview(world.owner, channel)
    assert kind == "text"
    assert text is not None
    assert text.startswith("a b")


async def test_a_preview_without_text_says_what_the_message_is(world):
    channel = await create_channel(world.owner, world.general, "kinds")
    original = await post(world.owner, channel, "the original")
    direct = await open_direct(world.owner, world.acme, world.editor)
    forwarded = await world.owner.client.post(
        f"/messages/{original['id']}/forward", json={"conversation_id": direct["id"]}
    )
    assert forwarded.status_code == 201, forwarded.text
    assert await last_preview(world.editor, direct) == (None, "forward")

    private = await create_page(world.owner, world.general, "Salaries", private=True)
    await post(world.owner, direct, f"[[page:{private['id']}]]")
    assert await last_preview(world.editor, direct) == (None, "text")

    await set_calls(world.owner, world.acme, calls="rooms", call_link_template=JITSI)
    started = await world.owner.client.post(f"/conversations/{channel['id']}/calls", json={})
    assert started.status_code == 201, started.text
    assert await last_preview(world.owner, channel) == (None, "call")
