"""Calls in conversations, held by the service the company already uses.

Syna posts a call message with the link and nothing else: the tests cover the workspace
setting, how a link comes to exist, who may start a call, and that the link never leaves
the conversation's readers through the copies of its text.
"""

import json
import uuid
from urllib.parse import urlsplit

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.memory.models import MemoryItem
from syna.messaging import calls, tasks
from syna.messaging.models import Message

from .conftest import Actor, Api, World
from .messaging import create_channel, history, open_direct, post
from .test_guests import invite_guest
from .test_mail import Outbox, send_due, smtp  # noqa: F401 - the fixture
from .test_push import PushService, decrypt, device, run_push, service, subscribe  # noqa: F401

JITSI = "https://meet.jit.si/{room}"


async def set_calls(admin: Actor, workspace_id: str, **fields) -> dict:
    response = await admin.client.patch(f"/workspaces/{workspace_id}/settings", json=fields)
    assert response.status_code == 200, response.text
    return response.json()


async def workspace_of(actor: Actor, workspace_id: str) -> dict:
    response = await actor.client.get(f"/workspaces/{workspace_id}")
    assert response.status_code == 200, response.text
    return response.json()


# --- The workspace setting ----------------------------------------------------------


async def test_calls_are_off_by_default(world: World) -> None:
    settings = (await world.owner.client.get(f"/workspaces/{world.acme}/settings")).json()
    assert settings["calls"] == "off"
    assert settings["call_link_template"] is None
    assert settings["call_link_hosts"] == []
    workspace = await workspace_of(world.editor, world.acme)
    assert workspace["calls"] == "off"
    assert workspace["call_room_host"] is None


async def test_members_learn_the_mode_and_the_host_never_the_template(world: World) -> None:
    template = "https://meet.example.com/team/{room}?config.prejoinPageEnabled=true"
    await set_calls(world.owner, world.acme, calls="both", call_link_template=template)
    workspace = await workspace_of(world.viewer, world.acme)
    assert workspace["calls"] == "both"
    assert workspace["call_room_host"] == "meet.example.com"
    assert template not in str(workspace)
    member = await world.viewer.client.get(f"/workspaces/{world.acme}/settings")
    assert member.status_code == 403


@pytest.mark.parametrize(
    ("template", "reason"),
    [
        ("http://meet.jit.si/{room}", "not_https"),
        ("https://meet.jit.si/static", "room"),
        ("https://meet.jit.si/{room}/{room}", "room"),
        ("https://{room}.meet.jit.si/", "host"),
        ("https://meet.jit.si/x#{room}", "room"),
        ("https://user:secret@meet.jit.si/{room}", "host"),
        ("https://meet.jit.si/{room}?name={conversation}", "placeholder"),
        ("https://meet.jit.si/{room} now", "unsafe"),
        ("javascript:alert(1)//{room}", "not_https"),
        ("https://meet.jit.si/" + "a" * 300 + "{room}", "too_long"),
    ],
)
async def test_a_template_is_an_https_address_with_one_room(
    world: World, template: str, reason: str
) -> None:
    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings",
        json={"calls": "rooms", "call_link_template": template},
    )
    assert response.status_code == 422, response.text
    assert response.json()["code"] in ("settings.call_template_invalid", "request.invalid")
    if response.json()["code"] == "settings.call_template_invalid":
        assert response.json()["params"]["reason"] == reason
    assert (await workspace_of(world.owner, world.acme))["calls"] == "off"


async def test_a_template_may_put_the_room_in_the_query(world: World) -> None:
    template = "https://video.example.com:8443/join?room={room}"
    settings = await set_calls(world.owner, world.acme, calls="rooms", call_link_template=template)
    assert settings["call_link_template"] == template


async def test_rooms_need_a_template(world: World) -> None:
    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"calls": "rooms"}
    )
    assert response.status_code == 422
    assert response.json()["code"] == "settings.call_template_required"
    await set_calls(world.owner, world.acme, calls="personal")
    # The template that a mode needs can come in the same change.
    await set_calls(world.owner, world.acme, calls="both", call_link_template=JITSI)


async def test_allowed_hosts_are_names(world: World) -> None:
    settings = await set_calls(
        world.owner, world.acme, calls="personal", call_link_hosts=[" Zoom.US ", "zoom.us"]
    )
    assert settings["call_link_hosts"] == ["zoom.us"]
    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"call_link_hosts": ["https://zoom.us/j"]}
    )
    assert response.status_code == 422
    assert response.json()["code"] == "settings.call_host_invalid"


async def test_turning_calls_on_needs_a_browser_session(api: Api, world: World) -> None:
    client, _ = await api.token(world.owner)
    response = await client.patch(
        f"/workspaces/{world.acme}/settings",
        json={"calls": "rooms", "call_link_template": JITSI},
    )
    assert response.status_code == 403
    assert response.json()["code"] == "auth.session_required"


