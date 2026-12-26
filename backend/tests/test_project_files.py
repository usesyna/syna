"""The files of a project: upload batches, usage in pages, lenses, trash and restore."""

import asyncio
import uuid
from pathlib import Path

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.config import get_settings
from syna.db import engine
from syna.errors import ApiError
from syna.memory.models import MemoryItem
from syna.pages import references
from syna.pages import tasks as page_tasks
from syna.pages.models import Page, PageReference, ReferenceTarget
from syna.pages.realtime import rooms
from syna.storage import service as storage
from syna.storage.models import Attachment

from .conftest import Actor, Api, World
from .test_pages import create
from .test_whiteboards_embedding import page, paragraph, store


@pytest.fixture(autouse=True)
def storage_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "blobs"
    monkeypatch.setattr(get_settings(), "storage_dir", root)
    return root


async def upload(
    client, project_id: str, *files: tuple[str, bytes], expect: int = 201, **data: str
) -> list[dict]:
    response = await client.post(
        f"/projects/{project_id}/files",
        files=[("files", (name, content, "text/plain")) for name, content in files],
        data=data,
    )
    assert response.status_code == expect, response.text
    return response.json()


async def paste(
    actor: Actor, project_id: str, name: str, content: bytes, kind: str = "text/plain", **data: str
) -> dict:
    response = await actor.client.post(
        f"/projects/{project_id}/attachments",
        files={"file": (name, content, kind)},
        data=data,
    )
    assert response.status_code == 201, response.text
    return response.json()


async def batch_of(db: AsyncSession, attachment_id: str) -> uuid.UUID | None:
    return await db.scalar(
        select(Attachment.upload_batch_id).where(Attachment.id == uuid.UUID(attachment_id))
    )


def shows(attachment_id: str, block: str = "file") -> dict:
    """The block the editor writes for a file of the page."""
    return {
        "type": "blockContainer",
        "attrs": {"id": str(uuid.uuid4())},
        "content": [
            {"type": block, "attrs": {"url": f"/api/v1/attachments/{attachment_id}/content"}}
        ],
    }


# --- Upload batches ---------------------------------------------------------


async def test_uploads_of_one_uploader_within_ninety_seconds_form_one_batch(
    api: Api, world: World, db: AsyncSession
) -> None:
    first = await upload(world.editor.client, world.general, ("a.txt", b"a"), ("b.txt", b"b"))
    second = await upload(world.editor.client, world.general, ("c.txt", b"c"))
    pasted = await paste(world.editor, world.general, "d.txt", b"d")
    agent, created = await api.token(world.editor)
    by_agent = await upload(agent, world.general, ("e.txt", b"e"))

    batch = await batch_of(db, first[0]["attachment_id"])
    assert batch is not None
    for attachment_id in (first[1]["attachment_id"], second[0]["attachment_id"], pasted["id"]):
        assert await batch_of(db, attachment_id) == batch
    stored = await db.get_one(Attachment, uuid.UUID(by_agent[0]["attachment_id"]))
    assert stored.upload_batch_id not in (None, batch)
    assert str(stored.created_by_token_id) == created["id"]

    await db.execute(text("UPDATE attachments SET created_at = now() - interval '91 seconds'"))
    await db.commit()
    later = await upload(world.editor.client, world.general, ("f.txt", b"f"))
    assert await batch_of(db, later[0]["attachment_id"]) not in (None, batch)


async def test_a_client_batch_id_groups_requests_of_its_uploader_only(
    api: Api, world: World, db: AsyncSession
) -> None:
    chosen = str(uuid.uuid4())
    one = await upload(world.editor.client, world.general, ("a.txt", b"a"), upload_batch_id=chosen)
    await db.execute(text("UPDATE attachments SET created_at = now() - interval '1 hour'"))
    await db.commit()
    two = await upload(world.editor.client, world.general, ("b.txt", b"b"), upload_batch_id=chosen)
    batch = await batch_of(db, one[0]["attachment_id"])
    assert batch is not None
    assert str(batch) != chosen
    assert await batch_of(db, two[0]["attachment_id"]) == batch
    # Not joined by the next upload without the key, even within 90 seconds.
    [later] = await upload(world.editor.client, world.general, ("c.txt", b"c"))
    assert await batch_of(db, later["attachment_id"]) != batch

    # The same key is another batch for another uploader or project, and is never refused:
    # whether it was used in a project out of reach shows nowhere.
    ops = (await api.create_project(world.owner, world.acme, "Ops"))["id"]
    agent, _ = await api.token(world.editor)
    others = set()
    for client, project in (
        (world.admin.client, world.general),
        (world.editor.client, ops),
        (agent, world.general),
    ):
        [created] = await upload(client, project, ("d.txt", b"d"), upload_batch_id=chosen)
        others.add(await batch_of(db, created["attachment_id"]))
    assert len(others) == 3
    assert batch not in others

    listed = (await files(world.editor, world.general, sort="name", order="asc"))["files"]
    shown = {entry["name"]: entry["batch_id"] for entry in listed}
    assert shown["a.txt"] == shown["b.txt"] != shown["c.txt"]
    ids = {str(i) for i in await db.scalars(select(Attachment.upload_batch_id))} | {
        str(i) for i in await db.scalars(select(Attachment.id))
    }
    assert not ids & set(shown.values())


