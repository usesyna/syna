"""Databases whose rows are the items of a connection."""

import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events
from syna.connections import tasks as connection_tasks
from syna.connections.models import Connection, ConnectionScope, ConnectionState
from syna.databases import synced
from syna.databases.models import DatabaseRow
from syna.db import SessionLocal
from syna.memory import service as memory
from syna.memory.content import Author, SourceItem
from syna.memory.models import MemoryItem
from syna.pages.models import Page

from .conftest import Actor, Api, World
from .database_support import (
    add_property,
    create_database,
    option_id,
    run_query,
    titles,
    update_row,
)
from .mcp_support import call, connect, ok
from .search_support import run_jobs

NOW = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)


async def _connection(db: AsyncSession, world: World, key: str = "github", **fields: Any) -> str:
    connection = Connection(
        **{
            "workspace_id": uuid.UUID(world.acme),
            "project_id": uuid.UUID(world.general),
            "level_rank": 0,
            "scope": ConnectionScope.SHARED,
            "created_by_id": world.owner.id,
            "connector_key": key,
            "name": "Acme code",
            "config": {},
            "hook_id": secrets.token_urlsafe(32),
            "state": ConnectionState.ACTIVE,
            "cursor": {},
            "secret_fields": [],
            **fields,
        }
    )
    db.add(connection)
    await db.commit()
    return str(connection.id)


async def _import(
    db: AsyncSession, world: World, connection: str, number: int, title: str, **fields: Any
) -> uuid.UUID:
    placed = {
        key: fields.pop(key)
        for key in ("level_rank", "audience_id", "source_type")
        if key in fields
    }
    result = await memory.upsert_source_item(
        db,
        connection_id=uuid.UUID(connection),
        project_id=uuid.UUID(world.general),
        **{"level_rank": 0, "source_type": "github", **placed},
        item=SourceItem(
            **{
                "external_id": f"acme/app#{number}",
                "type": "issue",
                "title": title,
                "body": "Body",
                "url": f"https://github.com/acme/app/issues/{number}",
                "author": Author(name="ada"),
                "labels": ["bug"],
                "metadata": {
                    "repository": "acme/app",
                    "number": number,
                    "state": "open",
                    "assignees": ["bob", "eve"],
                },
                "created_at": NOW - timedelta(days=30 - number),
                "updated_at": NOW,
                **fields,
            }
        ),
    )
    await db.commit()
    return result.item.id


async def _follow(actor: Actor, world: World, connection: str, *types: str, **fields: Any) -> dict:
    response = await actor.client.post(
        f"/projects/{world.general}/databases/synced",
        json={"connection_id": connection, "item_types": types or ["issue"], **fields},
    )
    assert response.status_code == 201, response.text
    await run_jobs()
    return await _get(actor, response.json())


async def _get(actor: Actor, database: dict) -> dict:
    response = await actor.client.get(f"/databases/{database['id']}")
    assert response.status_code == 200, response.text
    return response.json()


async def _sync(database: dict) -> None:
    async with SessionLocal() as session:
        await synced.enqueue(session, [uuid.UUID(database["id"])])
        await session.commit()
    await run_jobs()


def _prop(database: dict, name: str) -> dict:
    return next(prop for prop in database["properties"] if prop["name"] == name)


async def test_the_items_of_a_source_become_rows(db: AsyncSession, world: World) -> None:
    connection = await _connection(db, world)
    await _import(db, world, connection, 1, "Fix the pump")
    await _import(db, world, connection, 2, "Paint it", labels=["bug", "ui, web"])
    await _import(db, world, connection, 3, "A change", type="pull_request")
    sources = (await world.editor.client.get(f"/projects/{world.general}/syncable-sources")).json()
    assert sources == [
        {
            "connection_id": connection,
            "connector_key": "github",
            "name": "Acme code",
            # Also what it can bring and has not brought yet.
            "item_types": {"comment": 0, "document": 0, "issue": 2, "pull_request": 1},
            "level_rank": 0,
        }
    ]
    database = await _follow(world.editor, world, connection, title="Issues")
    assert database["source"]["connector_key"] == "github"
    assert database["source"]["item_types"] == ["issue"]
    assert database["source"]["synced_at"] is not None
    assert (database["source"]["problem"], database["source"]["full"]) == (None, False)
    assert all(prop["synced"] for prop in database["properties"])
    found = {row["title"]: row for row in (await run_query(world.owner, database))["rows"]}
    assert found.keys() == {"Fix the pump", "Paint it"}
    values = found["Paint it"]["values"]
    state, labels = _prop(database, "State"), _prop(database, "Labels")
    assert values[state["id"]] == option_id(state, "open")
    assert values[labels["id"]] == [option_id(labels, "bug"), option_id(labels, "ui web")]
    assert values[_prop(database, "Assignee")["id"]] == "bob, eve"
    assert values[_prop(database, "Link")["id"]] == "https://github.com/acme/app/issues/2"
    assert values[_prop(database, "Updated in the source")["id"]]["start"] == "2026-12-20T09:00:00Z"


