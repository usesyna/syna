from .conftest import Actor, Api, World
from .database_support import add_property, create_database, create_row, get_row, update_row
from .mcp_support import connect, ok


async def tasks(actor: Actor, **params) -> list[dict]:
    response = await actor.client.get("/me/tasks", params=params)
    assert response.status_code == 200, response.text
    return response.json()


async def test_task_scope_applies_to_rows_databases_and_mcp(api: Api, world: World) -> None:
    for project, title in [
        (world.general, "Studio"),
        (world.secret, "Hidden"),
        (world.other_general, "Partner"),
    ]:
        db = await create_database(world.owner, project, title, level_rank=0)
        person = await add_property(world.owner, db, "Reviewer", "person")
        mine = {person["id"]: [str(world.editor.id)]}
        await create_row(world.owner, db, title, values=mine)
        if project == world.general:
            await create_row(world.owner, db, "Above clearance", values=mine, level_rank=20)
        await create_row(world.owner, db, "Unassigned")
    rows = await tasks(world.editor)
    assert {r["title"] for r in rows} == {"Studio", "Partner"}
    assert {r["database_title"] for r in rows} == {"Studio", "Partner"}
    assert [r["title"] for r in await tasks(world.editor, workspace_id=world.other)] == ["Partner"]
    assert await tasks(world.viewer, workspace_id=world.other) == []

    _, token = await api.token(world.editor, project_ids=[world.general], read_only=True)
    async with connect(token["token"]) as client:
        result = await ok(client, "list_my_tasks")
        assert [r["title"] for r in result.data["tasks"]] == ["Studio"]
        assert result.data["tasks"][0]["complete_status"] is None
        assert "Hidden" not in result.dump()
        assert "Above clearance" not in result.dump()
        assert not (await ok(client, "list_my_tasks", project_id=world.secret)).data["tasks"]
    # On the wire, as text: the version update_row takes and the next page.
    _, token = await api.token(world.editor, read_only=True)
    async with connect(token["token"], structured=False) as client:
        first = await ok(client, "list_my_tasks", limit=1)
        rest = await ok(client, "list_my_tasks", limit=1, offset=1)
    [line] = [line for line in first.text.splitlines() if line.startswith("- ")]
    assert " version=" in line
    assert " database_id=" in line
    assert "call again with offset=1" in first.text
    assert "call again with offset" not in rest.text


async def test_assignment_completion_and_schema_conflict(world: World) -> None:
    db = await create_database(world.owner, world.general, level_rank=0)
    lead = await add_property(world.owner, db, "Lead", "person")
    reviewer = await add_property(world.owner, db, "Reviewer", "person")
    check = await add_property(world.owner, db, "Shipped", "checkbox")
    stage = await add_property(world.owner, db, "Stage", "status")
    await create_row(world.owner, db, "Review", values={reviewer["id"]: [str(world.editor.id)]})
    row = await create_row(world.owner, db, "Ship", values={lead["id"]: [str(world.editor.id)]})
    assert len(await tasks(world.editor)) == 2
    url = f"/databases/{db['id']}"
    settings = {"assigned_property": lead["id"], "done_property": check["id"]}
    assert (
        await world.viewer.client.patch(url, json={"task_settings": settings})
    ).status_code == 403
    assert (
        await world.owner.client.patch(
            url, json={"task_settings": {"assigned_property": check["id"]}}
        )
    ).status_code == 422
    saved = await world.owner.client.patch(url, json={"task_settings": settings})
    assert saved.status_code == 200
    [task] = await tasks(world.editor)
    assert task["id"] == row["id"]
    assert task["complete_status"] is True
    body = {
        "base_version": task["version"],
        "base_schema_version": task["schema_version"],
        "values": {check["id"]: True},
    }
    row_url = f"/database-rows/{row['id']}"
    # A changed mapping makes even a current row version stale.
    option = stage["config"]["options"][1]
    settings.update(done_property=stage["id"], done_option=option["id"])
    assert (
        await world.owner.client.patch(url, json={"task_settings": settings})
    ).status_code == 200
    assert (await world.editor.client.patch(row_url, json=body)).status_code == 409
    [task] = await tasks(world.editor)
    assert task["complete_status"] == option["id"]
    body.update(base_schema_version=task["schema_version"], values={stage["id"]: option["id"]})
    assert (await world.editor.client.patch(row_url, json=body)).status_code == 200
    assert (await get_row(world.editor, row))["values"][stage["id"]] == option["id"]
    assert not await tasks(world.editor)
    settings.update(done_property=check["id"], done_option=None)
    await world.owner.client.patch(url, json={"task_settings": settings})
    [task] = await tasks(world.editor)
    assert task["status_name"] == option["name"]
    body.update(
        base_schema_version=task["schema_version"],
        base_version=task["version"],
        values={check["id"]: True},
    )
    assert (await world.editor.client.patch(row_url, json=body)).status_code == 200
    assert not await tasks(world.editor)


