"""Databases kept for some people of their project.

As in ``test_page_grants``, what is kept carries words of its own (``zq…zq``): a walk of the
readable routes, of the reads by POST and of the tools looks for them as an editor of the
project with every clearance, whom the database is not kept for.
"""

import json
import re
import uuid
from datetime import UTC, datetime

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, realtime
from syna.audiences.models import Audience
from syna.config import get_settings
from syna.databases import row_access
from syna.memory.models import MemoryItem
from syna.pages import mirror
from syna.pages.models import Page
from syna.storage.models import Attachment

from .conftest import Actor, Api, Streams, World
from .database_support import add_property, create_database, create_row, update_row
from .mcp_support import call, connect
from .route_walk import api_routes
from .test_database_forms import intake  # noqa: F401
from .test_database_forms import publish as publish_form
from .test_database_view_block import view_block
from .test_pages_realtime import Collaborator, Server, server  # noqa: F401
from .test_sharing import (
    attachment_url,
    image,
    link_to,
    page,
    paragraph,
    person,
    publish,
    store,
    t,
)


@pytest.fixture(autouse=True)
def _storage(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path / "blobs")


@pytest.fixture
async def rival(api: Api, world: World) -> Actor:
    """An editor of the project who reads every level."""
    return await api.join(world.owner, world.acme, "rival@example.com", clearance_rank=30)


async def attach(actor: Actor, project_id: str, page_id: str | None, name: str) -> str:
    """A file uploaded to a page, or to the project for one, not one of the project's own."""
    sent = await actor.client.post(
        f"/projects/{project_id}/attachments",
        files={"file": (name, b"\x89PNG data", "image/png")},
        data={"page_id": page_id} if page_id else {},
    )
    assert sent.is_success, sent.text
    return sent.json()["id"]


async def keep(actor: Actor, database: dict, people: list | None, expect: int = 200) -> dict:
    response = await actor.client.patch(
        f"/databases/{database['id']}",
        json={"restricted_to": None if people is None else [str(one.id) for one in people]},
    )
    assert response.status_code == expect, response.text
    return response.json()


async def settle(db: AsyncSession, *pages: dict) -> None:
    """The job that writes the references and the copy in memory of what was stored."""
    for one in pages:
        await mirror.sync_page(db, uuid.UUID(one["id"]))
    await db.commit()


async def titles(actor: Actor, database: dict) -> set[str] | None:
    response = await actor.client.post(f"/databases/{database['id']}/query", json={})
    if response.status_code == 404:
        return None
    assert response.is_success, response.text
    return {row["title"] for row in response.json()["rows"]}


async def test_only_the_people_chosen_and_the_admins_read_it(world: World, rival: Actor) -> None:
    deals = await create_database(world.owner, world.general, "Deals", level_rank=0)
    await create_row(world.owner, deals, "One")
    assert await titles(rival, deals) == {"One"}
    kept = await keep(world.owner, deals, [world.editor])
    assert kept["restricted_to"] == [str(world.editor.id)]
    assert await titles(world.editor, deals) == {"One"}
    assert await titles(world.admin, deals) == {"One"}
    assert await titles(rival, deals) is None
    assert await titles(world.viewer, deals) is None
    # Being chosen gives nothing more than the project does.
    await keep(world.owner, deals, [world.editor, world.viewer])
    assert await titles(world.viewer, deals) == {"One"}
    await keep(world.owner, deals, [])
    assert await titles(world.editor, deals) is None
    await keep(world.owner, deals, None)
    assert await titles(rival, deals) == {"One"}


async def test_who_may_keep_it_and_for_whom(api: Api, world: World, rival: Actor) -> None:
    deals = await create_database(world.editor, world.general, "Deals", level_rank=10)
    await keep(world.editor, deals, [world.editor], expect=403)
    # Not somebody who could not read it anyway, nor somebody of another workspace.
    await keep(world.owner, deals, [world.viewer], expect=422)
    await keep(world.owner, deals, [world.outsider], expect=422)
    client, _ = await api.token(world.owner, access="write")
    refused = await client.patch(f"/databases/{deals['id']}", json={"restricted_to": []})
    assert refused.status_code == 403, refused.text
    row = await create_row(world.owner, deals, "One")
    board = await world.owner.client.post(
        f"/projects/{world.general}/whiteboards",
        json={"title": "Board", "parent_page_id": row["id"]},
    )
    assert board.is_success, board.text
    await keep(world.owner, deals, [world.editor], expect=409)
    assert await titles(rival, deals) == {"One"}


