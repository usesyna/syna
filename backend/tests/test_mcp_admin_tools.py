"""Workspaces, projects, the review inbox and sources through the MCP server, exactly as far as
the API lets the same token go: icons, creating and renaming projects, deciding on facts that
wait for review, and reading the sources of a project.

Nothing here changes who can read anything.
"""

import uuid

import pytest

from .conftest import Actor, Api, World
from .mcp_support import call, connect, ok


async def token(api: Api, actor: Actor, **fields) -> str:
    _, created = await api.token(actor, **fields)
    return created["token"]


async def mcp_writes(api: Api, world: World) -> list[tuple[str, str]]:
    """(tool, target) of the ``mcp.write`` entries of Acme, oldest first."""
    events = await api.audit(world.owner, world.acme, action="mcp.write")
    assert all(event["metadata"]["token_id"] for event in events)
    return [(event["metadata"]["tool"], event["target_id"]) for event in reversed(events)]


async def make_project_admin(world: World, actor: Actor, project_id: str) -> None:
    response = await world.owner.client.post(
        f"/projects/{project_id}/members", json={"user_id": str(actor.id), "role": "admin"}
    )
    assert response.status_code == 201, response.text


def _same_refusal(refused, nonexistent) -> None:
    assert refused.error == nonexistent.error, (refused.text, nonexistent.text)
    assert refused.text == nonexistent.text


# --- Icons ----------------------------------------------------------------------


async def test_a_workspace_icon_is_set_and_removed_by_who_administers_it(
    api: Api, world: World
) -> None:
    async with connect(await token(api, world.admin)) as client:
        done = await ok(client, "set_workspace_icon", workspace_id=world.acme, icon="🚀")
        listed = await ok(client, "list_workspaces")
        stored = (await world.owner.client.get(f"/workspaces/{world.acme}")).json()
        removed = await ok(client, "set_workspace_icon", workspace_id=world.acme)
    assert done.data["workspace"] == {"id": world.acme, "name": "Acme", "icon": "🚀"}
    assert "🚀" in done.text
    assert stored["icon"] == "🚀"
    icons = {w["id"]: w["icon"] for w in listed.data["workspaces"]}
    assert icons[world.acme] == "🚀"
    assert removed.data["workspace"]["icon"] is None
    assert (await world.owner.client.get(f"/workspaces/{world.acme}")).json()["icon"] is None
    # Audited as the API change, and as a write made through MCP with the token.
    assert await mcp_writes(api, world) == [
        ("set_workspace_icon", world.acme),
        ("set_workspace_icon", world.acme),
    ]
    changes = await api.audit(world.owner, world.acme, action="workspace.update")
    assert [e["metadata"]["changes"]["icon"] for e in reversed(changes)] == [
        {"from": None, "to": "🚀"},
        {"from": "🚀", "to": None},
    ]


async def test_only_an_admin_of_the_workspace_sets_its_icon(api: Api, world: World) -> None:
    async with connect(await token(api, world.owner)) as client:
        assert not (
            await call(client, "set_workspace_icon", workspace_id=world.acme, icon="🚀")
        ).is_error
    for actor in (world.editor, world.viewer):
        async with connect(await token(api, actor)) as client:
            if actor is world.viewer:
                # A viewer's token is not read-only: the tool is listed, the role refuses.
                assert "set_workspace_icon" in {t.name for t in (await client.list_tools()).tools}
            refused = await call(client, "set_workspace_icon", workspace_id=world.acme, icon="🌍")
        assert refused.error["code"] == "permission.role_required"
    assert (await world.owner.client.get(f"/workspaces/{world.acme}")).json()["icon"] == "🚀"
    assert len(await mcp_writes(api, world)) == 1


async def test_a_workspace_out_of_reach_answers_like_one_that_does_not_exist(
    api: Api, world: World
) -> None:
    async with connect(await token(api, world.admin)) as client:
        missing = await call(
            client, "set_workspace_icon", workspace_id=str(uuid.uuid4()), icon="🚀"
        )
        other = await call(client, "set_workspace_icon", workspace_id=world.other, icon="🚀")
    _same_refusal(other, missing)
    assert missing.error["code"] == "workspace.not_found"
    # A token limited to another workspace does not reach this one either.
    async with connect(await token(api, world.owner, workspace_id=world.other)) as client:
        elsewhere = await call(client, "set_workspace_icon", workspace_id=world.acme, icon="🚀")
    assert elsewhere.error["code"] == "workspace.not_found"
    assert (await world.owner.client.get(f"/workspaces/{world.acme}")).json()["icon"] is None
    assert await mcp_writes(api, world) == []


async def test_a_token_limited_to_projects_does_not_administer_the_workspace(
    api: Api, world: World
) -> None:
    limited = await token(api, world.admin, project_ids=[world.general])
    async with connect(limited) as client:
        refused = await call(client, "set_workspace_icon", workspace_id=world.acme, icon="🚀")
    assert refused.error["code"] == "permission.role_required"
    # A token capped at a level still administers it: levels play no part in an icon.
    async with connect(await token(api, world.admin, max_level_rank=0)) as client:
        capped = await ok(client, "set_workspace_icon", workspace_id=world.acme, icon="🚀")
    assert capped.data["workspace"]["icon"] == "🚀"


