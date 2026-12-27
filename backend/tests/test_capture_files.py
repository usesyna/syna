"""Captures with files, and captures sent twice because an answer was lost."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.capture import service
from syna.capture.models import Capture, CaptureFile, CaptureReceipt
from syna.config import get_settings

from .conftest import Api, World
from .messaging import create_channel
from .test_capture import capture, inbox
from .test_guests import invite_guest

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32
VOICE = b"\0\0\0\x1cftypM4A " + bytes(range(256))


@pytest.fixture(autouse=True)
def storage_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    service.hourly_limiter.clear()
    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path / "blobs")
    return tmp_path / "blobs"


def blobs(root: Path) -> list[Path]:
    return [path for path in root.rglob("*") if path.is_file()]


async def send(
    client: httpx.AsyncClient, *files: tuple[str, bytes, str], expect: int = 201, **fields: str
) -> dict:
    response = await client.post(
        "/capture/files", data=fields, files=[("files", file) for file in files]
    )
    assert response.status_code == expect, response.text
    return response.json()


async def test_a_photo_and_a_recording_reach_only_the_inbox_of_their_person(
    api: Api, world: World
) -> None:
    taken = await send(
        world.editor.client,
        ("../van.png", PNG, "text/html"),
        ("voice.m4a", VOICE, "audio/mp4"),
        note="At the depot",
    )
    assert [
        (file["name"], file["content_type"], file["size_bytes"]) for file in taken["files"]
    ] == [
        ("van.png", "image/png", len(PNG)),
        ("voice.m4a", "audio/mp4", len(VOICE)),
    ]
    assert [item["id"] for item in await inbox(world.editor.client)] == [taken["id"]]

    path = f"/capture/{taken['id']}/files/{taken['files'][0]['id']}"
    assert (await world.editor.client.get(path)).content == PNG
    for other in (world.owner, world.admin):
        assert (await other.client.get(path)).status_code == 404
        assert await inbox(other.client) == []


async def test_a_file_is_enough_and_names_what_is_filed(world: World, storage_dir: Path) -> None:
    taken = await send(world.editor.client, ("van.png", PNG, "image/png"))
    filed = await world.editor.client.post(
        f"/capture/{taken['id']}/file", json={"project_id": world.general}
    )
    assert filed.status_code == 200, filed.text
    item = await world.editor.client.get(f"/memory/items/{filed.json()['item_id']}")
    assert item.json()["title"] == "van.png"


async def test_files_follow_the_limits_of_any_upload(
    api: Api, world: World, storage_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "upload_max_mb", 1)
    editor = world.editor.client
    large = ("large.bin", b"\0" * (2**20 + 1), "application/octet-stream")
    refused = await send(editor, ("van.png", PNG, "image/png"), large, expect=413)
    assert refused["code"] == "attachment.too_large"
    many = [(f"{number}.png", PNG, "image/png") for number in range(11)]
    assert (await send(editor, *many, expect=422))["code"] == "capture.too_many_files"
    # A page is never served with the type of one, whatever its sender calls it.
    said = await send(editor, ("a.bin", b"\0\1\2\xff", "image/png"))
    assert said["files"][0]["content_type"] == "application/octet-stream"
    assert len(await inbox(editor)) == 1
    assert len(blobs(storage_dir)) == 1

    channel = await create_channel(world.owner, world.general)
    guest = await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", channel)
    await send(guest.client, ("van.png", PNG, "image/png"), expect=403)
    await send(api.client(), ("van.png", PNG, "image/png"), expect=401)


async def test_deleting_a_capture_deletes_its_files(
    world: World, db: AsyncSession, storage_dir: Path
) -> None:
    taken = await send(world.editor.client, ("van.png", PNG, "image/png"))
    keys = list(await db.scalars(select(CaptureFile.storage_key)))
    assert (await world.editor.client.delete(f"/capture/{taken['id']}")).status_code == 204
    await service.purge_files(keys)
    assert blobs(storage_dir) == []


async def test_an_attempt_sent_again_makes_one_capture(
    world: World, db: AsyncSession, storage_dir: Path
) -> None:
    editor, attempt = world.editor.client, str(uuid.uuid4())
    first = await send(editor, ("van.png", PNG, "image/png"), attempt_id=attempt)
    again = await send(editor, ("van.png", PNG, "image/png"), attempt_id=attempt)
    assert again == first
    assert len(blobs(storage_dir)) == 1

    # The same identifier of somebody else is another attempt.
    other = await capture(world.viewer.client, note="Mine", attempt_id=attempt)
    assert other["id"] != first["id"]
    assert len(await inbox(editor)) == 1

    # Once filed or deleted, it does not come back.
    await editor.delete(f"/capture/{first['id']}")
    gone = await capture(editor, 409, note="Again", attempt_id=attempt)
    assert gone["code"] == "capture.already_taken"
    assert await inbox(editor) == []

    await db.execute(
        update(CaptureReceipt).values(
            created_at=datetime.now(UTC) - service.RECEIPT_TTL - timedelta(days=1)
        )
    )
    await db.commit()
    await capture(editor, note="A month later", attempt_id=attempt)


async def test_an_attempt_sent_twice_at_once_makes_one_capture(
    world: World, db: AsyncSession
) -> None:
    attempt = str(uuid.uuid4())
    answers = await asyncio.gather(
        *(capture(world.editor.client, note="Once", attempt_id=attempt) for _ in range(5))
    )
    assert len({answer["id"] for answer in answers}) == 1
    assert len(list(await db.scalars(select(Capture.id)))) == 1


async def test_a_refused_attempt_may_be_sent_again(world: World) -> None:
    attempt = str(uuid.uuid4())
    await capture(world.editor.client, 422, attempt_id=attempt)
    await capture(world.editor.client, note="Now with a note", attempt_id=attempt)
