"""The lists of pages of Confluence, brought in as databases inside the page they were in."""

import uuid

import pytest
from sqlalchemy import func, select

from syna.databases.models import Database, DatabaseRow
from syna.pages.models import Page, PageKind

from .atlassian_api import act, analyzed, at_work, choose, id_of, outcomes, read
from .atlassian_support import FakeConfluence
from .conftest import Actor
from .search_support import run_jobs


@pytest.fixture(autouse=True)
def _at_work(monkeypatch, tmp_path):
    with at_work(monkeypatch, tmp_path):
        yield


def macro(name: str, inside: str = "", **params: str) -> str:
    said = "".join(
        f'<ac:parameter ac:name="{key}">{value}</ac:parameter>' for key, value in params.items()
    )
    return f'<ac:structured-macro ac:name="{name}">{said}{inside}</ac:structured-macro>'


def facts(**values: str) -> str:
    rows = "".join(f"<tr><th>{key}</th><td>{value}</td></tr>" for key, value in values.items())
    return macro(
        "details", f"<ac:rich-text-body><table><tbody>{rows}</tbody></table></ac:rich-text-body>"
    )


def report(cql: str, **params: str) -> str:
    return macro("detailssummary", cql=cql.replace('"', "&quot;"), **params)


def decisions() -> tuple[FakeConfluence, dict[str, str]]:
    """Decisions in two spaces, one of them for some, and a page that lists them."""
    wiki = FakeConfluence()
    for name in ("anna", "bruno", "vera"):
        here = {"anna": "owner", "bruno": "editor", "vera": "viewer"}[name]
        wiki.user(name, email=f"{here}@example.com")
    wiki.group("staff", "anna", "bruno", "vera")
    dev = wiki.space("DEV", view=["group:staff"], edit=["user:anna", "user:bruno"])
    ops = wiki.space("OPS", view=["group:staff"])
    shut = wiki.space("SHUT", view=["user:bruno"])
    ids = {"dev": dev}
    for title, space, words in (
        ("Use Postgres", dev, {"Status": "Agreed", "Who": "Anna"}),
        ("Move the servers", ops, {"Status": "Open", "Cost": "1000"}),
        ("Sell the house", shut, {"Status": "Hush"}),
        ("Pay rises", dev, {"Status": "Secret"}),
    ):
        ids[title] = wiki.page(space, title, facts(**words), by="anna")
        wiki.label(ids[title], "decision")
    wiki.restrict(ids["Pay rises"], "view", "user:bruno")
    ids["bare"] = wiki.page(dev, "Nothing said", "<p>words</p>", by="anna")
    wiki.label(ids["bare"], "decision")
    ids["list"] = wiki.page(dev, "Decisions", report('label = "decision"'), by="anna")
    return wiki, ids


async def bring_in(actor: Actor, workspace_id: str, data: bytes) -> dict:
    """At a level everybody in Acme may read: the source alone says who does not."""
    found = await analyzed(actor, workspace_id, data)
    places = {
        one["id"]: {"name": one["name"], "level_rank": 0} for one in found["analysis"]["places"]
    }
    await choose(actor, found, parity=False, places=places)
    await act(actor, found, "confirm")
    await run_jobs()
    found = await read(actor, found)
    assert found["state"] == "done", found["error"]
    return found


async def table_of(actor: Actor, page_id: str) -> list[dict[str, str]]:
    """The rows of the database shown in a page, by the names of their columns."""
    content = (await actor.client.get(f"/pages/{page_id}/content")).json()
    [database_id] = set(databases_in(content))
    schema = await actor.client.get(f"/databases/{database_id}")
    assert schema.status_code == 200, schema.text
    names = {one["id"]: one["name"] for one in schema.json()["properties"]}
    response = await actor.client.post(f"/databases/{database_id}/query", json={})
    assert response.status_code == 200, response.text
    found = []
    for row in response.json()["rows"]:
        values = {names[key]: value for key, value in row["values"].items() if value}
        found.append({**values, "Title": row["title"]})
    return found


def databases_in(node) -> list[str]:
    if isinstance(node, list):
        return [id for one in node for id in databases_in(one)]
    if not isinstance(node, dict):
        return []
    own = [node["attrs"]["databaseId"]] if node.get("type") == "databaseView" else []
    return own + [id for one in node.values() for id in databases_in(one)]


async def test_a_report_is_a_database_in_its_page(world, db):
    """With a row for each page every reader of it may read; the others are counted."""
    wiki, ids = decisions()
    found = await bring_in(world.owner, world.acme, wiki.zip())
    page_id = await id_of(db, found, "page", ids["list"])
    for actor in (world.owner, world.editor, world.viewer):
        rows = await table_of(actor, page_id)
        assert [row["Title"] for row in rows] == ["Move the servers", "Use Postgres"]
        assert (rows[1]["Status"], rows[1]["Who"]) == ("Agreed", "Anna")
        assert rows[0]["Cost"] == "1000"
        # Of another project too, it opens from here.
        assert rows[0]["Page"][0]["id"] == await id_of(db, found, "page", ids["Move the servers"])
    said = await outcomes(world.owner, found)
    assert said["page", ids["list"]]["detail"]["lost"]["report.pages_left_out"] == 2
    [database] = await db.scalars(select(Page).where(Page.kind == PageKind.DATABASE))
    assert str(database.parent_id) == page_id
    assert (await world.admin.client.get(f"/databases/{database.id}")).status_code == 404


