"""People limited to some projects: of the open ones, only those they were added to."""

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.ask.provenance import private_projects
from syna.workspaces.invites import invitation_email
from syna.workspaces.models import Invite, Project, Workspace

from .conftest import Actor, Api, World
from .messaging import create_channel, post
from .test_guests import invite_guest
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


async def test_a_choice_made_on_old_projects_is_refused(world: World) -> None:
    alpha, beta = await new_project(world, "Alpha"), await new_project(world, "Beta")
    await limit(world, world.editor, alpha, beta)
    read = {
        "all_projects": False,
        "projects": [{"project_id": id, "role": None} for id in (alpha, beta)],
    }
    # Beta is taken away meanwhile: a choice that still holds it does not bring it back.
    await limit(world, world.editor, alpha, before=read)
    refused = await limit(world, world.editor, alpha, beta, before=read, status=409)
    assert refused["code"] == "member.projects_changed"
    assert await reached(world, world.editor) == {alpha}
    # So does one made while the person reached every open project.
    now = {"all_projects": True, "projects": [{"project_id": alpha, "role": None}]}
    await limit(world, world.editor, beta, before=now, status=409)
    assert await reached(world, world.editor) == {alpha}


async def test_an_open_project_made_private_meanwhile_is_not_given(world: World) -> None:
    alpha, beta = await new_project(world, "Alpha"), await new_project(world, "Beta")
    read = {"all_projects": True, "projects": [], "open_projects": [alpha, beta]}
    closed = await world.owner.client.patch(f"/projects/{beta}", json={"visibility": "private"})
    assert closed.status_code == 200, closed.text
    refused = await limit(world, world.editor, alpha, beta, before=read, status=409)
    assert refused["code"] == "member.projects_changed"
    assert beta not in await reached(world, world.editor)
    # Without it the choice stands, and so does the private one asked for as such.
    await limit(world, world.editor, alpha, before=read)
    now = {"all_projects": False, "projects": [{"project_id": alpha, "role": None}]}
    await limit(world, world.editor, alpha, beta, before={**now, "open_projects": [alpha]})
    assert await reached(world, world.editor) == {alpha, beta}


async def test_a_guest_is_given_no_projects(api: Api, world: World) -> None:
    channel = await create_channel(world.editor, world.general, "partners")
    guest = await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", channel)
    refused = await limit(world, guest, world.secret, status=409)
    assert refused["code"] == "member.guest_role"
    # Opening a project does not let guests in: they are not counted among who gains it.
    preview = await world.owner.client.patch(
        f"/projects/{world.secret}", json={"visibility": "workspace", "dry_run": True}
    )
    gained = preview.json()["visibility_change"]["gained_access"]
    assert "guest" not in {entry["role"] for entry in gained}


async def test_a_template_of_a_project_not_everyone_opens_keeps_no_text(
    world: World, db: AsyncSession
) -> None:
    alpha, beta = await new_project(world, "Alpha"), await new_project(world, "Beta")
    page = await create_page(world.owner, beta, "Plan")
    body = {"name": "Way of working", "include_content": True}
    template = {"name": "Plan", "shared": True}
    saved = await world.owner.client.post(f"/pages/{page['id']}/templates", json=template)
    assert saved.status_code == 201, saved.text

    async def only_in() -> str | None:
        listed = await world.owner.client.get(f"/workspaces/{world.acme}/page-templates")
        [found] = [item for item in listed.json() if item["id"] == saved.json()]
        return found["project_id"]

    assert await only_in() is None
    await limit(world, world.editor, alpha)
    assert await only_in() == beta
    # What an agent reads there is not marked private: the people who read it stay the same.
    private = await private_projects(db, world.owner.id)
    assert (uuid.UUID(world.secret) in private, uuid.UUID(beta) in private) == (True, False)
    refused = await world.owner.client.post(f"/projects/{beta}/project-templates", json=body)
    assert (refused.status_code, refused.json()["code"]) == (
        409,
        "project_template.private_content",
    )


@pytest.mark.parametrize(("language", "words"), [("en", "you are added to"), ("it", "a cui vieni")])
async def test_the_invitation_by_email_says_only_some_projects(
    world: World, db: AsyncSession, language: str, words: str
) -> None:
    alpha = await new_project(world, "Alpha")
    created = await world.owner.client.post(
        f"/workspaces/{world.acme}/invites",
        json={
            "email": "few@example.com",
            "role": "viewer",
            "clearance_rank": 0,
            "all_projects": False,
            "projects": [{"project_id": alpha}],
        },
    )
    invite = await db.get_one(Invite, uuid.UUID(created.json()["id"]))
    workspace = await db.get_one(Workspace, invite.workspace_id)
    sent = invitation_email(invite, workspace, None, "https://x", invitee_language=language)
    assert words in sent.text
    assert "open to the whole" not in sent.text
    assert "aperti a tutto" not in sent.text
