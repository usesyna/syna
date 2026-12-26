"""Merging duplicate rows into one."""

from .conftest import Actor, Api, World
from .database_support import add_property, create_database, create_row, get_row, update_row
from .mcp_support import connect, ok


async def _merge(actor: Actor, database: dict, keep: dict, *others: dict):
    return await actor.client.post(
        f"/databases/{database['id']}/rows/merge",
        json={"keep_id": keep["id"], "row_ids": [row["id"] for row in others]},
    )


def _linked(row: dict, prop: dict) -> list[str]:
    return [item["id"] for item in row["values"].get(prop["id"]) or []]


async def test_the_row_kept_gathers_values_and_links(world: World) -> None:
    editor = world.editor
    companies = await create_database(editor, world.general, "Companies")
    city = await add_property(editor, companies, "City", "text")
    phone = await add_property(editor, companies, "Phone", "phone")
    owners = await add_property(editor, companies, "Owners", "person")
    tasks = await create_database(editor, world.general, "Tasks")
    company = await add_property(editor, tasks, "Company", "relation", database_id=companies["id"])
    main = await add_property(
        editor, tasks, "Main", "relation", database_id=companies["id"], single=True
    )

    keep = await create_row(
        editor, companies, "ACME", values={city["id"]: "Turin", owners["id"]: [str(editor.id)]}
    )
    double = await create_row(
        editor,
        companies,
        "Acme srl",
        values={
            city["id"]: "Milan",
            phone["id"]: "+39 011 123",
            owners["id"]: [str(editor.id), str(world.viewer.id)],
        },
    )
    task = await create_row(
        editor,
        tasks,
        "Call",
        values={company["id"]: [double["id"]], main["id"]: [double["id"]]},
    )

    merged = await _merge(editor, companies, keep, double)
    assert merged.status_code == 200, merged.text
    assert merged.json()["row_ids"] == [double["id"]]

    row = await get_row(editor, keep)
    values = row["values"]
    assert (values[city["id"]], values[phone["id"]]) == ("Turin", "+39 011 123")
    assert [item["id"] if isinstance(item, dict) else item for item in values[owners["id"]]] == [
        str(editor.id),
        str(world.viewer.id),
    ]
    linked = await get_row(editor, task)
    assert _linked(linked, company) == [keep["id"]]
    assert _linked(linked, main) == [keep["id"]]


async def test_a_two_way_relation_that_takes_one_row_moves(world: World) -> None:
    editor = world.editor
    companies = await create_database(editor, world.general, "Companies")
    tasks = await create_database(editor, world.general, "Tasks")
    listed = await add_property(
        editor, companies, "Tasks", "relation", database_id=tasks["id"], two_way=True
    )
    fresh = (await editor.client.get(f"/databases/{tasks['id']}")).json()
    [back] = [prop for prop in fresh["properties"] if prop["type"] == "relation"]
    single = await editor.client.patch(
        f"/databases/{tasks['id']}/properties/{back['id']}",
        json={"config": {**back["config"], "single": True}},
    )
    assert single.status_code == 200, single.text

    first, second = [await create_row(editor, tasks, name) for name in ("One", "Two")]
    keep = await create_row(editor, companies, "ACME", values={listed["id"]: [first["id"]]})
    double = await create_row(editor, companies, "Acme", values={listed["id"]: [second["id"]]})
    merged = await _merge(editor, companies, keep, double)
    assert merged.status_code == 200, merged.text
    assert set(_linked(await get_row(editor, keep), listed)) == {first["id"], second["id"]}
    assert _linked(await get_row(editor, second), back) == [keep["id"]]


async def test_a_merge_never_shows_a_confidential_row_to_more_people(world: World) -> None:
    owner = world.owner
    companies = await create_database(owner, world.general, "Companies")
    city = await add_property(owner, companies, "City", "text")
    keep = await create_row(owner, companies, "ACME")
    secret = await create_row(owner, companies, "Acme", level_rank=30, values={city["id"]: "Turin"})
    refused = await _merge(owner, companies, keep, secret)
    assert refused.status_code == 409
    assert refused.json()["code"] == "database_row.merge_confidential"
    assert (await get_row(owner, keep))["values"].get(city["id"]) is None
    # The other way round is fine: fewer people read the result.
    assert (await _merge(owner, companies, secret, keep)).status_code == 200


