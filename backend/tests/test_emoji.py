"""Custom emoji: names, images, who adds and removes them, reactions, and who sees them."""

import struct
import uuid
import zlib
from pathlib import Path

import pytest

from syna.config import get_settings
from syna.messaging.emoji import image_type

from .conftest import Actor, Api, World
from .messaging import create_channel, join, post


@pytest.fixture(autouse=True)
def storage_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path / "blobs")


def png(width: int = 32, height: int = 32) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    pixels = zlib.compress(b"".join(b"\x00" + b"\xff\x00\x00" * width for _ in range(height)))
    return (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", pixels) + chunk(b"IEND", b"")
    )


async def add(actor: Actor, workspace_id: str, name: str, image: bytes | None = None):
    return await actor.client.post(
        f"/workspaces/{workspace_id}/emoji",
        data={"name": name},
        files={"image": ("e.png", image if image is not None else png(), "image/png")},
    )


def test_image_types_are_recognized_from_the_content() -> None:
    assert image_type(png(20, 10)) == ("image/png", 20, 10)
    assert image_type(b"GIF89a" + struct.pack("<HH", 16, 8) + b"\x00" * 10) == ("image/gif", 16, 8)
    webp = b"RIFF" + b"\x00" * 4 + b"WEBPVP8X" + b"\x00" * 8 + (63).to_bytes(3, "little") * 2
    assert image_type(webp) == ("image/webp", 64, 64)
    assert image_type(b"<svg xmlns='http://www.w3.org/2000/svg'/>") is None


async def test_members_add_list_and_use_custom_emoji(world: World) -> None:
    created = await add(world.viewer, world.acme, ":Party-Parrot:")
    assert created.status_code == 201, created.text
    emoji = created.json()
    assert emoji["name"] == "party-parrot"
    listed = (await world.editor.client.get(f"/workspaces/{world.acme}/emoji")).json()
    assert [e["name"] for e in listed] == ["party-parrot"]
    image = await world.editor.client.get(emoji["url"].removeprefix("/api/v1"))
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/png"
    assert image.headers["x-content-type-options"] == "nosniff"
    assert "immutable" in image.headers["cache-control"]
    assert "sandbox" in image.headers["content-security-policy"]


async def test_names_and_images_are_checked(world: World) -> None:
    assert (await add(world.editor, world.acme, "thumbsup")).json()["code"] == "emoji.standard_name"
    assert (await add(world.editor, world.acme, "grinning_face")).status_code == 422
    assert (await add(world.editor, world.acme, "Not Valid!")).json()[
        "code"
    ] == "emoji.invalid_name"
    assert (await add(world.editor, world.acme, "huge", png(512, 512))).status_code == 422
    svg = b"<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'/>"
    assert (await add(world.editor, world.acme, "svg", svg)).json()["code"] == "emoji.invalid_image"
    big = png() + b"\x00" * (300 * 1024)
    assert (await add(world.editor, world.acme, "fat", big)).status_code == 413
    assert (await add(world.editor, world.acme, "ok")).status_code == 422  # standard alias
    created = await add(world.editor, world.acme, "shipit")
    assert created.status_code == 201
    assert (await add(world.admin, world.acme, "shipit")).status_code == 409


async def test_the_workspace_setting_decides_who_adds(world: World) -> None:
    settings = f"/workspaces/{world.acme}/settings"
    assert (
        await world.owner.client.patch(settings, json={"custom_emoji": "admins"})
    ).status_code == 200
    assert (await add(world.editor, world.acme, "mine")).status_code == 403
    assert (await add(world.admin, world.acme, "mine")).status_code == 201


async def test_an_emoji_of_another_workspace_is_not_reachable(world: World) -> None:
    created = (await add(world.outsider, world.other, "secret-logo")).json()
    # Through its own workspace, by someone who is not a member.
    stranger = await world.viewer.client.get(
        f"/workspaces/{world.other}/emoji/{created['id']}/image"
    )
    assert stranger.status_code == 404
    # Through a workspace the caller is in.
    crossed = await world.viewer.client.get(f"/workspaces/{world.acme}/emoji/{created['id']}/image")
    assert crossed.status_code == 404
    assert (await world.viewer.client.get(f"/workspaces/{world.other}/emoji")).status_code == 404


