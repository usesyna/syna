"""Moving pages to another project carries the files they show, with sources and facts."""

import asyncio
import uuid
from pathlib import Path

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import change_history
from syna.config import get_settings
from syna.db import SessionLocal
from syna.imports.models import Import, ImportAsset, ImportState
from syna.imports.plan import ImportFormat
from syna.memory import service as memory
from syna.memory.models import FactEvidence, FactOrigin, MemoryItem, MemoryKind, ReviewStatus
from syna.pages import dependencies, document, service
from syna.pages.models import Page, PageReference
from syna.storage.models import Attachment, AttachmentPurpose
from syna.workspaces.schemas import StayingFile

from .conftest import Actor, Api, World, wait_until_blocked
from .database_support import add_property, create_database, create_row
from .mcp_support import connect, ok
from .test_pages import create
from .test_project_files import files, paste, shows, upload
from .test_whiteboards_embedding import board, store


@pytest.fixture(autouse=True)
def storage_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "blobs"
    monkeypatch.setattr(get_settings(), "storage_dir", root)
    return root


async def move(actor: Actor, page_id: str, project_id: str, **body) -> dict:
    response = await actor.client.post(
        f"/pages/{page_id}/move", json={"project_id": project_id, "parent_id": None, **body}
    )
    assert response.status_code == 200, response.text
    return response.json()


async def where(db: AsyncSession, attachment_id: str) -> tuple[str, int]:
    row = (
        await db.execute(
            select(Attachment.project_id, Attachment.level_rank).where(
                Attachment.id == uuid.UUID(attachment_id)
            )
        )
    ).one()
    return str(row.project_id), row.level_rank


async def item(db: AsyncSession, item_id: str | uuid.UUID) -> MemoryItem | None:
    return await db.scalar(
        select(MemoryItem)
        .where(MemoryItem.id == uuid.UUID(str(item_id)))
        .execution_options(populate_existing=True)
    )


async def evidence(db: AsyncSession, fact_id: uuid.UUID) -> set[tuple[str, str]]:
    rows = await db.execute(
        select(FactEvidence.source_id, FactEvidence.project_id).where(
            FactEvidence.fact_id == fact_id
        )
    )
    return {(str(source), str(project)) for source, project in rows}


async def fact(db: AsyncSession, *source_ids: str) -> uuid.UUID:
    created = await memory.create_fact(
        db,
        None,
        body=f"Derived from {len(source_ids)}",
        evidence_ids=[uuid.UUID(i) for i in source_ids],
        origin=FactOrigin.AUTO,
    )
    await db.commit()
    return created.id


async def store_only(page_id: str, *blocks: dict) -> None:
    """Store a document as the realtime server does, without the pass that follows."""
    doc = document.load(None)
    document.replace_content(
        doc, {"type": "doc", "content": [{"type": "blockGroup", "content": list(blocks)}]}
    )
    plain, snapshot = document.derive(doc)
    async with SessionLocal() as session:
        await service.store_content(
            session,
            uuid.UUID(page_id),
            state=doc.get_update(),
            text=plain,
            snapshot=snapshot,
            editor_id=None,
        )
        await session.commit()


async def listed(actor: Actor, project_id: str) -> set[str]:
    return {entry["attachment_id"] for entry in (await files(actor, project_id))["files"]}


async def test_a_page_takes_its_files_with_their_sources_facts_and_evidence(
    api: Api, world: World, db: AsyncSession
) -> None:
    lab = (await api.create_project(world.owner, world.acme, "Lab"))["id"]
    [report] = await upload(world.owner.client, world.general, ("report.txt", b"numbers"))
    pasted = await paste(world.owner, world.general, "chart.png", b"png", "image/png")
    derived = await fact(db, report["item"]["id"])
    plan = await create(world.owner, world.general, "Plan", level_rank=0)
    await store(plan["id"], shows(report["attachment_id"]), shows(pasted["id"], "image"))

    moved = await move(world.owner, plan["id"], lab)

    assert moved["move_change"]["files_staying"] == []
    for attachment_id in (report["attachment_id"], pasted["id"]):
        assert (await where(db, attachment_id))[0] == lab
        status = (await world.owner.client.get(f"/attachments/{attachment_id}/content")).status_code
        assert status == 200
    assert await listed(world.owner, lab) == {report["attachment_id"], pasted["id"]}
    assert await listed(world.owner, world.general) == set()
    assert str((await item(db, report["item"]["id"])).project_id) == lab
    assert str((await item(db, derived)).project_id) == lab
    assert await evidence(db, derived) == {(report["item"]["id"], lab)}

    # Moving back restores the original placement.
    await move(world.owner, plan["id"], world.general)
    assert (await where(db, report["attachment_id"]))[0] == world.general
    assert (await where(db, pasted["id"]))[0] == world.general
    assert str((await item(db, derived)).project_id) == world.general
    assert await evidence(db, derived) == {(report["item"]["id"], world.general)}


async def test_a_subtree_takes_the_files_of_its_pages_also_in_the_trash(
    api: Api, world: World, db: AsyncSession
) -> None:
    lab = (await api.create_project(world.owner, world.acme, "Lab"))["id"]
    [one, two] = await upload(world.owner.client, world.general, ("a.txt", b"a"), ("b.txt", b"b"))
    root = await create(world.owner, world.general, "Root", level_rank=0)
    child = await create(world.owner, world.general, "Child", parent_id=root["id"], level_rank=0)
    gone = await create(world.owner, world.general, "Gone", parent_id=child["id"], level_rank=0)
    await store(child["id"], shows(one["attachment_id"]))
    await store(gone["id"], shows(two["attachment_id"]))
    trashed = await world.owner.client.delete(f"/pages/{gone['id']}")
    assert trashed.status_code in (200, 204), trashed.text

    await move(world.owner, root["id"], lab)

    assert [(await where(db, f["attachment_id"]))[0] for f in (one, two)] == [lab, lab]
    assert {str((await item(db, f["item"]["id"])).project_id) for f in (one, two)} == {lab}


