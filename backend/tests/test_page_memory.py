"""Pages in the memory: the mirror of every page, the references from pages and backlinks.

Acme's General project has the default level 10. Its people read up to their
clearance: owner (everything), admin (20), editor (10), viewer (0). Secret is a
private project that only the owner and the admin reach.
"""

import uuid
from datetime import UTC, datetime, timedelta

from httpx import AsyncClient
from pycrdt import XmlElement, XmlFragment, XmlText
from sqlalchemy import ARRAY, String, Uuid, cast, func, insert, literal, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import cli
from syna.audiences import service as audiences
from syna.db import SessionLocal
from syna.memory import service as memory
from syna.memory.models import FactOrigin, MemoryItem, MemoryKind
from syna.pages import document, mirror, references, service, tasks
from syna.pages.models import Page, PageReference, PurgedTarget, ReferenceTarget
from syna.workspaces.models import Project, Role

from .conftest import Actor, World

T0 = datetime(2026, 3, 1, 9, 0, tzinfo=UTC)

# --- Helpers ----------------------------------------------------------------


async def create(actor: Actor, project_id: str, title: str = "Page", **fields) -> dict:
    response = await actor.client.post(
        f"/projects/{project_id}/pages", json={"title": title, **fields}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def note(actor: Actor, project_id: str, title: str, level_rank: int = 0) -> dict:
    response = await actor.client.post(
        "/memory/items",
        json={
            "project_id": project_id,
            "title": title,
            "body": f"Body of {title}",
            "level_rank": level_rank,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def build(*blocks: list) -> tuple[bytes, str, dict | None]:
    """A BlockNote-like document: one paragraph per block, made of text and inline nodes.

    A part is a string, ``("cite", item_id)``, ``("mention", page_id)`` or
    ``("date", date, user_id)``.
    """
    doc = document.load(None)
    fragment = doc.get(document.FRAGMENT, type=XmlFragment)
    with doc.transaction():
        group = fragment.children.append(XmlElement("blockGroup"))
        for parts in blocks:
            container = group.children.append(
                XmlElement("blockContainer", {"id": str(uuid.uuid4())})
            )
            paragraph = container.children.append(XmlElement("paragraph"))
            for part in parts:
                if isinstance(part, str):
                    paragraph.children.append(XmlText(part))
                elif part[0] == "date":
                    paragraph.children.append(
                        XmlElement("dateMention", {"date": part[1], "remind": part[2]})
                    )
                elif part[0] == "cite":
                    paragraph.children.append(
                        XmlElement(
                            document.MEMORY_CITATION, {document.CITATION_ATTRIBUTE: str(part[1])}
                        )
                    )
                else:
                    paragraph.children.append(
                        XmlElement(
                            document.PAGE_MENTION, {document.MENTION_ATTRIBUTE: str(part[1])}
                        )
                    )
    plain, snapshot = document.derive(doc)
    return doc.get_update(), plain, snapshot


async def store(page_id: str | uuid.UUID, *blocks: list) -> None:
    """Store a document the way the realtime server does, in a transaction of its own."""
    state, plain, snapshot = build(*blocks)
    async with SessionLocal() as session:
        await service.store_content(
            session,
            uuid.UUID(str(page_id)),
            state=state,
            text=plain,
            snapshot=snapshot,
            editor_id=None,
        )
        await session.commit()


async def run_job(page_id: str | uuid.UUID) -> None:
    await tasks.sync_memory.func(page_id=str(page_id))


async def settle(page_id: str | uuid.UUID, *blocks: list) -> None:
    """Store a document and let the job that follows run."""
    await store(page_id, *blocks)
    await run_job(page_id)


async def mirror_of(db: AsyncSession, page_id: str | uuid.UUID) -> MemoryItem | None:
    return await db.scalar(
        select(MemoryItem)
        .where(MemoryItem.kind == MemoryKind.PAGE, MemoryItem.external_id == str(page_id))
        .execution_options(populate_existing=True)
    )


async def mirrors(db: AsyncSession) -> int:
    return await db.scalar(
        select(func.count()).select_from(MemoryItem).where(MemoryItem.kind == MemoryKind.PAGE)
    )


async def waiting_jobs(db: AsyncSession) -> list:
    rows = await db.execute(
        text(
            "SELECT args, scheduled_at, queueing_lock FROM procrastinate_jobs "
            "WHERE task_name = 'pages.sync_memory' AND status = 'todo' ORDER BY id"
        )
    )
    return list(rows)


async def pending(db: AsyncSession, page_id: str | uuid.UUID) -> bool:
    marked = await db.scalar(
        select(Page.memory_sync_requested_at).where(Page.id == uuid.UUID(str(page_id)))
    )
    return marked is not None


async def can_read_item(actor: Actor | AsyncClient, item_id: uuid.UUID | str) -> bool:
    client = actor.client if isinstance(actor, Actor) else actor
    return (await client.get(f"/memory/items/{item_id}")).status_code == 200


async def references_of_page(actor: Actor, page_id: str, expect: int = 200) -> dict:
    response = await actor.client.get(f"/pages/{page_id}/references")
    assert response.status_code == expect, response.text
    return response.json()


def by_item(references_: dict) -> dict[str, dict]:
    return {citation["item_id"]: citation for citation in references_["citations"]}


def by_page(references_: dict) -> dict[str, dict]:
    return {mention["page_id"]: mention for mention in references_["mentions"]}


# --- The mirror follows every page operation ---------------------------------


async def test_every_page_has_a_mirror_with_its_project_level_and_title(
    db: AsyncSession, world: World
) -> None:
    pages = {
        kind: await create(world.editor, world.general, f"A {kind}", kind=kind)
        # Rows are created in their database (see test_database_memory).
        for kind in ("doc", "database", "whiteboard")
    }
    board = await create(world.owner, world.general, "Board", level_rank=30)

    assert await mirrors(db) == 4
    for kind, page in pages.items():
        item = await mirror_of(db, page["id"])
        assert (item.title, item.kind, item.source_type, item.item_type) == (
            f"A {kind}",
            MemoryKind.PAGE,
            "page",
            "page",
        )
        assert (item.project_id, item.level_rank, item.body, item.audience_id) == (
            uuid.UUID(world.general),
            10,
            "",
            None,
        )
        assert item.author_user_id == world.editor.id
        assert await can_read_item(world.editor, item.id)
    # The mirror is as confidential as its page, and no more readable.
    confidential = await mirror_of(db, board["id"])
    assert confidential.level_rank == 30
    assert not await can_read_item(world.editor, confidential.id)
    assert not await can_read_item(world.admin, confidential.id)
    assert await can_read_item(world.owner, confidential.id)
    assert not await can_read_item(world.outsider, confidential.id)


async def test_an_untitled_page_has_a_mirror_without_a_title(
    db: AsyncSession, world: World
) -> None:
    page = await create(world.editor, world.general, "")

    assert (await mirror_of(db, page["id"])).title is None


async def test_rename_is_mirrored_at_once(db: AsyncSession, world: World) -> None:
    page = await create(world.editor, world.general, "Draft")

    await world.editor.client.patch(f"/pages/{page['id']}", json={"title": "Final"})

    assert (await mirror_of(db, page["id"])).title == "Final"
    # Changing only the icon is not a change of the mirror.
    await world.editor.client.patch(f"/pages/{page['id']}", json={"icon": "📘"})
    assert (await mirror_of(db, page["id"])).title == "Final"


async def test_editing_marks_the_page_and_a_burst_of_edits_is_one_job(
    db: AsyncSession, world: World
) -> None:
    page = await create(world.editor, world.general, "Notes")
    assert await waiting_jobs(db) == []
    assert not await pending(db, page["id"])

    for number in range(1, 6):
        await store(page["id"], [f"Version {number}"])

    # Five edits, one job, a few seconds from now; the page is marked.
    [job] = await waiting_jobs(db)
    assert job.queueing_lock == mirror.sync_key(uuid.UUID(page["id"]))
    assert job.args == {"page_id": page["id"]}
    assert job.scheduled_at > datetime.now(UTC) + timedelta(seconds=2)
    assert await pending(db, page["id"])
    assert (await mirror_of(db, page["id"])).body == ""

    await run_job(page["id"])

    item = await mirror_of(db, page["id"])
    assert item.body == "Version 5"
    assert not await pending(db, page["id"])
    # Running it again changes nothing.
    changed_at = item.updated_at
    await run_job(page["id"])
    assert (await mirror_of(db, page["id"])).updated_at == changed_at


async def test_content_saved_over_http_reaches_the_mirror(db: AsyncSession, world: World) -> None:
    page = await create(world.editor, world.general, "Runbook")
    current = (await world.editor.client.get(f"/pages/{page['id']}/content")).json()

    written = await world.editor.client.put(
        f"/pages/{page['id']}/content",
        json={"base_version": current["version"], "text": "Restart the worker\nThen the API"},
    )
    assert written.status_code == 200, written.text
    assert await pending(db, page["id"])
    await run_job(page["id"])

    assert (await mirror_of(db, page["id"])).body == "Restart the worker\nThen the API"


async def test_a_page_left_marked_is_picked_up_by_the_sweeper(
    db: AsyncSession, world: World
) -> None:
    page = await create(world.editor, world.general, "Notes")
    await store(page["id"], ["The last edit before the crash"])
    # The job is lost: the queue was emptied, or the worker died.
    await db.execute(text("DELETE FROM procrastinate_jobs"))
    await db.commit()

    # A page marked a moment ago is left to its job; a stale one is enqueued again.
    assert await tasks.sweep_memory_sync.func() is None
    assert await waiting_jobs(db) == []
    await db.execute(
        update(Page)
        .where(Page.id == uuid.UUID(page["id"]))
        .values(memory_sync_requested_at=datetime.now(UTC) - timedelta(minutes=5))
    )
    await db.commit()
    await tasks.sweep_memory_sync.func()
    [job] = await waiting_jobs(db)
    assert job.args == {"page_id": page["id"]}
    # Another run does not pile up jobs.
    await tasks.sweep_memory_sync.func()
    assert len(await waiting_jobs(db)) == 1

    await run_job(page["id"])
    assert (await mirror_of(db, page["id"])).body == "The last edit before the crash"
    await tasks.sweep_memory_sync.func()
    assert len(await waiting_jobs(db)) == 1


async def test_a_level_raise_reaches_the_mirror_in_the_transaction_of_the_page(
    db: AsyncSession, world: World
) -> None:
    page = await create(world.owner, world.general, "Plan", level_rank=10)
    child = await create(world.owner, world.general, "Details", parent_id=page["id"])
    principal = world.owner.principal
    found = await service.get_page(db, principal, uuid.UUID(page["id"]), Role.EDITOR)

    async def levels() -> list[tuple[int, int]]:
        """What another connection sees: the level of each page and of its mirror."""
        async with SessionLocal() as other:
            rows = await other.execute(
                select(Page.level_rank, MemoryItem.level_rank)
                .join(MemoryItem, MemoryItem.external_id == cast(Page.id, String))
                .where(MemoryItem.kind == MemoryKind.PAGE)
                .order_by(Page.title)
            )
            return [tuple(row) for row in rows]

    assert await levels() == [(10, 10), (10, 10)]
    await service.change_level(db, principal, found, 30, confirm_lowering=False, dry_run=False)
    # Inside the transaction page and mirror have both changed ...
    assert (await mirror_of(db, page["id"])).level_rank == 30
    assert (await mirror_of(db, child["id"])).level_rank == 30
    # ... and from outside neither has: there is no moment in which they differ.
    assert await levels() == [(10, 10), (10, 10)]
    await db.commit()
    assert await levels() == [(30, 30), (30, 30)]
    assert not await can_read_item(world.admin, (await mirror_of(db, child["id"])).id)


async def test_a_page_change_that_is_rolled_back_leaves_the_mirror_alone(
    db: AsyncSession, world: World
) -> None:
    page = await create(world.owner, world.general, "Plan", level_rank=10)
    principal = world.owner.principal
    found = await service.get_page(db, principal, uuid.UUID(page["id"]), Role.EDITOR)

    await service.change_level(db, principal, found, 30, confirm_lowering=False, dry_run=False)
    await service.trash_page(db, found)
    await db.rollback()

    item = await mirror_of(db, page["id"])
    assert (item.level_rank, item.trashed_at) == (10, None)


async def test_level_changes_through_the_api_move_the_mirror_both_ways(
    db: AsyncSession, world: World
) -> None:
    page = await create(world.owner, world.general, "Plan", level_rank=0)
    item = await mirror_of(db, page["id"])
    assert await can_read_item(world.viewer, item.id)

    raised = await world.owner.client.put(f"/pages/{page['id']}/level", json={"level_rank": 20})
    assert raised.status_code == 200, raised.text
    assert (await mirror_of(db, page["id"])).level_rank == 20
    assert not await can_read_item(world.viewer, item.id)
    assert not await can_read_item(world.editor, item.id)
    assert await can_read_item(world.admin, item.id)

    lowered = await world.owner.client.put(
        f"/pages/{page['id']}/level", json={"level_rank": 10, "confirm_lowering": True}
    )
    assert lowered.status_code == 200, lowered.text
    assert (await mirror_of(db, page["id"])).level_rank == 10
    assert await can_read_item(world.editor, item.id)

    # A preview changes nothing.
    await world.owner.client.put(
        f"/pages/{page['id']}/level", json={"level_rank": 30, "dry_run": True}
    )
    assert (await mirror_of(db, page["id"])).level_rank == 10


async def test_trash_restore_and_purge(db: AsyncSession, world: World) -> None:
    parent = await create(world.editor, world.general, "Handbook")
    child = await create(world.editor, world.general, "Chapter", parent_id=parent["id"])
    other = await create(world.editor, world.general, "Other")
    parent_item = await mirror_of(db, parent["id"])
    child_item = await mirror_of(db, child["id"])
    assert await can_read_item(world.editor, child_item.id)

    # Trashed with its subtree: neither mirror is readable, nobody's.
    await world.editor.client.delete(f"/pages/{parent['id']}")
    for item in (parent_item, child_item):
        assert not await can_read_item(world.editor, item.id)
        assert not await can_read_item(world.owner, item.id)
    assert (await mirror_of(db, parent["id"])).trashed_at is not None
    assert await can_read_item(world.editor, (await mirror_of(db, other["id"])).id)
    listed = await world.editor.client.get("/memory/items", params={"kind": "page"})
    assert [item["title"] for item in listed.json()["items"]] == ["Other"]

    restored = await world.editor.client.post(f"/pages/{parent['id']}/restore")
    assert restored.status_code == 200, restored.text
    for item in (parent_item, child_item):
        assert await can_read_item(world.editor, item.id)
    assert (await mirror_of(db, child["id"])).trashed_at is None

    # An edit made while the page is in the trash does not bring the mirror back.
    await world.editor.client.delete(f"/pages/{parent['id']}")
    await settle(parent["id"], ["Typed in a room that was still open"])
    assert (await mirror_of(db, parent["id"])).trashed_at is not None
    assert not await can_read_item(world.owner, parent_item.id)

    # Purged: nothing is left, not even a trashed mirror.
    purged = await world.admin.client.post(f"/pages/{parent['id']}/purge")
    assert purged.status_code == 204, purged.text
    assert await mirror_of(db, parent["id"]) is None
    assert await mirror_of(db, child["id"]) is None
    assert await mirrors(db) == 1


async def test_pages_purged_after_the_retention_leave_no_mirror(
    db: AsyncSession, world: World
) -> None:
    kept = await create(world.editor, world.general, "Kept")
    old = await create(world.editor, world.general, "Old")
    await world.editor.client.delete(f"/pages/{old['id']}")
    assert await mirrors(db) == 2

    purged = await service.purge_expired_trash(db, now=datetime.now(UTC) + timedelta(days=31))
    await db.commit()

    assert purged == 1
    assert await mirror_of(db, old["id"]) is None
    assert await mirror_of(db, kept["id"]) is not None


async def test_facts_derived_from_a_page_follow_its_mirror(db: AsyncSession, world: World) -> None:
    page = await create(world.editor, world.general, "Policy")
    item = await mirror_of(db, page["id"])
    fact = await memory.create_fact(
        db, None, body="Policy says no", evidence_ids=[item.id], origin=FactOrigin.AUTO
    )
    await db.commit()
    assert await can_read_item(world.editor, fact.id)

    await world.editor.client.delete(f"/pages/{page['id']}")
    assert not await can_read_item(world.editor, fact.id)
    await world.editor.client.post(f"/pages/{page['id']}/restore")
    assert await can_read_item(world.editor, fact.id)

    # Purging the page purges the facts extracted from it.
    await world.editor.client.delete(f"/pages/{page['id']}")
    await world.admin.client.post(f"/pages/{page['id']}/purge")
    assert await db.scalar(select(func.count()).select_from(MemoryItem)) == 0


async def test_moving_a_page_moves_its_mirror_and_the_subtree(
    db: AsyncSession, world: World
) -> None:
    team = await world.owner.client.post(
        f"/workspaces/{world.acme}/projects", json={"name": "Team", "default_level_rank": 10}
    )
    team_id = team.json()["id"]
    parent = await create(world.owner, world.general, "Parent")
    child = await create(world.owner, world.general, "Child", parent_id=parent["id"])
    item = await mirror_of(db, child["id"])
    assert await can_read_item(world.editor, item.id)

    # Into a private project the editor does not belong to: the whole subtree goes dark for them.
    moved = await world.owner.client.post(
        f"/pages/{parent['id']}/move", json={"project_id": world.secret, "parent_id": None}
    )
    assert moved.status_code == 200, moved.text
    for page in (parent, child):
        assert (await mirror_of(db, page["id"])).project_id == uuid.UUID(world.secret)
    assert not await can_read_item(world.editor, item.id)
    assert await can_read_item(world.admin, item.id)

    # Back to a workspace project, and under a more confidential parent in it.
    board = await create(world.owner, team_id, "Board", level_rank=30)
    again = await world.owner.client.post(
        f"/pages/{parent['id']}/move",
        # Out of a private project: everyone who joins the workspace later gains access.
        json={"project_id": team_id, "parent_id": board["id"], "confirm_widening": True},
    )
    assert again.status_code == 200, again.text
    for page in (parent, child):
        stored = await mirror_of(db, page["id"])
        assert (stored.project_id, stored.level_rank) == (uuid.UUID(team_id), 30)
    assert not await can_read_item(world.admin, item.id)


async def test_reordering_and_icons_do_not_touch_the_mirror(db: AsyncSession, world: World) -> None:
    first = await create(world.editor, world.general, "First")
    second = await create(world.editor, world.general, "Second")
    before = (await mirror_of(db, second["id"])).updated_at

    await world.editor.client.post(f"/pages/{second['id']}/move", json={"before_id": first["id"]})

    assert (await mirror_of(db, second["id"])).updated_at == before


# --- Backfill ---------------------------------------------------------------


async def test_backfill_mirrors_pages_that_have_none(db: AsyncSession, world: World) -> None:
    one = await create(world.editor, world.general, "One")
    two = await create(world.editor, world.general, "Two")
    gone = await create(world.editor, world.general, "In the trash")
    await store(one["id"], ["Written before there were mirrors"])
    await world.editor.client.delete(f"/pages/{gone['id']}")
    # The state of an instance upgraded to this version: pages, no mirrors, every page marked.
    await db.execute(text("DELETE FROM memory_items WHERE kind = 'page'"))
    await db.execute(update(Page).values(memory_sync_requested_at=func.now()))
    await db.commit()
    assert await mirrors(db) == 0

    first = await mirror.backfill(db, limit=2)
    await db.commit()
    assert first == 2
    rest = await mirror.backfill(db, limit=2)
    await db.commit()
    assert rest == 1
    assert await mirror.backfill(db) == 0

    assert (await mirror_of(db, one["id"])).body == "Written before there were mirrors"
    assert (await mirror_of(db, two["id"])).title == "Two"
    # A page in the trash gets no mirror: it comes with the restore.
    assert await mirror_of(db, gone["id"]) is None
    await world.editor.client.post(f"/pages/{gone['id']}/restore")
    assert (await mirror_of(db, gone["id"])).title == "In the trash"


async def test_backfill_repairs_a_page_whose_mirror_was_lost(
    db: AsyncSession, world: World
) -> None:
    page = await create(world.editor, world.general, "Lost")
    await db.execute(text("DELETE FROM memory_items WHERE kind = 'page'"))
    await db.commit()

    assert await mirror.backfill(db) == 1
    await db.commit()

    assert (await mirror_of(db, page["id"])).title == "Lost"


async def test_the_command_line_backfills_every_page(db: AsyncSession, world: World) -> None:
    for number in range(3):
        await create(world.editor, world.general, f"Page {number}")
    await db.execute(text("DELETE FROM memory_items WHERE kind = 'page'"))
    await db.commit()

    assert await cli.backfill_page_memory(db) == "3 page(s) synced with the memory."
    assert await cli.backfill_page_memory(db) == "0 page(s) synced with the memory."
    assert await mirrors(db) == 3
    assert cli._parser().parse_args(["pages", "backfill-memory"]).command == "backfill-memory"


# --- Extraction -------------------------------------------------------------


def test_the_inline_nodes_are_read_from_a_snapshot() -> None:
    item, page, other = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    snapshot = {
        "type": "doc",
        "content": [
            {
                "type": "paragraph",
                "content": [
                    {"type": "text", "text": "See "},
                    {"type": "memoryCitation", "attrs": {"itemId": str(item)}},
                    {"type": "pageMention", "attrs": {"pageId": str(page)}},
                    {"type": "pageMention", "attrs": {"pageId": str(page)}},
                    {"type": "memoryCitation", "attrs": {"itemId": "not-a-uuid"}},
                    {"type": "memoryCitation"},
                    {"type": "memoryCitation", "attrs": {"itemId": 7}},
                    # An id in the wrong property is not a reference.
                    {"type": "memoryCitation", "attrs": {"pageId": str(other)}},
                ],
            }
        ],
    }

    assert document.references(snapshot) == ({item}, {page})
    assert document.references(None) == (set(), set())
    assert document.references({"type": "doc"}) == (set(), set())


async def test_references_are_extracted_from_a_realistic_document(
    db: AsyncSession, world: World
) -> None:
    owner = world.owner
    page = await create(owner, world.general, "Launch review", level_rank=10)
    target = await create(owner, world.general, "Roadmap")
    first = await note(owner, world.general, "Customer interview")
    second = await note(owner, world.general, "Support ticket")
    third = await note(owner, world.general, "Pricing memo")

    doc = document.load(None)
    fragment = doc.get(document.FRAGMENT, type=XmlFragment)
    with doc.transaction():
        group = fragment.children.append(XmlElement("blockGroup"))

        def block(kind: str, *parts, parent=group) -> XmlElement:
            container = parent.children.append(XmlElement("blockContainer", {"id": kind}))
            node = container.children.append(XmlElement(kind))
            for part in parts:
                node.children.append(part)
            return container

        block("heading", XmlText("Launch review"))
        block(
            "paragraph",
            XmlText("We heard it from "),
            XmlElement("memoryCitation", {"itemId": first["id"]}),
            XmlText(" and again in "),
            XmlElement("memoryCitation", {"itemId": second["id"]}),
        )
        bullet = block("bulletListItem", XmlText("Pricing"))
        # A citation nested two levels down, a repeated one and a link to another page.
        nested = bullet.children.append(XmlElement("blockGroup"))
        block(
            "bulletListItem",
            XmlText("Decided in "),
            XmlElement("memoryCitation", {"itemId": third["id"]}),
            XmlElement("memoryCitation", {"itemId": first["id"]}),
            XmlElement("pageMention", {"pageId": target["id"]}),
            parent=nested,
        )
        # A table cell, a mention of the page itself and a broken citation.
        table = group.children.append(XmlElement("blockContainer")).children.append(
            XmlElement("table")
        )
        cell = table.children.append(XmlElement("tableRow")).children.append(
            XmlElement("tableCell")
        )
        cell.children.append(XmlText("In a table "))
        cell.children.append(XmlElement("pageMention", {"pageId": page["id"]}))
        cell.children.append(XmlElement("memoryCitation", {"itemId": "oops"}))
    plain, snapshot = document.derive(doc)
    async with SessionLocal() as session:
        await service.store_content(
            session,
            uuid.UUID(page["id"]),
            state=doc.get_update(),
            text=plain,
            snapshot=snapshot,
            editor_id=None,
        )
        await session.commit()
    await run_job(page["id"])

    stored = await references.references_of(db, await db.get(Page, uuid.UUID(page["id"])))
    assert {(row.target_type, str(row.target_id)) for row in stored} == {
        (ReferenceTarget.MEMORY_ITEM, first["id"]),
        (ReferenceTarget.MEMORY_ITEM, second["id"]),
        (ReferenceTarget.MEMORY_ITEM, third["id"]),
        (ReferenceTarget.PAGE, target["id"]),
    }
    # A citation carries only an id: nothing of the cited items reaches the text of the page.
    body = (await mirror_of(db, page["id"])).body
    assert "Customer interview" not in body
    assert first["id"] not in body
    assert (
        body == "Launch review\nWe heard it from  and again in \nPricing\nDecided in \nIn a table "
    )

    # Editing the document updates the set: one citation goes, one arrives.
    await settle(page["id"], ["Only ", ("cite", second["id"]), ("cite", first["id"])])
    again = await references.references_of(db, await db.get(Page, uuid.UUID(page["id"])))
    assert {str(row.target_id) for row in again} == {first["id"], second["id"]}
    await settle(page["id"], ["Nothing cited any more"])
    assert await references.references_of(db, await db.get(Page, uuid.UUID(page["id"]))) == []


async def test_the_references_of_a_purged_page_go_with_it(db: AsyncSession, world: World) -> None:
    page = await create(world.owner, world.general, "Page")
    cited = await note(world.owner, world.general, "Cited")
    await settle(page["id"], [("cite", cited["id"])])
    assert await db.scalar(select(func.count()).select_from(PageReference)) == 1

    await world.owner.client.delete(f"/pages/{page['id']}")
    await world.owner.client.post(f"/pages/{page['id']}/purge")

    assert await db.scalar(select(func.count()).select_from(PageReference)) == 0


# --- What each reader sees of the references of a page ------------------------


async def test_references_are_resolved_for_each_reader(db: AsyncSession, world: World) -> None:
    owner = world.owner
    page = await create(owner, world.general, "Review", level_rank=0)
    public = await note(owner, world.general, "Public changelog", level_rank=0)
    internal = await note(owner, world.general, "Internal roadmap", level_rank=10)
    restricted = await note(owner, world.general, "Layoff plan", level_rank=20)
    secret = await note(owner, world.secret, "Acquisition target", level_rank=0)
    visible_page = await create(owner, world.general, "Open handbook", level_rank=0)
    hidden_page = await create(owner, world.general, "Board minutes", level_rank=30)
    secret_page = await create(owner, world.secret, "Secret handbook", level_rank=0)
    # A private conversation: only its members read what came out of it.
    audience = await audiences.create_audience(db, uuid.UUID(world.acme), [world.admin.id])
    chat = await note(owner, world.general, "Whisper in a private channel", level_rank=0)
    await memory.set_audience(db, [uuid.UUID(chat["id"])], audience.id)
    await db.commit()
    await settle(
        page["id"],
        [
            ("cite", public["id"]),
            ("cite", internal["id"]),
            ("cite", restricted["id"]),
            ("cite", secret["id"]),
            ("cite", chat["id"]),
            ("mention", visible_page["id"]),
            ("mention", hidden_page["id"]),
            ("mention", secret_page["id"]),
        ],
    )
    hidden_words = ("Layoff", "Acquisition", "Whisper", "Board minutes", "Secret handbook")

    # The owner reads everything except the private conversation they are not part of
    # (workspace owners get no access to conversations they are not in).
    result = await references_of_page(owner, page["id"])
    available = {
        key for key, value in by_item(result).items() if value["item"]["state"] == "available"
    }
    assert available == {public["id"], internal["id"], restricted["id"], secret["id"]}
    assert chat["id"] not in by_item(result)
    full = by_item(result)[public["id"]]["item"]
    assert (full["title"], full["kind"], full["level_rank"], full["excerpt"]) == (
        "Public changelog",
        "source",
        0,
        "Body of Public changelog",
    )
    assert {m["state"] for m in result["mentions"]} == {"available"}

    # An editor (clearance 10) reads two of them; the rest is a bare placeholder.
    result = await references_of_page(world.editor, page["id"])
    items = by_item(result)
    assert {key for key, value in items.items() if value["item"]["state"] == "available"} == {
        public["id"],
        internal["id"],
    }
    for hidden in (restricted, secret, chat):
        assert hidden["id"] not in items
    mentions = by_page(result)
    assert mentions[visible_page["id"]]["title"] == "Open handbook"
    for hidden in (hidden_page, secret_page):
        assert hidden["id"] not in mentions
    assert not any(word in str(result) for word in hidden_words)

    # A viewer (clearance 0) reads only what is public.
    result = await references_of_page(world.viewer, page["id"])
    assert {
        key for key, value in by_item(result).items() if value["item"]["state"] == "available"
    } == {public["id"]}
    assert not any(word in str(result) for word in hidden_words)
    assert "Internal roadmap" not in str(result)

    # A member of another workspace opens nothing; the administrator is in the chat.
    assert (await references_of_page(world.outsider, page["id"], 404)) == {
        "detail": "Page not found",
        "code": "http.not_found",
        "params": {},
    }
    admin = await references_of_page(world.admin, page["id"])
    assert by_item(admin)[chat["id"]]["item"]["title"] == "Whisper in a private channel"
    assert by_item(admin)[restricted["id"]]["item"]["title"] == "Layoff plan"
    unknown = await world.editor.client.get(f"/pages/{uuid.uuid4()}/references")
    assert unknown.status_code == 404


async def test_editors_are_told_how_many_readers_follow_a_citation(
    db: AsyncSession, world: World
) -> None:
    owner = world.owner
    page = await create(owner, world.general, "Wide page", level_rank=0)
    public = await note(owner, world.general, "Public", level_rank=0)
    internal = await note(owner, world.general, "Internal", level_rank=10)
    restricted = await note(owner, world.general, "Restricted", level_rank=20)
    secret = await note(owner, world.secret, "In a private project", level_rank=0)
    await settle(
        page["id"],
        [
            ("cite", public["id"]),
            ("cite", internal["id"]),
            ("cite", restricted["id"]),
            ("cite", secret["id"]),
        ],
    )

    # The administrator edits: the page is for owner, admin, editor and viewer.
    result = await references_of_page(world.admin, page["id"])
    assert result["page_readers"] == 4
    assert {key: value["readers"] for key, value in by_item(result).items()} == {
        public["id"]: 4,
        internal["id"]: 3,
        restricted["id"]: 2,
        secret["id"]: 2,
    }
    # An editor gets numbers for what they can read, and nothing for the rest.
    as_editor = by_item(await references_of_page(world.editor, page["id"]))
    assert (as_editor[public["id"]]["readers"], as_editor[internal["id"]]["readers"]) == (4, 3)
    assert restricted["id"] not in as_editor
    # A viewer is not told how many people read the page.
    as_viewer = await references_of_page(world.viewer, page["id"])
    assert as_viewer["page_readers"] is None
    assert {value["readers"] for value in by_item(as_viewer).values()} == {None}


async def test_the_readers_of_a_citation_are_limited_to_its_audience(
    db: AsyncSession, world: World
) -> None:
    page = await create(world.owner, world.general, "Page", level_rank=0)
    chat = await note(world.owner, world.general, "Private channel", level_rank=0)
    audience = await audiences.create_audience(
        db, uuid.UUID(world.acme), [world.owner.id, world.admin.id]
    )
    await memory.set_audience(db, [uuid.UUID(chat["id"])], audience.id)
    await db.commit()
    await settle(page["id"], [("cite", chat["id"])])

    result = await references_of_page(world.admin, page["id"])

    assert by_item(result)[chat["id"]]["readers"] == 2
    assert result["page_readers"] == 4


async def test_citations_of_removed_items_say_so(db: AsyncSession, world: World) -> None:
    owner = world.owner
    page = await create(owner, world.general, "Review", level_rank=0)
    cited = await note(owner, world.general, "Soon gone", level_rank=0)
    purged_item = await note(owner, world.general, "Gone for good", level_rank=0)
    mentioned = await create(owner, world.general, "Mentioned page", level_rank=0)
    hidden = await create(owner, world.general, "Hidden page", level_rank=20)
    hidden_item = await note(owner, world.general, "Hidden note", level_rank=20)
    purged_hidden_item = await note(owner, world.general, "Hidden and gone", level_rank=20)
    purged_hidden = await create(owner, world.general, "Hidden page, gone", level_rank=20)
    elsewhere = await create(world.outsider, world.other_general, "Other page", level_rank=0)
    elsewhere_item = await note(world.outsider, world.other_general, "Other note")
    never = uuid.uuid4()
    await settle(
        page["id"],
        [
            ("cite", cited["id"]),
            ("cite", purged_item["id"]),
            ("cite", never),
            ("cite", hidden_item["id"]),
            ("cite", purged_hidden_item["id"]),
            ("cite", elsewhere_item["id"]),
            ("mention", mentioned["id"]),
            ("mention", never),
            ("mention", hidden["id"]),
            ("mention", purged_hidden["id"]),
            ("mention", elsewhere["id"]),
        ],
    )
    blank = {
        key: None
        for key in by_item(await references_of_page(owner, page["id"]))[cited["id"]]["item"]
        if key != "state"
    }
    removed = {"state": "removed"} | blank

    await owner.client.delete(f"/memory/items/{cited['id']}")
    for gone in (purged_item, purged_hidden_item):
        await memory.purge_item(db, uuid.UUID(gone["id"]))
    await db.commit()
    await owner.client.delete(f"/pages/{mentioned['id']}")
    await owner.client.delete(f"/pages/{hidden['id']}")
    await owner.client.delete(f"/pages/{purged_hidden['id']}")
    assert (await owner.client.post(f"/pages/{purged_hidden['id']}/purge")).is_success
    result = await references_of_page(world.editor, page["id"])
    # In a trash the reader can see: removed. A deleted page keeps the title the reader
    # could read, for the editor to show what the link was.
    assert by_item(result)[cited["id"]]["item"] == removed
    assert by_page(result)[mentioned["id"]]["state"] == "removed"
    assert by_page(result)[mentioned["id"]]["title"] == "Mentioned page"
    # Purged, for someone who could have read it: removed, with nothing to name, as the page
    # keeps the citation. An id of nothing at all is out like the ones the reader may not open.
    assert by_item(result)[purged_item["id"]]["item"]["state"] == "removed"
    # Above the reader's clearance, in another workspace, purged beyond it or never there: not
    # in the references.
    for item_id in (
        hidden_item["id"],
        elsewhere_item["id"],
        purged_hidden_item["id"],
        str(never),
    ):
        assert item_id not in by_item(result)
    # A page above the reader's clearance stays hidden, in the trash too, and purged, as does
    # one of another workspace or of nothing at all.
    for page_id in (hidden["id"], elsewhere["id"], purged_hidden["id"], str(never)):
        assert page_id not in by_page(result)
    assert "Soon gone" not in str(result)
    assert "Hidden page" not in str(result)
    # The content keeps the deleted mentions and leaves out the hidden ones.
    content = (await world.editor.client.get(f"/pages/{page['id']}/content")).json()["content"]
    shown = {
        node["attrs"]["pageId"]
        for node in document.nodes(content)
        if node["type"] == document.PAGE_MENTION
    }
    assert shown == {mentioned["id"]}
    cited_ids = {
        node["attrs"]["itemId"]
        for node in document.nodes(content)
        if node["type"] == document.MEMORY_CITATION
    }
    assert cited_ids == {cited["id"], purged_item["id"]}
    # Even for the person who can read the other workspace.
    seen_by_owner = await references_of_page(world.owner, page["id"])
    assert elsewhere["id"] not in by_page(seen_by_owner)
    assert elsewhere_item["id"] not in by_item(seen_by_owner)
    # Whoever could have read what was purged still sees it as removed.
    assert by_item(seen_by_owner)[purged_hidden_item["id"]]["item"]["state"] == "removed"
    assert by_page(seen_by_owner)[purged_hidden["id"]]["state"] == "removed"

    # Back from the trash, the citation works again.
    await owner.client.post(f"/memory/items/{cited['id']}/restore")
    await owner.client.post(f"/pages/{mentioned['id']}/restore")
    result = await references_of_page(world.editor, page["id"])
    assert by_item(result)[cited["id"]]["item"]["title"] == "Soon gone"
    assert by_page(result)[mentioned["id"]]["title"] == "Mentioned page"
    # Purged for good, the page still holds the id and shows it as removed.
    assert by_item(result)[purged_item["id"]]["item"]["state"] == "removed"


async def test_purging_remembers_who_could_read_the_target_until_its_project_goes(
    db: AsyncSession, world: World, api
) -> None:
    from syna.workspaces import trash

    side = (await api.create_project(world.owner, world.acme, "Side"))["id"]
    secret = await note(world.owner, side, "Secret", level_rank=20)
    page = await create(world.owner, side, "Plan", level_rank=10)
    board = (
        await world.owner.client.post(
            f"/projects/{side}/whiteboards", json={"title": "Sketch", "level_rank": 30}
        )
    ).json()
    await memory.purge_item(db, uuid.UUID(secret["id"]))
    await world.owner.client.delete(f"/pages/{page['id']}")
    assert (await world.owner.client.post(f"/pages/{page['id']}/purge")).is_success
    await world.owner.client.delete(f"/whiteboards/{board['id']}")
    assert (await world.owner.client.post(f"/whiteboards/{board['id']}/purge")).is_success
    await db.commit()

    kept = {
        row.id: (row.project_id, row.level_rank, row.audience_id)
        for row in await db.scalars(select(PurgedTarget))
    }
    project = uuid.UUID(side)
    assert kept[uuid.UUID(secret["id"])] == (project, 20, None)
    assert kept[uuid.UUID(page["id"])] == (project, 10, None)
    assert kept[uuid.UUID(board["id"])] == (project, 30, None)

    # With the project gone, so is what is kept of it, and nothing is kept as it goes.
    assert (
        await world.owner.client.post(f"/trash/project/{side}", json={"name": "Side"})
    ).is_success
    await db.execute(
        update(Project)
        .where(Project.id == project)
        .values(trashed_at=datetime.now(UTC) - timedelta(days=31))
    )
    assert await trash.purge(db, "project", project)
    await db.commit()
    assert await db.scalar(select(func.count()).select_from(PurgedTarget)) == 0


async def test_a_trashed_fact_that_was_never_approved_stays_out_of_the_references(
    db: AsyncSession, world: World
) -> None:
    evidence = await note(world.owner, world.general, "Evidence")
    approved = await memory.create_fact(
        db, None, body="Approved", evidence_ids=[uuid.UUID(evidence["id"])], origin=FactOrigin.AUTO
    )
    await db.commit()
    queue = await world.owner.client.patch(
        f"/projects/{world.general}", json={"fact_review_mode": "queue"}
    )
    assert queue.status_code == 200, queue.text
    pending = await memory.create_fact(
        db, None, body="Pending", evidence_ids=[uuid.UUID(evidence["id"])], origin=FactOrigin.AUTO
    )
    await db.commit()
    page = await create(world.owner, world.general, "Facts")
    await settle(page["id"], [("cite", approved.id), ("cite", pending.id)])

    async def shown() -> tuple[set[str], set[str]]:
        found = by_item(await references_of_page(world.editor, page["id"]))
        content = (await world.editor.client.get(f"/pages/{page['id']}/content")).json()["content"]
        kept = {
            node["attrs"]["itemId"]
            for node in document.nodes(content)
            if node["type"] == document.MEMORY_CITATION
        }
        return set(found), kept

    assert await shown() == ({str(approved.id)}, {str(approved.id)})
    # Its evidence in the trash takes both facts along: the one in the review queue is still
    # out of reach, and the page does not tell it from one that never was.
    assert (await world.owner.client.delete(f"/memory/items/{evidence['id']}")).is_success
    await db.refresh(pending)
    assert pending.trashed_at is not None
    assert await shown() == ({str(approved.id)}, {str(approved.id)})
    assert (
        by_item(await references_of_page(world.editor, page["id"]))[str(approved.id)]["item"][
            "state"
        ]
        == "removed"
    )


async def test_gone_references_are_looked_up_in_batches(db: AsyncSession, world: World) -> None:
    # More ids than one statement takes parameters: a page can hold any number of them.
    purged = [uuid.uuid4() for _ in range(70_000)]
    await db.execute(
        insert(PurgedTarget).from_select(
            ["id", "project_id", "level_rank"],
            select(
                func.unnest(cast(purged, ARRAY(Uuid))),
                literal(uuid.UUID(world.general)),
                literal(0),
            ),
        )
    )
    await db.commit()
    unknown = [uuid.uuid4()]
    for model in (MemoryItem, Page):
        gone = await references._gone(
            db,
            world.editor.principal,
            model,
            [*purged, *unknown],
            workspace_id=uuid.UUID(world.acme),
        )
        assert gone == set(purged)


async def test_a_citation_of_a_page_mirror_names_the_page(db: AsyncSession, world: World) -> None:
    page = await create(world.owner, world.general, "Citing", level_rank=0)
    cited = await create(world.owner, world.general, "Cited page", level_rank=0)
    mirror_item = await mirror_of(db, cited["id"])
    await settle(page["id"], [("cite", mirror_item.id)])

    citation = by_item(await references_of_page(world.editor, page["id"]))[str(mirror_item.id)]

    assert citation["page_id"] == cited["id"]
    assert (citation["item"]["kind"], citation["item"]["title"]) == ("page", "Cited page")


# --- Backlinks --------------------------------------------------------------


async def backlinks(actor: Actor | AsyncClient, url: str, expect: int = 200) -> list[dict]:
    client = actor.client if isinstance(actor, Actor) else actor
    response = await client.get(url)
    assert response.status_code == expect, response.text
    return response.json()


async def test_backlinks_of_an_item_show_only_pages_the_reader_can_open(
    db: AsyncSession, world: World
) -> None:
    owner = world.owner
    cited = await note(owner, world.general, "Customer interview", level_rank=0)
    open_page = await create(owner, world.general, "Open page", level_rank=10)
    board_page = await create(owner, world.general, "Board page", level_rank=30)
    secret_page = await create(owner, world.secret, "Secret page", level_rank=0)
    trashed_page = await create(owner, world.general, "Trashed page", level_rank=10)
    for page in (open_page, board_page, secret_page, trashed_page):
        await settle(page["id"], [("cite", cited["id"])])
    await owner.client.delete(f"/pages/{trashed_page['id']}")
    url = f"/memory/items/{cited['id']}/backlinks"

    assert {page["title"] for page in await backlinks(owner, url)} == {
        "Open page",
        "Board page",
        "Secret page",
    }
    assert {page["title"] for page in await backlinks(world.admin, url)} == {
        "Open page",
        "Secret page",
    }
    editor = await backlinks(world.editor, url)
    assert [page["title"] for page in editor] == ["Open page"]
    # Nothing says that other pages cite the item: no count, no placeholder.
    assert set(editor[0]) == {
        "id",
        "project_id",
        "kind",
        "title",
        "icon",
        "level_rank",
        "updated_at",
    }
    # A viewer reads the item but opens none of the pages that cite it.
    assert await backlinks(world.viewer, url) == []
    assert await backlinks(world.outsider, url, 404) == {
        "detail": "Memory item not found",
        "code": "http.not_found",
        "params": {},
    }


async def test_backlinks_of_an_item_the_reader_cannot_read_are_not_found(
    db: AsyncSession, world: World
) -> None:
    secret_item = await note(world.owner, world.general, "Layoff plan", level_rank=30)
    page = await create(world.owner, world.general, "Open page", level_rank=10)
    await settle(page["id"], [("cite", secret_item["id"])])

    url = f"/memory/items/{secret_item['id']}/backlinks"
    assert await backlinks(world.editor, url, 404) == {
        "detail": "Memory item not found",
        "code": "http.not_found",
        "params": {},
    }
    # The service gives the same answer to a feature that asks for someone else.
    item = await db.get(MemoryItem, uuid.UUID(secret_item["id"]))
    assert await references.backlinks_of(db, world.editor.principal, item) == []
    assert [p.title for p in await references.backlinks_of(db, world.owner.principal, item)] == [
        "Open page"
    ]


async def test_backlinks_of_an_item_of_a_private_conversation_need_membership(
    db: AsyncSession, world: World
) -> None:
    chat = await note(world.owner, world.general, "Private channel", level_rank=0)
    audience = await audiences.create_audience(db, uuid.UUID(world.acme), [world.admin.id])
    await memory.set_audience(db, [uuid.UUID(chat["id"])], audience.id)
    await db.commit()
    page = await create(world.owner, world.general, "Page", level_rank=0)
    await settle(page["id"], [("cite", chat["id"])])
    url = f"/memory/items/{chat['id']}/backlinks"

    assert [p["title"] for p in await backlinks(world.admin, url)] == ["Page"]
    # Even the owner, who can open the page, is not in the conversation.
    assert await backlinks(world.owner, url, 404) == {
        "detail": "Memory item not found",
        "code": "http.not_found",
        "params": {},
    }
    assert await backlinks(world.editor, url, 404) == {
        "detail": "Memory item not found",
        "code": "http.not_found",
        "params": {},
    }


async def test_backlinks_of_a_page(db: AsyncSession, world: World) -> None:
    owner = world.owner
    target = await create(owner, world.general, "Target", level_rank=0)
    mentioning = await create(owner, world.general, "Mentions it", level_rank=10)
    citing_mirror = await create(owner, world.general, "Cites its mirror", level_rank=10)
    hidden = await create(owner, world.general, "Hidden mention", level_rank=30)
    itself = await create(owner, world.general, "Itself", level_rank=10)
    await settle(mentioning["id"], [("mention", target["id"])])
    await settle(citing_mirror["id"], [("cite", (await mirror_of(db, target["id"])).id)])
    await settle(hidden["id"], [("mention", target["id"])])
    await settle(target["id"], [("mention", target["id"]), ("mention", itself["id"])])
    await settle(itself["id"], [("cite", (await mirror_of(db, itself["id"])).id)])
    url = f"/pages/{target['id']}/backlinks"

    assert {page["title"] for page in await backlinks(owner, url)} == {
        "Mentions it",
        "Cites its mirror",
        "Hidden mention",
    }
    assert {page["title"] for page in await backlinks(world.editor, url)} == {
        "Mentions it",
        "Cites its mirror",
    }
    # The mirror of the page is the same target, seen from the memory.
    from_memory = f"/memory/items/{(await mirror_of(db, target['id'])).id}/backlinks"
    assert {page["title"] for page in await backlinks(world.editor, from_memory)} == {
        "Mentions it",
        "Cites its mirror",
    }
    # A page never links to itself.
    assert [p["title"] for p in await backlinks(owner, f"/pages/{itself['id']}/backlinks")] == [
        "Target"
    ]
    # Who cannot open the page is told nothing; a trashed page has no backlinks.
    assert await backlinks(world.outsider, url, 404) == {
        "detail": "Page not found",
        "code": "http.not_found",
        "params": {},
    }
    await owner.client.delete(f"/pages/{target['id']}")
    pages = await references.backlinks_of(
        db, owner.principal, await db.get(Page, uuid.UUID(target["id"]))
    )
    assert pages == []


async def test_pages_that_stop_citing_leave_the_backlinks(db: AsyncSession, world: World) -> None:
    cited = await note(world.owner, world.general, "Cited", level_rank=0)
    page = await create(world.owner, world.general, "Page", level_rank=10)
    url = f"/memory/items/{cited['id']}/backlinks"
    await settle(page["id"], [("cite", cited["id"])])
    assert len(await backlinks(world.owner, url)) == 1

    await settle(page["id"], ["No citation left"])

    assert await backlinks(world.owner, url) == []


# --- Lookup -----------------------------------------------------------------


async def lookup(actor: Actor, q: str, expect: int = 200, **params) -> list[dict]:
    response = await actor.client.get("/references/lookup", params={"q": q, **params})
    assert response.status_code == expect, response.text
    return response.json()


async def test_lookup_finds_readable_items_and_pages_by_title(
    db: AsyncSession, world: World
) -> None:
    owner = world.owner
    await note(owner, world.general, "Pricing memo", level_rank=0)
    await note(owner, world.general, "Old pricing", level_rank=10)
    await note(owner, world.general, "Pricing of layoffs", level_rank=30)
    await note(owner, world.secret, "Pricing in secret", level_rank=0)
    await create(owner, world.general, "Pricing handbook", level_rank=10)
    await create(owner, world.general, "Pricing board", level_rank=30)
    await create(owner, world.secret, "Pricing secret page", level_rank=0)
    trashed = await create(owner, world.general, "Pricing trashed", level_rank=10)
    await owner.client.delete(f"/pages/{trashed['id']}")
    chat = await note(owner, world.general, "Pricing whisper", level_rank=0)
    audience = await audiences.create_audience(db, uuid.UUID(world.acme), [world.admin.id])
    await memory.set_audience(db, [uuid.UUID(chat["id"])], audience.id)
    await db.commit()

    # Titles that start with the text come first. A page is listed once, as a page:
    # its mirror in the memory is left out.
    assert [(row["target"], row["title"]) for row in await lookup(world.editor, "pric")] == [
        ("memory_item", "Pricing memo"),
        ("page", "Pricing handbook"),
        ("memory_item", "Old pricing"),
    ]
    assert [row["title"] for row in await lookup(world.viewer, "PRICING")] == ["Pricing memo"]
    assert {row["title"] for row in await lookup(world.admin, "pricing")} == {
        "Pricing memo",
        "Old pricing",
        "Pricing in secret",
        "Pricing whisper",
        "Pricing handbook",
        "Pricing secret page",
    }
    # The owner is not in the private conversation; the trash is never offered.
    assert {row["title"] for row in await lookup(owner, "pricing")} == {
        "Pricing memo",
        "Old pricing",
        "Pricing of layoffs",
        "Pricing in secret",
        "Pricing handbook",
        "Pricing board",
        "Pricing secret page",
    }


async def test_lookup_hides_what_the_caller_cannot_read(db: AsyncSession, world: World) -> None:
    owner = world.owner
    await note(owner, world.general, "Layoff plan", level_rank=30)
    await note(owner, world.secret, "Layoff in secret", level_rank=0)
    await create(owner, world.general, "Layoff minutes", level_rank=30)
    await create(owner, world.secret, "Layoff secret page", level_rank=0)
    chat = await note(owner, world.general, "Layoff chat", level_rank=0)
    audience = await audiences.create_audience(db, uuid.UUID(world.acme), [world.admin.id])
    await memory.set_audience(db, [uuid.UUID(chat["id"])], audience.id)
    await db.commit()

    for actor in (world.editor, world.viewer, world.outsider):
        assert await lookup(actor, "layoff") == []
        assert await lookup(actor, "layoff", project_id=world.secret) == []
        assert await lookup(actor, "layoff", workspace_id=world.acme) == []
    assert {row["title"] for row in await lookup(world.admin, "layoff")} == {
        "Layoff in secret",
        "Layoff secret page",
        "Layoff chat",
    }
    assert {row["title"] for row in await lookup(owner, "layoff")} == {
        "Layoff plan",
        "Layoff in secret",
        "Layoff minutes",
        "Layoff secret page",
    }


async def test_lookup_is_scoped_limited_and_safe_with_wildcards(
    db: AsyncSession, world: World
) -> None:
    owner = world.owner
    await note(owner, world.general, "100% done", level_rank=0)
    await note(owner, world.general, "Under_score", level_rank=0)
    await note(owner, world.general, "Plain title", level_rank=0)
    await create(owner, world.secret, "Plain page in secret", level_rank=0)
    for number in range(12):
        await note(owner, world.general, f"Many {number:02d}", level_rank=0)

    assert [row["title"] for row in await lookup(owner, "%")] == ["100% done"]
    assert [row["title"] for row in await lookup(owner, "_")] == ["Under_score"]
    assert len(await lookup(owner, "many")) == 10
    assert len(await lookup(owner, "many", limit=3)) == 3
    plain = await lookup(owner, "plain", workspace_id=world.acme)
    assert {row["title"] for row in plain} == {"Plain title", "Plain page in secret"}
    in_secret = await lookup(owner, "plain", project_id=world.secret)
    assert [row["title"] for row in in_secret] == ["Plain page in secret"]
    assert (in_secret[0]["target"], in_secret[0]["page_kind"]) == ("page", "doc")
    assert await lookup(owner, "plain", workspace_id=world.other) == []
    for params in ({"q": ""}, {}, {"q": "a", "limit": 99}, {"q": "a", "limit": 0}):
        assert (await owner.client.get("/references/lookup", params=params)).status_code == 422


async def test_lookup_requires_a_session(world: World, anonymous: AsyncClient) -> None:
    assert (await anonymous.get("/references/lookup", params={"q": "a"})).status_code == 401
    assert (await anonymous.get(f"/pages/{uuid.uuid4()}/references")).status_code == 401
    assert (await anonymous.get(f"/memory/items/{uuid.uuid4()}/backlinks")).status_code == 401
