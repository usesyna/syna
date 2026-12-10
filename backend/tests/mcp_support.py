"""Helpers of the MCP tests: the SDK's client over HTTP, in process, against the API app."""

import contextlib
import json
from collections.abc import AsyncIterator
from typing import Any

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.types import Implementation

from syna.main import app
from syna.mcp import content
from syna.mcp.server import endpoint

# The public URL of the test instance (see conftest): the Host the server accepts.
BASE_URL = "http://localhost:5180"
MCP_URL = f"{BASE_URL}/mcp"


def http_client(token: str | None = None, **headers: str) -> httpx2.AsyncClient:
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    return httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app),
        base_url=BASE_URL,
        headers=headers,
        timeout=httpx2.Timeout(30.0, read=300.0),
    )


@contextlib.asynccontextmanager
async def connect(
    token: str,
    *,
    mode: str = "auto",
    structured: bool = True,
    client_info: Implementation | None = None,
) -> AsyncIterator[Client]:
    """An MCP client authenticated with a personal access token.

    The server sends text only; most tests read the data of a call, so structured results are
    switched on while the client is connected. A test of what a client gets on the wire passes
    ``structured=False``: the production default, text only.
    """
    before = content.STRUCTURED_RESULTS
    content.STRUCTURED_RESULTS = structured
    try:
        async with endpoint.running(), http_client(token) as http:
            transport = streamable_http_client(MCP_URL, http_client=http)
            async with Client(transport, mode=mode, client_info=client_info) as client:
                yield client
    finally:
        content.STRUCTURED_RESULTS = before


class Result:
    """What a tool call returned: structured content, text and the error flag."""

    def __init__(self, raw: Any) -> None:
        self.raw = raw
        self.data: dict = raw.structured_content or {}
        self.text: str = "\n".join(part.text for part in raw.content if part.type == "text")
        self.is_error: bool = bool(raw.is_error)

    @property
    def error(self) -> dict:
        """The refusal: from the data, or read from the text when results are text only."""
        assert self.is_error, self.text
        if "error" in self.data:
            return self.data["error"]
        code, _, message = self.text.split("\n\nError ", 1)[1].partition(": ")
        return {"code": code, "message": message}

    @property
    def wire_size(self) -> int:
        """The size of the result as the server serializes it for the client."""
        return len(self.raw.model_dump_json(by_alias=True, exclude_none=True).encode())

    def dump(self) -> str:
        """Everything the agent receives, as one string."""
        return json.dumps(self.data, default=str) + "\n" + self.text


async def call(client: Client, tool: str, **arguments: Any) -> Result:
    raw = await client.call_tool(tool, {k: v for k, v in arguments.items() if v is not None})
    return Result(raw)


async def ok(client: Client, tool: str, **arguments: Any) -> Result:
    result = await call(client, tool, **arguments)
    assert not result.is_error, result.text
    return result
