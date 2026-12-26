"""Requests to another Syna server: the only place that makes them.

Whatever comes back was written by someone else's server. An answer is read only when it is
what was asked for (JSON, or a file), whole, not compressed, within a size and a time, and
from the very address asked: a redirect is a failure. Every request has its own client, so
no cookie or connection of one person serves another, and carries only the headers written
here. Addresses are checked by ``syna.net`` when the connection is made.
"""

import asyncio
import json
import re
from collections.abc import AsyncIterator, Callable, Hashable, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx

from syna import net
from syna.config import get_settings
from syna.linked.limits import Slots

CONNECT_TIMEOUT = 5.0
# The longest silence, and the longest whole answer, in seconds.
READ_TIMEOUT = 10.0
ANSWER_TIMEOUT = 20.0
FILE_TIMEOUT = 600.0
# Once parsed, an answer made to be so takes some twenty-five times its size.
MAX_ANSWER_BYTES = 2 * 1024 * 1024
# The text of a page: the only one that may need more.
MAX_PAGE_BYTES = 4 * 1024 * 1024
# From here on an answer is long: few arrive at the same time, for one person and for all of
# them, and they are parsed one by one.
LONG_ANSWER_BYTES = 128 * 1024
_long_of_person = Slots(2)
_long_of_all = Slots(8)
_parsing = Slots(1)
MAX_FILE_BYTES = 200 * 1024 * 1024

Failure = Literal["unreachable", "slow", "blocked", "invalid"]


class LinkFailure(Exception):
    """The other server gave no answer that can be used. ``reason`` says what happened, in
    words of ours: nothing it sent is repeated."""

    def __init__(self, reason: Failure) -> None:
        super().__init__(reason)
        self.reason: Failure = reason


@dataclass(frozen=True, slots=True)
class Answer:
    status: int
    # The JSON of the body, or what was built of it; None when there is none.
    body: Any


def allowlist() -> net.Allowlist:
    return net.Allowlist.parse(get_settings().linked_allowed_hosts)


def check_origin(origin: str) -> None:
    """Refuse an address no request may go to, before anything is resolved."""
    try:
        net.check_url(origin, allow=allowlist())
    except ValueError:
        raise LinkFailure("blocked") from None


def _headers(token: str | None, accept: str) -> dict[str, str]:
    headers = {
        "Accept": accept,
        # A compressed answer could grow without limit once read.
        "Accept-Encoding": "identity",
        "User-Agent": "Syna",
    }
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    return headers


@asynccontextmanager
async def _exchange(
    origin: str, method: str, path: str, *, within: float, **request: Any
) -> AsyncIterator[httpx.Response]:
    """Send a request and hold its answer open, unread."""
    check_origin(origin)
    if not path.startswith("/") or urlsplit(origin + path).netloc != urlsplit(origin).netloc:
        raise LinkFailure("invalid")
    try:
        async with (
            asyncio.timeout(within),
            net.guarded_client(
                allowlist(), timeout=httpx.Timeout(READ_TIMEOUT, connect=CONNECT_TIMEOUT)
            ) as http,
            http.stream(method, origin + path, **request) as response,
        ):
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                raise LinkFailure("invalid")
            if 300 <= response.status_code < 400:
                raise LinkFailure("invalid")
            yield response
    except (TimeoutError, httpx.TimeoutException):
        raise LinkFailure("slow") from None
    except net.BlockedDestination:
        # Also a name that does not resolve: which of the two is nobody's business.
        raise LinkFailure("unreachable") from None
    except (httpx.HTTPError, httpx.InvalidURL, httpx.StreamError, OSError):
        raise LinkFailure("unreachable") from None


async def _limited(response: httpx.Response, limit: int) -> AsyncIterator[bytes]:
    """The body as sent, given up on when it is longer than ``limit``."""
    declared = response.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise LinkFailure("invalid")
    size = 0
    async for chunk in response.aiter_raw():
        size += len(chunk)
        if size > limit:
            raise LinkFailure("invalid")
        yield chunk


_HALF_CHARACTER = re.compile(rb"\\u[dD][89a-fA-F]")


def _no_constant(_: str) -> None:
    raise ValueError("NaN and Infinity are not JSON")


def _json(body: bytes) -> Any:
    try:
        value = json.loads(body, parse_constant=_no_constant)
        # Half a character (a lone surrogate) reads well and then cannot be written.
        if _HALF_CHARACTER.search(body):
            json.dumps(value, ensure_ascii=False).encode()
    except (ValueError, RecursionError):
        raise LinkFailure("invalid") from None
    return value


async def call(
    origin: str,
    method: Literal["GET", "POST", "PATCH"],
    path: str,
    *,
    token: str | None = None,
    params: Mapping[str, str | int | bool] | None = None,
    body: Any = None,
    form: Mapping[str, str] | None = None,
    build: Callable[[Any], Any] | None = None,
    limit: int | None = None,
    owner: Hashable = None,
) -> Answer:
    """Ask for JSON. An answer of any status comes back, except a redirect.

    What a good one carries is given to ``build``, off the event loop when it is long.
    ``owner``: whose request it is."""
    async with AsyncExitStack() as room:
        async with _exchange(
            origin,
            method,
            path,
            within=ANSWER_TIMEOUT,
            headers=_headers(token, "application/json"),
            params=dict(params or {}),
            json=body,
            data=dict(form) if form is not None else None,
        ) as response:
            content, long = bytearray(), False
            async for chunk in _limited(response, limit or MAX_ANSWER_BYTES):
                if not long and len(content) + len(chunk) > LONG_ANSWER_BYTES:
                    long = True
                    await room.enter_async_context(_long_of_person.one(owner))
                    await room.enter_async_context(_long_of_all.one())
                content += chunk
        status = response.status_code
        if not content:
            return Answer(status, None)
        kind = response.headers.get("content-type", "").split(";")[0].strip().lower()
        if kind != "application/json":
            # An error page of a proxy in front of it still says how the request ended.
            if status >= 400:
                return Answer(status, None)
            raise LinkFailure("invalid")

        def read() -> Any:
            value = _json(bytes(content))
            return build(value) if build is not None and status < 300 else value

        if not long:
            return Answer(status, read())
        # Nothing here waits for the other server any more.
        await room.enter_async_context(_parsing.one())
        return Answer(status, await asyncio.to_thread(read))


@dataclass(frozen=True, slots=True)
class File:
    status: int
    content_type: str
    disposition: str
    chunks: AsyncIterator[bytes]


@asynccontextmanager
async def file(origin: str, path: str, *, token: str) -> AsyncIterator[File]:
    """Ask for a file, read by whoever holds the context, as it arrives."""
    async with _exchange(
        origin, "GET", path, within=FILE_TIMEOUT, headers=_headers(token, "*/*")
    ) as response:
        yield File(
            status=response.status_code,
            content_type=response.headers.get("content-type", "").split(";")[0].strip().lower(),
            disposition=response.headers.get("content-disposition", ""),
            chunks=_limited(response, MAX_FILE_BYTES),
        )
