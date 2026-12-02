"""Personal agent activity only reveals the signed-in person's readable writes."""

import pytest

from syna.auth.token_usage import flush_token_usage
from syna.mcp.server import rate_limit

from .conftest import PASSWORD, Api, World
from .mcp_support import connect, ok


@pytest.fixture(autouse=True)
def _fresh_rate_limit() -> None:
    rate_limit.clear()


async def test_member_sees_own_writes_reports_and_revoked_token(api: Api, world: World) -> None:
    browser = world.editor.client
    credential, token = await api.token(world.editor, name="Coding tools")
    _, unrelated = await api.token(world.owner)
    assert token["suffix"] == token["token"][-4:]
    assert (await credential.get("/mcp/activity")).status_code == 403
    assert (await browser.get(f"/workspaces/{world.acme}/audit")).status_code == 403

    async with connect(unrelated["token"]) as client:
        await ok(client, "create_page", project_id=world.general, title="Another person's write")
    async with connect(token["token"]) as client:
        created = await ok(client, "create_page", project_id=world.general, title="Field notes")
        await ok(client, "give_feedback", kind="other", description="Private report text")
    page_id = created.data["page"]["id"]

    await flush_token_usage()
    listed = (await browser.get("/auth/tokens")).json()
    assert listed[0]["last_mcp_client"]
    assert "token" not in listed[0]
    response = await browser.get("/mcp/activity", params={"limit": 1})
    assert response.status_code == 200, response.text
    first = response.json()
    [feedback] = first["items"]
    assert feedback["action"] == "mcp.feedback"
    assert "Private report text" not in response.text
    assert first["weekly_writes"] == {token["id"]: 1}
    second = await browser.get("/mcp/activity", params={"limit": 1, "cursor": first["next_cursor"]})
    assert second.status_code == 200, second.text
    [write] = second.json()["items"]
    assert write["target_id"] == page_id
    assert write["metadata"]["tool"] == "create_page"
    assert write["metadata"]["client_name"]
    assert write["actor"]["token_id"] == token["id"]
    # An account-wide token of theirs is named to them, in their activity.
    assert write["actor"]["token_name"] == "Coding tools"
    assert second.json()["next_cursor"] is None

    matching = await api.audit(world.owner, world.acme, action="mcp.write")
    assert write["id"] in {entry["id"] for entry in matching}
    assert (await browser.get("/mcp/activity", params={"token_id": unrelated["id"]})).json()[
        "items"
    ] == []
    assert (await browser.delete(f"/auth/tokens/{token['id']}")).status_code == 204
    response = await browser.get("/mcp/activity")
    assert response.status_code == 200, response.text
    after = response.json()
    assert [item["action"] for item in after["items"]] == [
        "token.revoke",
        "mcp.feedback",
        "mcp.write",
    ]
    assert after["items"][0]["actor"]["email"] == world.editor.email
    assert after["revoked_tokens"][0]["id"] == token["id"]
    assert after["revoked_tokens"][0]["name"] == "Coding tools"
    assert (await browser.get(f"/pages/{page_id}")).status_code == 200