async def test_concurrent_first_uploads_of_one_uploader_share_a_batch(
    world: World, db: AsyncSession
) -> None:
    created = await asyncio.gather(
        *(upload(world.editor.client, world.general, (f"{n}.txt", b"x")) for n in range(4))
    )
    batches = {await batch_of(db, entry["attachment_id"]) for [entry] in created}
    assert len(batches) == 1
    assert None not in batches


async def test_a_file_the_reader_cannot_read_never_joins_two_batches(
    world: World, db: AsyncSession
) -> None:
    ids = {}
    for name, level in (("first.txt", "10"), ("hidden.txt", "20"), ("last.txt", "10")):
        [created] = await upload(world.admin.client, world.general, (name, b"x"), level_rank=level)
        ids[name] = created["attachment_id"]
    for name, seconds in (("first.txt", 140), ("hidden.txt", 70), ("last.txt", 0)):
        await db.execute(
            text(
                "UPDATE attachments SET created_at = now() - make_interval(secs => :seconds) "
                "WHERE id = :id"
            ),
            {"seconds": seconds, "id": ids[name]},
        )
    await db.commit()
    assert len({await batch_of(db, attachment_id) for attachment_id in ids.values()}) == 1

    async def batches(actor: Actor) -> list[list[str]]:
        response = await actor.client.get(f"/projects/{world.general}/files/batches")
        assert response.status_code == 200, response.text
        return [[f["name"] for f in batch["files"]] for batch in response.json()["batches"]]

    assert await batches(world.admin) == [["first.txt", "hidden.txt", "last.txt"]]
    # As if the hidden file had never been uploaded: the two are 140 seconds apart.
    assert await batches(world.editor) == [["last.txt"], ["first.txt"]]


async def test_a_file_the_reader_cannot_read_never_splits_a_batch(
    world: World, db: AsyncSession
) -> None:
    """A hidden file with a batch of its own (an imported file moved in with its page)
    took the next upload into its batch: the reader still sees the two uploads together."""
    ids = {}
    for name, level in (("first.txt", "10"), ("hidden.txt", "20"), ("last.txt", "10")):
        [created] = await upload(world.admin.client, world.general, (name, b"x"), level_rank=level)
        ids[name] = created["attachment_id"]
    moved_in = uuid.uuid4()
    for name, seconds, batch in (
        ("first.txt", 60, None),
        ("hidden.txt", 30, moved_in),
        ("last.txt", 0, moved_in),
    ):
        await db.execute(
            text(
                "UPDATE attachments SET created_at = now() - make_interval(secs => :seconds), "
                "upload_batch_id = coalesce(:batch, upload_batch_id) WHERE id = :id"
            ),
            {"seconds": seconds, "batch": batch, "id": ids[name]},
        )
    await db.commit()

    response = await world.editor.client.get(f"/projects/{world.general}/files/batches")
    assert response.status_code == 200, response.text
    shown = [[f["name"] for f in batch["files"]] for batch in response.json()["batches"]]
    assert shown == [["first.txt", "last.txt"]]


# --- Usage in pages ---------------------------------------------------------


async def test_pages_refer_to_the_files_they_show_and_link_back_per_reader(
    world: World, db: AsyncSession
) -> None:
    pasted = await paste(world.editor, world.general, "shot.png", b"png")
    [uploaded] = await upload(world.editor.client, world.general, ("notes.txt", b"notes"))
    open_page = await page(world.editor, world.general, "Release", level_rank=10)
    board = await page(world.owner, world.general, "Board minutes", level_rank=20)
    await store(
        open_page["id"],
        paragraph("Screens"),
        shows(pasted["id"], "image"),
        shows(uploaded["attachment_id"]),
    )
    await store(board["id"], shows(pasted["id"]))

    stored = await db.scalars(
        select(PageReference.target_id).where(
            PageReference.page_id == uuid.UUID(open_page["id"]),
            PageReference.target_type == ReferenceTarget.ATTACHMENT,
        )
    )
    assert {str(i) for i in stored} == {pasted["id"], uploaded["attachment_id"]}

    attachment = await db.get_one(Attachment, uuid.UUID(pasted["id"]))
    item = await db.get_one(MemoryItem, uuid.UUID(uploaded["item"]["id"]))
    for reader, titles in (
        (world.editor, ["Release"]),
        (world.admin, ["Board minutes", "Release"]),
    ):
        found = await references.backlinks_of(db, reader.principal, attachment)
        assert sorted(p.title for p in found) == titles
        found = await references.backlinks_of(db, reader.principal, item)
        assert [p.title for p in found] == ["Release"]
    assert await references.backlinks_of(db, world.outsider.principal, attachment) == []


# --- Listing ----------------------------------------------------------------


async def files(actor: Actor, project_id: str, expect: int = 200, **params) -> dict:
    response = await actor.client.get(f"/projects/{project_id}/files", params=params)
    assert response.status_code == expect, response.text
    return response.json()


def by_name(listed: dict) -> dict[str, dict]:
    return {entry["name"]: entry for entry in listed["files"]}