async def test_a_file_shared_only_within_the_moved_subtree_goes_with_it(
    api: Api, world: World, db: AsyncSession
) -> None:
    lab = (await api.create_project(world.owner, world.acme, "Lab"))["id"]
    [shared, deep] = await upload(
        world.owner.client, world.general, ("shared.txt", b"s"), ("deep.txt", b"d")
    )
    derived = await fact(db, shared["item"]["id"], deep["item"]["id"])
    root = await create(world.owner, world.general, "Root", level_rank=0)
    left = await create(world.owner, world.general, "Left", parent_id=root["id"], level_rank=0)
    right = await create(world.owner, world.general, "Right", parent_id=root["id"], level_rank=0)
    leaf = await create(world.owner, world.general, "Leaf", parent_id=right["id"], level_rank=0)
    await store(left["id"], shows(shared["attachment_id"]))
    await store(right["id"], shows(shared["attachment_id"]))
    await store(leaf["id"], shows(deep["attachment_id"]))

    moved = await move(world.owner, root["id"], lab)

    assert moved["move_change"]["files_staying"] == []
    assert await listed(world.owner, lab) == {shared["attachment_id"], deep["attachment_id"]}
    assert await listed(world.owner, world.general) == set()
    for file in (shared, deep):
        assert (await where(db, file["attachment_id"]))[0] == lab
        assert str((await item(db, file["item"]["id"])).project_id) == lab
        opened = await world.owner.client.get(f"/attachments/{file['attachment_id']}/content")
        assert opened.status_code == 200
    assert str((await item(db, derived)).project_id) == lab
    assert await evidence(db, derived) == {
        (shared["item"]["id"], lab),
        (deep["item"]["id"], lab),
    }


async def test_a_file_another_page_uses_stays_and_is_named(
    api: Api, world: World, db: AsyncSession
) -> None:
    lab = (await api.create_project(world.owner, world.acme, "Lab"))["id"]
    [shared, own] = await upload(
        world.owner.client, world.general, ("shared.txt", b"s"), ("own.txt", b"o")
    )
    plan = await create(world.owner, world.general, "Plan", level_rank=0)
    other = await create(world.owner, world.general, "Other", level_rank=0)
    await store(plan["id"], shows(shared["attachment_id"]), shows(own["attachment_id"]))
    await store(other["id"], shows(shared["attachment_id"]))
    staying = [{"id": shared["attachment_id"], "name": "shared.txt", "reason": "used"}]

    preview = await move(world.owner, plan["id"], lab, dry_run=True)
    assert preview["applied"] is False
    assert preview["move_change"]["files_staying"] == staying
    assert (await where(db, own["attachment_id"]))[0] == world.general

    moved = await move(world.owner, plan["id"], lab)
    assert moved["move_change"]["files_staying"] == staying
    assert (await where(db, shared["attachment_id"]))[0] == world.general
    assert str((await item(db, shared["item"]["id"])).project_id) == world.general
    assert (await where(db, own["attachment_id"]))[0] == lab


async def test_a_file_that_stays_is_named_only_to_who_can_open_it(
    world: World, db: AsyncSession
) -> None:
    """The ids of the files that stay are in the pages; their names only for who opens them."""
    [plain, secret] = [
        await paste(world.owner, world.general, name, b"x", level_rank=str(level))
        for name, level in (("plan.txt", 0), ("salaries.txt", 30))
    ]
    staying = [
        StayingFile(id=uuid.UUID(file["id"]), name=file["file_name"], reason="used")
        for file in (plain, secret)
    ]
    for actor, names in (
        (world.owner, ["plan.txt", "salaries.txt"]),
        (world.admin, ["plan.txt", None]),
    ):
        named = await service._named_for(db, actor.principal, staying)
        assert [file.name for file in named] == names
        assert [file.id for file in named] == [file.id for file in staying]
        assert {file.reason for file in named} == {"used"}
    # In the trash it is not named, whatever its project and level.
    trashed = await world.owner.client.delete(f"/attachments/{plain['id']}")
    assert trashed.status_code == 204, trashed.text
    named = await service._named_for(db, world.owner.principal, staying)
    assert [file.name for file in named] == [None, "salaries.txt"]


async def test_a_file_shown_by_a_page_not_yet_indexed_stays(
    api: Api, world: World, db: AsyncSession
) -> None:
    lab = (await api.create_project(world.owner, world.acme, "Lab"))["id"]
    pasted = await paste(world.owner, world.general, "chart.png", b"png", "image/png")
    plan = await create(world.owner, world.general, "Plan", level_rank=0)
    other = await create(world.owner, world.general, "Other", level_rank=0)
    await store(plan["id"], shows(pasted["id"], "image"))
    # Stored, but not yet through the debounced pass that derives its references.
    await store_only(other["id"], shows(pasted["id"], "image"))

    moved = await move(world.owner, plan["id"], lab)

    assert [f["id"] for f in moved["move_change"]["files_staying"]] == [pasted["id"]]
    assert (await where(db, pasted["id"]))[0] == world.general


async def test_a_file_whose_source_is_part_of_a_tree_of_items_stays(
    api: Api, world: World, db: AsyncSession
) -> None:
    lab = (await api.create_project(world.owner, world.acme, "Lab"))["id"]
    [mail, attached] = await upload(
        world.owner.client, world.general, ("mail.txt", b"m"), ("attached.txt", b"a")
    )
    await db.execute(
        update(MemoryItem)
        .where(MemoryItem.id == uuid.UUID(attached["item"]["id"]))
        .values(parent_id=uuid.UUID(mail["item"]["id"]))
    )
    await db.commit()
    plan = await create(world.owner, world.general, "Plan", level_rank=0)
    await store(plan["id"], shows(mail["attachment_id"]), shows(attached["attachment_id"]))

    moved = await move(world.owner, plan["id"], lab)

    staying = moved["move_change"]["files_staying"]
    assert sorted(f["name"] for f in staying) == ["attached.txt", "mail.txt"]
    assert {(await where(db, f["attachment_id"]))[0] for f in (mail, attached)} == {world.general}


async def test_a_source_a_staying_fact_needs_stays_with_its_evidence_also_after_undo(
    api: Api, world: World, db: AsyncSession
) -> None:
    lab = (await api.create_project(world.owner, world.acme, "Lab"))["id"]
    [shared, kept] = await upload(
        world.owner.client, world.general, ("shared.txt", b"m"), ("kept.txt", b"k")
    )
    both = await fact(db, shared["item"]["id"], kept["item"]["id"])
    plan = await create(world.owner, world.general, "Plan", level_rank=0)
    await store(plan["id"], shows(shared["attachment_id"]))
    edges = {(shared["item"]["id"], world.general), (kept["item"]["id"], world.general)}

    moved = await move(world.owner, plan["id"], lab, remember=True)

    # The fact rests on evidence that stays: the source it shares stays too, with its file.
    assert moved["move_change"]["files_staying"] == [
        {"id": shared["attachment_id"], "name": "shared.txt", "reason": "used"}
    ]
    assert (await where(db, shared["attachment_id"]))[0] == world.general
    assert str((await item(db, shared["item"]["id"])).project_id) == world.general
    mixed = await item(db, both)
    assert str(mixed.project_id) == world.general
    assert mixed.evidence_lost is False
    assert await evidence(db, both) == edges

    undone = await world.owner.client.post(
        f"/pages/{plan['id']}/move", json={"parent_id": None, "undo_token": moved["undo_token"]}
    )
    assert undone.status_code == 200, undone.text
    assert undone.json()["project_id"] == world.general
    assert await evidence(db, both) == edges
    assert (await item(db, both)).evidence_lost is False


