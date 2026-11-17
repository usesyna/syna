"""A personal access token never grants privileges nor weakens a protection."""

from httpx import AsyncClient

from .conftest import Api, World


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
        await token.post(
            f"/workspaces/{world.acme}/invites",
            json={"email": "new@example.com", "role": "editor", "clearance_rank": 0},
        ),
        await token.post(
            f"{project}/members", json={"user_id": str(world.editor.id), "role": "viewer"}
        ),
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