async def test_files_are_listed_with_their_usage_twins_and_filters(
    api: Api, world: World, db: AsyncSession
) -> None:
    pixels = b"\x89PNG\r\n\x1a\nsame pixels"
    pasted = await paste(world.editor, world.general, "shot.png", pixels, "image/png")
    await upload(world.editor.client, world.general, ("notes.txt", b"notes"))
    [copy] = await upload(world.editor.client, world.general, ("shot copy.png", pixels))
    agent, created = await api.token(world.editor)
    [by_agent] = await upload(agent, world.general, ("report.pdf", b"%PDF-1.4 report"))
    host = await page(world.editor, world.general, "Release notes", level_rank=10)
    await store(host["id"], shows(pasted["id"], "image"))
    # A cover is not a file of the project.
    cover = await world.editor.client.post(
        f"/pages/{host['id']}/cover", files={"file": ("c.png", b"\x89PNG\r\n\x1a\nc", "image/png")}
    )
    assert cover.status_code == 200, cover.text

    listed = by_name(await files(world.editor, world.general))
    assert set(listed) == {"shot.png", "notes.txt", "shot copy.png", "report.pdf"}
    shot = listed["shot.png"]
    assert (shot["id"], shot["kind"], shot["origin"], shot["item_id"]) == (
        pasted["id"],
        "page",
        "page",
        None,
    )
    assert shot["used_in"] == {"count": 1, "first": {"id": host["id"], "title": "Release notes"}}
    assert (shot["twins"], shot["copy_of"], shot["type_group"]) == (2, None, "image")
    duplicate = listed["shot copy.png"]
    assert (duplicate["id"], duplicate["kind"], duplicate["origin"]) == (
        copy["item"]["id"],
        "upload",
        "upload",
    )
    assert duplicate["copy_of"] == {"id": pasted["id"], "name": "shot.png"}
    assert duplicate["used_in"] == {"count": 0, "first": None}
    assert duplicate["extraction"]["state"] == "queued"
    assert listed["notes.txt"]["uploader"] == {
        "key": f"u:{world.editor.id}",
        "kind": "person",
        "user_id": str(world.editor.id),
        "name": "Editor",
        "client_name": None,
        "owner_name": None,
    }
    assert listed["report.pdf"]["uploader"]["key"] == f"t:{created['id']}"
    assert listed["report.pdf"]["uploader"]["kind"] == "agent"
    assert listed["report.pdf"]["type_group"] == "pdf"

    async def names(**params) -> set[str]:
        return set(by_name(await files(world.editor, world.general, **params)))

    assert await names(lens="used") == {"shot.png"}
    assert await names(lens="copies") == {"shot copy.png"}
    assert await names(lens="unused") == {"notes.txt", "report.pdf"}
    assert await names(lens="duplicates") == {"shot.png", "shot copy.png"}
    assert await names(type=["image"]) == {"shot.png", "shot copy.png"}
    assert await names(type=["pdf", "doc"]) == {"report.pdf", "notes.txt"}
    assert await names(origin="page") == {"shot.png"}
    assert await names(q="SHOT") == {"shot.png", "shot copy.png"}
    assert await names(agent="true") == {"report.pdf"}
    assert await names(uploader=f"t:{created['id']}") == {"report.pdf"}
    assert await names(uploader=f"u:{world.editor.id}") == {
        "shot.png",
        "notes.txt",
        "shot copy.png",
    }
    assert await names(batch_id=duplicate["batch_id"]) == {"shot.png", "notes.txt", "shot copy.png"}
    await db.execute(
        text("UPDATE attachments SET purpose = 'import_asset' WHERE id = :id"), {"id": pasted["id"]}
    )
    await db.execute(
        text("UPDATE attachments SET size_bytes = 11 * 1024 * 1024 WHERE id = :id"),
        {"id": by_agent["attachment_id"]},
    )
    await db.commit()
    assert await names(origin="import") == {"shot.png"}
    assert await names(origin=["upload", "page"]) == {"notes.txt", "shot copy.png", "report.pdf"}
    assert await names(lens="large") == {"report.pdf"}
    assert by_name(await files(world.editor, world.general))["shot.png"]["origin"] == "import"


async def test_a_reader_sees_no_twin_usage_or_file_beyond_their_clearance(
    world: World, db: AsyncSession
) -> None:
    [mine] = await upload(world.editor.client, world.general, ("plan.txt", b"the plan"))
    [hidden] = await upload(
        world.admin.client, world.general, ("plan (2).txt", b"the plan"), level_rank=20
    )
    board = await page(world.admin, world.general, "Board", level_rank=20)
    await store(board["id"], shows(mine["attachment_id"]))

    seen = await files(world.editor, world.general)
    assert [entry["name"] for entry in seen["files"]] == ["plan.txt"]
    [entry] = seen["files"]
    assert (entry["twins"], entry["copy_of"]) == (1, None)
    assert entry["used_in"] == {"count": 0, "first": None}
    assert (await files(world.editor, world.general, lens="copies"))["files"] == []
    assert len((await files(world.editor, world.general, lens="unused"))["files"]) == 1

    everything = by_name(await files(world.admin, world.general))
    assert everything["plan.txt"]["twins"] == 2
    assert everything["plan.txt"]["used_in"]["count"] == 1
    assert everything["plan (2).txt"]["copy_of"] == {"id": mine["item"]["id"], "name": "plan.txt"}
    assert hidden["item"]["id"] not in {e["id"] for e in seen["files"]}
    assert (await files(world.outsider, world.general, expect=404))["code"]