async def test_configured_select_completion_and_settings_validation(world: World) -> None:
    db = await create_database(world.owner, world.general)
    person = await add_property(world.owner, db, "Owner", "person")
    default_status = await add_property(world.owner, db, "Workflow", "status")
    state = await add_property(
        world.owner,
        db,
        "State",
        "select",
        options=[{"name": "Review", "color": "blue"}, {"name": "Shipped", "color": "green"}],
    )
    review, shipped = state["config"]["options"]
    url = f"/databases/{db['id']}"
    settings = {"done_property": state["id"]}
    for bad_option in (None, default_status["config"]["options"][-1]["id"]):
        response = await world.owner.client.patch(
            url, json={"task_settings": {**settings, "done_option": bad_option}}
        )
        assert response.status_code == 422, response.text
    response = await world.owner.client.patch(
        url, json={"task_settings": {**settings, "done_option": shipped["id"]}}
    )
    assert response.status_code == 200, response.text

    mine = {person["id"]: [str(world.editor.id)]}
    row = await create_row(world.owner, db, "Open", values={**mine, state["id"]: review["id"]})
    await create_row(world.owner, db, "Complete", values={**mine, state["id"]: shipped["id"]})
    [task] = await tasks(world.editor, status_name="Review")
    assert task["id"] == row["id"]
    assert task["status_property"] == state["id"]
    assert task["previous_status"] == review["id"]
    assert task["complete_status"] == shipped["id"]
    assert task["status"] == {
        "property_id": state["id"],
        "value": review["id"],
        "options": [
            {**review, "completes_task": False},
            {**shipped, "completes_task": True},
        ],
        "editable": True,
        "ruled": False,
    }
    assert not await tasks(world.editor, status_name="Shipped")
    await update_row(world.editor, row, {state["id"]: shipped["id"]})
    assert not await tasks(world.editor)


async def test_detected_select_completion_drives_feed_filters_and_counts(world: World) -> None:
    db = await create_database(world.owner, world.general)
    person = await add_property(world.owner, db, "Owner", "person")
    state = await add_property(
        world.owner,
        db,
        "Stato",
        "select",
        options=[{"name": name} for name in ("Da fare", "In attesa", "Da verificare", "FATTO")],
    )
    todo, waiting, _, done = state["config"]["options"]
    mine = {person["id"]: [str(world.editor.id)]}
    for option in (todo, waiting, done):
        await create_row(
            world.owner, db, option["name"], values={**mine, state["id"]: option["id"]}
        )
    response = await world.editor.client.get("/me/tasks/feed", params={"status_name": "In attesa"})
    assert response.status_code == 200, response.text
    [task] = response.json()["tasks"]
    assert task["title"] == "In attesa"
    assert task["status_name"] == "In attesa"
    assert task["status_property"] == state["id"]
    assert task["previous_status"] == waiting["id"]
    assert task["complete_status"] == done["id"]
    response = await world.editor.client.get("/me/tasks/counts")
    assert response.status_code == 200, response.text
    assert {(r["status_name"], r["count"]) for r in response.json()} == {
        ("Da fare", 1),
        ("In attesa", 1),
    }

    default_status = await add_property(world.owner, db, "Workflow", "status")
    rows = await tasks(world.editor)
    assert len(rows) == 3
    assert {row["status_property"] for row in rows} == {default_status["id"]}