async def test_rows_however_made_are_never_open(world: World, rival: Actor, api: Api) -> None:
    deals = await create_database(world.owner, world.general, "Deals", level_rank=0)
    await keep(world.owner, deals, [world.editor])
    url = f"/databases/{deals['id']}"
    first = await create_row(world.editor, deals, "Single")
    sent = await world.editor.client.post(
        f"{url}/import", json={"csv": "Name\nImported\nTwice\n", "dry_run": False}
    )
    assert sent.is_success, sent.text
    copied = await world.editor.client.post(f"/database-rows/{first['id']}/duplicate", json={})
    assert copied.is_success, copied.text
    inside = await page(world.editor, world.general, "Notes", parent_id=first["id"], level_rank=0)
    _, made = await api.token(world.editor, access="write")
    async with connect(made["token"]) as agent:
        result = await call(
            agent, "create_rows", database_id=deals["id"], rows=[{"title": "By an agent"}]
        )
        assert "By an agent" in result.dump()
    assert {"Single", "Imported", "Twice", "By an agent"} <= (await titles(world.editor, deals))
    # The database as a whole is not copied while it is kept for some people.
    whole = await world.editor.client.post(f"/pages/{deals['id']}/duplicate", json={})
    assert whole.status_code == 409, whole.text
    for word in ("Single", "Imported", "Twice", "By an agent", "Notes", "Deals"):
        found = await rival.client.get("/pages/lookup", params={"q": word})
        listed = await rival.client.get(f"/projects/{world.general}/pages")
        assert word not in found.text + listed.text
    assert (await rival.client.get(f"/pages/{inside['id']}")).status_code == 404


async def test_a_row_rule_and_the_people_of_the_database_both_hold(
    world: World, rival: Actor
) -> None:
    deals = await create_database(world.owner, world.general, "Deals", level_rank=0)
    who = await add_property(world.owner, deals, "Who", "person")
    both = {who["id"]: [str(world.editor.id), str(rival.id)]}
    row = await create_row(world.owner, deals, "Both", values=both)
    await create_row(world.owner, deals, "Rival", values={who["id"]: [str(rival.id)]})
    rule = await world.owner.client.patch(
        f"/databases/{deals['id']}", json={"restricted_by": [who["id"]]}
    )
    assert rule.is_success, rule.text
    await keep(world.owner, deals, [world.editor])
    assert await titles(world.editor, deals) == {"Both"}
    assert await titles(rival, deals) is None
    assert (await rival.client.get(f"/pages/{row['id']}")).status_code == 404
    # A value never opens a row to somebody the database is not kept for.
    await create_row(world.editor, deals, "New", values=both)
    await update_row(world.owner, row, {who["id"]: [str(rival.id)]})
    assert (await rival.client.get(f"/pages/{row['id']}")).status_code == 404
    assert await titles(world.editor, deals) == {"New"}
    # Without the rule the people of the database read every row; without them, the rule stays.
    await world.owner.client.patch(f"/databases/{deals['id']}", json={"restricted_by": None})
    assert await titles(world.editor, deals) == {"Both", "New", "Rival"}
    assert await titles(rival, deals) is None
    await world.owner.client.patch(f"/databases/{deals['id']}", json={"restricted_by": [who["id"]]})
    await keep(world.owner, deals, None)
    assert await titles(rival, deals) == {"Both", "New", "Rival"}
    assert await titles(world.editor, deals) == {"New"}


