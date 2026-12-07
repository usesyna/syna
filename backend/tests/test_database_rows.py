"""Database rows: values, concurrency, order, lifecycle, bulk changes, relations and rollups."""

import asyncio
import itertools
import time
import tracemalloc
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import change_history, events
from syna.crypto import decrypt, encrypt
from syna.databases import compute
from syna.databases import rows as rows_service
from syna.events import Event
from syna.pages.models import UndoCheckpoint

from .conftest import World, wait_until_blocked
from .database_support import (
    add_property,
    create_database,
    create_row,
    get_row,
    option_id,
    run_query,
    titles,
    update_row,
)

# --- Values and concurrency -------------------------------------------------


async def test_rows_are_pages_with_a_body(world: World) -> None:
    database = await create_database(world.editor, world.general)
    row = await create_row(world.editor, database, "Write the spec")

    page = (await world.editor.client.get(f"/pages/{row['id']}")).json()
    assert (page["kind"], page["parent_id"], page["level_rank"]) == ("row", database["id"], 10)
    assert page["breadcrumbs"] == [{"id": database["id"], "title": "Tasks", "icon": None}]

    written = await world.editor.client.put(
        f"/pages/{row['id']}/content", json={"base_version": 0, "text": "First line\nSecond"}
    )
    assert written.status_code == 200
    assert written.json()["text"] == "First line\nSecond"
    assert written.json()["content"]["type"] == "doc"


async def test_updates_check_the_version_the_caller_read(world: World) -> None:
    database = await create_database(world.editor, world.general)
    notes = await add_property(world.editor, database, "Notes", "text")
    row = await create_row(world.editor, database, "Row")
    url = f"/database-rows/{row['id']}"

    first = await world.editor.client.patch(
        url, json={"base_version": 0, "values": {notes["id"]: "mine"}}
    )
    assert first.json()["version"] == 1
    assert first.json()["previous"] == {
        key: row[key] for key in ("version", "updated_at", "level_rank", "position")
    }
    assert first.json()["updated_at"] != row["updated_at"]
    stale = await world.admin.client.patch(
        url, json={"base_version": 0, "values": {notes["id"]: "theirs"}}
    )
    assert stale.status_code == 409
    assert "now at version 1" in stale.json()["detail"]
    assert (await get_row(world.editor, row))["values"][notes["id"]] == "mine"

    renamed = await world.admin.client.patch(
        url, json={"base_version": 1, "title": "Renamed", "icon": "🔥"}
    )
    body = renamed.json()
    assert (body["title"], body["icon"], body["version"]) == ("Renamed", "🔥", 2)
    assert body["updated_by_id"] == str(world.admin.id)
    cleared = await world.admin.client.patch(
        url, json={"base_version": 2, "values": {notes["id"]: None}}
    )
    assert cleared.json()["values"][notes["id"]] is None
    # Nothing changes: the version stays.
    same = await world.admin.client.patch(url, json={"base_version": 3, "values": {}})
    assert same.json()["version"] == 3


async def test_renaming_a_row_through_its_page_moves_its_version_on(world: World) -> None:
    database = await create_database(world.editor, world.general)
    notes = await add_property(world.editor, database, "Notes", "text")
    row = await create_row(world.editor, database, "Row")
    url = f"/database-rows/{row['id']}"

    renamed = await world.admin.client.patch(f"/pages/{row['id']}", json={"title": "Renamed"})
    assert renamed.status_code == 200, renamed.text
    same = await world.admin.client.patch(f"/pages/{row['id']}", json={"title": "Renamed"})
    assert same.status_code == 200, same.text
    icon = await world.admin.client.patch(f"/pages/{row['id']}", json={"icon": "🔥"})
    assert icon.status_code == 200, icon.text

    # A new title moved the version on, once; an icon or the same title did not.
    assert (await get_row(world.editor, row))["version"] == 1
    stale = await world.editor.client.patch(
        url, json={"base_version": 0, "values": {notes["id"]: "mine"}}
    )
    assert stale.status_code == 409
    assert "now at version 1" in stale.json()["detail"]


async def test_row_updates_emit_events_with_their_values(world: World) -> None:
    database = await create_database(world.editor, world.general)
    notes = await add_property(world.editor, database, "Notes", "text")
    row = await create_row(world.editor, database, "Row")
    seen: list[Event] = []

    async def record(_: AsyncSession, event: Event) -> None:
        seen.append(event)

    events.subscribe(record, actions={"database_row.update"})
    try:
        await update_row(world.editor, row, {notes["id"]: "hello"}, title="Renamed")
    finally:
        events.unsubscribe(record)

    assert len(seen) == 1
    assert seen[0].payload["values"] == {notes["id"]: "hello"}
    assert seen[0].payload["title"] == "Renamed"
    assert seen[0].payload["version"] == 1
    assert seen[0].metadata["database_id"] == database["id"]


async def test_viewers_read_rows_but_never_write(world: World) -> None:
    database = await create_database(world.owner, world.general, level_rank=0)
    row = await create_row(world.owner, database, "Public")
    viewer = world.viewer.client

    assert (await viewer.get(f"/database-rows/{row['id']}")).json()["role"] == "viewer"
    assert (await viewer.post(f"/databases/{database['id']}/query", json={})).status_code == 200
    for response in (
        await viewer.post(f"/databases/{database['id']}/rows", json={"title": "x"}),
        await viewer.patch(f"/database-rows/{row['id']}", json={"base_version": 0, "title": "x"}),
        await viewer.delete(f"/database-rows/{row['id']}"),
        await viewer.post(f"/database-rows/{row['id']}/duplicate"),
        await viewer.post(
            f"/databases/{database['id']}/properties", json={"name": "x", "type": "text"}
        ),
        await viewer.post(
            f"/databases/{database['id']}/rows/bulk-trash", json={"row_ids": [row["id"]]}
        ),
        await viewer.post(f"/databases/{database['id']}/views", json={"name": "Mine"}),
    ):
        assert response.status_code == 403, response.text


# --- Order, duplication, templates ------------------------------------------


async def test_manual_order(world: World) -> None:
    database = await create_database(world.editor, world.general)
    a = await create_row(world.editor, database, "A")
    b = await create_row(world.editor, database, "B")
    c = await create_row(world.editor, database, "C")
    await create_row(world.editor, database, "First", before_id=a["id"])

    assert await titles(world.editor, database) == ["First", "A", "B", "C"]
    moved = await world.editor.client.post(
        f"/database-rows/{c['id']}/move", json={"before_id": a["id"]}
    )
    assert moved.status_code == 200
    await world.editor.client.post(f"/database-rows/{a['id']}/move", json={"after_id": b["id"]})
    assert await titles(world.editor, database) == ["First", "C", "B", "A"]
    # Many moves into the same gap keep the order exact.
    for _ in range(60):
        await world.editor.client.post(
            f"/database-rows/{b['id']}/move", json={"before_id": a["id"]}
        )
        await world.editor.client.post(
            f"/database-rows/{a['id']}/move", json={"before_id": b["id"]}
        )
    assert await titles(world.editor, database) == ["First", "C", "A", "B"]
    elsewhere = await create_database(world.editor, world.general, "Other")
    stranger = await create_row(world.editor, elsewhere, "X")
    refused = await world.editor.client.post(
        f"/database-rows/{a['id']}/move", json={"before_id": stranger["id"]}
    )
    assert refused.status_code == 404


async def test_duplicate_copies_values_and_body_after_the_original(world: World) -> None:
    database = await create_database(world.editor, world.general)
    tags = await add_property(
        world.editor, database, "Tags", "multi_select", options=[{"name": "a"}]
    )
    original = await create_row(world.editor, database, "Spec", values={tags["id"]: ["a"]})
    await create_row(world.editor, database, "Next")
    await world.editor.client.put(
        f"/pages/{original['id']}/content", json={"base_version": 0, "text": "Body text"}
    )

    response = await world.editor.client.post(f"/database-rows/{original['id']}/duplicate")
    assert response.status_code == 201
    copy = response.json()
    assert (copy["title"], copy["values"][tags["id"]]) == ("Spec", [option_id(tags, "a")])
    assert copy["number"] == 3
    assert await titles(world.editor, database) == ["Spec", "Spec", "Next"]
    content = (await world.editor.client.get(f"/pages/{copy['id']}/content")).json()
    assert content["text"] == "Body text"


async def test_duplicate_keeps_the_width_of_the_page(world: World) -> None:
    database = await create_database(world.editor, world.general)
    original = await create_row(world.editor, database, "Spec")
    await world.editor.client.patch(f"/pages/{original['id']}", json={"full_width": False})

    copy = (await world.editor.client.post(f"/database-rows/{original['id']}/duplicate")).json()
    assert (await world.editor.client.get(f"/pages/{copy['id']}")).json()["full_width"] is False
    fresh = await create_row(world.editor, database, "Fresh")
    assert (await world.editor.client.get(f"/pages/{fresh['id']}")).json()["full_width"] is True


async def test_templates_give_defaults_for_new_rows(world: World) -> None:
    database = await create_database(world.editor, world.general)
    priority = await add_property(
        world.editor, database, "Priority", "select", options=[{"name": "High"}, {"name": "Low"}]
    )
    response = await world.editor.client.post(
        f"/databases/{database['id']}/templates",
        json={
            "name": "Bug",
            "title": "Bug: ",
            "icon": "🐞",
            "values": {"Priority": "High"},
            "body": "Steps to reproduce\nExpected",
        },
    )
    assert response.status_code == 201
    template = response.json()
    assert template["values"] == {priority["id"]: option_id(priority, "High")}

    row = await create_row(world.editor, database, "", template_id=template["id"])
    assert (row["title"], row["icon"]) == ("Bug:", "🐞")
    assert row["values"][priority["id"]] == option_id(priority, "High")
    content = (await world.editor.client.get(f"/pages/{row['id']}/content")).json()
    assert content["text"] == "Steps to reproduce\nExpected"
    overridden = await create_row(
        world.editor, database, "Crash", template_id=template["id"], values={"Priority": "Low"}
    )
    assert overridden["values"][priority["id"]] == option_id(priority, "Low")

    detail = (await world.editor.client.get(f"/databases/{database['id']}")).json()
    assert [t["name"] for t in detail["templates"]] == ["Bug"]
    renamed = await world.editor.client.patch(
        f"/database-templates/{template['id']}", json={"name": "Defect"}
    )
    assert renamed.json()["name"] == "Defect"
    assert (
        await world.editor.client.delete(f"/database-templates/{template['id']}")
    ).status_code == 204


# --- Lifecycle --------------------------------------------------------------


async def test_rows_follow_the_page_trash(world: World) -> None:
    database = await create_database(world.editor, world.general)
    row = await create_row(world.editor, database, "Row")
    other = await create_row(world.editor, database, "Other")

    assert (await world.editor.client.delete(f"/database-rows/{row['id']}")).status_code == 204
    assert await titles(world.editor, database) == ["Other"]
    trash = (await world.editor.client.get(f"/projects/{world.general}/trash")).json()
    assert [(item["title"], item["kind"]) for item in trash] == [("Row", "row")]
    stale = await world.editor.client.patch(
        f"/database-rows/{row['id']}", json={"base_version": 0, "title": "x"}
    )
    assert stale.status_code == 409

    restored = await world.editor.client.post(f"/database-rows/{row['id']}/restore")
    assert restored.status_code == 200
    assert await titles(world.editor, database) == ["Row", "Other"]

    # Trashing the database trashes its rows; a row cannot come back without it.
    await world.editor.client.delete(f"/pages/{database['id']}")
    assert (
        await world.editor.client.post(f"/databases/{database['id']}/query", json={})
    ).status_code == 409
    refused = await world.editor.client.post(f"/database-rows/{other['id']}/restore")
    assert refused.status_code == 409
    await world.editor.client.post(f"/pages/{database['id']}/restore")
    assert await titles(world.editor, database) == ["Row", "Other"]

    await world.editor.client.delete(f"/database-rows/{row['id']}")
    assert (await world.editor.client.post(f"/database-rows/{row['id']}/purge")).status_code == 403
    assert (await world.admin.client.post(f"/database-rows/{row['id']}/purge")).status_code == 204
    assert (await world.admin.client.get(f"/database-rows/{row['id']}")).status_code == 404


