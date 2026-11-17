"""Helpers of the messaging tests: build conversations and messages through the API."""

from httpx import Response

from .conftest import Actor


async def create_channel(actor: Actor, project_id: str, name: str = "general", **fields) -> dict:
    response = await actor.client.post(
        f"/projects/{project_id}/channels", json={"name": name, **fields}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def open_direct(actor: Actor, workspace_id: str, *others: Actor) -> dict:
    response = await actor.client.post(
        f"/workspaces/{workspace_id}/direct-conversations",
        json={"user_ids": [str(other.id) for other in others]},
    )
    assert response.status_code in (200, 201), response.text
    return response.json()


async def add_member(manager: Actor, conversation: dict, actor: Actor, **fields) -> Response:
    return await manager.client.put(
        f"/conversations/{conversation['id']}/members/{actor.id}", json=fields
    )


async def join(actor: Actor, conversation: dict) -> None:
    response = await actor.client.post(f"/conversations/{conversation['id']}/join")
    assert response.status_code == 200, response.text


async def my_conversations(actor: Actor, workspace_id: str) -> dict[str, dict]:
    """The conversations the actor is a member of, by id."""
    response = await actor.client.get(f"/workspaces/{workspace_id}/conversations")
    assert response.status_code == 200, response.text
    return {item["id"]: item for item in response.json()}


async def post(actor: Actor, conversation: dict, body: str = "hello", **fields) -> dict:
    response = await actor.client.post(
        f"/conversations/{conversation['id']}/messages", json={"body": body, **fields}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def history(actor: Actor, conversation: dict, *, system: bool = False, **params) -> dict:
    """A page of history: what people wrote, and with ``system`` what happened to the
    conversation too (joins, renames)."""
    response = await actor.client.get(
        f"/conversations/{conversation['id']}/messages", params=params
    )
    assert response.status_code == 200, response.text
    page = response.json()
    if not system:
        page["items"] = [item for item in page["items"] if item["author_kind"] != "system"]
    return page


def mention(actor: Actor) -> str:
    return f"[[user:{actor.id}]]"
