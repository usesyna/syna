"""Dependencies between rows: the dates that move with the row they wait for."""

from typing import Any

import pytest

from syna.databases.shifting import shifted

from .conftest import Api, World
from .database_support import add_property, create_database, create_row, get_row, update_row
from .mcp_support import connect, ok


def _day(start: str, end: str | None = None) -> dict[str, Any]:
    return {"start": start, "end": end}


@pytest.mark.parametrize(
    ("mode", "value", "before", "after", "expected"),
    [
        # Overlap: only what would start too early moves, and keeps its length.
        (
            "overlap",
            _day("2026-12-05", "2026-12-07"),
            None,
            _day("2026-12-06"),
            _day("2026-12-07", "2026-12-09"),
        ),
        ("overlap", _day("2026-12-05"), None, _day("2026-12-04"), None),
        (
            "overlap",
            _day("2026-12-05"),
            None,
            _day("2026-12-04T10:00:00Z", "2026-12-05T09:00:00Z"),
            _day("2026-12-06"),
        ),
        (
            "overlap",
            _day("2026-12-05T08:00:00Z"),
            None,
            _day("2026-12-05T07:00:00Z", "2026-12-05T09:30:00Z"),
            _day("2026-12-05T09:30:00Z"),
        ),
        # Gap: the distance stays the same, either way.
        ("gap", _day("2026-12-05"), _day("2026-12-01"), _day("2026-12-03"), _day("2026-12-07")),
        ("gap", _day("2026-12-05"), _day("2026-12-03"), _day("2026-12-01"), _day("2026-12-03")),
        (
            "gap",
            _day("2026-12-05"),
            _day("2026-12-01", "2026-12-02"),
            _day("2025-12-01", "2026-12-02"),
            None,
        ),
        ("gap", _day("2026-12-05"), None, _day("2026-12-03"), None),
    ],
)
def test_where_a_waiting_row_goes(mode, value, before, after, expected) -> None:
    assert shifted(mode, value, [(before, after)]) == expected


async def _plan(world: World, mode: str = "overlap", **config: Any):
    editor = world.editor
    tasks = await create_database(editor, world.general, "Tasks")
    when = await add_property(editor, tasks, "When", "date")
    waits = await add_property(
        editor, tasks, "Waits for", "relation", database_id=tasks["id"], dependency=mode, **config
    )
    return tasks, when, waits


async def _chain(world: World, tasks: dict, when: dict, waits: dict) -> list[dict]:
    rows: list[dict] = []
    for title, day in (("A", "2026-12-01"), ("B", "2026-12-02"), ("C", "2026-12-03")):
        values: dict[str, Any] = {when["id"]: _day(day)}
        if rows:
            values[waits["id"]] = [rows[-1]["id"]]
        rows.append(await create_row(world.editor, tasks, title, values=values))
    return rows


async def _starts(world: World, rows: list[dict], when: dict) -> list[str]:
    return [(await get_row(world.editor, row))["values"][when["id"]]["start"] for row in rows]


async def test_the_rows_that_wait_move_one_after_the_other(world: World) -> None:
    tasks, when, waits = await _plan(world)
    assert waits["config"]["dependency_date"] == when["id"]
    rows = await _chain(world, tasks, when, waits)
    await update_row(world.editor, rows[0], {when["id"]: _day("2026-12-01", "2026-12-04")})
    assert await _starts(world, rows, when) == ["2026-12-01", "2026-12-05", "2026-12-06"]
    # Earlier again: nothing overlaps, so nothing moves back.
    await update_row(world.editor, rows[0], {when["id"]: _day("2026-12-01")})
    assert await _starts(world, rows, when) == ["2026-12-01", "2026-12-05", "2026-12-06"]


async def test_a_gap_is_kept_and_arrows_move_nothing(world: World) -> None:
    editor = world.editor
    tasks, when, waits = await _plan(world, "gap")
    rows = await _chain(world, tasks, when, waits)
    await update_row(editor, rows[0], {when["id"]: _day("2026-12-11")})
    assert await _starts(world, rows, when) == ["2026-12-11", "2026-12-12", "2026-12-13"]
    url = f"/databases/{tasks['id']}/properties/{waits['id']}"
    changed = await editor.client.patch(url, json={"config": {"dependency": "arrows"}})
    assert changed.status_code == 200, changed.text
    await update_row(editor, rows[0], {when["id"]: _day("2026-12-21")})
    assert await _starts(world, rows, when) == ["2026-12-21", "2026-12-12", "2026-12-13"]