async def test_ambiguous_select_is_not_auto_detected(world: World) -> None:
    db = await create_database(world.owner, world.general)
    person = await add_property(world.owner, db, "Owner", "person")
    state = await add_property(
        world.owner,
        db,
        "State",
        "select",
        options=[{"name": name} for name in ("Waiting", "Done", "Chiuso")],
    )
    done = state["config"]["options"][1]
    values = {person["id"]: [str(world.editor.id)], state["id"]: done["id"]}
    await create_row(world.owner, db, "Still assigned", values=values)
    [task] = await tasks(world.editor)
    assert task["title"] == "Still assigned"
    assert task["complete_status"] is None
    assert task["status_property"] is None
    assert task["status_name"] is None
    assert task["status"] is None


async def test_open_rows_are_paged_before_schema_parsing(api, world, monkeypatch):
    from syna.databases import assigned

    table = await create_database(world.owner, world.general)
    person = await add_property(world.owner, table, "Owner", "person")
    status = await add_property(world.owner, table, "State", "status")
    mine = {person["id"]: [str(world.editor.id)]}
    for title in ("First", "Second", "Third", "Fourth", "Fifth"):
        await create_row(world.owner, table, title, values=mine)
    done = next(o["id"] for o in status["config"]["options"] if o["group"] == "complete")
    await create_row(world.owner, table, "Completed", values={**mine, status["id"]: done})
    parsed = []
    schema = assigned.Schema

    def counting(properties):
        parsed.append(properties)
        return schema(properties)

    monkeypatch.setattr(assigned, "Schema", counting)
    materialized = []
    task = assigned.AssignedTask

    def record(**fields):
        materialized.append(fields["title"])
        return task(**fields)

    monkeypatch.setattr(assigned, "AssignedTask", record)
    assert [r["title"] for r in await tasks(world.editor, limit=2, offset=1)] == ["Fourth", "Third"]
    assert materialized == ["Fourth", "Third"]
    materialized.clear()
    assert len(parsed) == 1
    _, token = await api.token(world.editor, project_ids=[world.general], read_only=True)
    async with connect(token["token"]) as client:
        result = await ok(client, "list_my_tasks", limit=1, offset=1)
        assert [r["title"] for r in result.data["tasks"]] == ["Fourth"]
        assert materialized == ["Fourth", "Third"]
        assert result.data["has_more"]


async def test_due_order_filters_and_counts_precede_pagination(world):
    old = await create_database(world.owner, world.other_general, "Partner")
    person = await add_property(world.owner, old, "Owner", "person")
    due = await add_property(world.owner, old, "Due", "date")
    status = await add_property(world.owner, old, "State", "status")
    ready = status["config"]["options"][0]
    values = {
        person["id"]: [str(world.editor.id)],
        due["id"]: "2001-01-01",
        status["id"]: ready["id"],
    }
    await create_row(world.owner, old, "Overdue", values=values)
    table = await create_database(world.owner, world.general, "Studio")
    owner = await add_property(world.owner, table, "Owner", "person")
    await create_row(world.owner, table, "Undated", values={owner["id"]: [str(world.editor.id)]})
    await create_row(
        world.owner,
        table,
        "Restricted",
        values={owner["id"]: [str(world.editor.id)]},
        level_rank=30,
    )
    assert [r["title"] for r in await tasks(world.editor, order="due", limit=1)] == ["Overdue"]
    assert [
        r["title"]
        for r in await tasks(
            world.editor,
            project_id=world.other_general,
            database_id=old["id"],
            status_name=ready["name"],
            limit=1,
        )
    ] == ["Overdue"]
    assert not await tasks(world.editor, database_id=table["id"], status_name=ready["name"])
    facets = (await world.editor.client.get("/me/tasks/counts")).json()
    assert {(r["database_title"], r["status_name"], r["bucket"], r["count"]) for r in facets} == {
        ("Partner", ready["name"], "overdue", 1),
        ("Studio", None, "undated", 1),
    }


