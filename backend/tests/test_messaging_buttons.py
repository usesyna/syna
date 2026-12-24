"""Buttons under a message of a bot: the first press answers for everyone."""

import pytest
from httpx import AsyncClient

from .bot_support import add_bot, bot_stream, bot_token, install_bot
from .conftest import Actor, Api, Streams, World
from .messaging import add_member, create_channel
from .test_guests import invite_guest

BUTTONS = [
    {"id": "approve", "label": "Approve", "style": "primary"},
    {"id": "reject", "label": "Reject", "style": "danger"},
]


@pytest.fixture
async def bot(world: World) -> dict:
    return await install_bot(world.admin, world.acme)


@pytest.fixture
async def channel(world: World, bot: dict) -> dict:
    channel = await create_channel(world.editor, world.general, "deploys")
    await add_member(world.editor, channel, world.admin)
    await add_bot(world.editor, channel, bot)
    return channel


async def ask(client: AsyncClient, channel: dict, buttons: list[dict], expected: int = 201) -> dict:
    response = await client.post(
        f"/conversations/{channel['id']}/messages",
        json={"body": "Deploy version 7?", "buttons": buttons},
    )
    assert response.status_code == expected, response.text
    return response.json()


async def press(actor: Actor, message: dict, button: str):
    return await actor.client.post(f"/messages/{message['id']}/button", json={"button_id": button})


async def test_the_first_press_answers_and_the_bot_hears_it(
    api: Api, world: World, bot: dict, channel: dict, streams: Streams
) -> None:
    client, token = await bot_token(api, world.admin, bot)
    robot = await bot_stream(streams, token)
    message = await ask(client, channel, BUTTONS)
    assert message["buttons"] == {"items": BUTTONS, "chosen": None}

    assert (await press(world.admin, message, "maybe")).json()["code"] == "button.not_found"
    pressed = await press(world.admin, message, "approve")
    assert pressed.status_code == 200, pressed.text
    assert pressed.json()["buttons"]["chosen"]["user_id"] == str(world.admin.id)
    event = (await robot.expect("button.pressed"))["data"]
    assert (event["message_id"], event["button_id"], event["label"], event["user_id"]) == (
        message["id"],
        "approve",
        "Approve",
        str(world.admin.id),
    )
    late = await press(world.editor, message, "reject")
    assert (late.status_code, late.json()["code"]) == (409, "button.answered")
    seen = await world.editor.client.get(f"/messages/{message['id']}")
    assert seen.json()["buttons"]["chosen"]["id"] == "approve"


async def test_only_a_bot_puts_buttons_and_only_readers_press_them(
    api: Api, world: World, bot: dict, channel: dict
) -> None:
    refused = await ask(world.editor.client, channel, BUTTONS, expected=422)
    assert refused["code"] == "button.bots_only"
    client, _ = await bot_token(api, world.admin, bot)
    same = await ask(client, channel, [BUTTONS[0], BUTTONS[0]], expected=422)
    assert same["code"] == "button.same_id"
    private = await create_channel(world.editor, world.general, "private", is_private=True)
    await add_bot(world.editor, private, bot)
    message = await ask(client, private, BUTTONS)
    assert (await press(world.viewer, message, "approve")).status_code == 404
    own = await client.post(f"/messages/{message['id']}/button", json={"button_id": "approve"})
    assert own.status_code == 401
    # Without the bot, nobody would hear the answer.
    gone = await world.editor.client.delete(f"/conversations/{private['id']}/bots/{bot['id']}")
    assert gone.is_success, gone.text
    assert (await press(world.editor, message, "approve")).json()["code"] == "button.bot_gone"


async def test_a_deleted_message_loses_its_buttons(
    api: Api, world: World, bot: dict, channel: dict
) -> None:
    client, _ = await bot_token(api, world.admin, bot)
    message = await ask(client, channel, BUTTONS)
    assert (await client.delete(f"/messages/{message['id']}")).is_success
    assert (await press(world.editor, message, "approve")).status_code in (404, 409)


async def test_neither_a_guest_nor_a_token_answers(
    api: Api, world: World, bot: dict, channel: dict
) -> None:
    client, _ = await bot_token(api, world.admin, bot)
    message = await ask(client, channel, BUTTONS)
    guest = await invite_guest(api, world.owner, world.acme, "gia@partner.example.com", channel)
    refused = await press(guest, message, "approve")
    assert (refused.status_code, refused.json()["code"]) == (
        403,
        "permission.guest_not_allowed",
    )
    # Someone with a workspace of their own is still a guest in this one.
    own = await guest.client.post("/workspaces", json={"name": "Partner", "slug": "partner"})
    if own.is_success:
        assert (await press(guest, message, "approve")).status_code == 403
    agent, _ = await api.token(world.editor, include_conversations=True)
    by_token = await agent.post(f"/messages/{message['id']}/button", json={"button_id": "approve"})
    assert (by_token.status_code, by_token.json()["code"]) == (403, "auth.session_required")