async def test_changing_the_settings_is_for_admins(world: World) -> None:
    response = await world.editor.client.patch(
        f"/workspaces/{world.acme}/settings", json={"calls": "personal"}
    )
    assert response.status_code == 403


# --- Links ------------------------------------------------------------------------


def test_a_room_is_random_lowercase_and_long_enough() -> None:
    rooms = {calls.room_name() for _ in range(200)}
    assert len(rooms) == 200
    for room in rooms:
        assert room.startswith("syna-")
        random = room.removeprefix("syna-")
        # 26 characters of base32: 130 bits, of which 128 random.
        assert len(random) == 26
        assert random == random.lower()
        assert random.isalnum()


def test_the_allow_list_takes_subdomains() -> None:
    assert calls.host_allowed("us02web.zoom.us", ["zoom.us"])
    assert calls.host_allowed("zoom.us", ["zoom.us"])
    assert not calls.host_allowed("evilzoom.us", ["zoom.us"])
    assert not calls.host_allowed("zoom.us.example.com", ["zoom.us"])
    assert calls.host_allowed("anything.example", [])


# --- Starting a call --------------------------------------------------------------


@pytest.fixture(autouse=True)
def _fresh_limits() -> None:
    calls.by_person.clear()
    calls.by_conversation.clear()


@pytest.fixture
async def channel(world: World) -> dict:
    return await create_channel(world.editor, world.general, "launch-plan")


async def start(actor: Actor, conversation: dict, **fields):
    return await actor.client.post(f"/conversations/{conversation['id']}/calls", json=fields)


async def started(actor: Actor, conversation: dict, **fields) -> dict:
    response = await start(actor, conversation, **fields)
    assert response.status_code == 201, response.text
    return response.json()


async def test_calls_off_refuse_to_start(world: World, channel: dict) -> None:
    response = await start(world.editor, channel)
    assert response.status_code == 409
    assert response.json()["code"] == "call.off"


async def test_a_room_call_posts_a_fresh_room_of_the_template(world: World, channel: dict) -> None:
    await set_calls(world.owner, world.acme, calls="rooms", call_link_template=JITSI)
    first = await started(world.editor, channel)
    second = await started(world.editor, channel)
    assert first["author_id"] == str(world.editor.id)
    assert first["author_kind"] == "person"
    assert first["body"] == "started a call"
    assert first["system"] is None
    assert first["call"]["host"] == "meet.jit.si"
    for message in (first, second):
        url = urlsplit(message["call"]["url"])
        assert (url.scheme, url.hostname) == ("https", "meet.jit.si")
        assert url.path.startswith("/syna-")
    assert first["call"]["url"] != second["call"]["url"]
    # Another member reads the same link.
    [seen] = [
        item for item in (await history(world.admin, channel))["items"] if item["id"] == first["id"]
    ]
    assert seen["call"] == first["call"]


async def test_the_room_never_carries_the_conversation(api: Api, world: World) -> None:
    await set_calls(world.owner, world.acme, calls="rooms", call_link_template=JITSI)
    project = await api.create_project(world.owner, world.acme, "Acquisition Falcon")
    channel = await create_channel(world.owner, project["id"], "falcon-secret")
    message = await started(world.owner, channel)
    room = urlsplit(message["call"]["url"]).path.lower()
    for word in ("falcon", "secret", "acquisition", "acme", "olivia", channel["id"][:8]):
        assert word not in room


async def test_a_call_starts_in_a_thread(world: World, channel: dict) -> None:
    await set_calls(world.owner, world.acme, calls="rooms", call_link_template=JITSI)
    root = await post(world.editor, channel, "can we talk about the plan?")
    message = await started(world.admin, channel, thread_root_id=root["id"])
    assert message["thread_root_id"] == root["id"]
    thread = await world.editor.client.get(f"/messages/{root['id']}/thread")
    assert message["id"] in [reply["id"] for reply in thread.json()["replies"]]


async def test_a_call_message_is_deleted_like_a_message_and_never_edited(
    db: AsyncSession, world: World, channel: dict
) -> None:
    await set_calls(world.owner, world.acme, calls="rooms", call_link_template=JITSI)
    message = await started(world.editor, channel)
    edited = await world.editor.client.patch(
        f"/messages/{message['id']}", json={"body": "https://evil.example.com"}
    )
    assert edited.status_code == 409
    assert edited.json()["code"] == "message.not_editable"
    deleted = await world.editor.client.delete(f"/messages/{message['id']}")
    assert deleted.status_code == 204
    # The link goes with the text.
    row = await db.get_one(Message, uuid.UUID(message["id"]))
    assert (row.body, row.system_event) == ("", None)