async def test_files_are_paged_by_the_sort_and_the_trash_is_for_editors(world: World) -> None:
    for name in ("b.txt", "a.txt", "c.txt"):
        await upload(world.editor.client, world.general, (name, name.encode()), level_rank="0")

    params = {"sort": "name", "order": "asc", "limit": 2}
    first = await files(world.viewer, world.general, **params)
    cursor = first["next_cursor"]
    rest = await files(world.viewer, world.general, **params, cursor=cursor)
    assert [e["name"] for e in first["files"] + rest["files"]] == ["a.txt", "b.txt", "c.txt"]
    assert rest["next_cursor"] is None
    forged = await files(world.viewer, world.general, expect=422, sort="size", cursor=cursor)
    newest, after = [], None
    for _ in range(3):
        listed = await files(
            world.viewer, world.general, limit=1, **({"cursor": after} if after else {})
        )
        newest += [entry["name"] for entry in listed["files"]]
        after = listed["next_cursor"]
    assert (newest, after) == (["c.txt", "a.txt", "b.txt"], None)
    assert forged["code"] == "feed.cursor"

    refused = await files(world.viewer, world.general, expect=403, state="trash")
    assert refused["code"] == "permission.role_required"
    first = by_name(await files(world.editor, world.general))["a.txt"]
    deleted = await world.editor.client.delete(f"/memory/items/{first['id']}")
    assert deleted.status_code == 204
    trashed = await files(world.editor, world.general, state="trash")
    assert [entry["name"] for entry in trashed["files"]] == ["a.txt"]
    assert trashed["files"][0]["purge_at"] is not None
    assert "a.txt" not in by_name(await files(world.editor, world.general))


async def test_a_second_upload_of_the_same_files_is_a_duplicate_batch(
    world: World, db: AsyncSession
) -> None:
    contents = [(f"screen-{n}.png", b"\x89PNG\r\n\x1a\n" + bytes([n])) for n in range(3)]
    first = await upload(world.editor.client, world.general, *contents)
    qa = await page(world.editor, world.general, "QA release 2.4", level_rank=10)
    await store(qa["id"], *(shows(entry["attachment_id"], "image") for entry in first))
    await db.execute(text("UPDATE attachments SET created_at = created_at - interval '2 minutes'"))
    await db.commit()
    second = await upload(world.editor.client, world.general, *contents)
    # A confidential copy by someone else changes nothing for the editor.
    await upload(world.admin.client, world.general, contents[0], level_rank="20")

    response = await world.editor.client.get(f"/projects/{world.general}/files/batches")
    assert response.status_code == 200, response.text
    newest, oldest = response.json()["batches"]
    assert response.json()["next_cursor"] is None
    original = oldest["id"]
    assert {f["batch_id"] for f in oldest["files"]} == {original}
    assert (oldest["file_count"], oldest["used_count"], oldest["duplicate_of"]) == (3, 3, None)
    assert oldest["used_summary_page"] == {"id": qa["id"], "title": "QA release 2.4"}
    assert {f["attachment_id"] for f in newest["files"]} == {e["attachment_id"] for e in second}
    assert (newest["file_count"], newest["used_count"], newest["more"]) == (3, 0, False)
    assert newest["duplicate_of"]["id"] == original
    assert newest["duplicate_of"]["page"] == {"id": qa["id"], "title": "QA release 2.4"}
    assert newest["uploader"]["key"] == f"u:{world.editor.id}"
    assert [f["name"] for f in newest["files"]] == [name for name, _ in contents]
    assert all(f["copy_of"] for f in newest["files"])

    copies = await world.editor.client.get(
        f"/projects/{world.general}/files/batches", params={"lens": "copies"}
    )
    assert [b["id"] for b in copies.json()["batches"]] == [newest["id"]]
    paged = await world.editor.client.get(
        f"/projects/{world.general}/files/batches", params={"limit": 1}
    )
    assert [b["id"] for b in paged.json()["batches"]] == [newest["id"]]
    rest = await world.editor.client.get(
        f"/projects/{world.general}/files/batches",
        params={"limit": 1, "cursor": paged.json()["next_cursor"]},
    )
    assert [b["id"] for b in rest.json()["batches"]] == [oldest["id"]]

    everything = await world.admin.client.get(f"/projects/{world.general}/files/batches")
    assert len(everything.json()["batches"]) == 3
    viewer = await world.viewer.client.get(f"/projects/{world.general}/files/batches")
    assert viewer.json() == {"batches": [], "next_cursor": None}


async def test_a_batch_is_a_duplicate_only_of_an_earlier_batch_whatever_the_filters(
    world: World, db: AsyncSession
) -> None:
    async def batches(**params) -> dict[str, dict]:
        response = await world.editor.client.get(
            f"/projects/{world.general}/files/batches", params=params
        )
        assert response.status_code == 200, response.text
        return {b["files"][0]["name"]: b for b in response.json()["batches"]}

    await upload(world.editor.client, world.general, ("kept.txt", b"kept"))
    await db.execute(text("UPDATE attachments SET created_at = created_at - interval '1 hour'"))
    await db.commit()
    # A copy and a new file: the batch is not a duplicate, also when only its copy is shown.
    await upload(world.editor.client, world.general, ("kept (1).txt", b"kept"), ("new.txt", b"n"))
    for params in ({}, {"lens": "copies"}):
        assert (await batches(**params))["kept (1).txt"]["duplicate_of"] is None
    copies = await batches(lens="copies")
    assert [f["name"] for f in copies["kept (1).txt"]["files"]] == ["kept (1).txt"]
    assert copies["kept (1).txt"]["file_count"] == 1

    # The earlier batch is all copies of a file kept because a page shows it, uploaded later:
    # it is no duplicate of that later batch.
    await db.execute(text("UPDATE attachments SET created_at = created_at - interval '1 hour'"))
    await db.commit()
    [used] = await upload(world.editor.client, world.general, ("kept (2).txt", b"kept"))
    shown = await page(world.editor, world.general, "Uses it", level_rank=10)
    await store(shown["id"], shows(used["attachment_id"]))
    listed = await batches()
    assert listed["kept (2).txt"]["duplicate_of"] is None
    assert listed["kept.txt"]["duplicate_of"] is None