async def test_a_row_that_waits_for_two_moves_once_and_a_circle_stays(world: World) -> None:
    editor = world.editor
    tasks, when, waits = await _plan(world, "gap")
    first, second, third = await _chain(world, tasks, when, waits)
    await update_row(editor, third, {waits["id"]: [first["id"], second["id"]]})
    await update_row(editor, first, {when["id"]: _day("2026-12-03")})
    rows = [first, second, third]
    assert await _starts(world, rows, when) == ["2026-12-03", "2026-12-04", "2026-12-05"]
    assert (await get_row(editor, third))["version"] == (await get_row(editor, second))[
        "version"
    ] + 1
    # Second waits for third, which waits for second: neither can be placed.
    await update_row(editor, second, {waits["id"]: [first["id"], third["id"]]})
    await update_row(editor, first, {when["id"]: _day("2026-12-10")})
    assert await _starts(world, rows, when) == ["2026-12-10", "2026-12-04", "2026-12-05"]


async def test_rows_changed_together_go_where_they_are_put(world: World) -> None:
    editor = world.editor
    tasks, when, waits = await _plan(world, "gap")
    rows = await _chain(world, tasks, when, waits)
    changed = await editor.client.post(
        f"/databases/{tasks['id']}/rows/bulk-update",
        json={
            "row_ids": [rows[0]["id"], rows[1]["id"]],
            "values": {when["id"]: _day("2026-12-20")},
        },
    )
    assert changed.status_code == 200, changed.text
    starts = await _starts(world, rows, when)
    assert starts[:2] == ["2026-12-20", "2026-12-20"]
    assert starts[2] == "2026-12-21"


async def test_a_dependency_is_checked(world: World) -> None:
    editor = world.editor
    tasks, when, _ = await _plan(world)
    other = await create_database(editor, world.general, "Other")

    async def add(database: dict, **config: Any) -> int:
        answer = await editor.client.post(
            f"/databases/{database['id']}/properties",
            json={"name": "Again", "type": "relation", "config": config},
        )
        return answer.status_code

    own = {"database_id": tasks["id"]}
    assert await add(tasks, **own, dependency="overlap") == 422
    assert await add(tasks, **own, dependency="sideways") == 422
    assert await add(tasks, database_id=other["id"], dependency="gap") == 422
    assert await add(other, database_id=other["id"], dependency="gap") == 422
    assert await add(tasks, **own, dependency="none") == 201
    # Without its date the dependency rests, and rows are still written.
    row = await create_row(editor, tasks, "A", values={when["id"]: _day("2026-12-01")})
    gone = await editor.client.delete(f"/databases/{tasks['id']}/properties/{when['id']}")
    assert gone.status_code in (200, 204), gone.text
    await update_row(editor, row, {})


async def test_an_agent_sets_a_dependency_and_hears_what_moved(api: Api, world: World) -> None:
    editor = world.editor
    tasks = await create_database(editor, world.general, "Tasks")
    when = await add_property(editor, tasks, "When", "date")
    async with connect((await api.token(editor))[1]["token"]) as client:
        await ok(
            client,
            "add_property",
            database_id=tasks["id"],
            name="Waits for",
            type="relation",
            config={"database_id": tasks["id"], "dependency": "gap", "dependency_date": "When"},
        )
        waits = next(
            item
            for item in (await editor.client.get(f"/databases/{tasks['id']}")).json()["properties"]
            if item["name"] == "Waits for"
        )
        assert waits["config"]["dependency_date"] == when["id"]
        rows = await _chain(world, tasks, when, waits)
        moved = await ok(
            client, "update_row", row_id=rows[0]["id"], values={"When": _day("2026-12-02")}
        )
        assert {item["id"] for item in moved.data["related_rows"]} == {
            rows[1]["id"],
            rows[2]["id"],
        }
        await ok(
            client,
            "update_rows",
            rows=[
                {"row_id": rows[0]["id"], "values": {"When": _day("2026-12-05")}},
                {"row_id": rows[1]["id"], "values": {"When": _day("2026-12-06")}},
            ],
        )
    assert await _starts(world, rows, when) == ["2026-12-05", "2026-12-06", "2026-12-07"]
