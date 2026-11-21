from .conftest import Actor, World
from .database_support import add_property, create_database, create_row, get_row, run_query


async def child(actor: Actor, row: dict, title: str, **fields) -> dict:
    response = await actor.client.post(
        f"/projects/{row['project_id']}/pages",
        json={"parent_id": row["id"], "title": title, **fields},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_subpages_list_filter_and_sort_only_readable_direct_children(world: World) -> None:
    owner, viewer = world.owner, world.viewer
    database = await create_database(owner, world.general, level_rank=0)
    prop = await add_property(owner, database, "Sub-pages", "sub_pages")
    hidden_only = await create_row(owner, database, "Hidden children")
    mixed = await create_row(owner, database, "Mixed children")
    await child(owner, hidden_only, "Secret one", level_rank=20)
    await child(owner, hidden_only, "Secret two", level_rank=20)
    await child(owner, mixed, "Secret three", level_rank=20)
    visible = await child(owner, mixed, "Public", icon="📄")
    await child(owner, visible, "Grandchild")
    deleted = await child(owner, mixed, "Trashed child")
    assert (await owner.client.delete(f"/pages/{deleted['id']}")).status_code == 204

    key = prop["id"]
    expected = [{"id": visible["id"], "title": "Public", "icon": "📄", "kind": "doc"}]
    assert (await get_row(viewer, mixed))["values"][key] == expected
    assert (await get_row(viewer, hidden_only))["values"][key] == []

    for operator, expected_row in (("is_not_empty", mixed), ("is_empty", hidden_only)):
        result = await run_query(viewer, database, filter={"property": key, "operator": operator})
        assert [row["id"] for row in result["rows"]] == [expected_row["id"]]
        assert result["total"] == 1

    sorts = [
        {"property": key, "direction": "descending"},
        {"property": "title", "direction": "ascending"},
    ]
    result = await run_query(viewer, database, sorts=sorts, limit=1)
    assert [(row["id"], row["values"][key]) for row in result["rows"]] == [(mixed["id"], expected)]
    following = await run_query(viewer, database, sorts=sorts, cursor=result["next_cursor"])
    assert [row["id"] for row in following["rows"]] == [hidden_only["id"]]
    owner_result = await run_query(owner, database, sorts=sorts)
    assert [len(row["values"][key]) for row in owner_result["rows"]] == [2, 2]
    assert owner_result["rows"][0]["id"] == hidden_only["id"]


async def test_subpages_is_unique_and_read_only_and_creation_inherits_the_row_level(
    world: World,
) -> None:
    owner = world.owner
    database = await create_database(owner, world.general, level_rank=0)
    prop = await add_property(owner, database, "Sub-pages", "sub_pages")
    row = await create_row(owner, database, level_rank=10)
    created = await child(world.editor, row, "New child")
    assert (created["parent_id"], created["project_id"], created["level_rank"]) == (
        row["id"],
        row["project_id"],
        row["level_rank"],
    )
    assert (await get_row(owner, row))["values"][prop["id"]][0]["id"] == created["id"]

    row_path = f"/database-rows/{row['id']}"
    update = await owner.client.patch(
        row_path, json={"base_version": row["version"], "values": {prop["id"]: []}}
    )
    assert update.status_code == 422

    properties = f"/databases/{database['id']}/properties"
    spec = {"name": "Other pages", "type": "sub_pages"}
    assert (await owner.client.post(properties, json=spec)).status_code == 422
    text = await add_property(owner, database, "Text", "text")
    convert = await owner.client.post(
        f"{properties}/{text['id']}/convert", json={"type": "sub_pages", "dry_run": True}
    )
    assert convert.status_code == 422
    assert (await owner.client.delete(f"{properties}/{prop['id']}")).status_code == 200
    assert (await owner.client.post(properties, json=spec)).status_code == 201
    assert (await owner.client.post(f"{properties}/{prop['id']}/restore")).status_code == 422
