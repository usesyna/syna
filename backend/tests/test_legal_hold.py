"""A legal hold: what is asked to go for good is refused, what the jobs empty stays, and all
of it goes on once the hold ends."""

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, literal, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from syna.db import SessionLocal
from syna.memory import service as memory
from syna.memory.models import MemoryItem
from syna.pages import dependencies, document
from syna.pages import service as pages
from syna.pages.markdown import markdown_to_page_content
from syna.pages.models import ContentDependency
from syna.retention import copies
from syna.retention import tasks as retention
from syna.retention.models import HeldCopy
from syna.storage import service as storage
from syna.storage import tasks as storage_tasks
from syna.storage.models import Attachment
from syna.whiteboards import service as whiteboards
from syna.whiteboards.models import Whiteboard
from syna.workspaces import trash
from syna.workspaces.models import Project, Workspace

from .conftest import Api, World
from .database_support import add_property, create_database, create_row, get_row
from .messaging import create_channel, post
from .search_support import note
from .test_comments import open_thread
from .test_emoji import png
from .test_gifs import gif
from .test_pages import create as create_page
from .test_sharing import upload
from .test_whiteboards import create as create_board
from .test_whiteboards import label, put_scene

LONG_AGO = datetime.now(UTC) - timedelta(days=400)


async def hold(world: World, on: bool) -> None:
    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"legal_hold": on}
    )
    assert response.status_code == 200, response.text


async def test_the_jobs_leave_a_held_workspace_alone(
    world: World, api: Api, db: AsyncSession
) -> None:
    owner = world.owner.client
    board = await create_board(world.owner, world.general, "Board")
    item_id = str((await note(db, world.owner, world.general, "Note", "text")).id)
    file_id = await upload(world.owner, world.general)
    project = await api.create_project(world.owner, world.acme, "Old")
    assert (await owner.delete(f"/whiteboards/{board['id']}")).is_success
    assert (await owner.delete(f"/memory/items/{item_id}")).is_success
    gone = await owner.post(f"/trash/project/{project['id']}", json={"name": "Old"})
    assert gone.is_success, gone.text
    for model, id in (
        (Whiteboard, board["id"]),
        (MemoryItem, item_id),
        (Attachment, file_id),
        (Project, project["id"]),
    ):
        await db.execute(update(model).where(model.id == uuid.UUID(id)).values(trashed_at=LONG_AGO))
    await db.commit()
    await hold(world, True)

    async def emptied() -> list[int]:
        counts = [
            await whiteboards.purge_expired_trash(db),
            await memory.purge_expired(db),
            (await storage.purge_trashed(db)).deleted,
            int(await trash.purge(db, "project", uuid.UUID(project["id"]))),
        ]
        await db.commit()
        return counts

    assert await emptied() == [0, 0, 0, 0]
    assert await trash.sweep(db) == 0
    # It is still in the trash, however old, and comes back.
    listed = (await owner.get("/trash")).json()
    assert [entry["id"] for entry in listed] == [project["id"]]
    assert (await owner.post(f"/trash/project/{project['id']}/restore")).is_success
    await db.execute(
        update(Project).where(Project.id == uuid.UUID(project["id"])).values(trashed_at=LONG_AGO)
    )
    await db.commit()
    await hold(world, False)
    assert await emptied() == [1, 1, 1, 1]