async def test_bulk_update_and_bulk_trash(world: World, api) -> None:
    database = await create_database(world.editor, world.general)
    done = await add_property(world.editor, database, "Done", "checkbox")
    rows = [await create_row(world.editor, database, f"R{i}") for i in range(4)]
    url = f"/databases/{database['id']}/rows"

    updated = await world.editor.client.post(
        f"{url}/bulk-update",
        json={"row_ids": [r["id"] for r in rows[:3]], "values": {done["id"]: True}},
    )
    assert len(updated.json()["row_ids"]) == 3
    checked = await run_query(
        world.editor,
        database,
        filter={"property": done["id"], "operator": "equals", "value": True},
    )
    assert checked["total"] == 3
    assert {row["version"] for row in checked["rows"]} == {1}

    trashed = await world.editor.client.post(
        f"{url}/bulk-trash", json={"row_ids": [rows[0]["id"], rows[3]["id"]]}
    )
    assert len(trashed.json()["row_ids"]) == 2
    assert await titles(world.editor, database) == ["R1", "R2"]
    # One row out of reach fails the whole request without a trace.
    elsewhere = await create_row(world.editor, await create_database(world.editor, world.general))
    refused = await world.editor.client.post(
        f"{url}/bulk-trash", json={"row_ids": [rows[1]["id"], elsewhere["id"]]}
    )
    assert refused.status_code == 404
    assert await titles(world.editor, database) == ["R1", "R2"]
    titles_ = await world.editor.client.post(
        f"{url}/bulk-update", json={"row_ids": [rows[1]["id"]], "values": {"Name": "x"}}
    )
    assert titles_.status_code == 422

    actions = [event["action"] for event in await api.audit(world.owner, world.acme)]
    assert {"database_row.bulk_update", "database_row.bulk_trash"} <= set(actions)


def trash_condition(row: dict) -> dict:
    return {
        f"expected_{key}": row[key] for key in ("version", "updated_at", "level_rank", "position")
    }


@pytest.mark.parametrize("change", ["cell", "body", "child", "hidden_child", "none"])
async def test_conditional_trash_preserves_changed_rows_and_children(world: World, change) -> None:
    database = await create_database(world.owner, world.general)
    row = await create_row(world.editor, database, "Appended")
    url = f"/database-rows/{row['id']}"
    child_id = None
    if change == "cell":
        assert (
            await world.owner.client.patch(url, json={"base_version": 0, "title": "Edited"})
        ).status_code == 200
    elif change == "body":
        assert (
            await world.owner.client.put(
                f"/pages/{row['id']}/content", json={"base_version": 0, "text": "Edited"}
            )
        ).status_code == 200
    elif change in ("child", "hidden_child"):
        child = await world.owner.client.post(
            f"/projects/{world.general}/pages",
            json={
                "title": "Descendant",
                "parent_id": row["id"],
                "level_rank": 20 if change == "hidden_child" else row["level_rank"],
            },
        )
        assert child.status_code == 201, child.text
        child_id = child.json()["id"]
        current = await get_row(world.editor, row)
        assert trash_condition(current) == trash_condition(row)
        if change == "hidden_child":
            assert (await world.editor.client.get(f"/pages/{child_id}")).status_code == 404

    refused = await world.editor.client.delete(url, params={"expected_version": row["version"]})
    assert refused.status_code == 422
    result = await world.editor.client.delete(url, params=trash_condition(row))
    if change == "none":
        assert result.status_code == 204, result.text
        restored = await world.editor.client.post(f"{url}/restore")
        assert restored.status_code == 200
        assert trash_condition(restored.json()) == trash_condition(row)
        assert (
            await world.editor.client.delete(url, params=trash_condition(row))
        ).status_code == 204
    else:
        assert result.status_code == 409, result.text
        assert result.json()["detail"] == "The row changed and could not be moved to the trash"
        assert (await get_row(world.editor, row))["trashed_at"] is None
        if child_id:
            child = await world.owner.client.get(f"/pages/{child_id}")
            assert child.json()["trashed_at"] is None


async def test_conditional_trash_waits_for_concurrent_child_creation(world: World) -> None:
    database = await create_database(world.editor, world.general)
    row = await create_row(world.editor, database, "Appended")
    inserted = asyncio.Event()
    finish = asyncio.Event()

    async def hold_child(_: AsyncSession, event: Event) -> None:
        if str(event.metadata.get("parent_id")) == row["id"]:
            inserted.set()
            await finish.wait()

    events.subscribe(hold_child, actions={"page.create"})
    creating = asyncio.create_task(
        world.owner.client.post(
            f"/projects/{world.general}/pages",
            json={"title": "Concurrent child", "parent_id": row["id"]},
        )
    )
    try:
        await asyncio.wait_for(inserted.wait(), timeout=5)
        trashing = asyncio.create_task(
            world.editor.client.delete(f"/database-rows/{row['id']}", params=trash_condition(row))
        )
        await wait_until_blocked(trashing)
    finally:
        finish.set()
        events.unsubscribe(hold_child)
        child = await creating

    assert child.status_code == 201, child.text
    result = await trashing
    assert result.status_code == 409, result.text
    stored = await world.owner.client.get(f"/pages/{child.json()['id']}")
    assert stored.json()["trashed_at"] is None


@pytest.mark.parametrize("bulk", [False, True])
async def test_conditional_restore_checks_the_original_trash_under_the_tree_lock(
    world: World, bulk: bool
) -> None:
    database = await create_database(world.editor, world.general)
    row = await create_row(world.editor, database, "Appended")
    url = f"/database-rows/{row['id']}"
    undo = await world.editor.client.delete(url, params=trash_condition(row))
    assert undo.status_code == 204, undo.text
    timestamp = undo.headers["X-Trashed-At"]

    async def redo():
        if bulk:
            return await world.editor.client.post(
                f"/databases/{database['id']}/rows/bulk-restore",
                json={"row_ids": [row["id"]], "expected_trashed_at": {row["id"]: timestamp}},
            )
        return await world.editor.client.post(
            f"{url}/restore", params={"expected_trashed_at": timestamp}
        )

    assert (await redo()).status_code == 200
    await world.admin.client.patch(url, json={"base_version": row["version"], "title": "Edited"})
    trashed = asyncio.Event()
    finish = asyncio.Event()

    async def hold_trash(_: AsyncSession, event: Event) -> None:
        if str(event.target_id) == row["id"]:
            trashed.set()
            await finish.wait()

    events.subscribe(hold_trash, actions={"page.trash"})
    second_trash = asyncio.create_task(world.admin.client.delete(url))
    try:
        await asyncio.wait_for(trashed.wait(), timeout=5)
        pending = asyncio.create_task(redo())
        await wait_until_blocked(pending)
        assert not pending.done()
    finally:
        finish.set()
        events.unsubscribe(hold_trash)
        assert (await second_trash).status_code == 204
    refused = await pending
    assert refused.status_code == 404, refused.text
    current = await get_row(world.editor, row)
    assert current["trashed_at"] is not None
    assert current["title"] == "Edited"


async def test_bulk_restore(world: World, api) -> None:
    database = await create_database(world.editor, world.general)
    rows = [await create_row(world.editor, database, f"R{i}") for i in range(4)]
    url = f"/databases/{database['id']}/rows"
    ids = [row["id"] for row in rows]
    assert (
        await world.editor.client.post(f"{url}/bulk-trash", json={"row_ids": ids[:3]})
    ).status_code == 200
    assert await titles(world.editor, database) == ["R3"]

    # A row that is not in the trash, or out of reach, fails the whole request without a trace.
    elsewhere = await create_row(world.editor, await create_database(world.editor, world.general))
    for refused_ids in ([ids[0], ids[3]], [ids[0], elsewhere["id"]]):
        refused = await world.editor.client.post(
            f"{url}/bulk-restore", json={"row_ids": refused_ids}
        )
        assert refused.status_code == 404
        assert refused.json()["code"] == "database_row.not_found"
    assert await titles(world.editor, database) == ["R3"]
    # Viewers cannot restore, and an empty or oversized list is not a request.
    viewer = await world.viewer.client.post(f"{url}/bulk-restore", json={"row_ids": ids[:1]})
    assert viewer.status_code in (403, 404)
    assert (
        await world.editor.client.post(f"{url}/bulk-restore", json={"row_ids": []})
    ).status_code == 422

    restored = await world.editor.client.post(f"{url}/bulk-restore", json={"row_ids": ids[:2]})
    assert restored.status_code == 200, restored.text
    assert sorted(restored.json()["row_ids"]) == sorted(ids[:2])
    assert await titles(world.editor, database) == ["R0", "R1", "R3"]
    # Restoring again is refused: those rows are no longer in the trash.
    again = await world.editor.client.post(f"{url}/bulk-restore", json={"row_ids": ids[:2]})
    assert again.status_code == 404

    actions = [event["action"] for event in await api.audit(world.owner, world.acme)]
    assert "database_row.bulk_restore" in actions

    # A database in the trash must be restored first.
    await world.editor.client.post(f"{url}/bulk-trash", json={"row_ids": ids[:1]})
    await world.editor.client.delete(f"/pages/{database['id']}")
    blocked = await world.editor.client.post(f"{url}/bulk-restore", json={"row_ids": ids[:1]})
    assert blocked.status_code == 409


async def test_bulk_restore_never_touches_rows_the_caller_cannot_read(world: World) -> None:
    database = await create_database(world.owner, world.general, level_rank=0)
    public = await create_row(world.owner, database, "Public")
    secret = await create_row(world.owner, database, "Secret")
    raised = await world.owner.client.put(f"/pages/{secret['id']}/level", json={"level_rank": 20})
    assert raised.status_code == 200
    url = f"/databases/{database['id']}/rows"
    await world.owner.client.post(
        f"{url}/bulk-trash", json={"row_ids": [public["id"], secret["id"]]}
    )

    # The editor (clearance 10) gets the same answer for a hidden row as for one that is not there.
    hidden = await world.editor.client.post(
        f"{url}/bulk-restore", json={"row_ids": [public["id"], secret["id"]]}
    )
    missing = await world.editor.client.post(
        f"{url}/bulk-restore", json={"row_ids": [public["id"], str(uuid.uuid4())]}
    )
    assert (hidden.status_code, hidden.json()) == (missing.status_code, missing.json())
    assert hidden.status_code == 404
    assert await titles(world.owner, database) == []
    ok = await world.editor.client.post(f"{url}/bulk-restore", json={"row_ids": [public["id"]]})
    assert ok.status_code == 200
    assert await titles(world.owner, database) == ["Public"]


async def test_plain_text_of_a_row(world: World, db: AsyncSession) -> None:
    database = await create_database(world.editor, world.general)
    await add_property(world.editor, database, "Estimate", "number")
    await add_property(world.editor, database, "Due", "date")
    await add_property(world.editor, database, "Done", "checkbox")
    await add_property(world.editor, database, "Empty", "text")
    await add_property(
        world.editor, database, "Double", "formula", expression='prop("Estimate") * 2'
    )
    row = await create_row(
        world.editor,
        database,
        "Ship it",
        values={"Estimate": 3, "Due": {"start": "2026-11-17", "end": "2026-11-20"}, "Done": True},
    )

    expected = "Ship it\nEstimate: 3\nDue: 2026-11-17 → 2026-11-20\nDone: Yes\nDouble: 6"
    response = await world.editor.client.get(f"/database-rows/{row['id']}/text")
    assert response.json()["text"] == expected
    import uuid

    assert await rows_service.row_text(db, uuid.UUID(row["id"])) == expected


# --- Relations --------------------------------------------------------------


async def two_databases(world: World) -> tuple[dict, dict, dict, dict]:
    projects = await create_database(world.editor, world.general, "Projects")
    tasks = await create_database(world.editor, world.general, "Tasks")
    relation = await add_property(
        world.editor,
        tasks,
        "Project",
        "relation",
        database_id=projects["id"],
        two_way=True,
        related_property_name="Tasks",
    )
    detail = (await world.editor.client.get(f"/databases/{projects['id']}")).json()
    partner = next(p for p in detail["properties"] if p["name"] == "Tasks")
    return projects, tasks, relation, partner