async def test_a_project_icon_is_set_and_removed_by_who_administers_it(
    api: Api, world: World
) -> None:
    await make_project_admin(world, world.editor, world.general)
    async with connect(await token(api, world.editor)) as client:
        done = await ok(client, "set_project_icon", project_id=world.general, icon="📚")
        listed = await ok(client, "list_projects", workspace_id=world.acme)
        stored = (await world.owner.client.get(f"/projects/{world.general}")).json()
        removed = await ok(client, "set_project_icon", project_id=world.general)
    assert done.data["project"]["icon"] == "📚"
    assert done.data["project"]["workspace"] == {"id": world.acme, "name": "Acme"}
    assert done.data["project"]["role"] == "admin"
    assert stored["icon"] == "📚"
    assert {p["id"]: p["icon"] for p in listed.data["projects"]}[world.general] == "📚"
    assert removed.data["project"]["icon"] is None
    assert (await world.owner.client.get(f"/projects/{world.general}")).json()["icon"] is None
    assert await mcp_writes(api, world) == [
        ("set_project_icon", world.general),
        ("set_project_icon", world.general),
    ]
    changes = await api.audit(world.owner, world.acme, action="project.change_icon")
    assert [(e["metadata"]["from"], e["metadata"]["to"]) for e in reversed(changes)] == [
        (None, "📚"),
        ("📚", None),
    ]


async def test_only_an_admin_of_the_project_sets_its_icon(api: Api, world: World) -> None:
    for actor in (world.editor, world.viewer):
        async with connect(await token(api, actor)) as client:
            refused = await call(client, "set_project_icon", project_id=world.general, icon="📚")
        assert refused.error["code"] == "permission.role_required"
    for actor in (world.admin, world.owner):
        async with connect(await token(api, actor)) as client:
            await ok(client, "set_project_icon", project_id=world.general, icon="📚")
    assert (await world.owner.client.get(f"/projects/{world.general}")).json()["icon"] == "📚"
    assert [tool for tool, _ in await mcp_writes(api, world)] == ["set_project_icon"] * 2


async def test_a_project_outside_the_limits_of_the_token_does_not_exist(
    api: Api, world: World
) -> None:
    async with connect(await token(api, world.admin, project_ids=[world.general])) as client:
        ours = await ok(client, "set_project_icon", project_id=world.general, icon="📚")
        outside = await call(client, "set_project_icon", project_id=world.secret, icon="🔒")
        missing = await call(client, "set_project_icon", project_id=str(uuid.uuid4()), icon="🔒")
    assert ours.data["project"]["icon"] == "📚"
    _same_refusal(outside, missing)
    assert missing.error["code"] == "project.not_found"
    async with connect(await token(api, world.owner, workspace_id=world.other)) as client:
        elsewhere = await call(client, "set_project_icon", project_id=world.general, icon="🔒")
    assert elsewhere.error["code"] == "project.not_found"
    assert (await world.owner.client.get(f"/projects/{world.secret}")).json()["icon"] is None
    # A token capped at a level still administers the project.
    async with connect(await token(api, world.admin, max_level_rank=0)) as client:
        capped = await ok(client, "set_project_icon", project_id=world.general, icon="🗂️")
    assert capped.data["project"]["icon"] == "🗂️"


@pytest.mark.parametrize("icon", ["star", ":party-parrot:", "A🙂", "1", "📄 📄", "é", "x" * 65])
async def test_only_a_standard_emoji_is_an_icon_of_a_workspace_or_project(
    api: Api, world: World, icon: str
) -> None:
    async with connect(await token(api, world.admin)) as client:
        workspace = await call(client, "set_workspace_icon", workspace_id=world.acme, icon=icon)
        project = await call(client, "set_project_icon", project_id=world.general, icon=icon)
    assert workspace.error["code"] == project.error["code"] == "request.invalid"
    assert (await world.owner.client.get(f"/workspaces/{world.acme}")).json()["icon"] is None
    assert (await world.owner.client.get(f"/projects/{world.general}")).json()["icon"] is None
    assert await mcp_writes(api, world) == []


@pytest.mark.parametrize("icon", ["🚀", "👩‍💻", "🇮🇹", "👍🏽", "1️⃣", "🗂️"])
async def test_the_emoji_of_the_picker_are_accepted_for_both(
    api: Api, world: World, icon: str
) -> None:
    async with connect(await token(api, world.admin)) as client:
        workspace = await ok(client, "set_workspace_icon", workspace_id=world.acme, icon=icon)
        project = await ok(client, "set_project_icon", project_id=world.general, icon=icon)
    assert workspace.data["workspace"]["icon"] == project.data["project"]["icon"] == icon


async def test_icon_tools_need_a_read_write_token(api: Api, world: World) -> None:
    async with connect(await token(api, world.owner, read_only=True)) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        workspace = await call(client, "set_workspace_icon", workspace_id=world.acme, icon="🚀")
        project = await call(client, "set_project_icon", project_id=world.general, icon="📚")
    assert not names & {"set_workspace_icon", "set_project_icon"}
    assert workspace.error["code"] == project.error["code"] == "tool.not_found"
    assert (await world.owner.client.get(f"/workspaces/{world.acme}")).json()["icon"] is None
    assert (await world.owner.client.get(f"/projects/{world.general}")).json()["icon"] is None
