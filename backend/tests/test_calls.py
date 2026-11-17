"""Calls in conversations, held by the service the company already uses.

Syna posts a call message with the link and nothing else: the tests cover the workspace
setting, how a link comes to exist, who may start a call, and that the link never leaves
the conversation's readers through the copies of its text.
"""

import pytest

from syna.messaging import calls

from .conftest import Actor, Api, World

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
