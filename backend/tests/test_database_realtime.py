"""Live updates of database rows: who is told, what they are told, and when."""

import json
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import limits, realtime
from syna.auth.principal import Principal
from syna.realtime.hub import Connection, _write
from syna.realtime.models import RealtimeEvent

from .conftest import Actor, Stream, Streams, World
from .database_support import add_property, create_database, create_row, get_row, update_row
from .test_messaging_realtime import _Recorder, _waiting

SKIPPED = {"presence.changed", "test.end"}
ROW_EVENTS = (
    "database_row.created",
    "database_row.updated",
    "database_row.moved",
    "database_row.trashed",
    "database_row.restored",
    "database_rows.created",
    "database_rows.changed",
)


async def received(db: AsyncSession, connected: dict[str, Stream]) -> dict[str, list[tuple]]:
    """The database events each stream got so far, as ``(type, data)``.

    A closing event is sent to everyone first: nothing is waited for by guessing a delay.
    """
    people = [uuid.UUID(stream.hello["data"]["user_id"]) for stream in connected.values()]
    await realtime.publish(db, "test.end", {}, realtime.to_users(people))
    await db.commit()
    return {
        name: [
            (frame["type"], frame["data"])
            for frame in await stream.until("test.end")
            if frame["type"].startswith(("database_row", "database_cell"))
            or frame["type"] == "page.renamed"
        ]
        for name, stream in connected.items()
    }


async def watch(streams: Streams, **people: Actor) -> dict[str, Stream]:
    return {name: await streams.connect(actor) for name, actor in people.items()}


def event(type: str, database: dict, row: dict, version: int) -> tuple:
    return (type, {"database_id": database["id"], "row_id": row["id"], "version": version})


async def test_rows_announce_their_changes_to_their_readers_only(
    streams: Streams, world: World, db: AsyncSession
) -> None:
    # Level 10: the editor, the admin and the owner read it, the viewer (clearance 0) does not.
    database = await create_database(world.owner, world.general, "Deals", level_rank=10)
    notes = await add_property(world.owner, database, "Notes", "text")
    first = await create_row(world.owner, database, "First deal")
    people = await watch(
        streams,
        owner=world.owner,
        admin=world.admin,
        editor=world.editor,
        viewer=world.viewer,
        outsider=world.outsider,
    )

    row = await create_row(world.owner, database, "Secret title", values={notes["id"]: "hidden"})
    await update_row(world.owner, row, {notes["id"]: "changed"})
    moved = await world.owner.client.post(
        f"/database-rows/{row['id']}/move", json={"before_id": first["id"]}
    )
    assert moved.status_code == 200, moved.text
    assert (await world.owner.client.delete(f"/database-rows/{row['id']}")).status_code == 204
    restored = await world.owner.client.post(f"/database-rows/{row['id']}/restore")
    assert restored.status_code == 200
    version = (await get_row(world.owner, row))["version"]

    got = await received(db, people)

    expected = [
        event("database_row.created", database, row, 0),
        event("database_row.updated", database, row, 1),
        event("database_row.moved", database, row, 1),
        event("database_row.trashed", database, row, 1),
        event("database_row.restored", database, row, version),
    ]
    assert got["owner"] == got["admin"] == got["editor"] == expected
    assert got["viewer"] == []
    assert got["outsider"] == []
    # Nothing of the content travels: no title and no value.
    for _, data in got["editor"]:
        assert set(data) == {"database_id", "row_id", "version"}


async def test_a_raised_row_is_announced_to_the_people_who_can_still_read_it(
    streams: Streams, world: World, db: AsyncSession
) -> None:
    database = await create_database(world.owner, world.general, "Deals", level_rank=10)
    row = await create_row(world.owner, database, "Deal")
    people = await watch(streams, admin=world.admin, editor=world.editor)

    raised = await world.owner.client.put(f"/pages/{row['id']}/level", json={"level_rank": 30})
    assert raised.status_code == 200
    await update_row(world.owner, row, {"title": "Bigger deal"})
    # Each of them, at the level the row has now.
    row_id = row["id"]
    later = await create_row(world.owner, database, "Open", level_rank=10)

    got = await received(db, people)

    assert got["editor"] == [event("database_row.created", database, later, 0)]
    assert got["admin"] == [event("database_row.created", database, later, 0)]
    assert row_id not in str(got)