async def test_a_fact_resting_on_a_file_and_its_page_goes_with_both(
    api: Api, world: World, db: AsyncSession
) -> None:
    lab = (await api.create_project(world.owner, world.acme, "Lab"))["id"]
    [report] = await upload(world.owner.client, world.general, ("report.txt", b"r"))
    plan = await create(world.owner, world.general, "Plan", level_rank=0)
    await store(plan["id"], shows(report["attachment_id"]))
    mirror = await db.scalar(
        select(MemoryItem.id).where(
            MemoryItem.kind == MemoryKind.PAGE, MemoryItem.external_id == plan["id"]
        )
    )
    derived = await fact(db, report["item"]["id"], str(mirror))

    await move(world.owner, plan["id"], lab)

    moved = await item(db, derived)
    assert moved is not None
    assert str(moved.project_id) == lab
    assert moved.evidence_lost is False
    assert await evidence(db, derived) == {(report["item"]["id"], lab), (str(mirror), lab)}
    assert str((await item(db, mirror)).project_id) == lab


@pytest.mark.parametrize("held", ["shared", "pending"])
async def test_a_move_that_would_split_a_fact_from_its_page_is_refused(
    api: Api, world: World, db: AsyncSession, held: str
) -> None:
    [report] = await upload(world.owner.client, world.general, ("report.txt", b"r"), level_rank="0")
    plan = await create(world.owner, world.general, "Plan", level_rank=0)
    await store(plan["id"], shows(report["attachment_id"]))
    mirror = await db.scalar(
        select(MemoryItem.id).where(
            MemoryItem.kind == MemoryKind.PAGE, MemoryItem.external_id == plan["id"]
        )
    )
    derived = await fact(db, report["item"]["id"], str(mirror))
    if held == "shared":
        # Another page keeps the file, so its source stays.
        other = await create(world.owner, world.general, "Other", level_rank=0)
        await store(other["id"], shows(report["attachment_id"]))
    else:
        # More editors would review the pending fact, so it stays with the file it rests on.
        response = await world.owner.client.post(
            f"/projects/{world.secret}/members",
            json={"user_id": str(world.viewer.id), "role": "editor"},
        )
        assert response.status_code in (200, 201), response.text
        await db.execute(
            update(MemoryItem)
            .where(MemoryItem.id == derived)
            .values(review_status=ReviewStatus.PENDING, level_rank=0)
        )
        await db.commit()
    edges = {(report["item"]["id"], world.general), (str(mirror), world.general)}

    for body in ({"dry_run": True}, {}):
        refused = await world.owner.client.post(
            f"/pages/{plan['id']}/move",
            json={"project_id": world.secret, "parent_id": None, **body},
        )
        assert (refused.status_code, refused.json()["code"]) == (409, "page.move_splits_fact")

    kept = await item(db, derived)
    assert kept is not None
    assert (str(kept.project_id), kept.evidence_lost) == (world.general, False)
    assert await evidence(db, derived) == edges
    assert str((await item(db, mirror)).project_id) == world.general
    assert (await where(db, report["attachment_id"]))[0] == world.general
    page = await db.scalar(select(Page.project_id).where(Page.id == uuid.UUID(plan["id"])))
    assert str(page) == world.general


async def test_an_undo_that_would_split_a_fact_from_its_page_is_refused(
    api: Api, world: World, db: AsyncSession
) -> None:
    lab = (await api.create_project(world.owner, world.acme, "Lab"))["id"]
    [report] = await upload(world.owner.client, world.general, ("report.txt", b"r"), level_rank="0")
    plan = await create(world.owner, world.general, "Plan", level_rank=0)
    other = await create(world.owner, lab, "Other", level_rank=0)
    await store(plan["id"], shows(report["attachment_id"]))
    mirror = await db.scalar(
        select(MemoryItem.id).where(
            MemoryItem.kind == MemoryKind.PAGE, MemoryItem.external_id == plan["id"]
        )
    )
    derived = await fact(db, report["item"]["id"], str(mirror))
    moved = await move(world.owner, plan["id"], lab, remember=True)
    assert str((await item(db, derived)).project_id) == lab
    # A page of Lab shows the file since: it stays there, while the page would go back.
    await store(other["id"], shows(report["attachment_id"]))

    undone = await world.owner.client.post(
        f"/pages/{plan['id']}/move", json={"parent_id": None, "undo_token": moved["undo_token"]}
    )

    assert (undone.status_code, undone.json()["code"]) == (409, "page.move_splits_fact")
    kept = await item(db, derived)
    assert (str(kept.project_id), kept.evidence_lost) == (lab, False)
    assert await evidence(db, derived) == {(report["item"]["id"], lab), (str(mirror), lab)}
    page = await db.scalar(select(Page.project_id).where(Page.id == uuid.UUID(plan["id"])))
    assert str(page) == lab


async def test_a_fact_resting_only_on_a_page_without_files_goes_and_comes_back_with_it(
    api: Api, world: World, db: AsyncSession
) -> None:
    lab = (await api.create_project(world.owner, world.acme, "Lab"))["id"]
    plan = await create(world.owner, world.general, "Plan", level_rank=0)
    text = {
        "type": "blockContainer",
        "attrs": {"id": str(uuid.uuid4())},
        "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Numbers"}]}],
    }
    await store(plan["id"], text)
    mirror = await db.scalar(
        select(MemoryItem.id).where(
            MemoryItem.kind == MemoryKind.PAGE, MemoryItem.external_id == plan["id"]
        )
    )
    derived = await fact(db, str(mirror))

    moved = await move(world.owner, plan["id"], lab, remember=True)

    went = await item(db, derived)
    assert went is not None
    assert str(went.project_id) == lab
    assert went.evidence_lost is False
    assert await evidence(db, derived) == {(str(mirror), lab)}

    undone = await world.owner.client.post(
        f"/pages/{plan['id']}/move", json={"parent_id": None, "undo_token": moved["undo_token"]}
    )
    assert undone.status_code == 200, undone.text
    back = await item(db, derived)
    assert back is not None
    assert str(back.project_id) == world.general
    assert back.evidence_lost is False
    assert await evidence(db, derived) == {(str(mirror), world.general)}