async def test_a_merged_pull_request_is_shown_as_merged(db: AsyncSession, world: World) -> None:
    connection = await _connection(db, world)
    for number, merged in ((1, True), (2, False)):
        await _import(
            db,
            world,
            connection,
            number,
            f"Change {number}",
            type="pull_request",
            metadata={"state": "closed", "merged": merged},
        )
    database = await _follow(world.editor, world, connection, "pull_request")
    state = _prop(database, "State")
    rows = (await run_query(world.editor, database))["rows"]
    assert {row["title"]: row["values"][state["id"]] for row in rows} == {
        "Change 1": option_id(state, "merged"),
        "Change 2": option_id(state, "closed"),
    }


async def test_merged_pull_requests_synced_as_closed_are_corrected_once(
    db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection = await _connection(db, world)
    for number, merged in ((1, True), (2, False)):
        await _import(
            db,
            world,
            connection,
            number,
            f"Change {number}",
            type="pull_request",
            metadata={"state": "closed", "merged": merged},
        )
    # As rows were written before merged was told apart from closed.
    values = synced._values
    monkeypatch.setattr(synced, "_values", lambda item: {**values(item), "state": "closed"})
    database = await _follow(world.editor, world, connection, "pull_request")
    monkeypatch.setattr(synced, "_values", values)
    state = _prop(database, "State")

    async def rows() -> dict[str, tuple[str, int]]:
        found = (await run_query(world.editor, database))["rows"]
        return {row["title"]: (row["values"][state["id"]], row["version"]) for row in found}

    before = await rows()
    await _sync(database)
    database = await _get(world.editor, database)
    state = _prop(database, "State")
    after = await rows()

    assert after["Change 1"][0] == option_id(state, "merged")
    assert after["Change 2"] == before["Change 2"]
    await _sync(database)
    assert await rows() == after


async def test_rows_follow_what_happens_in_the_source(db: AsyncSession, world: World) -> None:
    connection = await _connection(db, world)
    await _import(db, world, connection, 1, "Fix the pump")
    await _import(db, world, connection, 2, "Paint it")
    database = await _follow(world.editor, world, connection)
    notes = await add_property(world.editor, database, "Notes", "text")
    [row] = [
        row
        for row in (await run_query(world.editor, database))["rows"]
        if row["title"] == "Paint it"
    ]
    await update_row(world.editor, row, {notes["id"]: "Ask Ada"})

    await _import(
        db,
        world,
        connection,
        2,
        "Paint it blue",
        metadata={"repository": "acme/app", "state": "closed", "assignees": []},
        updated_at=NOW + timedelta(hours=1),
    )
    await _import(db, world, connection, 4, "New one")
    await memory.delete_source_item(
        db, connection_id=uuid.UUID(connection), external_id="acme/app#1"
    )
    await db.commit()
    await connection_tasks._fill_databases(uuid.UUID(connection))
    await run_jobs()
    database = await _get(world.editor, database)
    found = {row["title"]: row for row in (await run_query(world.editor, database))["rows"]}
    assert found.keys() == {"Paint it blue", "New one"}
    painted = found["Paint it blue"]
    assert painted["id"] == row["id"]
    state = _prop(database, "State")
    assert painted["values"][state["id"]] == option_id(state, "closed")
    assert painted["values"].get(_prop(database, "Assignee")["id"]) is None
    # What people write in their own columns stays.
    assert painted["values"][notes["id"]] == "Ask Ada"

    # The item comes back: so does its row, not another one.
    await _import(db, world, connection, 1, "Fix the pump", updated_at=NOW + timedelta(hours=2))
    await _sync(database)
    assert sorted(await titles(world.editor, database)) == [
        "Fix the pump",
        "New one",
        "Paint it blue",
    ]
    version = (await run_query(world.editor, database))["rows"][0]["version"]
    await _sync(database)
    assert (await run_query(world.editor, database))["rows"][0]["version"] == version


async def test_only_what_the_readers_of_the_database_may_read_becomes_a_row(
    db: AsyncSession, world: World
) -> None:
    connection = await _connection(db, world)
    await _import(db, world, connection, 1, "For everyone")
    above = await _import(db, world, connection, 2, "Salaries", level_rank=20)
    # The admin reads both, the readers of the database only the first.
    database = await _follow(world.admin, world, connection)
    assert database["level_rank"] == 10
    assert await titles(world.admin, database) == ["For everyone"]
    # Raised later: its row goes.
    await db.execute(
        update(MemoryItem).where(MemoryItem.external_id == "acme/app#1").values(level_rank=20)
    )
    await db.execute(update(MemoryItem).where(MemoryItem.id == above).values(level_rank=0))
    await db.commit()
    await _sync(database)
    assert await titles(world.editor, database) == ["Salaries"]


async def test_the_source_alone_writes_its_rows_and_columns(db: AsyncSession, world: World) -> None:
    editor = world.editor
    connection = await _connection(db, world)
    await _import(db, world, connection, 1, "Fix the pump")
    database = await _follow(editor, world, connection)
    [row] = (await run_query(editor, database))["rows"]
    author, state = _prop(database, "Author"), _prop(database, "State")
    refused = [
        await editor.client.post(f"/databases/{database['id']}/rows", json={"title": "Mine"}),
        await editor.client.patch(
            f"/database-rows/{row['id']}",
            json={"base_version": row["version"], "values": {author["id"]: "me"}},
        ),
        await editor.client.patch(
            f"/database-rows/{row['id']}",
            json={"base_version": row["version"], "title": "Mine", "values": {}},
        ),
        await editor.client.patch(f"/pages/{row['id']}", json={"title": "Mine"}),
        await editor.client.delete(f"/database-rows/{row['id']}"),
        await editor.client.post(f"/database-rows/{row['id']}/duplicate"),
        await editor.client.post(
            f"/databases/{database['id']}/properties/{author['id']}/convert",
            json={"type": "select"},
        ),
        await editor.client.patch(
            f"/databases/{database['id']}/properties/{state['id']}",
            json={"config": {"options": [{**state["config"]["options"][0], "name": "Mine"}]}},
        ),
    ]
    assert [response.status_code for response in refused] == [409] * len(refused), [
        response.text for response in refused
    ]
    assert await titles(editor, database) == ["Fix the pump"]
    # The color of an option and the name of a column are the people's to choose.
    option = {**state["config"]["options"][0], "color": "red"}
    colored = await editor.client.patch(
        f"/databases/{database['id']}/properties/{state['id']}",
        json={"name": "Status", "config": {"options": [option]}},
    )
    assert colored.status_code == 200, colored.text


async def test_stopping_leaves_ordinary_rows(db: AsyncSession, world: World) -> None:
    editor = world.editor
    connection = await _connection(db, world)
    await _import(db, world, connection, 1, "Fix the pump")
    database = await _follow(editor, world, connection)
    refused = await world.viewer.client.delete(f"/databases/{database['id']}/source")
    assert refused.status_code == 404
    stopped = await editor.client.delete(f"/databases/{database['id']}/source")
    assert stopped.status_code == 200, stopped.text
    assert stopped.json()["source"] is None
    assert not any(prop["synced"] for prop in stopped.json()["properties"])
    [row] = (await run_query(editor, database))["rows"]
    await update_row(editor, row, {_prop(database, "Author")["id"]: "me"})
    again = await editor.client.delete(f"/databases/{database['id']}/source")
    assert again.status_code == 404
    await _import(db, world, connection, 2, "Another")
    await _sync(database)
    assert await titles(editor, database) == ["Fix the pump"]


async def test_a_copy_follows_nothing(db: AsyncSession, world: World) -> None:
    connection = await _connection(db, world)
    await _import(db, world, connection, 1, "Fix the pump")
    database = await _follow(world.editor, world, connection)
    response = await world.editor.client.post(f"/pages/{database['id']}/duplicate", json={})
    assert response.status_code in (200, 201), response.text
    copied = await _get(world.editor, response.json())
    assert copied["source"] is None
    assert not any(prop["synced"] for prop in copied["properties"])


async def test_it_stops_when_who_set_it_up_cannot_edit(db: AsyncSession, world: World) -> None:
    connection = await _connection(db, world)
    await _import(db, world, connection, 1, "Fix the pump")
    database = await _follow(world.editor, world, connection)
    demoted = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}", json={"role": "viewer"}
    )
    assert demoted.status_code == 200, demoted.text
    await _import(db, world, connection, 2, "Another")
    await _sync(database)
    now = await _get(world.owner, database)
    assert now["source"]["problem"] == "access"
    assert await titles(world.owner, database) == ["Fix the pump"]
    connection_row = await db.scalar(
        select(Connection).where(Connection.id == uuid.UUID(connection))
    )
    await db.delete(connection_row)
    await db.commit()
    assert (await _get(world.owner, database))["source"]["problem"] == "removed"


