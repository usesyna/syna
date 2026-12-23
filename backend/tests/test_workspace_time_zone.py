"""The time zone of a workspace: where it comes from and what follows it."""

import uuid
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from syna.automations.models import AutomationRule
from syna.config import get_settings

from .automation_support import default_rule
from .conftest import Api, World
from .mcp_support import connect, ok

ROME = ZoneInfo("Europe/Rome")


async def test_a_workspace_starts_in_the_zone_given_or_in_the_one_of_the_instance(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = world.owner.client
    monkeypatch.setattr(get_settings(), "default_time_zone", "Europe/Paris")
    given = await client.post("/workspaces", json={"name": "Here", "time_zone": "Europe/Rome"})
    assert given.status_code == 201, given.text
    assert given.json()["time_zone"] == "Europe/Rome"
    omitted = await client.post("/workspaces", json={"name": "There"})
    assert omitted.json()["time_zone"] == "Europe/Paris"
    unknown = await client.post("/workspaces", json={"name": "Up", "time_zone": "Mars/Olympus"})
    assert unknown.status_code == 422


async def test_schedules_keep_their_clock_time_when_the_zone_changes(
    world: World, db: AsyncSession
) -> None:
    client = world.owner.client
    digest = await default_rule(world.owner, world.acme, "weekly_digest")
    enabled = await client.patch(f"/automation-rules/{digest['id']}", json={"enabled": True})
    assert enabled.status_code == 200, enabled.text
    rule = await db.get(AutomationRule, uuid.UUID(digest["id"]))
    assert rule is not None
    clock = rule.next_run_at.astimezone(UTC).time()
    changed = await client.patch(
        f"/workspaces/{world.acme}/settings", json={"time_zone": "Europe/Rome"}
    )
    assert changed.status_code == 200, changed.text
    await db.refresh(rule)
    assert rule.next_run_at.astimezone(ROME).time() == clock


async def test_a_time_an_agent_writes_without_an_offset_is_in_the_zone_of_the_workspace(
    api: Api, world: World
) -> None:
    await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"time_zone": "Europe/Rome"}
    )
    _, created = await api.token(world.editor)
    async with connect(created["token"]) as client:
        database = await ok(
            client,
            "create_database",
            project_id=world.general,
            title="Calls",
            properties=[{"name": "When", "type": "date"}],
        )
        added = await ok(
            client,
            "create_rows",
            database_id=database.data["database"]["id"],
            rows=[
                {"title": "Winter", "values": {"When": "2026-12-23T15:00"}},
                {"title": "Summer", "values": {"When": "2026-07-23T15:00:00"}},
                {"title": "Exact", "values": {"When": "2026-12-23T15:00:00Z"}},
            ],
        )
        listed = await ok(client, "query_database", database_id=database.data["database"]["id"])
    assert len(added.data["rows"]) == 3
    starts = {
        row["title"]: value["value"]["start"]
        for row in listed.data["rows"]
        for value in row["values"].values()
        if isinstance(value.get("value"), dict)
    }
    assert {title: datetime.fromisoformat(start) for title, start in starts.items()} == {
        "Winter": datetime(2026, 12, 23, 14, tzinfo=UTC),
        "Summer": datetime(2026, 7, 23, 13, tzinfo=UTC),
        "Exact": datetime(2026, 12, 23, 15, tzinfo=UTC),
    }
