"""Database rules use the usual job engine, row permissions and history."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from zoneinfo import ZoneInfo

import httpx2
import pytest
from psycopg.errors import LockNotAvailable
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError

from syna import llm
from syna.auth.models import User
from syna.automations import actions, engine, row_steps, triggers
from syna.automations.models import AutomationRowDeadline, AutomationRule, AutomationRun
from syna.automations.schemas import RuleDateReachedTrigger
from syna.connections import service as connections
from syna.connections.models import Connection, ConnectionState
from syna.db import SessionLocal
from syna.llm import providers
from syna.notifications.models import Notification

from .automation_support import (
    create_rule,
    install_model,
    only_defaults,
    run_due,
    runs_of,
    waiting_jobs,
)
from .database_support import (
    add_property,
    create_database,
    create_row,
    get_row,
    run_query,
    update_row,
)
from .mcp_support import connect, ok
from .search_support import run_jobs
from .test_database_subpages import child
from .test_mcp import token


def action(database, *steps, filter=None):
    return {
        "type": "database_action",
        "database_id": database["id"],
        "operation": "steps",
        "steps": list(steps),
        "filter": filter,
    }


def set_value(prop, value, source="value"):
    return {
        "type": "set_properties",
        "values": [{"property": prop, "source": source, "value": value}],
    }


async def rule_for(world, database, name, trigger, *steps, filter=None, actor=None):
    return await create_rule(
        actor or world.editor,
        world.acme,
        project_id=database["project_id"],
        name=name,
        trigger=trigger,
        action=action(database, *steps, filter=filter),
    )


async def queue_date(rule, now):
    async with SessionLocal() as session:
        await session.execute(
            update(AutomationRule)
            .where(AutomationRule.id == uuid.UUID(rule["id"]))
            .values(next_run_at=now)
        )
        assert await triggers.enqueue_due(session, now) == 1
        await session.commit()


async def test_transition_preview_write_audit_and_undo(world, api):
    await only_defaults(world.acme)
    database = await create_database(world.editor, world.general)
    stage = (await add_property(world.editor, database, "Stage", "text"))["id"]
    completed = (await add_property(world.editor, database, "Completed", "date"))["id"]
    visible = await create_row(world.editor, database, "Visible", values={stage: "open"})
    hidden = await create_row(
        world.owner, database, "Hidden", level_rank=20, values={stage: "done"}
    )
    rule = await rule_for(
        world,
        database,
        "Record completion",
        {"type": "property_changed", "property": stage, "from_value": "open", "to": "done"},
        set_value(completed, None, "today"),
        filter={"property": completed, "operator": "is_empty"},
    )
    endpoint = f"/automation-rules/{rule['id']}"
    await update_row(world.editor, visible, {stage: "done"})
    preview = await world.editor.client.post(f"{endpoint}/dry-run", json={})
    assert preview.status_code == 200, preview.text
    [change] = preview.json()["rows"]
    assert change["row_id"] == visible["id"]
    assert change["values"][completed]["start"]
    assert hidden["id"] not in preview.text
    assert (await get_row(world.editor, visible))["values"].get(completed) is None
    await run_due()
    assert (await get_row(world.editor, visible))["values"][completed] == change["values"][
        completed
    ]
    history = f"/database-rows/{visible['id']}/automation-history"
    response = await world.editor.client.get(history)
    assert response.status_code == 200, response.text
    [edit] = response.json()
    assert edit["rule_name"] == rule["name"]
    assert edit["owner_id"] == str(world.editor.id)
    assert edit["can_change"], edit
    assert (await world.editor.client.post(f"{history}/{edit['id']}/undo")).status_code == 204
    assert (await get_row(world.editor, visible))["values"].get(completed) is None
    assert len(await runs_of(rule["id"])) == 1
    records = await api.audit(world.owner, world.acme, action="automation_rule.run")
    assert [event["target_id"] for event in records] == [rule["id"]]
    async with connect(await token(api, world.editor, read_only=True)) as client:
        listed = await ok(client, "list_automations", database_id=database["id"])
        assert [item["id"] for item in listed.data["automations"]] == [rule["id"]]
    async with connect(await token(api, world.editor, read_only=True), structured=False) as client:
        text = (await ok(client, "list_automations", database_id=database["id"])).text
    [line] = [line for line in text.splitlines() if line.startswith("- ")]
    assert line.startswith(f"- {rule['name']} [")
    assert f"id={rule['id']} " in line
    assert line.endswith(f"database_id={database['id']}")


@pytest.mark.parametrize("undo_automation", [False, True])
async def test_automation_write_invalidates_the_rule_owners_undo_receipt(world, undo_automation):
    editor = world.editor
    await only_defaults(world.acme)
    database = await create_database(editor, world.general)
    stage = (await add_property(editor, database, "Stage", "text"))["id"]
    completed = (await add_property(editor, database, "Completed", "checkbox"))["id"]
    row = await create_row(editor, database, values={stage: "open", completed: False})
    await rule_for(
        world,
        database,
        "Record completion",
        {"type": "property_changed", "property": stage, "from_value": "open", "to": "done"},
        set_value(completed, True),
    )

    url = f"/databases/{database['id']}/rows/spreadsheet"
    cell = {"row_id": row["id"], "property_id": stage}
    edit = await editor.client.post(
        url,
        json={
            "remember": True,
            "cells": [
                {
                    **cell,
                    "expected_version": row["version"],
                    "expected_value": "open",
                    "value": "done",
                }
            ],
        },
    )
    assert edit.status_code == 200, edit.text
    saved = edit.json()
    [updated] = saved["updated"]
    await run_due()
    assert (await get_row(editor, row))["values"][completed] is True

    if undo_automation:
        history = f"/database-rows/{row['id']}/automation-history"
        response = await editor.client.get(history)
        assert response.status_code == 200, response.text
        [change] = response.json()
        reverted = await editor.client.post(f"{history}/{change['id']}/undo")
        assert reverted.status_code == 204, reverted.text

    current = await get_row(editor, row)
    assert current["values"][completed] is (not undo_automation)
    for revision in (updated["row"]["history_revision"], None):
        undo = await editor.client.post(
            url,
            json={
                "undo_tokens": saved["undo_tokens"],
                "cells": [
                    {
                        **cell,
                        "expected_version": current["version"],
                        "expected_history_revision": revision,
                        "expected_value": "done",
                        "value": "open",
                    }
                ],
            },
        )
        assert undo.status_code == 200, undo.text
        assert undo.json()["skipped"] == [0]
    assert (await get_row(editor, row))["values"] == current["values"]


async def test_created_button_chain_limit_and_no_self_loop(world):
    await only_defaults(world.acme)
    database = await create_database(world.editor, world.general)
    button = (await add_property(world.editor, database, "Approve", "button"))["id"]
    person = (await add_property(world.editor, database, "Owner", "person"))["id"]
    fields = [
        (await add_property(world.editor, database, f"Step {index}", "checkbox"))["id"]
        for index in range(4)
    ]
    created = await rule_for(
        world,
        database,
        "Assign creator",
        {"type": "row_created"},
        set_value(person, None, "creator"),
    )
    await rule_for(
        world,
        database,
        "Start",
        {"type": "button_clicked", "property": button},
        set_value(fields[0], True),
    )
    for field, following in pairwise(fields):
        last = await rule_for(
            world,
            database,
            f"After {field}",
            {"type": "property_changed", "property": field},
            set_value(following, True, "value"),
            set_value(field, False, "value"),
        )
    row = await create_row(world.owner, database)
    click = f"/database-rows/{row['id']}/buttons/{button}/click"
    assert (await world.viewer.client.post(click)).status_code in (403, 404)
    assert (await world.editor.client.post(click)).status_code == 204
    await run_due()
    data = (await get_row(world.editor, row))["values"]
    assert data[person] == [str(world.owner.id)]
    assert data[fields[0]] is False
    assert data[fields[1]] is False
    assert data[fields[2]] is True
    assert not data.get(fields[3])
    [skipped] = await runs_of(last["id"])
    assert skipped.skipped == {"chain_limit": 1}
    assert len(await runs_of(created["id"])) == 1


@pytest.mark.parametrize("kind", ["row_created", "button_clicked"])
@pytest.mark.parametrize("edited", [False, True])
async def test_row_job_without_revision_only_runs_initial_definition(world, db, kind, edited):
    await only_defaults(world.acme)
    database = await create_database(world.editor, world.general)
    button = (await add_property(world.editor, database, "Approve", "button"))["id"]
    done = (await add_property(world.editor, database, "Done", "checkbox"))["id"]
    trigger = {"type": kind}
    if kind == "button_clicked":
        trigger["property"] = button
    rule = await rule_for(world, database, "Mark done", trigger, set_value(done, True))
    row = await create_row(world.editor, database)
    if kind == "button_clicked":
        click = f"/database-rows/{row['id']}/buttons/{button}/click"
        assert (await world.editor.client.post(click)).status_code == 204
    [job] = await waiting_jobs()
    assert job["args"]["revision"] == 1
    await db.execute(
        text("UPDATE procrastinate_jobs SET args = args - 'revision' WHERE task_name = :task"),
        {"task": engine.RUN_TASK},
    )
    await db.commit()
    if edited:
        result = await world.editor.client.patch(
            f"/automation-rules/{rule['id']}", json={"conditions": {"max_level_rank": 10}}
        )
        assert result.status_code == 200, result.text

    await run_due()

    assert bool((await get_row(world.editor, row))["values"].get(done)) is not edited
    assert len(await runs_of(rule["id"])) == (0 if edited else 1)


async def test_date_copy_enforces_source_level_and_deduplicates(world, db):
    await only_defaults(world.acme)
    database = await create_database(world.owner, world.general, "Source")
    target = await create_database(world.owner, world.general, "Target")
    due = (await add_property(world.owner, database, "Due", "date"))["id"]
    back = (
        await add_property(world.owner, target, "Source", "relation", database_id=database["id"])
    )["id"]
    ago = (datetime.now(UTC) - timedelta(days=2)).date().isoformat()
    safe = await create_row(world.owner, database, "Transfer", values={due: {"start": ago}})
    await create_row(
        world.owner, database, "Confidential", level_rank=20, values={due: {"start": ago}}
    )
    rule = await rule_for(
        world,
        database,
        "Copy overdue",
        {"type": "date_reached", "property": due, "overdue": True},
        {"type": "create_row", "target_database_id": target["id"], "relation_property": back},
        actor=world.owner,
    )
    now = datetime.now(UTC) + timedelta(hours=1)
    assert await triggers.enqueue_due(db, now) == 1
    await db.commit()
    await run_due()
    await queue_date(rule, now + timedelta(minutes=15))
    await run_due()
    [copy] = (await run_query(world.editor, target))["rows"]
    assert copy["title"] == "Transfer"
    assert [related["id"] for related in copy["values"][back]] == [safe["id"]]
    assert sum(run.skipped.get("confidentiality", 0) for run in await runs_of(rule["id"])) == 2


async def test_queued_rule_rechecks_its_owner_and_pauses(world):
    await only_defaults(world.acme)
    database = await create_database(world.editor, world.general)
    button = (await add_property(world.editor, database, "Run", "button"))["id"]
    assigned = (await add_property(world.editor, database, "Assigned", "person"))["id"]
    row = await create_row(world.owner, database)
    rule = await rule_for(
        world,
        database,
        "Assign clicker",
        {"type": "button_clicked", "property": button},
        set_value(assigned, None, "actor"),
    )
    click = f"/database-rows/{row['id']}/buttons/{button}/click"
    assert (await world.owner.client.post(click)).status_code == 204
    member = f"/workspaces/{world.acme}/members/{world.editor.id}"
    assert (await world.owner.client.patch(member, json={"role": "viewer"})).status_code == 200
    await run_due()
    assert not (await get_row(world.owner, row))["values"].get(assigned)
    endpoint = f"/automation-rules/{rule['id']}"
    state = (await world.owner.client.get(endpoint)).json()
    assert state["state"] == "paused"
    assert state["pause_code"] == "owner_lost_access"


async def test_model_suggestion_respects_ceiling_and_needs_confirmation(world, monkeypatch):
    await only_defaults(world.acme)
    model = install_model(monkeypatch)
    model.replies = [{"value": "High"}]
    config = f"/workspaces/{world.acme}/settings"
    assert (
        await world.owner.client.patch(config, json={"external_processing_max_rank": 10})
    ).status_code == 200
    database = await create_database(world.owner, world.general)
    priority = await add_property(
        world.owner,
        database,
        "Priority",
        "select",
        options=[
            {"name": "High", "color": "red"},
        ],
    )
    prop = priority["id"]
    await rule_for(
        world,
        database,
        "Suggest priority",
        {"type": "row_created"},
        {"type": "fill_property", "property": prop, "instruction": "Classify the row."},
        actor=world.owner,
    )
    safe = await create_row(world.owner, database, "Allowed")
    hidden = await create_row(world.owner, database, "Secret title", level_rank=20)
    await run_due()
    assert len(model.prompts) == 1
    assert "Allowed" in model.prompts[0]
    assert "Secret title" not in model.prompts[0]
    endpoint = f"/database-rows/{safe['id']}/automation-history"
    [change] = (await world.editor.client.get(endpoint)).json()
    expected = priority["config"]["options"][0]["id"]
    assert change["pending"] == {prop: expected}
    assert change["state"] == "pending"
    assert (await get_row(world.editor, safe))["values"].get(prop) is None
    shown = (await run_query(world.editor, database))["rows"]
    assert [row["automation_suggestions"] for row in shown] == [{prop: expected}]
    assert (
        await world.editor.client.get(f"/database-rows/{hidden['id']}/automation-history")
    ).status_code == 404
    assert (await world.editor.client.post(f"{endpoint}/{change['id']}/confirm")).status_code == 204
    assert (await get_row(world.editor, safe))["values"][prop] == expected


async def test_row_connection_action_maps_a_property_without_replaying(world, monkeypatch):
    from .connection_fakes import Scenario, install
    from .test_connections_api import activate
    from .test_connections_api import create as create_connection

    await only_defaults(world.acme)
    scenario = install(monkeypatch, Scenario())
    connection = await activate(
        world.owner, await create_connection(world.owner, world.acme, level_rank=10)
    )
    database = await create_database(world.owner, world.general)
    title = (await add_property(world.owner, database, "External title", "text"))["id"]
    rule = await rule_for(
        world,
        database,
        "Write to source",
        {"type": "row_created"},
        {
            "type": "connection_action",
            "connection_id": connection["id"],
            "action": "create_note",
            "inputs": {},
            "property_inputs": {"title": title},
        },
        actor=world.owner,
    )
    await create_row(world.owner, database, "Internal title", values={title: "Published title"})
    start_outward = actions._start_outward

    async def check_locked(ctx, session, connection_id, key):
        async with SessionLocal() as contender:
            with pytest.raises(DBAPIError) as error:
                await contender.execute(
                    select(Connection.id)
                    .where(Connection.id == connection_id)
                    .with_for_update(nowait=True, key_share=True)
                )
            assert isinstance(error.value.orig, LockNotAvailable)
        return await start_outward(ctx, session, connection_id, key)

    monkeypatch.setattr(actions, "_start_outward", check_locked)
    await run_due()
    await run_due()
    assert scenario.actions_run == ["Published title"]
    [run] = await runs_of(rule["id"])
    assert run.written_count == 1


async def test_row_rules_release_each_connection_before_locking_another(world, api, monkeypatch):
    from .connection_fakes import Scenario, install
    from .test_connections_api import activate
    from .test_connections_api import create as create_connection

    await only_defaults(world.acme)
    scenario = install(monkeypatch, Scenario())
    first, second = [
        await activate(world.owner, await create_connection(world.owner, world.acme, name=name))
        for name in ("First", "Second")
    ]
    project = await api.create_project(
        world.owner, world.acme, "Other team", visibility="workspace"
    )
    rules = []
    for name, project_id, ordered in (
        ("Forward", world.general, (first, second)),
        ("Reverse", project["id"], (second, first)),
    ):
        database = await create_database(world.owner, project_id)
        rule = await rule_for(
            world,
            database,
            name,
            {"type": "row_created"},
            *(
                {
                    "type": "connection_action",
                    "connection_id": connection["id"],
                    "action": "create_note",
                    "inputs": {"title": f"{name} {connection['name']}"},
                }
                for connection in ordered
            ),
            actor=world.owner,
        )
        rules.append(rule)
        await create_row(world.owner, database)
    queued = [job["args"] for job in await waiting_jobs()]
    assert len(queued) == 2
    barrier = asyncio.Barrier(2)
    send = actions.connection_action

    async def finish_first_step(*args, **kwargs):
        await send(*args, **kwargs)
        if kwargs["step"] == 0:
            await barrier.wait()

    monkeypatch.setattr(actions, "connection_action", finish_first_step)
    await asyncio.wait_for(
        asyncio.gather(
            *(
                engine.run_rule(
                    rule_id=uuid.UUID(job["rule_id"]),
                    trigger=job["trigger"],
                    page_id=uuid.UUID(job["page_id"]),
                    key=job["key"],
                    revision=job["revision"],
                )
                for job in queued
            )
        ),
        timeout=12,
    )

    assert sorted(scenario.actions_run) == [
        "Forward First",
        "Forward Second",
        "Reverse First",
        "Reverse Second",
    ]
    for rule in rules:
        [run] = await runs_of(rule["id"])
        assert run.written_count == 2


@pytest.mark.parametrize("restore_definition", [False, True])
async def test_queued_date_run_discards_edited_definition(world, restore_definition):
    await only_defaults(world.acme)
    database = await create_database(world.editor, world.general)
    due = (await add_property(world.editor, database, "Due", "date"))["id"]
    button = (await add_property(world.editor, database, "Copy", "button"))["id"]
    await create_row(world.editor, database, values={due: {"start": "2020-01-01"}})
    date_trigger = {"type": "date_reached", "property": due, "overdue": True}
    rule = await rule_for(world, database, "Copy overdue", date_trigger, {"type": "duplicate_row"})
    await queue_date(rule, datetime.now(UTC))
    endpoint = f"/automation-rules/{rule['id']}"
    result = await world.editor.client.patch(
        endpoint, json={"trigger": {"type": "button_clicked", "property": button}}
    )
    assert result.status_code == 200, result.text
    if restore_definition:
        restored = await world.editor.client.patch(endpoint, json={"trigger": date_trigger})
        assert restored.status_code == 200, restored.text

    await run_due()

    assert (await run_query(world.editor, database))["total"] == 1
    assert await runs_of(rule["id"]) == []


async def test_undoing_a_date_leaves_the_links_the_run_made_before_it(world):
    """The copy of the first row is linked to the second one, which the same run has read
    already: that link is no change of the step that sets the date."""
    await only_defaults(world.acme)
    editor = world.editor
    database = await create_database(editor, world.general)
    due = (await add_property(editor, database, "Due", "date"))["id"]
    follows = await add_property(
        editor, database, "Follows", "relation", database_id=database["id"], two_way=True
    )
    late = {due: {"start": "2020-01-01"}}
    rows = [await create_row(editor, database, name, values=late) for name in ("One", "Two")]
    # A run takes the rows in the order of their ids.
    first, second = sorted(rows, key=lambda row: row["id"])
    await update_row(editor, first, {follows["id"]: [second["id"]]})
    later = {"start": "2099-01-01"}
    rule = await rule_for(
        world,
        database,
        "Plan again",
        {"type": "date_reached", "property": due, "overdue": True},
        {"type": "duplicate_row"},
        set_value(due, later),
    )
    await queue_date(rule, datetime.now(UTC))
    await run_due()

    planned = (await get_row(editor, second))["values"]
    assert planned.pop(due)["start"] == later["start"]
    followed = planned[follows["config"]["related_property_id"]]
    assert [one["title"] for one in followed] == [first["title"]] * 2
    history = f"/database-rows/{second['id']}/automation-history"
    [change] = [one for one in (await editor.client.get(history)).json() if one["can_change"]]
    undone = await editor.client.post(f"{history}/{change['id']}/undo")
    assert undone.status_code == 204, undone.text
    values = (await get_row(editor, second))["values"]
    assert values.pop(due)["start"] == "2020-01-01"
    assert values == planned


async def test_provider_error_stays_in_server_logs(world, monkeypatch, caplog):
    await only_defaults(world.acme)
    install_model(monkeypatch)
    secret = "Confidential row named Orchid"

    def fail(request):
        assert secret.encode() in request.content
        return httpx2.Response(400, json={"error": {"message": f"Invalid input: {secret}"}})

    monkeypatch.setattr(providers, "transport", httpx2.MockTransport(fail))
    settings = f"/workspaces/{world.acme}/settings"
    assert (
        await world.owner.client.patch(settings, json={"external_processing_max_rank": 20})
    ).status_code == 200
    database = await create_database(world.owner, world.general)
    prop = (await add_property(world.owner, database, "Suggestion", "text"))["id"]
    rule = await rule_for(
        world,
        database,
        "Suggest a category",
        {"type": "row_created"},
        {"type": "fill_property", "property": prop, "instruction": "Classify the row."},
        actor=world.owner,
    )
    for _ in range(engine.PAUSE_AFTER_FAILURES):
        await create_row(world.owner, database, secret, level_rank=20)
    await run_due()

    endpoint = f"/automation-rules/{rule['id']}"
    rule_response = await world.editor.client.get(endpoint)
    assert rule_response.status_code == 200, rule_response.text
    assert rule_response.json()["pause_code"] == "repeated_failures"
    assert secret not in rule_response.text
    assert secret not in repr([run.error for run in await runs_of(rule["id"])])
    preview = await world.owner.client.post(f"{endpoint}/dry-run", json={})
    assert preview.status_code == 502, preview.text
    assert secret not in preview.text
    assert secret in caplog.text


async def test_suspended_owner_cannot_send_later_row_reminder(world, monkeypatch):
    await only_defaults(world.acme)
    model = install_model(monkeypatch)
    model.replies = [{"value": "Suggested"}]
    database = await create_database(world.editor, world.general)
    prop = (await add_property(world.editor, database, "Suggestion", "text"))["id"]
    rule = await rule_for(
        world,
        database,
        "Suggest then remind",
        {"type": "row_created"},
        {"type": "fill_property", "property": prop, "instruction": "Classify the row."},
        {"type": "notify", "user_ids": [str(world.owner.id)]},
    )
    row = await create_row(world.owner, database)
    complete = llm.complete

    async def complete_then_suspend(*args, **kwargs):
        reply = await complete(*args, **kwargs)
        async with SessionLocal() as session:
            await session.execute(
                update(User).where(User.id == world.editor.id).values(is_active=False)
            )
            await session.commit()
        return reply

    monkeypatch.setattr(llm, "complete", complete_then_suspend)
    await run_due()

    assert len(model.prompts) == 1
    async with SessionLocal() as session:
        assert (
            await session.scalar(
                select(Notification.id).where(
                    Notification.kind == "database_reminder",
                    Notification.source_id == uuid.UUID(row["id"]),
                )
            )
            is None
        )
    [run] = await runs_of(rule["id"])
    assert run.written_count == 0
    assert run.skipped["no_access"] >= 1


@pytest.mark.parametrize("change", [{"state": ConnectionState.PAUSED}, {"level_rank": 0}])
async def test_connection_step_rechecks_current_connection(world, monkeypatch, change):
    from .connection_fakes import Scenario, install
    from .test_connections_api import activate
    from .test_connections_api import create as create_connection

    await only_defaults(world.acme)
    scenario = install(monkeypatch, Scenario())
    connection = await activate(
        world.owner, await create_connection(world.owner, world.acme, level_rank=10)
    )
    database = await create_database(world.owner, world.general, level_rank=10)
    await rule_for(
        world,
        database,
        "Send note",
        {"type": "row_created"},
        {
            "type": "connection_action",
            "connection_id": connection["id"],
            "action": "create_note",
            "inputs": {"title": "{{item.title}}"},
        },
        actor=world.owner,
    )
    await create_row(world.owner, database, "Internal row")
    get_connection = connections.get_connection
    apply = row_steps._apply
    applying = False
    changed = False

    async def apply_steps(*args, **kwargs):
        nonlocal applying
        applying = True
        return await apply(*args, **kwargs)

    async def change_before_access(session, principal, connection_id, **kwargs):
        nonlocal changed
        if applying and not changed:
            async with SessionLocal() as admin:
                await admin.execute(
                    update(Connection).where(Connection.id == connection_id).values(**change)
                )
                await admin.commit()
            changed = True
        return await get_connection(session, principal, connection_id, **kwargs)

    monkeypatch.setattr(row_steps, "_apply", apply_steps)
    monkeypatch.setattr(connections, "get_connection", change_before_access)
    await run_due()

    assert changed
    assert scenario.actions_run == []


async def test_date_scan_commits_each_bounded_chunk(world, monkeypatch):
    await only_defaults(world.acme)
    database = await create_database(world.editor, world.general)
    due = (await add_property(world.editor, database, "Due", "date"))["id"]
    done = (await add_property(world.editor, database, "Done", "checkbox"))["id"]
    for title in ("First", "Second", "Third"):
        await create_row(world.editor, database, title, values={due: {"start": "2020-01-01"}})
    rule = await rule_for(
        world,
        database,
        "Mark overdue",
        {"type": "date_reached", "property": due, "overdue": True},
        set_value(done, True),
    )
    apply = row_steps._apply
    committed = []

    async def see_previous_commit(*args, **kwargs):
        visible = await run_query(world.editor, database)
        committed.append(sum(row["values"].get(done, False) for row in visible["rows"]))
        await apply(*args, **kwargs)

    monkeypatch.setattr(row_steps, "DATE_BATCH", 1, raising=False)
    monkeypatch.setattr(row_steps, "_apply", see_previous_commit)
    await queue_date(rule, datetime.now(UTC))
    await run_due()

    assert committed == [0, 1, 2]
    assert [run.written_count for run in await runs_of(rule["id"])] == [1, 1, 1]


async def test_deadline_scan_resumes_at_rate_limit_without_enqueuing_more_jobs(
    world, db, monkeypatch
):
    await only_defaults(world.acme)
    monkeypatch.setattr(row_steps, "DATE_BATCH", 1)
    monkeypatch.setattr(engine, "RULE_RUNS_PER_HOUR", 1)
    database = await create_database(world.editor, world.general)
    due = (await add_property(world.editor, database, "Due", "date"))["id"]
    done = (await add_property(world.editor, database, "Done", "checkbox"))["id"]
    first = datetime.now(UTC) + timedelta(days=1)
    rows = sorted(
        [
            await create_row(
                world.editor,
                database,
                values={due: {"start": (first - timedelta(minutes=5)).isoformat()}},
            )
            for _ in range(3)
        ],
        key=lambda row: row["id"],
    )
    rule = await rule_for(
        world,
        database,
        "Mark due",
        {"type": "date_reached", "property": due},
        set_value(done, True),
    )
    rule_id = uuid.UUID(rule["id"])
    await queue_date(rule, first)
    await run_due()
    await queue_date(rule, first + timedelta(minutes=15))
    await run_due()

    assert await waiting_jobs() == []
    assert len(await runs_of(rule["id"])) == 1
    assert await db.scalar(
        select(AutomationRule.deadline_cursor_id).where(AutomationRule.id == rule_id)
    ) == uuid.UUID(rows[0]["id"])
    await db.execute(
        update(AutomationRun)
        .where(AutomationRun.rule_id == rule_id)
        .values(created_at=func.now() - timedelta(hours=2))
    )
    await db.commit()

    await queue_date(rule, first + timedelta(days=2))
    await run_due()

    assert await waiting_jobs() == []
    assert len(await runs_of(rule["id"])) == 2
    assert [bool((await get_row(world.editor, row))["values"].get(done)) for row in rows] == [
        True,
        True,
        False,
    ]


async def test_empty_deadline_chunks_leave_no_history_or_visible_count(world, db, monkeypatch):
    await only_defaults(world.acme)
    monkeypatch.setattr(engine, "DEADLINE_CHUNKS_PER_TICK", 1)
    database = await create_database(world.owner, world.general)
    due = (await add_property(world.owner, database, "Due", "date"))["id"]
    for _ in range(row_steps.DATE_BATCH + 1):
        await create_row(world.owner, database, level_rank=20)
    rule = await rule_for(
        world,
        database,
        "Copy due rows",
        {"type": "date_reached", "property": due},
        {"type": "duplicate_row"},
        actor=world.owner,
    )
    first = datetime.now(UTC)
    await queue_date(rule, first)
    await run_due()

    cursor = select(AutomationRule.deadline_cursor_id).where(
        AutomationRule.id == uuid.UUID(rule["id"])
    )
    assert await db.scalar(cursor) is not None
    assert await waiting_jobs() == []
    await queue_date(rule, first + timedelta(minutes=15))
    await run_due()

    assert await db.scalar(cursor) is None
    assert await runs_of(rule["id"]) == []
    history = await world.editor.client.get(f"/automation-rules/{rule['id']}/runs")
    assert history.status_code == 200, history.text
    assert history.json()["items"] == []


async def test_unreadable_rows_do_not_use_the_deadline_scan_budget(world, db, monkeypatch):
    await only_defaults(world.acme)
    monkeypatch.setattr(engine, "DEADLINE_CHUNKS_PER_TICK", 1)
    monkeypatch.setattr(row_steps, "DATE_BATCH", 1)
    database = await create_database(world.owner, world.general)
    due = (await add_property(world.owner, database, "Due", "date"))["id"]
    hidden, visible = sorted(
        [
            await create_row(world.owner, database, values={due: {"start": "2020-01-01"}})
            for _ in range(2)
        ],
        key=lambda row: row["id"],
    )
    raised = await world.owner.client.put(f"/pages/{hidden['id']}/level", json={"level_rank": 20})
    assert raised.is_success, raised.text
    assert (await world.editor.client.get(f"/database-rows/{hidden['id']}")).status_code == 404
    rule = await rule_for(
        world,
        database,
        "Remind me",
        {"type": "date_reached", "property": due, "overdue": True},
        {"type": "notify", "user_ids": [str(world.editor.id)]},
    )
    await queue_date(rule, datetime.now(UTC))
    await run_due()

    delivered = await db.scalars(
        select(Notification.source_id).where(Notification.kind == "database_reminder")
    )
    assert delivered.all() == [uuid.UUID(visible["id"])]
    cursor = select(AutomationRule.deadline_cursor_id).where(
        AutomationRule.id == uuid.UUID(rule["id"])
    )
    assert await db.scalar(cursor) is None


async def test_deadline_partial_recipient_access_preserves_authorized_deliveries(world, db):
    await only_defaults(world.acme)
    database = await create_database(world.owner, world.general)
    due = (await add_property(world.owner, database, "Due", "date"))["id"]
    row = await create_row(
        world.owner, database, level_rank=10, values={due: {"start": "2020-01-01"}}
    )
    recipients = [world.owner.id, world.editor.id, world.viewer.id]
    rule = await rule_for(
        world,
        database,
        "Remind permitted readers",
        {"type": "date_reached", "property": due, "overdue": True},
        {"type": "notify", "user_ids": [str(user_id) for user_id in recipients]},
        actor=world.owner,
    )
    first = datetime.now(UTC)
    await queue_date(rule, first)
    await run_due()
    await queue_date(rule, first + timedelta(minutes=15))
    await run_due()

    delivered = await db.scalars(
        select(Notification.user_id).where(
            Notification.kind == "database_reminder",
            Notification.source_id == uuid.UUID(row["id"]),
        )
    )
    assert sorted(delivered) == sorted(recipients[:2])
    [run] = await runs_of(rule["id"])
    assert run.written_count == 1
    assert run.skipped == {"no_access": 1}


async def test_deadline_outbound_receipt_survives_failed_step_and_rule_revision(
    world, db, monkeypatch
):
    from .connection_fakes import Scenario, install
    from .test_connections_api import activate
    from .test_connections_api import create as create_connection

    await only_defaults(world.acme)
    scenario = install(monkeypatch, Scenario())
    connection = await activate(world.owner, await create_connection(world.owner, world.acme))
    database = await create_database(world.owner, world.general)
    due = (await add_property(world.owner, database, "Due", "date"))["id"]
    suggestion = (await add_property(world.owner, database, "Suggestion", "text"))["id"]
    await create_row(world.owner, database, "Send once", values={due: {"start": "2020-01-01"}})
    send = {
        "type": "connection_action",
        "connection_id": connection["id"],
        "action": "create_note",
        "inputs": {"title": "{{item.title}}"},
    }
    rule = await rule_for(
        world,
        database,
        "Send a note once",
        {"type": "date_reached", "property": due, "overdue": True},
        send,
        {"type": "fill_property", "property": suggestion, "instruction": "Classify the row."},
        actor=world.owner,
    )
    first = datetime.now(UTC)
    await queue_date(rule, first)
    await run_due()
    assert scenario.actions_run == ["Send once"]
    assert await db.scalar(select(AutomationRowDeadline.id)) is None

    result = await world.owner.client.patch(
        f"/automation-rules/{rule['id']}", json={"action": action(database, send)}
    )
    assert result.status_code == 200, result.text
    await queue_date(rule, first + timedelta(minutes=15))
    await run_due()

    assert scenario.actions_run == ["Send once"]
    assert await db.scalar(select(AutomationRowDeadline.id)) is not None


async def test_five_concurrent_deadline_outbound_runs_complete(world, api, monkeypatch):
    from .connection_fakes import Scenario, install
    from .test_connections_api import activate
    from .test_connections_api import create as create_connection

    await only_defaults(world.acme)
    scenario = install(monkeypatch, Scenario())
    rules = []
    titles = [f"Due row {index}" for index in range(5)]
    for title in titles:
        project = await api.create_project(world.owner, world.acme, title)
        connection = await activate(
            world.owner, await create_connection(world.owner, world.acme, name=title)
        )
        database = await create_database(world.owner, project["id"])
        due = (await add_property(world.owner, database, "Due", "date"))["id"]
        await create_row(world.owner, database, title, values={due: {"start": "2020-01-01"}})
        rules.append(
            await rule_for(
                world,
                database,
                title,
                {"type": "date_reached", "property": due, "overdue": True},
                {
                    "type": "connection_action",
                    "connection_id": connection["id"],
                    "action": "create_note",
                    "inputs": {"title": "{{item.title}}"},
                },
                actor=world.owner,
            )
        )

    ready = asyncio.Barrier(len(rules))
    start = actions._start_outward

    async def start_together(*args, **kwargs):
        await ready.wait()
        return await start(*args, **kwargs)

    monkeypatch.setattr(actions, "_start_outward", start_together)
    now = datetime.now(UTC)
    since = now - timedelta(minutes=15)
    async with asyncio.timeout(10), asyncio.TaskGroup() as runs:
        for rule in rules:
            runs.create_task(
                engine.run_rule(
                    rule_id=uuid.UUID(rule["id"]),
                    trigger="schedule",
                    key=f"{now.isoformat()}~{since.isoformat()}~",
                )
            )

    assert sorted(scenario.actions_run) == titles
    for rule in rules:
        [run] = await runs_of(rule["id"])
        assert run.status == "succeeded"
        assert run.written_count == 1


@pytest.mark.parametrize(
    ("deadline", "before", "after"),
    [
        ("2026-11-21T22:59:00Z", "2026-11-21T22:50:00Z", "2026-11-21T23:05:00Z"),
        ("2026-10-25T01:30:00Z", "2026-10-25T00:35:00Z", "2026-10-25T01:35:00Z"),
    ],
    ids=["midnight", "fall-back"],
)
def test_timed_deadlines_match_by_instant_across_clock_boundaries(deadline, before, after):
    zone = ZoneInfo("Europe/Rome")
    first = datetime.fromisoformat(before).astimezone(zone)
    second = datetime.fromisoformat(after).astimezone(zone)
    trigger = RuleDateReachedTrigger(property="due")
    assert not row_steps._date_matches(trigger, deadline, first)
    assert row_steps._date_matches(trigger, deadline, second)


@pytest.mark.parametrize("budget_exhausted", [False, True])
async def test_deadline_receipt_waits_for_completed_steps(world, monkeypatch, budget_exhausted):
    await only_defaults(world.acme)
    database = await create_database(world.editor, world.general)
    due = (await add_property(world.editor, database, "Due", "date"))["id"]
    done = (await add_property(world.editor, database, "Done", "checkbox"))["id"]
    suggestion = (await add_property(world.editor, database, "Suggestion", "text"))["id"]
    row = await create_row(world.editor, database, values={due: {"start": "2020-01-01"}})
    second = await create_row(world.editor, database, values={due: {"start": "2020-01-01"}})
    rule = await rule_for(
        world,
        database,
        "Suggest on overdue row",
        {"type": "date_reached", "property": due, "overdue": True},
        set_value(done, True),
        {"type": "duplicate_row"},
        {"type": "fill_property", "property": suggestion, "instruction": "Classify the row."},
    )
    first = datetime.now(UTC)
    with monkeypatch.context() as blocked:
        if budget_exhausted:
            install_model(blocked)

            async def no_budget(*args):
                return False

            blocked.setattr(actions, "reserve_model_call", no_budget)
        await queue_date(rule, first)
        await run_due()
    assert not (await get_row(world.editor, row))["values"].get(done)
    assert not (await get_row(world.editor, second))["values"].get(done)
    assert (await run_query(world.editor, database))["total"] == 2
    async with SessionLocal() as session:
        assert await session.scalar(select(AutomationRowDeadline.id)) is None

    model = install_model(monkeypatch)
    model.replies = [{"value": "Suggested"}] * 2
    await queue_date(rule, first + timedelta(minutes=15))
    await run_due()

    assert (await get_row(world.editor, row))["values"][done]
    assert (await get_row(world.editor, second))["values"][done]
    history = await world.editor.client.get(f"/database-rows/{row['id']}/automation-history")
    assert any(change["pending"] == {suggestion: "Suggested"} for change in history.json())
    async with SessionLocal() as session:
        assert len((await session.scalars(select(AutomationRowDeadline.id))).all()) == 2


async def test_csv_creation_trigger_runs_only_after_mirror_exists(world):
    await only_defaults(world.acme)
    database = await create_database(world.editor, world.general)
    assignee = (await add_property(world.editor, database, "Assignee", "person"))["id"]
    rule = await rule_for(
        world,
        database,
        "Assign importing user",
        {"type": "row_created"},
        set_value(assignee, None, "actor"),
    )
    response = await world.owner.client.post(
        f"/databases/{database['id']}/import", json={"csv": "Name\nImported\n", "dry_run": False}
    )
    assert response.status_code == 200, response.text
    assert await waiting_jobs() == []

    # Run ordinary jobs without making the periodic mirror sweeper due.
    await run_jobs()

    [row] = (await run_query(world.editor, database))["rows"]
    assigned = (await get_row(world.editor, row))["values"][assignee]
    assert assigned == [str(world.owner.id)]
    [run] = await runs_of(rule["id"])
    assert run.written_count == 1


async def test_model_suggestion_uses_the_final_row_version(world, monkeypatch):
    await only_defaults(world.acme)
    model = install_model(monkeypatch)
    model.replies = [{"value": "Suggested"}]
    database = await create_database(world.editor, world.general)
    prop = (await add_property(world.editor, database, "Suggestion", "text"))["id"]
    done = (await add_property(world.editor, database, "Done", "checkbox"))["id"]
    await rule_for(
        world,
        database,
        "Suggest then update",
        {"type": "row_created"},
        {"type": "fill_property", "property": prop, "instruction": "Classify the row."},
        set_value(done, True),
    )
    row = await create_row(world.editor, database)
    await run_due()

    endpoint = f"/database-rows/{row['id']}/automation-history"
    history = (await world.editor.client.get(endpoint)).json()
    [suggestion] = [change for change in history if change["state"] == "pending"]
    assert suggestion["pending"] == {prop: "Suggested"}
    confirm = await world.editor.client.post(f"{endpoint}/{suggestion['id']}/confirm")
    assert confirm.status_code == 204, confirm.text
    values = (await get_row(world.editor, row))["values"]
    assert values[done]
    assert values[prop] == "Suggested"


async def test_undo_duplicate_preserves_later_descendants(world):
    await only_defaults(world.acme)
    database = await create_database(world.editor, world.general)
    await rule_for(world, database, "Duplicate", {"type": "row_created"}, {"type": "duplicate_row"})
    source = await create_row(world.editor, database)
    await run_due()
    [duplicate] = [
        row
        for row in (await run_query(world.editor, database))["rows"]
        if row["id"] != source["id"]
    ]
    page = await child(world.editor, duplicate | {"project_id": world.general}, "Added later")

    endpoint = f"/database-rows/{duplicate['id']}/automation-history"
    [change] = (await world.editor.client.get(endpoint)).json()
    undo = await world.editor.client.post(f"{endpoint}/{change['id']}/undo")

    assert undo.status_code == 409, undo.text
    assert (await world.editor.client.get(f"/pages/{page['id']}")).status_code == 200


async def test_saved_dry_run_uses_rule_owner_for_me_filter(world):
    await only_defaults(world.acme)
    database = await create_database(world.editor, world.general)
    assignee = (await add_property(world.editor, database, "Assignee", "person"))["id"]
    done = (await add_property(world.editor, database, "Done", "checkbox"))["id"]
    owner_row = await create_row(
        world.owner, database, "Owner assignment", values={assignee: [str(world.owner.id)]}
    )
    await create_row(
        world.editor, database, "Caller assignment", values={assignee: [str(world.editor.id)]}
    )
    await create_row(
        world.owner,
        database,
        "Confidential assignment",
        level_rank=20,
        values={assignee: [str(world.owner.id)]},
    )
    rule = await rule_for(
        world,
        database,
        "Complete my tasks",
        {"type": "row_created"},
        set_value(done, True),
        filter={"property": assignee, "operator": "contains", "value": "me"},
        actor=world.owner,
    )

    preview = await world.editor.client.post(f"/automation-rules/{rule['id']}/dry-run", json={})

    assert preview.status_code == 200, preview.text
    assert [row["row_id"] for row in preview.json()["rows"]] == [owner_row["id"]]