async def test_reactions_with_custom_emoji_keep_the_name_once_it_is_removed(
    world: World,
) -> None:
    created = (await add(world.editor, world.acme, "shipit")).json()
    channel = await create_channel(world.editor, world.general, "launch")
    await join(world.admin, channel)
    message = await post(world.editor, channel, "done :shipit:")
    url = f"/messages/{message['id']}/reactions"
    assert (await world.admin.client.put(f"{url}/:shipit:")).status_code == 204
    assert (await world.admin.client.put(f"{url}/:nope:")).status_code == 204
    assert (await world.admin.client.put(f"{url}/👍")).status_code == 204
    reactions = (await world.admin.client.get(f"/messages/{message['id']}")).json()["reactions"]
    assert {(r["emoji"], r["custom_emoji_id"]) for r in reactions} == {
        (":shipit:", created["id"]),
        (":nope:", None),
        ("👍", None),
    }
    # Removed by an admin (not its author): the reaction stays as text.
    removed = await world.admin.client.delete(f"/workspaces/{world.acme}/emoji/{created['id']}")
    assert removed.status_code == 204
    reactions = (await world.admin.client.get(f"/messages/{message['id']}")).json()["reactions"]
    assert {(r["emoji"], r["custom_emoji_id"]) for r in reactions} == {
        (":shipit:", None),
        (":nope:", None),
        ("👍", None),
    }
    assert (
        await world.editor.client.get(created["url"].removeprefix("/api/v1"))
    ).status_code == 404


async def test_only_the_author_or_an_admin_removes(world: World) -> None:
    created = (await add(world.editor, world.acme, "mine")).json()
    url = f"/workspaces/{world.acme}/emoji/{created['id']}"
    assert (await world.viewer.client.delete(url)).status_code == 403
    assert (await world.editor.client.delete(url)).status_code == 204


async def test_guests_use_custom_emoji_but_do_not_add_them(api: Api, world: World) -> None:
    from .test_guests import invite_guest

    created = (await add(world.editor, world.acme, "shipit")).json()
    channel = await create_channel(world.editor, world.general, "partners")
    guest = await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", channel)
    assert (await guest.client.get(f"/workspaces/{world.acme}/emoji")).status_code == 200
    image = await guest.client.get(created["url"].removeprefix("/api/v1"))
    assert image.status_code == 200
    refused = await add(guest, world.acme, "guest-made")
    assert refused.status_code in (403, 404)
    message = await post(world.editor, channel, "welcome")
    reacted = await guest.client.put(f"/messages/{message['id']}/reactions/:shipit:")
    assert reacted.status_code == 204
    assert uuid.UUID(created["id"])


async def test_a_bot_uses_the_custom_emoji_of_its_workspace_without_listing_them(
    api: Api, world: World
) -> None:
    from .bot_support import add_bot, bot_post, bot_token, install_bot

    created = await add(world.editor, world.acme, "shipit")
    assert created.status_code == 201
    bot = await install_bot(world.admin, world.acme)
    client, _ = await bot_token(api, world.admin, bot)
    channel = await create_channel(world.editor, world.general, "deploys")
    assert (await add_bot(world.editor, channel, bot)).status_code == 200
    said = await bot_post(client, channel, "deployed :shipit:")
    reacted = await client.put(f"/messages/{said['id']}/reactions/:shipit:")
    assert reacted.status_code == 204, reacted.text
    message = (await client.get(f"/messages/{said['id']}")).json()
    assert [(r["emoji"], r["custom_emoji_id"]) for r in message["reactions"]] == [
        (":shipit:", created.json()["id"])
    ]
    # Listing and managing them is for people.
    listed = await client.get(f"/workspaces/{world.acme}/emoji")
    assert listed.json()["code"] == "bot.not_allowed"


async def test_a_workspace_has_a_ceiling_of_custom_emoji(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "custom_emoji_max_per_workspace", 2)
    assert (await add(world.editor, world.acme, "first-one")).status_code == 201
    assert (await add(world.viewer, world.acme, "second-one")).status_code == 201
    third = await add(world.editor, world.acme, "third-one")
    assert third.status_code == 409
    assert third.json()["code"] == "emoji.too_many"
    assert third.json()["params"] == {"max": 2}
    # Another workspace has its own.
    assert (await add(world.owner, world.other, "third-one")).status_code == 201


async def test_uploads_are_throttled_per_person(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from syna.messaging import emoji
    from syna.ratelimit import RateLimiter

    monkeypatch.setattr(emoji, "uploads", RateLimiter(limit=2, window=60))
    assert (await add(world.editor, world.acme, "a1")).status_code == 201
    assert (await add(world.editor, world.acme, "a2")).status_code == 201
    third = await add(world.editor, world.acme, "a3")
    assert third.status_code == 429
    assert third.json()["code"] == "emoji.rate_limited"
    assert "retry-after" in third.headers
    assert (await add(world.viewer, world.acme, "b1")).status_code == 201