async def test_a_fact_resting_only_on_a_nested_whiteboard_goes_with_it(
    api: Api, world: World, db: AsyncSession
) -> None:
    lab = (await api.create_project(world.owner, world.acme, "Lab"))["id"]
    root = await create(world.owner, world.general, "Root", level_rank=0)
    child = await create(world.owner, world.general, "Child", parent_id=root["id"], level_rank=0)
    sketch = await board(world.owner, world.general, "Sketch", parent_page_id=child["id"])
    mirror = await db.scalar(
        select(MemoryItem.id).where(
            MemoryItem.kind == MemoryKind.PAGE, MemoryItem.external_id == sketch["id"]
        )
    )
    assert mirror is not None
    derived = await fact(db, str(mirror))

    await move(world.owner, root["id"], lab)

    went = await item(db, derived)
    assert went is not None
    assert (str(went.project_id), went.evidence_lost) == (lab, False)
    assert await evidence(db, derived) == {(str(mirror), lab)}
    assert str((await item(db, mirror)).project_id) == lab


async def test_a_move_waits_for_its_pages_before_locking_the_facts_derived_from_them(
    api: Api, world: World, db: AsyncSession
) -> None:
    lab = (await api.create_project(world.owner, world.acme, "Lab"))["id"]
    plan = await create(world.owner, world.general, "Plan", level_rank=0)
    text = {
        "type": "blockContainer",
        "attrs": {"id": str(uuid.uuid4())},
        "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Numbers"}]}],
    }
    await store(plan["id"], text)
    mirror = await db.scalar(
        select(MemoryItem.id).where(
            MemoryItem.kind == MemoryKind.PAGE, MemoryItem.external_id == plan["id"]
        )
    )
    derived = await fact(db, str(mirror))

    async with SessionLocal() as refresh:
        # The refresh of the mirror holds the page, as it does before it locks the facts.
        await refresh.execute(
            select(Page.id).where(Page.id == uuid.UUID(plan["id"])).with_for_update()
        )
        moving = asyncio.create_task(
            world.owner.client.post(
                f"/pages/{plan['id']}/move", json={"project_id": lab, "parent_id": None}
            )
        )
        await wait_until_blocked(moving)
        # The move waits for the page without holding the fact the refresh locks next.
        await refresh.execute(
            select(MemoryItem.id).where(MemoryItem.id == derived).with_for_update(nowait=True)
        )
        await refresh.commit()
    moved = await moving

    assert moved.status_code == 200, moved.text
    went = await item(db, derived)
    assert went is not None
    assert str(went.project_id) == lab


@pytest.mark.parametrize("through", ["browser", "mcp"])
async def test_a_pending_fact_stays_when_more_editors_would_review_it(
    api: Api, world: World, db: AsyncSession, through: str
) -> None:
    # The viewer of General edits Secret: in its review inbox the fact would reach them.
    response = await world.owner.client.post(
        f"/projects/{world.secret}/members",
        json={"user_id": str(world.viewer.id), "role": "editor"},
    )
    assert response.status_code in (200, 201), response.text
    [report] = await upload(world.owner.client, world.general, ("report.txt", b"r"), level_rank="0")
    pending = await fact(db, report["item"]["id"])
    await db.execute(
        update(MemoryItem)
        .where(MemoryItem.id == pending)
        .values(review_status=ReviewStatus.PENDING, level_rank=0)
    )
    await db.commit()
    plan = await create(world.owner, world.general, "Plan", level_rank=0)
    await store(plan["id"], shows(report["attachment_id"]))
    staying = [{"id": report["attachment_id"], "name": "report.txt", "reason": "widening"}]

    preview = await move(world.owner, plan["id"], world.secret, dry_run=True)
    assert preview["move_change"]["files_staying"] == staying
    assert preview["move_change"]["widening"] is False
    if through == "mcp":
        _, created = await api.token(world.owner)
        async with connect(created["token"]) as client:
            moved = await ok(client, "move_page", id=plan["id"], project_id=world.secret)
        assert moved.data["files_staying"] == staying
    else:
        assert (await move(world.owner, plan["id"], world.secret))["move_change"][
            "files_staying"
        ] == staying

    assert str((await item(db, pending)).project_id) == world.general
    assert (await where(db, report["attachment_id"]))[0] == world.general
    inbox = await world.viewer.client.get(f"/memory/items/{pending}")
    assert inbox.status_code in (403, 404)


async def test_a_pending_fact_resting_also_outside_the_move_keeps_its_file_as_used(
    world: World, db: AsyncSession
) -> None:
    # More editors would review the fact in Secret, but its other evidence stays anyway.
    response = await world.owner.client.post(
        f"/projects/{world.secret}/members",
        json={"user_id": str(world.viewer.id), "role": "editor"},
    )
    assert response.status_code in (200, 201), response.text
    [report, other] = await upload(
        world.owner.client, world.general, ("report.txt", b"r"), ("other.txt", b"o"), level_rank="0"
    )
    pending = await fact(db, report["item"]["id"], other["item"]["id"])
    await db.execute(
        update(MemoryItem)
        .where(MemoryItem.id == pending)
        .values(review_status=ReviewStatus.PENDING, level_rank=0)
    )
    await db.commit()
    plan = await create(world.owner, world.general, "Plan", level_rank=0)
    await store(plan["id"], shows(report["attachment_id"]))

    preview = await move(world.owner, plan["id"], world.secret, dry_run=True)
    assert preview["move_change"]["files_staying"] == [
        {"id": report["attachment_id"], "name": "report.txt", "reason": "used"}
    ]