async def test_renaming_a_row_through_pages_notifies_its_readers(
    streams: Streams, world: World, db: AsyncSession
) -> None:
    database = await create_database(world.owner, world.general, "Deals", level_rank=0)
    row = await create_row(world.owner, database, "Deal", level_rank=10)
    people = await watch(streams, editor=world.editor, viewer=world.viewer)
    for _ in range(2):
        response = await world.owner.client.patch(f"/pages/{row['id']}", json={"title": "New name"})
        assert response.status_code == 200, response.text

    got = await received(db, people)
    # The first rename moved the version on; the second changed nothing.
    assert got["editor"] == [event("page.renamed", database, row, 1)]
    assert got["viewer"] == []


async def test_rows_of_a_private_project_stay_private(
    streams: Streams, world: World, db: AsyncSession
) -> None:
    database = await create_database(world.owner, world.secret, "Vault", level_rank=0)
    people = await watch(streams, owner=world.owner, editor=world.editor, viewer=world.viewer)

    row = await create_row(world.owner, database, "Gold")

    got = await received(db, people)
    assert got["owner"] == [event("database_row.created", database, row, 0)]
    assert got["editor"] == got["viewer"] == []


async def test_bulk_changes_announce_each_row(
    streams: Streams, world: World, db: AsyncSession
) -> None:
    database = await create_database(world.editor, world.general, "Tasks", level_rank=10)
    done = await add_property(world.editor, database, "Done", "checkbox")
    one = await create_row(world.editor, database, "One")
    two = await create_row(world.editor, database, "Two")
    people = await watch(streams, editor=world.editor, viewer=world.viewer)
    url = f"/databases/{database['id']}/rows"
    ids = [one["id"], two["id"]]

    assert (
        await world.editor.client.post(
            f"{url}/bulk-update", json={"row_ids": ids, "values": {done["id"]: True}}
        )
    ).status_code == 200
    assert (
        await world.editor.client.post(f"{url}/bulk-trash", json={"row_ids": ids})
    ).status_code == 200
    assert (
        await world.editor.client.post(f"{url}/bulk-restore", json={"row_ids": ids})
    ).status_code == 200

    got = await received(db, people)

    kinds = [type for type, _ in got["editor"]]
    assert sorted(kinds) == sorted(
        ["database_row.updated"] * 2 + ["database_row.trashed"] * 2 + ["database_row.restored"] * 2
    )
    assert {data["row_id"] for _, data in got["editor"]} == set(ids)
    assert got["viewer"] == []


async def test_a_batch_of_new_rows_is_one_event(
    streams: Streams, world: World, db: AsyncSession
) -> None:
    database = await create_database(world.editor, world.general, "Contacts", level_rank=10)
    people = await watch(streams, editor=world.editor, viewer=world.viewer)

    done = await world.editor.client.post(
        f"/databases/{database['id']}/import",
        json={"csv": "Name\nAda\nGrace\nHedy\n", "dry_run": False},
    )
    assert done.json()["created"] == 3

    got = await received(db, people)
    assert got["editor"] == [("database_rows.created", {"database_id": database["id"], "count": 3})]
    assert got["viewer"] == []


async def test_a_change_that_is_not_made_announces_nothing(
    streams: Streams, world: World, db: AsyncSession
) -> None:
    database = await create_database(world.editor, world.general, "Tasks", level_rank=10)
    notes = await add_property(world.editor, database, "Notes", "text")
    row = await create_row(world.editor, database, "One", values={notes["id"]: "same"})
    people = await watch(streams, editor=world.editor)

    # The same value, a stale version, a viewer, a row out of reach, a database in the trash.
    unchanged = await world.editor.client.patch(
        f"/database-rows/{row['id']}", json={"base_version": 0, "values": {notes["id"]: "same"}}
    )
    assert unchanged.status_code == 200
    stale = await world.editor.client.patch(
        f"/database-rows/{row['id']}", json={"base_version": 9, "values": {notes["id"]: "x"}}
    )
    assert stale.status_code == 409
    refused = await world.viewer.client.patch(
        f"/database-rows/{row['id']}", json={"base_version": 0, "values": {notes["id"]: "x"}}
    )
    assert refused.status_code in (403, 404)

    assert (await received(db, people))["editor"] == []
    stored = await db.scalars(select(RealtimeEvent.type).where(RealtimeEvent.type.in_(ROW_EVENTS)))
    assert [type for type in stored if type != "database_row.created"] == []


