"""A large file sent to an upload link lands in its page like upload_file."""

from urllib.parse import urlsplit

from httpx import AsyncClient

from .conftest import Api, World
from .mcp_support import connect, ok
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
        link = await ok(
            client, "create_upload_link", page_id=page["id"], filename="photo.png"
        )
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