async def test_a_file_in_the_trash_stays_when_more_editors_would_see_it_there(
    api: Api, world: World, db: AsyncSession
) -> None:
    # The viewer of General edits Secret: in its trash the file would reach them.
    response = await world.owner.client.post(
        f"/projects/{world.secret}/members",
        json={"user_id": str(world.viewer.id), "role": "editor"},
    )
    assert response.status_code in (200, 201), response.text
    lab = (await api.create_project(world.owner, world.acme, "Lab"))["id"]
    kept = await paste(world.owner, world.general, "kept.png", b"k", "image/png", level_rank="0")
    gone = await paste(world.owner, world.general, "gone.png", b"g", "image/png", level_rank="0")
    plan = await create(world.owner, world.general, "Plan", level_rank=0)
    notes = await create(world.owner, world.general, "Notes", level_rank=0)
    await store(plan["id"], shows(kept["id"], "image"))
    await store(notes["id"], shows(gone["id"], "image"))
    for attachment in (kept, gone):
        trashed = await world.owner.client.delete(f"/attachments/{attachment['id']}")
        assert trashed.status_code == 204, trashed.text
    # In the trash: not named.
    staying = [{"id": kept["id"], "name": None, "reason": "widening"}]

    preview = await move(world.owner, plan["id"], world.secret, dry_run=True)
    assert preview["move_change"]["files_staying"] == staying
    moved = await move(world.owner, plan["id"], world.secret)
    assert moved["move_change"]["files_staying"] == staying

    assert (await where(db, kept["id"]))[0] == world.general
    in_trash = await files(world.viewer, world.secret, state="trash")
    assert kept["id"] not in {entry["attachment_id"] for entry in in_trash["files"]}
    # No editor gains it in Lab: the file in the trash goes with its page.
    assert (await move(world.owner, notes["id"], lab))["move_change"]["files_staying"] == []
    assert (await where(db, gone["id"]))[0] == lab


async def test_a_saved_answer_from_a_carried_source_is_withdrawn(
    api: Api, world: World, db: AsyncSession
) -> None:
    [report] = await upload(world.owner.client, world.general, ("report.txt", b"r"), level_rank="0")
    answer = await create(world.owner, world.general, "Answer", level_rank=0)
    await dependencies.record(
        db,
        uuid.UUID(world.acme),
        "page",
        uuid.UUID(answer["id"]),
        [uuid.UUID(report["item"]["id"])],
    )
    await db.commit()
    assert (await world.editor.client.get(f"/pages/{answer['id']}")).status_code == 200
    plan = await create(world.owner, world.general, "Plan", level_rank=0)
    await store(plan["id"], shows(report["attachment_id"]))

    await move(world.owner, plan["id"], world.secret)

    assert (await where(db, report["attachment_id"]))[0] == world.secret
    assert (await world.editor.client.get(f"/pages/{answer['id']}")).status_code in (403, 404)


async def test_a_fact_whose_recorded_inputs_the_target_cannot_read_blocks_the_move(
    api: Api, world: World, db: AsyncSession
) -> None:
    lab = (await api.create_project(world.owner, world.acme, "Lab"))["id"]
    [report] = await upload(world.owner.client, world.general, ("report.txt", b"r"), level_rank="0")
    derived = await fact(db, report["item"]["id"])
    hidden = await create(world.owner, world.secret, "Hidden", level_rank=0)
    await dependencies.record(
        db, uuid.UUID(world.acme), "memory_item", derived, [uuid.UUID(hidden["id"])]
    )
    await db.commit()
    plan = await create(world.owner, world.general, "Plan", level_rank=0)
    await store(plan["id"], shows(report["attachment_id"]))

    for body in ({"dry_run": True}, {}):
        response = await world.owner.client.post(
            f"/pages/{plan['id']}/move", json={"project_id": lab, "parent_id": None, **body}
        )
        assert response.status_code == 409, response.text
        assert response.json()["code"] == "content.source_audience"
    assert (await where(db, report["attachment_id"]))[0] == world.general
    assert str((await item(db, derived)).project_id) == world.general


async def test_files_in_the_cells_of_rows_go_with_their_database_and_stay_when_shared(
    api: Api, world: World, db: AsyncSession
) -> None:
    lab = (await api.create_project(world.owner, world.acme, "Lab"))["id"]
    [own, shared] = await upload(
        world.owner.client, world.general, ("own.txt", b"o"), ("shared.txt", b"s"), level_rank="0"
    )
    tasks = await create_database(world.owner, world.general, "Tasks", level_rank=0)
    cell = (await add_property(world.owner, tasks, "Files", "files"))["id"]
    await create_row(world.owner, tasks, "Only row", values={cell: [own["attachment_id"]]})
    other = await create_database(world.owner, world.general, "Other", level_rank=0)
    kept = (await add_property(world.owner, other, "Files", "files"))["id"]
    await create_row(world.owner, other, "Stays", values={kept: [shared["attachment_id"]]})
    plan = await create(world.owner, world.general, "Plan", level_rank=0)
    await store(plan["id"], shows(shared["attachment_id"]))

    await move(world.owner, tasks["id"], lab)
    moved = await move(world.owner, plan["id"], lab)

    assert (await where(db, own["attachment_id"]))[0] == lab
    assert moved["move_change"]["files_staying"] == [
        {"id": shared["attachment_id"], "name": "shared.txt", "reason": "used"}
    ]
    assert (await where(db, shared["attachment_id"]))[0] == world.general


async def test_a_file_a_staying_page_shows_or_cites_stays_whatever_its_references(
    api: Api, world: World, db: AsyncSession
) -> None:
    lab = (await api.create_project(world.owner, world.acme, "Lab"))["id"]
    [shown, cited] = await upload(
        world.owner.client, world.general, ("shown.txt", b"s"), ("cited.txt", b"c")
    )
    plan = await create(world.owner, world.general, "Plan", level_rank=0)
    other = await create(world.owner, world.general, "Other", level_rank=0)
    await store(plan["id"], shows(shown["attachment_id"]), shows(cited["attachment_id"]))
    citation = {
        "type": "blockContainer",
        "attrs": {"id": str(uuid.uuid4())},
        "content": [
            {
                "type": "paragraph",
                "content": [{"type": "memoryCitation", "attrs": {"itemId": cited["item"]["id"]}}],
            }
        ],
    }
    await store_only(other["id"], shows(shown["attachment_id"]), citation)
    # The pass that derives references ran meanwhile, or the page was cut at the cap: the
    # stored references miss both, and the page is no longer waiting for the pass.
    await db.execute(delete(PageReference).where(PageReference.page_id == uuid.UUID(other["id"])))
    await db.execute(
        update(Page).where(Page.id == uuid.UUID(other["id"])).values(memory_sync_requested_at=None)
    )
    await db.commit()

    moved = await move(world.owner, plan["id"], lab)

    assert sorted(f["name"] for f in moved["move_change"]["files_staying"]) == [
        "cited.txt",
        "shown.txt",
    ]
    for attachment in (shown, cited):
        assert (await where(db, attachment["attachment_id"]))[0] == world.general