async def test_two_way_relations_stay_consistent(world: World) -> None:
    projects, tasks, relation, partner = await two_databases(world)
    assert relation["config"]["related_property_id"] == partner["id"]
    assert partner["config"] == {
        "database_id": tasks["id"],
        "two_way": True,
        "related_property_id": relation["id"],
    }
    alpha = await create_row(world.editor, projects, "Alpha")
    beta = await create_row(world.editor, projects, "Beta")
    task = await create_row(world.editor, tasks, "Design", values={relation["id"]: [alpha["id"]]})

    assert task["values"][relation["id"]] == [{"id": alpha["id"], "title": "Alpha", "icon": None}]
    alpha_tasks = (await get_row(world.editor, alpha))["values"][partner["id"]]
    assert [item["title"] for item in alpha_tasks] == ["Design"]

    await update_row(world.editor, task, {relation["id"]: [beta["id"]]})
    assert (await get_row(world.editor, alpha))["values"][partner["id"]] == []
    assert [i["title"] for i in (await get_row(world.editor, beta))["values"][partner["id"]]] == [
        "Design"
    ]
    # And from the other side.
    await update_row(world.editor, alpha, {partner["id"]: [task["id"]]})
    linked = (await get_row(world.editor, task))["values"][relation["id"]]
    assert sorted(item["title"] for item in linked) == ["Alpha", "Beta"]

    # Deleting one side leaves the other one-way.
    await world.editor.client.delete(f"/databases/{tasks['id']}/properties/{relation['id']}")
    detail = (await world.editor.client.get(f"/databases/{projects['id']}")).json()
    kept = next(p for p in detail["properties"] if p["id"] == partner["id"])
    assert kept["config"]["two_way"] is False
    await update_row(world.editor, alpha, {partner["id"]: []})
    await world.editor.client.post(f"/databases/{tasks['id']}/properties/{relation['id']}/restore")
    restored = (await get_row(world.editor, task))["values"][relation["id"]]
    assert sorted(item["title"] for item in restored) == ["Alpha", "Beta"]


async def test_a_request_chosen_to_end_a_deadlock_answers_a_retryable_conflict(
    world: World, db: AsyncSession
) -> None:
    projects, tasks, relation, _ = await two_databases(world)
    alpha = await create_row(world.editor, projects, "Alpha")
    task = await create_row(world.editor, tasks, "Task")
    # Give the API transaction time to detect the cycle and become its victim.
    await db.execute(text("SET LOCAL deadlock_timeout = '10s'"))
    # Another transaction holds the related row, as a type change of the other side does.
    await db.execute(
        text("SELECT 1 FROM database_rows WHERE id = :id FOR UPDATE"), {"id": alpha["id"]}
    )

    linking = asyncio.create_task(
        world.editor.client.patch(
            f"/database-rows/{task['id']}",
            json={"base_version": 0, "values": {relation["id"]: [alpha["id"]]}},
        )
    )
    await wait_until_blocked(linking)
    assert not linking.done()
    # ... and then waits for the database of the row being written: a deadlock.
    await db.execute(text("SELECT 1 FROM databases WHERE id = :id FOR UPDATE"), {"id": tasks["id"]})
    response = await linking
    await db.rollback()

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "database.conflict"
    assert (await get_row(world.editor, task))["version"] == 0


async def test_relations_only_point_to_rows_of_the_related_database(world: World) -> None:
    projects, tasks, relation, _ = await two_databases(world)
    wrong = await create_row(world.editor, tasks, "Not a project")

    response = await world.editor.client.post(
        f"/databases/{tasks['id']}/rows",
        json={"title": "x", "values": {relation["id"]: [wrong["id"]]}},
    )
    assert response.status_code == 422
    other_workspace = await create_database(world.outsider, world.other_general, "Theirs")
    cross = await world.outsider.client.post(
        f"/databases/{other_workspace['id']}/properties",
        json={"name": "Link", "type": "relation", "config": {"database_id": projects["id"]}},
    )
    assert cross.status_code == 422


async def test_a_self_relation_can_be_two_way(world: World) -> None:
    database = await create_database(world.editor, world.general, "People")
    parent = await add_property(
        world.editor,
        database,
        "Parent",
        "relation",
        database_id=database["id"],
        two_way=True,
        related_property_name="Children",
    )
    mum = await create_row(world.editor, database, "Mum")
    kid = await create_row(world.editor, database, "Kid", values={parent["id"]: [mum["id"]]})

    children_id = parent["config"]["related_property_id"]
    assert [i["title"] for i in (await get_row(world.editor, mum))["values"][children_id]] == [
        "Kid"
    ]
    assert (await get_row(world.editor, kid))["values"][parent["id"]][0]["title"] == "Mum"


# --- Rollups ----------------------------------------------------------------


@pytest.fixture
async def rollup_setup(world: World) -> dict:
    projects, tasks, relation, partner = await two_databases(world)
    hours = await add_property(world.editor, tasks, "Hours", "number")
    due = await add_property(world.editor, tasks, "Due", "date")
    done = await add_property(world.editor, tasks, "Done", "checkbox")
    tags = await add_property(
        world.editor, tasks, "Tags", "multi_select", options=[{"name": "a"}, {"name": "b"}]
    )
    alpha = await create_row(world.editor, projects, "Alpha")
    specs = [
        ("T1", 2, "2026-11-01", True, ["a"]),
        ("T2", 3, "2026-12-01", False, ["a", "b"]),
        ("T3", None, None, True, []),
    ]
    for title, h, d, check, t in specs:
        values = {relation["id"]: [alpha["id"]], done["id"]: check, tags["id"]: t}
        if h is not None:
            values[hours["id"]] = h
        if d is not None:
            values[due["id"]] = d
        await create_row(world.editor, tasks, title, values=values)
    return {
        "projects": projects,
        "tasks": tasks,
        "partner": partner,
        "alpha": alpha,
        "props": {"Hours": hours, "Due": due, "Done": done, "Tags": tags, "Name": {"id": "title"}},
    }


ROLLUPS = [
    ("count", "Name", {"type": "number", "value": 3}),
    ("count_values", "Hours", {"type": "number", "value": 2}),
    ("count_values", "Tags", {"type": "number", "value": 3}),
    ("count_unique", "Tags", {"type": "number", "value": 2}),
    ("sum", "Hours", {"type": "number", "value": 5}),
    ("average", "Hours", {"type": "number", "value": 2.5}),
    ("median", "Hours", {"type": "number", "value": 2.5}),
    ("range", "Hours", {"type": "number", "value": 1}),
    ("count_empty", "Hours", {"type": "number", "value": 1}),
    ("count_not_empty", "Tags", {"type": "number", "value": 2}),
    ("percent_empty", "Hours", {"type": "number", "value": 33.33}),
    ("percent_not_empty", "Tags", {"type": "number", "value": 66.67}),
    ("count_checked", "Done", {"type": "number", "value": 2}),
    ("count_unchecked", "Done", {"type": "number", "value": 1}),
    ("percent_unchecked", "Done", {"type": "number", "value": 33.33}),
    ("date_range", "Due", {"type": "text", "value": "2026-11-01 -> 2026-12-01"}),
    ("show_unique", "Tags", {"type": "list", "value": ["a", "b"]}),
    ("min", "Hours", {"type": "number", "value": 2}),
    ("max", "Hours", {"type": "number", "value": 3}),
    ("earliest", "Due", {"type": "date", "value": "2026-11-01"}),
    ("latest", "Due", {"type": "date", "value": "2026-12-01"}),
    ("percent_checked", "Done", {"type": "number", "value": 66.67}),
    ("show_original", "Name", {"type": "list", "value": ["T1", "T2", "T3"]}),
    ("show_original", "Tags", {"type": "list", "value": ["a", "a", "b"]}),
]


@pytest.mark.parametrize(("function", "target", "expected"), ROLLUPS)
async def test_rollups(
    world: World, rollup_setup: dict, function: str, target: str, expected: dict
) -> None:
    prop = await add_property(
        world.editor,
        rollup_setup["projects"],
        "Roll",
        "rollup",
        relation_property_id=rollup_setup["partner"]["id"],
        target_property_id=rollup_setup["props"][target]["id"],
        function=function,
    )

    cell = (await get_row(world.editor, rollup_setup["alpha"]))["values"][prop["id"]]
    assert cell == expected


async def test_rollup_filter_uses_related_properties(world: World, rollup_setup: dict) -> None:
    tasks, projects = rollup_setup["tasks"], rollup_setup["projects"]
    hours, done = (rollup_setup["props"][key]["id"] for key in ("Hours", "Done"))
    stage = await add_property(world.editor, tasks, "Stage", "select", options=[{"name": "Ready"}])
    ratio = await add_property(
        world.editor, tasks, "Ratio", "formula", expression='6 / prop("Hours")'
    )
    rows = (await run_query(world.editor, tasks))["rows"]
    for row in rows:
        if row["title"] != "T3":
            await update_row(world.editor, row, values={stage["id"]: "Ready"})
    tree = {
        "and": [
            {"property": stage["id"], "operator": "equals", "value": "Ready"},
            {"property": hours, "operator": "greater_than", "value": 1},
            {
                "or": [
                    {"property": done, "operator": "equals", "value": True},
                    {"property": ratio["id"], "operator": "greater_than", "value": 2},
                ]
            },
        ]
    }
    prop = await add_property(
        world.editor,
        projects,
        "Selected",
        "rollup",
        relation_property_id=rollup_setup["partner"]["id"],
        target_property_id="title",
        function="show_original",
        filter=tree,
    )
    url = f"/databases/{projects['id']}/properties/{prop['id']}"
    assert prop["config"]["filter"]["and"][0]["value"] == option_id(stage, "Ready")

    async def cell() -> dict:
        return (await get_row(world.editor, rollup_setup["alpha"]))["values"][prop["id"]]

    assert await cell() == {"type": "list", "value": ["T1"]}
    response = await world.editor.client.patch(url, json={"config": {"function": "count"}})
    assert response.status_code == 200
    assert await cell() == {"type": "number", "value": 1}
    for leaf, expected in (
        ({"property": stage["id"], "operator": "is_any_of", "value": ["Ready"]}, 2),
        ({"property": done, "operator": "equals", "value": False}, 1),
        ({"property": hours, "operator": "less_than", "value": 2}, 0),
        ({"property": ratio["id"], "operator": "equals", "value": 3}, 1),
    ):
        response = await world.editor.client.patch(url, json={"config": {"filter": leaf}})
        assert response.status_code == 200
        assert (await cell())["value"] == expected
    assert (
        await world.editor.client.patch(url, json={"config": {"filter": tree}})
    ).status_code == 200
    bad = {"property": done, "operator": "before", "value": "today"}
    assert (
        await world.editor.client.patch(url, json={"config": {"filter": bad}})
    ).status_code == 422
    await world.editor.client.delete(f"/databases/{tasks['id']}/properties/{stage['id']}")
    assert await cell() == {
        "error": "The filter of this rollup reads a property that no longer exists"
    }
    assert (
        await world.editor.client.patch(url, json={"config": {"filter": None}})
    ).status_code == 200
    assert await cell() == {"type": "number", "value": 3}


async def test_rollup_filter_skips_computed_errors(world: World, rollup_setup: dict) -> None:
    broken = await add_property(
        world.editor,
        rollup_setup["tasks"],
        "Broken",
        "formula",
        expression='if(prop("Done"), 1 / 0, 3)',
    )
    prop = await add_property(
        world.editor,
        rollup_setup["projects"],
        "Matching",
        "rollup",
        relation_property_id=rollup_setup["partner"]["id"],
        target_property_id="title",
        function="show_unique",
        filter={"property": broken["id"], "operator": "does_not_equal", "value": 4},
    )
    values = (await get_row(world.editor, rollup_setup["alpha"]))["values"]
    assert values[prop["id"]] == {"type": "list", "value": ["T2"]}


