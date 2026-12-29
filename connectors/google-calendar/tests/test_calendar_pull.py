"""Syncing events: the first window, the changes after it, and what an event becomes."""

import pytest
from calendar_fakes import API, EVENTS, calendar, connect, event, listings, page
from syna_connector_google_common.testing import add_token
from syna_connector_sdk import InvalidConfigurationError
from syna_connector_sdk.testing import MockSource


async def test_the_first_sync_lists_the_window_of_each_calendar():
    source = calendar(event("ev1"))
    source.add(
        "GET", f"{API}/calendars/team%40group.calendar.google.com/events", json=page(event("t1"))
    )
    result = await connect(source, calendars=["primary", "team@group.calendar.google.com"]).pull()
    assert [item.external_id for item in result.upserts] == [
        "primary/ev1",
        "team@group.calendar.google.com/t1",
    ]
    first, second = listings(source)
    assert first == {
        "timeMin": "2026-11-01T08:00:00Z",
        "timeMax": "2027-01-30T08:00:00Z",
        "singleEvents": "true",
        "maxResults": "250",
    }
    assert second["timeMin"] == first["timeMin"]
    assert result.cursor == {
        "calendars": ["primary", "team@group.calendar.google.com"],
        "updated_min": "2026-12-01T07:55:00Z",
        "until": "2027-01-30T08:00:00Z",
    }


async def test_an_event_keeps_its_attendees_links_and_description_as_data():
    result = await connect(calendar(event())).pull()
    (item,) = result.upserts
    assert item.type == "event"
    assert item.title == "Acme renewal"
    assert item.url == "https://www.google.com/calendar/event?eid=ev1"
    assert item.author is not None
    assert item.author.name == "Ada Lovelace"
    meta = item.metadata
    assert meta["start"] == "2026-12-02T09:00:00Z"
    assert meta["end"] == "2026-12-02T09:30:00Z"
    assert meta["all_day"] is False
    assert meta["time_zone"] == "Europe/Rome"
    assert meta["conference"] == "https://meet.google.com/abc-defg-hij"
    assert meta["attendees"] == [
        {
            "email": "ada@acme.example",
            "name": "Ada Lovelace",
            "response": "accepted",
            "organizer": True,
            "optional": False,
            "self": True,
        },
        {
            "email": "grace@client.example",
            "name": "Grace Hopper",
            "response": "tentative",
            "organizer": False,
            "optional": False,
            "self": False,
        },
    ]
    assert meta["links"] == [
        {"url": "https://meet.google.com/abc-defg-hij", "label": "Google Meet"},
        {"url": "https://docs.example.com/acme", "label": "Link"},
    ]
    assert "- Grace Hopper (grace@client.example): tentative" in item.body
    assert "Agenda: pricing and the Q1 rollout.\nNotes: https://docs.example.com/acme" in item.body
    assert "<b>" not in item.body
    assert "room-1" not in item.body


async def test_an_all_day_event_keeps_its_day():
    result = await connect(
        calendar(event(start={"date": "2026-12-03"}, end={"date": "2026-12-04"}))
    ).pull()
    meta = result.upserts[0].metadata
    assert (meta["start"], meta["end"], meta["all_day"]) == ("2026-12-03", "2026-12-04", True)


async def test_what_is_not_a_meeting_is_left_out_and_a_cancelled_event_is_deleted():
    result = await connect(
        calendar(
            event("ooo", eventType="outOfOffice"),
            event("home", eventType="workingLocation"),
            event("gone", status="cancelled"),
            event("kept"),
        )
    ).pull()
    assert [item.external_id for item in result.upserts] == ["primary/kept"]
    assert result.deletes == ["primary/gone"]


async def test_every_page_is_read():
    source = MockSource()
    add_token(source)
    source.add("GET", EVENTS, params={"pageToken": "p2"}, json=page(event("ev2")))
    source.add("GET", EVENTS, json=page(event("ev1"), token="p2"))
    result = await connect(source).pull()
    assert [item.external_id for item in result.upserts] == ["primary/ev1", "primary/ev2"]


async def test_later_syncs_ask_for_changes_and_the_days_that_entered_the_window():
    source = MockSource()
    add_token(source)
    source.add(
        "GET",
        EVENTS,
        params={"showDeleted": "true"},
        json=page(event("moved"), event("gone", status="cancelled")),
    )
    source.add("GET", EVENTS, params={"showDeleted": "true", "singleEvents": "false"}, json=page())
    source.add("GET", EVENTS, json=page(event("new")))
    cursor = {
        "calendars": ["primary"],
        "updated_min": "2026-11-30T07:55:00Z",
        "until": "2027-01-29T08:00:00Z",
    }
    result = await connect(source).pull(cursor)
    assert [item.external_id for item in result.upserts] == ["primary/moved", "primary/new"]
    assert result.deletes == ["primary/gone"]
    changed, _, entered = listings(source)
    assert changed == {
        "timeMin": "2026-11-01T08:00:00Z",
        "timeMax": "2027-01-29T08:00:00Z",
        "updatedMin": "2026-11-30T07:55:00Z",
        "showDeleted": "true",
        "singleEvents": "true",
        "maxResults": "250",
    }
    assert (entered["timeMin"], entered["timeMax"]) == (
        "2027-01-29T08:00:00Z",
        "2027-01-30T08:00:00Z",
    )
    assert "updatedMin" not in entered
    assert result.cursor["updated_min"] == "2026-12-01T07:55:00Z"


