"""Scans and photos of documents: which pages are read, by whom, and what is said when they
are not. A scripted program stands in for Tesseract; the last test uses the real one if any."""

import io
import json
import os
import shutil
import stat
import struct
import sys
import uuid
import zlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader, PdfWriter
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.config import get_settings
from syna.db import SessionLocal
from syna.files import scan, service, tasks
from syna.files.extract import Extraction, ExtractionState, FileType
from syna.files.models import MemoryFile
from syna.files.reader import DocumentReader
from syna.memory import dating
from syna.memory import service as memory
from syna.memory.models import FactOrigin, MemoryItem
from syna.ratelimit import RateLimiter

from .automation_support import (
    default_rule,
    due_now,
    install_model,
    only_defaults,
    runs_of,
    waiting_jobs,
)
from .conftest import World
from .documents import make_pdf
from .search_support import run_jobs
from .test_automations_living import add_block
from .test_files import _extract, extract_all, file_of, storage_dir, upload_one  # noqa: F401
from .test_pages import create as create_page

LINES = ["Rental contract", "The rent is 850 euro", "It ends on 31 May 2026"]

# Says how many times it was started, then does what the test asks for each page.
FAKE = """#!{python}
import pathlib, sys, time
here = pathlib.Path(__file__).parent
if "--list-langs" in sys.argv:
    print("List of available languages (2):\\nita\\neng")
    raise SystemExit
sys.stdin.buffer.read()
count = here / "count"
number = len(count.read_text()) if count.exists() else 0
count.write_text("x" * (number + 1))
said = {said!r}[number]
if said is None:
    time.sleep(60)
rows = ["level\\tpage\\tblock\\tpar\\tline\\tword\\tx\\ty\\tw\\th\\tconf\\ttext"]
for word in said.split():
    rows.append("\\t".join(["5", *"11111", *"0099", "{confidence}", word]))
print("\\n".join(rows))
"""


