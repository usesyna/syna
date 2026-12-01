"""MCP uploads to page bodies and database files properties."""

import asyncio
import uuid
from urllib.parse import urlsplit

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.mcp import tools
from syna.mcp.router import UploadedToCell, UploadedToPage
from syna.storage.backend import BlobNotFound, get_storage
from syna.storage.models import Attachment

from .conftest import Actor, Api, World
from .database_support import add_property, create_database, create_row, get_row, update_row
from .mcp_support import call, connect, ok
from .test_mcp_conversations import revoke
from .test_pages import create
from .test_project_files import files, paste, upload


def _path(url: str) -> str:
    return urlsplit(url).path.removeprefix("/api/v1")


async def test_upload_link_adds_the_file_once(
    api: Api, world: World, anonymous: AsyncClient
) -> None:
    page = await create(world.editor, world.general, "Photos")
    _, created = await api.token(world.editor)
    async with connect(created["token"]) as client:
        link = await ok(client, "create_upload_link", page_id=page["id"], filename="photo.png")
    path = _path(link.data["upload_url"])
    body = b"\x89PNG\r\n\x1a\n" + b"0" * 2048

    response = await anonymous.put(path, content=body)
    assert response.status_code == 200, response.text
    # The answer has the shape the API schema describes.
    UploadedToPage.model_validate(response.json())
    attachment = response.json()["attachment_id"]
    content = await world.editor.client.get(f"/attachments/{attachment}/content")
    assert content.status_code == 200
    assert content.content == body

    again = await anonymous.put(path, content=body)
    assert again.status_code == 409
    assert again.json()["code"] == "upload_link.used"


async def test_upload_link_refuses_tampering_and_revoked_tokens(
    api: Api, world: World, anonymous: AsyncClient
) -> None:
    page = await create(world.editor, world.general, "Photos")
    _, created = await api.token(world.editor)
    async with connect(created["token"]) as client:
        link = await ok(client, "create_upload_link", page_id=page["id"], filename="a.txt")
    path = _path(link.data["upload_url"])

    forged = path[:-3] + ("AAA" if not path.endswith("AAA") else "BBB")
    assert (await anonymous.put(forged, content=b"x")).status_code == 404
    assert (await anonymous.put(path, content=b"")).status_code == 422

    await revoke(created["id"])
    refused = await anonymous.put(path, content=b"hello")
    assert refused.status_code == 401


async def test_files_values_accept_uploaded_attachment_ids(api: Api, world: World) -> None:
    actor = world.editor
    database = await create_database(actor, world.general)
    prop = (await add_property(actor, database, "Files", "files"))["id"]
    page = await create(actor, world.general, "Source")
    _, created = await api.token(actor)
    async with connect(created["token"]) as client:
        ids = []
        for name in ("notes.txt", "draft.txt"):
            upload = await ok(
                client, "upload_file", page_id=page["id"], filename=name, content_base64="YQ=="
            )
            ids.append(upload.data["attachment_id"])
        added = await ok(
            client,
            "create_rows",
            database_id=database["id"],
            rows=[{"values": {"Files": ids}}],
        )
        [mcp_row] = added.data["rows"]
        rest_row = await create_row(actor, database, values={prop: ids})
        assert [f["id"] for f in rest_row["values"][prop]] == ids
        assert [f["id"] for f in (await get_row(actor, mcp_row))["values"][prop]] == ids

        values = {prop: [ids[1]]}
        updated = await ok(
            client,
            "update_row",
            row_id=rest_row["id"],
            base_version=rest_row["version"],
            values=values,
        )
        replaced = await update_row(actor, mcp_row, values)
        assert [f["id"] for f in updated.data["row"]["values"][prop]["value"]] == [ids[1]]
        assert [f["id"] for f in replaced["values"][prop]] == [ids[1]]


async def test_direct_and_link_uploads_append_to_row_cell(
    api: Api, world: World, anonymous: AsyncClient
) -> None:
    actor = world.editor
    database = await create_database(actor, world.general, level_rank=0)
    prop = (await add_property(actor, database, "Photos", "files"))["id"]
    row = await create_row(actor, database)
    target = {"page_id": row["id"], "property_id": prop}
    _, capped = await api.token(actor, max_level_rank=0)
    async with connect(capped["token"]) as client:
        links = [
            await ok(client, "create_upload_link", **target, filename=name)
            for name in ("notes.txt", "draft.txt")
        ]
    _, created = await api.token(actor)
    async with connect(created["token"]) as client:
        before = await ok(client, "get_page", id=row["id"])
        first = await ok(
            client,
            "upload_file",
            **target,
            filename="first.txt",
            level_rank=10,
            content_base64="YQ==",
        )
        responses = await asyncio.gather(
            *(anonymous.put(_path(link.data["upload_url"]), content=b"notes") for link in links)
        )
        after = await ok(client, "get_page", id=row["id"])
    assert after.data["body"] == before.data["body"]
    for response in responses:
        assert response.status_code == 200, response.text
    for result in [first.data, *(response.json() for response in responses)]:
        assert (result["row_id"], result["property_id"]) == (row["id"], prop)
        assert "block_id" not in result
    for response in responses:
        UploadedToCell.model_validate(response.json())
    saved = await get_row(actor, row)
    assert saved["version"] == row["version"] + 3
    saved_ids = [f["id"] for f in saved["values"][prop]]
    link_ids = {response.json()["attachment_id"] for response in responses}
    assert saved_ids[0] == first.data["attachment_id"]
    assert len(saved_ids) == 3
    assert set(saved_ids[1:]) == link_ids
    visible = await get_row(world.viewer, row)
    assert [f["id"] for f in visible["values"][prop]] == saved_ids[1:]


