"""Helpers of the bot and integration tests."""

import asyncio
import json
from urllib.parse import quote

from httpx import AsyncClient, Response
from websockets.asyncio.client import connect

from .conftest import FRAME_TIMEOUT, Actor, Api, Stream, Streams


async def install_bot(admin: Actor, workspace_id: str, name: str = "Deploy bot", **fields) -> dict:
    response = await admin.client.post(
        f"/workspaces/{workspace_id}/bots", json={"name": name, **fields}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def bot_token(api: Api, admin: Actor, bot: dict) -> tuple[AsyncClient, str]:
    """A token of the bot; returns a client using it and the token."""
    response = await admin.client.post(f"/bots/{bot['id']}/tokens", json={"name": "ci"})
    assert response.status_code == 201, response.text
    token = response.json()["token"]
    return api.client(headers={"Authorization": f"Bearer {token}"}), token


async def add_bot(actor: Actor, conversation: dict, bot: dict) -> Response:
    return await actor.client.put(f"/conversations/{conversation['id']}/bots/{bot['id']}")


async def bot_post(client: AsyncClient, conversation: dict, body: str = "beep", **fields) -> dict:
    response = await client.post(
        f"/conversations/{conversation['id']}/messages", json={"body": body, **fields}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def bot_stream(streams: Streams, token: str, *, cursor: str | None = None) -> Stream:
    """The realtime stream of a bot, opened with its token, from a cursor it received."""
    target = streams.url + (f"?cursor={quote(cursor)}" if cursor is not None else "")
    socket = await connect(target, additional_headers={"Authorization": f"Bearer {token}"})
    stream = Stream(socket, json.loads(await asyncio.wait_for(socket.recv(), FRAME_TIMEOUT)))
    streams.open.append(stream)
    return stream