async def test_files_follow_who_it_is_kept_for(
    world: World, rival: Actor, db: AsyncSession
) -> None:
    deals = await create_database(world.owner, world.general, "Deals", level_rank=0)
    rows = [await create_row(world.owner, deals, name) for name in ("One", "Two")]
    notes = await page(world.owner, world.general, "Notes", parent_id=rows[0]["id"], level_rank=0)
    elsewhere = await page(world.owner, world.general, "Elsewhere", level_rank=0)
    single, several, outside = [
        await attach(world.owner, world.general, rows[0]["id"], f"{name}.png")
        for name in ("single", "several", "outside")
    ]
    deep = await attach(world.owner, world.general, notes["id"], "deep.png")
    await store(rows[0]["id"], *(image(attachment_url(f)) for f in (single, several, outside)))
    await store(rows[1]["id"], image(attachment_url(several)))
    await store(notes["id"], image(attachment_url(deep)))
    await store(elsewhere["id"], image(attachment_url(outside)))
    await settle(db, elsewhere)

    async def reads(actor: Actor) -> set[str]:
        files = {"single": single, "several": several, "deep": deep, "outside": outside}
        return {
            name
            for name, file_id in files.items()
            if (await actor.client.get(f"/attachments/{file_id}")).is_success
        }

    everything = {"single", "several", "deep", "outside"}
    assert await reads(rival) == everything
    await keep(world.owner, deals, [world.editor])
    assert await reads(world.editor) == everything
    # Another page of the project shows this one too.
    assert await reads(rival) == {"outside"}
    await keep(world.owner, deals, None)
    assert await reads(rival) == everything
    left = await db.scalars(select(Audience.id).where(Audience.row_id.is_not(None)))
    assert not left.all()


async def test_a_file_sent_without_its_page_follows_the_row_it_is_added_to(
    world: World, rival: Actor, db: AsyncSession
) -> None:
    deals = await create_database(world.owner, world.general, "Deals", level_rank=0)
    held = await add_property(world.owner, deals, "Files", "files")
    row = await create_row(world.owner, deals, "One")
    await keep(world.owner, deals, [world.editor])
    notes = await page(world.editor, world.general, "Notes", parent_id=row["id"], level_rank=0)
    cell, body, deep, made, given = [
        await attach(world.editor, world.general, None, f"{name}.png")
        for name in ("cell", "body", "deep", "made", "given")
    ]
    # The dialog of the templates sends its files to the page of the database.
    sent = await attach(world.editor, world.general, deals["id"], "sent.png")
    assert (await rival.client.get(f"/attachments/{sent}")).status_code == 404
    saved = await world.editor.client.post(
        f"/databases/{deals['id']}/templates",
        json={"name": "Deal", "values": {held["id"]: [given]}},
    )
    assert saved.is_success, saved.text
    await update_row(world.editor, row, {held["id"]: [cell]})
    await store(row["id"], image(attachment_url(body)))
    await store(notes["id"], image(attachment_url(deep)))
    await create_row(world.editor, deals, "Two", values={held["id"]: [made]})
    for file_id in (cell, body, deep, made, given):
        assert (await world.editor.client.get(f"/attachments/{file_id}")).is_success
        assert (await rival.client.get(f"/attachments/{file_id}")).status_code == 404


async def test_a_text_property_becomes_a_select_while_it_is_kept(world: World) -> None:
    deals = await create_database(world.owner, world.general, "Deals", level_rank=0)
    stage = await add_property(world.owner, deals, "Stage", "text")
    who = await add_property(world.owner, deals, "Who", "person")
    for name in ("Won", "Lost"):
        await create_row(world.owner, deals, name, values={stage["id"]: name})
    await keep(world.owner, deals, [world.editor])
    url = f"/databases/{deals['id']}/properties/{stage['id']}/convert"
    converted = await world.owner.client.post(url, json={"type": "select", "dry_run": False})
    assert converted.is_success, converted.text
    options = converted.json()["property"]["config"]["options"]
    assert {option["name"] for option in options} == {"Won", "Lost"}
    # What a row says that fewer people read is still not made an option for all of them.
    note = await add_property(world.owner, deals, "Note", "text")
    limited = await world.owner.client.patch(
        f"/databases/{deals['id']}", json={"restricted_by": [who["id"]]}
    )
    assert limited.is_success, limited.text
    await create_row(world.owner, deals, "Third", values={note["id"]: "Quiet"})
    url = f"/databases/{deals['id']}/properties/{note['id']}/convert"
    refused = await world.owner.client.post(url, json={"type": "select", "dry_run": False})
    assert refused.status_code == 409, refused.text


