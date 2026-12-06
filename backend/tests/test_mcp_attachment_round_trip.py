"""Reading a page and writing it back keeps its attachment blocks and links."""

import base64
import uuid

import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession

from syna.config import get_settings
from syna.mcp import content
from syna.mcp.authorization import Authorization
from syna.sharing.content import site_attachment_id
from syna.storage.models import Attachment

from .conftest import Actor, Api, World
from .database_support import create_database
from .mcp_support import BASE_URL, connect, ok
from .test_mcp_pages import token
from .test_pages import create
from .test_project_files import paste
from .test_whiteboards_embedding import store

_PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 64).decode()
_TEXT = base64.b64encode(b"Pump maintenance.").decode()


async def _upload(client, page_id: str, filename: str, content: str) -> str:
    sent = await ok(
        client, "upload_file", page_id=page_id, content_base64=content, filename=filename
    )
    return sent.data["url"]


async def _blocks(actor: Actor, page_id: str) -> list[dict]:
    response = await actor.client.get(f"/pages/{page_id}/content")
    assert response.status_code == 200, response.text
    group = response.json()["content"]["content"][0]
    return [container["content"][0] for container in group["content"]]


def _path(attachment: dict) -> str:
    return f"/api/v1/attachments/{attachment['id']}/content"


def _file(url: str, label: str, unnamed: bool = False) -> str:
    return f":::file{' unnamed' if unnamed else ''}\n[{label}]({url})\n:::"


def _container(block: dict) -> dict:
    return {"type": "blockContainer", "attrs": {"id": str(uuid.uuid4())}, "content": [block]}


async def _round_trip(client, page_id: str, field: str = "markdown") -> str:
    read = await ok(client, "get_page", id=page_id)
    markdown = read.data[field]
    await ok(
        client,
        "update_page",
        id=page_id,
        markdown=markdown,
        mode="replace",
        base_version=read.data["page"]["version"],
    )
    again = await ok(client, "get_page", id=page_id)
    assert again.data[field] == markdown
    return markdown


async def test_update_page_keeps_image_and_file_blocks(api: Api, world: World) -> None:
    page = await create(world.editor, world.general, "Pumps")
    async with connect(await token(api, world.editor)) as client:
        image = await _upload(client, page["id"], "pump.png", _PNG)
        file = await _upload(client, page["id"], "notes.txt", _TEXT)
        markdown = await _round_trip(client, page["id"])
    assert markdown == f"![pump.png]({image})\n\n{_file(file, 'notes.txt')}"
    blocks = await _blocks(world.editor, page["id"])
    assert [(b["type"], b["attrs"]["url"]) for b in blocks] == [("image", image), ("file", file)]


@pytest.mark.parametrize("foreign", [False, True], ids=["above_clearance", "other_workspace"])
async def test_unreadable_attachments_stay_links(api: Api, world: World, foreign: bool) -> None:
    if foreign:
        attachment = await paste(world.outsider, world.other_general, "notes.txt", b"elsewhere")
    else:
        attachment = await paste(
            world.admin, world.general, "notes.txt", b"private", level_rank="20"
        )
    path = f"/api/v1/attachments/{attachment['id']}/content"
    absolute = f"{BASE_URL}{path}?download=1#part"
    page = await create(world.editor, world.general, "Pumps")
    async with connect(await token(api, world.editor)) as client:
        visible = await _upload(client, page["id"], "pump.png", _PNG)
        links = f"[notes.txt]({path})\n\n[notes.txt]({absolute})"
        await ok(
            client,
            "update_page",
            id=page["id"],
            markdown=f"![notes.txt]({path})\n\n![notes.txt]({absolute})\n\n{links}",
            mode="append",
        )
        appended = await _blocks(world.editor, page["id"])
        assert [b["type"] for b in appended] == ["image"] + ["paragraph"] * 4
        markdown = await _round_trip(client, page["id"])
    assert markdown == f"![pump.png]({visible})\n\n{links}\n\n{links}"
    replaced = await _blocks(world.editor, page["id"])
    assert replaced[1:] == appended[1:]