async def test_rollup_filter_errors_are_local_to_the_condition(
    world: World,
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database = await create_database(world.editor, world.general)
    links = await add_property(
        world.editor, database, "Peers", "relation", database_id=database["id"]
    )
    broken = await add_property(world.editor, database, "Broken", "formula", expression="1 / 0")
    row = await create_row(world.editor, database, "Match")
    await update_row(world.editor, row, {links["id"]: [row["id"]]})
    title = {"property": "title", "operator": "equals", "value": "Match"}
    condition = {"property": broken["id"], "operator": "equals", "value": 0}
    roll = await add_property(
        world.editor,
        database,
        "Matching",
        "rollup",
        relation_property_id=links["id"],
        target_property_id="title",
        function="count",
        filter={"or": [condition, title]},
    )
    assert (await get_row(world.editor, row))["values"][roll["id"]]["value"] == 1
    computer = compute.Computer(db, compute.Reader(world.editor.principal))
    row_id = uuid.UUID(row["id"])
    await computer.load_rows([row_id])
    schema = await computer.schema(uuid.UUID(database["id"]))
    with monkeypatch.context() as patch:
        patch.setattr(compute, "MAX_CHAIN", 1)
        limited = await computer.cell(computer.rows[row_id], schema, schema.require(roll["id"]))
    assert limited["error"] == "Too many nested references"
    url = f"/databases/{database['id']}/properties/{roll['id']}"
    cyclic = {**condition, "property": roll["id"]}
    patched = await world.editor.client.patch(
        url, json={"config": {"filter": {"or": [title, cyclic]}}}
    )
    assert patched.status_code == 200
    assert (await get_row(world.editor, row))["values"][roll["id"]]["error"] == "Circular reference"


async def test_rollup_reference_filters_charge_rejected_rows_and_batch_their_reads(
    world: World,
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database = await create_database(world.editor, world.general)
    links = await add_property(
        world.editor, database, "Peers", "relation", database_id=database["id"]
    )
    outer = await create_row(world.editor, database, "Outer")
    items = [await create_row(world.editor, database, title) for title in ("First", "Second")]
    refs = [await create_row(world.editor, database, title) for title in ("A", "B")]
    for item, ref in zip(items, refs, strict=True):
        await update_row(world.editor, item, {links["id"]: [ref["id"]]})
    await update_row(world.editor, outer, {links["id"]: [item["id"] for item in items]})
    operands = [str(uuid.uuid4()), str(uuid.uuid4())]
    prop = await add_property(
        world.editor,
        database,
        "Selected",
        "rollup",
        relation_property_id=links["id"],
        target_property_id="title",
        function="count",
        filter={
            "or": [
                {"property": links["id"], "operator": "contains", "value": operand}
                for operand in operands
            ]
        },
    )
    computer = compute.Computer(db, compute.Reader(world.editor.principal))
    row_id = uuid.UUID(outer["id"])
    await computer.load_rows([row_id])
    schema = await computer.schema(uuid.UUID(database["id"]))
    loaded = []
    load_rows = computer.load_rows

    async def record_load(ids):
        missing = set(ids) - computer.rows.keys()
        if missing:
            loaded.append(missing)
        await load_rows(ids)

    monkeypatch.setattr(computer, "load_rows", record_load)
    computer.budget = 7  # Two rows, two operands, four membership scans.
    assert (await computer.cell(computer.rows[row_id], schema, schema.require(prop["id"])))[
        "code"
    ] == "too_large"
    assert {uuid.UUID(operand) for operand in operands} in loaded
    assert not set.union(*loaded).intersection(uuid.UUID(ref["id"]) for ref in refs)


async def test_rollup_date_range_tracks_every_filtered_row(
    world: World, db: AsyncSession, rollup_setup: dict
) -> None:
    setup = rollup_setup
    prop = await add_property(
        world.editor,
        setup["projects"],
        "Dates",
        "rollup",
        relation_property_id=setup["partner"]["id"],
        target_property_id=setup["props"]["Due"]["id"],
        function="date_range",
        filter={"property": "title", "operator": "equals", "value": "T1"},
    )
    computer = compute.Computer(db, compute.Reader(world.editor.principal))
    row_id = uuid.UUID(setup["alpha"]["id"])
    await computer.load_rows([row_id])
    schema = await computer.schema(uuid.UUID(setup["projects"]["id"]))
    result = await computer.cell(computer.rows[row_id], schema, schema.require(prop["id"]))
    assert result["value"] == "2026-11-01 -> 2026-11-01"
    used = compute.Used()
    used.take(computer)
    tasks = (await run_query(world.editor, setup["tasks"]))["rows"]
    assert set(used.rows) == {row_id, *(uuid.UUID(task["id"]) for task in tasks)}


async def test_extreme_rollup_values_are_json_safe(world: World) -> None:
    db = await create_database(world.editor, world.general)
    amount = await add_property(
        world.editor, db, "Amount", "formula", expression='toNumber(prop("Name"))'
    )
    links = await add_property(world.editor, db, "Peers", "relation", database_id=db["id"])
    a = await create_row(world.editor, db, "1e308")
    b = await create_row(world.editor, db, "1e308")
    row = await create_row(world.editor, db, values={links["id"]: [a["id"], b["id"]]})
    config = {"relation_property_id": links["id"], "target_property_id": amount["id"]}
    median = await add_property(world.editor, db, "Median", "rollup", function="median", **config)
    span = await add_property(world.editor, db, "Range", "rollup", function="range", **config)
    assert (await get_row(world.editor, row))["values"][median["id"]]["value"] == 1e308
    await update_row(world.editor, b, {}, title="-1e308")
    cells = (await get_row(world.editor, row))["values"]
    assert cells[median["id"]]["value"] == 0
    assert cells[span["id"]] == {"error": "The result is not a valid number"}


async def test_rollup_filter_matches_dates_and_reader_ids(world: World, rollup_setup: dict) -> None:
    tasks, projects = rollup_setup["tasks"], rollup_setup["projects"]
    due = rollup_setup["props"]["Due"]["id"]
    author = await add_property(world.editor, tasks, "Author", "created_by")
    created = await add_property(world.editor, tasks, "Created", "created_time")
    row = next(
        row for row in (await run_query(world.editor, tasks))["rows"] if row["title"] == "T1"
    )
    await update_row(world.editor, row, values={due: {"start": "2026-11-01", "end": "2026-11-15"}})
    roll = await add_property(
        world.editor,
        projects,
        "Selected dates",
        "rollup",
        relation_property_id=rollup_setup["partner"]["id"],
        target_property_id=due,
        function="date_range",
        filter={
            "and": [
                {"property": author["id"], "operator": "equals", "value": "me"},
                {
                    "property": created["id"],
                    "operator": "between",
                    "value": ["yesterday", "tomorrow"],
                },
                {"property": due, "operator": "overlaps", "value": ["2026-11-10", "2026-11-12"]},
            ]
        },
    )
    result = (await get_row(world.editor, rollup_setup["alpha"]))["values"][roll["id"]]
    assert result == {"type": "text", "value": "2026-11-01 -> 2026-11-15"}
    other = (await get_row(world.owner, rollup_setup["alpha"]))["values"][roll["id"]]
    assert other["value"] is None
    response = await world.editor.client.patch(
        f"/databases/{projects['id']}/properties/{roll['id']}",
        json={
            "config": {
                "function": "count",
                "filter": {
                    "property": due,
                    "operator": "between",
                    "value": ["2026-11-10", "2026-11-12"],
                },
            }
        },
    )
    assert response.status_code == 200
    assert (await get_row(world.editor, rollup_setup["alpha"]))["values"][roll["id"]]["value"] == 0


@pytest.mark.parametrize("operator", ["greater_than", "equals"])
async def test_rollup_filter_reports_an_incompatible_conversion(
    world: World, rollup_setup: dict, operator: str
) -> None:
    hours = rollup_setup["props"]["Hours"]["id"]
    prop = await add_property(
        world.editor,
        rollup_setup["projects"],
        "Selected",
        "rollup",
        relation_property_id=rollup_setup["partner"]["id"],
        target_property_id="title",
        function="count",
        filter={"property": hours, "operator": operator, "value": 1},
    )
    url = f"/databases/{rollup_setup['tasks']['id']}/properties/{hours}/convert"
    preview = await world.editor.client.post(url, json={"type": "text", "dry_run": True})
    assert preview.json()["affected_rollups"] == ["Selected"]
    saved = await world.editor.client.post(
        url, json={"type": "text", "preview_token": preview.json()["preview_token"]}
    )
    assert saved.status_code == 200
    cell = (await get_row(world.editor, rollup_setup["alpha"]))["values"][prop["id"]]
    assert cell == {"error": "The filter of this rollup reads a property that changed type"}
    shown = (await world.editor.client.get(f"/databases/{rollup_setup['projects']['id']}")).json()
    roll = next(item for item in shown["properties"] if item["id"] == prop["id"])
    assert roll["config"]["filter"]["needs_repair"] is True
    converted_back = await world.editor.client.post(url, json={"type": "number"})
    assert converted_back.status_code == 200, converted_back.text
    cell = (await get_row(world.editor, rollup_setup["alpha"]))["values"][prop["id"]]
    assert cell == {"error": "The filter of this rollup reads a property that changed type"}


def test_rollup_empty_percentages_and_ignored_values() -> None:
    for fn in ("percent_empty", "percent_not_empty", "percent_unchecked", "percent_checked"):
        assert compute.rollup(fn, []) == (None, 0)
    assert compute.rollup("count_not_empty", [False, 0, [], "", None]) == (2, 0)
    assert compute.rollup("count_unchecked", [True, False, None, "no"]) == (1, 1)
    assert compute.rollup("range", [1, [4, 8], "no"]) == (7, 1)
    with pytest.raises(compute.FormulaError, match="not a valid number"):
        compute.rollup("range", [-1e308, 1e308])
    assert compute.rollup("median", [1, [4, 8], "no"]) == (4, 1)
    assert compute.aggregate("median", [1, [4, 8], "no"]) == 4


async def test_a_rollup_can_sum_a_formula(world: World, rollup_setup: dict) -> None:
    double = await add_property(
        world.editor,
        rollup_setup["tasks"],
        "Double",
        "formula",
        expression='prop("Hours") * 2',
    )
    prop = await add_property(
        world.editor,
        rollup_setup["projects"],
        "Roll",
        "rollup",
        relation_property_id=rollup_setup["partner"]["id"],
        target_property_id=double["id"],
        function="sum",
    )

    cell = (await get_row(world.editor, rollup_setup["alpha"]))["values"][prop["id"]]
    assert cell == {"type": "number", "value": 10}


async def test_formulas_read_related_rows_with_list_functions(
    world: World, rollup_setup: dict
) -> None:
    tasks, projects = rollup_setup["tasks"], rollup_setup["projects"]
    await add_property(world.editor, tasks, "Cost", "formula", expression='prop("Hours") * 10')
    await add_property(world.editor, projects, "Budget", "number")
    expressions = {
        "Done hours": 'prop("Tasks").filter(current.prop("Done")).map(current.prop("Hours")).sum()',
        "Cost": 'sum(map(prop("Tasks"), current.prop("Cost")))',
        "Order": 'prop("Tasks").sort(current.prop("Due")).map(current + index).join(" ")',
        "Tags": 'prop("Tasks").map(current.prop("Tags")).flat().unique()',
        "Missing": 'prop("Tasks").map(current.prop("Nope"))',
        "Loop": 'prop("Tasks").map(current.prop("Back")).sum()',
    }
    props = {
        name: await add_property(world.editor, projects, name, "formula", expression=expression)
        for name, expression in expressions.items()
    }
    # A task formula reading the project formula that reads it back.
    await add_property(
        world.editor,
        tasks,
        "Back",
        "formula",
        expression='prop("Project").map(current.prop("Loop")).sum()',
    )

    values = (await get_row(world.editor, rollup_setup["alpha"]))["values"]
    cells = {name: values[prop["id"]] for name, prop in props.items()}
    assert cells["Done hours"] == {"type": "number", "value": 2}
    assert cells["Cost"] == {"type": "number", "value": 50}
    assert cells["Order"] == {"type": "text", "value": "T10 T21 T32"}
    assert cells["Tags"] == {"type": "list", "value": ["a", "b"]}
    assert cells["Missing"] == {"error": "Unknown property 'Nope' of a related row"}
    assert cells["Loop"]["code"] == "circular_reference"


async def test_formulas_read_related_rows_on_demand_and_across_relations(
    world: World, rollup_setup: dict
) -> None:
    tasks, projects = rollup_setup["tasks"], rollup_setup["projects"]
    owner = await add_property(world.editor, projects, "Owner", "text")
    alpha = rollup_setup["alpha"]
    await update_row(world.editor, alpha, {owner["id"]: "Ada"})
    # Two hops: from a task to its project, then back to the project's tasks.
    hops = await add_property(
        world.editor,
        tasks,
        "Siblings",
        "formula",
        expression='prop("Project").first().prop("Tasks").map(current.prop("Hours")).sum()',
    )
    lead = await add_property(
        world.editor,
        tasks,
        "Lead",
        "formula",
        expression='prop("Project").map(current.prop("Owner")).join("")',
    )
    # Only the branch taken reads related values: no false circular reference.
    first = await add_property(
        world.editor,
        projects,
        "First",
        "formula",
        expression='if(true, 1, prop("Tasks").first().prop("Second"))',
    )
    second = await add_property(
        world.editor,
        tasks,
        "Second",
        "formula",
        expression='prop("Project").first().prop("First")',
    )

    for row in (await run_query(world.editor, tasks))["rows"]:
        values = (await get_row(world.editor, row))["values"]
        assert values[hops["id"]] == {"type": "number", "value": 5}
        assert values[lead["id"]] == {"type": "text", "value": "Ada"}
        assert values[second["id"]] == {"type": "number", "value": 1}
    values = (await get_row(world.editor, alpha))["values"]
    assert values[first["id"]] == {"type": "number", "value": 1}


async def test_related_values_do_not_depend_on_the_order_they_are_read_in(
    world: World, db: AsyncSession, rollup_setup: dict
) -> None:
    tasks, projects = rollup_setup["tasks"], rollup_setup["projects"]
    first = await add_property(
        world.editor, projects, "First", "formula", expression='prop("Tasks").first().prop("V")'
    )
    # The second task reads the project value back: it is not a cycle, the project reads T1.
    v = await add_property(
        world.editor,
        tasks,
        "V",
        "formula",
        expression='if(prop("Name") == "T1", 7, prop("Project").first().prop("First"))',
    )
    rows = {
        row["title"]: uuid.UUID(row["id"]) for row in (await run_query(world.editor, tasks))["rows"]
    }
    cells = [
        (uuid.UUID(rollup_setup["alpha"]["id"]), projects, first),
        (rows["T1"], tasks, v),
        (rows["T2"], tasks, v),
    ]
    for order in itertools.permutations(cells):
        computer = compute.Computer(db, compute.Reader(world.editor.principal))
        await computer.load_rows([row_id for row_id, _, _ in cells])
        for row_id, database, prop in order:
            schema = await computer.schema(uuid.UUID(database["id"]))
            cell = await computer.cell(computer.rows[row_id], schema, schema.require(prop["id"]))
            assert cell == {"type": "number", "value": 7}, order


async def test_a_related_row_past_its_limits_fails_only_formulas_that_read_it(
    world: World, rollup_setup: dict
) -> None:
    tasks, projects = rollup_setup["tasks"], rollup_setup["projects"]
    items = "[" + ",".join(["1"] * 25) + "]"
    heavy = f"{items}.map({items}.map({items}.map(1))).length()"
    await add_property(
        world.editor,
        tasks,
        "V",
        "formula",
        expression=f'if(prop("Name") == "T2", {heavy}, 7)',
    )
    expressions = {
        "First": 'prop("Tasks").first().prop("V")',
        "Second": 'prop("Tasks").at(1).prop("V")',
    }
    props = {
        name: await add_property(world.editor, projects, name, "formula", expression=expression)
        for name, expression in expressions.items()
    }

    values = (await get_row(world.editor, rollup_setup["alpha"]))["values"]
    assert values[props["First"]["id"]] == {"type": "number", "value": 7}
    assert values[props["Second"]["id"]]["code"] == "too_large"


async def test_renaming_a_property_follows_a_relation_to_the_same_database(
    world: World,
) -> None:
    database = await create_database(world.editor, world.general, "Steps")
    other = await create_database(world.editor, world.general, "Elsewhere")
    hours = await add_property(world.editor, database, "Hours", "number")
    # A deleted relation to the same database still counts, for when it is restored...
    up = await add_property(world.editor, database, "Up", "relation", database_id=database["id"])
    above = await add_property(
        world.editor, database, "Above", "formula", expression='prop("Up").first().prop("Hours")'
    )
    removed = await world.editor.client.delete(f"/databases/{database['id']}/properties/{up['id']}")
    assert removed.status_code in (200, 204), removed.text
    # ...unless its name points elsewhere since.
    gone = await add_property(
        world.editor, database, "Link", "relation", database_id=database["id"]
    )
    deleted = await world.editor.client.delete(
        f"/databases/{database['id']}/properties/{gone['id']}"
    )
    assert deleted.status_code in (200, 204), deleted.text
    await add_property(world.editor, database, "Link", "relation", database_id=other["id"])
    elsewhere = await add_property(
        world.editor,
        database,
        "Elsewhere hours",
        "formula",
        expression='prop("Link").first().prop("Hours")',
    )
    parent = await add_property(
        world.editor, database, "Parent", "relation", database_id=database["id"]
    )
    total = await add_property(
        world.editor,
        database,
        "Parent hours",
        "formula",
        expression='prop("Parent").map(current.prop("Hours")).sum() + prop("Hours")',
    )
    top = await create_row(world.editor, database, "Top", values={hours["id"]: 2})
    child = await create_row(
        world.editor, database, "Child", values={hours["id"]: 1, parent["id"]: [top["id"]]}
    )

    response = await world.editor.client.patch(
        f"/databases/{database['id']}/properties/{hours['id']}", json={"name": "Time"}
    )
    assert response.status_code == 200, response.text
    detail = (await world.editor.client.get(f"/databases/{database['id']}")).json()
    expression = next(p for p in detail["properties"] if p["id"] == total["id"])["config"]
    assert expression["expression"] == (
        'prop("Parent").map(current.prop("Time")).sum() + prop("Time")'
    )
    kept = next(p for p in detail["properties"] if p["id"] == elsewhere["id"])["config"]
    assert kept["expression"] == 'prop("Link").first().prop("Hours")'
    restored = await world.editor.client.post(
        f"/databases/{database['id']}/properties/{up['id']}/restore"
    )
    assert restored.status_code == 200, restored.text
    detail = (await world.editor.client.get(f"/databases/{database['id']}")).json()
    followed = next(p for p in detail["properties"] if p["id"] == above["id"])["config"]
    assert followed["expression"] == 'prop("Up").first().prop("Time")'
    assert (await get_row(world.editor, child))["values"][total["id"]] == {
        "type": "number",
        "value": 3,
    }


async def test_renaming_a_property_renames_it_in_formulas_of_related_databases(
    world: World, rollup_setup: dict
) -> None:
    tasks, projects = rollup_setup["tasks"], rollup_setup["projects"]
    hours = rollup_setup["props"]["Hours"]
    await add_property(world.editor, tasks, "Sub", "relation", database_id=tasks["id"])
    # The projects have hours of their own: a project formula reading them is left alone.
    await add_property(world.editor, projects, "Hours", "number")
    expressions = {
        "Total": 'prop("Tasks").map(current.prop("Hours")).sum()',
        "Nested": 'prop("Tasks").first().prop("Sub").map(current.prop("Hours")).sum()',
        "Own": 'prop("Hours")',
    }
    props = {
        name: await add_property(world.editor, projects, name, "formula", expression=expression)
        for name, expression in expressions.items()
    }

    response = await world.editor.client.patch(
        f"/databases/{tasks['id']}/properties/{hours['id']}", json={"name": "Time"}
    )
    assert response.status_code == 200, response.text
    detail = (await world.editor.client.get(f"/databases/{projects['id']}")).json()
    saved = {p["id"]: p["config"].get("expression") for p in detail["properties"]}
    assert [saved[props[name]["id"]] for name in expressions] == [
        'prop("Tasks").map(current.prop("Time")).sum()',
        'prop("Tasks").first().prop("Sub").map(current.prop("Time")).sum()',
        'prop("Hours")',
    ]
    values = (await get_row(world.editor, rollup_setup["alpha"]))["values"]
    assert values[props["Total"]["id"]] == {"type": "number", "value": 5}


async def test_renaming_a_property_renames_it_in_formulas_that_reach_it_through_relations(
    world: World, rollup_setup: dict
) -> None:
    tasks, projects = rollup_setup["tasks"], rollup_setup["projects"]
    hours = rollup_setup["props"]["Hours"]
    # Portfolios relate to projects only: their formulas reach the tasks through them.
    portfolios = await create_database(world.editor, world.general, "Portfolios")
    link = await add_property(
        world.editor, portfolios, "Projects", "relation", database_id=projects["id"]
    )
    await add_property(world.editor, portfolios, "Hours", "number")
    expressions = {
        "Total": 'prop("Projects").map(current.prop("Tasks").map(current.prop("Hours")).sum())'
        ".sum()",
        "Own": 'prop("Hours") + prop("Projects").length()',
    }
    props = {
        name: await add_property(world.editor, portfolios, name, "formula", expression=expression)
        for name, expression in expressions.items()
    }
    row = await create_row(
        world.editor, portfolios, "Main", values={link["id"]: [rollup_setup["alpha"]["id"]]}
    )

    response = await world.editor.client.patch(
        f"/databases/{tasks['id']}/properties/{hours['id']}", json={"name": "Time"}
    )
    assert response.status_code == 200, response.text
    detail = (await world.editor.client.get(f"/databases/{portfolios['id']}")).json()
    saved = {p["id"]: p["config"].get("expression") for p in detail["properties"]}
    assert [saved[props[name]["id"]] for name in expressions] == [
        'prop("Projects").map(current.prop("Tasks").map(current.prop("Time")).sum()).sum()',
        'prop("Hours") + prop("Projects").length()',
    ]
    values = (await get_row(world.editor, row))["values"]
    assert values[props["Total"]["id"]] == {"type": "number", "value": 5}


async def _roll(world: World, setup: dict, expression: str, function: str) -> dict:
    mixed = await add_property(
        world.editor, setup["tasks"], "Mixed", "formula", expression=expression
    )
    prop = await add_property(
        world.editor,
        setup["projects"],
        "Roll",
        "rollup",
        relation_property_id=setup["partner"]["id"],
        target_property_id=mixed["id"],
        function=function,
    )
    return (await get_row(world.editor, setup["alpha"]))["values"][prop["id"]]


@pytest.mark.parametrize(
    ("function", "expression", "expected"),
    [
        ("sum", 'if(prop("Done"), prop("Hours"), "n/a")', {"type": "number", "value": 2}),
        ("average", 'if(prop("Done"), prop("Hours"), "n/a")', {"type": "number", "value": 2}),
        ("max", 'if(prop("Done"), prop("Hours"), "n/a")', {"type": "number", "value": 2}),
        ("min", 'if(prop("Done"), prop("Due"), "n/a")', {"type": "date", "value": "2026-11-01"}),
        ("latest", 'if(prop("Done"), prop("Due"), 1)', {"type": "date", "value": "2026-11-01"}),
        (
            "earliest",
            'if(prop("Done"), prop("Due"), "n/a")',
            {"type": "date", "value": "2026-11-01"},
        ),
        ("percent_checked", 'if(prop("Done"), true, "n/a")', {"type": "number", "value": 100}),
    ],
)
async def test_a_rollup_skips_values_of_the_wrong_type_and_says_so(
    world: World, rollup_setup: dict, function: str, expression: str, expected: dict
) -> None:
    cell = await _roll(world, rollup_setup, expression, function)

    assert cell == {**expected, "ignored": 1}


@pytest.mark.parametrize("function", ["min", "max"])
@pytest.mark.parametrize("order", [1, -1])
def test_min_and_max_pick_their_type_from_the_first_usable_value(function: str, order: int) -> None:
    day = datetime(2026, 11, 1, tzinfo=UTC)
    rows = [["n/a"], [day]][::order]
    value, ignored = compute.rollup(function, rows)
    assert value == day
    assert ignored == 1


def test_min_and_max_follow_the_first_usable_value_when_types_are_mixed() -> None:
    day = datetime(2026, 11, 1, tzinfo=UTC)
    assert compute.rollup("min", [["n/a"], [3.0], [day]]) == (3.0, 2)
    assert compute.rollup("max", [["n/a"], [day], [3.0]]) == (day, 2)


def test_percent_checked_does_not_count_empty_values_as_ignored() -> None:
    assert compute.rollup("percent_checked", [True, "", []]) == (100.0, 0)
    assert compute.rollup("percent_checked", [True, "text", 3]) == (100.0, 2)


async def test_a_rollup_over_empty_formula_results_has_no_marker(
    world: World, rollup_setup: dict
) -> None:
    cell = await _roll(world, rollup_setup, 'if(prop("Done"), true, "")', "percent_checked")

    assert "ignored" not in cell


async def test_a_rollup_with_nothing_ignored_has_no_marker(
    world: World, rollup_setup: dict
) -> None:
    cell = await _roll(world, rollup_setup, 'prop("Hours")', "sum")

    assert cell == {"type": "number", "value": 5}


async def test_a_rollup_of_only_wrong_values_is_empty_not_an_error(
    world: World, rollup_setup: dict
) -> None:
    cell = await _roll(world, rollup_setup, '"text"', "sum")

    assert cell == {"type": "number", "value": 0, "ignored": 3}


async def test_rollup_functions_must_fit_the_target(world: World, rollup_setup: dict) -> None:
    response = await world.editor.client.post(
        f"/databases/{rollup_setup['projects']['id']}/properties",
        json={
            "name": "Bad",
            "type": "rollup",
            "config": {
                "relation_property_id": rollup_setup["partner"]["id"],
                "target_property_id": "title",
                "function": "sum",
            },
        },
    )
    assert response.status_code == 422


async def test_formulas_over_rollups_and_cycles_become_cell_errors(
    world: World, rollup_setup: dict
) -> None:
    projects = rollup_setup["projects"]
    total = await add_property(
        world.editor,
        projects,
        "Total",
        "rollup",
        relation_property_id=rollup_setup["partner"]["id"],
        target_property_id=rollup_setup["props"]["Hours"]["id"],
        function="sum",
    )
    label = await add_property(
        world.editor, projects, "Label", "formula", expression='prop("Name") + ": " + prop("Total")'
    )
    broken = await add_property(world.editor, projects, "Broken", "formula", expression="1 / 0")
    first = await add_property(world.editor, projects, "A", "formula", expression="1")
    second = await add_property(world.editor, projects, "B", "formula", expression='prop("A") + 1')
    # A now reads B, which reads A.
    await world.editor.client.patch(
        f"/databases/{projects['id']}/properties/{first['id']}",
        json={"config": {"expression": 'prop("B") + 1'}},
    )

    values = (await get_row(world.editor, rollup_setup["alpha"]))["values"]
    assert values[total["id"]]["value"] == 5
    assert values[label["id"]] == {"type": "text", "value": "Alpha: 5"}
    assert values[broken["id"]] == {"error": "Division by zero"}
    assert "Circular reference" in values[first["id"]]["error"]
    assert "Circular reference" in values[second["id"]]["error"]


async def test_rollups_that_multiply_end_as_too_large_cells_quickly(
    world: World, db: AsyncSession
) -> None:
    # Twenty rows each related to all twenty, and rollups listing the rollup before them:
    # every level is twenty times larger than the previous one.
    mesh = await create_database(world.editor, world.general, "Mesh")
    links = await add_property(world.editor, mesh, "Links", "relation", database_id=mesh["id"])
    ids = [(await create_row(world.editor, mesh, f"Node {n}"))["id"] for n in range(20)]
    linked = await world.editor.client.post(
        f"/databases/{mesh['id']}/rows/bulk-update",
        json={"row_ids": ids, "values": {links["id"]: ids}},
    )
    assert linked.status_code == 200, linked.text
    levels, target = [], "title"
    for depth in range(1, 9):
        level = await add_property(
            world.editor,
            mesh,
            f"Level {depth}",
            "rollup",
            relation_property_id=links["id"],
            target_property_id=target,
            function="show_original",
        )
        levels.append(level)
        target = level["id"]
    size = await add_property(
        world.editor, mesh, "Size", "formula", expression='length(prop("Level 8"))'
    )

    started = time.monotonic()
    tracemalloc.start()
    try:
        result = await run_query(
            world.editor, mesh, sorts=[{"property": target, "direction": "ascending"}]
        )
        export = await world.editor.client.get(f"/databases/{mesh['id']}/export")
        await rows_service.row_text(db, uuid.UUID(ids[0]))
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()

    assert export.status_code == 200
    assert time.monotonic() - started < 30
    assert peak < 200 * 1024 * 1024
    cells = result["rows"][0]["values"]
    assert len(cells[levels[0]["id"]]["value"]) == 20
    for prop in (*levels[3:], size):
        assert cells[prop["id"]] == {"error": "Too large to compute", "code": "too_large"}


def _text_length(value: object) -> int:
    if isinstance(value, str):
        return len(value)
    if isinstance(value, list):
        return sum(_text_length(item) for item in value)
    if isinstance(value, dict):
        return sum(_text_length(item) for item in value.values())
    return 0


async def test_rollups_of_long_texts_are_charged_by_their_size(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Four rows of 100 characters related to each other: a few elements, much text.
    monkeypatch.setattr(compute, "MAX_OUTPUT", 5_000)
    mesh = await create_database(world.editor, world.general, "Mesh")
    links = await add_property(world.editor, mesh, "Links", "relation", database_id=mesh["id"])
    notes = await add_property(world.editor, mesh, "Notes", "text")
    ids = [
        (await create_row(world.editor, mesh, f"N{n}", values={notes["id"]: str(n) * 100}))["id"]
        for n in range(4)
    ]
    linked = await world.editor.client.post(
        f"/databases/{mesh['id']}/rows/bulk-update",
        json={"row_ids": ids, "values": {links["id"]: ids}},
    )
    assert linked.status_code == 200, linked.text
    levels, target = [], notes["id"]
    for depth in range(1, 4):
        level = await add_property(
            world.editor,
            mesh,
            f"Level {depth}",
            "rollup",
            relation_property_id=links["id"],
            target_property_id=target,
            function="show_original",
        )
        levels.append(level)
        target = level["id"]
    joined = await add_property(
        world.editor, mesh, "Joined", "formula", expression='prop("Level 3") + ""'
    )
    computed = [*levels, joined]

    result = await run_query(
        world.editor, mesh, sorts=[{"property": target, "direction": "ascending"}]
    )
    produced = sum(
        _text_length(row["values"][prop["id"]]) for row in result["rows"] for prop in computed
    )
    assert produced <= 5_000
    # The third level would hold 64 texts of 100 characters in every row.
    for row in result["rows"]:
        assert row["values"][levels[2]["id"]] == {
            "error": "Too large to compute",
            "code": "too_large",
        }
    assert len(result["rows"][0]["values"][levels[0]["id"]]["value"]) == 4

    single = await get_row(world.editor, {"id": ids[0]})
    assert sum(_text_length(single["values"][prop["id"]]) for prop in computed) <= 5_000
    export = await world.editor.client.get(f"/databases/{mesh['id']}/export")
    assert export.status_code == 200
    assert len(export.text) <= 5_000 + 4 * 200
    _, values = await rows_service.row_values(
        db, uuid.UUID(ids[0]), principal=world.editor.principal
    )
    assert sum(len(value) for _, value in values) <= 5_000 + 200


async def test_cycles_through_relations_end_as_errors(world: World) -> None:
    projects, tasks, relation, partner = await two_databases(world)
    alpha = await create_row(world.editor, projects, "Alpha")
    await create_row(world.editor, tasks, "T", values={relation["id"]: [alpha["id"]]})
    up = await add_property(
        world.editor,
        tasks,
        "Up",
        "formula",
        expression="1",
    )
    down = await add_property(
        world.editor,
        projects,
        "Down",
        "rollup",
        relation_property_id=partner["id"],
        target_property_id=up["id"],
        function="sum",
    )
    back = await add_property(
        world.editor,
        tasks,
        "Back",
        "rollup",
        relation_property_id=relation["id"],
        target_property_id=down["id"],
        function="sum",
    )
    await world.editor.client.patch(
        f"/databases/{tasks['id']}/properties/{up['id']}",
        json={"config": {"expression": 'prop("Back")'}},
    )

    response = await world.editor.client.post(f"/databases/{projects['id']}/query", json={})
    assert response.status_code == 200
    cell = response.json()["rows"][0]["values"][down["id"]]
    assert "Circular reference" in cell["error"]
    assert back["type"] == "rollup"


async def test_database_and_row_pages_made_through_the_pages_api_work(world: World) -> None:
    async def page(**fields) -> dict:
        response = await world.editor.client.post(f"/projects/{world.general}/pages", json=fields)
        assert response.status_code == 201, response.text
        return response.json()

    database = await page(title="Loose", kind="database")
    row = await page(title="Orphan", kind="row", parent_id=database["id"])

    detail = (await world.editor.client.get(f"/databases/{database['id']}")).json()
    assert [p["name"] for p in detail["properties"]] == ["Name"]
    notes = await add_property(world.editor, database, "Notes", "text")
    found = await run_query(world.editor, database)
    assert [(r["title"], r["version"], r["number"]) for r in found["rows"]] == [("Orphan", 0, None)]
    updated = await update_row(world.editor, row, {notes["id"]: "now with values"})
    assert (updated["version"], updated["values"][notes["id"]]) == (1, "now with values")
    second = await create_row(world.editor, database, "Second", before_id=row["id"])
    assert await titles(world.editor, database) == ["Second", "Orphan"]
    assert second["number"] == 1
    # A plain page is not a database.
    doc = await page(title="Doc")
    assert (await world.editor.client.get(f"/databases/{doc['id']}")).status_code == 404
    assert (await world.editor.client.get(f"/database-rows/{doc['id']}")).status_code == 404


async def test_formula_check(world: World) -> None:
    database = await create_database(world.editor, world.general)
    await add_property(world.editor, database, "Hours", "number")
    url = f"/databases/{database['id']}/formula/check"

    ok = (await world.editor.client.post(url, json={"expression": 'prop("Hours") * 2'})).json()
    assert ok == {"valid": True, "error": None, "position": None, "references": ["Hours"]}
    broken = (await world.editor.client.post(url, json={"expression": "1 + (2"})).json()
    assert (broken["valid"], broken["error"], broken["position"]) == (False, "Expected ')'", 6)
    unknown = (await world.editor.client.post(url, json={"expression": 'prop("Nope")'})).json()
    assert unknown["error"] == "Unknown property 'Nope'"
    itself = (
        await world.editor.client.post(
            url, json={"expression": 'prop("Hours")', "property_name": "Hours"}
        )
    ).json()
    assert itself["error"] == "A formula cannot read its own property"


async def test_spreadsheet_checks_locked_sources_destinations_and_conflicts(world: World) -> None:
    actor = world.owner
    database = await create_database(actor, world.general)
    number = (await add_property(actor, database, "Points", "number"))["id"]
    source, lowered, safe = [
        await create_row(actor, database, title, level_rank=20, values={number: value})
        for title, value in [("Source", 1), ("Lowered", 2), ("Safe", 3)]
    ]
    url = f"/databases/{database['id']}/rows/spreadsheet"
    origin = {
        "row_id": source["id"],
        "property_id": number,
        "expected_version": 0,
        "expected_value": 1,
        "level_rank": 20,
    }

    def cell(row, key, value):
        return {
            "row_id": row["id"],
            "property_id": key,
            "expected_version": 0,
            "expected_value": row["title"] if key == "title" else row["values"][key],
            "value": value,
            "sources": [0],
        }

    async def fill():
        return await actor.client.post(
            url,
            json={
                "sources": [origin],
                "cells": [
                    cell(lowered, number, 5),
                    cell(source, number, 5),
                    cell(safe, number, 5),
                    cell(safe, "title", "First"),
                    cell(safe, "title", "Second"),
                    {"append_index": 0, "property_id": number, "value": 5, "sources": [0]},
                ],
            },
        )

    changed = asyncio.Event()
    finish = asyncio.Event()

    async def hold_level(_: AsyncSession, event: Event) -> None:
        if str(event.target_id) == lowered["id"]:
            changed.set()
            await finish.wait()

    events.subscribe(hold_level, actions={"page.change_level"})
    lowering = asyncio.create_task(
        actor.client.put(
            f"/pages/{lowered['id']}/level", json={"level_rank": 10, "confirm_lowering": True}
        )
    )
    try:
        await asyncio.wait_for(changed.wait(), timeout=5)
        filling = asyncio.create_task(fill())
        await wait_until_blocked(filling)
        assert not filling.done()
    finally:
        finish.set()
        events.unsubscribe(hold_level)
        changed_level = await lowering
    assert changed_level.status_code == 200, changed_level.text
    result = await filling
    assert result.status_code == 200, result.text
    assert result.json()["skipped"] == [0, 1, 3, 4, 5]
    assert result.json()["created"] == []
    [saved] = result.json()["updated"]
    assert saved["previous_values"] == {number: 3}
    assert saved["row"]["values"][number] == 5
    assert (await get_row(actor, lowered))["values"][number] == 2
    assert (await get_row(actor, source))["values"][number] == 1

    await update_row(actor, source, {number: 9})
    stale = await actor.client.post(
        url,
        json={
            "sources": [origin],
            "cells": [
                {**cell(saved["row"], number, 8), "expected_version": 1},
                {**cell(safe, number, 99), "sources": []},
            ],
        },
    )
    assert stale.json() == {"updated": [], "created": [], "skipped": [0, 1]}


async def test_spreadsheet_confirms_history_and_applies_only_valid_cells(world: World) -> None:
    actor = world.editor
    database = await create_database(actor, world.general)
    number = (await add_property(actor, database, "Points", "number"))["id"]
    row = await create_row(actor, database, values={number: 1})
    await update_row(actor, row, {number: 2})
    url = f"/databases/{database['id']}/rows/spreadsheet"
    change = {"row_id": row["id"], "property_id": number, "value": 3}
    result = await actor.client.post(
        url,
        json={
            "cells": [
                {**change, "expected_version": 0, "expected_value": 1},
                {"append_index": 0, "property_id": number, "value": "invalid"},
                {"append_index": 0, "property_id": "title", "value": "Appended"},
            ]
        },
    )
    assert result.status_code == 200, result.text
    assert result.json()["skipped"] == [0, 1]
    assert result.json()["updated"] == []
    assert [r["title"] for r in result.json()["created"]] == ["Appended"]
    confirmed = await actor.client.post(
        url, json={"cells": [{**change, "expected_version": 1, "expected_value": 2}]}
    )
    [saved] = confirmed.json()["updated"]
    assert saved["previous_values"] == {number: 2}
    assert saved["row"]["values"][number] == 3


async def test_spreadsheet_checks_file_ids_in_order_even_when_names_are_normalized(
    world: World,
) -> None:
    actor = world.editor
    database = await create_database(actor, world.general)
    prop = (await add_property(actor, database, "Files", "files"))["id"]
    row = await create_row(actor, database, "Draft")
    ids = []
    for name in ("draft?.txt", "notes.txt"):
        upload = await actor.client.post(
            f"/projects/{world.general}/attachments",
            files={"file": (name, b"contents", "text/plain")},
            data={"level_rank": str(row["level_rank"])},
        )
        assert upload.status_code == 201, upload.text
        ids.append(upload.json()["id"])
    url = f"/databases/{database['id']}/rows/spreadsheet"
    cell = {"row_id": row["id"], "property_id": prop}

    async def write(version, expected, value):
        response = await actor.client.post(
            url,
            json={
                "cells": [
                    {
                        **cell,
                        "expected_version": version,
                        "expected_value": expected,
                        "value": value,
                    }
                ]
            },
        )
        assert response.status_code == 200, response.text
        return response.json()

    added = await write(row["version"], row["values"].get(prop), ids)
    assert added["skipped"] == []
    [saved] = added["updated"]
    files = saved["row"]["values"][prop]
    assert files[0]["file_name"] == "draft_.txt"
    expected = [{**files[0], "file_name": "draft?.txt"}, files[1]]
    version = saved["row"]["version"]
    assert (await write(version, list(reversed(expected)), []))["skipped"] == [0]
    assert (await write(row["version"], expected, []))["skipped"] == [0]
    removed = await write(version, expected, [ids[1]])
    assert removed["skipped"] == []
    assert removed["updated"][0]["row"]["values"][prop] == [files[1]]


async def test_spreadsheet_checks_clipboard_sources_from_other_databases(world: World) -> None:
    actor = world.owner
    source_db = await create_database(actor, world.general)
    destination_db = await create_database(actor, world.general)
    source = await create_row(actor, source_db, "Internal", level_rank=20)
    public = await create_row(actor, destination_db, "Public")
    internal = await create_row(actor, destination_db, "Internal destination", level_rank=20)

    def copy(row):
        return {
            "row_id": row["id"],
            "property_id": "title",
            "expected_version": 0,
            "expected_value": row["title"],
            "value": source["title"],
            "sources": [0],
        }

    body = {
        "sources": [
            {
                "row_id": source["id"],
                "property_id": "title",
                "expected_version": 0,
                "expected_value": source["title"],
                "level_rank": 20,
            }
        ],
        "cells": [copy(public), copy(internal), copy(source)],
    }
    url = f"/databases/{destination_db['id']}/rows/spreadsheet"
    result = await actor.client.post(url, json=body)
    assert result.status_code == 200, result.text
    assert result.json()["skipped"] == [0, 2]
    assert result.json()["updated"][0]["previous_values"] == {"title": internal["title"]}
    refused = await world.editor.client.post(url, json=body)
    assert refused.status_code == 200, refused.text
    assert refused.json() == {"updated": [], "created": [], "skipped": [0, 1, 2]}


async def test_spreadsheet_redo_and_undo_require_the_exact_row_revision(world: World) -> None:
    editor = world.editor
    database = await create_database(editor, world.general)
    points = (await add_property(editor, database, "Points", "number"))["id"]
    row = await create_row(editor, database, values={points: 1})
    url = f"/databases/{database['id']}/rows/spreadsheet"

    async def write(snapshot: dict, expected: int, value: int) -> dict:
        response = await editor.client.post(
            url,
            json={
                "cells": [
                    {
                        "row_id": row["id"],
                        "property_id": points,
                        "expected_version": snapshot["version"],
                        "expected_history_revision": snapshot["history_revision"],
                        "expected_value": expected,
                        "value": value,
                    }
                ]
            },
        )
        assert response.status_code == 200, response.text
        return response.json()

    [edit] = (await write(row, 1, 2))["updated"]
    [undo] = (await write(edit["row"], 2, 1))["updated"]
    [redo] = (await write(undo["row"], 1, 2))["updated"]
    assert redo["row"]["values"][points] == 2

    # Page edits can change the row without changing its database version.
    other = await world.owner.client.patch(
        f"/pages/{row['id']}", json={"title": "Edited elsewhere"}
    )
    assert other.status_code == 200, other.text
    assert (await write(redo["row"], 2, 1))["skipped"] == [0]
    current = await get_row(editor, row)
    assert current["title"] == "Edited elsewhere"
    assert current["values"][points] == 2

    # A newer row write still blocks replay when the edited cell's value is unchanged.
    await update_row(world.owner, row, {}, icon="⭐")
    assert (await write(current, 2, 1))["skipped"] == [0]
    assert (await get_row(editor, row))["icon"] == "⭐"

    current = await get_row(editor, row)
    raised = await world.owner.client.put(f"/pages/{row['id']}/level", json={"level_rank": 30})
    assert raised.status_code == 200, raised.text
    refused = await write(current, 2, 1)
    assert refused == {"updated": [], "created": [], "skipped": [0]}
    assert (await get_row(world.owner, row))["values"][points] == 2


async def test_trash_undo_only_restores_the_original_deletion(world: World) -> None:
    actor = world.editor
    database = await create_database(actor, world.general)
    row = await create_row(actor, database)
    url = f"/database-rows/{row['id']}"
    trashed = await actor.client.delete(url)
    assert trashed.status_code == 204
    expected = {"expected_trashed_at": trashed.headers["X-Trashed-At"]}
    assert (await actor.client.post(f"{url}/restore", params=expected)).status_code == 200
    assert (await world.owner.client.delete(url)).status_code == 204
    assert (await actor.client.post(f"{url}/restore", params=expected)).status_code == 404

    prop = await add_property(actor, database, "Notes", "text")
    url = f"/databases/{database['id']}/properties/{prop['id']}"
    deleted = await actor.client.delete(url, params={"remember": True})
    assert deleted.status_code == 200
    expected = {"undo_token": deleted.headers["X-Undo-Token"]}
    assert (await actor.client.post(f"{url}/restore", params=expected)).status_code == 200
    assert (await world.owner.client.delete(url)).status_code == 200
    assert (await actor.client.post(f"{url}/restore", params=expected)).status_code == 409


async def test_board_drop_saves_the_cell_and_placement_together(world: World) -> None:
    actor = world.editor
    database = await create_database(actor, world.general)
    points = (await add_property(actor, database, "Points", "number"))["id"]
    row = await create_row(actor, database, values={points: 1})
    next_row = await create_row(actor, database)
    url = f"/databases/{database['id']}/rows/spreadsheet"
    cell = {
        "row_id": row["id"],
        "property_id": points,
        "expected_version": row["version"],
        "expected_value": 1,
        "value": 2,
    }
    invalid = await actor.client.post(
        url, json={"cells": [cell], "placement": {"row_id": row["id"], "before_id": row["id"]}}
    )
    assert invalid.status_code == 422, invalid.text
    assert (await get_row(actor, row))["values"][points] == 1

    moved = await actor.client.post(
        url,
        json={"cells": [cell], "placement": {"row_id": row["id"], "after_id": next_row["id"]}},
    )
    assert moved.status_code == 200, moved.text
    [saved] = moved.json()["updated"]
    assert saved["previous"]["position"] == row["position"]
    assert saved["row"]["position"] > next_row["position"]
    assert saved["previous_values"] == {points: 1}
    assert saved["row"]["values"][points] == 2


async def test_row_trash_redo_replays_the_restored_branch_and_refuses_later_changes(
    world: World,
) -> None:
    actor = world.editor
    database = await create_database(actor, world.general)
    row = await create_row(actor, database)
    child_response = await actor.client.post(
        f"/projects/{world.general}/pages", json={"title": "Child", "parent_id": row["id"]}
    )
    assert child_response.status_code == 201, child_response.text
    child = child_response.json()
    url = f"/database-rows/{row['id']}"
    trashed = await actor.client.delete(url, params={"remember": True})
    assert trashed.status_code == 204, trashed.text

    async def restore(response):
        restored = await actor.client.post(
            f"{url}/restore",
            params={
                "expected_trashed_at": response.headers["X-Trashed-At"],
                "undo_token": response.headers["X-Undo-Token"],
            },
        )
        assert restored.status_code == 200, restored.text
        return restored.headers["X-Undo-Token"]

    redo = await restore(trashed)
    trashed = await actor.client.delete(url, params={"undo_token": redo})
    assert trashed.status_code == 204, trashed.text
    redo = await restore(trashed)
    changed = await actor.client.patch(f"/pages/{child['id']}", json={"title": "Edited child"})
    assert changed.status_code == 200, changed.text
    refused = await actor.client.delete(url, params={"undo_token": redo})
    assert refused.status_code == 409, refused.text
    assert (await get_row(actor, row))["trashed_at"] is None


async def test_row_redo_refuses_a_schema_edit_in_a_nested_database(world: World) -> None:
    actor = world.editor
    database = await create_database(actor, world.general)
    row = await create_row(actor, database)
    nested = await actor.client.post(
        f"/projects/{world.general}/databases", json={"title": "Nested", "parent_id": row["id"]}
    )
    assert nested.status_code == 201, nested.text
    nested_database = nested.json()
    url = f"/database-rows/{row['id']}"
    deleted = await actor.client.delete(url, params={"remember": True})
    assert deleted.status_code == 204, deleted.text
    restored = await actor.client.post(
        f"{url}/restore", params={"undo_token": deleted.headers["X-Undo-Token"]}
    )
    assert restored.status_code == 200, restored.text

    prop = await add_property(world.owner, nested_database, "Collaborator notes", "text")
    redo = await actor.client.delete(url, params={"undo_token": restored.headers["X-Undo-Token"]})
    assert redo.status_code == 409, redo.text
    assert redo.json()["detail"] == change_history.MESSAGE
    saved = await actor.client.get(f"/databases/{nested_database['id']}")
    assert saved.status_code == 200, saved.text
    assert prop["id"] in {property_["id"] for property_ in saved.json()["properties"]}


async def test_row_restore_tells_a_refused_receipt_from_a_database_in_the_trash(
    world: World,
) -> None:
    actor = world.editor
    database = await create_database(actor, world.general)
    url = f"/databases/{database['id']}/rows"
    first, second = [await create_row(actor, database, title=title) for title in ("A", "B")]

    async def trash(row):
        response = await actor.client.delete(
            f"/database-rows/{row['id']}", params={"remember": True}
        )
        assert response.status_code == 204, response.text
        return response.headers["X-Undo-Token"]

    await trash(first)
    token = await trash(second)
    # A receipt for another row is refused.
    refused = await actor.client.post(
        f"/database-rows/{first['id']}/restore", params={"undo_token": token}
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "database_row.history_changed"
    bulk = await actor.client.post(
        f"{url}/bulk-restore",
        json={"row_ids": [first["id"]], "undo_tokens": {first["id"]: token}},
    )
    assert bulk.status_code == 409, bulk.text
    assert bulk.json()["code"] == "database_row.history_changed"

    # The receipt of the row is good, but the database is in the trash: a different conflict.
    assert (await actor.client.delete(f"/pages/{database['id']}")).status_code == 204
    blocked = await actor.client.post(
        f"/database-rows/{second['id']}/restore", params={"undo_token": token}
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "database.conflict"


@pytest.mark.parametrize("intervening", ["none", "collaborator", "expired"])
async def test_row_restore_keeps_adjacent_cell_history(
    world: World, db: AsyncSession, intervening: str
) -> None:
    actor = world.editor
    database = await create_database(actor, world.general)
    prop = (await add_property(actor, database, "Notes", "text"))["id"]
    row = await create_row(actor, database, values={prop: "Draft"})
    url = f"/database-rows/{row['id']}"
    spreadsheet = f"/databases/{database['id']}/rows/spreadsheet"

    async def edit(current, value, expected_revision=None, undo_token=None, replay=None):
        response = await actor.client.post(
            spreadsheet,
            headers={change_history.REPLAY_HEADER: replay} if replay else {},
            json={
                "remember": True,
                "undo_tokens": {row["id"]: undo_token} if undo_token else None,
                "cells": [
                    {
                        "row_id": row["id"],
                        "property_id": prop,
                        "value": value,
                        "expected_value": current["values"][prop],
                        "expected_version": current["version"],
                        "expected_history_revision": expected_revision,
                    }
                ],
            },
        )
        assert response.status_code == 200, response.text
        return response.json()

    edited = await edit(row, "Ready")
    after_edit = edited["updated"][0]["row"]
    cell_token = edited["undo_tokens"][row["id"]]
    if intervening == "expired":
        receipt = change_history.Receipt.model_validate_json(decrypt(cell_token))
        receipt.expires = datetime.now(UTC) - timedelta(seconds=1)
        await db.execute(
            update(UndoCheckpoint)
            .where(UndoCheckpoint.id == receipt.checkpoint)
            .values(expires_at=receipt.expires)
        )
        await db.commit()
        cell_token = encrypt(receipt.model_dump_json())
    if intervening == "collaborator":
        changed = await world.owner.client.patch(
            url, json={"base_version": after_edit["version"], "title": "Collaborator title"}
        )
        assert changed.status_code == 200, changed.text
    trashed = await actor.client.delete(url, params={"remember": True})
    assert trashed.status_code == 204, trashed.text
    restored = await actor.client.post(
        f"{url}/restore", params={"undo_token": trashed.headers["X-Undo-Token"]}
    )
    assert restored.status_code == 200, restored.text

    undone = await edit(
        restored.json(),
        "Draft",
        after_edit["history_revision"],
        cell_token,
        restored.headers[change_history.REPLAY_HEADER],
    )
    if intervening == "collaborator":
        assert undone["skipped"] == [0]
        saved = await get_row(actor, row)
        assert saved["values"][prop] == "Ready"
        assert saved["title"] == "Collaborator title"
        return

    [updated] = undone["updated"]
    assert updated["row"]["values"][prop] == "Draft"
    redone = await edit(updated["row"], "Ready", undo_token=undone["undo_tokens"][row["id"]])
    assert redone["updated"][0]["row"]["values"][prop] == "Ready"
    retrash = await actor.client.delete(
        url,
        params={"undo_token": restored.headers["X-Undo-Token"]},
        headers={change_history.REPLAY_HEADER: redone["undo_replay"]},
    )
    assert retrash.status_code == 204, retrash.text


@pytest.mark.parametrize("insert_card", [False, True])
async def test_board_undo_restores_order_with_a_trashed_neighbour(
    world: World, insert_card: bool
) -> None:
    actor = world.editor
    database = await create_database(actor, world.general)
    prop = (await add_property(actor, database, "Column", "text"))["id"]
    rows = [
        await create_row(actor, database, name, values={prop: "Ready"})
        for name in (("A", "B", "C") if insert_card else ("A", "Card", "B", "C"))
    ]
    trashed_neighbour, last = rows[-2:]
    card = (
        await create_row(
            actor, database, "Card", values={prop: "Ready"}, before_id=trashed_neighbour["id"]
        )
        if insert_card
        else rows[1]
    )
    assert await titles(actor, database) == ["A", "Card", "B", "C"]
    row_id = card["id"]
    trash_url = f"/database-rows/{trashed_neighbour['id']}"
    trashed = await actor.client.delete(trash_url, params={"remember": True})
    assert trashed.status_code == 204, trashed.text

    async def place(current, *, token=None, **neighbours):
        response = await actor.client.post(
            f"/databases/{database['id']}/rows/spreadsheet",
            json={
                "remember": True,
                "undo_tokens": {row_id: token} if token else None,
                "cells": [
                    {
                        "row_id": row_id,
                        "property_id": prop,
                        "expected_version": current["version"],
                        "expected_value": "Ready",
                        "value": "Ready",
                    }
                ],
                "placement": {"row_id": row_id, **neighbours},
            },
        )
        assert response.status_code == 200, response.text
        return response.json()

    result = await place(card, after_id=last["id"])
    [moved] = result["updated"]
    assert await titles(actor, database) == ["A", "C", "Card"]
    await place(moved["row"], token=result["undo_tokens"][row_id], **moved["previous_placement"])
    assert await titles(actor, database) == ["A", "Card", "C"]
    restored = await actor.client.post(
        f"{trash_url}/restore", params={"undo_token": trashed.headers["X-Undo-Token"]}
    )
    assert restored.status_code == 200, restored.text
    assert await titles(actor, database) == ["A", "Card", "B", "C"]


async def test_board_undo_places_card_between_neighbours_after_another_drop(world: World) -> None:
    actor = world.editor
    database = await create_database(actor, world.general)
    prop = (await add_property(actor, database, "Column", "text"))["id"]
    left, card, right, other, later = [
        await create_row(actor, database, name, values={prop: "old"})
        for name in ("Left", "Card", "Right", "Other", "Later")
    ]
    url = f"/databases/{database['id']}/rows/spreadsheet"

    async def place(user, row, value, **neighbours):
        result = await user.client.post(
            url,
            json={
                "cells": [
                    {
                        "row_id": row["id"],
                        "property_id": prop,
                        "expected_version": row["version"],
                        "expected_value": row["values"][prop],
                        "value": value,
                    }
                ],
                "placement": {"row_id": row["id"], **neighbours},
            },
        )
        assert result.status_code == 200, result.text
        [saved] = result.json()["updated"]
        return saved

    moved = await place(actor, card, "new", after_id=later["id"])
    anchors = moved["previous_placement"]
    assert anchors == {"after_id": left["id"], "before_id": right["id"]}
    occupied = (await place(world.owner, other, "old", before_id=right["id"]))["row"]
    assert occupied["position"] == card["position"]

    undone = (await place(actor, moved["row"], "old", **anchors))["row"]
    assert occupied["position"] < undone["position"] < right["position"]
    dropped = (await place(actor, later, "old", before_id=undone["id"]))["row"]
    assert occupied["position"] < dropped["position"] < undone["position"]


async def test_board_placement_ignores_a_hidden_cards_trash_state(world: World) -> None:
    actor = world.editor
    database = await create_database(actor, world.general)
    prop = (await add_property(actor, database, "Column", "text"))["id"]
    left = await create_row(actor, database, "Left")
    hidden = await create_row(world.owner, database, "Hidden", level_rank=20)
    right = await create_row(actor, database, "Right")
    card = await create_row(actor, database, "Card", values={prop: "Ready"})
    assert await titles(actor, database) == ["Left", "Right", "Card"]

    async def place(row, *, token=None, **placement):
        response = await actor.client.post(
            f"/databases/{database['id']}/rows/spreadsheet",
            json={
                "remember": True,
                "undo_tokens": {row["id"]: token} if token else None,
                "cells": [
                    {
                        "row_id": row["id"],
                        "property_id": prop,
                        "expected_version": row["version"],
                        "expected_value": "Ready",
                        "value": "Ready",
                    }
                ],
                "placement": {"row_id": row["id"], **placement},
            },
        )
        assert response.status_code == 200, response.text
        return response.json()

    live = (await place(card, after_id=left["id"]))["updated"][0]["row"]
    hidden_url = f"/database-rows/{hidden['id']}"
    trashed = await world.owner.client.delete(hidden_url)
    assert trashed.status_code == 204, trashed.text
    in_trash = (await place(live, after_id=left["id"]))["updated"][0]["row"]
    assert live["position"] == in_trash["position"] == 1.5

    moved = await place(in_trash, after_id=right["id"])
    [updated] = moved["updated"]
    anchors = updated["previous_placement"]
    assert anchors == {"after_id": left["id"], "before_id": right["id"]}
    undone = await place(
        updated["row"],
        token=moved["undo_tokens"][card["id"]],
        position_hint=updated["previous"]["position"],
        **anchors,
    )
    assert undone["updated"][0]["row"]["position"] == (left["position"] + right["position"]) / 2
    restored = await world.owner.client.post(f"{hidden_url}/restore")
    assert restored.status_code == 200, restored.text
    assert await titles(actor, database) == ["Left", "Card", "Right"]


@pytest.mark.parametrize(
    "intervening",
    [
        "none",
        "hidden_out",
        "hidden_tie",
        "card_repositioned",
        "visible_card_moved",
        "visible_moved",
        "visible_inserted",
        "visible_trashed",
    ],
)
async def test_board_history_uses_the_actors_visible_gap(world: World, intervening: str) -> None:
    actor = world.editor
    database = await create_database(actor, world.general)
    prop = (await add_property(actor, database, "Column", "text"))["id"]
    left = await create_row(actor, database, "Left")
    card = await create_row(actor, database, "Card", values={prop: "old"})
    hidden = await create_row(world.owner, database, "Hidden", level_rank=20)
    right = await create_row(actor, database, "Right")
    end = await create_row(actor, database, "End")
    assert await titles(world.owner, database) == ["Left", "Card", "Hidden", "Right", "End"]
    if intervening == "hidden_tie":
        moved_end = await world.owner.client.post(
            f"/database-rows/{end['id']}/move",
            json={"after_id": right["id"], "position_hint": 8},
        )
        assert moved_end.status_code == 200, moved_end.text

    async def place(row, value, *, token=None, **placement):
        return await actor.client.post(
            f"/databases/{database['id']}/rows/spreadsheet",
            json={
                "remember": True,
                "undo_tokens": {row["id"]: token} if token else None,
                "cells": [
                    {
                        "row_id": row["id"],
                        "property_id": prop,
                        "expected_version": row["version"],
                        "expected_history_revision": row["history_revision"],
                        "expected_value": row["values"][prop],
                        "value": value,
                    }
                ],
                "placement": {"row_id": row["id"], **placement},
            },
        )

    moved = await place(card, "new", after_id=end["id"])
    assert moved.status_code == 200, moved.text
    result = moved.json()
    [updated] = result["updated"]
    anchors = updated["previous_placement"]
    assert anchors == {"after_id": left["id"], "before_id": right["id"]}

    if intervening == "visible_trashed":
        trashed = await world.owner.client.delete(f"/database-rows/{right['id']}")
        assert trashed.status_code == 204, trashed.text
    elif intervening != "none":
        row, placement = {
            "hidden_out": (hidden, {"before_id": end["id"]}),
            "hidden_tie": (hidden, {"after_id": left["id"]}),
            "card_repositioned": (card, {"after_id": end["id"], "position_hint": 8}),
            "visible_card_moved": (card, {"after_id": right["id"]}),
            "visible_moved": (right, {"after_id": left["id"]}),
            "visible_inserted": (end, {"after_id": left["id"]}),
        }[intervening]
        changed = await world.owner.client.post(f"/database-rows/{row['id']}/move", json=placement)
        assert changed.status_code == 200, changed.text

    undone = await place(
        updated["row"],
        "old",
        token=result["undo_tokens"][card["id"]],
        position_hint=updated["previous"]["position"],
        **anchors,
    )
    if intervening.startswith("visible"):
        assert undone.status_code == 409, undone.text
        assert undone.json()["detail"] == change_history.MESSAGE
        assert (await get_row(actor, card))["values"][prop] == "new"
        return

    assert undone.status_code == 200, undone.text
    [saved] = undone.json()["updated"]
    midpoint = (left["position"] + right["position"]) / 2
    assert saved["row"]["position"] == midpoint
    assert saved["row"]["values"][prop] == "old"
    assert await titles(actor, database) == ["Left", "Card", "Right", "End"]
    if intervening in {"hidden_out", "hidden_tie"}:
        if intervening == "hidden_tie":
            assert (await get_row(world.owner, hidden))["position"] == midpoint == 2.5
        second_hidden = await create_row(world.owner, database, "Second hidden", level_rank=20)
        dropped = await world.owner.client.post(
            f"/database-rows/{second_hidden['id']}/move", json={"after_id": card["id"]}
        )
        assert dropped.status_code == 200, dropped.text
        if intervening == "hidden_tie":
            assert await titles(world.owner, database) == [
                "Left",
                "Card",
                "Second hidden",
                "Hidden",
                "Right",
                "End",
            ]
            assert (await get_row(actor, card))["position"] == 2
            assert (await get_row(actor, end))["position"] == 5
        assert await titles(actor, database) == ["Left", "Card", "Right", "End"]

        redone = await place(
            saved["row"],
            "new",
            token=undone.json()["undo_tokens"][card["id"]],
            position_hint=saved["previous"]["position"],
            **saved["previous_placement"],
        )
        assert redone.status_code == 200, redone.text
        assert redone.json()["updated"][0]["row"]["values"][prop] == "new"
        assert await titles(actor, database) == ["Left", "Right", "End", "Card"]
