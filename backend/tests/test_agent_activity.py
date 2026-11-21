"""Personal agent activity only reveals the signed-in person's readable writes."""

import pytest

from syna.mcp.server import rate_limit

from .conftest import Api, World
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
    assert after["revoked_tokens"][0]["id"] == token["id"]
    assert after["revoked_tokens"][0]["name"] == "Coding tools"
    assert (await browser.get(f"/pages/{page_id}")).status_code == 200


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