async def test_who_only_reads_does_not_merge_and_the_same_row_is_no_duplicate(world: World) -> None:
    companies = await create_database(world.editor, world.general, "Companies")
    keep = await create_row(world.editor, companies, "ACME")
    double = await create_row(world.editor, companies, "Acme")
    assert (await _merge(world.viewer, companies, keep, double)).status_code in (403, 404)
    assert (await _merge(world.editor, companies, keep, keep)).status_code == 422


async def test_the_text_of_a_duplicate_is_added_and_a_template_text_is_not(
    api: Api, world: World
) -> None:
    editor = world.editor
    companies = await create_database(editor, world.general, "Companies")
    keep, same, other = [
        await create_row(editor, companies, name) for name in ("ACME", "Acme", "Acme srl")
    ]
    async with connect((await api.token(editor))[1]["token"]) as client:
        for row, text in ((keep, "Same start"), (same, "Same start"), (other, "Met in May")):
            await ok(client, "update_page", id=row["id"], markdown=text, mode="append")
        assert (await _merge(editor, companies, keep, same, other)).status_code == 200
        body = (await ok(client, "get_page", id=keep["id"])).data["body"]
    assert (body.count("Same start"), body.count("Met in May")) == (1, 1)


async def test_agents_merge_rows(api: Api, world: World) -> None:
    editor = world.editor
    companies = await create_database(editor, world.general, "Companies")
    city = await add_property(editor, companies, "City", "text")
    keep = await create_row(editor, companies, "ACME")
    double = await create_row(editor, companies, "Acme")
    await update_row(editor, double, {city["id"]: "Turin"})
    async with connect((await api.token(editor))[1]["token"]) as client:
        merged = await ok(
            client,
            "merge_rows",
            database_id=companies["id"],
            keep_id=keep["id"],
            row_ids=[double["id"]],
        )
        assert [str(item) for item in merged.data["merged_row_ids"]] == [double["id"]]
    assert (await get_row(editor, keep))["values"][city["id"]] == "Turin"


async def test_a_merge_that_changes_no_row_lists_no_versions(api: Api, world: World) -> None:
    editor = world.editor
    companies = await create_database(editor, world.general, "Companies")
    keep = await create_row(editor, companies, "ACME")
    double = await create_row(editor, companies, "Acme")
    async with connect((await api.token(editor))[1]["token"]) as client:
        merged = await ok(
            client,
            "merge_rows",
            database_id=companies["id"],
            keep_id=keep["id"],
            row_ids=[double["id"]],
        )
    assert merged.data["related_rows"] == []
    assert "version" not in merged.text


async def test_a_merge_says_the_versions_it_moved(api: Api, world: World) -> None:
    editor = world.editor
    companies = await create_database(editor, world.general, "Companies")
    city = await add_property(editor, companies, "City", "text")
    tasks = await create_database(editor, world.general, "Tasks")
    company = await add_property(editor, tasks, "Company", "relation", database_id=companies["id"])
    keep = await create_row(editor, companies, "ACME")
    double = await create_row(editor, companies, "Acme", values={city["id"]: "Turin"})
    task = await create_row(editor, tasks, "Call", values={company["id"]: [double["id"]]})
    read = {row["id"]: (await get_row(editor, row))["version"] for row in (keep, task)}
    async with connect((await api.token(editor))[1]["token"]) as client:
        merged = await ok(
            client,
            "merge_rows",
            database_id=companies["id"],
            keep_id=keep["id"],
            row_ids=[double["id"]],
        )
        moved = {row["id"]: row for row in merged.data["related_rows"]}
        assert {key: row["previous_version"] for key, row in moved.items()} == read
        assert "\nRow versions; " in merged.text
        for row_id, row in moved.items():
            assert f"{row_id} (version {row['previous_version']} before" in merged.text
            await ok(client, "update_row", row_id=row_id, base_version=row["version"], title="Acme")