@pytest.mark.parametrize("membership_change", ["suspend", "remove"])
async def test_workspace_revocations_belong_to_the_token_owner(
    api: Api, world: World, membership_change: str
) -> None:
    browser = world.editor.client
    admin = world.admin.client
    member_url = f"/workspaces/{world.acme}/members/{world.editor.id}"
    _, token = await api.token(world.editor, name="Workspace agent", workspace_id=world.acme)
    _, project_token = await api.token(
        world.editor, name="Project agent", project_ids=[world.general]
    )
    _, global_token = await api.token(world.editor, name="Global agent")
    async with connect(token["token"]) as client:
        created = await ok(client, "create_page", project_id=world.general, title="Field notes")
    page_id = created.data["page"]["id"]

    if membership_change == "suspend":
        response = await admin.patch(member_url, json={"status": "suspended"})
        assert response.status_code == 200, response.text
    else:
        response = await admin.delete(member_url)
        assert response.status_code == 204, response.text

    response = await browser.get("/auth/tokens")
    assert response.status_code == 200, response.text
    assert [item["id"] for item in response.json()] == [global_token["id"]]

    response = await browser.get("/mcp/activity")
    assert response.status_code == 200, response.text
    activity = response.json()
    expected = {item["id"]: item["name"] for item in (token, project_token)}
    assert {item["id"]: item["name"] for item in activity["revoked_tokens"]} == expected
    assert len(activity["revoked_tokens"]) == 2
    assert {item["target_id"]: item["metadata"]["name"] for item in activity["items"]} == expected
    assert all(item["workspace_id"] is None for item in activity["items"])
    assert all(item["actor"] is None for item in activity["items"])
    assert activity["weekly_writes"] == {}

    audit = await api.audit(world.admin, world.acme, action="token.revoke")
    assert len(audit) == 2
    assert {item["target_id"] for item in audit} == expected.keys()
    assert all(item["actor"]["user_id"] == str(world.admin.id) for item in audit)
    assert all(
        item["actor"]["name"] and item["actor"]["email"] == world.admin.email for item in audit
    )
    assert all(item["metadata"]["user_id"] == str(world.editor.id) for item in audit)
    response = await browser.get(
        "/mcp/activity", params={"kind": "revoke", "token_id": token["id"]}
    )
    assert response.status_code == 200, response.text
    [revocation] = response.json()["items"]
    assert revocation["target_id"] == token["id"]
    assert revocation["metadata"] == {"name": token["name"]}
    assert revocation["actor"] is None
    for params in ({}, {"kind": "revoke", "token_id": token["id"]}):
        response = await admin.get("/mcp/activity", params=params)
        assert response.status_code == 200, response.text
        assert response.json()["items"] == []
        assert response.json()["revoked_tokens"] == []

    if membership_change == "suspend":
        response = await admin.patch(member_url, json={"status": "active"})
        assert response.status_code == 200, response.text
    else:
        await api.add(world.owner, world.acme, world.editor)

    response = await browser.get("/mcp/activity", params={"token_id": token["id"]})
    assert response.status_code == 200, response.text
    assert [(item["action"], item["target_id"]) for item in response.json()["items"]] == [
        ("token.revoke", token["id"]),
        ("mcp.write", page_id),
    ]


async def test_deactivation_revocations_belong_to_the_token_owner(api: Api, world: World) -> None:
    owner, editor = world.owner, world.editor
    _, scoped = await api.token(editor, name="Workspace agent", workspace_id=world.acme)
    _, unscoped = await api.token(editor, name="Global agent")
    expected = {token["id"]: token["name"] for token in (scoped, unscoped)}
    url = f"/instance/users/{editor.id}"

    for active in (False, True):
        response = await owner.client.patch(url, json={"is_active": active})
        assert response.status_code == 200, response.text
        assert response.json()["is_active"] is active
    response = await editor.client.post(
        "/auth/login", json={"email": editor.email, "password": PASSWORD}
    )
    assert response.status_code == 200, response.text
    assert (await editor.client.get("/auth/tokens")).json() == []

    response = await editor.client.get("/mcp/activity")
    assert response.status_code == 200, response.text
    activity = response.json()
    assert len(activity["items"]) == len(activity["revoked_tokens"]) == 2
    assert {item["id"]: item["name"] for item in activity["revoked_tokens"]} == expected
    assert {item["target_id"]: item["metadata"]["name"] for item in activity["items"]} == expected
    assert all(item["action"] == "token.revoke" for item in activity["items"])
    assert all(item["actor"] is None for item in activity["items"])
    assert (await owner.client.get("/mcp/activity")).json()["revoked_tokens"] == []

    [revocation] = await api.audit(owner, world.acme, action="token.revoke")
    assert revocation["target_id"] == scoped["id"]
    assert revocation["metadata"]["user_id"] == str(editor.id)


async def test_activity_and_counts_follow_current_clearance(api: Api, world: World) -> None:
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        visible = await ok(
            client, "create_page", project_id=world.general, title="Visible", level_rank=0
        )
        restricted = await ok(
            client, "create_page", project_id=world.general, title="Restricted", level_rank=10
        )
    visible_id = visible.data["page"]["id"]
    restricted_id = restricted.data["page"]["id"]
    raised = await world.owner.client.put(f"/pages/{restricted_id}/level", json={"level_rank": 30})
    assert raised.status_code == 200, raised.text

    personal = await world.editor.client.get("/mcp/activity")
    assert personal.status_code == 200, personal.text
    assert restricted_id not in personal.text
    assert [item["target_id"] for item in personal.json()["items"]] == [visible_id]
    assert personal.json()["weekly_writes"] == {token["id"]: 1}
    for filters in ({"kind": "write", "token_id": token["id"]}, {"limit": 1}):
        response = await world.editor.client.get("/mcp/activity", params=filters)
        assert response.status_code == 200, response.text
        assert response.json()["next_cursor"] is None
        assert restricted_id not in response.text
