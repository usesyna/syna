"""Making a shared connection an instance one, on request only."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audit.models import AuditEvent
from syna.connections.models import ConnectionScope

from .conftest import World
from .connection_fakes import Scenario, install, item, items_of, load
from .test_connections_engine import connect, sync


async def test_an_instance_admin_makes_a_shared_connection_an_instance_one_on_request(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1)]]))
    connection_id = await connect(db, world)
    await sync(connection_id)
    # Existing connections stay as they are until someone asks.
    assert (await load(db, connection_id)).scope is ConnectionScope.SHARED

    response = await world.owner.client.post(f"/connections/{connection_id}/make-instance")

    assert response.status_code == 200, response.text
    made = response.json()
    assert (made["scope"], made["workspace_id"], made["project_id"]) == (
        "instance",
        world.acme,
        world.general,
    )
    connection = await load(db, connection_id)
    assert (connection.scope, connection.level_rank, connection.cursor) == (
        ConnectionScope.INSTANCE,
        10,
        {"page": 1},
    )
    event = await db.scalar(
        select(AuditEvent).where(
            AuditEvent.action == "connection.make_instance",
            AuditEvent.target_id == str(connection_id),
        )
    )
    assert event is not None
    assert event.details["project_id"] == world.general
    # Workspace admins no longer manage it; what no rule takes still goes to its project.
    hidden = await world.admin.client.get(f"/connections/{connection_id}")
    assert hidden.status_code == 404, hidden.text
    scenario.pages.append([item(2)])
    await sync(connection_id)
    stored = await items_of(db, connection_id)
    assert {str(entry.project_id) for entry in stored.values()} == {world.general}

    again = await world.owner.client.post(f"/connections/{connection_id}/make-instance")
    assert again.status_code == 409, again.text


async def test_only_an_instance_admin_in_a_browser_session_makes_one(
    db: AsyncSession, world: World, api, monkeypatch
) -> None:
    install(monkeypatch, Scenario())
    connection_id = await connect(db, world)

    admin = await world.admin.client.post(f"/connections/{connection_id}/make-instance")
    client, _ = await api.token(world.owner)
    token = await client.post(f"/connections/{connection_id}/make-instance")

    assert admin.status_code == 403, admin.text
    assert token.status_code == 403, token.text
    assert (await load(db, connection_id)).scope is ConnectionScope.SHARED


async def test_a_personal_connection_stays_with_its_owner(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario())
    response = await world.owner.client.post(
        f"/workspaces/{world.acme}/connections",
        json={
            "connector": "fake",
            "name": "Mine",
            "scope": "personal",
            "secrets": {"token": "t"},
        },
    )
    assert response.status_code == 201, response.text
    connection_id = response.json()["id"]

    made = await world.owner.client.post(f"/connections/{connection_id}/make-instance")

    assert made.status_code == 422, made.text
    assert (await load(db, connection_id)).scope is ConnectionScope.PERSONAL