@pytest.mark.parametrize("language", ["en", "it"])
async def test_the_events_of_a_calendar_have_their_time(
    db: AsyncSession, world: World, language: str
) -> None:
    connection = await _connection(db, world, "google_calendar", name="Team")
    await _import(
        db,
        world,
        connection,
        1,
        "Review",
        type="event",
        source_type="google_calendar",
        labels=[],
        metadata={
            "calendar": "team@example.com",
            "start": "2026-12-22T10:00:00+01:00",
            "end": "2026-12-22T11:00:00+01:00",
            "location": "Torino",
            "status": "confirmed",
        },
    )
    created = await world.editor.client.post(
        f"/projects/{world.general}/databases/synced",
        params={"language": language},
        json={"connection_id": connection, "item_types": ["event"]},
    )
    assert created.status_code == 201, created.text
    await run_jobs()
    database = await _get(world.editor, created.json())
    [row] = (await run_query(world.editor, database))["rows"]
    when = _prop(database, "Quando" if language == "it" else "When")
    assert row["values"][when["id"]] == {
        "start": "2026-12-22T09:00:00Z",
        "end": "2026-12-22T10:00:00Z",
    }
    place = _prop(database, "Luogo" if language == "it" else "Place")
    assert row["values"][place["id"]] == "Torino"


