"""A legal hold: what is asked to go for good is refused, what the jobs empty stays, and all
of it goes on once the hold ends."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.db import SessionLocal
from syna.memory import service as memory
from syna.memory.models import MemoryItem
from syna.storage import service as storage
from syna.storage.models import Attachment
from syna.whiteboards import service as whiteboards
from syna.whiteboards.models import Whiteboard
from syna.workspaces import trash
from syna.workspaces.models import Project

from .conftest import Api, World
from .database_support import create_database
from .search_support import note
from .test_comments import open_thread
from .test_emoji import png
from .test_gifs import gif
from .test_pages import create as create_page
from .test_sharing import upload
from .test_whiteboards import create as create_board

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
