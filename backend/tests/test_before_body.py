"""Nobody who is not signed in leaves the bytes of an upload on the server."""

import pytest
from starlette.requests import Request

from syna.main import API_PREFIX, app

from .conftest import World

BULK = (
    "/workspaces/{workspace}/atlassian-imports",
    "/workspaces/{workspace}/slack-imports",
    "/projects/{project}/imports",
    "/projects/{project}/files",
)


async def _send(path: str, headers: dict[str, str]) -> tuple[int, int]:
    """Returns the status, and how many pieces of the body were read."""
    read, status = 0, 0

    async def receive() -> dict:
        nonlocal read
        read += 1
        body = b'--x\r\nContent-Disposition: form-data; name="file"; filename="a.zip"\r\n\r\nPK'
        return {"type": "http.request", "body": body if read == 1 else b"\r\n--x--\r\n",
                "more_body": read < 2}  # fmt: skip

    async def send(message: dict) -> None:
        nonlocal status
        status = message.get("status", status)

    sent = {"host": "test", "content-type": "multipart/form-data; boundary=x", **headers}
    raw = [(key.encode(), value.encode()) for key, value in sent.items()]
    scope = {"type": "http", "method": "POST", "path": path, "raw_path": path.encode(),
             "query_string": b"", "headers": raw, "scheme": "http", "server": ("test", 80),
             "client": ("127.0.0.1", 1), "http_version": "1.1", "root_path": "",
             "asgi": {"version": "3.0"}}  # fmt: skip
    assert Request(scope).url.path == path
    await app(scope, receive, send)
    return status, read


@pytest.mark.parametrize("route", BULK)
@pytest.mark.parametrize(
    "headers",
    [{}, {"cookie": "syna_session=made-up"}, {"authorization": "Bearer syna_pat_made-up"}],
    ids=["nothing", "cookie", "token"],
)
async def test_an_upload_of_nobody_is_not_read(
    world: World, route: str, headers: dict[str, str]
) -> None:
    path = API_PREFIX + route.format(workspace=world.acme, project=world.general)
    assert await _send(path, headers) == (401, 0)


@pytest.mark.parametrize("route", BULK)
async def test_that_of_a_member_is(world: World, route: str) -> None:
    path = API_PREFIX + route.format(workspace=world.acme, project=world.general)
    cookie = "; ".join(f"{key}={value}" for key, value in world.owner.client.cookies.items())
    status, read = await _send(path, {"cookie": cookie, "origin": "http://test"})
    assert read == 2
    assert status not in (401, 500)
