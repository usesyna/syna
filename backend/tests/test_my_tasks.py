from .conftest import Actor, Api, World
from .database_support import add_property, create_database, create_row, get_row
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
