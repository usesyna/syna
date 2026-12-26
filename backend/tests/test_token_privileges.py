"""A personal access token never grants privileges nor weakens a protection."""

import pytest
from httpx import AsyncClient

from .conftest import Api, World
from .connection_fakes import TOKEN, Scenario, install, item


async def refused(response) -> None:
    assert (response.status_code, response.json()["code"]) == (403, "auth.session_required")


async def test_a_token_cannot_grant_privileges_or_widen_settings(api: Api, world: World) -> None:
    token, _ = await api.token(world.owner)
    member = f"/workspaces/{world.acme}/members/{world.editor.id}"
    settings = f"/workspaces/{world.acme}/settings"
    lab = await api.create_project(world.owner, world.acme, "Lab", visibility="private")
    project = f"/projects/{lab['id']}"

    await refused(await token.patch(member, json={"role": "admin"}))
    await refused(await token.patch(member, json={"role": "owner"}))
    await refused(await token.patch(member, json={"clearance_rank": 20}))
    await refused(
        await token.post(
            f"/workspaces/{world.acme}/invites",
            json={"email": "boss@example.com", "role": "admin", "clearance_rank": 0},
        )
    )
    await refused(
        await token.post(
            f"/workspaces/{world.acme}/invites/bulk",
            json={"emails": ["high@example.com"], "role": "viewer", "clearance_rank": 20},
        )
    )
    await refused(await token.patch(settings, json={"public_links": "editors"}))
    await refused(
        await token.patch(project, json={"visibility": "workspace", "confirm_widening": True})
    )
    await refused(
        await token.post(
            f"{project}/members", json={"user_id": str(world.editor.id), "role": "admin"}
        )
    )
    await refused(
        await token.patch(f"/instance/users/{world.editor.id}", json={"is_instance_admin": True})
    )

    # Taking away, narrowing and previewing stay possible with a token.
    for response in (
        await token.patch(member, json={"role": "viewer", "clearance_rank": 0}),
        await token.patch(project, json={"visibility": "workspace", "dry_run": True}),
    ):
        assert response.status_code in (200, 201), response.text

    # The same grants from a browser session.
    await granted(world.owner.client, member, settings, project)


async def granted(client: AsyncClient, member: str, settings: str, project: str) -> None:
    for response in (
        await client.patch(member, json={"role": "admin", "clearance_rank": 20}),
        await client.patch(settings, json={"public_links": "editors"}),
        await client.patch(project, json={"visibility": "workspace", "confirm_widening": True}),
    ):
        assert response.status_code == 200, response.text


async def test_a_token_cannot_raise_the_external_processing_ceiling(api: Api, world: World) -> None:
    settings = f"/workspaces/{world.acme}/settings"
    lowered = await world.owner.client.patch(settings, json={"external_processing_max_rank": 10})
    assert lowered.status_code == 200, lowered.text
    token, _ = await api.token(world.owner)

    await refused(await token.patch(settings, json={"external_processing_max_rank": 20}))
    await refused(await token.patch(settings, json={"external_processing_max_rank": None}))
    lower = await token.patch(settings, json={"external_processing_max_rank": 0})
    assert lower.status_code == 200, lower.text


async def test_a_token_never_invites_nor_renews_an_invitation_link(api: Api, world: World) -> None:
    """Any invitation adds a reader of the workspace, the minimum one included."""
    token, _ = await api.token(world.owner)
    invites = f"/workspaces/{world.acme}/invites"
    nested = {"projects": [{"project_id": world.secret, "role": "admin"}]}
    minimal = {"email": "plain@example.com", "role": "viewer", "clearance_rank": 0}

    await refused(await token.post(invites, json={**minimal, **nested}))
    await refused(
        await token.post(invites, json={**minimal, "projects": [{"project_id": world.secret}]})
    )
    await refused(
        await token.post(
            f"{invites}/bulk",
            json={"emails": ["a@example.com"], "role": "viewer", "clearance_rank": 0, **nested},
        )
    )
    await refused(await token.post(invites, json=minimal))
    await refused(
        await token.post(
            f"{invites}/bulk",
            json={"emails": ["b@example.com"], "role": "viewer", "clearance_rank": 0},
        )
    )
    privileged = await world.owner.client.post(
        invites, json={**minimal, "email": "boss@example.com", **nested}
    )
    assert privileged.status_code == 201, privileged.text
    plain = await world.owner.client.post(invites, json=minimal)
    assert plain.status_code == 201, plain.text
    await refused(await token.post(f"{invites}/{privileged.json()['id']}/regenerate"))
    await refused(await token.post(f"{invites}/{plain.json()['id']}/regenerate"))
    pending = (await world.owner.client.get(invites)).json()
    assert sorted(invite["email"] for invite in pending) == [
        "boss@example.com",
        "plain@example.com",
    ]

    # A browser session invites and renews; a token does not withdraw either,
    # as what is assigned to the person can be beyond what it reaches.
    renewed = await world.owner.client.post(f"{invites}/{privileged.json()['id']}/regenerate")
    assert renewed.status_code == 200, renewed.text
    await refused(await token.delete(f"{invites}/{plain.json()['id']}"))
    revoked = await world.owner.client.delete(f"{invites}/{plain.json()['id']}")
    assert revoked.status_code == 204, revoked.text


