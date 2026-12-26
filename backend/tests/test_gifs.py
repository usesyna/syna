"""The library of GIFs of a workspace: who adds, sees and removes them, and what is a GIF."""

import asyncio
import io
import struct
from pathlib import Path

import pytest
from PIL import Image

from syna import limits
from syna.config import get_settings
from syna.messaging import gifs

from .conftest import Actor, Api, World
from .messaging import create_channel
from .test_emoji import png
from .test_guests import invite_guest


@pytest.fixture(autouse=True)
def storage_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path / "blobs")
    gifs.uploads.clear()


def gif(width: int = 40, height: int = 30) -> bytes:
    kept = io.BytesIO()
    first, second = (Image.new("P", (width, height), color) for color in (0, 1))
    first.putpalette([0, 0, 0, 255, 255, 255])
    second.putpalette([0, 0, 0, 255, 255, 255])
    first.save(kept, "GIF", save_all=True, append_images=[second])
    return kept.getvalue()


def frames(count: int, width: int, height: int, left: int = 0) -> bytes:
    """Frames that say a size and hold one pixel."""
    screen = b"GIF89a" + struct.pack("<HH", 10, 10) + b"\x80\x00\x00" + b"\x00" * 6
    frame = b"," + struct.pack("<HHHH", left, 0, width, height) + b"\x00\x02\x02\x44\x01\x00"
    return screen + frame * count + b";"


async def add(actor: Actor, world: World, name: str = "Well done", image: bytes | None = None):
    return await actor.client.post(
        f"/workspaces/{world.acme}/gifs",
        data={"name": name},
        files={"image": ("x.gif", gif() if image is None else image, "image/gif")},
    )


async def library(actor: Actor, world: World) -> dict:
    response = await actor.client.get(f"/workspaces/{world.acme}/gifs")
    assert response.status_code == 200, response.text
    return response.json()


async def test_people_add_pick_and_remove_gifs(world: World) -> None:
    added = await add(world.viewer, world)
    assert added.status_code == 201, added.text
    found = await library(world.editor, world)
    assert [(item["name"], item["can_remove"]) for item in found["items"]] == [("Well done", False)]
    assert found["can_add"] is True
    image = await world.editor.client.get(found["items"][0]["url"].removeprefix("/api/v1"))
    assert (image.content, image.headers["content-type"]) == (gif(), "image/gif")
    assert (await world.outsider.client.get(f"/workspaces/{world.acme}/gifs")).status_code == 404
    url = f"/workspaces/{world.acme}/gifs/{added.json()['id']}"
    refused = await world.editor.client.delete(url)
    assert (refused.status_code, refused.json()["code"]) == (403, "gif.not_yours")
    assert (await world.viewer.client.delete(url)).status_code == 204
    assert (await library(world.viewer, world))["items"] == []
    assert (await world.viewer.client.get(f"{url}/image")).status_code == 404


async def test_only_gifs_of_a_reasonable_size(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    for image, status, code in (
        (png(), 422, "gif.invalid"),
        (b"<svg/>", 422, "gif.invalid"),
        (gif(width=limits.GIF_MAX_PIXELS + 1), 422, "gif.too_many_pixels"),
        (gif() + b"\x00" * limits.GIF_MAX_BYTES, 413, "gif.too_large"),
    ):
        refused = await add(world.owner, world, image=image)
        assert (refused.status_code, refused.json()["code"]) == (status, code)
    monkeypatch.setattr(limits, "GIFS_PER_WORKSPACE", 1)
    assert (await add(world.owner, world)).status_code == 201
    assert (await add(world.owner, world)).json()["code"] == "gif.too_many"


async def test_the_setting_of_the_emoji_says_who_adds_and_guests_see_none(
    api: Api, world: World
) -> None:
    await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"custom_emoji": "admins"}
    )
    assert (await add(world.editor, world)).json()["code"] == "gif.not_allowed"
    assert (await library(world.editor, world))["can_add"] is False
    assert (await add(world.admin, world)).status_code == 201
    channel = await create_channel(world.owner, world.general, "launch", level_rank=0)
    guest = await invite_guest(api, world.owner, world.acme, "visitor@example.com", channel)
    assert (await guest.client.get(f"/workspaces/{world.acme}/gifs")).status_code == 403


async def test_a_file_that_only_begins_as_a_gif_is_refused(world: World) -> None:
    whole = gif()
    empty = frames(0, 1, 1)
    side = limits.GIF_MAX_PIXELS
    many = limits.GIF_MAX_DECODED_PIXELS // (side * side) + 1
    for name, image, code in (
        ("header", whole[:10], "gif.invalid"),
        ("cut", whole[: len(whole) // 2], "gif.invalid"),
        ("no frame", empty, "gif.invalid"),
        ("no picture", frames(1, 10, 10), "gif.invalid"),
        ("not blocks", empty[:-1] + b"<script>", "gif.invalid"),
        ("wide frame", frames(1, side + 1, 1), "gif.too_many_pixels"),
        ("far frame", frames(1, 10, 10, left=side), "gif.too_many_pixels"),
        ("many frames", frames(many, side, side), "gif.too_long"),
    ):
        refused = await add(world.owner, world, image=image)
        assert (name, refused.status_code, refused.json()["code"]) == (name, 422, code)
    assert (await library(world.owner, world))["items"] == []


async def test_the_cap_holds_for_gifs_added_together(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(limits, "GIFS_PER_WORKSPACE", 1)
    emit = gifs._emit

    async def slow(*args) -> None:
        await emit(*args)
        await asyncio.sleep(0.5)

    monkeypatch.setattr(gifs, "_emit", slow)
    answers = await asyncio.gather(*(add(world.owner, world, name) for name in ("One", "Two")))
    assert sorted(answer.status_code for answer in answers) == [201, 409]
    assert len((await library(world.owner, world))["items"]) == 1