async def test_who_may_start_a_call(api: Api, world: World, channel: dict) -> None:
    await set_calls(world.owner, world.acme, calls="rooms", call_link_template=JITSI)
    # A guest of the channel can, like everyone in it.
    guest = await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", channel)
    assert (await start(guest, channel)).status_code == 201
    # Someone who cannot read a private channel is answered as if it did not exist.
    private = await create_channel(world.editor, world.general, "reorg", is_private=True)
    hidden = await start(world.viewer, private)
    missing = await world.viewer.client.post(f"/conversations/{uuid.uuid4()}/calls", json={})
    assert (hidden.status_code, hidden.json()) == (missing.status_code, missing.json())
    assert hidden.status_code == 404
    other = await start(world.outsider, channel)
    assert other.status_code == 404
    # A guest outside a channel neither.
    assert (await start(guest, private)).status_code == 404
    # An archived conversation refuses.
    archived = await world.editor.client.post(f"/conversations/{channel['id']}/archive")
    assert archived.status_code == 200, archived.text
    refused = await start(world.editor, channel)
    assert refused.status_code == 409
    assert refused.json()["code"] == "conversation.archived"


async def test_a_browser_session_only(api: Api, world: World, channel: dict) -> None:
    await set_calls(world.owner, world.acme, calls="rooms", call_link_template=JITSI)
    client, _ = await api.token(world.editor, include_conversations=True)
    response = await client.post(f"/conversations/{channel['id']}/calls", json={})
    assert response.status_code == 403
    assert response.json()["code"] == "auth.session_required"
    response = await client.put("/auth/me/meeting-link", json={"url": "https://zoom.us/j/1"})
    assert response.json()["code"] == "auth.session_required"


async def test_calls_are_rate_limited(world: World, channel: dict) -> None:
    await set_calls(world.owner, world.acme, calls="rooms", call_link_template=JITSI)
    for _ in range(5):
        await started(world.editor, channel)
    refused = await start(world.editor, channel)
    assert refused.status_code == 429
    assert refused.json()["code"] == "call.rate_limited"
    assert int(refused.headers["Retry-After"]) >= 1
    # The conversation has its own ceiling.
    for _ in range(5):
        await started(world.admin, channel)
    assert (await start(world.owner, channel)).status_code == 429


async def test_the_audit_log_keeps_the_host_and_not_the_link(
    api: Api, world: World, channel: dict
) -> None:
    await set_calls(world.owner, world.acme, calls="rooms", call_link_template=JITSI)
    message = await started(world.editor, channel)
    [event] = [
        e
        for e in await api.audit(world.owner, world.acme)
        if e["action"] == "conversation.start_call"
    ]
    assert event["metadata"] == {"host": "meet.jit.si"}
    assert event["target_id"] == channel["id"]
    room = urlsplit(message["call"]["url"]).path.strip("/")
    assert room not in json.dumps(await api.audit(world.owner, world.acme))


# --- A person's own link ----------------------------------------------------------


async def test_a_personal_link_is_validated_and_stripped_of_credentials(world: World) -> None:
    url = "/auth/me/meeting-link"
    assert (await world.editor.client.get(url)).json() == {"url": None, "host": None}
    for value, reason in [
        ("http://zoom.us/j/1", "not_https"),
        ("javascript:alert(1)", "malformed"),
        ("ftp://zoom.us/j/1", "not_https"),
        ("https://zoom.us/j/1 2", "malformed"),
        ("https://zoom.us/" + "x" * 1000, "too_long"),
        ("https://", "malformed"),
    ]:
        response = await world.editor.client.put(url, json={"url": value})
        assert response.status_code == 422, value
        if response.json()["code"] == "call.link_invalid":
            assert response.json()["params"]["reason"] == reason, value
    saved = await world.editor.client.put(
        url, json={"url": " https://me:pw@US02web.Zoom.us/j/123?pwd=abc "}
    )
    assert saved.json() == {
        "url": "https://us02web.zoom.us/j/123?pwd=abc",
        "host": "us02web.zoom.us",
    }
    schemeless = await world.editor.client.put(url, json={"url": "meet.google.com/abc-defg-hij"})
    assert schemeless.json()["url"] == "https://meet.google.com/abc-defg-hij"
    assert (await world.editor.client.delete(url)).status_code == 204
    assert (await world.editor.client.get(url)).json()["url"] is None