async def test_undo_takes_back_only_the_files_the_move_brought(
    api: Api, world: World, db: AsyncSession
) -> None:
    lab = (await api.create_project(world.owner, world.acme, "Lab"))["id"]
    [theirs] = await upload(world.owner.client, lab, ("theirs.txt", b"t"), level_rank="0")
    [ours] = await upload(world.owner.client, world.general, ("ours.txt", b"o"), level_rank="0")
    plan = await create(world.owner, world.general, "Plan", level_rank=0)
    await store(plan["id"], shows(theirs["attachment_id"]), shows(ours["attachment_id"]))

    moved = await move(world.owner, plan["id"], lab, remember=True)
    assert (await where(db, ours["attachment_id"]))[0] == lab

    undone = await world.owner.client.post(
        f"/pages/{plan['id']}/move", json={"parent_id": None, "undo_token": moved["undo_token"]}
    )
    assert undone.status_code == 200, undone.text
    assert (await where(db, ours["attachment_id"]))[0] == world.general
    assert str((await item(db, ours["item"]["id"])).project_id) == world.general
    # The file of Lab the page linked to was not brought by the move: it stays in Lab.
    assert (await where(db, theirs["attachment_id"]))[0] == lab
    assert str((await item(db, theirs["item"]["id"])).project_id) == lab


async def test_undo_is_refused_once_a_file_the_move_brought_changed(
    api: Api, world: World, db: AsyncSession
) -> None:
    lab = (await api.create_project(world.owner, world.acme, "Lab"))["id"]
    [ours] = await upload(world.owner.client, world.general, ("ours.txt", b"o"), level_rank="0")
    plan = await create(world.owner, world.general, "Plan", level_rank=0)
    await store(plan["id"], shows(ours["attachment_id"]))
    moved = await move(world.owner, plan["id"], lab, remember=True)
    await db.execute(
        update(Attachment)
        .where(Attachment.id == uuid.UUID(ours["attachment_id"]))
        .values(file_name="renamed.txt")
    )
    await db.commit()

    undone = await world.owner.client.post(
        f"/pages/{plan['id']}/move", json={"parent_id": None, "undo_token": moved["undo_token"]}
    )

    assert undone.status_code == 409, undone.text
    assert undone.json()["code"] == "page.move_history_changed"
    assert (await where(db, ours["attachment_id"]))[0] == lab


async def test_undo_is_refused_when_a_file_it_takes_back_changes_while_it_waits(
    api: Api, world: World, db: AsyncSession
) -> None:
    lab = (await api.create_project(world.owner, world.acme, "Lab"))["id"]
    [ours] = await upload(world.owner.client, world.general, ("ours.txt", b"o"), level_rank="0")
    plan = await create(world.owner, world.general, "Plan", level_rank=0)
    await store(plan["id"], shows(ours["attachment_id"]))
    moved = await move(world.owner, plan["id"], lab, remember=True)

    async with SessionLocal() as other:
        # Another transaction trashes the file and holds it while the undo checks its receipt.
        await other.execute(
            update(Attachment)
            .where(Attachment.id == uuid.UUID(ours["attachment_id"]))
            .values(trashed_at=func.now())
        )
        undoing = asyncio.create_task(
            world.owner.client.post(
                f"/pages/{plan['id']}/move",
                json={"parent_id": None, "undo_token": moved["undo_token"]},
            )
        )
        await wait_until_blocked(undoing)
        await other.commit()
    undone = await undoing

    assert undone.status_code == 409, undone.text
    assert undone.json()["code"] == "page.move_history_changed"
    assert (await where(db, ours["attachment_id"]))[0] == lab
    assert str((await item(db, ours["item"]["id"])).project_id) == lab


async def imported(db: AsyncSession, world: World, page_id: str, attachment_id: str) -> None:
    """Make a file one an import stored for a page."""
    run = Import(
        workspace_id=uuid.UUID(world.acme),
        project_id=uuid.UUID(world.general),
        format=ImportFormat.NOTION,
        file_name="export.zip",
        size_bytes=1,
        sha256="0" * 64,
        level_rank=0,
        state=ImportState.DONE,
        analysis={},
    )
    db.add(run)
    await db.flush()
    db.add(
        ImportAsset(
            import_id=run.id,
            workspace_id=run.workspace_id,
            page_id=uuid.UUID(page_id),
            attachment_id=uuid.UUID(attachment_id),
        )
    )
    await db.execute(
        update(Attachment)
        .where(Attachment.id == uuid.UUID(attachment_id))
        .values(purpose=AttachmentPurpose.IMPORT_ASSET)
    )
    await db.commit()


async def test_imported_files_follow_the_move_decision_and_keep_their_level(
    api: Api, world: World, db: AsyncSession
) -> None:
    lab = (await api.create_project(world.owner, world.acme, "Lab"))["id"]
    shared = await paste(
        world.owner, world.general, "shared.png", b"s", "image/png", level_rank="0"
    )
    high = await paste(world.owner, world.general, "high.png", b"h", "image/png", level_rank="30")
    plan = await create(world.owner, world.general, "Plan", level_rank=0)
    other = await create(world.owner, world.general, "Other", level_rank=0)
    await store(plan["id"], shows(shared["id"], "image"), shows(high["id"], "image"))
    await store(other["id"], shows(shared["id"], "image"))
    await imported(db, world, plan["id"], shared["id"])
    await imported(db, world, plan["id"], high["id"])

    preview = await move(world.owner, plan["id"], lab, dry_run=True)
    assert preview["move_change"]["files_staying"] == [
        {"id": shared["id"], "name": "shared.png", "reason": "used"}
    ]
    await move(world.owner, plan["id"], lab)

    assert await where(db, shared["id"]) == (world.general, 0)
    assert await where(db, high["id"]) == (lab, 30)
    # The file that stayed no longer follows the page it was imported into.
    owner = await db.scalar(
        select(ImportAsset.page_id).where(ImportAsset.attachment_id == uuid.UUID(shared["id"]))
    )
    assert owner is None
    level = await world.owner.client.put(
        f"/pages/{plan['id']}/level", json={"level_rank": 20, "dry_run": False}
    )
    assert level.status_code == 200, level.text
    assert await where(db, shared["id"]) == (world.general, 0)

    # The file the move carried at 30 keeps it whatever then happens to its page: raised to
    # 20, trashed and restored, lowered to 10. A reader cleared to 20 never downloads it.
    async def kept_high() -> None:
        assert await where(db, high["id"]) == (lab, 30)
        download = await world.admin.client.get(f"/attachments/{high['id']}/content")
        assert download.status_code in (403, 404)

    await kept_high()
    trashed = await world.owner.client.delete(f"/pages/{plan['id']}")
    assert trashed.status_code in (200, 204), trashed.text
    restored = await world.owner.client.post(f"/pages/{plan['id']}/restore")
    assert restored.status_code == 200, restored.text
    await kept_high()
    lowered = await world.owner.client.put(
        f"/pages/{plan['id']}/level", json={"level_rank": 10, "confirm_lowering": True}
    )
    assert lowered.status_code == 200, lowered.text
    await kept_high()
    # Also once the page is raised up to the file: lowering it again leaves the file at 30.
    raised = await world.owner.client.put(
        f"/pages/{plan['id']}/level", json={"level_rank": 30, "dry_run": False}
    )
    assert raised.status_code == 200, raised.text
    await kept_high()
    lowered = await world.owner.client.put(
        f"/pages/{plan['id']}/level", json={"level_rank": 20, "confirm_lowering": True}
    )
    assert lowered.status_code == 200, lowered.text
    await kept_high()


