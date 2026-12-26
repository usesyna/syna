"""What an agent writes never takes the place of what a person wrote, and undo never guesses."""

import uuid
from collections.abc import Awaitable, Callable

import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from syna.agents import writing
from syna.db import SessionLocal
from syna.pages import service as pages
from syna.pages.models import Page
from syna.pages.realtime import rooms

from .agents_support import after, call, create_agent, run_now
from .conftest import World
from .database_support import add_property, create_database, create_row, get_row, update_row
from .test_ask_agent import ScriptedAgent, agent  # noqa: F401
from .test_pages import write as write_page
from .test_workspace_agents import NEST, _has, falcon, model, notes  # noqa: F401

type Hook = Callable[[], Awaitable[None]]


@pytest.fixture
def before_write(monkeypatch: pytest.MonkeyPatch) -> Callable[[Hook], None]:
    """Have a person do something after the model read and before the write starts."""

    def install(hook: Hook) -> None:
        original = writing.write

        async def write(*args, **kwargs):
            await hook()
            return await original(*args, **kwargs)

        monkeypatch.setattr(writing, "write", write)

    return install


async def page_now(page_id: str) -> Page:
    async with SessionLocal() as session:
        return await session.get_one(Page, uuid.UUID(page_id))


async def text_now(page_id: str) -> str:
    async with SessionLocal() as session:
        found = await session.scalar(select(Page.content_text).where(Page.id == uuid.UUID(page_id)))
    return found or ""


# --- Stale writes -----------------------------------------------------------------------------


async def test_a_page_someone_wrote_meanwhile_is_not_replaced(
    world: World,
    model: ScriptedAgent,  # noqa: F811
    falcon: dict,  # noqa: F811
    before_write: Callable[[Hook], None],
) -> None:
    created = await create_agent(world.owner, world)

    async def person() -> None:
        if "south" not in await text_now(falcon["id"]):
            await write_page(world.editor, falcon, "The falcon moved to the south tower.")

    before_write(person)
    model.script = [
        call("get_page", id=falcon["id"]),
        # Without the version it read, and then with one it was never given by a reading.
        call("update_page", id=falcon["id"], markdown="It nests up north [1]."),
        after(
            lambda told: _has(told, "base_version"),
            call("update_page", id=falcon["id"], markdown="It nests up north [1].", base_version=1),
        ),
        after(lambda told: _has(told, "Read it again"), "I changed nothing [note]"),
    ]
    run = await run_now(world.owner, created)
    assert run["changes"] == [], run
    assert await text_now(falcon["id"]) == "The falcon moved to the south tower."


async def test_a_conflict_does_not_tell_the_version_to_write_over(
    world: World,
    model: ScriptedAgent,  # noqa: F811
    falcon: dict,  # noqa: F811
    before_write: Callable[[Hook], None],
) -> None:
    created = await create_agent(world.owner, world)
    told_after: list[str] = []

    async def person() -> None:
        await write_page(world.editor, falcon, "The falcon moved to the south tower.")

    before_write(person)
    model.script = [
        call("get_page", id=falcon["id"]),
        call("update_page", id=falcon["id"], markdown="It nests up north [1].", base_version=1),
        after(told_after.append, "I changed nothing [note]"),
    ]
    await run_now(world.owner, created)
    version = (await page_now(falcon["id"])).version
    assert "page.version_conflict" in told_after[0]
    assert f"version {version}" not in told_after[0]


async def test_a_row_someone_changed_meanwhile_is_not_overwritten(
    world: World,
    model: ScriptedAgent,  # noqa: F811
    before_write: Callable[[Hook], None],
) -> None:
    database = await create_database(world.owner, world.general, "Birds", level_rank=0)
    prop = await add_property(world.owner, database, "Place", "text")
    row = await create_row(world.owner, database, "Falcon", values={prop["id"]: "unknown"})
    created = await create_agent(world.owner, world)

    async def person() -> None:
        if (await get_row(world.owner, row))["values"][prop["id"]] == "unknown":
            await update_row(world.editor, row, {prop["id"]: "south tower"})

    before_write(person)
    model.script = [
        call("get_row", id=row["id"]),
        call("update_row", row_id=row["id"], values={"Place": "north tower"}),
        after(lambda told: _has(told, "base_version"), "I changed nothing [note]"),
    ]
    run = await run_now(world.owner, created)
    assert run["changes"] == [], run
    assert (await get_row(world.owner, row))["values"][prop["id"]] == "south tower"


# --- A write that failed ----------------------------------------------------------------------


async def test_a_page_write_that_failed_is_not_applied_later(
    world: World,
    model: ScriptedAgent,  # noqa: F811
    falcon: dict,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created = await create_agent(world.owner, world)
    original, failed = pages.store_content, []

    async def store(session, page_id, **fields):
        if not failed and "up north" in fields["text"]:
            failed.append(page_id)
            raise OperationalError("UPDATE pages", {}, Exception("the connection was lost"))
        return await original(session, page_id, **fields)

    monkeypatch.setattr(pages, "store_content", store)
    model.script = [
        call("get_page", id=falcon["id"]),
        call("update_page", id=falcon["id"], markdown="It nests up north [1].", mode="append"),
        "It could not be written [note]",
    ]
    async with rooms.open(uuid.UUID(falcon["id"])):
        run = await run_now(world.owner, created)
        await rooms.flush(uuid.UUID(falcon["id"]))
    assert failed
    assert run["changes"] == [], run
    assert "up north" not in await text_now(falcon["id"])


# --- The record of a change -------------------------------------------------------------------


# --- Undoing ----------------------------------------------------------------------------------
