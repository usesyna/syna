"""Google Calendar API objects and a mocked Google Calendar, trimmed to what the connector reads."""

from datetime import UTC, datetime
from typing import Any

from syna_connector_google_calendar import GoogleCalendarConnector
from syna_connector_google_common.testing import OAUTH_CONFIG, OAUTH_SECRETS, add_token
from syna_connector_sdk.testing import ConnectorTester, MockSource

API = "https://www.googleapis.com/calendar/v3"
EVENTS = f"{API}/calendars/primary/events"
CONFIG = {**OAUTH_CONFIG, "calendars": ["primary"]}
SECRETS = OAUTH_SECRETS
#: The time the tests run at: 2026-12-01 08:00 UTC.
NOW = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)


def clock() -> datetime:
    return NOW


def event(event_id: str = "ev1", **over: Any) -> dict[str, Any]:
    return {
        "id": event_id,
        "status": "confirmed",
        "htmlLink": f"https://www.google.com/calendar/event?eid={event_id}",
        "created": "2026-11-20T10:00:00.000Z",
        "updated": "2026-11-25T10:00:00.000Z",
        "summary": "Acme renewal",
        "description": "Agenda: pricing and the <b>Q1 rollout</b>.<br>Notes: https://docs.example.com/acme",
        "location": "Room 1",
        "organizer": {"email": "ada@acme.example", "displayName": "Ada Lovelace", "self": True},
        "start": {"dateTime": "2026-12-02T10:00:00+01:00", "timeZone": "Europe/Rome"},
        "end": {"dateTime": "2026-12-02T10:30:00+01:00", "timeZone": "Europe/Rome"},
        "attendees": [
            {
                "email": "ada@acme.example",
                "displayName": "Ada Lovelace",
                "organizer": True,
                "self": True,
                "responseStatus": "accepted",
            },
            {
                "email": "Grace@Client.example",
                "displayName": "Grace Hopper",
                "responseStatus": "tentative",
            },
            {
                "email": "room-1@resource.calendar.google.com",
                "resource": True,
                "responseStatus": "accepted",
            },
        ],
        "hangoutLink": "https://meet.google.com/abc-defg-hij",
        "eventType": "default",
        **over,
    }


def page(*events: dict[str, Any], token: str | None = None) -> dict[str, Any]:
    answer: dict[str, Any] = {"kind": "calendar#events", "items": list(events)}
    if token:
        answer["nextPageToken"] = token
    return answer


def calendar(*events: dict[str, Any]) -> MockSource:
    source = MockSource()
    add_token(source)
    source.add(
        "GET",
        f"{API}/calendars/primary",
        json={"id": "ada@acme.example", "summary": "ada@acme.example"},
    )
    source.add("GET", EVENTS, json=page(*events))
    return source


def connect(source: MockSource, **config: Any) -> ConnectorTester:
    return ConnectorTester(
        GoogleCalendarConnector(clock=clock),
        source=source,
        config={**CONFIG, **config},
        secrets=SECRETS,
    )


def listings(source: MockSource) -> list[dict[str, str]]:
    """The query of every request for events, in order."""
    return [
        dict(request.url.params)
        for request in source.requests
        if request.url.path.endswith("/events")
    ]