# --- Summary and detail -----------------------------------------------------


async def test_the_summary_adds_up_and_counts_only_what_the_reader_can_read(
    api: Api, world: World, db: AsyncSession
) -> None:
    pixels = b"\x89PNG\r\n\x1a\nsame"
    pasted = await paste(world.editor, world.general, "shot.png", pixels, "image/png")
    await upload(world.editor.client, world.general, ("shot copy.png", pixels), ("a.txt", b"a"))
    agent, _ = await api.token(world.editor)
    await upload(agent, world.general, ("agent.txt", b"by agent"))
    await upload(world.admin.client, world.general, ("secret.png", pixels), level_rank="20")
    host = await page(world.editor, world.general, "Release", level_rank=10)
    await store(host["id"], shows(pasted["id"], "image"))
    await db.execute(
        text("UPDATE attachments SET created_at = now() - interval '7 months' WHERE id = :id"),
        {"id": pasted["id"]},
    )
    await db.commit()

    response = await world.editor.client.get(f"/projects/{world.general}/files/summary")
    assert response.status_code == 200, response.text
    summary = response.json()
    assert summary["total"]["count"] == 4
    assert [summary[lens]["count"] for lens in ("used", "unused", "copies")] == [1, 2, 1]
    assert (
        sum(summary[lens]["bytes"] for lens in ("used", "unused", "copies"))
        == (summary["total"]["bytes"])
    )
    assert summary["recent_7d"] == {"count": 3, "by_agents": 1}
    assert summary["old"]["count"] == 0  # the old file is used
    assert {t["type_group"]: t["count"] for t in summary["types"]} == {"image": 2, "doc": 2}
    assert {o["origin"]: o["count"] for o in summary["origins"]} == {"upload": 3, "page": 1}
    assert {(u["kind"], u["count"]) for u in summary["uploaders"]} == {
        ("person", 3),
        ("agent", 1),
    }
    pages_only = await world.editor.client.get(
        f"/projects/{world.general}/files/summary", params={"origin": "page"}
    )
    assert pages_only.json()["total"]["count"] == 1
    assert len(pages_only.json()["origins"]) == 2

    admin = (await world.admin.client.get(f"/projects/{world.general}/files/summary")).json()
    assert (admin["total"]["count"], admin["copies"]["count"]) == (5, 2)


async def test_a_file_shows_the_pages_its_reader_can_open(world: World) -> None:
    pasted = await paste(world.editor, world.general, "diagram.png", b"d", "image/png")
    [uploaded] = await upload(world.editor.client, world.general, ("spec.txt", b"spec"))
    release = await page(world.editor, world.general, "Release", level_rank=10)
    board = await page(world.admin, world.general, "Board", level_rank=20)
    await store(release["id"], shows(pasted["id"]), shows(uploaded["attachment_id"]))
    await store(board["id"], shows(pasted["id"]))

    url = f"/projects/{world.general}/files"
    seen = await world.editor.client.get(f"{url}/{pasted['id']}")
    assert seen.status_code == 200, seen.text
    assert ([p["title"] for p in seen.json()["pages"]], seen.json()["page_count"]) == (
        ["Release"],
        1,
    )
    assert seen.json()["used_in"]["count"] == 1
    everything = (await world.admin.client.get(f"{url}/{pasted['id']}")).json()
    assert sorted(p["title"] for p in everything["pages"]) == ["Board", "Release"]
    item = (await world.editor.client.get(f"{url}/{uploaded['item']['id']}")).json()
    assert (item["kind"], [p["title"] for p in item["pages"]]) == ("upload", ["Release"])
    assert item["extraction"]["state"] == "queued"

    for reader, file_id in (
        (world.viewer, pasted["id"]),
        (world.editor, str(uuid.uuid4())),
        (world.editor, uploaded["attachment_id"]),
    ):
        missing = await reader.client.get(f"{url}/{file_id}")
        assert (missing.status_code, missing.json()["code"]) == (404, "file.not_found")
    assert (await world.outsider.client.get(f"{url}/{pasted['id']}")).status_code == 404

    # In the trash, still shown by a page: the pages listed are the ones counted.
    assert (await world.editor.client.delete(f"/attachments/{pasted['id']}")).status_code == 204
    trashed = await world.editor.client.get(f"{url}/{pasted['id']}", params={"state": "trash"})
    assert trashed.status_code == 200, trashed.text
    detail = trashed.json()
    assert detail["trashed_at"] is not None
    assert [p["title"] for p in detail["pages"]] == ["Release"]
    assert detail["page_count"] == detail["used_in"]["count"] == 1


# --- Trash and restore ------------------------------------------------------