async def test_a_hold_waits_for_a_batch_and_no_batch_starts_after_it(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    file_id = uuid.UUID(await upload(world.owner, world.general))
    await db.execute(update(Attachment).where(Attachment.id == file_id).values(trashed_at=LONG_AGO))
    await db.commit()
    turned_on = []
    asked = storage.hold.not_held

    def before_the_blob(*args):
        # The admin asks for the hold right after the batch looked for one.
        if not turned_on:
            turned_on.append(asyncio.create_task(hold(world, True)))
        return asked(*args)

    monkeypatch.setattr(storage.hold, "not_held", before_the_blob)
    store = storage.get_storage()
    deleted = []

    class Slow:
        async def delete(self, key: str) -> None:
            await asyncio.sleep(0.5)
            deleted.append(turned_on[0].done())
            await store.delete(key)

    monkeypatch.setattr(storage, "get_storage", Slow)
    async with SessionLocal() as session:
        purged = (await storage.purge_trashed(session)).deleted
        await session.commit()
    await turned_on[0]
    # Either the hold came first and nothing went, or it waited for the batch to end.
    assert (purged, deleted) in ((0, []), (1, [False]))


async def test_files_go_a_few_at_a_time_of_one_workspace(
    world: World, api: Api, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A hold waits for no more than a few files of its own workspace."""
    globex = (await api.create_workspace(world.owner, "Globex"))["id"]
    other = (await api.create_project(world.owner, globex, "Other"))["id"]
    for project in (world.general, world.general, world.general, other, world.general):
        await upload(world.owner, project)
    ids = await db.scalars(select(Attachment.id).order_by(Attachment.created_at, Attachment.id))
    for place, file_id in enumerate(ids):
        await db.execute(
            update(Attachment)
            .where(Attachment.id == file_id)
            .values(trashed_at=LONG_AGO + timedelta(minutes=place))
        )
    await db.commit()
    monkeypatch.setattr(storage_tasks, "PURGE_BATCH", 2)
    held = []
    wait = storage.hold.wait_for_changes

    async def noted(session: AsyncSession, workspace_ids) -> None:
        held.append(sorted(map(str, workspace_ids)))
        await wait(session, workspace_ids)

    monkeypatch.setattr(storage.hold, "wait_for_changes", noted)
    await storage_tasks.purge.func()
    assert held == [[world.acme], [world.acme], [globex], [world.acme]]
    assert await db.scalar(select(func.count()).select_from(Attachment)) == 0


async def test_deleting_for_good_is_refused(world: World, api: Api) -> None:
    owner = world.owner.client
    board = await create_board(world.owner, world.general, "Board")
    page = await create_page(world.owner, world.general, "Page")
    assert (await owner.delete(f"/whiteboards/{board['id']}")).is_success
    thread = await open_thread(world.owner, page["id"])
    comment_id = thread["thread"]["comments"][0]["id"]
    await hold(world, True)
    acme = (await owner.get(f"/workspaces/{world.acme}")).json()
    for refused in (
        await owner.post(f"/whiteboards/{board['id']}/purge"),
        await owner.delete(f"/comments/{comment_id}"),
        await owner.post(
            f"/trash/workspace/{world.acme}",
            json={"name": acme["name"], "confirm_last_company_workspace": True},
        ),
    ):
        assert (refused.status_code, refused.json()["code"]) == (409, "workspace.keeps_everything")

    # Whoever holds a token of an admin cannot end it.
    client, _ = await api.token(world.owner, workspace_id=world.acme)
    ended = await client.patch(f"/workspaces/{world.acme}/settings", json={"legal_hold": False})
    assert ended.status_code == 403
    member = await world.editor.client.patch(
        f"/workspaces/{world.acme}/settings", json={"legal_hold": False}
    )
    assert member.status_code == 403
    await hold(world, False)
    assert (await owner.delete(f"/comments/{comment_id}")).is_success


async def test_what_a_source_takes_with_it_is_hidden_and_kept_until_the_hold_ends(
    world: World, db: AsyncSession
) -> None:
    """Content written from a page that closes leaves the places it was written in, as ever.
    On hold a copy that nobody reads stays, until the hold ends."""
    owner = world.owner
    source = await create_page(owner, world.general, "Source")
    doc = document.load(None)
    document.append_content(doc, markdown_to_page_content("Derived words\n\nOwn words"))
    plain, snapshot = document.derive(doc)
    page = await create_page(owner, world.general, "Page")
    page_id = uuid.UUID(page["id"])
    await pages.store_content(
        db, page_id, state=doc.get_update(), text=plain, snapshot=snapshot, editor_id=None
    )
    board = await create_board(owner, world.general, "Board")
    await put_scene(owner, board, [label("theirs", "Derived drawing"), label("own", "Own drawing")])
    room = await create_channel(owner, world.general, "room")
    message = await post(owner, room, "Derived answer")
    item_id = (await note(db, owner, world.general, "Note", "Derived note")).id
    written = {
        "page_blocks": (page_id, [snapshot["content"][0]["content"][0]["attrs"]["id"]]),
        "whiteboard": (uuid.UUID(board["id"]), ["theirs"]),
        "message": (uuid.UUID(message["id"]), None),
        "memory_item": (item_id, None),
    }
    for kind, (target, elements) in written.items():
        db.add(
            ContentDependency(
                workspace_id=uuid.UUID(world.acme),
                target_kind=kind,
                target_id=target,
                source_ids=[uuid.UUID(source["id"])],
                element_ids=elements,
            )
        )
    await db.commit()
    await hold(world, True)
    assert (await owner.client.delete(f"/pages/{source['id']}")).is_success

    async def shown() -> str:
        found = [
            await owner.client.get(path)
            for path in (
                f"/pages/{page_id}/content",
                f"/whiteboards/{board['id']}/scene",
                f"/conversations/{room['id']}/messages",
                f"/memory/items/{item_id}",
            )
        ]
        assert [answer.status_code for answer in found] == [200, 200, 200, 404]
        return " ".join(answer.text for answer in found)

    assert "Derived" not in await shown()
    assert "Own words" in await shown()
    kept = list(await db.scalars(select(HeldCopy)))
    assert {copy.workspace_id for copy in kept} == {uuid.UUID(world.acme)}
    texts = {(copy.table_name, copy.row_id): json.dumps(copy.content) for copy in kept}
    for key, words in (
        (("pages", page_id), "Derived words"),
        (("whiteboards", uuid.UUID(board["id"])), "Derived drawing"),
        (("messages", uuid.UUID(message["id"])), "Derived answer"),
        (("memory_items", item_id), "Derived note"),
    ):
        assert words in texts[key]
    # The whole document is there, not only its text.
    [state] = [c.content["state"] for c in kept if c.table_name == "pages"]
    assert state == "\\x" + doc.get_update().hex()

    await retention.nightly.func()
    assert await db.scalar(select(func.count()).select_from(HeldCopy)) == len(kept)
    await hold(world, False)
    await retention.nightly.func()
    assert await db.scalar(select(func.count()).select_from(HeldCopy)) == 0


async def test_values_titles_and_comments_a_source_takes_with_it_are_kept_too(
    world: World, db: AsyncSession
) -> None:
    owner = world.owner
    source = await create_page(owner, world.general, "Source")
    tasks = await create_database(owner, world.general, "Tasks")
    notes = await add_property(owner, tasks, "Notes", "text")
    row = await create_row(owner, tasks, "Derived title", values={notes["id"]: "Derived value"})
    page = await create_page(owner, world.general, "Page")
    thread = (await open_thread(owner, page["id"], [{"type": "text", "text": "Derived comment"}]))[
        "thread"
    ]
    comment_id, row_id = uuid.UUID(thread["comments"][0]["id"]), uuid.UUID(row["id"])
    for kind, target, marks in (
        (
            dependencies.VALUES,
            row_id,
            [
                dependencies.value_mark(dependencies.TITLE, "Derived title"),
                dependencies.value_mark(notes["id"], "Derived value"),
            ],
        ),
        (dependencies.COMMENT, comment_id, None),
    ):
        db.add(
            ContentDependency(
                workspace_id=uuid.UUID(world.acme),
                target_kind=kind,
                target_id=target,
                source_ids=[uuid.UUID(source["id"])],
                element_ids=marks,
            )
        )
    await db.commit()
    await hold(world, True)
    assert (await owner.client.delete(f"/pages/{source['id']}")).is_success
    left = await get_row(owner, row)
    assert (left["title"], left["values"].get(notes["id"])) == ("", None)
    texts = {
        (copy.table_name, copy.row_id): json.dumps(copy.content)
        for copy in await db.scalars(select(HeldCopy))
    }
    assert "Derived title" in texts["pages", row_id]
    assert "Derived value" in texts["database_rows", row_id]
    assert "Derived comment" in texts["comments", comment_id]
    assert ("comment_threads", uuid.UUID(thread["id"])) in texts


async def test_the_copies_stay_when_a_hold_comes_back_while_they_are_deleted(
    world: World, db: AsyncSession
) -> None:
    acme = uuid.UUID(world.acme)
    db.add(HeldCopy(workspace_id=acme, table_name="pages", row_id=acme, content={}))
    await db.commit()
    on = update(Workspace).where(Workspace.id == acme)
    async with SessionLocal() as holding, SessionLocal() as nightly:
        await holding.execute(
            on.values(settings=Workspace.settings.op("||")(literal({"legal_hold": True}, JSONB)))
        )
        forgetting = asyncio.create_task(copies.forget(nightly))
        await asyncio.sleep(0.5)
        assert not forgetting.done()
        await holding.commit()
        await asyncio.wait_for(forgetting, 10)
        await nightly.commit()
    assert await db.scalar(select(func.count()).select_from(HeldCopy)) == 1


async def test_nothing_is_copied_without_a_hold(world: World, db: AsyncSession) -> None:
    source = await create_page(world.owner, world.general, "Source")
    item = await note(db, world.owner, world.general, "Note", "Derived note")
    db.add(
        ContentDependency(
            workspace_id=uuid.UUID(world.acme),
            target_kind="memory_item",
            target_id=item.id,
            source_ids=[uuid.UUID(source["id"])],
        )
    )
    await db.commit()
    assert (await world.owner.client.delete(f"/pages/{source['id']}")).is_success
    assert (await world.owner.client.get(f"/memory/items/{item.id}")).status_code == 404
    assert await db.scalar(select(func.count()).select_from(HeldCopy)) == 0


async def test_what_people_keep_to_use_again_stays_too(world: World) -> None:
    owner, acme = world.owner.client, f"/workspaces/{world.acme}"

    async def made(path: str, **sent) -> str:
        response = await owner.post(path, **sent)
        assert response.status_code == 201, response.text
        made = response.json()
        return made if isinstance(made, str) else made["id"]

    page = await create_page(world.owner, world.general, "Page")
    database = await create_database(world.owner, world.general, "Cases")
    text = {"name": "Welcome", "body": "Hello"}
    kept = [
        f"{acme}/snippets/{await made(f'{acme}/snippets', json=text)}",
        f"{acme}/snippets/" + await made(f"{acme}/snippets", json=text | {"scope": "workspace"}),
        "/database-templates/"
        + await made(f"/databases/{database['id']}/templates", json={"name": "Case"}),
        "/page-templates/" + await made(f"/pages/{page['id']}/templates", json={"name": "Plan"}),
    ]
    for path, image in (("emoji", png()), ("gifs", gif())):
        sent = await made(f"{acme}/{path}", data={"name": "logo"}, files={"image": ("x", image)})
        kept.append(f"{acme}/{path}/{sent}")
    await hold(world, True)
    for path in kept:
        refused = await owner.delete(path)
        assert refused.status_code == 409, path
        assert refused.json()["code"] == "workspace.keeps_everything"
    await hold(world, False)
    for path in kept:
        assert (await owner.delete(path)).status_code == 204, path
