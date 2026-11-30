"""MCP uploads to page bodies and database files properties."""

import asyncio
from urllib.parse import urlsplit

from httpx import AsyncClient

from .conftest import Api, World
from .database_support import add_property, create_database, create_row, get_row, update_row
from .mcp_support import call, connect, ok
from .test_mcp_conversations import revoke
from .test_pages import create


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
