"""A file of a linked server on its way to the browser, never kept here."""

import asyncio
import re
from urllib.parse import unquote

from starlette.background import BackgroundTask
from starlette.responses import Response
from starlette.types import Receive, Scope, Send

from syna.linked import client
from syna.linked.client import LinkFailure
from syna.linked.service import Link, access_token, failure, refusal
from syna.storage.download import INLINE_TYPES, content_disposition
from syna.storage.service import DEFAULT_CONTENT_TYPE

_FILE_NAME = re.compile(r"filename\*=UTF-8''([A-Za-z0-9%!#$&+.^_`|~-]{1,1000})", re.IGNORECASE)


def _file_name(disposition: str) -> str:
    """The name the other server gives the file: a name, never a path."""
    found = _FILE_NAME.search(disposition)
    name = unquote(found[1], errors="replace") if found else ""
    name = "".join(char for char in name if char.isprintable() and char not in '/\\"')
    return name.strip(". ")[:200] or "file"


async def _left(receive: Receive) -> None:
    while (await receive())["type"] != "http.disconnect":
        pass


class LinkedFileResponse(Response):
    """Passes a file on as it arrives, with headers of this server: a picture of a type that
    cannot run, or a download."""

    def __init__(self, link: Link, path: str) -> None:
        self.link = link
        self.path = path
        self.status_code = 200
        self.background: BackgroundTask | None = None
        # The real ones are sent with the first bytes, once the answer is known.
        self.raw_headers: list[tuple[bytes, bytes]] = []

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        passing = asyncio.ensure_future(self._pass(send))
        leaving = asyncio.ensure_future(_left(receive))
        try:
            await asyncio.wait({passing, leaving}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in (passing, leaving):
                task.cancel()
            await asyncio.gather(passing, leaving, return_exceptions=True)
        if not passing.cancelled():
            passing.result()

    async def _pass(self, send: Send) -> None:
        try:
            await self._ask(send)
        except LinkFailure as failed:
            raise failure(failed.reason) from None

    async def _ask(self, send: Send) -> None:
        token = await access_token(self.link)
        if await self._send(send, token) == 401:
            token = await access_token(self.link, refused=token)
            if await self._send(send, token) == 401:
                raise refusal(401)

    async def _send(self, send: Send, token: str) -> int:
        async with client.file(self.link.origin, self.path, token=token) as file:
            if file.status == 401:
                return 401
            if file.status != 200:
                raise refusal(file.status)
            inline = file.content_type in INLINE_TYPES
            headers = {
                "content-type": file.content_type if inline else DEFAULT_CONTENT_TYPE,
                "content-disposition": content_disposition(_file_name(file.disposition), inline),
                "x-content-type-options": "nosniff",
                "content-security-policy": "default-src 'none'; sandbox",
                "cross-origin-resource-policy": "same-origin",
                "cache-control": "private, no-store",
            }
            # Only what starts well is started: before the first bytes it can still be refused.
            first = await anext(file.chunks, b"")
            await send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [(k.encode(), v.encode("latin-1")) for k, v in headers.items()],
                }
            )
            await send({"type": "http.response.body", "body": first, "more_body": True})
            async for chunk in file.chunks:
                await send({"type": "http.response.body", "body": chunk, "more_body": True})
            await send({"type": "http.response.body", "body": b"", "more_body": False})
            return 200
