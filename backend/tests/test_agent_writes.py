"""What an agent writes never takes the place of what a person wrote, and undo never guesses."""

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from syna.agents import runner, triggers, writing
from syna.agents.models import AgentRun
from syna.databases import rows as database_rows
from syna.db import SessionLocal
from syna.pages import service as pages
from syna.pages.models import Page
from syna.pages.realtime import RoomManager, VersionConflict, rooms

from . import test_sharing as sharing
from .agents_support import after, call, create_agent, queue_run, run_detail, run_now
from .conftest import Actor, World
from .database_support import add_property, create_database, create_row, get_row, update_row
from .test_ask_agent import ScriptedAgent, agent  # noqa: F401
from .test_database_dependencies import _chain, _day, _plan, _starts
from .test_pages import write as write_page
from .test_sites import publish as publish_site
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


@pytest.fixture
def after_call(monkeypatch: pytest.MonkeyPatch) -> Callable[[str, Hook], None]:
    """Have a person do something as soon as the write of a tool is committed."""

    def install(tool: str, hook: Hook) -> None:
        original = writing.invoke.invoke

        async def invoke(principal, actor, name, *args, **kwargs):
            done = await original(principal, actor, name, *args, **kwargs)
            if name == tool:
                await hook()
            return done

        monkeypatch.setattr(writing.invoke, "invoke", invoke)

    return install


async def undo(actor: Actor, run: dict, index: int = 0):
    return await actor.client.post(f"/agent-runs/{run['id']}/changes/{index}/undo")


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


async def test_a_title_someone_gave_meanwhile_is_not_overwritten(
    world: World,
    model: ScriptedAgent,  # noqa: F811
    falcon: dict,  # noqa: F811
    before_write: Callable[[Hook], None],
) -> None:
    created = await create_agent(world.owner, world)

    async def person() -> None:
        renamed = await world.editor.client.patch(
            f"/pages/{falcon['id']}", json={"title": "Raptors"}
        )
        assert renamed.status_code == 200, renamed.text

    before_write(person)
    model.script = [
        call("get_page", id=falcon["id"]),
        # The version counts the text alone: the title has to be the one it read.
        call(
            "update_page",
            id=falcon["id"],
            markdown="It nests up north [1].",
            mode="append",
            title="Falcons",
        ),
        after(lambda told: _has(told, "Read it again"), "I changed nothing [note]"),
    ]
    run = await run_now(world.owner, created)
    assert run["changes"] == [], run
    assert (await page_now(falcon["id"])).title == "Raptors"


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


@pytest.mark.parametrize("tool", ["create_page", "update_page", "create_rows"])
async def test_a_worker_that_dies_after_a_write_leaves_its_record(
    db: AsyncSession,
    world: World,
    model: ScriptedAgent,  # noqa: F811
    falcon: dict,  # noqa: F811
    after_call: Callable[[str, Hook], None],
    tool: str,
) -> None:
    database = await create_database(world.owner, world.general, "Birds", level_rank=0)
    created = await create_agent(world.owner, world)
    queued = await queue_run(world.owner, created)
    model.script = [
        call("get_page", id=falcon["id"]),
        {
            "create_page": notes(falcon),
            "update_page": call(
                "update_page", id=falcon["id"], markdown="It nests up north [1].", mode="append"
            ),
            "create_rows": call("create_rows", database_id=database["id"], rows=[{"title": "Owl"}]),
        }[tool],
    ]

    class Killed(BaseException):
        pass

    async def die() -> None:
        raise Killed

    after_call(tool, die)
    async with SessionLocal() as session:
        run_id = await triggers.claim(session, uuid.UUID(queued["id"]))
    assert run_id is not None
    with pytest.raises(Killed):
        await runner.execute(run_id)
    await db.execute(update(AgentRun).values(started_at=datetime.now(UTC) - timedelta(hours=1)))
    await db.commit()
    async with SessionLocal() as session:
        await triggers.sweep(session)
        await session.commit()

    run = await run_detail(world.owner, queued)
    assert (run["status"], run["reason"], run["actions"]) == ("failed", "interrupted", 1)
    [change] = run["changes"]
    assert (change["tool"], change["can_undo"]) == (tool, True)
    undone = await undo(world.owner, run)
    assert undone.status_code == 200, undone.text


# --- Undoing ----------------------------------------------------------------------------------


