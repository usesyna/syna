"""Closing a sprint and carrying its open tasks into the next one."""

import pytest

from syna.databases.carrying import next_title

from .conftest import Api, World
from .database_support import add_property, create_database, create_row, get_row
from .mcp_support import connect, ok


@pytest.mark.parametrize(
    ("title", "following"),
    [("Sprint 9", "Sprint 10"), ("S-09 (web)", "S-10 (web)"), ("Launch", "Launch 2")],
)
def test_the_next_title_counts_up(title: str, following: str) -> None:
    assert next_title(title) == following


async def _board(world: World):
    editor = world.editor
    sprints = await create_database(editor, world.general, "Sprints")
    phase = await add_property(editor, sprints, "Phase", "status")
    dates = await add_property(editor, sprints, "Dates", "date")
    tasks = await create_database(editor, world.general, "Tasks")
    status = await add_property(editor, tasks, "Status", "status")
    link = await add_property(editor, tasks, "Sprint", "relation", database_id=sprints["id"])
    done = next(item for item in status["config"]["options"] if item["group"] == "complete")["id"]
    sprint = await create_row(
        editor,
        sprints,
        "Sprint 12",
        values={dates["id"]: {"start": "2026-12-07", "end": "2026-12-20"}},
    )
    todo = await create_row(editor, tasks, "Open", values={link["id"]: [sprint["id"]]})
    finished = await create_row(
        editor, tasks, "Done", values={link["id"]: [sprint["id"]], status["id"]: done}
    )
    return sprints, phase, dates, link, sprint, todo, finished


def _linked(row: dict, prop: dict) -> list[str]:
    return [item["id"] for item in row["values"][prop["id"]]]


async def test_the_open_tasks_move_to_a_new_sprint_that_follows(world: World) -> None:
    editor = world.editor
    _, phase, dates, link, sprint, todo, finished = await _board(world)
    url = f"/database-rows/{sprint['id']}/carry-over"
    preview = (await editor.client.get(url)).json()
    assert (preview["available"], preview["open_tasks"], preview["next_title"]) == (
        True,
        1,
        "Sprint 13",
    )
    closed = await editor.client.post(url, json={})
    assert closed.status_code == 200, closed.text
    assert closed.json()["carried"] == 1
    following = await get_row(editor, {"id": closed.json()["row_id"]})
    assert following["title"] == "Sprint 13"
    assert following["values"][dates["id"]]["start"] == "2026-12-21"
    assert following["values"][dates["id"]]["end"] == "2027-01-03"
    assert _linked(await get_row(editor, todo), link) == [following["id"]]
    assert _linked(await get_row(editor, finished), link) == [sprint["id"]]
    groups = {item["id"]: item["group"] for item in phase["config"]["options"]}
    assert groups[(await get_row(editor, sprint))["values"][phase["id"]]] == "complete"
    assert groups[following["values"][phase["id"]]] == "in_progress"


async def test_the_open_tasks_go_to_the_sprint_chosen(api: Api, world: World) -> None:
    editor = world.editor
    sprints, _, _, link, sprint, todo, _ = await _board(world)
    other = await create_row(editor, sprints, "Backlog")
    async with connect((await api.token(editor))[1]["token"]) as client:
        closed = await ok(client, "close_sprint", row_id=sprint["id"], into_id=other["id"])
    assert closed.data["carried"] == 1
    assert _linked(await get_row(editor, todo), link) == [other["id"]]


async def test_close_sprint_says_the_versions_it_moved(api: Api, world: World) -> None:
    editor = world.editor
    sprints, _, _, _, sprint, todo, _ = await _board(world)
    other = await create_row(editor, sprints, "Backlog")
    read = {row["id"]: (await get_row(editor, row))["version"] for row in (sprint, todo, other)}
    async with connect((await api.token(editor))[1]["token"]) as client:
        closed = await ok(client, "close_sprint", row_id=sprint["id"], into_id=other["id"])
        moved = {row["id"]: row for row in closed.data["related_rows"]}
        assert {key: row["previous_version"] for key, row in moved.items()} == read
        for row_id, row in moved.items():
            assert f"{row_id} (version {row['previous_version']} before" in closed.text
            await ok(client, "update_row", row_id=row_id, base_version=row["version"], title="Next")


async def test_close_sprint_lists_only_the_rows_whose_version_moved(api: Api, world: World) -> None:
    editor = world.editor
    sprints, phase, _, _, sprint, _, _ = await _board(world)
    running = next(o["id"] for o in phase["config"]["options"] if o["group"] == "in_progress")
    # Already running: taking the tasks changes nothing in it.
    other = await create_row(editor, sprints, "Backlog", values={phase["id"]: running})
    async with connect((await api.token(editor))[1]["token"]) as client:
        closed = await ok(client, "close_sprint", row_id=sprint["id"], into_id=other["id"])
    assert other["id"] not in [str(row["id"]) for row in closed.data["related_rows"]]
    assert "\nRow versions; " in closed.text
    assert "Two-way" not in closed.text


async def test_only_a_row_with_tasks_is_closed_by_who_edits_it(world: World) -> None:
    _, _, _, _, sprint, todo, _ = await _board(world)
    url = "/database-rows/{}/carry-over"
    assert (await world.viewer.client.post(url.format(sprint["id"]), json={})).status_code in (
        403,
        404,
    )
    preview = await world.editor.client.get(url.format(todo["id"]))
    assert preview.json()["available"] is False
    refused = await world.editor.client.post(url.format(todo["id"]), json={})
    assert refused.status_code == 422
    same = await world.editor.client.post(url.format(sprint["id"]), json={"into_id": sprint["id"]})
    assert same.status_code == 422
