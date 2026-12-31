"""The processes that work for an import, and the folder they read in."""

import asyncio
import multiprocessing
import uuid

import pytest

from syna.atlassian_import import run, service
from syna.config import get_settings
from syna.db import SessionLocal

from .atlassian_api import act, analyzed, at_work, bring_in, choose, pages_of, read, upload
from .atlassian_support import FakeConfluence
from .conftest import Actor
from .search_support import run_jobs


@pytest.fixture(autouse=True)
def _at_work(monkeypatch, tmp_path):
    with at_work(monkeypatch, tmp_path, processes=2):
        yield


def small() -> bytes:
    wiki = FakeConfluence()
    wiki.user("anna", email="owner@example.com")
    space = wiki.space("DEV", view=["user:anna"])
    for number in range(5):
        wiki.page(space, f"Page {number}", f"<p>text {number}</p>", by="anna")
    return wiki.zip()


async def titles(actor: Actor, workspace_id: str) -> set[str]:
    return {page["title"] for page in (await pages_of(actor, workspace_id)).values()}


@pytest.fixture
def removed_alone(monkeypatch) -> list[int]:
    """How many processes were there each time the folder of an import was removed."""
    there: list[int] = []
    rmtree = service.shutil.rmtree

    def watched(path, *args, **kwargs) -> None:
        if path.parent == get_settings().atlassian_import_work_dir:
            there.append(len(multiprocessing.active_children()))
        rmtree(path, *args, **kwargs)

    monkeypatch.setattr(service.shutil, "rmtree", watched)
    return there


async def test_the_folder_goes_after_the_last_process(world, removed_alone):
    """One that is still starting when all is written would look for its files."""
    found = await bring_in(world.owner, world.acme, small())
    assert {f"Page {number}" for number in range(5)} <= await titles(world.owner, world.acme)
    assert removed_alone == [0]
    assert not service.work_folder(uuid.UUID(found["id"])).exists()


async def test_and_so_when_it_is_taken_out_half_way(world, removed_alone, monkeypatch):
    found = await analyzed(world.owner, world.acme, small())
    await choose(world.owner, found, parity=False)
    await act(world.owner, found, "confirm")
    others, asked = run.Run._others, []

    async def working(self):
        pool = await others(self)
        if not asked:
            asked.append(await act(world.owner, found, "remove"))
        return pool

    monkeypatch.setattr(run.Run, "_others", working)
    await run.run(uuid.UUID(found["id"]))
    assert asked
    assert multiprocessing.active_children() == []
    await run_jobs()
    assert (await read(world.owner, found))["state"] == "removed"
    assert set(removed_alone) == {0}
    assert not service.work_folder(uuid.UUID(found["id"])).exists()
    assert not {title for title in await titles(world.owner, world.acme) if "Page" in title}


async def test_little_to_do_needs_no_other_process(world, monkeypatch):
    """They take longer to start than a small backup to come in."""
    monkeypatch.setattr(run, "ALONE_SECONDS", 1000)

    def started(*_, **__):
        raise AssertionError("another process")

    monkeypatch.setattr(run, "ProcessPoolExecutor", started)
    found = await bring_in(world.owner, world.acme, small())
    assert found["state"] == "done"


async def test_who_reads_a_backup_nobody_wants_removes_its_folder(world, monkeypatch):
    """Whoever cancels it leaves the files to who is reading them."""
    found = await upload(world.owner, world.acme, small())
    folder = service.work_folder(uuid.UUID(found["id"]))
    loop, survey, seen = asyncio.get_running_loop(), service.survey, []

    def cancelled(*args):
        asyncio.run_coroutine_threadsafe(act(world.owner, found, "cancel"), loop).result()
        seen.append(folder.exists())
        return survey(*args)

    monkeypatch.setattr(service, "survey", cancelled)
    await run_jobs()
    assert (await read(world.owner, found))["state"] == "cancelled"
    assert seen == [True]
    assert not folder.exists()


async def test_a_folder_nobody_needs_is_swept(world):
    """Of an import that ended while its worker was killed, or that went with its workspace."""
    found = await analyzed(world.owner, world.acme, small())
    there = service.work_folder(uuid.UUID(found["id"]))
    gone = service.work_folder(uuid.uuid4())
    other = get_settings().atlassian_import_work_dir / "notes"
    for folder in (there, gone, other):
        folder.mkdir(parents=True, exist_ok=True)
    async with SessionLocal() as session:
        await service.sweep(session)
        await session.commit()
    assert (there.exists(), gone.exists(), other.exists()) == (True, False, True)