async def test_task_cursor_and_revision_survive_completion_on_an_older_page(world):
    table = await create_database(world.owner, world.general)
    person = await add_property(world.owner, table, "Owner", "person")
    due = await add_property(world.owner, table, "Due", "date")
    status = await add_property(world.owner, table, "State", "status")
    done = next(
        option["id"] for option in status["config"]["options"] if option["group"] == "complete"
    )
    mine = {person["id"]: [str(world.editor.id)]}
    first_row = await create_row(
        world.owner, table, "Dated", values={**mine, due["id"]: "2001-01-01"}
    )
    second_row = await create_row(world.owner, table, "Same title", values=mine)
    third_row = await create_row(world.owner, table, "Same title", values=mine)
    second_row, third_row = sorted((second_row, third_row), key=lambda row: row["id"])
    last_row = await create_row(world.owner, table, "Zebra", values=mine)

    async def feed(cursor=None):
        params = {"limit": 1, "project_id": world.general}
        if cursor is not None:
            params["cursor"] = cursor
        response = await world.editor.client.get("/me/tasks/feed", params=params)
        assert response.status_code == 200, response.text
        return response.json()

    first = await feed()
    second = await feed(first["next_cursor"])
    assert first["tasks"][0]["id"] == first_row["id"]
    assert second["tasks"][0]["id"] == second_row["id"]
    assert first["revision"] == second["revision"]

    restricted = await create_row(world.owner, table, "Restricted", values=mine, level_rank=30)
    assert restricted["id"] != first_row["id"]
    assert (await feed())["revision"] == first["revision"]

    await update_row(world.owner, second_row, {status["id"]: done})
    refreshed = await feed()
    assert refreshed["tasks"] == first["tasks"]
    assert refreshed["revision"] != first["revision"]
    third = await feed(second["next_cursor"])
    assert third["tasks"][0]["id"] == third_row["id"]
    assert third["tasks"] == (await feed(refreshed["next_cursor"]))["tasks"]
    assert third["revision"] == refreshed["revision"]
    last = await feed(third["next_cursor"])
    assert last["tasks"][0]["id"] == last_row["id"]
    assert last["next_cursor"] is None


async def test_a_task_says_whether_its_own_status_has_rules(world: World) -> None:
    """Without that, "no rules" and "no move from here" are the same empty list, as soon as
    another status of the database has rules."""
    db = await create_database(world.owner, world.general)
    person = await add_property(world.owner, db, "Owner", "person")
    stage = await add_property(world.owner, db, "Stage", "status")
    approval = await add_property(world.owner, db, "Approval", "status")
    # Both stand where the only rule leads, so nothing leads on from there.
    values = {prop["id"]: prop["config"]["options"][1]["id"] for prop in (stage, approval)}
    values[person["id"]] = [str(world.editor.id)]
    row = await create_row(world.owner, db, "Ship", values=values)

    async def set_rules(prop: dict) -> None:
        first, second, *_ = (option["id"] for option in prop["config"]["options"])
        rules = [{"name": "Go on", "from": [first], "to": second}]
        saved = await world.owner.client.patch(
            f"/databases/{db['id']}/properties/{prop['id']}",
            json={"config": {**prop["config"], "rules": rules}},
        )
        assert saved.is_success, saved.text

    async def ruled() -> bool:
        [task] = await tasks(world.editor)
        assert task["status"]["property_id"] == stage["id"]
        return task["status"]["ruled"]

    async def moves() -> list[dict] | None:
        answer = await world.editor.client.post(
            f"/databases/{db['id']}/rows/moves", json={"row_ids": [row["id"]]}
        )
        return (answer.json()["rows"] or {}).get(row["id"])

    assert (await ruled(), await moves()) == (False, None)
    await set_rules(approval)
    assert (await ruled(), await moves()) == (False, [])
    await set_rules(stage)
    assert (await ruled(), await moves()) == (True, [])