async def test_a_token_cannot_reactivate_members_nor_raise_project_roles(
    api: Api, world: World
) -> None:
    token, _ = await api.token(world.owner)
    member = f"/workspaces/{world.acme}/members/{world.viewer.id}"
    lab = (await api.create_project(world.owner, world.acme, "Lab", visibility="private"))["id"]
    members = f"/projects/{lab}/members"

    suspended = await token.patch(member, json={"status": "suspended"})
    assert suspended.status_code == 200, suspended.text
    await refused(await token.patch(member, json={"status": "active"}))
    assert (await world.owner.client.patch(member, json={"status": "active"})).status_code == 200

    # Any membership gives access to the project.
    await refused(await token.post(members, json={"user_id": str(world.editor.id)}))
    await refused(
        await token.post(members, json={"user_id": str(world.editor.id), "role": "viewer"})
    )
    added = await world.owner.client.post(
        members, json={"user_id": str(world.editor.id), "role": "viewer"}
    )
    assert added.status_code == 201, added.text
    one = f"{members}/{world.editor.id}"
    await refused(await token.patch(one, json={"role": "editor"}))
    # The workspace role of the editor, back in place of viewer, is higher too.
    await refused(await token.patch(one, json={"role": None}))
    assert (await world.owner.client.patch(one, json={"role": "admin"})).status_code == 200
    lowered = await token.patch(one, json={"role": "viewer"})
    assert lowered.status_code == 200, lowered.text


async def test_a_token_cannot_show_the_workspace_publicly_or_choose_its_model(
    api: Api, world: World
) -> None:
    token, _ = await api.token(world.owner)
    settings = f"/workspaces/{world.acme}/settings"
    await refused(await token.patch(settings, json={"public_links_show_workspace": True}))
    await refused(
        await token.put(
            f"/workspaces/{world.acme}/models/chat",
            json={
                "provider": "openai_compatible",
                "model": "anything",
                "base_url": "https://models.example.com/v1",
                "api_key": "key",
            },
        )
    )
    shown = await world.owner.client.patch(settings, json={"public_links_show_workspace": True})
    assert shown.status_code == 200, shown.text
    hidden = await token.patch(settings, json={"public_links_show_workspace": False})
    assert hidden.status_code == 200, hidden.text


async def test_a_token_cannot_lower_a_level(api: Api, world: World) -> None:
    token, _ = await api.token(world.owner)
    page = await world.owner.client.post(
        f"/projects/{world.general}/pages", json={"title": "Plan", "level_rank": 20}
    )
    board = await world.owner.client.post(
        f"/projects/{world.general}/whiteboards", json={"title": "Board", "level_rank": 20}
    )
    note = await world.owner.client.post(
        "/memory/items", json={"project_id": world.general, "body": "Note", "level_rank": 20}
    )
    for created in (page, board, note):
        assert created.status_code == 201, created.text
    lower = {"level_rank": 0, "confirm_lowering": True}
    targets = (
        (f"/pages/{page.json()['id']}/level", lower),
        (f"/whiteboards/{board.json()['id']}/level", lower),
        (f"/memory/items/{note.json()['id']}/level", {"level_rank": 0, "lowering": True}),
    )
    for url, body in targets:
        await refused(await token.put(url, json=body))
        raised = await token.put(url, json={"level_rank": 30})
        assert raised.status_code == 200, raised.text
        assert (await world.owner.client.put(url, json=body)).status_code == 200


@pytest.fixture
def scenario(monkeypatch) -> Scenario:
    return install(monkeypatch, Scenario(pages=[[item(1)]]))


async def test_a_token_cannot_widen_what_a_connection_imports(
    api: Api, world: World, scenario: Scenario
) -> None:
    # The token reaches what the connection keeps for its owner alone.
    token, _ = await api.token(world.editor, include_conversations=True)
    created = await world.editor.client.post(
        f"/workspaces/{world.acme}/connections",
        json={
            "connector": "fake",
            "name": "Mine",
            "scope": "personal",
            "secrets": {"token": TOKEN},
        },
    )
    assert (created.status_code, created.json()["private"]) == (201, True), created.text
    url = f"/connections/{created.json()['id']}"

    await refused(await token.patch(url, json={"private": False}))
    raised = await token.patch(url, json={"level_rank": 10, "name": "Renamed"})
    assert raised.status_code == 200, raised.text
    await refused(await token.patch(url, json={"level_rank": 0}))
    shared = await world.editor.client.patch(url, json={"private": False})
    assert (shared.status_code, shared.json()["private"]) == (200, False), shared.text
    # Narrowing stays possible.
    narrowed = await token.patch(url, json={"private": True})
    assert (narrowed.status_code, narrowed.json()["private"]) == (200, True), narrowed.text


async def test_a_token_cannot_make_a_rule_act_as_its_owner(api: Api, world: World) -> None:
    token, _ = await api.token(world.admin)
    rule = {
        "name": "Outages",
        "trigger": {"type": "memory_item", "debounce_seconds": 0},
        "conditions": {"text_contains": "OUTAGE"},
        "action": {"type": "notify", "user_ids": [str(world.admin.id)]},
    }
    rules = f"/workspaces/{world.acme}/automation-rules"
    await refused(await token.post(rules, json=rule))
    created = await world.owner.client.post(rules, json=rule)
    assert created.status_code == 201, created.text
    url = f"/automation-rules/{created.json()['id']}"

    await refused(await token.post(f"{url}/take-ownership"))
    await refused(await token.patch(url, json={"conditions": {"text_contains": "INCIDENT"}}))
    # What does not change whose access it runs with stays possible.
    renamed = await token.patch(url, json={"name": "Outage alerts", "enabled": False})
    assert renamed.status_code == 200, renamed.text
    page = await world.admin.client.post(f"/projects/{world.general}/pages", json={"title": "P"})
    await refused(
        await token.post(
            f"/pages/{page.json()['id']}/living-blocks", json={"instruction": "Open risks"}
        )
    )
