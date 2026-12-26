"""Snippets: personal ones stay with their person, those of the workspace with its admins."""

import asyncio
import uuid

import pytest

from syna.snippets import service

from .conftest import Actor, Api, World
from .mcp_support import call, connect, ok


async def keep(
    actor: Actor, world: World, name: str, scope: str = "personal", body="Hello"
) -> dict:
    response = await actor.client.post(
        f"/workspaces/{world.acme}/snippets", json={"name": name, "body": body, "scope": scope}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def names(actor: Actor, world: World) -> list[tuple[str, str]]:
    response = await actor.client.get(f"/workspaces/{world.acme}/snippets")
    assert response.status_code == 200, response.text
    return [(snippet["scope"], snippet["name"]) for snippet in response.json()]


async def test_personal_snippets_are_nobody_elses(world: World) -> None:
    mine = await keep(world.viewer, world, "Signature", body="\nBest,\r\nVera\n")
    assert mine["body"] == "Best,\nVera"
    assert mine["can_edit"] is True
    await keep(world.owner, world, "Welcome", "workspace")
    assert await names(world.viewer, world) == [
        ("personal", "Signature"),
        ("workspace", "Welcome"),
    ]
    assert await names(world.owner, world) == [("workspace", "Welcome")]
    url = f"/workspaces/{world.acme}/snippets/{mine['id']}"
    for answer in (
        await world.owner.client.put(url, json={"name": "Taken", "body": "x"}),
        await world.owner.client.delete(url),
    ):
        assert (answer.status_code, answer.json()["code"]) == (404, "snippet.not_found")
    changed = await world.viewer.client.put(url, json={"name": "Sign", "body": "Bye"})
    assert (changed.json()["name"], changed.json()["body"]) == ("Sign", "Bye")
    assert (await world.viewer.client.delete(url)).status_code == 204
    assert await names(world.viewer, world) == [("workspace", "Welcome")]
    assert (await world.outsider.client.get(url.rsplit("/", 1)[0])).status_code == 404


async def test_only_admins_keep_those_of_the_workspace(world: World) -> None:
    shared = await keep(world.admin, world, "Welcome", "workspace")
    listed = await world.editor.client.get(f"/workspaces/{world.acme}/snippets")
    assert listed.json()[0]["can_edit"] is False
    url = f"/workspaces/{world.acme}/snippets"
    for answer in (
        await world.editor.client.post(url, json={"name": "x", "body": "x", "scope": "workspace"}),
        await world.editor.client.put(f"{url}/{shared['id']}", json={"name": "x", "body": "x"}),
        await world.editor.client.delete(f"{url}/{shared['id']}"),
    ):
        assert answer.status_code == 403
    log = await world.owner.client.get(
        f"/workspaces/{world.acme}/audit", params={"action": "snippet.create"}
    )
    assert [event["metadata"] for event in log.json()["items"]] == [{"name": "Welcome"}]


async def test_names_are_unique_in_each_scope(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    await keep(world.owner, world, "Welcome", "workspace")
    await keep(world.owner, world, "welcome")
    await keep(world.editor, world, "WELCOME")
    url = f"/workspaces/{world.acme}/snippets"
    again = await world.owner.client.post(url, json={"name": " WELCOME ", "body": "x"})
    assert (again.status_code, again.json()["code"]) == (409, "snippet.name_taken")
    blank = await world.owner.client.post(url, json={"name": "Blank", "body": " \n "})
    assert (blank.status_code, blank.json()["code"]) == (422, "snippet.empty")
    monkeypatch.setattr(service, "MAX_SNIPPETS", 1)
    full = await world.owner.client.post(url, json={"name": "More", "body": "x"})
    assert (full.status_code, full.json()["code"]) == (409, "snippet.too_many")


async def test_personal_snippets_go_with_the_membership(world: World) -> None:
    await keep(world.viewer, world, "Signature")
    removed = await world.owner.client.delete(f"/workspaces/{world.acme}/members/{world.viewer.id}")
    assert removed.is_success, removed.text


async def test_agents_list_and_save_with_the_role_of_the_person(world: World, api: Api) -> None:
    await keep(world.owner, world, "Welcome", "workspace", body="Hi **all**")
    _, created = await api.token(world.editor)
    async with connect(created["token"]) as client:
        listed = await ok(client, "list_snippets", workspace_id=world.acme)
        assert listed.data["snippets"][0]["body"] == "Hi **all**"
        saved = await ok(client, "save_snippet", workspace_id=world.acme, name="Mine", body="Text")
        snippet_id = saved.data["snippet"]["id"]
        await ok(
            client,
            "save_snippet",
            workspace_id=world.acme,
            snippet_id=snippet_id,
            name="Mine",
            body="Other text",
        )
        refused = await call(
            client,
            "save_snippet",
            workspace_id=world.acme,
            name="Ours",
            body="Text",
            scope="workspace",
        )
        assert refused.error["code"] == "permission.role_required"
        missing = await call(
            client,
            "save_snippet",
            workspace_id=world.acme,
            snippet_id=str(uuid.uuid4()),
            name="x",
            body="x",
        )
        assert missing.error["code"] == "snippet.not_found"
    assert await names(world.editor, world) == [("personal", "Mine"), ("workspace", "Welcome")]
    _, created = await api.token(world.editor, read_only=True)
    async with connect(created["token"]) as client:
        tools = {tool.name for tool in (await client.list_tools()).tools}
        assert "list_snippets" in tools
        assert "save_snippet" not in tools


async def test_a_token_limited_to_projects_reaches_no_personal_snippet(
    world: World, api: Api
) -> None:
    mine = await keep(world.editor, world, "Signature")
    await keep(world.owner, world, "Welcome", "workspace")
    client, created = await api.token(world.editor, project_ids=[world.general])
    url = f"/workspaces/{world.acme}/snippets"
    listed = await client.get(url)
    assert [snippet["name"] for snippet in listed.json()] == ["Welcome"]
    text = {"name": "Changed", "body": "x"}
    for answer, status, code in (
        (await client.post(url, json=text), 403, "permission.token_limited"),
        (await client.put(f"{url}/{mine['id']}", json=text), 404, "snippet.not_found"),
        (await client.delete(f"{url}/{mine['id']}"), 404, "snippet.not_found"),
    ):
        assert (answer.status_code, answer.json()["code"]) == (status, code)
    async with connect(created["token"]) as agent:
        listed = await call(agent, "list_snippets", workspace_id=world.acme)
        assert "Signature" not in str(listed)
        for wanted in ({}, {"snippet_id": mine["id"]}):
            refused = await call(agent, "save_snippet", workspace_id=world.acme, **text, **wanted)
            assert refused.error is not None
    assert await names(world.editor, world) == [("personal", "Signature"), ("workspace", "Welcome")]


async def test_a_token_limited_to_a_workspace_reaches_the_snippets_kept_there(
    world: World, api: Api
) -> None:
    await keep(world.editor, world, "Signature")
    made = await world.editor.client.post("/workspaces", json={"name": "Elsewhere"})
    assert made.status_code == 201, made.text
    client, _ = await api.token(world.editor, workspace_id=made.json()["id"])
    assert (await client.get(f"/workspaces/{world.acme}/snippets")).status_code == 404
    client, _ = await api.token(world.editor, workspace_id=world.acme)
    listed = await client.get(f"/workspaces/{world.acme}/snippets")
    assert [snippet["name"] for snippet in listed.json()] == ["Signature"]


@pytest.mark.parametrize("scope", ["personal", "workspace"])
async def test_the_cap_holds_for_snippets_added_together(
    world: World, monkeypatch: pytest.MonkeyPatch, scope: str
) -> None:
    monkeypatch.setattr(service, "MAX_SNIPPETS", 1)
    emit = service._emit

    async def slow(*args) -> None:
        await emit(*args)
        await asyncio.sleep(0.5)

    monkeypatch.setattr(service, "_emit", slow)
    url = f"/workspaces/{world.acme}/snippets"
    answers = await asyncio.gather(
        *(
            world.owner.client.post(url, json={"name": name, "body": "x", "scope": scope})
            for name in ("One", "Two", "Three")
        )
    )
    assert sorted(answer.status_code for answer in answers) == [201, 409, 409]
    assert len(await names(world.owner, world)) == 1
