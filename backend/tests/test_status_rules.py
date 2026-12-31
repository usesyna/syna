"""Rules on a status: only the changes they allow, whoever makes them and however."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import select

from syna.automations.models import AutomationRowChange
from syna.databases import rows as rows_service
from syna.databases.access import get_database
from syna.databases.models import DatabaseRow
from syna.databases.properties import Property, PropertyType, Schema
from syna.databases.status_rules import Mover, Moves, MoveState, RowChange
from syna.db import SessionLocal
from syna.permissions import Role
from syna.workspaces.models import GroupMember

from .automation_support import only_defaults, run_due, runs_of
from .conftest import Actor, Api, World
from .database_support import (
    add_property,
    create_database,
    create_row,
    get_row,
    option_id,
    run_query,
    update_row,
)
from .mcp_support import call, connect, ok
from .test_automations_database_rows import rule_for, set_value
from .test_mcp import token

STATES = (
    ("Open", "to_do"),
    ("Doing", "in_progress"),
    ("Review", "in_progress"),
    ("Done", "complete"),
)


async def board(world: World, *rules: dict, **config) -> tuple[dict, dict]:
    """A database with a status from Open to Done, and other properties the rules name."""
    owner = world.owner
    database = await create_database(owner, world.general, "Issues", level_rank=0)
    props = {
        name: await add_property(owner, database, name, type, **more)
        for name, type, more in (
            ("Kind", "select", {"options": [{"name": "Bug"}, {"name": "Task"}]}),
            ("Owner", "person", {}),
            ("Notes", "text", {}),
            ("Tested", "checkbox", {}),
            ("Finished", "date", {}),
            ("By", "person", {}),
        )
    }
    options = [{"name": name, "group": group} for name, group in STATES]
    props["Status"] = await add_property(
        owner, database, "Status", "status", options=options, rules=list(rules), **config
    )
    return database, props


def step(name: str, sources: list[str] | None, to: str, **more) -> dict:
    return {"name": name, "from": sources, "to": to, **more}


FLOW = (
    step("Start", ["Open"], "Doing"),
    step("Send to review", ["Doing"], "Review", required=["Notes", "Tested"]),
    step("Send back", ["Review"], "Doing"),
    step(
        "Close",
        ["Review"],
        "Done",
        set=[
            {"property_id": "Finished", "source": "today"},
            {"property_id": "By", "source": "mover"},
        ],
    ),
)


async def move(actor: Actor, row: dict, props: dict, to: str | None, **values):
    now = await get_row(actor, row)
    target = option_id(props["Status"], to) if to else None
    return await actor.client.patch(
        f"/database-rows/{row['id']}",
        json={
            "base_version": now["version"],
            "values": {
                props["Status"]["id"]: target,
                **{props[name]["id"]: value for name, value in values.items()},
            },
        },
    )


def refused(response, code: str) -> dict:
    assert response.status_code in (403, 409, 422), response.text
    body = response.json()
    assert body["code"] == f"database_row.{code}", body
    return body


def status_of(row: dict, props: dict) -> str | None:
    value = row["values"].get(props["Status"]["id"])
    return next(
        (
            option["name"]
            for option in props["Status"]["config"]["options"]
            if option["id"] == value
        ),
        None,
    )


async def put(row: dict, props: dict, status: str | None) -> None:
    """The row in this status, however it got there."""
    async with SessionLocal() as session:
        found = await session.get_one(DatabaseRow, uuid.UUID(row["id"]))
        values = {key: value for key, value in found.values.items() if key != props["Status"]["id"]}
        if status is not None:
            values[props["Status"]["id"]] = option_id(props["Status"], status)
        found.values = values
        await session.commit()


async def configure(actor: Actor, database: dict, props: dict, **config):
    status = props["Status"]
    return await actor.client.patch(
        f"/databases/{database['id']}/properties/{status['id']}",
        json={"config": {**status["config"], **config}},
    )


async def test_a_status_goes_only_where_a_rule_leads(world: World) -> None:
    database, props = await board(world, *FLOW)
    status = props["Status"]
    row = await create_row(
        world.editor, database, "One", values={status["id"]: option_id(status, "Open")}
    )

    body = refused(await move(world.editor, row, props, "Done"), "move_not_allowed")
    assert body["params"]["from"] == "Open"
    assert body["params"]["to"] == "Done"
    assert body["params"]["allowed"] == ["Doing"]
    assert "Doing" in body["detail"]

    assert (await move(world.editor, row, props, "Doing")).is_success
    body = refused(await move(world.editor, row, props, "Review"), "move_incomplete")
    assert body["params"]["rule"] == "Send to review"
    assert [item["name"] for item in body["params"]["missing"]] == ["Notes", "Tested"]
    # A box that is not ticked is not filled in, and what is missing may come with the change.
    body = refused(
        await move(world.editor, row, props, "Review", Notes="Seen", Tested=False),
        "move_incomplete",
    )
    assert [item["id"] for item in body["params"]["missing"]] == [props["Tested"]["id"]]
    done = await move(world.editor, row, props, "Review", Notes="Seen", Tested=True)
    assert done.is_success, done.text

    done = await move(world.editor, row, props, "Done")
    assert done.is_success, done.text
    values = done.json()["values"]
    assert values[props["By"]["id"]] == [str(world.editor.id)]
    assert str(datetime.now(UTC).year) in str(values[props["Finished"]["id"]])

    # No way back, and no emptying it.
    refused(await move(world.editor, row, props, "Open"), "move_not_allowed")
    refused(await move(world.owner, row, props, None), "move_not_allowed")
    # The other properties are free, and so is writing the status it has.
    assert (await move(world.editor, row, props, "Done", Notes="Later")).is_success


async def test_a_row_starts_where_the_rules_or_the_default_say(world: World) -> None:
    database, props = await board(world, *FLOW)
    owner, status = world.owner, props["Status"]
    url = f"/databases/{database['id']}/rows"

    async def starts() -> dict[str, str]:
        answer = await owner.client.post(f"{url}/moves", json={})
        assert answer.is_success, answer.text
        names = {option["id"]: option["name"] for option in status["config"]["options"]}
        return {names[one["option_id"]]: one["state"] for one in answer.json()["start"]}

    # Where no rule says it, in the default option.
    assert status["config"]["default_option_id"] == option_id(status, "Open")
    assert await starts() == {"Open": "allowed"}
    assert status_of(await create_row(owner, database), props) == "Open"
    late = {"title": "Late", "values": {status["id"]: option_id(status, "Review")}}
    response = await owner.client.post(url, json=late)
    assert refused(response, "move_not_allowed")["params"]["allowed"] == ["Open"]

    # A rule for new rows wins over the default, and asks for what it asks.
    rules = [*FLOW, step("Report", ["none"], "Doing", required=["Notes"])]
    done = await configure(owner, database, props, rules=rules)
    assert done.is_success, done.text
    assert await starts() == {"Doing": "incomplete"}
    row = await create_row(owner, database, values={props["Notes"]["id"]: "Broken"})
    assert status_of(row, props) == "Doing"
    # What it asks for is not there: the row is made, and has no status yet.
    row = await create_row(owner, database)
    assert status_of(row, props) is None
    refused(await move(owner, row, props, "Open"), "move_not_allowed")
    refused(await move(owner, row, props, "Doing"), "move_incomplete")
    assert (await move(owner, row, props, "Doing", Notes="Now")).is_success


async def test_who_may_make_a_change(world: World) -> None:
    owner, editor = world.owner, world.editor
    group = await owner.client.post(f"/workspaces/{world.acme}/groups", json={"name": "Quality"})
    assert group.is_success, group.text
    group_id = group.json()["id"]
    by_group = {"kind": "group", "id": group_id}
    both = {"kind": "all", "of": [{"kind": "person", "property_id": "Owner"}, by_group]}
    database, props = await board(
        world,
        step("Take", ["Open"], "Doing", who=[{"kind": "person", "property_id": "Owner"}]),
        step("Check", ["Doing"], "Review", who=[by_group]),
        step("Undo", ["Review"], "Open", who=[{"kind": "creator"}]),
        step("Approve", ["Review"], "Done", who=[both]),
        step("Reopen", ["Done"], "Open", who=[{"kind": "admins"}]),
        step("Skip", ["Open"], "Done", who=[{"kind": "user", "id": str(owner.id)}]),
    )
    status, person = props["Status"], props["Owner"]["id"]
    row = await create_row(owner, database, values={status["id"]: option_id(status, "Open")})

    body = refused(await move(editor, row, props, "Doing"), "move_not_yours")
    assert body["params"]["rule"] == "Take"
    # Nobody names themselves and takes the row in the same change.
    refused(await move(editor, row, props, "Doing", Owner=[str(editor.id)]), "move_not_yours")
    await update_row(editor, row, {person: [str(editor.id)]})
    assert (await move(editor, row, props, "Doing")).is_success

    # An admin is not above the rules, and the answer does not say whose they are.
    body = refused(await move(owner, row, props, "Review"), "move_not_yours")
    assert "Quality" not in str(body)
    assert group_id not in str(body)
    async with SessionLocal() as session:
        session.add(
            GroupMember(
                workspace_id=uuid.UUID(world.acme),
                group_id=uuid.UUID(group_id),
                user_id=uuid.UUID(str(editor.id)),
            )
        )
        await session.commit()
    assert (await move(editor, row, props, "Review")).is_success

    refused(await move(editor, row, props, "Open"), "move_not_yours")
    refused(await move(owner, row, props, "Done"), "move_not_yours")
    assert (await move(editor, row, props, "Done")).is_success
    refused(await move(editor, row, props, "Open"), "move_not_yours")
    assert (await move(owner, row, props, "Open")).is_success
    refused(await move(editor, row, props, "Done"), "move_not_yours")
    assert (await move(owner, row, props, "Done")).is_success


async def test_rules_of_one_kind_of_rows(world: World) -> None:
    kind = {"property_id": "Kind", "option_ids": ["Bug"]}
    database, props = await board(
        world,
        step("Fix", ["Open"], "Doing", when=kind),
        step("Fixed", ["Doing"], "Done", when=kind),
        step("Report", ["none"], "Open", when=kind),
    )
    owner = world.owner
    bug = {props["Kind"]["id"]: option_id(props["Kind"], "Bug")}
    task = {props["Kind"]["id"]: option_id(props["Kind"], "Task")}
    row = await create_row(owner, database, values=bug)
    assert status_of(row, props) == "Open"
    refused(await move(owner, row, props, "Done"), "move_not_allowed")
    # No rule is about a task: it goes anywhere.
    other = await create_row(owner, database, values=task)
    assert status_of(other, props) == "Open"
    assert (await move(owner, other, props, "Review")).is_success
    # In a status that the rules of its new kind do not know, it starts again.
    await update_row(owner, other, bug)
    refused(await move(owner, other, props, "Done"), "move_not_allowed")
    assert (await move(owner, other, props, "Open")).is_success


async def test_the_moves_a_client_offers(world: World, api: Api) -> None:
    database, props = await board(
        world, *FLOW, step("Force", None, "Done", who=[{"kind": "admins"}])
    )
    status = props["Status"]
    row = await create_row(
        world.owner, database, "One", values={status["id"]: option_id(status, "Open")}
    )
    assert (await move(world.owner, row, props, "Doing")).is_success

    def told(moves: list[dict]) -> dict[str, tuple]:
        names = {option["id"]: option["name"] for option in status["config"]["options"]}
        return {
            names[one["option_id"]]: (one["state"], one["rule"], len(one["missing"]))
            for one in moves
        }

    assert told((await get_row(world.owner, row))["moves"]) == {
        "Review": ("incomplete", "Send to review", 2),
        "Done": ("allowed", "Force", 0),
    }
    assert told((await get_row(world.editor, row))["moves"]) == {
        "Review": ("incomplete", "Send to review", 2),
        "Done": ("not_yours", "Force", 0),
    }
    assert (await get_row(world.viewer, row))["moves"] == []

    hidden = await create_row(world.owner, database, "Hidden", level_rank=20)
    url = f"/databases/{database['id']}/rows/moves"
    answer = await world.editor.client.post(url, json={"row_ids": [row["id"], hidden["id"]]})
    assert answer.status_code == 200, answer.text
    assert list(answer.json()["rows"]) == [row["id"]]
    assert told(answer.json()["rows"][row["id"]])["Done"][0] == "not_yours"
    assert (await world.viewer.client.post(url, json={})).json() == {"start": [], "rows": {}}

    async with connect(await token(api, world.editor)) as mcp:
        read = await ok(mcp, "get_row", row_id=row["id"])
    moves = {one["to"]: one for one in read.data["row"]["moves"]}
    assert {to: one["state"] for to, one in moves.items()} == {
        "Review": "incomplete",
        "Done": "not_yours",
    }
    assert moves["Review"]["fill_in"] == ["Notes", "Tested"]


async def test_a_link_the_person_cannot_read_does_not_count(world: World) -> None:
    owner, editor = world.owner, world.editor
    secrets = await create_database(owner, world.general, "Contracts")
    secret = await create_row(owner, secrets, "Hidden", level_rank=20)
    database, props = await board(world)
    status = props["Status"]
    link = await add_property(owner, database, "Contract", "relation", database_id=secrets["id"])
    done = await configure(
        owner, database, props, rules=[step("Close", ["Open"], "Done", required=["Contract"])]
    )
    assert done.is_success, done.text
    values = {status["id"]: option_id(status, "Open"), link["id"]: [secret["id"]]}
    row = await create_row(owner, database, values=values)
    [offered] = (await get_row(editor, row))["moves"]
    assert offered["missing"] == [link["id"]]
    refused(await move(editor, row, props, "Done"), "move_incomplete")
    assert (await move(owner, row, props, "Done")).is_success


async def test_without_rules_nothing_changes(world: World) -> None:
    database, props = await board(world)
    status = props["Status"]
    assert "rules" not in status["config"]
    row = await create_row(world.editor, database)
    for to in ("Done", "Open", None, "Review"):
        assert (await move(world.editor, row, props, to)).is_success
    assert (await get_row(world.editor, row))["moves"] is None
    answer = await world.editor.client.post(
        f"/databases/{database['id']}/rows/moves", json={"row_ids": [row["id"]]}
    )
    assert answer.json() == {"start": None, "rows": None}
    done = await configure(
        world.editor, database, props, default_option_id=option_id(status, "Done")
    )
    assert done.is_success, done.text


async def test_many_rows_at_once_change_together_or_not_at_all(world: World) -> None:
    database, props = await board(world, *FLOW)
    owner, status = world.owner, props["Status"]
    opened, reviewed = [await create_row(owner, database, name) for name in ("Open", "Review")]
    await put(reviewed, props, "Review")
    url = f"/databases/{database['id']}/rows/bulk-update"
    body = {
        "row_ids": [reviewed["id"], opened["id"]],
        "values": {status["id"]: option_id(status, "Done")},
    }
    answer = refused(await world.editor.client.post(url, json=body), "move_not_allowed")
    assert answer["params"]["row"] == "Open"
    assert answer["params"]["row_id"] == opened["id"]
    assert status_of(await get_row(owner, reviewed), props) == "Review"
    done = await world.editor.client.post(url, json={**body, "row_ids": [reviewed["id"]]})
    assert done.is_success, done.text
    # What the rule writes is there too, for each row.
    values = (await get_row(owner, reviewed))["values"]
    assert values[props["By"]["id"]] == [str(world.editor.id)]


async def test_a_card_dragged_a_file_a_copy_and_a_merge(world: World) -> None:
    database, props = await board(world, *FLOW)
    editor, status = world.editor, props["Status"]
    row = await create_row(editor, database, "Card")
    url = f"/databases/{database['id']}"

    async def drag(to: str):
        now = await get_row(editor, row)
        cell = {
            "row_id": row["id"],
            "property_id": status["id"],
            "expected_version": now["version"],
            "expected_value": now["values"][status["id"]],
            "value": option_id(status, to),
        }
        return await editor.client.post(f"{url}/rows/spreadsheet", json={"cells": [cell]})

    refused(await drag("Done"), "move_not_allowed")
    answer = await drag("Doing")
    assert answer.is_success, answer.text
    # Undoing it is a change too: no rule leads from Doing to Open.
    refused(await drag("Open"), "move_not_allowed")

    csv = {"csv": "Name,Status\nFrom a file,Done\n", "dry_run": False}
    refused(await editor.client.post(f"{url}/import", json=csv), "move_not_allowed")
    csv["csv"] = "Name,Status\nFrom a file,Open\n"
    done = await editor.client.post(f"{url}/import", json=csv)
    assert done.is_success, done.text

    # A copy is a new row.
    copy = await editor.client.post(f"/database-rows/{row['id']}/duplicate")
    assert copy.is_success, copy.text
    assert status_of(copy.json(), props) == "Open"

    # A row takes the status of its duplicate only where a rule lets it start.
    async with SessionLocal() as session:
        principal = editor.principal
        found = await get_database(session, principal, uuid.UUID(database["id"]), Role.EDITOR)
        blank = await rows_service.create_row(
            session, principal, found, title="Blank", apply_status_defaults=False
        )
        await session.commit()
    body = {"row_ids": [row["id"]], "keep_id": str(blank)}
    refused(await editor.client.post(f"{url}/rows/merge", json=body), "move_not_allowed")


async def test_agents_and_automations_are_held_to_them(world: World, api: Api) -> None:
    await only_defaults(world.acme)
    database, props = await board(world, *FLOW)
    owner, editor, status = world.owner, world.editor, props["Status"]
    notes = props["Notes"]["id"]
    row = await create_row(
        owner, database, "Card", values={status["id"]: option_id(status, "Open")}
    )
    async with connect(await token(api, editor)) as mcp:
        now = await get_row(editor, row)
        asked = {"row_id": row["id"], "base_version": now["version"]}
        result = await call(mcp, "update_row", **asked, values={"Status": "Done"})
        assert result.is_error
        assert result.error["code"] == "database_row.move_not_allowed"
        assert "it can go to Doing" in result.text
        await ok(mcp, "update_row", **asked, values={"Status": "Doing"})

    rule = await rule_for(
        world,
        database,
        "Close what is ready",
        {"type": "property_changed", "property": notes, "to": "ready"},
        set_value(status["id"], option_id(status, "Done")),
    )
    await update_row(editor, row, {notes: "ready"})
    await run_due()
    [run] = await runs_of(rule["id"])
    assert run.status == "failed"
    assert "Status" in run.error
    assert "Card" not in run.error
    assert status_of(await get_row(owner, row), props) == "Doing"

    await update_row(editor, row, {notes: "Seen", props["Tested"]["id"]: True})
    assert (await move(editor, row, props, "Review")).is_success
    await update_row(editor, row, {notes: "ready"})
    await run_due()
    now = await get_row(owner, row)
    assert status_of(now, props) == "Done"
    assert now["values"][props["By"]["id"]] == [str(editor.id)]
    # What the rule of the status wrote is part of what the automation changed.
    async with SessionLocal() as session:
        changes = list(await session.scalars(select(AutomationRowChange)))
    assert any(props["By"]["id"] in (change.previous or {}) for change in changes)


async def test_a_form_starts_a_row_only_where_it_may(world: World) -> None:
    database, props = await board(world, step("Report", ["none"], "Open"), *FLOW)
    owner, status = world.owner, props["Status"]
    view = await owner.client.post(
        f"/databases/{database['id']}/views", json={"name": "Report", "layout": "form"}
    )
    assert view.is_success, view.text
    form = view.json()["id"]
    options = [option_id(status, name) for name in ("Open", "Done")]
    settings = {
        "enabled": True,
        "allow_internal": True,
        "fields": [
            {"property_id": "title", "property_type": "title"},
            {
                "property_id": status["id"],
                "property_type": "status",
                "label": "How far",
                "option_ids": options,
            },
        ],
    }
    manager = f"/databases/{database['id']}/forms/{form}"
    saved = await owner.client.put(manager, json=settings)
    assert saved.is_success, saved.text
    assert (await owner.client.patch(f"{manager}/accepting", json={"enabled": True})).is_success

    url = f"/database-forms/{form}/submissions"
    values = {"title": "Broken", status["id"]: options[1]}
    answer = await world.viewer.client.post(url, json={"values": values})
    assert answer.status_code == 422, answer.text
    body = answer.json()
    assert body["code"] == "database_form.status_not_allowed"
    assert body["params"] == {"field": "How far"}
    values[status["id"]] = options[0]
    answer = await world.viewer.client.post(url, json={"values": values})
    assert answer.is_success, answer.text
    assert [status_of(row, props) for row in (await run_query(owner, database))["rows"]] == ["Open"]


async def test_the_rules_are_of_the_admins(world: World) -> None:
    database, props = await board(world, *FLOW)
    owner, editor, status = world.owner, world.editor, props["Status"]
    url = f"/databases/{database['id']}/properties/{status['id']}"
    for config in (
        {**status["config"], "rules": []},
        {**status["config"], "default_option_id": option_id(status, "Done")},
        {"options": status["config"]["options"][:2]},
    ):
        answer = await editor.client.patch(url, json={"config": config})
        assert answer.status_code == 403, answer.text
    assert (await editor.client.delete(url)).status_code == 403
    convert = await editor.client.post(f"{url}/convert", json={"type": "select"})
    assert convert.status_code == 403, convert.text
    # Its name is not a rule, and saving it as it is changes nothing.
    renamed = await editor.client.patch(url, json={"name": "State"})
    assert renamed.is_success, renamed.text
    assert (await configure(editor, database, props)).is_success
    # Nor does an editor put rules on a status that has none.
    plain = await add_property(owner, database, "Other", "status", options=[{"name": "A"}])
    answer = await editor.client.patch(
        f"/databases/{database['id']}/properties/{plain['id']}",
        json={"config": {**plain["config"], "rules": [step("Any", None, "A")]}},
    )
    assert answer.status_code == 403, answer.text

    # A property the rules read stays what it is.
    notes = f"/databases/{database['id']}/properties/{props['Notes']['id']}"
    for answer in (
        await owner.client.delete(notes),
        await owner.client.post(f"{notes}/convert", json={"type": "number"}),
    ):
        assert answer.status_code == 409, answer.text
        assert answer.json()["code"] == "database.property_in_rules"
        assert answer.json()["params"]["rules"] == ["Send to review"]

    # An option that goes takes its rules with it, and only them.
    kept = [option for option in status["config"]["options"] if option["name"] != "Review"]
    done = await owner.client.patch(url, json={"config": {"options": kept}})
    assert done.is_success, done.text
    assert [rule["name"] for rule in done.json()["config"]["rules"]] == ["Start"]


async def test_rules_are_checked_when_saved(world: World) -> None:
    database, props = await board(world)
    owner = world.owner
    wrong = [
        {"name": "x", "to": "Open", "colour": "red"},
        {"name": "", "to": "Open"},
        {"name": "x"},
        {"name": "x", "to": "Nowhere"},
        {"name": "x", "from": [], "to": "Open"},
        {"name": "x", "from": ["Nowhere"], "to": "Open"},
        step("x", None, "Open", id="nope"),
        step("x", None, "Open", when={"property_id": "Notes", "option_ids": ["a"]}),
        step("x", None, "Open", when={"property_id": "Kind", "option_ids": []}),
        step("x", None, "Open", who=[{"kind": "person", "property_id": "Notes"}]),
        step("x", None, "Open", who=[{"kind": "user", "id": str(uuid.uuid4())}]),
        step("x", None, "Open", who=[{"kind": "group", "id": str(uuid.uuid4())}]),
        step("x", None, "Open", who=[{"kind": "all", "of": [{"kind": "admins"}]}]),
        step("x", None, "Open", who=[{"kind": "robots"}]),
        step("x", None, "Open", required=["Status"]),
        step("x", None, "Open", required=["Unknown"]),
        step("x", None, "Open", set=[{"property_id": "Finished", "value": "tomorrow"}]),
        step("x", None, "Open", set=[{"property_id": "Notes", "source": "now"}]),
        step("x", None, "Open", set=[{"property_id": "By", "source": "Notes"}]),
        step("x", None, "Open", set=[{"property_id": "Status", "value": "Done"}]),
    ]
    for rule in wrong:
        answer = await configure(owner, database, props, rules=[rule])
        assert answer.status_code == 422, (rule, answer.text)
        assert answer.json()["code"] == "database.invalid"
    saved = await configure(owner, database, props, rules=[step(" Any  way ", None, "open")])
    assert saved.is_success, saved.text
    [rule] = saved.json()["config"]["rules"]
    assert rule["name"] == "Any way"
    assert rule["to"] == option_id(props["Status"], "Open")
    # Sent back with its id, it is the same rule.
    again = await configure(owner, database, props, rules=[{**rule, "name": "Other"}])
    assert again.json()["config"]["rules"][0]["id"] == rule["id"]


def _alone(mover: Mover, *who: dict) -> MoveState:
    """What one rule from A to B says to this person, on a row that ``CREATOR`` made."""
    rule = {
        "id": "r",
        "name": "R",
        "from": ["a"],
        "to": "b",
        "when": None,
        "who": list(who),
        "required": [],
        "set": [],
    }
    options = [{"id": "a", "name": "A"}, {"id": "b", "name": "B"}]
    prop = Property("s", "S", PropertyType.STATUS, {"options": options, "rules": [rule]})
    change = RowChange({"s": "a"}, {"s": "b"}, "Row", CREATOR)
    return Moves(Schema([prop.dump()]), mover).judge(prop, change, "b").state


CREATOR = uuid.uuid4()


def test_a_run_of_an_agent_is_nobody_unless_somebody_asked() -> None:
    nobody, somebody = Mover(None), Mover(CREATOR)
    assert _alone(nobody) is MoveState.ALLOWED
    for who in ({"kind": "creator"}, {"kind": "admins"}, {"kind": "user", "id": str(CREATOR)}):
        assert _alone(nobody, who) is MoveState.NOT_YOURS
    assert _alone(somebody, {"kind": "creator"}) is MoveState.ALLOWED
    assert _alone(somebody, {"kind": "admins"}) is MoveState.NOT_YOURS
