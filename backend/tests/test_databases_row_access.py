"""Rows read only by the people they are assigned to."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.principal import principal_of_user
from syna.db import SessionLocal
from syna.messaging.access import readers_now
from syna.messaging.models import Conversation
from syna.messaging.search import search_messages
from syna.notifications.models import Notification
from syna.pages.models import Page

from .automation_support import only_defaults, run_due
from .conftest import Api, World
from .database_support import add_property, create_row, get_row, update_row
from .mcp_support import call, connect, ok
from .messaging import create_channel, history, post
from .test_ask_proposals import _apply, _conversation, _propose
from .test_automations_database_rows import rule_for
from .test_database_groups_by_value import database_with
from .test_messaging_rows import chat, reads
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
    for actor, allowed in ((world.viewer, True), (world.editor, False), (world.owner, True)):
        token = (await api.token(actor))[1]["token"]
        async with connect(token) as client:
            found = await ok(client, "query_database", database_id=url.rsplit("/", 1)[1])
            assert bool(found.data["rows"]) is allowed
            if allowed:
                assert "Zanzibar deal" in (await ok(client, "get_page", id=row)).text
            else:
                assert (await call(client, "get_page", id=row)).error["code"] == "page.not_found"
            hits = await ok(client, "search", query="Zanzibar")
            found = "Zanzibar deal" in hits.text
            assert found is allowed, (actor.email, hits.text)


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


async def test_the_conversation_of_a_row_is_read_by_the_readers_of_the_row(world: World) -> None:
    url, owner = await _setup(world)
    row = await _row(world, url, "Deal", {owner: [str(world.viewer.id)]})
    opened = await chat(world.viewer, {"id": row})
    sent = await post(world.viewer, opened, "Confidential margin")
    await chat(world.editor, {"id": row}, expect=404)
    where = f"/conversations/{opened['id']}"
    assert await reads(world.viewer, opened) == 200
    assert await reads(world.owner, opened) == 200
    assert await reads(world.editor, opened) == 404
    assert (await world.editor.client.get(f"{where}/messages")).status_code == 404
    assert (await world.editor.client.post(f"{where}/join")).status_code == 404
    added = await world.owner.client.put(f"{where}/members/{world.editor.id}", json={})
    assert not added.is_success, added.text
    async with SessionLocal() as session:
        conversation = await session.get_one(Conversation, uuid.UUID(opened["id"]))
        assert await readers_now(session, conversation) == {
            uuid.UUID(str(actor.id)) for actor in (world.owner, world.admin, world.viewer)
        }
        for actor, found in ((world.viewer, 1), (world.editor, 0)):
            principal = await principal_of_user(session, uuid.UUID(str(actor.id)))
            page = await search_messages(session, principal, uuid.UUID(world.acme), query="margin")
            assert len(page.items) == found
    # Reassigned: who read the conversation no longer does, and the new person reads all of it.
    await _assign(world, row, owner, world.editor)
    assert await reads(world.viewer, opened) == 404
    assert sent["id"] in {m["id"] for m in (await history(world.editor, opened))["items"]}


async def test_a_conversation_already_started_is_limited_and_opened_with_its_row(
    world: World,
) -> None:
    url, owner = await _setup(world, restricted=False)
    row = await _row(world, url, "Deal", {owner: [str(world.viewer.id)]})
    opened = await chat(world.editor, {"id": row})
    await post(world.editor, opened, "Before")
    assert (await world.owner.client.patch(url, json={"restricted_by": [owner]})).is_success
    assert await reads(world.editor, opened) == 404
    assert await reads(world.viewer, opened) == 200
    assert (await world.owner.client.patch(url, json={"restricted_by": None})).is_success
    assert await reads(world.editor, opened) == 200


async def test_leaving_the_conversation_of_a_row_keeps_the_row(world: World) -> None:
    url, owner = await _setup(world)
    row = await _row(world, url, "Deal", {owner: [str(world.viewer.id)]})
    opened = await chat(world.viewer, {"id": row})
    await post(world.viewer, opened, "Hello")
    left = await world.viewer.client.delete(
        f"/conversations/{opened['id']}/members/{world.viewer.id}"
    )
    assert left.is_success, left.text
    assert await _titles(world.viewer, url) == {"Deal"}


async def test_rules_act_on_the_rows_their_owner_reads_and_tell_nobody_else(world: World) -> None:
    await only_defaults(world.acme)
    url, _ = await _setup(world)
    database = (await world.owner.client.get(url)).json()
    stage = (await add_property(world.owner, database, "Stage", "text"))["id"]
    done = (await add_property(world.owner, database, "Done", "checkbox"))["id"]
    mine = await create_row(world.editor, database, "Mine", values={stage: "open"})
    other = await create_row(world.owner, database, "Other", values={stage: "open"})
    general = await create_channel(world.editor, world.general, "sales")
    tell = [str(world.viewer.id), str(world.owner.id)]
    await rule_for(
        world,
        database,
        "Close",
        {"type": "property_changed", "property": stage, "from_value": "open", "to": "done"},
        {
            "type": "set_properties",
            "values": [{"property": done, "source": "value", "value": True}],
        },
        {"type": "notify", "user_ids": tell, "conversation_id": general["id"]},
        {"type": "duplicate_row"},
    )
    await update_row(world.editor, mine, {stage: "done"})
    await update_row(world.owner, other, {stage: "done"})
    await run_due()
    assert (await get_row(world.owner, mine))["values"][done] is True
    # The owner of the rule does not read this one.
    assert not (await get_row(world.owner, other))["values"].get(done)
    async with SessionLocal() as session:
        told = await session.scalars(
            select(Notification.user_id).where(Notification.source_id == uuid.UUID(mine["id"]))
        )
        assert set(told) == {uuid.UUID(str(world.owner.id))}
    # Not in a channel that others read, nor in a copy.
    said = await history(world.editor, general)
    assert not [message for message in said["items"] if "memory:" in (message["body"] or "")]
    assert await _titles(world.owner, url) == {"Mine", "Other"}


async def test_comments_and_changes_of_a_row_stay_with_its_readers(world: World, api: Api) -> None:
    url, owner = await _setup(world)
    row = await _row(world, url, "Acquisition", {owner: [str(world.viewer.id)]})
    said = await world.viewer.client.post(
        "/comment-threads",
        json={
            "target_type": "page",
            "target_id": row,
            "body": [{"type": "text", "text": "Acquisition price"}],
        },
    )
    assert said.is_success, said.text
    for path in (
        f"/pages/{row}",
        f"/pages/{row}/revisions",
        f"/pages/{row}/backlinks",
        f"/comment-threads?target_type=page&target_id={row}",
        f"/comment-threads/{said.json()['thread']['id']}",
        f"/database-rows/{row}/automation-history",
    ):
        # The same request answers who reads the row, so the 404 is about access.
        assert (await world.viewer.client.get(path)).status_code == 200, path
        hidden = await world.editor.client.get(path)
        assert hidden.status_code == 404, (path, hidden.text)
    for path in ("activity", "trash", "pages", "attachments"):
        listed = await world.editor.client.get(f"/projects/{world.general}/{path}")
        assert listed.status_code == 200, path
        assert row not in listed.text, path
        assert "Acquisition" not in listed.text, path


async def test_a_private_page_below_a_row_stays_private(world: World) -> None:
    url, owner = await _setup(world, restricted=False)
    row = await _row(world, url, "Deal", {owner: [str(world.viewer.id)]})
    made = await world.editor.client.post(
        f"/projects/{world.general}/pages",
        json={"title": "My notes", "parent_id": row, "private": True},
    )
    assert made.is_success, made.text
    notes = f"/pages/{made.json()['id']}"

    async def reads_it() -> list[int]:
        return [
            (await actor.client.get(notes)).status_code
            for actor in (world.editor, world.viewer, world.owner)
        ]

    assert await reads_it() == [200, 404, 404]
    for limited in ([owner], None):
        changed = await world.owner.client.patch(url, json={"restricted_by": limited})
        assert changed.is_success, changed.text
        assert (await reads_it())[1:] == [404, 404]


async def test_a_copy_of_the_database_opens_no_row(world: World) -> None:
    url, owner = await _setup(world)
    row = await _row(world, url, "Deal", {owner: [str(world.viewer.id)]})
    for source in (url.rsplit("/", 1)[1], row):
        await world.owner.client.post(f"/pages/{source}/duplicate", json={})
        await world.viewer.client.post(f"/pages/{source}/duplicate", json={})
    copied = await world.owner.client.post(f"/database-rows/{row}/duplicate", json={})
    assert copied.is_success, copied.text
    for path in ("pages", "attachments"):
        listed = await world.editor.client.get(f"/projects/{world.general}/{path}")
        assert "Deal" not in listed.text
    async with SessionLocal() as session:
        titled = select(Page.audience_id).where(Page.title.startswith("Deal"))
        assert None not in list(await session.scalars(titled))


async def test_many_rows_at_once_take_their_readers(world: World) -> None:
    url, _ = await _setup(world)
    [title] = [
        prop["name"]
        for prop in (await world.owner.client.get(url)).json()["properties"]
        if prop["type"] == "title"
    ]
    sent = await world.editor.client.post(
        f"{url}/import", json={"csv": f"{title}\nOne\nTwo\nThree\n", "dry_run": False}
    )
    assert sent.is_success, sent.text
    assert await _titles(world.editor, url) == {"One", "Two", "Three"}
    assert await _titles(world.viewer, url) == set()


async def test_a_row_made_as_a_page_is_limited_too(world: World) -> None:
    url, _ = await _setup(world)
    made = await world.editor.client.post(
        f"/projects/{world.general}/pages",
        json={"title": "As a page", "kind": "row", "parent_id": url.rsplit("/", 1)[1]},
    )
    if made.is_success:
        assert await _titles(world.viewer, url) == set()
        page_id = made.json()["id"]
        assert (await world.viewer.client.get(f"/pages/{page_id}")).status_code == 404


async def test_who_read_a_row_for_a_value_withdrawn_no_longer_does(
    world: World, db: AsyncSession
) -> None:
    url, owner = await _setup(world)
    source = await page(world.owner, world.general, "Source", level_rank=0)
    row = await _row(world, url, "Contract")
    conversation = await _conversation(db, world.owner, world.acme)
    proposed = await _propose(
        world.owner,
        conversation,
        "update_row",
        {"row_id": row, "values": {owner: [str(world.viewer.id)]}},
        [(Page, uuid.UUID(source["id"]))],
    )
    applied = await _apply(world.owner, conversation, proposed.proposal.id)
    assert applied.status_code == 200, applied.text
    assert await _titles(world.viewer, url) == {"Contract"}
    trashed = await world.owner.client.delete(f"/pages/{source['id']}")
    assert trashed.is_success, trashed.text
    now = (await world.owner.client.get(f"/database-rows/{row}")).json()
    assert not now["values"].get(owner)
    assert await _titles(world.viewer, url) == set()
    assert (await world.viewer.client.get(f"/pages/{row}")).status_code == 404