async def test_an_imported_file_that_only_follows_its_page_is_lowered_with_it(
    api: Api, world: World, db: AsyncSession
) -> None:
    plan = await create(world.owner, world.general, "Plan", level_rank=0)
    shared = await paste(world.owner, world.general, "page.png", b"p", "image/png", level_rank="0")
    await store(plan["id"], shows(shared["id"], "image"))
    await imported(db, world, plan["id"], shared["id"])

    for rank, body in ((30, {"dry_run": False}), (20, {"confirm_lowering": True})):
        response = await world.owner.client.put(
            f"/pages/{plan['id']}/level", json={"level_rank": rank, **body}
        )
        assert response.status_code == 200, response.text
        assert await where(db, shared["id"]) == (world.general, rank)


async def test_files_are_raised_to_a_more_confidential_parent_and_never_lowered(
    api: Api, world: World, db: AsyncSession
) -> None:
    lab = (await api.create_project(world.owner, world.acme, "Lab"))["id"]
    [low] = await upload(world.owner.client, world.general, ("low.txt", b"l"), level_rank="0")
    [high] = await upload(world.owner.client, world.general, ("high.txt", b"h"), level_rank="30")
    derived = await fact(db, low["item"]["id"])
    parent = await create(world.owner, lab, "Vault", level_rank=20)
    plan = await create(world.owner, world.general, "Plan", level_rank=0)
    await store(plan["id"], shows(low["attachment_id"]), shows(high["attachment_id"]))

    response = await world.owner.client.post(
        f"/pages/{plan['id']}/move", json={"project_id": lab, "parent_id": parent["id"]}
    )
    assert response.status_code == 200, response.text

    assert await where(db, low["attachment_id"]) == (lab, 20)
    assert (await item(db, low["item"]["id"])).level_rank == 20
    assert (await item(db, derived)).level_rank == 20
    assert await where(db, high["attachment_id"]) == (lab, 30)
    assert (await item(db, high["item"]["id"])).level_rank == 30


async def test_the_mcp_move_names_the_files_that_stay(
    api: Api, world: World, db: AsyncSession
) -> None:
    lab = await api.create_project(world.owner, world.acme, "Lab")
    [shared] = await upload(world.owner.client, world.general, ("shared.txt", b"s"))
    plan = await create(world.owner, world.general, "Plan", level_rank=0)
    other = await create(world.owner, world.general, "Other", level_rank=0)
    await store(plan["id"], shows(shared["attachment_id"]))
    await store(other["id"], shows(shared["attachment_id"]))
    _, created = await api.token(world.owner)

    async with connect(created["token"]) as client:
        moved = await ok(client, "move_page", id=plan["id"], project_id=lab["id"])

    assert moved.data["files_staying"] == [
        {"id": shared["attachment_id"], "name": "shared.txt", "reason": "used"}
    ]
    general = (await api.default_project(world.owner, world.acme))["name"]
    assert f"1 file(s) stay in {general}" in moved.text
    assert "shared.txt" in moved.text
    assert (await where(db, shared["attachment_id"]))[0] == world.general


async def test_an_imported_file_keeps_its_level_under_a_less_confidential_parent(
    api: Api, world: World, db: AsyncSession
) -> None:
    lab = (await api.create_project(world.owner, world.acme, "Lab"))["id"]
    high = await paste(world.owner, world.general, "high.png", b"h", "image/png", level_rank="30")
    vault = await create(world.owner, lab, "Vault", level_rank=20)
    plan = await create(world.owner, world.general, "Plan", level_rank=0)
    await store(plan["id"], shows(high["id"], "image"))
    await imported(db, world, plan["id"], high["id"])

    response = await world.owner.client.post(
        f"/pages/{plan['id']}/move", json={"project_id": lab, "parent_id": vault["id"]}
    )
    assert response.status_code == 200, response.text

    # The move raises the page to 20, and the file it carried stays at 30.
    assert await where(db, high["id"]) == (lab, 30)
    download = await world.admin.client.get(f"/attachments/{high['id']}/content")
    assert download.status_code in (403, 404)


async def test_a_fact_that_would_expose_an_input_raised_by_the_move_blocks_it(
    api: Api, world: World, db: AsyncSession
) -> None:
    lab = (await api.create_project(world.owner, world.acme, "Lab"))["id"]
    [raised, report] = await upload(
        world.owner.client,
        world.general,
        ("raised.txt", b"a"),
        ("report.txt", b"b"),
        level_rank="0",
    )
    derived = await fact(db, report["item"]["id"])
    await dependencies.record(
        db, uuid.UUID(world.acme), "memory_item", derived, [uuid.UUID(raised["attachment_id"])]
    )
    await db.commit()
    plan = await create(world.owner, world.general, "Plan", level_rank=0)
    child = await create(world.owner, world.general, "Child", parent_id=plan["id"], level_rank=30)
    await store(plan["id"], shows(report["attachment_id"]))
    # The child takes the file to 30, where the fact, at 0, may no longer show it.
    await store(child["id"], shows(raised["attachment_id"]))

    for body in ({"dry_run": True}, {}):
        response = await world.owner.client.post(
            f"/pages/{plan['id']}/move", json={"project_id": lab, "parent_id": None, **body}
        )
        assert response.status_code == 409, response.text
        assert response.json()["code"] == "content.source_audience"
    assert await where(db, raised["attachment_id"]) == (world.general, 0)
    assert str((await item(db, derived)).project_id) == world.general


