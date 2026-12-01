"""Google faked for the Google Calendar connector: its token endpoint and the Calendar API."""

import uuid
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from syna_connector_sdk.testing import MockSource

from syna import crypto
from syna.config import get_settings
from syna.connections import engine, service
from syna.connections.models import Connection, ConnectionScope
from syna.google import oauth
from syna.google.models import GoogleAccount
from syna.memory.models import MemoryItem

from .conftest import Actor, World

CLIENT_ID = "1234-syna-test.apps.googleusercontent.com"
CLIENT_SECRET = "google-client-secret"
REFRESH_TOKEN = "1//calendar-refresh-token"
TOKEN_URL = "https://oauth2.googleapis.com/token"
EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
CALENDAR_URL = "https://www.googleapis.com/calendar/v3/calendars/primary"


@pytest.fixture
def google(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "google_client_id", CLIENT_ID)
    monkeypatch.setattr(get_settings(), "google_client_secret", SecretStr(CLIENT_SECRET))


async def connect_google(db: AsyncSession, actor: Actor, *scopes: str) -> None:
    """The person connected their Google account in Syna with these permissions."""
    db.add(
        GoogleAccount(
            user_id=actor.id,
            subject=f"subject-{actor.id}",
            client_id=CLIENT_ID,
            project=oauth.project_of(CLIENT_ID),
            email=actor.email,
            scopes=["openid", "https://www.googleapis.com/auth/userinfo.email", *scopes],
            refresh_token=crypto.encrypt(REFRESH_TOKEN),
        )
    )
    await db.commit()


def event(actor: Actor, start: datetime, **over: Any) -> dict[str, Any]:
    return {
        "id": "ev1",
        "status": "confirmed",
        "htmlLink": "https://www.google.com/calendar/event?eid=ev1",
        "summary": "Acme renewal",
        "description": "Pricing for the <b>renewal</b>.",
        "organizer": {"email": actor.email, "self": True},
        "start": {"dateTime": start.isoformat()},
        "end": {"dateTime": (start + timedelta(minutes=30)).isoformat()},
        "attendees": [
            {"email": actor.email, "self": True, "organizer": True, "responseStatus": "accepted"},
            {"email": "grace@client.example", "displayName": "Grace Hopper"},
            {"email": "viewer@example.com", "displayName": "Vera Viewer"},
        ],
        "hangoutLink": "https://meet.google.com/abc-defg-hij",
        **over,
    }


def calendar(*events: dict[str, Any]) -> MockSource:
    """Google: the token endpoint takes only the grant of the account, the Calendar API answers."""
    source = MockSource()

    def token(request: httpx.Request) -> httpx.Response:
        form = {key: values[0] for key, values in parse_qs(request.content.decode()).items()}
        expected = {
            "grant_type": "refresh_token",
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
            "refresh_token": REFRESH_TOKEN,
        }
        if any(form.get(key) != value for key, value in expected.items()):
            return httpx.Response(400, json={"error": "invalid_grant"})
        return httpx.Response(200, json={"access_token": "ya29.calendar", "expires_in": 3599})

    source.add("POST", TOKEN_URL, handler=token)
    source.add("GET", CALENDAR_URL, json={"id": "me", "summary": "My calendar"})
    source.add("GET", EVENTS_URL, json={"items": list(events)})
    return source


async def personal_calendar(db: AsyncSession, world: World, **config: Any) -> Connection:
    connection = await service.create_connection(
        db,
        world.editor.principal,
        uuid.UUID(world.acme),
        connector_key="google_calendar",
        name="My calendar",
        scope=ConnectionScope.PERSONAL,
        config={"auth": "account", **config},
    )
    await db.commit()
    return connection


async def synced_calendar(db: AsyncSession, world: World, source: MockSource) -> Connection:
    connection = await personal_calendar(db, world)
    await service.activate(db, world.editor.principal, connection.id, transport=source.transport)
    await db.commit()
    assert await engine.run_sync(connection.id, force=True, transport=source.transport)
    return connection


async def event_item(db: AsyncSession, connection: Connection) -> MemoryItem:
    return (
        await db.scalars(select(MemoryItem).where(MemoryItem.connection_id == connection.id))
    ).one()
