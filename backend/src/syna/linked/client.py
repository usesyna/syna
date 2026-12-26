"""Requests to another Syna server: the only place that makes them.

Whatever comes back was written by someone else's server. An answer is read only when it is
what was asked for (JSON, or a file), whole, not compressed, within a size and a time, and
from the very address asked: a redirect is a failure. Every request has its own client, so
no cookie or connection of one person serves another, and carries only the headers written
here. Addresses are checked by ``syna.net`` when the connection is made.
"""

import asyncio
import json
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx

from syna import net
from syna.config import get_settings

CONNECT_TIMEOUT = 5.0
# The longest silence, and the longest whole answer, in seconds.
READ_TIMEOUT = 10.0
ANSWER_TIMEOUT = 20.0
FILE_TIMEOUT = 600.0
MAX_ANSWER_BYTES = 8 * 1024 * 1024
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
    # The JSON of the body, None when there is none.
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


def _no_constant(_: str) -> None:
    raise ValueError("NaN and Infinity are not JSON")


def _json(body: bytes) -> Any:
    try:
        value = json.loads(body, parse_constant=_no_constant)
        # Half a character (a lone surrogate) reads well and then cannot be written.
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
) -> Answer:
    """Ask for JSON. An answer of any status comes back, except a redirect."""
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
        content = b"".join([chunk async for chunk in _limited(response, MAX_ANSWER_BYTES)])
        if not content:
            return Answer(response.status_code, None)
        kind = response.headers.get("content-type", "").split(";")[0].strip().lower()
        if kind != "application/json":
            # An error page of a proxy in front of it still says how the request ended.
            if response.status_code >= 400:
                return Answer(response.status_code, None)
            raise LinkFailure("invalid")
        return Answer(response.status_code, _json(content))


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