async def test_an_edit_right_after_the_agent_is_not_undone_with_it(
    world: World,
    model: ScriptedAgent,  # noqa: F811
    after_call: Callable[[str, Hook], None],
) -> None:
    database = await create_database(world.owner, world.general, "Birds", level_rank=0)
    prop = await add_property(world.owner, database, "Place", "text")
    row = await create_row(world.owner, database, "Falcon", values={prop["id"]: "unknown"})
    created = await create_agent(world.owner, world)

    async def person() -> None:
        await update_row(world.editor, row, {prop["id"]: "south tower"})

    after_call("update_row", person)
    model.script = [
        call("get_row", id=row["id"]),
        call("update_row", row_id=row["id"], values={"Place": "north tower"}, base_version=0),
        "I set the place [1].",
    ]
    run = await run_now(world.owner, created)
    assert len(run["changes"]) == 1, run
    refused = await undo(world.owner, run)
    assert (refused.status_code, refused.json()["code"]) == (409, "agent_change.changed_since")
    assert (await get_row(world.owner, row))["values"][prop["id"]] == "south tower"


async def test_a_new_row_someone_filled_right_after_is_not_trashed(
    db: AsyncSession,
    world: World,
    model: ScriptedAgent,  # noqa: F811
    after_call: Callable[[str, Hook], None],
) -> None:
    database = await create_database(world.owner, world.general, "Birds", level_rank=0)
    prop = await add_property(world.owner, database, "Place", "text")
    created = await create_agent(world.owner, world)

    async def person() -> None:
        found = await db.scalar(select(Page.id).where(Page.title == "Owl"))
        await update_row(world.editor, {"id": str(found)}, {prop["id"]: "south tower"})

    after_call("create_rows", person)
    model.script = [
        call("get_database", id=database["id"]),
        call("create_rows", database_id=database["id"], rows=[{"title": "Owl"}]),
        "I added a row [note]",
    ]
    run = await run_now(world.owner, created)
    refused = await undo(world.owner, run)
    assert (refused.status_code, refused.json()["code"]) == (409, "agent_change.changed_since")
    row_id = run["changes"][0]["target"]["id"]
    assert (await page_now(row_id)).trashed_at is None


async def _retitled(world: World, model: ScriptedAgent, page: dict) -> dict:  # noqa: F811
    created = await create_agent(world.owner, world)
    model.script = [
        call("get_page", id=page["id"]),
        call(
            "update_page",
            id=page["id"],
            markdown="It nests up north [1].",
            mode="append",
            title="Falcons",
        ),
        "I gave it a title [1].",
    ]
    run = await run_now(world.owner, created)
    assert (await page_now(page["id"])).title == "Falcons", run
    return run


async def test_undoing_a_page_keeps_a_title_someone_gave_it_since(
    world: World,
    model: ScriptedAgent,  # noqa: F811
    falcon: dict,  # noqa: F811
) -> None:
    run = await _retitled(world, model, falcon)
    renamed = await world.editor.client.patch(f"/pages/{falcon['id']}", json={"title": "Raptors"})
    assert renamed.status_code == 200, renamed.text
    refused = await undo(world.owner, run)
    assert (refused.status_code, refused.json()["code"]) == (409, "agent_change.changed_since")
    assert (await page_now(falcon["id"])).title == "Raptors"
    assert "up north" in await text_now(falcon["id"])