async def test_a_saved_page_moving_with_its_source_stays_and_one_left_behind_is_withdrawn(
    api: Api, world: World, db: AsyncSession
) -> None:
    lab = (await api.create_project(world.owner, world.acme, "Lab"))["id"]
    [report] = await upload(world.owner.client, world.general, ("report.txt", b"r"), level_rank="0")
    answer = await create(world.owner, world.general, "Answer", level_rank=0)
    child = await create(world.owner, world.general, "Child", parent_id=answer["id"], level_rank=0)
    behind = await create(world.owner, world.general, "Behind", level_rank=0)
    for saved in (answer, behind):
        await dependencies.record(
            db,
            uuid.UUID(world.acme),
            "page",
            uuid.UUID(saved["id"]),
            [uuid.UUID(report["item"]["id"])],
        )
    await db.commit()
    await store(answer["id"], shows(report["attachment_id"]))

    await move(world.owner, answer["id"], lab)

    assert (await where(db, report["attachment_id"]))[0] == lab
    assert (await world.editor.client.get(f"/pages/{answer['id']}")).status_code == 200
    moved_child = await world.editor.client.get(f"/pages/{child['id']}")
    assert moved_child.status_code == 200, moved_child.text
    assert moved_child.json()["parent_id"] == answer["id"]
    assert (await world.editor.client.get(f"/pages/{behind['id']}")).status_code in (403, 404)


async def test_a_saved_page_moves_with_its_source_between_private_projects(
    api: Api, world: World, db: AsyncSession
) -> None:
    vault = (await api.create_project(world.owner, world.acme, "Vault", visibility="private"))["id"]
    [report] = await upload(world.owner.client, world.secret, ("report.txt", b"r"), level_rank="0")
    answer = await create(world.owner, world.secret, "Answer", level_rank=0)
    await dependencies.record(
        db,
        uuid.UUID(world.acme),
        "page",
        uuid.UUID(answer["id"]),
        [uuid.UUID(report["item"]["id"])],
    )
    await db.commit()
    await store(answer["id"], shows(report["attachment_id"]))

    # The source is judged in Vault, where it goes with the page, not in Secret.
    preview = await move(world.owner, answer["id"], vault, dry_run=True)
    assert preview["move_change"]["files_staying"] == []
    await move(world.owner, answer["id"], vault)

    assert (await where(db, report["attachment_id"]))[0] == vault
    assert str((await item(db, report["item"]["id"])).project_id) == vault
    closed = await db.scalar(
        select(Page.audience_id)
        .where(Page.id == uuid.UUID(answer["id"]))
        .execution_options(populate_existing=True)
    )
    assert closed is None


async def test_a_child_saved_from_its_page_stays_open_when_the_move_raises_both(
    api: Api, world: World, db: AsyncSession
) -> None:
    lab = (await api.create_project(world.owner, world.acme, "Lab"))["id"]
    vault = await create(world.owner, lab, "Vault", level_rank=20)
    plan = await create(world.owner, world.general, "Plan", level_rank=0)
    child = await create(world.owner, world.general, "Child", parent_id=plan["id"], level_rank=0)
    behind = await create(world.owner, world.general, "Behind", level_rank=0)
    for saved in (child, behind):
        await dependencies.record(
            db, uuid.UUID(world.acme), "page", uuid.UUID(saved["id"]), [uuid.UUID(plan["id"])]
        )
    await db.commit()

    response = await world.owner.client.post(
        f"/pages/{plan['id']}/move", json={"project_id": lab, "parent_id": vault["id"]}
    )
    assert response.status_code == 200, response.text

    # The child went along with its input, both raised to 20: the raise does not close it.
    moved_child = await world.admin.client.get(f"/pages/{child['id']}")
    assert moved_child.status_code == 200, moved_child.text
    assert moved_child.json()["parent_id"] == plan["id"]
    assert moved_child.json()["level_rank"] == 20
    closed = await db.scalar(
        select(Page.audience_id)
        .where(Page.id == uuid.UUID(behind["id"]))
        .execution_options(populate_existing=True)
    )
    assert closed is not None


async def test_two_remembered_moves_of_a_page_with_a_file_undo_one_after_the_other(
    api: Api, world: World, db: AsyncSession
) -> None:
    lab = (await api.create_project(world.owner, world.acme, "Lab"))["id"]
    archive = (await api.create_project(world.owner, world.acme, "Archive"))["id"]
    [ours] = await upload(world.owner.client, world.general, ("ours.txt", b"o"), level_rank="0")
    plan = await create(world.owner, world.general, "Plan", level_rank=0)
    await store(plan["id"], shows(ours["attachment_id"]))

    first = await move(world.owner, plan["id"], lab, remember=True)
    second = await move(world.owner, plan["id"], archive, remember=True)
    assert (await where(db, ours["attachment_id"]))[0] == archive

    url = f"/pages/{plan['id']}/move"
    back = await world.owner.client.post(
        url, json={"parent_id": None, "undo_token": second["undo_token"]}
    )
    assert back.status_code == 200, back.text
    assert (await where(db, ours["attachment_id"]))[0] == lab
    again = await world.owner.client.post(
        url,
        json={"parent_id": None, "undo_token": first["undo_token"]},
        headers={change_history.REPLAY_HEADER: back.json()["undo_replay"]},
    )
    assert again.status_code == 200, again.text
    assert again.json()["project_id"] == world.general
    assert (await where(db, ours["attachment_id"]))[0] == world.general


async def test_the_undo_token_stays_short_however_much_a_move_carries(
    api: Api, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    lab = (await api.create_project(world.owner, world.acme, "Lab"))["id"]
    [ours] = await upload(world.owner.client, world.general, ("ours.txt", b"o"), level_rank="0")
    plan = await create(world.owner, world.general, "Plan", level_rank=0)
    await store(plan["id"], shows(ours["attachment_id"]))
    many = {uuid.uuid4(): 0 for _ in range(5100)}
    real = service._carried_files
    taken_back = []

    async def carrying_many(*args, **kwargs):
        carried = await real(*args, **kwargs)
        if kwargs["only_items"] is None:
            carried.items.update(many)
        else:
            taken_back.append(set(kwargs["only_items"]))
        return carried

    monkeypatch.setattr(service, "_carried_files", carrying_many)

    moved = await move(world.owner, plan["id"], lab, remember=True)
    assert len(moved["undo_token"]) <= 2048
    assert (await where(db, ours["attachment_id"]))[0] == lab

    undone = await world.owner.client.post(
        f"/pages/{plan['id']}/move", json={"parent_id": None, "undo_token": moved["undo_token"]}
    )
    assert undone.status_code == 200, undone.text
    assert (await where(db, ours["attachment_id"]))[0] == world.general
    assert taken_back == [{uuid.UUID(ours["item"]["id"]), *many}]


def test_a_files_cell_that_is_not_a_list_holds_no_file() -> None:
    files = {"id": "photos", "type": "files"}
    kept = uuid.uuid4()
    assert service._files_in({"photos": 5}, [files]) == set()
    assert service._files_in({"photos": [str(kept), "x"]}, [files]) == {kept}