async def test_personal_links_need_saving_first_and_follow_the_allow_list(
    world: World, channel: dict
) -> None:
    await set_calls(world.owner, world.acme, calls="personal", call_link_hosts=["zoom.us"])
    refused = await start(world.editor, channel)
    assert refused.status_code == 409
    assert refused.json()["code"] == "call.link_required"
    url = "/auth/me/meeting-link"
    meet = {"url": "https://meet.google.com/abc-defg-hij", "workspace_id": world.acme}
    response = await world.editor.client.put(url, json=meet)
    assert response.status_code == 422
    assert response.json()["code"] == "call.host_not_allowed"
    assert response.json()["params"] == {"host": "meet.google.com"}
    # Saved without a workspace, the link is still checked where a call starts.
    await world.editor.client.put(url, json={"url": meet["url"]})
    blocked = await start(world.editor, channel)
    assert blocked.json()["code"] == "call.host_not_allowed"
    zoom = {"url": "https://us02web.zoom.us/j/123", "workspace_id": world.acme}
    assert (await world.editor.client.put(url, json=zoom)).status_code == 200
    message = await started(world.editor, channel)
    assert message["call"] == {"url": "https://us02web.zoom.us/j/123", "host": "us02web.zoom.us"}
    # Checking a workspace needs to be part of it.
    foreign = await world.viewer.client.put(url, json={**zoom, "workspace_id": world.other})
    assert foreign.status_code in (403, 404)


async def test_both_uses_the_own_link_when_saved_and_a_room_otherwise(
    world: World, channel: dict
) -> None:
    await set_calls(world.owner, world.acme, calls="both", call_link_template=JITSI)
    room = await started(world.editor, channel)
    assert room["call"]["host"] == "meet.jit.si"
    await world.admin.client.put("/auth/me/meeting-link", json={"url": "https://zoom.us/j/9"})
    own = await started(world.admin, channel)
    assert own["call"]["url"] == "https://zoom.us/j/9"


# --- The link stays with the readers ---------------------------------------------


async def test_the_link_stays_out_of_memory_and_search(
    db: AsyncSession, world: World, channel: dict
) -> None:
    await set_calls(world.owner, world.acme, calls="rooms", call_link_template=JITSI)
    await post(world.editor, channel, "kick-off of the launch plan")
    message = await started(world.editor, channel)
    room = urlsplit(message["call"]["url"]).path.strip("/")
    await tasks.sync_memory.func(conversation_id=channel["id"])
    mirrored = list(
        await db.scalars(
            select(MemoryItem.body).where(MemoryItem.connection_id == uuid.UUID(channel["id"]))
        )
    )
    assert any("started a call" in body for body in mirrored)
    assert not any(room in body or "meet.jit.si" in body for body in mirrored)
    search = f"/workspaces/{world.acme}/messages/search"
    for words in (room, "meet.jit.si", "jit"):
        found = await world.admin.client.get(search, params={"q": words})
        assert found.status_code == 200
        assert found.json()["items"] == [], words


async def test_the_link_stays_out_of_e_mail(
    db: AsyncSession,
    api: Api,
    world: World,
    smtp: Outbox,  # noqa: F811
) -> None:
    await set_calls(world.owner, world.acme, calls="rooms", call_link_template=JITSI)
    rita = await api.join(world.owner, world.acme, "rita@corp-mail.org", clearance_rank=10)
    await rita.client.patch("/notifications/settings", json={"message_text": "full"})
    await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"notification_text": "full"}
    )
    direct = await open_direct(world.editor, world.acme, rita)
    message = await started(world.editor, direct)
    assert await send_due(db, rita, direct["id"]) == 1
    sent = smtp.text() + smtp.html() + smtp.messages[-1]["Subject"]
    assert "started a call" in sent
    assert message["call"]["url"] not in sent
    assert "meet.jit.si" not in sent


async def test_the_link_stays_out_of_push(
    db: AsyncSession,
    world: World,
    service: PushService,  # noqa: F811
) -> None:
    await set_calls(world.owner, world.acme, calls="rooms", call_link_template=JITSI)
    await world.admin.client.patch("/notifications/settings", json={"message_text": "full"})
    await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"notification_text": "full"}
    )
    subscription, private = device()
    await subscribe(world.admin, subscription)
    direct = await open_direct(world.editor, world.acme, world.admin)
    message = await started(world.editor, direct)
    assert await run_push(db, world.admin) == 1
    [request] = service.requests
    data = json.dumps(json.loads(decrypt(request.content, private, subscription["keys"]["auth"])))
    assert "started a call" in data
    assert message["call"]["url"] not in data
    assert "meet.jit.si" not in data


async def test_the_link_reaches_the_readers_of_a_direct_conversation_only(
    world: World,
) -> None:
    await set_calls(world.owner, world.acme, calls="rooms", call_link_template=JITSI)
    direct = await open_direct(world.editor, world.acme, world.viewer)
    message = await started(world.viewer, direct)
    read = await world.editor.client.get(f"/messages/{message['id']}")
    assert read.json()["call"] == message["call"]
    assert (await world.admin.client.get(f"/messages/{message['id']}")).status_code == 404