async def test_undoing_a_page_restores_title_and_text_or_nothing(
    world: World,
    model: ScriptedAgent,  # noqa: F811
    falcon: dict,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = await _retitled(world, model, falcon)

    async def conflict(*_, **__):
        raise VersionConflict(99)

    with monkeypatch.context() as patch:
        patch.setattr(RoomManager, "_store_draft", conflict)
        refused = await undo(world.owner, run)
    assert refused.status_code == 409
    assert (await page_now(falcon["id"])).title == "Falcons"
    undone = await undo(world.owner, run)
    assert undone.status_code == 200, undone.text
    assert (await page_now(falcon["id"])).title == "Falcon"
    assert (await text_now(falcon["id"])).strip() == NEST


async def _made(world: World, model: ScriptedAgent, page: dict) -> dict:  # noqa: F811
    created = await create_agent(world.owner, world)
    model.script = [call("get_page", id=page["id"]), notes(page), "I made a page [1]."]
    return await run_now(world.owner, created)


async def test_a_new_page_someone_renamed_is_not_trashed(
    world: World,
    model: ScriptedAgent,  # noqa: F811
    falcon: dict,  # noqa: F811
) -> None:
    run = await _made(world, model, falcon)
    page_id = run["changes"][0]["target"]["id"]
    renamed = await world.editor.client.patch(f"/pages/{page_id}", json={"title": "Raptors"})
    assert renamed.status_code == 200, renamed.text
    refused = await undo(world.owner, run)
    assert (refused.status_code, refused.json()["code"]) == (409, "agent_change.changed_since")
    assert (await page_now(page_id)).trashed_at is None


def _meanwhile(
    monkeypatch: pytest.MonkeyPatch, module, name: str, work: Hook
) -> list[asyncio.Task]:
    """Start ``work`` in a request of its own right after ``name`` answered in the undo: it
    either gets there before the undo ends or waits for it."""
    original, started = getattr(module, name), []

    async def wrapper(*args, **kwargs):
        answer = await original(*args, **kwargs)
        if not started:
            started.append(asyncio.create_task(work()))
            await asyncio.wait(started, timeout=1)
        return answer

    monkeypatch.setattr(module, name, wrapper)
    return started


async def test_a_page_added_under_a_new_page_is_never_trashed_with_it(
    world: World,
    model: ScriptedAgent,  # noqa: F811
    falcon: dict,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = await _made(world, model, falcon)
    page_id = run["changes"][0]["target"]["id"]
    answers = []

    async def add_child() -> None:
        answers.append(
            await world.editor.client.post(
                f"/projects/{world.general}/pages", json={"title": "Mine", "parent_id": page_id}
            )
        )

    started = _meanwhile(monkeypatch, pages, "has_descendants", add_child)
    await undo(world.owner, run)
    await asyncio.gather(*started)
    [answer] = answers
    if answer.status_code == 201:
        assert (await page_now(answer.json()["id"])).trashed_at is None


async def test_a_new_row_changed_while_it_is_undone_is_not_trashed(
    world: World,
    model: ScriptedAgent,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database = await create_database(world.owner, world.general, "Birds", level_rank=0)
    prop = await add_property(world.owner, database, "Place", "text")
    created = await create_agent(world.owner, world)
    model.script = [
        call("get_database", id=database["id"]),
        call("create_rows", database_id=database["id"], rows=[{"title": "Owl"}]),
        "I added a row [note]",
    ]
    run = await run_now(world.owner, created)
    row_id = run["changes"][0]["target"]["id"]
    original = database_rows.trash_row

    async def trash(*args, **kwargs):
        # The last moment before the trash: the undo has checked what it checks beforehand.
        change = asyncio.create_task(
            world.editor.client.patch(
                f"/database-rows/{row_id}", json={"values": {prop["id"]: "south tower"}}
            )
        )
        done, _ = await asyncio.wait({change}, timeout=1)
        try:
            return await original(*args, **kwargs)
        finally:
            if not done:
                change.cancel()

    monkeypatch.setattr(database_rows, "trash_row", trash)
    await undo(world.owner, run)
    row = await page_now(row_id)
    values = (await get_row(world.owner, {"id": row_id}))["values"]
    assert row.trashed_at is None or values.get(prop["id"]) is None


async def _moved(world: World, model: ScriptedAgent):  # noqa: F811
    tasks, when, waits = await _plan(world)
    chain = await _chain(world, tasks, when, waits)
    created = await create_agent(world.owner, world)
    first = await get_row(world.owner, chain[0])
    model.script = [
        call("get_row", id=chain[0]["id"]),
        call(
            "update_row",
            row_id=chain[0]["id"],
            values={"When": _day("2026-12-01", "2026-12-04")},
            base_version=first["version"],
        ),
        "I moved it [1].",
    ]
    run = await run_now(world.owner, created)
    assert await _starts(world, chain, when) == ["2026-12-01", "2026-12-05", "2026-12-06"], run
    return run, chain, when


async def test_undoing_a_date_puts_back_the_rows_it_moved(
    world: World,
    model: ScriptedAgent,  # noqa: F811
) -> None:
    run, chain, when = await _moved(world, model)
    undone = await undo(world.owner, run)
    assert undone.status_code == 200, undone.text
    assert await _starts(world, chain, when) == ["2026-12-01", "2026-12-02", "2026-12-03"]


async def test_undoing_a_date_is_refused_once_someone_moved_a_row_it_moved(
    world: World,
    model: ScriptedAgent,  # noqa: F811
) -> None:
    run, chain, when = await _moved(world, model)
    await update_row(world.editor, chain[2], {when["id"]: _day("2026-12-20")})
    refused = await undo(world.owner, run)
    assert (refused.status_code, refused.json()["code"]) == (409, "agent_change.changed_since")
    assert await _starts(world, chain, when) == ["2026-12-01", "2026-12-05", "2026-12-20"]


async def test_undoing_one_date_can_be_retried_after_a_refusal(
    world: World,
    model: ScriptedAgent,  # noqa: F811
) -> None:
    run, chain, when = await _moved(world, model)
    # Someone renames a row it moved, and gives it the old name back: refused all the same,
    # and nothing is half undone.
    renamed = await world.editor.client.patch(f"/pages/{chain[1]['id']}", json={"title": "B2"})
    assert renamed.status_code == 200, renamed.text
    refused = await undo(world.owner, run)
    assert (refused.status_code, refused.json()["code"]) == (409, "agent_change.changed_since")
    assert (await run_detail(world.owner, run))["changes"][0]["undone_at"] is None
    assert await _starts(world, chain, when) == ["2026-12-01", "2026-12-05", "2026-12-06"]


async def test_an_undone_change_is_marked_with_it(
    world: World,
    model: ScriptedAgent,  # noqa: F811
    falcon: dict,  # noqa: F811
) -> None:
    run = await _retitled(world, model, falcon)
    answers = await asyncio.gather(undo(world.owner, run), undo(world.editor, run))
    first, second = sorted(answer.status_code for answer in answers)
    assert (first, second in (404, 409)) == (200, True)
    assert (await run_detail(world.owner, run))["changes"][0]["undone_at"] is not None


# --- What reaches further than its projects ---------------------------------------------------


async def test_the_other_side_of_a_relation_is_not_changed_where_it_only_proposes(
    world: World,
    model: ScriptedAgent,  # noqa: F811
    falcon: dict,  # noqa: F811
) -> None:
    people = await create_database(world.owner, world.secret, "Clients")
    tasks = await create_database(world.owner, world.general, "Tasks")
    relation = await add_property(
        world.owner,
        tasks,
        "Client",
        "relation",
        database_id=people["id"],
        two_way=True,
        related_property_name="Tasks",
    )
    note = await add_property(world.owner, tasks, "Note", "text")
    client = await create_row(world.owner, people, "Alpha")
    task = await create_row(world.owner, tasks, "Design")
    created = await create_agent(
        world.owner, world, read_project_ids=[world.general, world.secret], max_level_rank=20
    )
    before = await get_row(world.owner, client)
    model.script = [
        call("get_row", id=task["id"]),
        call(
            "update_row",
            row_id=task["id"],
            base_version=task["version"],
            values={"Client": [client["id"]]},
        ),
        call(
            "create_rows",
            database_id=tasks["id"],
            rows=[{"title": "Build", "values": {relation["id"]: [client["id"]]}}],
        ),
        # Any other value it writes by itself.
        call(
            "update_row", row_id=task["id"], base_version=task["version"], values={"Note": "mine"}
        ),
        "Done [1].",
    ]
    run = await run_now(world.owner, created)
    assert [change["proposed"] for change in run["changes"]] == [True, True, False], run
    assert await get_row(world.owner, client) == before
    now = await get_row(world.owner, task)
    assert now["values"].get(relation["id"]) in (None, [])
    assert now["values"][note["id"]] == "mine"


async def test_what_the_web_reads_is_proposed(
    world: World,
    model: ScriptedAgent,  # noqa: F811
    falcon: dict,  # noqa: F811
) -> None:
    page = await sharing.page(world.owner, world.general, "Handbook", level_rank=0)
    await write_page(world.owner, page, "For everyone.")
    await sharing.allow(world)
    await sharing.publish(world.owner, page["id"])
    created = await create_agent(world.owner, world)
    model.script = [
        call("get_page", id=falcon["id"]),
        call("update_page", id=page["id"], markdown="It nests on the tower [1].", mode="append"),
        "Done [1].",
    ]
    run = await run_now(world.owner, created)
    assert [change["proposed"] for change in run["changes"]] == [True], run
    assert await text_now(page["id"]) == "For everyone."
    assert (await sharing.state(world.owner, page["id"]))["link"]["status"] == "active"


async def test_what_the_site_of_the_project_shows_is_proposed(
    world: World,
    model: ScriptedAgent,  # noqa: F811
    falcon: dict,  # noqa: F811
) -> None:
    page = await sharing.page(world.owner, world.general, "Handbook", level_rank=0)
    await write_page(world.owner, page, "For everyone.")
    beside = await sharing.page(world.owner, world.general, "Beside", level_rank=0)
    await sharing.allow(world)
    await publish_site(world, root_id=page["id"])
    created = await create_agent(world.owner, world)
    model.script = [
        call("get_page", id=falcon["id"]),
        call("update_page", id=page["id"], markdown="It nests on the tower [1].", mode="append"),
        call("update_page", id=beside["id"], markdown="It nests on the tower [1].", mode="append"),
        "Done [1].",
    ]
    run = await run_now(world.owner, created)
    assert [change["proposed"] for change in run["changes"]] == [True, False], run
    assert await text_now(page["id"]) == "For everyone."