async def test_upload_link_checks_files_property_at_creation_and_use(
    api: Api, world: World, anonymous: AsyncClient
) -> None:
    actor = world.editor
    database = await create_database(actor, world.general)
    prop = (await add_property(actor, database, "Files", "files"))["id"]
    row = await create_row(actor, database)
    _, created = await api.token(actor)
    async with connect(created["token"]) as client:
        target = {"page_id": row["id"], "filename": "notes.txt"}
        wrong = await call(client, "create_upload_link", **target, property_id="title")
        assert wrong.error["code"] == "database.invalid"
        conflict = await call(
            client,
            "upload_file",
            **target,
            content_base64="YQ==",
            property_id=prop,
            after_block_id="anchor",
        )
        assert conflict.error["code"] == "request.invalid"
        link = await ok(client, "create_upload_link", **target, property_id=prop)
    removed = await actor.client.delete(f"/databases/{database['id']}/properties/{prop}")
    assert removed.status_code == 200, removed.text
    refused = await anonymous.put(_path(link.data["upload_url"]), content=b"notes")
    assert refused.json()["code"] == "database_property.not_found"
    assert (await get_row(actor, row))["version"] == row["version"]


@pytest.fixture
async def cell(world: World) -> tuple[dict, str, dict]:
    database = await create_database(world.editor, world.general, level_rank=0)
    prop = await add_property(world.editor, database, "Files", "files")
    return database, prop["id"], await create_row(world.editor, database)


async def _cell_link(api: Api, actor: Actor, row: dict, prop: str) -> str:
    _, created = await api.token(actor)
    async with connect(created["token"]) as client:
        link = await ok(
            client, "create_upload_link", page_id=row["id"], property_id=prop, filename="notes.txt"
        )
    return _path(link.data["upload_url"])


@pytest.mark.parametrize(("issued", "current"), [(10, 0), (0, 10)])
async def test_cell_link_preserves_the_higher_level(
    api: Api,
    world: World,
    anonymous: AsyncClient,
    cell,
    db: AsyncSession,
    issued: int,
    current: int,
) -> None:
    _, prop, row = cell
    level_url = f"/pages/{row['id']}/level"
    if issued:
        assert (
            await world.owner.client.put(level_url, json={"level_rank": issued})
        ).status_code == 200
    path = await _cell_link(api, world.editor, row, prop)
    changed = await world.owner.client.put(
        level_url, json={"level_rank": current, "confirm_lowering": True}
    )
    assert changed.status_code == 200, changed.text
    result = await anonymous.put(path, content=b"notes")
    assert result.status_code == 200, result.text
    attachment = await db.get_one(Attachment, uuid.UUID(result.json()["attachment_id"]))
    assert attachment.level_rank == 10
    assert (
        await world.viewer.client.get(result.json()["url"].removeprefix("/api/v1"))
    ).status_code == 404


async def test_cell_link_refuses_a_moved_database(
    api: Api, world: World, anonymous: AsyncClient, cell, db: AsyncSession
) -> None:
    database, prop, row = cell
    path = await _cell_link(api, world.owner, row, prop)
    moved = await world.owner.client.post(
        f"/pages/{database['id']}/move", json={"project_id": world.secret, "parent_id": None}
    )
    assert moved.status_code == 200, moved.text
    result = await anonymous.put(path, content=b"notes")
    assert (result.status_code, result.json()["code"]) == (409, "upload_link.project_changed")
    assert (await get_row(world.owner, row))["version"] == row["version"]
    assert await db.scalar(select(func.count()).select_from(Attachment)) == 0


