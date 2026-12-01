"""Meeting prep: the prep page of a meeting for its reader, and the notice before it starts."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from syna_connector_google_calendar import SCOPE as CALENDAR_SCOPE

from syna.connections import engine, service
from syna.meeting_prep import service as prep_service
from syna.memory import service as memory
from syna.memory.content import SourceItem
from syna.memory.models import MemoryItem
from syna.notifications.email import headline
from syna.notifications.models import Notification
from syna.search import service as search_service

from .calendar_support import (
    calendar,
    connect_google,
    event,
    event_item,
    google,
    personal_calendar,
    synced_calendar,
)
from .conftest import World

__all__ = ["google"]


# --- The prep page ------------------------------------------------------------


async def add_note(
    db: AsyncSession,
    project_id: str,
    title: str,
    body: str,
    *,
    item_type: str = "note",
    **meta: Any,
) -> MemoryItem:
    result = await memory.upsert_source_item(
        db,
        connection_id=uuid.UUID(int=7),
        project_id=uuid.UUID(project_id),
        level_rank=0,
        source_type="transcripts",
        item=SourceItem(
            external_id=str(uuid.uuid4()), type=item_type, title=title, body=body, metadata=meta
        ),
    )
    await db.commit()
    return result.item


async def add_fact(db: AsyncSession, world: World, project_id: str, body: str) -> MemoryItem:
    fact = await memory.create_fact(
        db, world.owner.principal, body=body, project_id=uuid.UUID(project_id)
    )
    await db.commit()
    return fact


async def test_the_prep_gathers_only_what_the_reader_can_read(
    db: AsyncSession, world: World, google: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def never_embedded(*args: object, **kwargs: object) -> None:
        raise AssertionError("the words of an event went to an embedding model")

    # The words of the event are looked up as words: they never leave for a model.
    monkeypatch.setattr(search_service, "_query_vectors", never_embedded)
    await connect_google(db, world.editor, CALENDAR_SCOPE)
    start = datetime.now(UTC) + timedelta(days=1)
    connection = await synced_calendar(db, world, calendar(event(world.editor, start)))
    item = await event_item(db, connection)

    known = await add_fact(db, world, world.general, "Grace Hopper leads procurement at Client.")
    await add_fact(db, world, world.secret, "Grace Hopper asked for a confidential discount.")
    topic = await add_fact(db, world, world.general, "The Acme renewal is due in January.")
    note = await add_note(db, world.general, "Renewal pricing for Acme", "Acme renewal pricing.")
    meeting = await add_note(
        db,
        world.general,
        "Kickoff with Client",
        "## Action items\n\n- [ ] Send the pricing sheet (Grace Hopper)\n"
        "- [x] Share the contract (Grace Hopper)\n- [ ] Book a room (Someone Else)\n",
        item_type="transcript",
        participants=["Grace Hopper", "Olivia Owner"],
    )
    await add_note(
        db,
        world.secret,
        "Secret call with Client",
        "## Action items\n\n- [ ] Prepare the secret offer (Grace Hopper)\n",
        item_type="transcript",
        participants=["Grace Hopper"],
    )

    response = await world.editor.client.get(f"/memory/items/{item.id}/prep")

    assert response.status_code == 200, response.text
    prep = response.json()
    assert prep["start"] == item.meta["start"]
    assert prep["conference"] == "https://meet.google.com/abc-defg-hij"
    # The reader is not among the people to prepare for; a member is named.
    grace, vera = prep["attendees"]
    assert (grace["name"], grace["user_id"]) == ("Grace Hopper", None)
    assert (vera["email"], vera["user_id"]) == ("viewer@example.com", str(world.viewer.id))
    assert [fact["item_id"] for fact in grace["facts"]] == [str(known.id)]
    assert str(topic.id) in [fact["item_id"] for fact in prep["facts"]]
    related = [source["item_id"] for source in prep["related"]]
    assert str(note.id) in related
    assert str(item.id) not in related
    assert [source["item_id"] for source in prep["previous_meetings"]] == [str(meeting.id)]
    assert [(action["text"], action["owner_name"]) for action in prep["open_actions"]] == [
        ("Send the pricing sheet", "Grace Hopper")
    ]
    assert prep["open_actions"][0]["meeting"]["item_id"] == str(meeting.id)
    assert "confidential" not in response.text
    assert "secret offer" not in response.text


async def test_the_prep_is_for_meetings_the_reader_can_open(
    db: AsyncSession, world: World, google: None
) -> None:
    await connect_google(db, world.editor, CALENDAR_SCOPE)
    start = datetime.now(UTC) + timedelta(days=1)
    connection = await synced_calendar(db, world, calendar(event(world.editor, start)))
    item = await event_item(db, connection)
    note = await add_note(db, world.general, "Not a meeting", "Text.")

    hidden = await world.viewer.client.get(f"/memory/items/{item.id}/prep")
    assert hidden.status_code == 404
    other = await world.editor.client.get(f"/memory/items/{note.id}/prep")
    assert (other.status_code, other.json()["code"]) == (404, "meeting_prep.not_a_meeting")


# --- The notice before a meeting -----------------------------------------------


async def test_the_owner_is_told_before_a_meeting_once_per_start(
    db: AsyncSession, world: World, google: None
) -> None:
    await connect_google(db, world.editor, CALENDAR_SCOPE)
    now = datetime.now(UTC).replace(microsecond=0)
    soon = now + timedelta(minutes=20)
    source = calendar(
        event(world.editor, soon),
        event(world.editor, now + timedelta(hours=3), id="later"),
        event(world.editor, now + timedelta(minutes=10), id="alone", attendees=[]),
        event(
            world.editor,
            now + timedelta(minutes=10),
            id="declined",
            attendees=[
                {"email": world.editor.email, "self": True, "responseStatus": "declined"},
                {"email": "grace@client.example"},
            ],
        ),
    )
    connection = await synced_calendar(db, world, source)

    assert await prep_service.notify_upcoming(db, now) == 1
    await db.commit()
    assert await prep_service.notify_upcoming(db, now + timedelta(minutes=5)) == 0
    await db.commit()

    notice = (
        await db.scalars(select(Notification).where(Notification.kind == "meeting_prep"))
    ).one()
    item = (
        await db.scalars(
            select(MemoryItem).where(
                MemoryItem.connection_id == connection.id, MemoryItem.external_id == "primary/ev1"
            )
        )
    ).one()
    assert (notice.user_id, notice.source_type, notice.source_id) == (
        world.editor.id,
        "memory_item",
        item.id,
    )
    listed = (await world.editor.client.get("/notifications")).json()
    assert [entry["kind"] for entry in listed["items"]] == ["meeting_prep"]

    # Moved later, the meeting is announced again when its new time comes.
    item.meta = {**item.meta, "start": (soon + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")}
    await db.commit()
    assert await prep_service.notify_upcoming(db, now + timedelta(hours=1)) == 1


async def test_no_notice_when_the_owner_turned_it_off(
    db: AsyncSession, world: World, google: None
) -> None:
    await connect_google(db, world.editor, CALENDAR_SCOPE)
    now = datetime.now(UTC).replace(microsecond=0)
    connection = await personal_calendar(db, world, prep_minutes=0)
    source = calendar(event(world.editor, now + timedelta(minutes=5)))
    await service.activate(db, world.editor.principal, connection.id, transport=source.transport)
    await db.commit()
    await engine.run_sync(connection.id, force=True, transport=source.transport)

    assert await prep_service.notify_upcoming(db, now) == 0


def test_the_notice_names_the_meeting_outside_the_app() -> None:
    assert (
        headline("en", None, "meeting_prep", "Acme renewal") == "Prep for “Acme renewal” is ready"
    )
    assert headline("it", None, "meeting_prep", None) == "La preparazione della riunione è pronta"
