"""The pull requests that name a row: who sees them, and the status they move."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import realtime
from syna.databases import pull_requests
from syna.databases.models import RowPullRequest

from .conftest import Api, Streams, World
from .database_support import (
    add_property,
    create_database,
    create_row,
    get_row,
    option_id,
    run_query,
    update_row,
)
from .mcp_support import connect, ok
from .search_support import run_jobs
from .test_database_synced import _connection, _import


async def _tasks(world: World, *, level_rank: int = 10, **moves: Any) -> tuple[dict, dict, dict]:
    """A database of tasks with an identifier, a status and its pull requests."""
    database = await create_database(world.editor, world.general, level_rank=level_rank)
    await add_property(world.editor, database, "Key", "unique_id", prefix="TASK")
    status = await add_property(world.editor, database, "Status", "status")
    pulls = await add_property(
        world.editor,
        database,
        "Pull requests",
        "pull_requests",
        **({"status_property_id": status["id"], **moves} if moves else {}),
    )
    await run_jobs()
    return database, status, pulls


async def _pull(
    db: AsyncSession,
    world: World,
    connection: str,
    number: int,
    title: str,
    *,
    follow: bool = True,
    **fields: Any,
) -> uuid.UUID:
    """A pull request as a sync brings it, and what follows a sync."""
    now = datetime.now(UTC)
    meta = {"repository": "acme/app", "number": number, "state": "open", "merged": False}
    item_id = await _import(
        db,
        world,
        connection,
        number,
        title,
        **{
            "type": "pull_request",
            "url": f"https://github.com/acme/app/pull/{number}",
            "created_at": now,
            "updated_at": now,
            **fields,
            "metadata": {**meta, **fields.get("metadata", {})},
        },
    )
    if follow:
        await run_jobs()
    return item_id


async def test_a_pull_request_shows_on_the_rows_it_names(db: AsyncSession, world: World) -> None:
    database, _, pulls = await _tasks(world)
    rows = [await create_row(world.editor, database, f"Task {n}") for n in range(1, 5)]
    connection = await _connection(db, world)

    first = await _pull(
        db, world, connection, 7, "Fix the login (task-1)", body="Also closes TASK-2."
    )
    await _pull(db, world, connection, 8, "MYTASK-3, TASK-31 and TASK-4x are others")
    await _pull(db, world, connection, 9, "Clean up", metadata={"branch": "ada/task-3-clean-up"})

    shown = {
        row["title"]: [pull["number"] for pull in row["values"][pulls["id"]]]
        for row in (await run_query(world.editor, database))["rows"]
    }
    assert shown == {"Task 1": [7], "Task 2": [7], "Task 3": [9], "Task 4": []}
    assert (await get_row(world.editor, rows[0]))["values"][pulls["id"]] == [
        {
            "id": str(first),
            "title": "Fix the login (task-1)",
            "number": 7,
            "repository": "acme/app",
            "state": "open",
            "url": "https://github.com/acme/app/pull/7",
        }
    ]

    # It names another row now. The branch, not told by this sync, keeps its own.
    await _pull(db, world, connection, 7, "Fix the login (TASK-4)", body="")
    await _pull(db, world, connection, 9, "Clean up the code")
    shown = {
        row["title"]: [pull["number"] for pull in row["values"][pulls["id"]]]
        for row in (await run_query(world.editor, database))["rows"]
    }
    assert shown == {"Task 1": [], "Task 2": [], "Task 3": [9], "Task 4": [7]}


async def test_only_who_reads_the_pull_request_sees_it(db: AsyncSession, world: World) -> None:
    database, status, pulls = await _tasks(world, level_rank=0, merged_option_id="Done")
    row = await create_row(world.editor, database, "Task 1")
    connection = await _connection(db, world)
    await _pull(
        db, world, connection, 7, "TASK-1 secret plan", level_rank=20, metadata={"merged": True}
    )

    def pull(cells: dict) -> list:
        return cells["values"][pulls["id"]]

    assert [p["state"] for p in pull(await get_row(world.admin, row))] == ["merged"]
    assert pull(await get_row(world.viewer, row)) == []
    exported = await world.viewer.client.get(f"/databases/{database['id']}/export")
    assert exported.status_code == 200
    assert "secret plan" not in exported.text
    # Nor does its row move: that would tell its readers of it.
    assert (await get_row(world.admin, row))["values"][status["id"]] != option_id(status, "Done")


async def test_a_status_moves_once_when_one_opens_and_merges(
    db: AsyncSession, world: World
) -> None:
    connection = await _connection(db, world)
    old = datetime.now(UTC) - timedelta(days=3)
    database = await create_database(world.editor, world.general)
    await add_property(world.editor, database, "Key", "unique_id", prefix="TASK")
    status = await add_property(world.editor, database, "Status", "status")
    row = await create_row(world.editor, database, "Task 1")
    before = await create_row(world.editor, database, "Task 2")
    await _pull(db, world, connection, 5, "TASK-2 long ago", created_at=old, updated_at=old)
    pulls = await add_property(
        world.editor,
        database,
        "Pull requests",
        "pull_requests",
        status_property_id=status["id"],
        opened_option_id=option_id(status, "In progress"),
        merged_option_id="done",
    )
    assert pulls["config"]["merged_option_id"] == option_id(status, "Done")
    await run_jobs()

    async def now(of: dict = row) -> str:
        value = (await get_row(world.editor, of))["values"][status["id"]]
        return next(o["name"] for o in status["config"]["options"] if o["id"] == value)

    # What was there before the setting only shows.
    assert await now(before) == "Not started"
    assert len((await get_row(world.editor, before))["values"][pulls["id"]]) == 1

    await _pull(db, world, connection, 7, "TASK-1 login", metadata={"draft": True})
    assert await now() == "In progress"
    # A person decides otherwise: the same delivery, a comment or the end of the draft
    # change nothing.
    changed = await update_row(world.editor, row, {status["id"]: option_id(status, "Not started")})
    assert changed["values"][status["id"]] == option_id(status, "Not started")
    await _pull(db, world, connection, 7, "TASK-1 login page")
    assert await now() == "Not started"
    merged = {"state": "closed", "merged": True, "merged_at": datetime.now(UTC).isoformat()}
    await _pull(db, world, connection, 7, "TASK-1 login page", metadata=merged)
    assert await now() == "Done"
    await update_row(world.editor, row, {status["id"]: option_id(status, "Not started")})
    await _pull(db, world, connection, 7, "TASK-1 login page again", metadata=merged)
    assert await now() == "Not started"
    states = await db.scalars(select(RowPullRequest.state).order_by(RowPullRequest.state))
    assert list(states) == ["merged", "open"]


async def test_the_property_needs_an_identifier_and_a_status(world: World) -> None:
    database = await create_database(world.editor, world.general)
    url = f"/databases/{database['id']}/properties"
    body = {"name": "Pull requests", "type": "pull_requests", "config": {}}
    refused = await world.editor.client.post(url, json=body)
    assert refused.status_code == 422
    await add_property(world.editor, database, "Key", "unique_id", prefix="TASK")
    note = await add_property(world.editor, database, "Note", "text")
    body["config"] = {"status_property_id": note["id"], "merged_option_id": "x"}
    assert (await world.editor.client.post(url, json=body)).status_code == 422
    body["config"] = {}
    assert (await world.editor.client.post(url, json=body)).status_code == 201


async def test_agents_read_and_set_them(api: Api, db: AsyncSession, world: World) -> None:
    database, status, _ = await _tasks(world)
    row = await create_row(world.editor, database, "Task 1")
    connection = await _connection(db, world)
    await _pull(db, world, connection, 7, "TASK-1 login")

    _, token = await api.token(world.editor)
    async with connect(token["token"]) as session:
        read = await ok(session, "get_row", row_id=row["id"])
        assert "TASK-1 login" in read.text
        await ok(
            session,
            "update_property",
            database_id=database["id"],
            property="Pull requests",
            config={"status_property_id": "Status", "merged_option_id": "Done"},
        )
        listed = await ok(session, "query_database", database_id=database["id"])
        assert "TASK-1 login" in listed.text
    found = await world.editor.client.get(f"/databases/{database['id']}")
    config = next(p for p in found.json()["properties"] if p["type"] == "pull_requests")["config"]
    assert config["merged_option_id"] == option_id(status, "Done")


async def _status(world: World, status: dict, row: dict) -> str:
    value = (await get_row(world.editor, row))["values"][status["id"]]
    return next(o["name"] for o in status["config"]["options"] if o["id"] == value)


async def test_a_reference_put_back_does_not_move_the_status_again(
    db: AsyncSession, world: World
) -> None:
    database, status, pulls = await _tasks(world, opened_option_id="In progress")
    row = await create_row(world.editor, database, "Task 1")
    connection = await _connection(db, world)
    await _pull(db, world, connection, 7, "TASK-1 login")
    assert await _status(world, status, row) == "In progress"
    await update_row(world.editor, row, {status["id"]: option_id(status, "Not started")})

    await _pull(db, world, connection, 7, "Login")
    assert (await get_row(world.editor, row))["values"][pulls["id"]] == []
    await _pull(db, world, connection, 7, "TASK-1 login")
    assert len((await get_row(world.editor, row))["values"][pulls["id"]]) == 1
    assert await _status(world, status, row) == "Not started"


async def test_a_merge_counts_from_when_it_happened(db: AsyncSession, world: World) -> None:
    connection = await _connection(db, world)
    database, status, _ = await _tasks(world, merged_option_id="Done")
    row = await create_row(world.editor, database, "Task 1")
    old = datetime.now(UTC) - timedelta(days=3)
    merged = {"state": "closed", "merged": True}
    # Merged long before the setting: only its description changed now.
    long_ago = {**merged, "merged_at": old.isoformat()}
    await _pull(db, world, connection, 7, "TASK-1 login", created_at=old, metadata=long_ago)
    assert await _status(world, status, row) == "Not started"
    # Imported before the time of a merge was kept: nobody knows when.
    await _pull(db, world, connection, 8, "TASK-1 page", created_at=old, metadata=merged)
    assert await _status(world, status, row) == "Not started"
    now = {**merged, "merged_at": datetime.now(UTC).isoformat()}
    await _pull(db, world, connection, 9, "TASK-1 end", created_at=old, metadata=now)
    assert await _status(world, status, row) == "Done"


async def test_the_branch_of_a_linked_pull_request_is_kept_and_let_go(
    db: AsyncSession, world: World
) -> None:
    database, _, pulls = await _tasks(world)
    rows = [await create_row(world.editor, database, f"Task {n}") for n in (1, 2)]
    connection = await _connection(db, world)

    async def shown() -> list[int]:
        return [len((await get_row(world.editor, row))["values"][pulls["id"]]) for row in rows]

    # Named by the text alone, then by the branch alone, then read from a list with no branch.
    await _pull(db, world, connection, 7, "TASK-1 login")
    await _pull(db, world, connection, 7, "Login", metadata={"branch": "ada/task-1"})
    await _pull(db, world, connection, 7, "Login page")
    assert await shown() == [1, 0]
    # By the branch and the text, then by the text alone, then by nothing.
    await _pull(db, world, connection, 8, "TASK-2 menu", metadata={"branch": "ada/task-2"})
    await _pull(db, world, connection, 8, "TASK-2 menus", metadata={"branch": "ada/menu"})
    await _pull(db, world, connection, 8, "Menus")
    assert await shown() == [1, 0]


async def test_a_copied_database_moves_nothing_until_someone_asks(
    db: AsyncSession, world: World
) -> None:
    database, _, _ = await _tasks(world, merged_option_id="Done")
    copied = await world.admin.client.post(f"/pages/{database['id']}/duplicate", json={})
    assert copied.status_code == 201, copied.text
    found = await world.admin.client.get(f"/databases/{copied.json()['id']}")
    [prop] = [p for p in found.json()["properties"] if p["type"] == "pull_requests"]
    assert prop["config"] == {}


async def test_only_who_reads_a_pull_request_hears_of_its_link(
    db: AsyncSession, world: World, streams: Streams
) -> None:
    database, _, _ = await _tasks(world, level_rank=0)
    row = await create_row(world.editor, database, "Task 1", level_rank=0)
    connection = await _connection(db, world)
    people = {
        "admin": await streams.connect(world.admin),
        "viewer": await streams.connect(world.viewer),
    }

    async def heard() -> dict[str, int]:
        ids = [world.admin.id, world.viewer.id]
        await realtime.publish(db, "test.end", {}, realtime.to_users(ids))
        await db.commit()
        return {
            name: sum(
                frame["type"] == "database_row.links_changed"
                and frame["data"]["row_id"] == row["id"]
                for frame in await stream.until("test.end")
            )
            for name, stream in people.items()
        }

    await heard()
    for title, meta in (("TASK-1 secret", {}), ("TASK-1 secret", {"merged": True}), ("No", {})):
        await _pull(db, world, connection, 7, title, level_rank=20, metadata=meta)
        assert await heard() == {"admin": 1, "viewer": 0}
    await _pull(db, world, connection, 8, "TASK-1 open to all")
    assert await heard() == {"admin": 1, "viewer": 1}


async def test_an_import_reconciles_only_what_it_changed(
    db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    database, _, pulls = await _tasks(world)
    row = await create_row(world.editor, database, "Task 1")
    connection = await _connection(db, world)
    for number in (7, 8):
        await _pull(db, world, connection, number, f"TASK-1 part {number}")
    settled: list[uuid.UUID] = []
    settle = pull_requests._settle

    async def noted(session: AsyncSession, *ids: uuid.UUID) -> None:
        settled.append(ids[-1])
        await settle(session, *ids)

    monkeypatch.setattr(pull_requests, "_settle", noted)
    # Unlinked behind its back: looking at every pull request again would link it.
    await db.execute(delete(RowPullRequest))
    await db.commit()
    third = await _pull(db, world, connection, 9, "TASK-1 part 9")
    assert settled == [third]
    shown = (await get_row(world.editor, row))["values"][pulls["id"]]
    assert [pull["number"] for pull in shown] == [9]


async def test_an_older_opening_read_late_does_not_undo_a_newer_merge(
    db: AsyncSession, world: World
) -> None:
    moves = {"opened_option_id": "In progress", "merged_option_id": "Done"}
    database, status, _ = await _tasks(world, **moves)
    row = await create_row(world.editor, database, "Task 1")
    connection = await _connection(db, world)
    now = datetime.now(UTC)
    merged = {"state": "closed", "merged": True}
    merged |= {"merged_at": (now + timedelta(minutes=2)).isoformat()}
    opened = {"created_at": now + timedelta(minutes=1), "follow": False}
    older = await _pull(db, world, connection, 7, "TASK-1 tests", **opened)
    newer = await _pull(db, world, connection, 8, "TASK-1 page", metadata=merged, **opened)

    # Their jobs may run in any order.
    for item_id in (newer, older):
        await pull_requests.link_item(db, item_id)
        assert await _status(world, status, row) == "Done"
    await run_jobs()
    assert await _status(world, status, row) == "Done"

    # One that opens after the merge starts the work again.
    later = now + timedelta(minutes=3)
    await _pull(db, world, connection, 9, "TASK-1 fix", created_at=later)
    assert await _status(world, status, row) == "In progress"


async def test_a_branch_that_stopped_naming_a_row_leaves_nothing_behind(
    db: AsyncSession, world: World
) -> None:
    database, _, pulls = await _tasks(world)
    row = await create_row(world.editor, database, "Task 1")
    connection = await _connection(db, world)

    async def shown() -> int:
        return len((await get_row(world.editor, row))["values"][pulls["id"]])

    # Named by its branch, then by nothing: the branch is told, and is another one.
    await _pull(db, world, connection, 7, "Login", metadata={"branch": "ada/task-1"})
    assert await shown() == 1
    await _pull(db, world, connection, 7, "Login", metadata={"branch": "ada/login"})
    assert await shown() == 0
    # Named by its text, then no more, read from a list that says nothing of the branch.
    await _pull(db, world, connection, 7, "TASK-1 login")
    assert await shown() == 1
    await _pull(db, world, connection, 7, "Login")
    assert await shown() == 0
