"""Rows a schedule creates from a template."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import update

from syna.automations import triggers
from syna.automations.models import AutomationRule
from syna.db import SessionLocal

from .automation_support import create_rule, run_due, runs_of
from .conftest import World
from .database_support import add_property, create_database, get_row, run_query

WEEKLY = {"type": "schedule", "every": "weekly", "weekday": "monday", "time": "09:00"}


def _action(database: dict, **fields) -> dict:
    return {
        "type": "database_action",
        "operation": "create_row",
        "database_id": database["id"],
        **fields,
    }


async def test_a_row_comes_back_from_its_template_once_per_time(world: World) -> None:
    editor = world.editor
    database = await create_database(editor, world.general, "Meetings")
    day = await add_property(editor, database, "Day", "date")
    place = await add_property(editor, database, "Place", "text")
    template = await editor.client.post(
        f"/databases/{database['id']}/templates",
        json={"name": "Weekly", "title": "Weekly point", "values": {place["id"]: "Office"}},
    )
    assert template.status_code == 201, template.text
    rule = await create_rule(
        editor,
        world.acme,
        project_id=database["project_id"],
        name="Weekly point",
        trigger=WEEKLY,
        action=_action(database, template_id=template.json()["id"], date_property=day["id"]),
    )
    assert rule["next_run_at"] is not None
    async with SessionLocal() as session:
        await session.execute(
            update(AutomationRule)
            .where(AutomationRule.id == uuid.UUID(rule["id"]))
            .values(next_run_at=datetime.now(UTC) - timedelta(minutes=1))
        )
        await session.commit()
        # The second pass finds nothing due: the rule already moved on to next week.
        assert await triggers.enqueue_due(session) == 1
        assert await triggers.enqueue_due(session) == 0
        await session.commit()
    await run_due()
    found = await run_query(editor, database)
    assert [row["title"] for row in found["rows"]] == ["Weekly point"]
    values = (await get_row(editor, found["rows"][0]))["values"]
    assert values[place["id"]] == "Office"
    assert values[day["id"]]["start"][:4].isdigit()
    assert len(await runs_of(rule["id"])) == 1


async def test_a_recurring_row_needs_a_day_and_a_template_of_the_database(world: World) -> None:
    editor = world.editor
    database = await create_database(editor, world.general, "Meetings")
    url = f"/workspaces/{world.acme}/automation-rules"
    base = {"name": "Weekly", "project_id": database["project_id"]}
    for trigger, action in (
        ({"type": "row_created"}, _action(database, title="Point")),
        ({"type": "schedule", "every": "interval", "interval_minutes": 60}, _action(database)),
        (WEEKLY, _action(database, template_id=str(uuid.uuid4()))),
        (WEEKLY, {**_action(database, title="Point"), "operation": "notify"}),
    ):
        refused = await editor.client.post(url, json={**base, "trigger": trigger, "action": action})
        assert refused.status_code in (404, 422), refused.text