async def test_a_list_kept_for_some_has_what_they_all_read(world, db):
    wiki, ids = decisions()
    wiki.restrict(ids["list"], "view", "user:bruno")
    found = await bring_in(world.owner, world.acme, wiki.zip())
    page_id = await id_of(db, found, "page", ids["list"])
    titles = [row["Title"] for row in await table_of(world.editor, page_id)]
    assert titles == ["Move the servers", "Pay rises", "Sell the house", "Use Postgres"]
    [id] = await db.scalars(select(Database.id))
    rows = list(await db.scalars(select(DatabaseRow.id)))
    for actor in (world.owner, world.admin, world.viewer):
        assert (await actor.client.get(f"/databases/{id}")).status_code == 404
        for row_id in rows:
            assert (await actor.client.get(f"/pages/{row_id}")).status_code == 404


async def test_what_a_report_asks_for(world, db):
    """Which pages, which columns and in what order; and a note where that is not known."""
    wiki, ids = decisions()
    asked = {
        "here": report(
            'label in ("decision") and space = currentSpace()',
            headings="Who,Status",
            firstcolumn="Decision",
        ),
        "under": report('label = "decision" and ancestor = currentContent()'),
        "sorted": report('label = "decision"', sortBy="Status", reverseSort="true"),
        "labels": macro(
            "contentbylabel", cql="label = &quot;decision&quot; and space = currentSpace()"
        ),
        "elsewhere": report('label = "decision" and space = "NOWHERE"'),
        "unknown": report('label = "decision" and creator = "anna"'),
    }
    pages = {name: wiki.page(ids["dev"], name, body, by="anna") for name, body in asked.items()}
    below = wiki.page(ids["dev"], "Below", facts(Status="New"), by="anna", parent=pages["under"])
    wiki.label(below, "decision")
    found = await bring_in(world.owner, world.acme, wiki.zip())

    async def table(name: str) -> list[dict[str, str]]:
        return await table_of(world.viewer, await id_of(db, found, "page", pages[name]))

    here = await table("here")
    assert [row["Title"] for row in here] == ["Below", "Use Postgres"]
    assert here[1].keys() == {"Title", "Decision", "Page", "Who", "Status"}
    assert [row["Title"] for row in await table("under")] == ["Below"]
    assert [row["Status"] for row in await table("sorted")] == ["Open", "New", "Agreed"]
    listed = [row["Title"] for row in await table("labels")]
    assert listed == ["Below", "Nothing said", "Use Postgres"]
    said = await outcomes(world.owner, found, kind="macro")
    for name in ("elsewhere", "unknown"):
        assert said["macro", f"{pages[name]}:0"]["state"] == "missing"


async def test_an_earlier_version_shows_the_list_that_is_still_there(world, db):
    wiki, ids = decisions()
    wiki.edit(ids["list"], report('label = "decision"') + "<p>and more</p>", by="anna")
    other = wiki.page(ids["dev"], "Other", report('label = "decision"', headings="Who"), by="anna")
    wiki.edit(other, "<p>no list</p>", by="anna")
    found = await bring_in(world.owner, world.acme, wiki.zip())
    assert await db.scalar(select(func.count()).select_from(Database)) == 1
    [id] = await db.scalars(select(Database.id))
    for page, shown in ((ids["list"], [str(id)] * 2), (other, [])):
        page_id = await id_of(db, found, "page", page)
        shows = []
        listed = await world.viewer.client.get(f"/pages/{page_id}/revisions")
        for one in listed.json():
            response = await world.viewer.client.get(f"/pages/{page_id}/revisions/{one['id']}")
            shows += databases_in(response.json())
        assert shows == shown


async def test_a_report_goes_away_with_its_import(world, db):
    """And stays, with the page it is in, when somebody wrote in it."""
    wiki, ids = decisions()
    first = await bring_in(world.owner, world.acme, wiki.zip())
    await act(world.owner, first, "remove")
    await run_jobs()
    assert (await read(world.owner, first))["kept"] == {}
    assert await db.scalar(select(func.count()).select_from(Page)) == 0
    assert await db.scalar(select(func.count()).select_from(DatabaseRow)) == 0
    second = await bring_in(world.owner, world.acme, wiki.zip())
    [database_id] = await db.scalars(select(Database.id))
    schema = (await world.editor.client.get(f"/databases/{database_id}")).json()
    [status] = [one["id"] for one in schema["properties"] if one["name"] == "Status"]
    row = await db.scalar(select(DatabaseRow).order_by(DatabaseRow.position).limit(1))
    changed = await world.editor.client.patch(
        f"/database-rows/{row.id}", json={"values": {status: "Done"}, "base_version": row.version}
    )
    assert changed.is_success, changed.text
    await act(world.owner, second, "remove")
    await run_jobs()
    left = {
        page.id: page.title for page in await db.scalars(select(Page).order_by(Page.created_at))
    }
    assert left.keys() == {
        uuid.UUID(await id_of(db, second, "page", ids["list"])),
        database_id,
        row.id,
    }