async def test_an_event_moved_out_of_the_window_leaves_or_is_updated_where_it_is():
    def at(day: str, **over):
        return {
            "start": {"dateTime": f"{day}T10:00:00Z"},
            "end": {"dateTime": f"{day}T11:00:00Z"},
            **over,
        }

    source = MockSource()
    add_token(source)
    source.add("GET", EVENTS, params={"showDeleted": "true"}, json=page())
    source.add(
        "GET",
        EVENTS,
        params={"showDeleted": "true", "singleEvents": "false"},
        json=page(
            event("postponed", **at("2027-03-01")),
            event("earlier", **at("2026-09-01")),
            event("inside"),
            event("series", recurrence=["RRULE:FREQ=WEEKLY"], **at("2027-03-01")),
            event(
                "across",
                start={"dateTime": "2027-01-30T07:00:00Z"},
                end={"dateTime": "2027-01-30T09:00:00Z"},
            ),
            event("day", start={"date": "2027-02-10"}, end={"date": "2027-02-11"}),
            event("dropped", status="cancelled", **at("2026-09-02")),
        ),
    )
    cursor = {
        "calendars": ["primary"],
        "updated_min": "2026-11-30T07:55:00Z",
        "until": "2027-01-30T08:00:00Z",
    }
    result = await connect(source).pull(cursor)
    # Past the end of the window it leaves Syna; before its start it is updated where it is.
    assert result.deletes == ["primary/postponed", "primary/day", "primary/dropped"]
    assert [item.external_id for item in result.upserts] == ["primary/earlier"]
    assert result.upserts[0].metadata["start"] == "2026-09-01T10:00:00Z"
    _, moved = listings(source)
    assert moved == {
        "updatedMin": "2026-11-30T07:55:00Z",
        "showDeleted": "true",
        "singleEvents": "false",
        "maxResults": "250",
    }


async def test_a_cancelled_event_without_times_leaves_once():
    source = MockSource()
    add_token(source)
    source.add(
        "GET",
        EVENTS,
        params={"showDeleted": "true", "timeMin": "2026-11-01T08:00:00Z"},
        json=page(event("inside", status="cancelled")),
    )
    bare = {"id": "bare", "status": "cancelled"}
    source.add(
        "GET",
        EVENTS,
        params={"showDeleted": "true", "singleEvents": "false"},
        json=page(bare, event("inside", status="cancelled")),
    )
    cursor = {
        "calendars": ["primary"],
        "updated_min": "2026-11-30T07:55:00Z",
        "until": "2027-01-30T08:00:00Z",
    }
    result = await connect(source).pull(cursor)
    # Google keeps no times for many a cancelled event: it leaves wherever it was, and
    # one the changes of the window took out is not taken out again.
    assert result.deletes == ["primary/inside", "primary/bare"]


async def test_changes_google_no_longer_keeps_list_the_window_again():
    source = MockSource()
    add_token(source)
    source.add(
        "GET", EVENTS, params={"showDeleted": "true"}, status=410, json={"error": {"code": 410}}
    )
    source.add("GET", EVENTS, json=page(event("ev1")))
    cursor = {
        "calendars": ["primary"],
        "updated_min": "2026-01-01T00:00:00Z",
        "until": "2027-01-30T08:00:00Z",
    }
    result = await connect(source).pull(cursor)
    assert [item.external_id for item in result.upserts] == ["primary/ev1"]
    assert "updatedMin" not in listings(source)[-1]


async def test_a_calendar_taken_out_takes_its_events_with_it():
    source = calendar(event("ev1"))
    cursor = {
        "calendars": ["primary", "old@group.calendar.google.com"],
        "updated_min": "2026-11-30T07:55:00Z",
        "until": "2027-01-30T08:00:00Z",
    }
    result = await connect(source).pull(cursor)
    assert result.deletes == ["old@group.calendar.google.com/"]
    # The selection changed: the window is listed again, without changes only.
    assert "updatedMin" not in listings(source)[0]


async def test_the_account_method_needs_the_google_account_of_the_owner():
    source = MockSource()
    run = connect(source, auth="account", client_id=None)
    with pytest.raises(InvalidConfigurationError, match="Google account in Syna"):
        await run.pull()
    assert source.requests == []


async def test_a_long_listing_is_stored_a_page_at_a_time_without_moving_the_position():
    source = calendar(*(event(f"ev{number}") for number in range(600)))
    result = await connect(source).pull()
    assert len(result.upserts) == 600
    assert result.checkpoints[:-1] == [{}, {}]
    assert result.cursor["calendars"] == ["primary"]
