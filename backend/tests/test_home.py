"""Home uses each source's current project, clearance, audience and role."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import event, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audiences import service as audiences
from syna.connections.models import Connection, ConnectionState
from syna.db import engine
from syna.pages.models import Page

from .conftest import Actor, World
from .connection_fakes import Scenario, install
from .database_support import add_property, create_database, create_row
from .messaging import create_channel, join, mention, open_direct, post
from .test_connections_api import create
from .test_favourites import page
from .test_memory_api import extracted, imported, queue_reviews
from .test_notifications import comment_mention, open_thread, text
from .test_private_pages import change


async def home(actor: Actor, workspace: str | None = None) -> dict:
    response = await actor.client.get(
        "/me/home", params={"workspace_id": workspace} if workspace else {}
    )
    assert response.status_code == 200, response.text
    return response.json()


async def test_cross_workspace_and_filtered_recent_pages(world: World) -> None:
    parent = await page(world.owner, world.general, "Parent", level_rank=0)
    await page(world.owner, world.general, "Nested", parent_id=parent["id"])
    await page(world.owner, world.secret, "Private project")
    await page(world.owner, world.general, "Above clearance", level_rank=20)
    await page(world.owner, world.other_general, "Elsewhere", level_rank=0)

    async def recent(actor, workspace=None):
        return [item["title"] for item in (await home(actor, workspace))["recent"]]

    assert await recent(world.editor) == ["Elsewhere", "Nested", "Parent"]
    assert await recent(world.editor, world.other) == ["Elsewhere"]
    assert await recent(world.viewer, world.other) == []
    assert await recent(world.viewer) == ["Nested", "Parent"]


async def test_assigned_rows_only_match_active_person_properties_under_current_access(
    world: World,
) -> None:
    db = await create_database(world.owner, world.general)
    person = await add_property(world.owner, db, "Reviewer", "person")
    due = await add_property(world.owner, db, "Deadline", "date")
    stage = await add_property(world.owner, db, "Progress", "status")
    complete = next(o["id"] for o in stage["config"]["options"] if o["group"] == "complete")
    mine = {person["id"]: [str(world.editor.id)], due["id"]: "2026-11-21"}
    await create_row(world.owner, db, "Read this", values=mine)
    await create_row(world.owner, db, "Already done", values={**mine, stage["id"]: complete})
    await create_row(world.owner, db, "Restricted", values=mine, level_rank=20)
    await create_row(
        world.owner, db, "Someone else's", values={person["id"]: [str(world.owner.id)]}
    )
    elsewhere = await create_database(world.owner, world.other_general)
    reviewer = await add_property(world.owner, elsewhere, "Lead", "person")
    await create_row(
        world.owner, elsewhere, "View only", values={reviewer["id"]: [str(world.editor.id)]}
    )
    rows = (await home(world.editor))["assigned"]
    assert [r["title"] for r in rows] == ["View only", "Read this"]
    assert rows[0]["complete_status"] is None
    assert (rows[1]["due"], rows[1]["complete_status"]) == ("2026-11-21", complete)
    deleted = await world.owner.client.delete(f"/databases/{db['id']}/properties/{person['id']}")
    assert deleted.status_code == 200
    assert (await home(world.editor, world.acme))["assigned"] == []


async def test_assigned_rows_leave_home_when_their_audience_closes(
    world: World, db: AsyncSession
) -> None:
    table = await create_database(world.owner, world.general)
    person = await add_property(world.owner, table, "Owner", "person")
    due = await add_property(world.owner, table, "Due", "date")
    mine = {person["id"]: [str(world.editor.id)], due["id"]: "2026-11-21"}
    row = await create_row(world.owner, table, "Withdrawn", values=mine)
    await create_row(world.owner, table, "Still open", values=mine)

    async def assigned() -> list[str]:
        return [r["title"] for r in (await home(world.editor))["assigned"]]

    assert await assigned() == ["Still open", "Withdrawn"]
    closed = await audiences.create_audience(db, uuid.UUID(world.acme), [world.owner.id])

    async def close(target: dict | None, reopen: dict | None = None) -> None:
        if reopen is not None:
            reopen_id = uuid.UUID(reopen["id"])
            await db.execute(update(Page).where(Page.id == reopen_id).values(audience_id=None))
        if target is not None:
            target_id = uuid.UUID(target["id"])
            await db.execute(update(Page).where(Page.id == target_id).values(audience_id=closed.id))
        await db.commit()

    # The row's own audience closes, then only its database's.
    await close(row)
    assert await assigned() == ["Still open"]
    await close(table, reopen=row)
    assert await assigned() == []
    await close(None, reopen=table)
    assert await assigned() == ["Still open", "Withdrawn"]


async def test_reviews_and_mentions_follow_current_source_visibility(
    world: World, db: AsyncSession
) -> None:
    await queue_reviews(world, world.general)
    source = await imported(db, world.general, "Readable", level_rank=0)
    fact = await extracted(db, "Check the budget", source)
    high = await imported(db, world.general, "Restricted", level_rank=20)
    await extracted(db, "Restricted budget", high)
    channel = await create_channel(world.owner, world.general, "updates", level_rank=0)
    await join(world.editor, channel)
    await post(world.owner, channel, f"{mention(world.editor)} please confirm")
    data = await home(world.editor)
    assert [r["id"] for r in data["reviews"]] == [str(fact.id)]
    assert [m["place"] for m in data["mentions"]] == ["#updates"]
    assert (await home(world.viewer))["reviews"] == []
    assert (await home(world.editor, world.other))["mentions"] == []
    await world.editor.client.post("/notifications/read", json={})
    assert (await home(world.editor))["mentions"] == []


async def test_mentions_and_replies_carry_the_project_they_happened_in(world: World) -> None:
    channel = await create_channel(world.owner, world.general, "updates", level_rank=0)
    await join(world.editor, channel)
    await post(world.owner, channel, f"{mention(world.editor)} please confirm")
    plan = await page(world.owner, world.secret, "Plan", level_rank=0)
    await open_thread(world.owner, plan["id"], [comment_mention(world.admin), *text(" see")])
    direct = await open_direct(world.owner, world.acme, world.editor)
    await post(world.owner, direct, "A word")
    editor = await home(world.editor)
    assert [m["project_id"] for m in editor["mentions"]] == [world.general]
    assert [r["project_id"] for r in editor["replies"]] == [None]
    admin = await home(world.admin)
    assert [(m["kind"], m["project_id"]) for m in admin["mentions"]] == [
        ("comment_mention", world.secret)
    ]


async def test_changes_leave_out_own_old_and_unreadable_edits(
    world: World, db: AsyncSession
) -> None:
    await page(world.owner, world.general, "Theirs", level_rank=0)
    await page(world.editor, world.general, "Mine", level_rank=0)
    await page(world.owner, world.general, "Above clearance", level_rank=20)
    old = await page(world.owner, world.general, "Last week", level_rank=0)
    await db.execute(
        update(Page)
        .where(Page.id == uuid.UUID(old["id"]))
        .values(updated_at=datetime.now(UTC) - timedelta(days=5))
    )
    await db.commit()
    assert [p["title"] for p in (await home(world.editor))["changes"]] == ["Theirs"]
    assert [p["title"] for p in (await home(world.viewer))["changes"]] == ["Mine", "Theirs"]


async def test_private_pages_reach_only_their_audience_in_recent_and_changes(
    world: World,
) -> None:
    await page(world.editor, world.general, "Shared", level_rank=0)
    private = await page(world.editor, world.general, "Author only", level_rank=0)
    # Making a page private requires full clearance.
    cleared = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}", json={"clearance_rank": 30}
    )
    assert cleared.status_code == 200
    await change(world.editor, private, "author")

    async def lists(actor: Actor) -> tuple[list[str], list[str]]:
        data = await home(actor)
        return [p["title"] for p in data["recent"]], [p["title"] for p in data["changes"]]

    assert await lists(world.editor) == (["Author only", "Shared"], [])
    assert await lists(world.owner) == (["Shared"], ["Shared"])


async def test_replies_hold_unread_direct_messages_apart_from_mentions(world: World) -> None:
    direct = await open_direct(world.owner, world.acme, world.editor)
    await post(world.owner, direct, "Can you check the quote?")
    channel = await create_channel(world.owner, world.general, "updates", level_rank=0)
    await join(world.editor, channel)
    await post(world.owner, channel, f"{mention(world.editor)} please confirm")
    data = await home(world.editor)
    assert [(r["kind"], r["excerpt"]) for r in data["replies"]] == [
        ("direct_message", "Can you check the quote?")
    ]
    assert [m["place"] for m in data["mentions"]] == ["#updates"]
    assert (await home(world.owner))["replies"] == []
    assert (await home(world.editor, world.other))["replies"] == []


async def test_replies_keep_the_newest_of_each_conversation(world: World) -> None:
    quiet = await open_direct(world.admin, world.acme, world.editor)
    await post(world.admin, quiet, "Lunch tomorrow?")
    busy = await open_direct(world.owner, world.acme, world.editor)
    for n in range(12):
        await post(world.owner, busy, f"Update {n}")
    replies = (await home(world.editor))["replies"]
    assert [r["excerpt"] for r in replies] == ["Update 11", "Lunch tomorrow?"]
    assert [r["source"]["id"] for r in replies] == [busy["id"], quiet["id"]]


async def test_home_asks_only_about_the_places_with_something_unread(world: World) -> None:
    async def unread() -> tuple[int, int]:
        counts = await world.editor.client.get("/notifications/counts")
        return len((await home(world.editor))["replies"]), counts.json()["total"]

    direct = await open_direct(world.owner, world.acme, world.editor)
    sent: list[str] = []

    def watch(_conn, _cursor, statement: str, *_) -> None:
        # The conditions of what can be read, asked for the notifications of one kind of place.
        if "notifications.source_id IN" in statement:
            sent.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", watch)
    try:
        assert await unread() == (0, 0)
        assert sent == []
        await post(world.owner, direct, "Hello")
        sent.clear()
        assert await unread() == (1, 1)
        assert len(sent) == 2
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", watch)


async def test_sources_needing_attention_follow_who_sees_them(
    world: World, db: AsyncSession, monkeypatch
) -> None:
    install(monkeypatch, Scenario())
    hidden = await create(world.owner, world.acme, project_id=world.general, level_rank=20)
    failing = await create(world.owner, world.acme, project_id=world.general, level_rank=0)
    await create(world.owner, world.acme, project_id=world.general, level_rank=0)
    await db.execute(
        update(Connection)
        .where(Connection.id == uuid.UUID(hidden["id"]))
        .values(state=ConnectionState.ERROR)
    )
    await db.execute(
        update(Connection)
        .where(Connection.id == uuid.UUID(failing["id"]))
        .values(state=ConnectionState.ACTIVE, consecutive_failures=2)
    )
    await db.commit()
    assert {s["id"] for s in (await home(world.owner))["sources"]} == {
        hidden["id"],
        failing["id"],
    }
    sources = (await home(world.editor))["sources"]
    assert [(s["id"], s["state"]) for s in sources] == [(failing["id"], "active")]
    assert (await home(world.viewer))["sources"] == []
    assert (await home(world.editor, world.other))["sources"] == []