async def test_files_go_to_the_trash_and_back_together_or_not_at_all(world: World) -> None:
    pasted = await paste(world.editor, world.general, "shot.png", b"s", "image/png", level_rank="0")
    [uploaded] = await upload(world.editor.client, world.general, ("a.txt", b"a"), level_rank="0")
    [hidden] = await upload(world.admin.client, world.general, ("h.txt", b"h"), level_rank="20")
    ids = [pasted["id"], uploaded["item"]["id"]]
    url = f"/projects/{world.general}/files"

    refused = await world.viewer.client.post(f"{url}/trash", json={"ids": ids})
    assert (refused.status_code, refused.json()["code"]) == (403, "permission.role_required")
    for extra in (str(uuid.uuid4()), hidden["item"]["id"], uploaded["attachment_id"]):
        partial = await world.editor.client.post(f"{url}/trash", json={"ids": [*ids, extra]})
        assert (partial.status_code, partial.json()["code"]) == (404, "file.not_found")
        assert partial.json()["params"]["ids"] == [extra]
    assert len((await files(world.editor, world.general))["files"]) == 2

    trashed = await world.editor.client.post(f"{url}/trash", json={"ids": ids})
    assert trashed.status_code == 200, trashed.text
    assert sorted(trashed.json()["ids"]) == sorted(ids)
    assert (await files(world.editor, world.general))["files"] == []
    in_trash = await files(world.editor, world.general, state="trash")
    assert {entry["id"] for entry in in_trash["files"]} == set(ids)
    memory_trash = await world.editor.client.get(
        "/memory/trash", params={"project_id": world.general}
    )
    assert uploaded["item"]["id"] in memory_trash.text
    assert (
        await world.viewer.client.get(f"/attachments/{pasted['id']}/content")
    ).status_code == 404

    refused = await world.viewer.client.post(f"{url}/restore", json={"ids": ids})
    assert (refused.status_code, refused.json()["code"]) == (403, "permission.role_required")
    restored = await world.editor.client.post(f"{url}/restore", json={"ids": ids})
    assert restored.status_code == 200, restored.text
    assert len((await files(world.viewer, world.general))["files"]) == 2
    assert (
        await world.viewer.client.get(f"/attachments/{pasted['id']}/content")
    ).status_code == 200
    again = await world.editor.client.post(f"{url}/restore", json={"ids": ids})
    assert again.status_code == 404


async def test_an_imported_file_goes_to_the_trash_and_back_only_with_its_page(
    world: World, db: AsyncSession
) -> None:
    await paste(world.editor, world.general, "photo.png", b"p", "image/png")
    imported = await paste(world.editor, world.general, "scan.png", b"s", "image/png")
    await db.execute(
        text("UPDATE attachments SET purpose = 'import_asset' WHERE id = :id"),
        {"id": imported["id"]},
    )
    await db.commit()
    url = f"/projects/{world.general}/files"

    listed = by_name(await files(world.editor, world.general))
    assert (listed["scan.png"]["origin"], listed["scan.png"]["trash_with_page"]) == ("import", True)
    assert listed["photo.png"]["trash_with_page"] is False
    shown = await files(world.editor, world.general, origin="import")
    assert [entry["name"] for entry in shown["files"]] == ["scan.png"]

    absent = str(uuid.uuid4())
    for target in (imported["id"], absent):
        refused = await world.editor.client.post(f"{url}/trash", json={"ids": [target]})
        assert (refused.status_code, refused.json()) == (
            404,
            {**refused.json(), "code": "file.not_found", "params": {"ids": [target]}},
        )
    for target in (imported["id"], absent):
        alone = await world.editor.client.delete(f"/attachments/{target}")
        assert (alone.status_code, alone.json()["code"]) == (404, "attachment.not_found")

    # In the trash with its page: neither restore takes it out.
    await db.execute(
        text("UPDATE attachments SET trashed_at = now() WHERE id = :id"), {"id": imported["id"]}
    )
    await db.commit()
    trash = by_name(await files(world.editor, world.general, state="trash"))
    assert trash["scan.png"]["trash_with_page"] is True
    refused = await world.editor.client.post(f"{url}/restore", json={"ids": [imported["id"]]})
    assert (refused.status_code, refused.json()["code"]) == (404, "file.not_found")
    alone = await world.editor.client.post(f"/attachments/{imported['id']}/restore")
    assert (alone.status_code, alone.json()["code"]) == (404, "attachment.not_found")
    assert (await world.editor.client.get(f"/attachments/{imported['id']}")).status_code == 404


