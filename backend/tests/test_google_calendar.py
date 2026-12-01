"""Google Calendar connections signed in with the Google account of their owner."""

from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession
from syna_connector_google_calendar import SCOPE as CALENDAR_SCOPE
from syna_connector_sdk import AuthenticationError, InvalidConfigurationError

from syna.config import get_settings
from syna.connections import engine
from syna.connections.models import Connection, ConnectionScope
from syna.google import connections as google_connections
from syna.google import meet
from syna.google.models import GoogleAccount

from .calendar_support import (
    CLIENT_ID,
    CLIENT_SECRET,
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


async def test_a_personal_calendar_signs_in_with_the_google_account_of_its_owner(
    db: AsyncSession, world: World, google: None
) -> None:
    await connect_google(db, world.editor, CALENDAR_SCOPE)
    start = datetime.now(UTC) + timedelta(days=1)
    source = calendar(event(world.editor, start))

    connection = await synced_calendar(db, world, source)

    # Nothing is stored in the connection: the grant of the account is used each time.
    await db.refresh(connection)
    assert connection.secrets is None
    assert connection.config["auth"] == "account"
    item = await event_item(db, connection)
    assert (item.item_type, item.title) == ("event", "Acme renewal")
    assert item.audience_id == connection.audience_id
    assert item.meta["attendees"][1]["email"] == "grace@client.example"
    assert all(
        request.headers["Authorization"] == "Bearer ya29.calendar"
        for request in source.requests
        if request.url.host == "www.googleapis.com"
    )
    # The event of a personal calendar is for its owner alone.
    hidden = await world.viewer.client.get(f"/memory/items/{item.id}")
    assert hidden.status_code == 404


async def test_without_calendar_access_the_check_says_what_to_do(
    db: AsyncSession, world: World, google: None
) -> None:
    await connect_google(db, world.editor, meet.SCOPE)
    connection = await personal_calendar(db, world)

    check = await world.editor.client.post(f"/connections/{connection.id}/check")

    body = check.json()
    assert (body["ok"], body["code"]) == (False, "authentication_failed")
    assert "access to your calendar" in body["message"]
    assert "Allow calendar access" in body["fix"]


async def test_disconnecting_google_stops_the_calendar(
    db: AsyncSession, world: World, google: None
) -> None:
    await connect_google(db, world.editor, CALENDAR_SCOPE)
    start = datetime.now(UTC) + timedelta(days=1)
    connection = await synced_calendar(db, world, calendar(event(world.editor, start)))
    await db.execute(
        GoogleAccount.__table__.delete().where(GoogleAccount.user_id == world.editor.id)
    )
    await db.commit()

    await engine.run_sync(connection.id, force=True, transport=calendar().transport)

    await db.refresh(connection)
    assert (connection.state, connection.error_code) == ("error", "authentication_failed")


async def test_the_account_method_is_for_personal_connections_with_google_set_up(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    shared = Connection(
        connector_key="google_calendar", config={"auth": "account"}, scope=ConnectionScope.SHARED
    )
    with pytest.raises(InvalidConfigurationError, match="Only a personal connection"):
        await google_connections.credentials(shared)
    mine = Connection(
        connector_key="google_calendar",
        config={"auth": "account"},
        scope=ConnectionScope.PERSONAL,
        owner_id=world.editor.id,
    )
    monkeypatch.setattr(get_settings(), "google_client_id", None)
    with pytest.raises(InvalidConfigurationError, match="not set up on this server"):
        await google_connections.credentials(mine)
    monkeypatch.setattr(get_settings(), "google_client_id", CLIENT_ID)
    monkeypatch.setattr(get_settings(), "google_client_secret", SecretStr(CLIENT_SECRET))
    with pytest.raises(AuthenticationError, match="not connected"):
        await google_connections.credentials(mine)
    # Other sign-in methods keep their stored secrets.
    own = Connection(connector_key="google_calendar", config={"auth": "oauth"})
    assert await google_connections.credentials(own) is None


async def test_connecting_for_the_calendar_keeps_what_the_account_allows(
    db: AsyncSession, world: World, google: None
) -> None:
    async def scopes(features: list[str] | None) -> list[str]:
        body = {"next": None} if features is None else {"next": None, "features": features}
        response = await world.editor.client.post("/google/connect", json=body)
        assert response.status_code == 200, response.text
        query = parse_qs(urlsplit(response.json()["url"]).query)
        return query["scope"][0].split()

    assert await scopes(["calendar"]) == ["openid", "email", CALENDAR_SCOPE]
    assert await scopes(None) == ["openid", "email", meet.SCOPE]
    await connect_google(db, world.editor, meet.SCOPE)
    assert await scopes(["calendar"]) == ["openid", "email", meet.SCOPE, CALENDAR_SCOPE]
    account = (await world.editor.client.get("/google/account")).json()
    assert (account["meet"], account["calendar"]) == (True, False)
    refused = await world.editor.client.post("/google/connect", json={"features": []})
    assert refused.status_code == 422