async def test_round_trip_keeps_names_captions_and_previews(api: Api, world: World) -> None:
    picture = _path(await paste(world.editor, world.general, "pump.png", b"png", "image/png"))
    manual = _path(
        await paste(world.editor, world.general, "manual.pdf", b"%PDF", "application/pdf")
    )
    image = {
        "url": picture,
        "name": "Main pump",
        "caption": "Seen from *above*\n:::",
        "showPreview": False,
        "previewWidth": 320,
    }
    file = {"url": manual, "name": "Pump manual", "caption": "Read first", "showFilePreview": False}
    page = await create(world.editor, world.general, "Pumps")
    await store(
        page["id"],
        _container({"type": "image", "attrs": image}),
        _container({"type": "file", "attrs": file}),
    )
    async with connect(await token(api, world.editor)) as client:
        markdown = await _round_trip(client, page["id"])
    assert markdown == (
        f":::image width=320 preview=false\n![Main pump]({picture})\n\n"
        "Seen from \\*above\\*\\\n\\:::\n:::\n\n"
        f":::file preview=false\n[Pump manual]({manual})\n\nRead first\n:::"
    )
    restored = await _blocks(world.editor, page["id"])
    assert [b["type"] for b in restored] == ["image", "file"]
    assert {key: restored[0]["attrs"][key] for key in image} == image
    assert {key: restored[1]["attrs"][key] for key in file} == file


async def test_links_never_become_files(api: Api, world: World) -> None:
    attachment = await paste(world.editor, world.general, "notes.txt", b"notes")
    path = _path(attachment)
    absolute = f"{BASE_URL}{path}?download=1"
    external = f"https://example.org{path}"
    malformed = f"/api/v1/attachments/{'-' * 36}/content"
    links = (
        f"**[notes.txt]({path})**\n\n[Read this]({absolute})\n\n[notes.txt]({path})\n\n"
        f"[notes.txt]({external})\n\n![preview]({external})\n\n[invalid]({malformed})"
    )
    async with connect(await token(api, world.editor)) as client:
        page = await ok(
            client,
            "create_page",
            project_id=world.general,
            title="Links",
            markdown=f"{links}\n\n{_file(absolute, absolute, True)}\n\n![preview]({absolute})",
        )
        page_id = page.data["page"]["id"]
        markdown = await _round_trip(client, page_id)
    assert markdown == f"{links}\n\n{_file(path, path, True)}\n\n![preview]({path})"
    blocks = await _blocks(world.editor, page_id)
    assert [b["type"] for b in blocks] == [
        *["paragraph"] * 4,
        "image",
        "paragraph",
        "file",
        "image",
    ]
    assert blocks[6]["attrs"]["name"] == ""


async def test_an_unreadable_file_block_stays_a_link(api: Api, world: World) -> None:
    secret = await paste(world.admin, world.general, "notes.txt", b"private", level_rank="20")
    page = await create(world.editor, world.general, "Pumps")
    async with connect(await token(api, world.editor)) as client:
        await ok(
            client,
            "update_page",
            id=page["id"],
            markdown=f"{_file(_path(secret), 'notes.txt')}\n\n![x]({BASE_URL}{_path(secret)}/)",
            mode="append",
        )
    blocks = await _blocks(world.editor, page["id"])
    assert [b["type"] for b in blocks] == ["paragraph", "paragraph"]


def test_the_default_port_is_this_instance(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "public_base_url", "https://Syna.Example")
    readable, unreadable = uuid.uuid4(), uuid.uuid4()
    for host in ("syna.example:443", "SYNA.example", "syna.example."):
        assert site_attachment_id(f"https://{host}/api/v1/attachments/{readable}/content")
    for host in ("syna.example:8443", "syna.example:0", "example.org"):
        assert not site_attachment_id(f"https://{host}/api/v1/attachments/{readable}/content")
    markdown = "\n\n".join(
        f"![x](https://syna.example:443/api/v1/attachments/{target}/content{suffix})"
        for target, suffix in ((readable, ""), (unreadable, ""), (readable, "/"))
    )
    page = content.from_markdown(f"{markdown}\n\n![x](https://example.org/a.png)", {readable})
    blocks = [c["content"][0] for c in page["content"][0]["content"]]
    assert [b["type"] for b in blocks] == ["image", "paragraph", "paragraph", "image"]
    assert blocks[0]["attrs"]["url"] == f"/api/v1/attachments/{readable}/content"