async def test_a_failure_after_the_first_file_moved_to_the_trash_undoes_it(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = [
        (await paste(world.editor, world.general, name, name.encode(), level_rank="0"))["id"]
        for name in ("a.txt", "b.txt")
    ]
    trash = storage.trash
    calls = []

    async def fail_second(*args, **kwargs) -> None:
        calls.append(True)
        await trash(*args, **kwargs)
        if len(calls) == 2:
            raise ApiError(503, "server.busy", "Busy")

    monkeypatch.setattr(storage, "trash", fail_second)
    failed = await world.editor.client.post(
        f"/projects/{world.general}/files/trash", json={"ids": ids}
    )
    assert failed.status_code == 503, failed.text
    assert len(calls) == 2
    assert len((await files(world.editor, world.general))["files"]) == 2
    assert await api.audit(world.owner, world.acme, action="attachment.trash") == []


async def test_a_file_moved_while_the_bulk_trash_waits_is_not_changed_where_it_went(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    pasted = await paste(world.editor, world.general, "a.txt", b"a", level_rank="0")
    ops = (await api.create_project(world.owner, world.acme, "Ops"))["id"]
    lock_membership = permissions.lock_membership

    async def moved_meanwhile(*args, **kwargs) -> None:
        async with engine.begin() as other:
            await other.execute(
                text("UPDATE attachments SET project_id = :ops WHERE id = :id"),
                {"ops": ops, "id": pasted["id"]},
            )
        await lock_membership(*args, **kwargs)

    monkeypatch.setattr(permissions, "lock_membership", moved_meanwhile)
    refused = await world.editor.client.post(
        f"/projects/{world.general}/files/trash", json={"ids": [pasted["id"]]}
    )
    assert (refused.status_code, refused.json()["code"]) == (404, "file.not_found")
    monkeypatch.undo()
    assert [f["id"] for f in (await files(world.editor, ops))["files"]] == [pasted["id"]]


async def test_moving_duplicate_copies_to_the_trash_keeps_the_page_files(
    world: World, db: AsyncSession
) -> None:
    contents = [(f"screen-{n}.png", b"\x89PNG\r\n\x1a\n" + bytes([n])) for n in range(2)]
    first = await upload(world.editor.client, world.general, *contents)
    qa = await page(world.editor, world.general, "QA", level_rank=10)
    await store(qa["id"], *(shows(entry["attachment_id"], "image") for entry in first))
    await upload(world.editor.client, world.general, *contents)

    copies = await files(world.editor, world.general, lens="copies")
    assert len(copies["files"]) == 2
    response = await world.editor.client.post(
        f"/projects/{world.general}/files/trash", json={"ids": [f["id"] for f in copies["files"]]}
    )
    assert response.status_code == 200, response.text
    summary = (await world.editor.client.get(f"/projects/{world.general}/files/summary")).json()
    assert (summary["total"]["count"], summary["used"]["count"], summary["copies"]["count"]) == (
        2,
        2,
        0,
    )
    for entry in first:
        content = await world.editor.client.get(f"/attachments/{entry['attachment_id']}/content")
        assert content.status_code == 200


# --- Insert into a page -----------------------------------------------------


async def test_an_editor_inserts_a_file_at_the_end_of_a_page(api: Api, world: World) -> None:
    pasted = await paste(world.editor, world.general, "shot.png", b"s", "image/png")
    [secret] = await upload(world.admin.client, world.general, ("s.txt", b"s"), level_rank="20")
    release = await page(world.editor, world.general, "Release", level_rank=10)
    await store(release["id"], paragraph("Intro"))
    url = f"/projects/{world.general}/files"

    inserted = await world.editor.client.post(
        f"{url}/{pasted['id']}/insert", json={"page_id": release["id"]}
    )
    assert inserted.status_code == 200, inserted.text
    content = (await world.editor.client.get(f"/pages/{release['id']}/content")).json()
    [intro, block] = content["content"]["content"][0]["content"]
    assert intro["content"][0]["content"][0]["text"] == "Intro"
    assert block["attrs"]["id"] == inserted.json()["block_id"]
    assert block["content"] == [
        {
            "type": "image",
            "attrs": {
                "url": f"/api/v1/attachments/{pasted['id']}/content",
                "name": "shot.png",
                "showPreview": True,
            },
        }
    ]
    assert content["version"] == inserted.json()["version"]
    await page_tasks.sync_memory.func(page_id=release["id"])
    used = by_name(await files(world.editor, world.general))["shot.png"]["used_in"]
    assert used == {"count": 1, "first": {"id": release["id"], "title": "Release"}}

    # More confidential than the page: shown without its name.
    hidden = await world.admin.client.post(
        f"{url}/{secret['item']['id']}/insert", json={"page_id": release["id"]}
    )
    assert hidden.status_code == 200, hidden.text
    content = (await world.admin.client.get(f"/pages/{release['id']}/content")).json()
    last = content["content"]["content"][0]["content"][-1]["content"][0]
    assert (last["type"], last["attrs"]["name"]) == ("file", "")

    public = await paste(world.editor, world.general, "p.txt", b"p", level_rank="0")
    lobby = await page(world.editor, world.general, "Lobby", level_rank=0)
    viewer = await world.viewer.client.post(
        f"{url}/{public['id']}/insert", json={"page_id": lobby["id"]}
    )
    assert (viewer.status_code, viewer.json()["code"]) == (403, "permission.role_required")
    ops = (await api.create_project(world.owner, world.acme, "Ops"))["id"]
    elsewhere = await page(world.editor, ops, "Elsewhere")
    for page_id in (elsewhere["id"], str(uuid.uuid4())):
        refused = await world.editor.client.post(
            f"{url}/{pasted['id']}/insert", json={"page_id": page_id}
        )
        assert refused.status_code == 404, refused.text
    unknown = await world.editor.client.post(
        f"{url}/{uuid.uuid4()}/insert", json={"page_id": release["id"]}
    )
    assert (unknown.status_code, unknown.json()["code"]) == (404, "file.not_found")


async def _insert_while_the_room_is_held(
    actor: Actor, project_id: str, page_id: str, file_id: str, meanwhile
):
    """Insert a file while someone's edits hold the page's room, running ``meanwhile`` once
    the insert waits for it."""
    async with rooms.open(uuid.UUID(page_id)) as room, room.lock:
        insert = asyncio.create_task(
            actor.client.post(
                f"/projects/{project_id}/files/{file_id}/insert", json={"page_id": page_id}
            )
        )
        for _ in range(500):
            if insert.done() or room.lock._waiters:
                break
            await asyncio.sleep(0.01)
        assert not insert.done()
        async with engine.begin() as other:
            await meanwhile(other)
    return await insert


async def test_an_insert_waiting_for_the_room_is_checked_again_once_it_has_it(
    world: World, db: AsyncSession
) -> None:
    release = await page(world.editor, world.general, "Release", level_rank=10)
    await store(release["id"], paragraph("Intro"))
    pasted = await paste(world.admin, world.general, "board-plan.png", b"b", "image/png")

    async def raise_level(other) -> None:
        await other.execute(
            text("UPDATE attachments SET level_rank = 20 WHERE id = :id"), {"id": pasted["id"]}
        )

    # Raised above the page while the insert waited: the block leaves its name out.
    raised = await _insert_while_the_room_is_held(
        world.admin, world.general, release["id"], pasted["id"], raise_level
    )
    assert raised.status_code == 200, raised.text
    content = (await world.admin.client.get(f"/pages/{release['id']}/content")).json()
    last = content["content"]["content"][0]["content"][-1]["content"][0]
    assert (last["type"], last["attrs"]["name"]) == ("image", "")
    version = content["version"]

    shot = await paste(world.editor, world.general, "shot.png", b"s", "image/png")

    async def demote(other) -> None:
        await other.execute(
            text(
                "UPDATE workspace_members SET role = 'viewer', given_role = 'viewer' "
                "WHERE workspace_id = :workspace AND user_id = :user"
            ),
            {"workspace": world.acme, "user": world.editor.id},
        )

    # The editor became a viewer while the insert waited: nothing is written.
    refused = await _insert_while_the_room_is_held(
        world.editor, world.general, release["id"], shot["id"], demote
    )
    assert (refused.status_code, refused.json()["code"]) == (403, "permission.role_required")
    await rooms.flush(uuid.UUID(release["id"]))
    stored = await db.scalar(
        select(Page.version)
        .where(Page.id == uuid.UUID(release["id"]))
        .execution_options(populate_existing=True)
    )
    assert stored == version


async def test_an_insert_waiting_for_the_room_stops_when_the_credential_changed(
    world: World, db: AsyncSession
) -> None:
    release = await page(world.editor, world.general, "Release", level_rank=10)
    await store(release["id"], paragraph("Intro"))
    shot = await paste(world.editor, world.general, "shot.png", b"s", "image/png")
    turn_on = text("UPDATE users SET two_step_enabled_at = now() WHERE id = :user")
    await db.execute(turn_on, {"user": world.editor.id})
    await db.commit()
    version = (await world.editor.client.get(f"/pages/{release['id']}/content")).json()["version"]

    async def turn_off_two_step(other) -> None:
        await other.execute(
            text("UPDATE users SET two_step_enabled_at = NULL WHERE id = :user"),
            {"user": world.editor.id},
        )

    # The session was verified in two steps when the insert was asked, no longer once it runs.
    refused = await _insert_while_the_room_is_held(
        world.editor, world.general, release["id"], shot["id"], turn_off_two_step
    )
    assert (refused.status_code, refused.json()["code"]) == (401, "auth.required")
    await rooms.flush(uuid.UUID(release["id"]))
    stored = await db.scalar(
        select(Page.version)
        .where(Page.id == uuid.UUID(release["id"]))
        .execution_options(populate_existing=True)
    )
    assert stored == version


async def test_an_insert_whose_store_fails_leaves_nothing_in_an_open_room(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from syna.pages import realtime

    release = await page(world.editor, world.general, "Release", level_rank=10)
    await store(release["id"], paragraph("Intro"))
    shot = await paste(world.editor, world.general, "shot.png", b"s", "image/png")
    original = realtime.service.store_content

    async def failing(*args, **kwargs):
        raise OSError("the database went away")

    async with rooms.open(uuid.UUID(release["id"])) as room:
        monkeypatch.setattr(realtime.service, "store_content", failing)
        with pytest.raises(OSError, match="went away"):
            await world.editor.client.post(
                f"/projects/{world.general}/files/{shot['id']}/insert",
                json={"page_id": release["id"]},
            )
        monkeypatch.setattr(realtime.service, "store_content", original)
        # The editor's next autosave stores nothing the insert left behind.
        assert not room.dirty
        async with room.lock:
            await room.store()
    content = (await world.editor.client.get(f"/pages/{release['id']}/content")).json()
    assert "shot.png" not in str(content)


async def test_a_file_is_not_inserted_into_a_private_page(world: World) -> None:
    note = await create(world.editor, world.general, "Private note", private=True)
    pasted = await paste(world.editor, world.general, "shot.png", b"s", "image/png")
    refused = await world.editor.client.post(
        f"/projects/{world.general}/files/{pasted['id']}/insert", json={"page_id": note["id"]}
    )
    assert (refused.status_code, refused.json()["code"]) == (409, "page.private_files")
    content = (await world.editor.client.get(f"/pages/{note['id']}/content")).json()
    assert "shot.png" not in str(content)
