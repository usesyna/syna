"""Rows read only by the people they are assigned to."""

from sqlalchemy import select

from syna.db import SessionLocal
from syna.pages.models import Page

from .conftest import Api, World
from .mcp_support import call, connect, ok
from .test_database_groups_by_value import database_with
from .test_whiteboards_nesting import board, page


async def _setup(world: World, *, restricted: bool = True) -> tuple[str, str]:
    url, props = await database_with(world, ("Owner", "person"), ("Files", "files"))
    if restricted:
        done = await world.owner.client.patch(url, json={"restricted_by": [props["Owner"]]})
        assert done.is_success, done.text
        assert done.json()["restricted_by"] == [props["Owner"]]
    return url, props["Owner"]


async def _row(world: World, url: str, title: str, values: dict | None = None) -> str:
    made = await world.owner.client.post(
        f"{url}/rows", json={"title": title, "values": values or {}}
    )
    assert made.is_success, made.text
    return made.json()["id"]


async def _titles(actor, url: str) -> set[str]:
    result = await actor.client.post(f"{url}/query", json={})
    assert result.is_success, result.text
    return {row["title"] for row in result.json()["rows"]}


async def _assign(world: World, row_id: str, prop: str, *people) -> None:
    now = (await world.owner.client.get(f"/database-rows/{row_id}")).json()
    done = await world.owner.client.patch(
        f"/database-rows/{row_id}",
        json={"base_version": now["version"], "values": {prop: [str(p.id) for p in people]}},
    )
    assert done.is_success, done.text


async def test_a_row_is_read_by_who_it_is_assigned_to(world: World) -> None:
    url, owner = await _setup(world)
    mine = await _row(world, url, "Mine", {owner: [str(world.viewer.id)]})
    await _row(world, url, "Other")
    assert await _titles(world.owner, url) == {"Mine", "Other"}
    assert await _titles(world.viewer, url) == {"Mine"}
    assert await _titles(world.editor, url) == set()
    assert (await world.editor.client.get(f"/pages/{mine}")).status_code == 404
    assert (await world.editor.client.get(f"/database-rows/{mine}")).status_code == 404
    # Reassigned: the readers change with the value.
    await _assign(world, mine, owner, world.editor)
    assert await _titles(world.viewer, url) == set()
    assert await _titles(world.editor, url) == {"Mine"}
    assert (await world.viewer.client.get(f"/pages/{mine}")).status_code == 404


async def test_who_creates_a_row_keeps_reading_it(world: World) -> None:
    url, _ = await _setup(world)
    made = await world.editor.client.post(f"{url}/rows", json={"title": "By the editor"})
    assert made.is_success, made.text
    assert await _titles(world.editor, url) == {"By the editor"}
    assert await _titles(world.viewer, url) == set()


async def test_rows_that_exist_are_limited_and_opened_again(world: World) -> None:
    url, owner = await _setup(world, restricted=False)
    row = await _row(world, url, "Plan", {owner: [str(world.viewer.id)]})
    below = await page(world.owner, world.general, "Notes", parent_id=row)
    assert await _titles(world.editor, url) == {"Plan"}
    assert (await world.owner.client.patch(url, json={"restricted_by": [owner]})).is_success
    assert await _titles(world.editor, url) == set()
    assert await _titles(world.viewer, url) == {"Plan"}
    assert (await world.editor.client.get(f"/pages/{below['id']}")).status_code == 404
    assert (await world.viewer.client.get(f"/pages/{below['id']}")).status_code == 200
    assert (await world.owner.client.patch(url, json={"restricted_by": None})).is_success
    assert await _titles(world.editor, url) == {"Plan"}
    assert (await world.editor.client.get(f"/pages/{below['id']}")).status_code == 200
    async with SessionLocal() as session:
        assert not list(await session.scalars(select(Page.id).where(Page.audience_id.is_not(None))))