async def test_agents_create_and_stop_them(api: Api, db: AsyncSession, world: World) -> None:
    connection = await _connection(db, world)
    await _import(db, world, connection, 1, "Fix the pump")
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        listed = await ok(client, "list_sources", project_id=world.general)
        assert connection in str(listed.data)
        wrong = await call(
            client,
            "create_synced_database",
            project_id=world.general,
            source_id=connection,
            item_types=["ticket"],
        )
        assert "This source can bring: comment, document, issue" in str(wrong.error)
        created = await ok(
            client,
            "create_synced_database",
            project_id=world.general,
            source_id=connection,
            item_types=["issue"],
            title="Issues",
        )
        database_id = created.data["database"]["id"]
        await run_jobs()
        read = await ok(client, "get_database", database_id=database_id)
        assert read.data["database"]["source"]["item_types"] == ["issue"]
        stopped = await ok(client, "stop_synced_database", database_id=database_id)
        assert "source" not in stopped.data["database"]


async def test_a_plain_database_follows_nothing(world: World) -> None:
    database = await create_database(world.editor, world.general)
    assert database["source"] is None
    assert not any(prop["synced"] for prop in database["properties"])


async def _raise_item(number: int, level: int) -> None:
    async with SessionLocal() as session:
        item = await session.scalar(
            select(MemoryItem).where(MemoryItem.external_id == f"acme/app#{number}")
        )
        await events.emit(
            session,
            "memory_item.raise_level",
            workspace_id=None,
            target_type="memory_item",
            target_id=item.id,
        )
        await session.execute(
            update(MemoryItem).where(MemoryItem.id == item.id).values(level_rank=level)
        )
        await session.commit()


async def _trashed_rows(db: AsyncSession, database: dict) -> list[Page]:
    return list(
        await db.scalars(
            select(Page)
            .where(Page.parent_id == uuid.UUID(database["id"]), Page.trashed_at.is_not(None))
            .execution_options(populate_existing=True)
        )
    )


