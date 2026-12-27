"""People from outside the company: some projects, and only the people of those."""

import uuid

import httpx
import pytest

from syna import realtime
from syna.ask import who
from syna.db import SessionLocal
from syna.messaging import presence
from syna.permissions import Principal
from syna.workspaces import people

from .ask_support import install_models
from .automation_support import run_due
from .conftest import Actor, Api, World
from .database_support import add_property, create_database, create_row
from .messaging import create_channel, open_direct
from .search_support import run_jobs
from .test_ends import add, update_member
from .test_groups import accept, change, invite, new_group, opens, person, state
from .test_guests import invite_guest
from .test_mcp import connect, ok, token
from .test_sharing import page
from .test_who_knows import choose, suggested, turn_on, written


@pytest.fixture
async def external(world: World, api: Api) -> Actor:
    """In Secret with the editor; the viewer of the workspace is not there."""
    assert (await add(world, world.editor, world.secret)).status_code == 201
    made = await api.join(world.owner, world.acme, "ext@partner.example.com", clearance_rank=10)
    answer = await update_member(
        world,
        made,
        all_projects=False,
        projects=[{"project_id": world.secret, "role": None}],
        is_external=True,
    )
    assert answer.status_code == 200, answer.text
    assert answer.json()["is_external"] is True
    return made


async def test_a_database_kept_for_some_names_only_who_they_know(
    world: World, external: Actor
) -> None:
    database = await create_database(world.owner, world.secret, "For some", level_rank=0)
    where = f"/databases/{database['id']}"
    assert (await add(world, world.viewer, world.secret)).status_code == 201
    both = sorted(ids(external, world.viewer))
    limited = await world.owner.client.patch(where, json={"restricted_to": both})
    assert limited.is_success, limited.text
    assert sorted((await external.client.get(where)).json()["restricted_to"]) == both
    # Suspended, the viewer is nobody the external person meets.
    await update_member(world, world.viewer, status="suspended")
    assert (await external.client.get(where)).json()["restricted_to"] == [str(external.id)]
    assert sorted((await world.owner.client.get(where)).json()["restricted_to"]) == both


async def test_the_memory_of_a_row_names_who_its_reader_knows(
    world: World, api: Api, external: Actor, monkeypatch: pytest.MonkeyPatch
) -> None:
    chat = install_models(monkeypatch)
    gone = await api.join(world.owner, world.acme, "quintilia@example.com", clearance_rank=10)
    assert (await add(world, gone, world.secret)).status_code == 201
    database = await create_database(world.owner, world.secret, "Tasks", level_rank=0)
    who = await add_property(world.owner, database, "Who", "person")
    both = [str(world.editor.id), str(gone.id)]
    await create_row(world.owner, database, "Paint the fence", values={who["id"]: both})
    await create_row(world.owner, database, "Paint the door", values={who["id"]: both[:1]})
    assert (await update_member(world, gone, all_projects=False, projects=[])).is_success
    await run_due()
    name = (await world.editor.client.get("/auth/me")).json()["user"]["name"]
    listed = (await world.owner.client.get("/memory/items", params={"kind": "page"})).json()
    mirrors = {entry["title"]: entry["id"] for entry in listed["items"]}
    item = f"/memory/items/{mirrors['Paint the fence']}"
    ask_it = {"question": "Who paints the fence?", "workspace_id": world.acme}

    async def found(reader: Actor, query: str) -> list[str]:
        answer = await reader.client.get("/search", params={"q": query})
        assert answer.status_code == 200, answer.text
        return sorted(hit["title"] for hit in answer.json()["hits"])

    async def told(reader: Actor) -> list[str]:
        """What each place that gives the text of the row says of it."""
        texts = [(await reader.client.get(item)).text]
        texts.append((await reader.client.get("/memory/items", params={"q": "fence"})).text)
        texts.append((await reader.client.get("/search", params={"q": "fence"})).text)
        chat.requests.clear()
        answered = await reader.client.post("/ask", json=ask_it)
        texts.append(answered.text + str(chat.requests))
        _, made = await api.token(reader, name="tools")
        async with connect(made["token"]) as client:
            texts.append((await ok(client, "search", query="fence")).dump())
            texts.append(
                (await ok(client, "get_memory_item", id=mirrors["Paint the fence"])).dump()
            )
        assert not [text[:900] for text in texts if "fence" not in text]
        return texts

    # Colleagues find and read everybody.
    assert await found(world.owner, "Quintilia") == ["Paint the fence"]
    assert not [text for text in await told(world.owner) if "Quintilia" not in text]
    # Who is outside reads the same row with the people they know, and finds it by its words.
    texts = await told(external)
    assert not [text for text in texts if "quintilia" in text.lower()]
    assert name in texts[0]
    assert await found(external, "Quintilia") == []
    assert await found(external, "fence Quintilia") == []
    assert await found(external, "fence") == ["Paint the fence"]
    assert await found(external, name) == ["Paint the door", "Paint the fence"]
    # Nor does a rule of theirs tell it by what it would match.
    draft = {
        "project_id": world.secret,
        "trigger": {"type": "memory_item"},
        "action": {"type": "classify", "labels": ["x"]},
    }
    for word, count in (("Quintilia", 0), ("fence", 1)):
        answer = await external.client.post(
            f"/workspaces/{world.acme}/automation-rules/matches",
            json=draft | {"conditions": {"text_contains": word}},
        )
        assert answer.status_code == 200, answer.text
        assert len(answer.json()["items"]) == count
    # What was read for them is not what is kept.
    assert "Quintilia" in (await world.owner.client.get(item)).text