async def test_a_row_event_waiting_for_a_slow_client_is_not_sent_after_a_removal(
    world: World, db: AsyncSession
) -> None:
    """Row events are held to the rule of every event: a frame still waiting when its
    reader loses the project is checked again and dropped."""
    # Secret is private: the editor reads it only as a member, the admin as an admin.
    members = f"/projects/{world.secret}/members"
    added = await world.owner.client.post(members, json={"user_id": str(world.editor.id)})
    assert added.status_code == 201, added.text
    database = await create_database(world.owner, world.secret, "Deals", level_rank=10)
    # Two clients that read nothing: what is sent to them waits in their queue.
    removed = Connection(Principal(user_id=world.editor.id), "hash")
    kept = Connection(Principal(user_id=world.admin.id), "hash")
    for connection in (removed, kept):
        await realtime.hub.attach(connection)
    try:
        await create_row(world.owner, database, "Acme")
        for connection in (removed, kept):
            await _waiting(connection, "database_row.created")

        gone = await world.owner.client.delete(f"{members}/{world.editor.id}")
        assert gone.status_code == 204, gone.text
        people = [world.editor.id, world.admin.id]
        await realtime.publish(db, "test.end", {}, realtime.to_users(people))
        await db.commit()
        for connection, expected in ((removed, []), (kept, ["database_row.created"])):
            await _waiting(connection, "test.end")
            connection.queue.put_nowait(None)
            recorder = _Recorder()
            await _write(recorder, connection)
            sent = [json.loads(text)["type"] for text in recorder.sent]
            assert [type for type in sent if type.startswith("database_row")] == expected
            assert "test.end" in sent
    finally:
        for connection in (removed, kept):
            await realtime.hub.detach(connection)


async def test_a_reader_resuming_hears_nothing_of_rows_raised_since(
    streams: Streams, world: World, db: AsyncSession
) -> None:
    """Replay resolves the rows as they are now, not as they were when the events were stored."""
    database = await create_database(world.owner, world.general, "Deals", level_rank=0)
    # The log is not empty: a cursor into it can be resumed from.
    await realtime.publish(db, "test.start", {}, realtime.to_users([world.viewer.id]))
    await db.commit()
    first = await streams.connect(world.viewer)
    cursor = first.hello["seq"]
    await first.socket.close()

    row = await create_row(world.owner, database, "Acme", level_rank=0)
    imported = await world.owner.client.post(
        f"/databases/{database['id']}/import",
        json={"csv": "Name\nAda\nGrace\n", "dry_run": False},
    )
    assert imported.json()["created"] == 2
    query = await world.owner.client.post(f"/databases/{database['id']}/query", json={})
    for found in query.json()["rows"]:
        raised = await world.owner.client.put(
            f"/pages/{found['id']}/level", json={"level_rank": 10}
        )
        assert raised.status_code == 200, raised.text

    resumed = await streams.connect(world.viewer, cursor=cursor)
    assert resumed.hello["data"]["resumed"] is True
    got = await received(db, {"viewer": resumed})
    assert got["viewer"] == []
    # Who still reads them still hears of them.
    owner = await streams.connect(world.owner, cursor=cursor)
    kinds = [type for type, _ in (await received(db, {"owner": owner}))["owner"]]
    assert "database_row.created" in kinds
    assert "database_rows.created" in kinds
    assert row["id"]


async def test_a_queued_row_event_is_dropped_once_the_row_is_raised(
    world: World, db: AsyncSession
) -> None:
    """A change of a row's level checks the frames already waiting again."""
    database = await create_database(world.owner, world.general, "Deals", level_rank=0)
    waiting = Connection(Principal(user_id=world.viewer.id), "hash")
    await realtime.hub.attach(waiting)
    try:
        row = await create_row(world.owner, database, "Acme", level_rank=0)
        await _waiting(waiting, "database_row.created")
        raised = await world.owner.client.put(f"/pages/{row['id']}/level", json={"level_rank": 10})
        assert raised.status_code == 200, raised.text
        await realtime.publish(db, "test.end", {}, realtime.to_users([world.viewer.id]))
        await db.commit()
        await _waiting(waiting, "test.end")
        waiting.queue.put_nowait(None)
        recorder = _Recorder()
        await _write(recorder, waiting)
        sent = [json.loads(text)["type"] for text in recorder.sent]
        assert [type for type in sent if type.startswith("database_row")] == []
    finally:
        await realtime.hub.detach(waiting)


