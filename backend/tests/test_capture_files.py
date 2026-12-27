"""Captures with files, and captures sent twice because an answer was lost."""

import asyncio
import os
import re
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import limits
from syna.capture import service
from syna.capture.models import Capture, CaptureFile, CaptureReceipt
from syna.config import get_settings
from syna.db import SessionLocal
from syna.main import BODY_LIMITS
from syna.storage.service import write_blob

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
    gone = await send(editor, ("van.png", PNG, "image/png"), attempt_id=attempt, expect=409)
    assert gone["code"] == "capture.already_taken"
    assert await inbox(editor) == []

    await db.execute(
        update(CaptureReceipt).values(
            created_at=datetime.now(UTC) - service.RECEIPT_TTL - timedelta(days=1)
        )
    )
    await db.commit()
    await capture(editor, note="Two months later", attempt_id=attempt)


async def test_an_attempt_sent_twice_at_once_makes_one_capture(
    world: World, db: AsyncSession
) -> None:
    attempt = str(uuid.uuid4())
    answers = await asyncio.gather(
        *(capture(world.editor.client, note="Once", attempt_id=attempt) for _ in range(5))
    )
    assert len({answer["id"] for answer in answers}) == 1
    assert len(list(await db.scalars(select(Capture.id)))) == 1


async def test_an_attempt_is_not_used_for_something_else(world: World, db: AsyncSession) -> None:
    editor, attempt = world.editor.client, str(uuid.uuid4())
    photo = ("van.png", PNG, "image/png")
    first = await send(editor, photo, note="At the depot", attempt_id=attempt)
    # Edited since, it still answers to what made it.
    await editor.patch(f"/capture/{first['id']}", json={"note": "At home"})
    again = await send(editor, photo, note="At the depot", attempt_id=attempt)
    assert (again["id"], again["note"]) == (first["id"], "At home")
    for files, note in (
        ([photo], "At home"),
        ([("van.png", PNG[:-1] + b"\1", "image/png")], "At the depot"),
        ([photo, photo], "At the depot"),
    ):
        refused = await send(editor, *files, note=note, attempt_id=attempt, expect=409)
        assert refused["code"] == "capture.attempt_reused"
    assert len(await inbox(editor)) == 1


async def test_a_capture_token_reads_nothing_back(api: Api, world: World) -> None:
    created = (await world.editor.client.post("/capture/tokens", json={"name": "Phone"})).json()
    phone = api.client(headers={"Authorization": f"Bearer {created['token']}"})
    for _ in range(2):
        answer = await send(
            phone,
            ("van.png", PNG, "image/png"),
            note="At the depot",
            attempt_id="7d3f3c1e-5a55-4a0e-9b6c-0d2f3f1a9b11",
        )
        assert list(answer) == ["id"]
    assert list(await capture(phone, note="Only this")) == ["id"]


async def test_the_files_of_a_capture_have_a_limit_together(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "upload_max_mb", 1)
    monkeypatch.setattr(limits, "CAPTURE_TOTAL_MB", 2)
    half = b"\0" * (700 * 1024)
    three = [(f"{number}.bin", half, "application/octet-stream") for number in range(3)]
    await send(world.editor.client, *three[:2])
    refused = await send(world.editor.client, *three, expect=413)
    assert refused["code"] in ("capture.too_large", "request.too_large")


def test_the_proxy_lets_through_what_the_api_takes() -> None:
    proxy = (Path(__file__).parents[2] / "docker/Caddyfile").read_text()
    path = "/api/v1/capture/files"
    assert re.search(r"@capture path (\S+)", proxy)[1] == path
    assert f"not path {path}\n" in proxy
    ceilings = {
        name: int(size) * 2**20
        for name, size in re.findall(r"request_body @(\w+) \{\s+max_size (\d+)MiB", proxy)
    }
    [limit, *_] = [limit() for route, limit in BODY_LIMITS if re.fullmatch(route, path)]
    assert service.total_limit_mb() * 2**20 < limit <= ceilings["capture"]
    settings = get_settings()
    assert settings.import_max_mb * 2**20 < ceilings["bulk"]
    assert settings.upload_max_mb * 2**20 < ceilings["other"]


async def test_a_file_written_while_its_sender_goes_away_is_not_left(
    db: AsyncSession, storage_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    loop, replace = asyncio.get_running_loop(), os.replace

    def replace_and_leave(source: Path, target: Path) -> None:
        replace(source, target)
        loop.call_soon_threadsafe(writing.cancel)
        time.sleep(0.05)

    async def write() -> None:
        async with SessionLocal() as session:
            await write_blob(session, "captures/one", PNG)
            await session.execute(select(1))
            await session.commit()

    monkeypatch.setattr("syna.storage.backend.os.replace", replace_and_leave)
    writing = asyncio.create_task(write())
    with pytest.raises(asyncio.CancelledError):
        await writing
    assert blobs(storage_dir) == []


async def test_a_refused_attempt_may_be_sent_again(world: World) -> None:
    attempt = str(uuid.uuid4())
    await capture(world.editor.client, 422, attempt_id=attempt)
    await capture(world.editor.client, note="Now with a note", attempt_id=attempt)
