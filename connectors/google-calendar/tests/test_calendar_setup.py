"""Guided setup: the form, check, discover and estimate."""

import pytest
from calendar_fakes import API, calendar, connect, event
from pydantic import ValidationError
from syna_connector_google_calendar import SCOPE, CalendarConfig, GoogleCalendarConnector
from syna_connector_google_common.testing import ACCESS_TOKEN, TOKEN_URL


def test_the_form_defaults_to_the_google_account_in_syna():
    described = GoogleCalendarConnector.manifest.describe()
    assert described["key"] == "google_calendar"
    assert described["discovery_field"] == "calendars"
    assert described["capabilities"] == ["discovery", "pull"]
    config = CalendarConfig()
    assert config.auth == "account"
    assert (config.calendars, config.past_days, config.future_days, config.prep_minutes) == (
        ["primary"],
        30,
        60,
        30,
    )


def test_calendars_are_cleaned_and_one_is_needed():
    assert CalendarConfig(
        calendars=[" primary ", "primary", "", "x@group.calendar.google.com"]
    ).calendars == [
        "primary",
        "x@group.calendar.google.com",
    ]
    with pytest.raises(ValidationError, match="at least one calendar"):
        CalendarConfig(calendars=[" "])


async def test_check_names_the_calendars_and_the_window():
    source = calendar()
    run = connect(source)
    result = await run.check()
    assert result.ok
    assert result.message == (
        "Connected to ada@acme.example. Imported: the events from 30 days ago to 60 days ahead."
    )
    token, *calls = source.requests
    assert str(token.url) == TOKEN_URL
    assert "refresh_token" in token.content.decode()
    assert all(r.headers["Authorization"] == f"Bearer {ACCESS_TOKEN}" for r in calls)
    run.assert_no_secret_leaked(result)


async def test_check_explains_a_calendar_it_cannot_read():
    source = calendar()
    source.add("GET", f"{API}/calendars/missing%40group.calendar.google.com", status=404, json={})
    result = await connect(
        source, calendars=["primary", "missing@group.calendar.google.com"]
    ).check()
    assert not result.ok
    assert "missing@group.calendar.google.com" in result.message
    assert result.fix
    assert "Integrate calendar" in result.fix


async def test_discover_lists_the_calendars_of_the_account():
    source = calendar()
    source.add(
        "GET",
        f"{API}/users/me/calendarList",
        json={
            "items": [
                {"id": "ada@acme.example", "summary": "ada@acme.example", "primary": True},
                {
                    "id": "team@group.calendar.google.com",
                    "summary": "Team",
                    "summaryOverride": "Our team",
                },
            ]
        },
    )
    found = await connect(source).discover()
    assert [(resource.id, resource.name) for resource in found] == [
        ("primary", "ada@acme.example"),
        ("team@group.calendar.google.com", "Our team"),
    ]


async def test_estimate_counts_the_events_of_the_window():
    estimate = await connect(calendar(event("a"), event("b"), event("c"))).estimate()
    assert estimate is not None
    assert estimate.items == 3


def test_the_scope_is_read_only():
    assert SCOPE == "https://www.googleapis.com/auth/calendar.readonly"