async def test_only_admins_limit_the_rows_by_a_person_property(world: World) -> None:
    url, owner = await _setup(world, restricted=False)
    files = next(
        prop["id"]
        for prop in (await world.owner.client.get(url)).json()["properties"]
        if prop["name"] == "Files"
    )
    refused = await world.editor.client.patch(url, json={"restricted_by": [owner]})
    assert refused.status_code == 403
    for wrong in ([], [files], ["missing"]):
        answer = await world.owner.client.patch(url, json={"restricted_by": wrong})
        assert answer.status_code == 422, wrong
    row = await _row(world, url, "Holder")
    await board(world.owner, world.general, "Sketch", parent_page_id=row)
    shared = await world.owner.client.patch(url, json={"restricted_by": [owner]})
    assert shared.json()["code"] == "database.rows_hold_shared"


async def test_the_deciding_property_cannot_go(world: World) -> None:
    url, owner = await _setup(world)
    gone = await world.owner.client.delete(f"{url}/properties/{owner}")
    assert gone.json()["code"] == "database.property_decides_access"


async def test_files_uploaded_to_a_row_follow_its_readers(world: World) -> None:
    url, owner = await _setup(world)
    row = await _row(world, url, "Contract", {owner: [str(world.viewer.id)]})
    sent = await world.owner.client.post(
        f"/projects/{world.general}/attachments",
        files={"file": ("contract.txt", b"secret terms", "text/plain")},
        data={"page_id": row},
    )
    assert sent.is_success, sent.text
    content = f"/attachments/{sent.json()['id']}/content"
    assert (await world.viewer.client.get(content)).status_code == 200
    assert (await world.editor.client.get(content)).status_code == 404
    listed = await world.editor.client.get(f"/projects/{world.general}/attachments")
    assert sent.json()["id"] not in {item["id"] for item in listed.json()}
    await _assign(world, row, owner, world.editor)
    assert (await world.viewer.client.get(content)).status_code == 404
    assert (await world.editor.client.get(content)).status_code == 200


async def test_agents_and_search_follow_the_same_readers(api: Api, world: World) -> None:
    url, owner = await _setup(world)
    row = await _row(world, url, "Zanzibar deal", {owner: [str(world.viewer.id)]})
    for actor, reads in ((world.viewer, True), (world.editor, False), (world.owner, True)):
        token = (await api.token(actor))[1]["token"]
        async with connect(token) as client:
            found = await ok(client, "query_database", database_id=url.rsplit("/", 1)[1])
            assert bool(found.data["rows"]) is reads
            if reads:
                assert "Zanzibar deal" in (await ok(client, "get_page", id=row)).text
            else:
                assert (await call(client, "get_page", id=row)).error["code"] == "page.not_found"
            hits = await ok(client, "search", query="Zanzibar")
            found = "Zanzibar deal" in hits.text
            assert found is reads, (actor.email, hits.text)


async def test_an_admin_reads_every_row_only_while_an_admin(world: World) -> None:
    url, _ = await _setup(world)
    await _row(world, url, "Plan")

    async def make(role: str) -> set[str]:
        changed = await world.owner.client.patch(
            f"/workspaces/{world.acme}/members/{world.editor.id}", json={"role": role}
        )
        assert changed.is_success, changed.text
        return await _titles(world.editor, url)

    assert await make("admin") == {"Plan"}
    assert await make("editor") == set()


async def test_an_admin_of_the_project_reads_every_row(world: World) -> None:
    url, _ = await _setup(world)
    await _row(world, url, "Plan")
    members = f"/projects/{world.general}/members"
    added = await world.owner.client.post(
        members, json={"user_id": str(world.editor.id), "role": "admin"}
    )
    assert added.is_success, added.text
    assert await _titles(world.editor, url) == {"Plan"}
    lowered = await world.owner.client.patch(
        f"{members}/{world.editor.id}", json={"role": "viewer"}
    )
    assert lowered.is_success, lowered.text
    assert await _titles(world.editor, url) == set()