async def test_concurrent_puts_to_one_cell_link_append_once(
    api: Api, world: World, anonymous: AsyncClient, cell, db: AsyncSession
) -> None:
    _, prop, row = cell
    path = await _cell_link(api, world.editor, row, prop)
    reading = asyncio.Barrier(2)

    async def body():
        await reading.wait()
        yield b"notes"

    responses = await asyncio.gather(*(anonymous.put(path, content=body()) for _ in range(2)))
    success, refused = sorted(responses, key=lambda r: r.status_code)
    assert success.status_code == 200, success.text
    assert (refused.status_code, refused.json()["code"]) == (409, "upload_link.used")
    saved = await get_row(world.editor, row)
    assert saved["version"] == row["version"] + 1
    assert [f["id"] for f in saved["values"][prop]] == [success.json()["attachment_id"]]
    assert await db.scalar(select(func.count()).select_from(Attachment)) == 1


async def test_file_usage_counts_only_readable_active_cells(
    api: Api, world: World, anonymous: AsyncClient, cell
) -> None:
    database, prop, row = cell
    await paste(world.editor, world.general, "earlier.txt", b"notes", level_rank="0")
    path = await _cell_link(api, world.editor, row, prop)
    result = await anonymous.put(path, content=b"notes")
    assert result.status_code == 200, result.text
    item_id = result.json()["memory_item_id"]
    url = f"/projects/{world.general}/files/{item_id}"
    raised = await world.owner.client.put(f"/pages/{row['id']}/level", json={"level_rank": 10})
    assert raised.status_code == 200
    for actor, expected in ((world.editor, [row["id"]]), (world.viewer, [])):
        response = await actor.client.get(url)
        assert response.status_code == 200, response.text
        detail = response.json()
        assert [p["id"] for p in detail["pages"]] == expected
        assert detail["page_count"] == detail["used_in"]["count"] == len(expected)
        listed = next(f for f in (await files(actor, world.general))["files"] if f["id"] == item_id)
        assert listed["used_in"] == detail["used_in"]
        assert listed["used_in"]["first"] == (
            {"id": row["id"], "title": row["title"]} if expected else None
        )
        assert (listed["copy_of"] is None) == bool(expected)

    removed = await world.editor.client.delete(f"/databases/{database['id']}/properties/{prop}")
    assert removed.status_code == 200
    assert (await world.editor.client.get(url)).json()["pages"] == []


async def test_hidden_file_counts_towards_the_limit_for_updates_and_uploads(
    api: Api, world: World, anonymous: AsyncClient, cell
) -> None:
    _, prop, row = cell
    hidden = await paste(world.admin, world.general, "hidden.txt", b"hidden", level_rank="20")
    row = await update_row(world.admin, row, {prop: [hidden["id"]]})
    readable = []
    for batch in range(5):
        uploaded = await upload(
            world.editor.client,
            world.general,
            *((f"{batch}-{i}.txt", b"file") for i in range(20)),
            level_rank="0",
        )
        readable.extend(f["attachment_id"] for f in uploaded)
    refused = await world.editor.client.patch(
        f"/database-rows/{row['id']}",
        json={"base_version": row["version"], "values": {prop: readable}},
    )
    assert (refused.status_code, refused.json()["code"]) == (422, "database.invalid")
    unchanged = await get_row(world.admin, row)
    assert unchanged["version"] == row["version"]
    assert [f["id"] for f in unchanged["values"][prop]] == [hidden["id"]]

    almost_full = await update_row(world.editor, row, {prop: readable[:98]})
    links = [await _cell_link(api, world.editor, row, prop) for _ in range(2)]
    responses = await asyncio.gather(*(anonymous.put(path, content=b"last") for path in links))
    success, refused = sorted(responses, key=lambda r: r.status_code)
    assert success.status_code == 200, success.text
    assert refused.json()["code"] == "database.invalid"
    saved = await get_row(world.admin, row)
    assert saved["version"] == almost_full["version"] + 1
    assert [f["id"] for f in saved["values"][prop]] == [
        *readable[:98],
        hidden["id"],
        success.json()["attachment_id"],
    ]


async def test_failed_final_check_discards_the_blob_and_releases_the_link(
    api: Api,
    world: World,
    anonymous: AsyncClient,
    cell,
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, prop, row = cell
    path = await _cell_link(api, world.editor, row, prop)
    written = []

    async def refuse(call, **kwargs):
        attachment = (await call.session.scalars(select(Attachment))).one()
        written.append(attachment.storage_key)
        stream = await get_storage().open(attachment.storage_key)
        assert b"".join([chunk async for chunk in stream]) == b"notes"
        raise tools.ToolError("auth.token_revoked", "The token was revoked")

    with monkeypatch.context() as patch:
        patch.setattr(tools, "still_authorized", refuse)
        result = await anonymous.put(path, content=b"notes")
    assert result.json()["code"] == "auth.token_revoked"
    assert len(written) == 1
    with pytest.raises(BlobNotFound):
        await get_storage().open(written[0])
    assert await db.scalar(select(func.count()).select_from(Attachment)) == 0
    saved = await get_row(world.editor, row)
    assert (saved["version"], saved["values"]) == (row["version"], row["values"])
    retry = await anonymous.put(path, content=b"notes")
    assert retry.status_code == 200, retry.text