async def test_attachment_lookup_batches_only_markdown_targets(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = await paste(world.editor, world.general, "a.txt", b"a")
    second = await paste(world.editor, world.general, "b.txt", b"b")
    third = await paste(world.editor, world.general, "c.txt", b"c")
    a = f"/api/v1/attachments/{first['id']}/content"
    b = f"/api/v1/attachments/{second['id']}/content"
    c = f"/api/v1/attachments/{third['id']}/content"
    code = f"```\n[x]({c})\n```\n\n`![x]({c})`"
    markdown = f"{code}\n\n[a]({a}) [again]({a}) ![b]({b}) [extra]({c})"
    monkeypatch.setattr(content, "_ATTACHMENT_BATCH", 2)
    auth = Authorization()
    auth.track_reads(db)
    statements = []
    event.listen(db.sync_session, "do_orm_execute", statements.append)
    workspace = uuid.UUID(world.acme)
    assert await content.readable_attachments(db, world.editor.principal, workspace, code) == set()
    assert not statements
    found = await content.readable_attachments(db, world.editor.principal, workspace, markdown)
    assert len(statements) == 2
    assert found == {uuid.UUID(attachment["id"]) for attachment in (first, second, third)}
    assert all((Attachment, (target,)) in auth.loaded for target in found)


async def test_round_trip_across_attachment_batches(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(content, "_ATTACHMENT_BATCH", 1)
    page = await create(world.editor, world.general, "Pumps")
    async with connect(await token(api, world.editor)) as client:
        first = await _upload(client, page["id"], "one.png", _PNG)
        second = await _upload(client, page["id"], "two.png", _PNG)
        file = await _upload(client, page["id"], "notes.txt", _TEXT)
        await _round_trip(client, page["id"])
    blocks = await _blocks(world.editor, page["id"])
    assert [(b["type"], b["attrs"]["url"]) for b in blocks] == [
        ("image", first),
        ("image", second),
        ("file", file),
    ]


async def test_a_row_body_keeps_its_attachments(api: Api, world: World) -> None:
    picture = _path(await paste(world.editor, world.general, "pump.png", b"png", "image/png"))
    notes = _path(await paste(world.editor, world.general, "notes.txt", b"notes"))
    secret = await paste(
        world.admin, world.general, "secret.png", b"png", "image/png", level_rank="20"
    )
    body = (
        f"![pump.png]({picture})\n\n{_file(notes, 'notes.txt')}\n\n![secret.png]({_path(secret)})"
    )
    database = await create_database(world.editor, world.general, "Pumps")
    async with connect(await token(api, world.editor)) as client:
        added = await ok(
            client, "create_rows", database_id=database["id"], rows=[{"title": "P1", "body": body}]
        )
        row_id = added.data["rows"][0]["id"]
        written = await _round_trip(client, row_id, "body")
    assert written == f"![pump.png]({picture})\n\n{_file(notes, 'notes.txt')}\n\n" + (
        f"[secret.png]({_path(secret)})"
    )
    blocks = await _blocks(world.editor, row_id)
    assert [b["type"] for b in blocks] == ["image", "file", "paragraph"]


async def test_upload_file_to_a_row_body_adds_visible_blocks(api: Api, world: World) -> None:
    database = await create_database(world.editor, world.general, "Pumps")
    async with connect(await token(api, world.editor)) as client:
        added = await ok(
            client, "create_rows", database_id=database["id"], rows=[{"title": "P1", "body": ""}]
        )
        row_id = added.data["rows"][0]["id"]
        picture = await _upload(client, row_id, "pump.png", _PNG)
        notes = await _upload(client, row_id, "notes.txt", _TEXT)
        markdown = await _round_trip(client, row_id, "body")
    assert markdown == f"![pump.png]({picture})\n\n{_file(notes, 'notes.txt')}"
    blocks = await _blocks(world.editor, row_id)
    assert [(b["type"], b["attrs"]["url"]) for b in blocks] == [("image", picture), ("file", notes)]
