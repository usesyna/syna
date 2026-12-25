"""People limited to some projects: of the open ones, only those they were added to."""

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.workspaces.models import Project

from .conftest import Actor, Api, World
from .messaging import create_channel, post
from .test_pages import create as create_page
from .test_personal_memory import remember, remembered


async def new_project(world: World, name: str) -> str:
    response = await world.owner.client.post(
        f"/workspaces/{world.acme}/projects", json={"name": name, "default_level_rank": 0}
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def limit(world: World, actor: Actor, *project_ids: str, status: int = 200, **fields):
    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{actor.id}",
        json={
            "all_projects": False,
            "projects": [{"project_id": id, "role": None} for id in project_ids],
            **fields,
        },
    )
    assert response.status_code == status, response.text
    return response.json()


async def reached(world: World, actor: Actor) -> set[str]:
    response = await actor.client.get(f"/workspaces/{world.acme}/projects")
    assert response.status_code == 200, response.text
    return {project["id"] for project in response.json()}


async def readership(db: AsyncSession, project_id: str) -> str:
    return await db.scalar(select(permissions.readership()).where(Project.id == project_id))


async def test_a_member_limited_to_some_projects_reaches_only_those(world: World) -> None:
    alpha, beta = await new_project(world, "Alpha"), await new_project(world, "Beta")
    page = await create_page(world.owner, beta, "Beta plan")
    channel = await create_channel(world.owner, beta, "beta-talk")
    await post(world.owner, channel, "Only for beta")
    assert await reached(world, world.editor) == {world.general, alpha, beta}

    member = await limit(world, world.editor, alpha)
    assert member["all_projects"] is False
    assert await reached(world, world.editor) == {alpha}
    client = world.editor.client
    assert (await client.get(f"/projects/{beta}")).status_code == 404
    assert (await client.get(f"/pages/{page['id']}")).status_code == 404
    assert (await client.get(f"/conversations/{channel['id']}/messages")).status_code == 404
    # A new open project does not reach them either.
    await new_project(world, "Gamma")
    assert await reached(world, world.editor) == {alpha}

    opened = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}", json={"all_projects": True}
    )
    assert opened.json()["all_projects"] is True
    assert len(await reached(world, world.editor)) == 4


async def test_admins_reach_every_project_whatever_the_limit(world: World) -> None:
    await limit(world, world.admin)
    assert world.secret in await reached(world, world.admin)


async def test_the_projects_of_a_person_are_replaced_as_one_change(world: World) -> None:
    alpha, beta = await new_project(world, "Alpha"), await new_project(world, "Beta")
    await limit(world, world.editor, alpha, world.secret)
    assert await reached(world, world.editor) == {alpha, world.secret}
    # Another workspace's project, or one named twice, changes nothing.
    await limit(world, world.editor, beta, beta, status=422)
    assert await reached(world, world.editor) == {alpha, world.secret}
    await limit(world, world.editor, beta)
    assert await reached(world, world.editor) == {beta}
    events = await world.owner.client.get(
        f"/workspaces/{world.acme}/audit", params={"action": "member.change_projects"}
    )
    assert [event["metadata"]["to"] for event in events.json()["items"]] == ["some"]


async def test_an_invitation_to_some_projects(api: Api, world: World) -> None:
    alpha = await new_project(world, "Alpha")
    body = {"email": "few@example.com", "role": "editor", "clearance_rank": 10}
    url = f"/workspaces/{world.acme}/invites"
    refused = await world.owner.client.post(url, json={**body, "all_projects": False})
    assert (refused.status_code, refused.json()["code"]) == (422, "invite.no_project")
    created = await world.owner.client.post(
        url, json={**body, "all_projects": False, "projects": [{"project_id": alpha}]}
    )
    assert created.status_code == 201, created.text
    assert created.json()["all_projects"] is False
    token = created.json()["token"]
    anyone = api.client()
    info = (await anyone.get(f"/auth/invites/{token}")).json()
    assert (info["open_projects"], info["all_projects"]) == (0, False)
    assert [project["name"] for project in info["projects"]] == ["Alpha"]
    accepted = await anyone.post(
        f"/auth/invites/{token}/accept",
        json={"name": "Few", "password": "correct horse battery staple"},
    )
    assert accepted.status_code in (200, 201), accepted.text
    projects = (await anyone.get(f"/workspaces/{world.acme}/projects")).json()
    assert [project["id"] for project in projects] == [alpha]


async def test_an_open_project_someone_does_not_reach_counts_as_private(
    world: World, db: AsyncSession
) -> None:
    alpha, beta = await new_project(world, "Alpha"), await new_project(world, "Beta")
    assert await readership(db, beta) == "workspace"
    await limit(world, world.editor, alpha)
    assert await readership(db, alpha) == "workspace"
    assert await readership(db, beta) == "private"
    await limit(world, world.editor, alpha, beta)
    assert await readership(db, beta) == "workspace"


@pytest.mark.parametrize("who", ["editor", "viewer"])
async def test_only_admins_change_who_is_limited(world: World, who: str) -> None:
    actor = getattr(world, who)
    response = await actor.client.patch(
        f"/workspaces/{world.acme}/members/{actor.id}", json={"all_projects": True}
    )
    assert response.status_code == 403


async def test_what_a_person_asked_to_remember_follows_their_projects(world: World) -> None:
    alpha, beta = await new_project(world, "Alpha"), await new_project(world, "Beta")
    first = await remember(world.editor, world.acme, "Short answers please")
    other = await remember(world.viewer, world.acme, "I read on the train")
    await limit(world, world.editor, alpha)
    assert [item["id"] for item in await remembered(world.editor)] == [first["id"]]
    second = await remember(world.editor, world.acme, "I work on Alpha")
    both = {first["id"], second["id"]}
    await limit(world, world.editor, beta)
    assert {item["id"] for item in await remembered(world.editor)} == both
    # They stay theirs alone wherever they are kept.
    assert [item["id"] for item in await remembered(world.viewer)] == [other["id"]]
    assert await remembered(world.owner) == []


async def test_who_is_limited_shows_in_the_access_overview_and_in_the_project(
    world: World,
) -> None:
    alpha = await new_project(world, "Alpha")
    await limit(world, world.editor, alpha)
    overview = (await world.owner.client.get(f"/workspaces/{world.acme}/access")).json()
    limited = {member["user_id"]: member["all_projects"] for member in overview["members"]}
    assert limited[str(world.editor.id)] is False
    assert limited[str(world.viewer.id)] is True
    [member] = (await world.owner.client.get(f"/projects/{alpha}/members")).json()
    assert (member["user_id"], member["all_projects"]) == (str(world.editor.id), False)