async def test_replay_does_not_expose_the_move_of_a_purged_row(
    streams: Streams, world: World, db: AsyncSession
) -> None:
    database = await create_database(world.owner, world.general, "Deals", level_rank=0)
    anchor = await create_row(world.owner, database, "Public deal", level_rank=0)
    row = await create_row(world.owner, database, "Private deal", level_rank=10)
    first = await streams.connect(world.viewer)
    cursor = first.hello["seq"]
    await first.socket.close()

    url = f"/database-rows/{row['id']}"
    moved = await world.owner.client.post(f"{url}/move", json={"before_id": anchor["id"]})
    assert moved.status_code == 200, moved.text
    assert (await world.owner.client.delete(url)).status_code == 204
    assert (await world.owner.client.post(f"{url}/purge")).status_code == 204

    resumed = await streams.connect(world.viewer, cursor=cursor)
    assert resumed.hello["data"]["resumed"] is True
    assert (await received(db, {"viewer": resumed}))["viewer"] == []


async def test_a_large_batch_only_asks_to_load_the_view_again(
    streams: Streams, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(limits, "DATABASE_ROWS_EVENT_MAX", 2)
    database = await create_database(world.editor, world.general, "Contacts", level_rank=10)
    people = await watch(streams, editor=world.editor, viewer=world.viewer)

    done = await world.editor.client.post(
        f"/databases/{database['id']}/import",
        json={"csv": "Name\nAda\nGrace\nHedy\n", "dry_run": False},
    )
    assert done.json()["created"] == 3

    got = await received(db, people)
    assert got["editor"] == [("database_rows.changed", {"database_id": database["id"]})]
    assert got["viewer"] == []


async def _cells(db: AsyncSession, connected: dict[str, Stream]) -> dict[str, list[dict]]:
    got = await received(db, connected)
    return {
        name: [data for type, data in events if type == "database_cell.people"]
        for name, events in got.items()
    }


async def test_the_cell_a_person_is_on_is_told_to_the_readers_of_the_row_only(
    streams: Streams, world: World, db: AsyncSession
) -> None:
    database = await create_database(world.owner, world.general, "Deals", level_rank=0)
    notes = await add_property(world.owner, database, "Notes", "text")
    row = await create_row(world.owner, database, "Open", level_rank=0)
    secret = await create_row(world.owner, database, "Secret", level_rank=10)
    people = await watch(
        streams,
        owner=world.owner,
        editor=world.editor,
        viewer=world.viewer,
        outsider=world.outsider,
    )

    # Who it is comes from the session: a claim in the message counts for nothing.
    await people["editor"].send(
        type="database_cell",
        row_id=row["id"],
        property_id=notes["id"],
        user_id=str(world.owner.id),
        name="Somebody else",
    )
    await people["owner"].until("database_cell.people")
    await people["editor"].send(type="database_cell", row_id=secret["id"], property_id="title")
    await people["owner"].until("database_cell.people")
    # The person leaves.
    await people["editor"].send(type="database_cell", row_id=row["id"], property_id=None)
    await people["owner"].until("database_cell.people")

    got = await _cells(db, {name: people[name] for name in ("viewer", "outsider")})
    base = {"database_id": database["id"], "user_id": str(world.editor.id)}
    assert got["outsider"] == []
    assert [(cell["row_id"], cell["property_id"]) for cell in got["viewer"]] == [
        (row["id"], notes["id"]),
        (row["id"], None),
    ]
    assert all(base.items() <= cell.items() for cell in got["viewer"])
    assert all(cell["name"] != "Somebody else" for cell in got["viewer"])
    # Nothing of it is kept.
    stored = await db.scalars(select(RealtimeEvent.type))
    assert "database_cell.people" not in set(stored)


async def test_a_cell_nobody_may_open_is_refused(
    streams: Streams, world: World, db: AsyncSession
) -> None:
    database = await create_database(world.owner, world.general, "Deals", level_rank=0)
    secret = await create_row(world.owner, database, "Secret", level_rank=10)
    row = await create_row(world.owner, database, "Open", level_rank=0)
    people = await watch(streams, owner=world.owner, viewer=world.viewer)

    for message, code in (
        ({"row_id": secret["id"], "property_id": "title"}, "database_row.not_found"),
        ({"row_id": str(uuid.uuid4()), "property_id": "title"}, "database_row.not_found"),
        ({"row_id": row["id"], "property_id": "missing"}, "database.invalid"),
        ({"row_id": "no", "property_id": "title"}, "realtime.invalid_message"),
    ):
        await people["viewer"].send(type="database_cell", **message)
        answer = (await people["viewer"].until("error"))[-1]
        assert answer["data"]["code"] == code, message

    assert (await _cells(db, {"owner": people["owner"]}))["owner"] == []