async def test_an_item_raised_leaves_nothing_to_read(db: AsyncSession, world: World) -> None:
    connection = await _connection(db, world)
    await _import(db, world, connection, 1, "Fix the pump")
    await _import(db, world, connection, 2, "Merger", labels=["bug", "project-x"])
    database = await _follow(world.editor, world, connection)
    notes = await add_property(world.editor, database, "Notes", "text")
    rows = (await run_query(world.editor, database))["rows"]
    [row] = [row for row in rows if row["title"] == "Merger"]
    await update_row(world.editor, row, {notes["id"]: "Mine"})
    # Who set it up is gone: what must go goes all the same.
    gone = await world.owner.client.delete(f"/workspaces/{world.acme}/members/{world.editor.id}")
    assert gone.status_code in (200, 204), gone.text
    await _raise_item(2, 20)
    await run_jobs()
    assert await titles(world.owner, database) == ["Fix the pump"]
    [page] = await _trashed_rows(db, database)
    assert page.title == ""
    values = await db.scalar(select(DatabaseRow.values).where(DatabaseRow.id == page.id))
    assert values == {notes["id"]: "Mine"}
    labels = _prop(await _get(world.owner, database), "Labels")["config"]["options"]
    assert [option["name"] for option in labels] == ["bug"]
    # It cannot be brought back by hand, by any way.
    for path in (f"/database-rows/{page.id}/restore", f"/pages/{page.id}/restore"):
        back = await world.owner.client.post(path)
        assert back.status_code == 409, back.text


async def test_a_row_comes_back_whole_with_its_item(db: AsyncSession, world: World) -> None:
    connection = await _connection(db, world)
    await _import(db, world, connection, 1, "Fix the pump")
    database = await _follow(world.editor, world, connection)
    [row] = (await run_query(world.editor, database))["rows"]
    await _raise_item(1, 20)
    await run_jobs()
    assert await titles(world.editor, database) == []
    await _raise_item(1, 0)
    await run_jobs()
    await _sync(database)
    [back] = (await run_query(world.editor, database))["rows"]
    assert (back["id"], back["title"]) == (row["id"], "Fix the pump")
    labels = _prop(await _get(world.editor, database), "Labels")
    assert back["values"][labels["id"]] == [option_id(labels, "bug")]


async def test_stopping_takes_away_first_what_its_readers_may_not_read(
    db: AsyncSession, world: World
) -> None:
    connection = await _connection(db, world)
    await _import(db, world, connection, 1, "Fix the pump")
    await _import(db, world, connection, 2, "Merger")
    database = await _follow(world.editor, world, connection)
    await db.execute(
        update(MemoryItem).where(MemoryItem.external_id == "acme/app#2").values(level_rank=20)
    )
    await db.commit()
    stopped = await world.editor.client.delete(f"/databases/{database['id']}/source")
    assert stopped.status_code == 200, stopped.text
    assert await titles(world.editor, database) == ["Fix the pump"]
    assert [page.title for page in await _trashed_rows(db, database)] == [""]


async def test_a_synced_database_stays_in_its_project(db: AsyncSession, world: World) -> None:
    connection = await _connection(db, world)
    await _import(db, world, connection, 1, "Fix the pump")
    parent = await world.owner.client.post(
        f"/projects/{world.general}/pages", json={"title": "Parent"}
    )
    database = await _follow(world.owner, world, connection, parent_id=parent.json()["id"])
    for moved in (database["id"], parent.json()["id"]):
        response = await world.owner.client.post(
            f"/pages/{moved}/move",
            json={"project_id": world.secret, "parent_id": None, "confirm_widening": True},
        )
        assert response.status_code == 409, response.text
        assert response.json()["code"] == "database.synced_move"
    assert (await _get(world.owner, database))["project_id"] == world.general


async def test_the_rows_stay_when_the_source_is_removed(db: AsyncSession, world: World) -> None:
    connection = await _connection(db, world)
    await _import(db, world, connection, 1, "Fix the pump")
    database = await _follow(world.editor, world, connection)
    await db.execute(delete(Connection).where(Connection.id == uuid.UUID(connection)))
    await db.commit()
    await _sync(database)
    assert await titles(world.editor, database) == ["Fix the pump"]
    assert (await _get(world.editor, database))["source"]["problem"] == "removed"