async def test_who_joins_leaves_or_becomes_an_admin(world: World, rival: Actor) -> None:
    deals = await create_database(world.owner, world.general, "Deals", level_rank=0)
    await create_row(world.owner, deals, "One")
    await keep(world.owner, deals, [world.editor])
    member = f"/workspaces/{world.acme}/members/{rival.id}"
    assert (await world.owner.client.patch(member, json={"role": "admin"})).is_success
    assert await titles(rival, deals) == {"One"}
    assert (await world.owner.client.patch(member, json={"role": "editor"})).is_success
    assert await titles(rival, deals) is None
    await keep(world.owner, deals, [world.editor, rival])
    assert await titles(rival, deals) == {"One"}
    limited = await world.owner.client.patch(member, json={"all_projects": False, "projects": []})
    assert limited.is_success, limited.text
    assert await titles(rival, deals) is None


async def test_the_pages_in_a_row_close_with_it(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    deals = await create_database(world.owner, world.general, "Deals", level_rank=0)
    who = await add_property(world.owner, deals, "Who", "person")
    mine = {who["id"]: [str(world.editor.id)]}
    row = await create_row(world.owner, deals, "One", values=mine)
    inside = await page(world.owner, world.general, "Notes", parent_id=row["id"], level_rank=0)
    url = f"/databases/{deals['id']}"
    by = await world.owner.client.patch(url, json={"restricted_by": [who["id"]]})
    assert by.is_success, by.text
    closed: set[str] = set()
    emit = events.emit

    async def listen(session: AsyncSession, action: str, **fields):
        if action == "page.change_privacy":
            closed.update(map(str, fields["payload"]["page_ids"]))
        return await emit(session, action, **fields)

    monkeypatch.setattr(events, "emit", listen)
    await update_row(world.owner, row, {who["id"]: []})
    # Its open editors and what was derived from it follow, as those of the row.
    assert closed == {row["id"], inside["id"]}


async def test_many_rows_change_readers_as_one(
    world: World, rival: Actor, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    deals = await create_database(world.owner, world.general, "Deals", level_rank=0)
    who = await add_property(world.owner, deals, "Who", "person")
    rows = [
        await create_row(world.owner, deals, name, values={who["id"]: [str(world.editor.id)]})
        for name in ("One", "Two", "Three")
    ]
    await settle(db, *rows)
    said: list[dict] = []
    emit = events.emit

    async def listen(session: AsyncSession, action: str, **fields):
        if action in ("page.change_privacy", "memory_item.change_audience"):
            said.append(fields)
        return await emit(session, action, **fields)

    monkeypatch.setattr(events, "emit", listen)
    looked: list[int] = []
    align = row_access._align_files

    async def look(session: AsyncSession, audience_of: dict, *args) -> None:
        looked.append(len(audience_of))
        await align(session, audience_of, *args)

    monkeypatch.setattr(row_access, "_align_files", look)

    async def told(change) -> tuple[int, int]:
        said.clear()
        looked.clear()
        response = await change
        assert isinstance(response, dict) or response.is_success
        return len(said), sum(looked)

    async def mirrors() -> set[uuid.UUID | None]:
        ids = [row["id"] for row in rows]
        found = select(MemoryItem.audience_id).where(MemoryItem.external_id.in_(ids))
        return set(await db.scalars(found))

    url = f"/databases/{deals['id']}"
    # The rows, then the database with them.
    assert (await told(keep(world.owner, deals, [world.editor, rival])))[0] <= 2
    assert None not in await mirrors()
    await db.commit()
    assert await told(keep(world.owner, deals, [world.editor])) == (1, 0)
    by = {"restricted_by": [who["id"]]}
    assert (await told(world.owner.client.patch(url, json=by)))[0] == 1
    # Who reads the rows changes, the files in them do not: they are not looked for again.
    member = f"/workspaces/{world.acme}/members/{world.editor.id}"
    guest = {"role": "viewer"}
    assert (await told(world.owner.client.patch(member, json=guest)))[1] == 0
    assert (await told(world.owner.client.delete(member)))[1] == 0
    await told(world.owner.client.patch(url, json={"restricted_by": None}))
    await told(keep(world.owner, deals, None))
    assert await mirrors() == {None}
    assert await titles(rival, deals) == {"One", "Two", "Three"}


async def test_a_fact_from_a_row_is_kept_and_opened_with_it(
    world: World, rival: Actor, db: AsyncSession
) -> None:
    deals = await create_database(world.owner, world.general, "Deals", level_rank=0)
    row = await create_row(world.owner, deals, "One")
    await settle(db, row)
    mirror_id = await db.scalar(select(MemoryItem.id).where(MemoryItem.external_id == row["id"]))
    made = await world.owner.client.post(
        "/memory/items",
        json={
            "kind": "fact",
            "project_id": world.general,
            "title": "They pay late",
            "body": "They pay late",
            "level_rank": 0,
            "evidence_ids": [str(mirror_id)],
        },
    )
    assert made.is_success, made.text
    fact = f"/memory/items/{made.json()['id']}"
    await keep(world.owner, deals, [world.editor])
    assert (await world.editor.client.get(fact)).is_success
    assert (await rival.client.get(fact)).status_code == 404
    await keep(world.owner, deals, None)
    assert (await rival.client.get(fact)).is_success


async def test_what_was_withdrawn_from_everyone_stays_closed(
    world: World, rival: Actor, db: AsyncSession
) -> None:
    deals = await create_database(world.owner, world.general, "Deals", level_rank=0)
    row = await create_row(world.owner, deals, "One")
    await create_row(world.owner, deals, "Two")

    async def withdraw(page_id: str) -> None:
        audience = Audience(workspace_id=uuid.UUID(world.acme), closed_at=datetime.now(UTC))
        db.add(audience)
        await db.flush()
        await db.execute(
            update(Page).where(Page.id == uuid.UUID(page_id)).values(audience_id=audience.id)
        )
        await db.commit()

    await withdraw(row["id"])
    await keep(world.owner, deals, [world.editor])
    assert await titles(world.editor, deals) == {"Two"}
    await keep(world.owner, deals, None)
    assert await titles(rival, deals) == {"Two"}
    await keep(world.owner, deals, [world.editor])
    await withdraw(deals["id"])
    member = f"/workspaces/{world.acme}/members/{rival.id}"
    assert (await world.owner.client.patch(member, json={"role": "admin"})).is_success
    for actor in (rival, world.editor, world.owner):
        assert await titles(actor, deals) is None


async def test_people_outside_come_off_first_and_cannot_be_added(api: Api, world: World) -> None:
    helper = await api.join(world.owner, world.acme, "helper@example.com")
    await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{helper.id}",
        json={"all_projects": False, "projects": []},
    )
    deals = await create_database(world.owner, world.general, "Deals", level_rank=0)
    grant = f"/pages/{deals['id']}/grants/{helper.id}"
    assert (await world.owner.client.put(grant, json={"access": "read"})).is_success
    refused = await world.owner.client.patch(
        f"/databases/{deals['id']}", json={"restricted_to": [str(world.editor.id)]}
    )
    assert refused.status_code == 409
    assert refused.json()["code"] == "page_grant.still_shared"
    assert (await world.owner.client.delete(grant)).is_success
    await keep(world.owner, deals, [world.editor])
    assert (await world.owner.client.put(grant, json={"access": "read"})).status_code == 409
    access = (await world.owner.client.get(f"/pages/{deals['id']}/access")).json()
    assert {one["user_id"]: one["reason"] for one in access["people"]} == {
        str(world.owner.id): "workspace_admin",
        str(world.admin.id): "workspace_admin",
        str(world.editor.id): "chosen",
    }
    assert access["limited_to"] == [str(world.editor.id)]
    assert access["can_limit"]
    assert not access["can_share_with_members"]
    asked = await world.editor.client.get(f"/pages/{deals['id']}/access")
    assert not asked.json()["can_limit"]
    # Nor published, nor moved where its readers would not hold.
    assert (
        await world.owner.client.post(
            f"/pages/{deals['id']}/move", json={"project_id": world.secret, "parent_id": None}
        )
    ).status_code == 409


async def test_its_forms_and_the_pages_on_the_web_stop_showing_it(
    world: World,
    anonymous: AsyncClient,
    intake: dict,  # noqa: F811
) -> None:
    form = await publish_form(world.editor, intake["manager"])
    assert (await anonymous.get(form)).is_success
    assert (await world.viewer.client.get(intake["internal"])).is_success
    hub = await page(world.owner, world.general, "Hub", level_rank=0)
    deals = await create_database(
        world.owner, world.general, "Deals", parent_id=hub["id"], level_rank=0
    )
    await create_row(world.owner, deals, "One")
    token = (await publish(world.owner, hub["id"], include_subpages=True))["link"]["token"]
    shown = await anonymous.get(f"/public/shares/{token}/pages/{deals['id']}")
    assert shown.is_success
    assert "One" in shown.text
    for database in (deals, intake["database"]):
        await keep(world.owner, database, [world.editor])
    closed = await anonymous.get(f"/public/shares/{token}/pages/{deals['id']}")
    assert closed.status_code in (404, 410), closed.text
    assert "Deals" not in (await anonymous.get(f"/public/shares/{token}")).text
    assert (await anonymous.get(form)).status_code in (404, 410)
    assert not (await world.viewer.client.get(intake["internal"])).is_success


# --- Nothing else -----------------------------------------------------------


WORD = re.compile(r"zq[a-z]+zq")


@pytest.fixture
async def scene(world: World, rival: Actor, db: AsyncSession) -> dict[str, list[str]]:
    """A database kept from the rival after they had opened, followed and been named in it."""
    owner, general = world.owner, world.general
    cases = await create_database(owner, general, "zqcaseszq", level_rank=0)
    who = await add_property(owner, cases, "zqpropzq", "person")
    row = await create_row(owner, cases, "zqrowzq", values={who["id"]: [str(rival.id)]})
    other = await create_row(owner, cases, "zqotherzq")
    notes = await page(owner, general, "zqnoteszq", parent_id=row["id"], level_rank=0)
    tasks = await create_database(owner, general, "Tasks", level_rank=0)
    link = await add_property(owner, tasks, "Case", "relation", database_id=cases["id"])
    await add_property(
        owner,
        tasks,
        "Count",
        "rollup",
        relation_property_id=link["id"],
        target_property_id="title",
        aggregation="count",
    )
    task = await create_row(owner, tasks, "Call them", values={link["id"]: [row["id"]]})
    hub = await page(owner, general, "Hub", level_rank=0)
    picture = await attach(owner, general, row["id"], "zqpicturezq.png")
    await store(
        hub["id"],
        paragraph(t("dossier "), *(link_to(one["id"]) for one in (cases, row, notes))),
        view_block(cases["id"]),
    )
    await store(
        row["id"], paragraph(t("zqtextzq dossier "), person(rival)), image(attachment_url(picture))
    )
    await store(notes["id"], paragraph(t("zqdeepzq dossier "), link_to(other["id"])))
    await settle(db, hub, row, notes, other, cases)
    thread = await owner.client.post(
        "/comment-threads",
        json={
            "target_type": "page",
            "target_id": row["id"],
            "body": [
                {"type": "text", "text": "zqcommentzq "},
                {"type": "userMention", "attrs": {"userId": str(rival.id)}},
            ],
        },
    )
    assert thread.is_success, thread.text
    chat = await rival.client.post(f"/rows/{row['id']}/conversation")
    assert chat.is_success, chat.text
    chat_id = chat.json()["id"]
    said = await owner.client.post(
        f"/conversations/{chat_id}/messages",
        json={"body": "zqchatzq dossier"},
    )
    assert said.is_success, said.text
    for one in (cases, row, notes):
        kept = {"kind": "page", "target_id": one["id"]}
        added = await rival.client.post(f"/workspaces/{world.acme}/favourites", json=kept)
        assert added.is_success, added.text
        assert (await rival.client.get(f"/pages/{one['id']}")).is_success
        assert (await rival.client.post(f"/pages/{one['id']}/visits")).is_success
    view = (await owner.client.get(f"/databases/{cases['id']}")).json()["views"][0]["id"]
    before = await rival.client.get("/search", params={"q": "zqrowzq"})
    assert "zqtextzq" in before.text
    await keep(owner, cases, [world.editor])
    items = await db.scalars(
        select(MemoryItem.id).where(
            MemoryItem.external_id.in_([one["id"] for one in (cases, row, other, notes)])
        )
    )
    pages = [one["id"] for one in (cases, row, other, notes, hub, tasks, task)]
    return {
        "page_id": pages,
        "target_id": pages,
        "id": pages,
        "database_id": [cases["id"], tasks["id"]],
        "row_id": [row["id"], other["id"], task["id"]],
        "project_id": [general],
        "workspace_id": [world.acme],
        "user_id": [str(owner.id), str(rival.id)],
        "view_id": [view],
        "attachment_id": [picture],
        "file_id": [picture],
        "item_id": [str(item) for item in items],
        "thread_id": [thread.json()["thread"]["id"]],
        "conversation_id": [chat_id],
    }


async def test_no_route_shows_it_to_the_rest_of_the_project(
    world: World, rival: Actor, scene: dict[str, list[str]]
) -> None:
    leaks: set[tuple[str, str]] = set()
    seen: set[str] = set()
    params = {
        "q": "zq",
        "target_type": "page",
        "target_id": scene["page_id"][:3],
        "page_id": scene["page_id"][0],
        "project_id": world.general,
        "workspace_id": world.acme,
    }
    for route in api_routes():
        if route.method != "GET" or "oidc" in route.path or route.path.startswith("/google"):
            continue
        choices: list[dict[str, str]] = [{}]
        for name in re.findall(r"\{(\w+)", route.path):
            if name in scene:
                choices = [{**one, name: value} for one in choices for value in scene[name]]
        for values in choices:
            for query in (params, {}):
                url = route.url(values)
                response = await rival.client.get(url, params=query)
                assert response.status_code < 500, (url, response.text)
                leaks |= {(route.path, word) for word in WORD.findall(response.text.lower())}
                # The same request finds the words for somebody it is kept for.
                chosen = await world.editor.client.get(url, params=query)
                if WORD.search(chosen.text.lower()):
                    seen.add(route.path)
    assert not leaks, sorted(leaks)
    assert {
        "/pages/{page_id}",
        "/databases/{database_id}",
        "/database-rows/{row_id}",
        "/projects/{project_id}/pages",
        "/pages/{page_id}/backlinks",
    } <= seen


async def test_no_read_by_post_and_no_tool_shows_it(
    api: Api, world: World, rival: Actor, scene: dict[str, list[str]]
) -> None:
    pages, databases, rows = scene["page_id"], scene["database_id"], scene["row_id"]
    leaks: set[tuple[str, str]] = set()
    asks = [
        *((f"/databases/{d}/query", {}) for d in databases),
        *((f"/databases/{d}/queries", {"queries": [{}]}) for d in databases),
        *(
            (f"/databases/{d}/calculations", {"calculations": {"title": "count"}})
            for d in databases
        ),
        *((f"/databases/{d}/exports", {}) for d in databases),
        *((f"/databases/{d}/rows", {"title": "Mine"}) for d in databases[:1]),
        *((f"/pages/{p}/public-link/preview", {"include_subpages": True}) for p in pages),
        *((f"/pages/{p}/duplicate", {}) for p in pages),
        *((f"/pages/{p}/move", {"parent_id": None, "dry_run": True}) for p in pages[:4]),
        *((f"/pages/{p}/question", {"question": "dossier"}) for p in pages),
        *((f"/rows/{r}/conversation", {}) for r in rows[:2]),
        ("/ask", {"question": "dossier", "workspace_id": world.acme}),
        ("/ask/stream", {"question": "dossier", "workspace_id": world.acme}),
    ]
    for url, body in asks:
        response = await rival.client.post(url, json=body)
        assert response.status_code < 500, (url, response.text)
        leaks |= {(url, word) for word in WORD.findall(response.text.lower())}
        if any(kept in url for kept in (*pages[:4], databases[0])):
            assert not response.is_success, (url, response.text)
    for kept in rows[:2]:
        for method, body in (("PATCH", {"title": "Mine", "base_version": 0}), ("DELETE", None)):
            answer = await rival.client.request(method, f"/database-rows/{kept}", json=body)
            assert answer.status_code in (404, 405), answer.text

    tools = [
        ("list_projects", {}),
        ("search", {"query": "dossier"}),
        ("search", {"query": "zqrowzq"}),
        ("list_pages", {"project_id": world.general}),
        ("list_my_pages", {}),
        ("list_page_visits", {}),
        ("recent_changes", {"since": "2026-01-01T00:00:00Z"}),
        ("list_databases", {}),
        ("list_my_tasks", {}),
        ("list_notifications", {}),
        ("list_conversations", {}),
        ("search_messages", {"query": "dossier"}),
        ("list_favourites", {"workspace_id": world.acme}),
        ("list_files", {"project_id": world.general}),
        ("list_trash", {}),
        *(("get_page", {"id": p}) for p in pages),
        *(("get_backlinks", {"id": p}) for p in pages),
        *(("list_page_revisions", {"id": p}) for p in pages),
        *(("list_comment_threads", {"target_type": "page", "target_id": p}) for p in pages),
        *(("get_database", {"database_id": d}) for d in databases),
        *(("query_database", {"database_id": d}) for d in databases),
        *(("get_row", {"row_id": r}) for r in rows),
        *(("get_memory_item", {"id": i}) for i in scene["item_id"]),
    ]
    found: dict[str, set[str]] = {}
    for actor in (rival, world.editor):
        _, made = await api.token(actor, include_conversations=True)
        async with connect(made["token"]) as agent:
            for tool, arguments in tools:
                text = (await call(agent, tool, **arguments)).dump().lower()
                words = set(WORD.findall(text)) - set(WORD.findall(json.dumps(arguments)))
                if actor is rival:
                    leaks |= {(tool, word) for word in words}
                elif words:
                    found[tool] = words
    assert not leaks, sorted(leaks)
    assert {"list_pages", "get_page", "get_database", "query_database", "get_row"} <= set(found)


async def test_what_happens_in_it_is_not_noticed(
    world: World,
    rival: Actor,
    scene: dict[str, list[str]],
    streams: Streams,
    db: AsyncSession,
    server: Server,  # noqa: F811
) -> None:
    cases, row = scene["database_id"][0], scene["row_id"][0]
    stream = await streams.connect(rival)
    await create_row(world.owner, {"id": cases}, "zqnewzq")
    renamed = await world.owner.client.patch(f"/pages/{cases}", json={"title": "zqrenamedzq"})
    assert renamed.is_success, renamed.text
    await store(row, paragraph(t("zqagainzq "), person(rival)))
    await world.owner.client.post(
        "/comment-threads",
        json={
            "target_type": "page",
            "target_id": row,
            "body": [{"type": "userMention", "attrs": {"userId": str(rival.id)}}],
        },
    )
    await realtime.publish(db, "test.end", {}, realtime.to_users([rival.id]))
    await db.commit()
    for frame in await stream.until("test.end"):
        assert not WORD.search(json.dumps(frame).lower()), frame
    inbox = await rival.client.get("/notifications")
    assert inbox.is_success, inbox.text
    assert not WORD.search(inbox.text.lower()), inbox.text
    for page_id in scene["page_id"][:4]:
        assert await (await Collaborator.join(server, rival, page_id)).closed() == 4403


async def test_an_open_editor_and_everything_kept_carry_the_readers(
    world: World,
    rival: Actor,
    db: AsyncSession,
    server: Server,  # noqa: F811
) -> None:
    deals = await create_database(world.owner, world.general, "Deals", level_rank=0)
    row = await create_row(world.owner, deals, "One")
    editing = await Collaborator.join(server, rival, row["id"])
    await keep(world.owner, deals, [world.editor])
    assert await editing.closed() == 4403
    ids = [uuid.UUID(deals["id"]), uuid.UUID(row["id"])]
    carried = set(await db.scalars(select(Page.audience_id).where(Page.id.in_(ids))))
    mirrors = set(
        await db.scalars(
            select(MemoryItem.audience_id).where(MemoryItem.external_id.in_(map(str, ids)))
        )
    )
    assert len(carried) == 1
    assert None not in carried
    assert mirrors <= carried
    assert not (
        await db.scalars(select(Attachment.id).where(Attachment.audience_id.is_not(None)))
    ).all()