async def members(actor: Actor, workspace_id: str) -> set[str]:
    found = await actor.client.get(f"/workspaces/{workspace_id}/members")
    assert found.status_code == 200, found.text
    return {one["user_id"] for one in found.json()}


def ids(*actors: Actor) -> set[str]:
    return {str(actor.id) for actor in actors}


def code(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["code"]


async def test_only_who_is_limited_to_some_projects_is_external(
    world: World, external: Actor
) -> None:
    refused = (409, "member.external_limited")
    assert code(await update_member(world, world.editor, is_external=True)) == refused
    assert code(await update_member(world, external, all_projects=True)) == refused
    assert code(await update_member(world, external, role="admin")) == refused
    group = await new_group(world, "Partners", external)
    answer = await world.owner.client.put(
        f"/workspaces/{world.acme}/groups/{group['id']}",
        json={
            "name": group["name"],
            "people": [person(external, is_responsible=True)],
            "projects": [],
            "revision": group["revision"],
        },
    )
    assert code(answer) == (422, "group.external_responsible")


async def test_they_administer_nothing(world: World, external: Actor) -> None:
    refused = (409, "access.external_admin")
    answer = await world.owner.client.post(
        f"/projects/{world.general}/members", json={"user_id": str(external.id), "role": "admin"}
    )
    assert code(answer) == refused
    place = f"/projects/{world.secret}/members/{external.id}"
    assert code(await world.owner.client.patch(place, json={"role": "admin"})) == refused
    managing = [{"project_id": world.secret, "role": "admin"}]
    answer = await update_member(world, external, projects=managing)
    assert code(answer) == refused

    # Neither by a group that comes to manage a project, nor by coming in one that does.
    group = await new_group(world, "Partners", external)
    url = f"/workspaces/{world.acme}/groups/{group['id']}/preview"
    answer = await world.owner.client.post(url, json=state(group, projects=managing))
    assert code(answer) == refused
    lead = await change(world, await new_group(world, "Leads"), projects=managing)
    url = f"/workspaces/{world.acme}/groups/{lead['id']}/preview"
    answer = await world.owner.client.post(url, json=state(lead, people=[person(external)]))
    assert code(answer) == refused

    # Nor is somebody who manages a project marked as external.
    assert (
        await update_member(world, world.viewer, all_projects=False, projects=managing)
    ).is_success
    assert code(await update_member(world, world.viewer, is_external=True)) == refused


async def test_an_invitation_has_them_administer_nothing(world: World, api: Api) -> None:
    refused = (422, "invite.external_limited")
    outside = {"role": "editor", "all_projects": False, "is_external": True}
    outside |= {"projects": [{"project_id": world.secret}]}
    managing = [{"project_id": world.secret, "role": "admin"}]
    lead = await change(world, await new_group(world, "Leads"), projects=managing)
    for more in ({"projects": managing}, {"group_ids": [lead["id"]]}):
        answer = await invite(world, world.owner, "nora@example.com", **outside | more)
        assert code(answer) == refused
    # A group that comes to manage a project while the invitation waits is left out of it.
    group = await new_group(world, "Partners")
    made = await invite(
        world, world.owner, "nora@example.com", **outside | {"group_ids": [group["id"]]}
    )
    assert made.status_code == 201, made.text
    await change(world, group, projects=managing)
    nora = await accept(world, api, made.json()["token"])
    listed = await nora.client.get(f"/workspaces/{world.acme}/projects")
    assert [(one["id"], one["role"]) for one in listed.json()] == [(world.secret, "editor")]


async def test_they_know_the_people_of_their_projects_and_no_other(
    world: World, api: Api, external: Actor
) -> None:
    known = ids(world.owner, world.admin, world.editor, external)
    assert await members(external, world.acme) == known
    present = await external.client.get(f"/workspaces/{world.acme}/presence")
    assert {one["user_id"] for one in present.json()} <= known
    credential = await token(api, external, workspace_id=world.acme, read_only=True)
    async with connect(credential) as client:
        listed = await ok(client, "list_members", workspace_id=world.acme)
    assert {one["id"] for one in listed.data["members"]} == known
    # Everybody else goes on seeing them all.
    assert await members(world.viewer, world.acme) == known | ids(world.viewer)

    # Whoever comes into the project is known, and is no more when they leave it.
    assert (await add(world, world.viewer, world.secret)).status_code == 201
    assert ids(world.viewer) <= await members(external, world.acme)
    left = await world.owner.client.delete(f"/projects/{world.secret}/members/{world.viewer.id}")
    assert left.status_code == 204
    assert await members(external, world.acme) == known


async def test_they_write_to_nobody_they_do_not_know(world: World, external: Actor) -> None:
    url = f"/workspaces/{world.acme}/direct-conversations"
    refused = await external.client.post(url, json={"user_ids": [str(world.viewer.id)]})
    nobody = await external.client.post(
        url, json={"user_ids": ["00000000-0000-4000-8000-000000000001"]}
    )
    # As for an id that belongs to nobody.
    assert code(refused) == code(nobody)
    assert await open_direct(external, world.acme, world.editor)

    # Who writes to them first is a person of their conversations.
    await open_direct(world.viewer, world.acme, external)
    assert ids(world.viewer) <= await members(external, world.acme)


async def test_a_group_opens_people_with_the_project(world: World, external: Actor) -> None:
    group = await new_group(world, "Partners", external)
    await change(world, group, projects=[opens(world.general)])
    # General is open to everyone: its people are all of them.
    assert ids(world.viewer) <= await members(external, world.acme)


async def test_presence_and_the_runs_of_agents_follow_the_same_rule(
    world: World, external: Actor
) -> None:
    acme = uuid.UUID(world.acme)
    async with SessionLocal() as session:
        both = {external.id, world.owner.id}
        for actor, told in ((world.viewer, {world.owner.id}), (world.editor, both)):
            to = realtime.to_person(acme, actor.id)
            assert set(await presence._people_who_see(session, to, both)) == told
        # An agent that works for them knows no more than they do.
        agent = Principal(user_id=world.owner.id, asked_by_id=external.id)
        found = await people.seen(session, agent, acme)
        assert found is not None
        assert world.viewer.id not in found
        assert await people.seen(session, Principal(user_id=world.owner.id), acme) is None


async def test_they_mention_nobody_they_do_not_know(world: World, external: Actor) -> None:
    channel = await create_channel(world.owner, world.secret, "partners")
    assert (await external.client.post(f"/conversations/{channel['id']}/join")).is_success
    said = await external.client.post(
        f"/conversations/{channel['id']}/messages",
        json={"body": f"[[user:{world.viewer.id}]] look", "client_id": "1"},
    )
    # The id stays as they wrote it: it has no name for them, and reaches nobody.
    assert said.status_code == 201, said.text
    assert "viewer" not in said.text.lower()
    told = await world.viewer.client.get("/notifications")
    assert told.json()["items"] == []


async def test_an_invitation_says_it_and_keeps_it(world: World, api: Api) -> None:
    body = {
        "email": "nora@partner.example.com",
        "role": "editor",
        "clearance_rank": 10,
        "is_external": True,
    }
    url = f"/workspaces/{world.acme}/invites"
    refused = await world.owner.client.post(url, json=body)
    assert code(refused) == (422, "invite.external_limited")
    body |= {"all_projects": False, "projects": [{"project_id": world.secret}]}
    refused = await world.owner.client.post(url, json=body | {"role": "admin"})
    assert code(refused) == (422, "invite.external_limited")
    made = await world.owner.client.post(url, json=body)
    assert made.status_code == 201, made.text
    client = api.client()
    shown = await client.get(f"/auth/invites/{made.json()['token']}")
    assert shown.json()["is_external"] is True
    joined = await client.post(
        f"/auth/invites/{made.json()['token']}/accept",
        json={"name": "Nora", "password": "a long enough password"},
    )
    assert joined.is_success, joined.text
    found = await client.get(f"/workspaces/{world.acme}/members")
    assert str(world.viewer.id) not in found.text
    listed = await world.owner.client.get(f"/workspaces/{world.acme}/members")
    assert [one["name"] for one in listed.json() if one["is_external"]] == ["Nora"]


async def test_no_longer_external_they_see_everybody(world: World, external: Actor) -> None:
    answer = await update_member(world, external, is_external=False)
    assert answer.status_code == 200, answer.text
    assert ids(world.viewer) <= await members(external, world.acme)


async def test_they_bring_to_a_conversation_only_who_they_know(
    world: World, external: Actor
) -> None:
    group = await open_direct(external, world.acme, world.editor, world.owner)
    url = f"/conversations/{group['id']}/members"
    refused = await external.client.put(f"{url}/{world.viewer.id}", json={"confirm_widening": True})
    assert code(refused) == (404, "conversation.participant_not_found")
    added = await external.client.put(f"{url}/{world.admin.id}", json={"confirm_widening": True})
    assert added.is_success, added.text


async def test_who_knows_tells_them_and_of_them_only_within_their_projects(
    world: World, external: Actor
) -> None:
    await turn_on(world)
    await written(world.editor, world.secret)
    await written(external, world.secret, "Dogane esterne")
    for actor in (world.admin, external):
        await choose(actor, world, suggested=True, ask_about="dogane")
    await run_jobs()
    assert list(await suggested(external, world)) == [world.editor.id]
    assert set(await suggested(world.editor, world)) == {world.admin.id, external.id}
    # Not in their project: not a word of them.
    assert list(await suggested(world.viewer, world)) == [world.admin.id]


async def test_who_knows_names_nobody_they_do_not_know(world: World, external: Actor) -> None:
    await turn_on(world)
    await written(world.editor, world.secret)
    await run_jobs()
    readers = [Principal(external.id), Principal(world.owner.id)]
    async with SessionLocal() as session:
        key = (uuid.UUID(world.acme), world.viewer.id)
        assert key in await who._suggestible(session, [key], None, readers[1:])
        assert not await who._suggestible(session, [key], None, readers)


async def test_who_a_page_is_shared_with_is_named_only_to_who_knows_them(
    world: World, api: Api, external: Actor
) -> None:
    channel = await create_channel(world.owner, world.general, "partners", level_rank=0)
    guest = await invite_guest(
        api, world.owner, world.acme, "gina@rival.example.com", channel, clearance_rank=0
    )
    brief = await page(world.owner, world.secret, "Brief", level_rank=0)
    given = await world.owner.client.put(f"/pages/{brief['id']}/grants/{guest.id}", json={})
    assert given.is_success, given.text
    level = {"level_rank": 10, "dry_run": True}
    for actor, hidden in ((world.editor, 0), (external, 1)):
        seen = (await actor.client.get(f"/pages/{brief['id']}/access")).json()
        change_ = (await actor.client.put(f"/pages/{brief['id']}/level", json=level)).json()
        for people_, told in ((seen["people"], seen), (change_["lost_access"], change_)):
            assert told["hidden_people"] == hidden
            assert (str(guest.id) in {one["user_id"] for one in people_}) is not bool(hidden)


async def test_the_members_of_a_project_are_who_they_know_without_the_groups_of_others(
    world: World, external: Actor
) -> None:
    url = f"/projects/{world.secret}/members"
    assert (await add(world, world.viewer, world.secret)).status_code == 201
    for name, people_ in (("Layoffs", [world.editor]), ("Partners", [world.editor, external])):
        group = await new_group(world, name, *people_)
        await change(world, group, projects=[opens(world.secret)])
    assert (await update_member(world, world.viewer, status="suspended")).is_success
    listed = (await external.client.get(url)).json()
    assert {one["user_id"]: one["groups"] for one in listed} == {
        str(world.editor.id): ["Partners"],
        str(external.id): ["Partners"],
    }
    whole = {one["user_id"]: one["groups"] for one in (await world.editor.client.get(url)).json()}
    assert whole[str(world.editor.id)] == ["Layoffs", "Partners"]
    assert str(world.viewer.id) in whole