async def test_many_items_come_in_order_and_the_latest_stay(
    db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(synced, "BATCH", 2)
    monkeypatch.setattr(synced, "MAX_ROWS", 5)
    monkeypatch.setattr(synced, "MAX_OPTIONS", 3)
    connection = await _connection(db, world)
    for number in range(1, 8):
        await _import(
            db,
            world,
            connection,
            number,
            f"Issue {number}",
            labels=[f"label-{number}"],
            updated_at=NOW + timedelta(hours=number),
        )
    database = await _follow(world.editor, world, connection)
    assert await titles(world.editor, database) == [f"Issue {number}" for number in range(3, 8)]
    assert database["source"]["full"] is True
    await _import(db, world, connection, 8, "Issue 8", updated_at=NOW + timedelta(hours=8))
    await _sync(database)
    assert await titles(world.editor, database) == [f"Issue {number}" for number in range(4, 9)]


async def test_a_merge_of_projects_takes_the_source_along(db: AsyncSession, world: World) -> None:
    connection = await _connection(db, world)
    await _import(db, world, connection, 1, "Fix the pump")
    database = await _follow(world.owner, world, connection)
    workspace = await world.owner.client.get(f"/projects/{world.general}")
    merged = await world.owner.client.post(
        f"/projects/{world.general}/merge-into",
        json={"target_project_id": world.secret, "confirm_name": workspace.json()["name"]},
    )
    assert merged.status_code == 200, merged.text
    await _sync(database)
    now = await _get(world.owner, database)
    assert (now["project_id"], now["source"]["problem"]) == (world.secret, None)
    assert await titles(world.owner, database) == ["Fix the pump"]


async def test_what_a_deleted_column_held_goes_too(db: AsyncSession, world: World) -> None:
    editor = world.editor
    connection = await _connection(db, world)
    await _import(db, world, connection, 1, "Fix the pump")
    await _import(db, world, connection, 2, "Merger", labels=["project-x"])
    database = await _follow(editor, world, connection)
    for name in ("Labels", "Assignee"):
        deleted = await editor.client.delete(
            f"/databases/{database['id']}/properties/{_prop(database, name)['id']}"
        )
        assert deleted.is_success, deleted.text
    # Trashed before any sync knew it had been raised.
    await db.execute(
        update(MemoryItem).where(MemoryItem.external_id == "acme/app#2").values(level_rank=20)
    )
    await memory.delete_source_item(
        db, connection_id=uuid.UUID(connection), external_id="acme/app#2"
    )
    await db.commit()
    await _sync(database)
    [page] = await _trashed_rows(db, database)
    values = await db.scalar(select(DatabaseRow.values).where(DatabaseRow.id == page.id))
    assert (page.title, values) == ("", {})
    kept = (await _get(editor, database))["deleted_properties"]
    [labels] = [prop for prop in kept if prop["name"] == "Labels"]
    assert [option["name"] for option in labels["config"]["options"]] == ["bug"]


async def test_opening_a_database_to_more_people_closes_it_first(
    db: AsyncSession, world: World
) -> None:
    owner = world.owner
    connection = await _connection(db, world)
    await _import(db, world, connection, 1, "Fix the pump")
    await _import(db, world, connection, 2, "Merger", level_rank=10)
    database = await _follow(owner, world, connection)
    assert await titles(owner, database) == ["Fix the pump", "Merger"]
    lowered = await owner.client.put(
        f"/pages/{database['id']}/level", json={"level_rank": 0, "confirm_lowering": True}
    )
    assert lowered.status_code == 200, lowered.text
    # No job ran yet. As in any database, the rows there keep the level they had.
    assert await titles(owner, database) == ["Fix the pump"]
    assert await titles(world.viewer, database) == []

    trashed = await owner.client.delete(f"/pages/{database['id']}")
    assert trashed.is_success, trashed.text
    await db.execute(
        update(MemoryItem).where(MemoryItem.external_id == "acme/app#1").values(level_rank=20)
    )
    await db.commit()
    await run_jobs()
    restored = await owner.client.post(f"/pages/{database['id']}/restore")
    assert restored.is_success, restored.text
    assert await titles(owner, database) == []


async def test_the_database_takes_the_level_of_its_source(db: AsyncSession, world: World) -> None:
    owner = world.owner
    connection = await _connection(db, world, level_rank=20)
    await _import(db, world, connection, 1, "Fix the pump", level_rank=20)
    await _import(db, world, connection, 2, "Merger", level_rank=30)
    sources = await owner.client.get(f"/projects/{world.general}/syncable-sources")
    assert sources.json()[0]["level_rank"] == 20
    created = await owner.client.post(
        f"/projects/{world.general}/databases/synced",
        params={"language": "it"},
        json={"connection_id": connection, "item_types": ["issue"]},
    )
    assert created.status_code == 201, created.text
    await run_jobs()
    database = await _get(owner, created.json())
    assert database["level_rank"] == 20
    assert await titles(owner, database) == ["Fix the pump"]
    # What stays out is said to who may read it.
    assert database["source"]["above_level"] == 1
    assert [view["name"] for view in database["views"]] == ["Tabella"]
    assert database["properties"][0]["name"] == "Nome"