@pytest.fixture
def engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Install a Tesseract that says these texts, one per page read (None: it hangs)."""

    def install(*said: str | None, confidence: int = 95) -> None:
        home = tmp_path / f"engine-{uuid.uuid4()}"
        home.mkdir()
        program = home / "tesseract"
        program.write_text(
            FAKE.format(python=sys.executable, said=list(said), confidence=confidence)
        )
        program.chmod(program.stat().st_mode | stat.S_IEXEC)
        monkeypatch.setattr(scan, "_found", None)
        monkeypatch.setattr(scan, "shutil", SimpleNamespace(which=lambda name: str(program)))

    return install


@pytest.fixture
def no_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(scan, "_found", None)
    monkeypatch.setattr(scan, "shutil", SimpleNamespace(which=lambda name: None))


def photo(lines: list[str] = LINES, kind: str = "PNG") -> bytes:
    page = Image.new("L", (1240, 900), "white")
    draw = ImageDraw.Draw(page)
    for number, line in enumerate(lines):
        draw.text((90, 90 + number * 120), line, fill=0, font=ImageFont.load_default(size=52))
    out = io.BytesIO()
    page.save(out, kind)
    return out.getvalue()


def join(*documents: bytes) -> bytes:
    writer = PdfWriter()
    for document in documents:
        for page in PdfReader(io.BytesIO(document)).pages:
            writer.add_page(page)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def mixed() -> bytes:
    """A written page, a scanned one and another written one."""
    first, last = make_pdf(["First page, written with care"]), make_pdf(["Last page, also written"])
    return join(first, photo(kind="PDF"), last)


def png(width: int, height: int, data: bytes = b"") -> bytes:
    def chunk(name: bytes, content: bytes) -> bytes:
        end = struct.pack(">I", zlib.crc32(name + content))
        return struct.pack(">I", len(content)) + name + content + end

    head = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", data) + chunk(b"IEND", b"")


async def read_scans(db: AsyncSession) -> None:
    """Run the job of every file whose scans wait, as the worker would."""
    waiting = await db.scalars(
        select(MemoryFile.id).where(MemoryFile.extraction_state == ExtractionState.SCANNING)
    )
    for file_id in list(waiting):
        await db.rollback()
        await tasks.read_scan.func(file_id=str(file_id))


async def run_rules(db: AsyncSession) -> None:
    """The jobs that are due, but for the reading of scans, which is long."""
    await db.execute(
        text("DELETE FROM procrastinate_jobs WHERE task_name = :name"), {"name": service.SCAN_TASK}
    )
    await db.commit()
    await run_jobs()


async def body_of(actor, item_id: str) -> str:
    return (await actor.client.get(f"/memory/items/{item_id}")).json()["body"]


# --- Which pages are scans --------------------------------------------------------------------


def test_only_the_pages_without_text_are_scans() -> None:
    found = _extract(mixed())
    assert (found.state, found.scans) == (ExtractionState.DONE, (1,))
    assert "First page" in found.text
    assert "Last page" in found.text

    whole = _extract(photo(kind="PDF"))
    assert (whole.state, whole.scans) == (ExtractionState.NO_TEXT, (0,))
    image = _extract(photo())
    assert (image.file_type, image.scans) == (FileType.IMAGE, (0,))
    # A page with nothing on it is not worth reading.
    assert _extract(make_pdf(["", ""])).scans == ()


def test_huge_and_broken_images_are_refused_without_opening_them() -> None:
    for sides in ((60_000, 60_000), (12_000, 12_000)):
        huge = _extract(png(*sides))
        assert huge.state is ExtractionState.TOO_LARGE
        assert huge.detail == "The image is too large: the limit is 100 million pixels"
    broken = _extract(b"II*\0" + b"nothing of a TIFF")
    assert broken.state is ExtractionState.FAILED


# --- Reading ----------------------------------------------------------------------------------


async def test_a_mixed_pdf_keeps_its_written_text_and_gains_the_scanned_page_in_order(
    world: World, db: AsyncSession, engine
) -> None:
    engine("The rent is 850 euro")
    created = await upload_one(world.editor, world.general, "contract.pdf", mixed())
    item_id = created["item"]["id"]
    await extract_all(db)

    waiting = await file_of(world.editor, item_id)
    assert waiting["extraction"]["state"] == "scanning"
    assert waiting["extraction"]["finished_at"] is None
    assert "First page" in await body_of(world.editor, item_id)
    retry = await world.editor.client.post(f"/memory/items/{item_id}/file/extraction")
    assert retry.status_code == 409

    await read_scans(db)
    done = (await file_of(world.editor, item_id))["extraction"]
    assert (done["state"], done["scanned_pages"], done["detail"]) == ("done", 1, None)
    body = await body_of(world.editor, item_id)
    assert body.index("First page") < body.index("850 euro") < body.index("Last page")
    # The text follows the level of the file.
    assert (await world.viewer.client.get(f"/memory/items/{item_id}")).status_code in (403, 404)
    # A job that runs twice changes nothing.
    assert await service.run_scan(await db.scalar(select(MemoryFile.id))) is None


async def test_the_scans_wait_their_turn_and_the_rules_wait_for_the_whole_text(
    world: World, db: AsyncSession, engine, monkeypatch
) -> None:
    install_model(monkeypatch)
    await default_rule(world.admin, world.acme, "summarise_long_items")
    await only_defaults(world.acme, "summarise_long_items")
    long = " ".join(["The office moves to Lyon in May, as the board decided."] * 40)
    engine(long)
    await upload_one(world.editor, world.general, "long.pdf", join(make_pdf([long]), mixed()))
    await db.execute(text("DELETE FROM procrastinate_jobs"))
    await db.commit()
    await extract_all(db)
    assert await waiting_jobs() == []
    [job] = (
        await db.execute(
            text("SELECT lock, priority FROM procrastinate_jobs WHERE task_name=:name"),
            {"name": service.SCAN_TASK},
        )
    ).all()
    assert (job.lock, job.priority) == (service.SCAN_TASK, 0)
    await db.rollback()

    await read_scans(db)
    assert len(await waiting_jobs()) == 1


async def test_no_rule_works_on_a_file_before_it_is_read_to_the_end(
    world: World, db: AsyncSession, engine, monkeypatch
) -> None:
    model = install_model(monkeypatch)
    rule = await default_rule(world.admin, world.acme, "summarise_long_items")
    await only_defaults(world.acme, "summarise_long_items")
    url = f"/automation-rules/{rule['id']}"
    created_only = {"type": "memory_item", "events": ["created"]}
    assert (await world.admin.client.patch(url, json={"trigger": created_only})).is_success
    long = " ".join(["The office moves to Lyon in May, as the board decided."] * 40)
    engine("The scanned rent is 850 euro")
    data = join(make_pdf([long]), photo(kind="PDF"))
    created = await upload_one(world.editor, world.general, "long.pdf", data)
    await extract_all(db)
    await due_now("automations.run_rule")
    await run_rules(db)
    # Nor a batch of a rule asked to run by hand.
    assert (await world.admin.client.post(f"{url}/run")).status_code == 202
    await run_rules(db)
    assert model.bodies == []

    await read_scans(db)
    await run_rules(db)
    assert len(model.bodies) == 1
    assert "The scanned rent is 850 euro" in json.dumps(model.bodies[0])
    assert (await world.admin.client.post(f"{url}/run")).status_code == 202
    await run_rules(db)
    runs = await runs_of(uuid.UUID(rule["id"]))
    assert str(created["item"]["id"]) in {str(i) for run in runs for i in run.input_ids or ()}


async def test_a_batch_finds_a_file_that_was_being_read_when_it_last_ran(
    world: World, db: AsyncSession, engine, monkeypatch
) -> None:
    model = install_model(monkeypatch)
    rule = await default_rule(world.admin, world.acme, "summarise_long_items")
    await only_defaults(world.acme, "summarise_long_items")
    url = f"/automation-rules/{rule['id']}"
    daily = {"type": "schedule", "every": "daily", "time": "08:00"}
    assert (await world.admin.client.patch(url, json={"trigger": daily})).is_success
    long = " ".join(["The office moves to Lyon in May, as the board decided."] * 40)
    # The scanned page gives nothing: the text stays the one of the written page.
    engine("")
    data = join(make_pdf([f"Archive 42. {long}"]), photo(kind="PDF"))
    await upload_one(world.editor, world.general, "long.pdf", data)
    await extract_all(db)
    # Something newer moves the place the rule has reached past the file.
    note = {"project_id": world.general, "title": "Note", "body": long}
    assert (await world.editor.client.post("/memory/items", json=note)).status_code == 201
    await world.admin.client.post(f"{url}/run")
    await run_rules(db)
    assert model.bodies
    assert "Archive 42" not in json.dumps(model.bodies)
    await read_scans(db)
    await world.admin.client.post(f"{url}/run")
    await run_rules(db)
    assert "Archive 42" in json.dumps(model.bodies)


async def test_a_batch_finds_a_file_whose_reading_ended_behind_the_place_it_reached(
    world: World, db: AsyncSession, engine, monkeypatch
) -> None:
    model = install_model(monkeypatch)
    rule = await default_rule(world.admin, world.acme, "summarise_long_items")
    await only_defaults(world.acme, "summarise_long_items")
    url = f"/automation-rules/{rule['id']}"
    daily = {"type": "schedule", "every": "daily", "time": "08:00"}
    assert (await world.admin.client.patch(url, json={"trigger": daily})).is_success
    long = " ".join(["The office moves to Lyon in May, as the board decided."] * 40)
    created = await upload_one(
        world.editor, world.general, "long.pdf", make_pdf([f"Archive 42. {long}"])
    )
    mine = MemoryItem.id == uuid.UUID(created["item"]["id"])
    began = await db.scalar(select(MemoryItem.updated_at).where(mine))
    note = {"project_id": world.general, "title": "Note", "body": long}
    assert (await world.editor.client.post("/memory/items", json=note)).status_code == 201

    async def batch() -> int:
        """How many calls it made for the file."""
        before = len(model.bodies)
        await db.execute(text("DELETE FROM procrastinate_jobs"))
        await db.commit()
        await world.admin.client.post(f"{url}/run")
        await run_rules(db)
        return sum("Archive 42" in json.dumps(body) for body in model.bodies[before:])

    assert await batch() == 0
    await extract_all(db)
    # Its transaction began before the batch and ended after it.
    await db.execute(update(MemoryItem).where(mine).values(updated_at=began))
    await db.commit()
    assert await batch() == 1
    await db.execute(update(MemoryItem).where(mine).values(updated_at=began))
    await db.commit()
    assert await batch() == 0


async def test_a_living_block_does_not_use_a_file_read_in_part(
    world: World, db: AsyncSession, engine, monkeypatch
) -> None:
    model = install_model(monkeypatch)
    await only_defaults(world.acme)
    engine("The scanned rent is 850 euro")
    data = join(make_pdf(["Archive 42: the rent of the Lyon office"]), photo(kind="PDF"))
    created = await upload_one(world.editor, world.general, "rent.pdf", data)
    await extract_all(db)
    page = await create_page(world.owner, world.general, "Rents", level_rank=20)
    await add_block(world.owner, page, "rent of the Lyon office")
    await run_rules(db)
    assert "Archive 42" not in json.dumps(model.bodies)
    file_id = await db.scalar(select(MemoryFile.id))
    await db.rollback()

    async def refreshed() -> str:
        before = len(model.bodies)
        [rule] = [
            entry
            for entry in (
                await world.owner.client.get(f"/workspaces/{world.acme}/automation-rules")
            ).json()
            if entry["action"]["type"] == "living_block"
        ]
        await world.owner.client.post(f"/automation-rules/{rule['id']}/run")
        await run_rules(db)
        return json.dumps(model.bodies[before:])

    await db.execute(update(MemoryFile).values(extraction_state=ExtractionState.SCANNING))
    await db.commit()
    await service.run_scan(file_id)
    assert "850 euro" in await refreshed()
    # Read again, it keeps its whole text meanwhile.
    item_id = created["item"]["id"]
    asked = await world.editor.client.post(f"/memory/items/{item_id}/file/extraction")
    assert asked.is_success
    assert "850 euro" in await refreshed()


async def test_a_photo_is_read_and_a_picture_says_it_holds_no_text(
    world: World, db: AsyncSession, engine
) -> None:
    engine("Receipt 8,50 euro")
    receipt = await upload_one(world.editor, world.general, "receipt.png", photo())
    await extract_all(db)
    await read_scans(db)
    assert await body_of(world.editor, receipt["item"]["id"]) == "Receipt 8,50 euro"

    # Shapes taken for letters: a low confidence is not text.
    engine("Il ~ aa", confidence=20)
    picture = await upload_one(world.editor, world.general, "logo.png", photo())
    await extract_all(db)
    await read_scans(db)
    found = (await file_of(world.editor, picture["item"]["id"]))["extraction"]
    assert (found["state"], found["scanned_pages"]) == ("no_text", 0)


async def test_a_page_that_takes_too_long_is_left_out_and_said(
    world: World, db: AsyncSession, engine, monkeypatch
) -> None:
    monkeypatch.setattr(get_settings(), "scan_page_seconds", 2)
    engine(None, "Second page")
    pages = join(photo(kind="PDF"), photo(kind="PDF"))
    created = await upload_one(world.editor, world.general, "two.pdf", pages)
    item_id = created["item"]["id"]
    await extract_all(db)
    await read_scans(db)
    found = (await file_of(world.editor, item_id))["extraction"]
    assert (found["state"], found["scanned_pages"]) == ("done", 1)
    assert found["detail"] == "1 of 2 scanned pages could not be read"
    assert await body_of(world.editor, item_id) == "Second page"

    # It can be tried again; the text stays meanwhile.
    engine("First page", "Second page")
    retry = await world.editor.client.post(f"/memory/items/{item_id}/file/extraction")
    assert retry.status_code == 200, retry.text
    await extract_all(db)
    assert await body_of(world.editor, item_id) == "Second page"
    await read_scans(db)
    assert await body_of(world.editor, item_id) == "First page\n\nSecond page"


async def test_a_failed_retry_loses_nothing_read_before(
    world: World, db: AsyncSession, engine, monkeypatch
) -> None:
    monkeypatch.setattr(get_settings(), "scan_page_seconds", 2)
    pages = join(photo(kind="PDF"), photo(kind="PDF"))
    created = await upload_one(world.editor, world.general, "two.pdf", pages)
    item_id = created["item"]["id"]

    async def again() -> dict:
        await extract_all(db)
        await read_scans(db)
        return (await file_of(world.editor, item_id))["extraction"]

    async def retry(*said: str | None) -> dict:
        service.file_retries.clear()
        engine(*said)
        asked = await world.editor.client.post(f"/memory/items/{item_id}/file/extraction")
        assert asked.status_code == 200, asked.text
        return await again()

    engine(None, "Second page")
    await again()
    # Nothing this time: what was read stays, and so does the page still missing.
    found = await retry(None)
    assert await body_of(world.editor, item_id) == "Second page"
    assert (found["state"], found["scanned_pages"]) == ("done", 1)
    assert found["detail"] == "1 of 2 scanned pages could not be read"
    # Only the missing page is read again.
    found = await retry("First page")
    assert await body_of(world.editor, item_id) == "First page\n\nSecond page"
    assert (found["detail"], found["scanned_pages"]) == (None, 2)

    # A whole text is not given up for part of one, nor for none.
    found = await retry(None, "Second page")
    assert await body_of(world.editor, item_id) == "First page\n\nSecond page"
    assert found["scanned_pages"] == 2
    # Nor a page for one that now seems empty, while a page read better is taken.
    found = await retry("The first page", "")
    assert await body_of(world.editor, item_id) == "The first page\n\nSecond page"
    assert (found["detail"], found["scanned_pages"]) == (None, 2)
    found = await retry("First page", None)
    assert await body_of(world.editor, item_id) == "First page\n\nSecond page"
    assert found["detail"] == (
        "1 of 2 scanned pages could not be read. The text read before was kept"
    )
    service.file_retries.clear()
    monkeypatch.setattr(scan, "_found", None)
    monkeypatch.setattr(scan, "shutil", SimpleNamespace(which=lambda name: None))
    asked = await world.editor.client.post(f"/memory/items/{item_id}/file/extraction")
    assert asked.is_success
    found = await again()
    assert await body_of(world.editor, item_id) == "First page\n\nSecond page"
    assert "not installed" in found["detail"]

    async def unreadable(*args, **kwargs) -> Extraction:
        return Extraction(ExtractionState.FAILED, FileType.PDF, detail="The file took too long")

    monkeypatch.setattr(service, "extract_isolated", unreadable)
    asked = await world.editor.client.post(f"/memory/items/{item_id}/file/extraction")
    assert asked.is_success
    found = await again()
    assert await body_of(world.editor, item_id) == "First page\n\nSecond page"
    assert (found["state"], found["scanned_pages"]) == ("failed", 2)
    assert found["detail"] == "The file took too long. The text read before was kept"


async def test_a_file_that_fails_at_night_is_tried_again_a_few_nights(
    world: World, db: AsyncSession, no_engine, engine, monkeypatch
) -> None:
    created = await upload_one(world.editor, world.general, "photo.png", photo())
    await extract_all(db)
    engine("The rent is 850 euro")
    file_id = await db.scalar(select(MemoryFile.id))
    await db.rollback()
    tonight = datetime.now(UTC) + timedelta(hours=5)
    real = service.extract_isolated

    async def fails(*args, **kwargs) -> Extraction:
        return Extraction(ExtractionState.FAILED, FileType.IMAGE, detail="The file took too long")

    async def night() -> int:
        queued = await service.queue_rereads(db, until=tonight)
        await db.commit()
        await db.execute(text("DELETE FROM procrastinate_jobs"))
        await db.commit()
        if queued:
            await service.run_scan(file_id, until=tonight)
        return queued

    monkeypatch.setattr(service, "extract_isolated", fails)
    assert await night() == 1
    monkeypatch.setattr(service, "extract_isolated", real)
    assert await night() == 1
    assert "850 euro" in await body_of(world.editor, created["item"]["id"])

    # One that always fails does not take the place of the others forever.
    await db.execute(update(MemoryFile).values(scanned_pages=None, scan_attempts=0))
    await db.commit()
    monkeypatch.setattr(service, "extract_isolated", fails)
    assert [await night() for _ in range(4)] == [1, 1, 1, 0]
    assert "850 euro" in await body_of(world.editor, created["item"]["id"])


async def test_a_file_over_the_limit_for_a_while_is_read_once_it_is_not(
    world: World, db: AsyncSession, no_engine, engine, monkeypatch
) -> None:
    created = await upload_one(world.editor, world.general, "photo.png", photo())
    await extract_all(db)
    engine("The rent is 850 euro")
    file_id = await db.scalar(select(MemoryFile.id))
    await db.rollback()
    tonight = datetime.now(UTC) + timedelta(hours=5)
    limit = get_settings().extract_max_mb
    monkeypatch.setattr(get_settings(), "extract_max_mb", 0)
    # Lowered while it waited its turn, then for some nights.
    await service.run_scan(file_id, until=tonight)
    assert [await service.queue_rereads(db, until=tonight) for _ in range(4)] == [0] * 4
    monkeypatch.setattr(get_settings(), "extract_max_mb", limit)
    assert await service.queue_rereads(db, until=tonight) == 1
    await db.commit()
    await service.run_scan(file_id, until=tonight)
    assert "850 euro" in await body_of(world.editor, created["item"]["id"])


async def test_a_reader_that_ended_by_itself_loses_nothing(
    world: World, db: AsyncSession, engine, monkeypatch
) -> None:
    """macOS refuses the signal to a group whose only process has just ended."""

    def refused(*_) -> None:
        kill(*_)
        raise PermissionError

    kill = os.killpg
    monkeypatch.setattr(os, "killpg", refused)
    engine("First page")
    created = await upload_one(world.editor, world.general, "one.png", photo())
    await extract_all(db)
    await read_scans(db)
    assert await body_of(world.editor, created["item"]["id"]) == "First page"


async def test_a_file_with_more_scans_than_the_limit_says_so(
    world: World, db: AsyncSession, engine, monkeypatch
) -> None:
    monkeypatch.setattr(get_settings(), "scan_max_pages", 1)
    engine("First page")
    pages = join(photo(kind="PDF"), photo(kind="PDF"))
    created = await upload_one(world.editor, world.general, "two.pdf", pages)
    await extract_all(db)
    await read_scans(db)
    found = (await file_of(world.editor, created["item"]["id"]))["extraction"]
    assert found["detail"] == "The file has 2 scanned pages: only the first 1 were read"


async def test_a_reader_that_dies_gives_up_the_page_and_the_time_of_a_file_is_bounded(
    engine, monkeypatch
) -> None:
    engine(None, None)
    pages = join(photo(kind="PDF"), photo(kind="PDF"))
    limits = {"file_type": FileType.PDF, "page_seconds": 60, "memory_bytes": 2**30}
    started = datetime.now(UTC)
    found = await scan.read_scan(pages, [0, 1], total_seconds=3, **limits)
    assert (found.texts, sorted(found.unread)) == ({}, [0, 1])
    assert datetime.now(UTC) - started < timedelta(seconds=15)

    # Not a PDF at all: the child fails at once, and so does the reading.
    found = await scan.read_scan(b"%PDF-1.7 no", [0, 1], total_seconds=30, **limits)
    assert (found.texts, sorted(found.unread)) == ({}, [0, 1])


# --- Without Tesseract, and later -------------------------------------------------------------


async def test_without_tesseract_files_say_so_and_are_read_once_it_is_there(
    world: World, db: AsyncSession, no_engine, engine
) -> None:
    whole = await upload_one(world.editor, world.general, "photo.png", photo())
    part = await upload_one(world.editor, world.general, "mixed.pdf", mixed())
    await extract_all(db)
    found = (await file_of(world.editor, whole["item"]["id"]))["extraction"]
    assert (found["state"], found["scanned_pages"]) == ("no_text", None)
    assert found["detail"].startswith("Scans and photos are not read here: Tesseract")
    found = (await file_of(world.editor, part["item"]["id"]))["extraction"]
    assert found["state"] == "done"
    assert found["detail"].startswith("1 scanned pages were not read")
    tonight = datetime.now(UTC) + timedelta(hours=5)
    assert await service.queue_rereads(db, until=tonight) == 0
    await db.rollback()

    engine("The rent is 850 euro", "The rent is 850 euro")
    assert await service.queue_rereads(db, until=tonight) == 2
    await db.commit()
    jobs = (
        await db.execute(
            text("SELECT args, priority FROM procrastinate_jobs WHERE task_name=:name"),
            {"name": service.SCAN_TASK},
        )
    ).all()
    await db.rollback()
    assert {job.priority for job in jobs} == {-10}
    for job in jobs:
        # Once the night is over the rest waits for the next one.
        late = {**job.args, "until": (datetime.now(UTC) - timedelta(minutes=1)).isoformat()}
        await tasks.read_scan.func(**late)
        assert "850" not in await body_of(world.editor, whole["item"]["id"])
        break
    for job in jobs:
        await tasks.read_scan.func(**job.args)
    for created in (whole, part):
        assert "850 euro" in await body_of(world.editor, created["item"]["id"])
        found = (await file_of(world.editor, created["item"]["id"]))["extraction"]
        assert (found["state"], found["detail"], found["scanned_pages"]) == ("done", None, 1)
    assert await service.queue_rereads(db, until=tonight) == 0


async def test_workspaces_and_people_take_turns(db: AsyncSession, world: World, engine) -> None:
    engine("Text")

    async def add(actor, project: str, name: str) -> uuid.UUID:
        stored = await upload_one(actor, project, name, photo())
        file = await db.scalar(
            select(MemoryFile).where(MemoryFile.item_id == uuid.UUID(stored["item"]["id"]))
        )
        await service.run_extraction(db, file.id)
        await db.commit()
        return file.id

    many = [await add(world.editor, world.general, f"{n}.png") for n in range(3)]
    colleague = await add(world.owner, world.general, "a.png")
    elsewhere = await add(world.outsider, world.other_general, "b.png")
    turns = []
    for _ in range(5):
        turn = await service.next_scan(db)
        turns.append(turn)
        file = await db.get(MemoryFile, turn, populate_existing=True)
        file.extraction_state = ExtractionState.DONE
        await db.commit()
    assert turns == [many[0], elsewhere, colleague, many[1], many[2]]
    assert await service.next_scan(db) is None


async def test_reading_again_has_a_limit(db: AsyncSession, world: World, monkeypatch) -> None:
    monkeypatch.setattr(service, "file_retries", RateLimiter(2, 3600))
    monkeypatch.setattr(service, "person_retries", RateLimiter(3, 3600))
    items = [
        (await upload_one(world.editor, world.general, f"{n}.png", photo()))["item"]["id"]
        for n in range(2)
    ]
    codes = []
    for item_id in (items[0], items[0], items[0], items[1], items[1]):
        await db.execute(update(MemoryFile).values(extraction_state="done"))
        await db.commit()
        response = await world.editor.client.post(f"/memory/items/{item_id}/file/extraction")
        codes.append(response.status_code)
    assert codes == [200, 200, 429, 200, 429]
    assert response.json()["code"] == "memory_file.retry_limited"
    assert int(response.headers["Retry-After"]) > 0


async def test_a_scan_forgotten_by_the_queue_is_queued_again_and_one_asked_again_is_dropped(
    world: World, db: AsyncSession, engine, monkeypatch
) -> None:
    engine("Text")
    await upload_one(world.editor, world.general, "photo.png", photo())
    await extract_all(db)
    await db.execute(text("DELETE FROM procrastinate_jobs"))
    await db.execute(
        update(MemoryFile).values(extraction_requested_at=datetime.now(UTC) - timedelta(hours=9))
    )
    await db.commit()
    await tasks.sweep_extractions.func()
    names = (await db.execute(text("SELECT task_name FROM procrastinate_jobs"))).scalars().all()
    assert names == [service.SCAN_TASK]
    file_id = await db.scalar(select(MemoryFile.id))
    await db.rollback()

    real = scan.read_scan

    async def asked_meanwhile(*args, **kwargs):
        async with SessionLocal() as other:
            await other.execute(
                update(MemoryFile).values(extraction_requested_at=datetime.now(UTC))
            )
            await other.commit()
        return await real(*args, **kwargs)

    monkeypatch.setattr(scan, "read_scan", asked_meanwhile)
    assert await service.run_scan(file_id) is None


async def test_an_unexpected_error_is_said_on_the_file_which_keeps_its_written_text(
    world: World, db: AsyncSession, engine, monkeypatch
) -> None:
    engine("Text")
    created = await upload_one(world.editor, world.general, "mixed.pdf", mixed())
    await extract_all(db)

    async def breaks(*args, **kwargs):
        raise OSError("no space left")

    monkeypatch.setattr(scan, "read_scan", breaks)
    await read_scans(db)
    found = (await file_of(world.editor, created["item"]["id"]))["extraction"]
    assert found["state"] == "failed"
    assert "First page" in await body_of(world.editor, created["item"]["id"])


async def test_a_file_in_the_trash_keeps_its_scan_hidden(
    world: World, db: AsyncSession, engine
) -> None:
    engine("The rent is 850 euro")
    created = await upload_one(world.editor, world.general, "photo.png", photo())
    item_id = created["item"]["id"]
    await extract_all(db)
    assert (await world.editor.client.delete(f"/memory/items/{item_id}")).status_code == 204
    await read_scans(db)
    assert (await world.editor.client.get(f"/memory/items/{item_id}/file")).status_code == 404
    found = await world.editor.client.get("/search", params={"q": "850 euro rent"})
    assert item_id not in found.text
    assert (await world.editor.client.post(f"/memory/items/{item_id}/restore")).is_success
    assert "850 euro" in await body_of(world.editor, item_id)


# --- What is made of it -----------------------------------------------------------------------


async def test_a_fact_from_a_scan_waits_for_a_person_where_the_others_do_not(
    world: World, db: AsyncSession, engine
) -> None:
    engine("The rent is 850 euro")
    scanned = await upload_one(world.editor, world.general, "photo.png", photo())
    written = await upload_one(world.editor, world.general, "notes.txt", b"The rent is 900 euro")
    await extract_all(db)
    await read_scans(db)
    facts = {}
    for name, source in (("scan", scanned), ("text", written)):
        fact = await memory.create_fact(
            db,
            None,
            body=f"Rent from a {name}",
            evidence_ids=[uuid.UUID(source["item"]["id"])],
            origin=FactOrigin.AUTO,
            source_type="automation",
        )
        facts[name] = fact.id
    await db.commit()
    states = dict(
        (await db.execute(select(MemoryItem.id, MemoryItem.review_status))).tuples().all()
    )
    assert (states[facts["scan"]], states[facts["text"]]) == ("pending", "approved")

    known = await dating.dates(db, facts.values())
    assert "read from a scan" in known[facts["scan"]].text()
    assert "scan" not in known[facts["text"]].text()
    await db.rollback()

    queue = await world.admin.client.get("/memory/review", params={"workspace_id": world.acme})
    [entry] = queue.json()["items"]
    assert entry["item"]["id"] == str(facts["scan"])
    assert entry["evidence"][0]["from_scan"] is True
    hits = (await world.editor.client.get("/search", params={"q": "850 euro"})).json()["hits"]
    assert {hit["item_id"]: hit["from_scan"] for hit in hits}[scanned["item"]["id"]] is True


async def test_a_connection_says_that_it_does_not_read_scans() -> None:
    whole = await DocumentReader().read(photo(kind="PDF"), "scan.pdf")
    assert whole.state == "no_text"
    assert "upload the file to Syna" in whole.detail
    part = await DocumentReader().read(mixed(), "mixed.pdf")
    assert part.state == "done"
    assert part.detail.startswith("1 of its pages are scans")


# --- The real program -------------------------------------------------------------------------


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="Tesseract is not installed")
@pytest.mark.parametrize("turn", [0, 4, 90])
async def test_the_real_program_reads_a_page_however_it_lies(turn: int) -> None:
    page = Image.open(io.BytesIO(photo([*LINES, "Signed in Turin by both parties"])))
    out = io.BytesIO()
    page.rotate(turn, expand=True, fillcolor=255, resample=Image.Resampling.BICUBIC).save(
        out, "PNG"
    )
    found = await scan.read_scan(
        out.getvalue(),
        [0],
        file_type=FileType.IMAGE,
        page_seconds=60,
        total_seconds=60,
        memory_bytes=2**30,
    )
    assert json.dumps(found.texts).count("850 euro") == 1
