"""Parts of the administration given to people who are not admins: what each can do, that it
is never more than what they have themselves, and that it ends when it is taken away."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import Response
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audit.models import AuditEvent
from syna.workspaces import invites
from syna.workspaces.models import Duty, Group, Invite, WorkspaceMember

from .agents_support import create_agent, setup
from .conftest import PASSWORD, Actor, Api, World
from .database_support import add_property, create_database, create_row
from .test_access import reach
from .test_ask_agent import ScriptedAgent, agent  # noqa: F401
from .test_groups import change, groups_of, new_group, opens, person, preview, state, url
from .test_invited_people import table
from .test_sharing import page, publish
from .test_switches import refusal, switch


async def give(world: World, actor: Actor, *duties: Duty) -> dict:
    return await put(world, world.owner, actor, 200, duties=list(duties))


async def put(world: World, by: Actor, actor: Actor, answer: int, /, **fields) -> dict:
    response = await by.client.patch(f"/workspaces/{world.acme}/members/{actor.id}", json=fields)
    assert response.status_code == answer, response.text
    return response.json()


@pytest.fixture
async def keeper(api: Api, world: World) -> Actor:
    """An editor up to 10 who looks after the people."""
    actor = await api.join(
        world.owner, world.acme, "keeper@example.com", role="editor", clearance_rank=10
    )
    await give(world, actor, Duty.PEOPLE)
    return actor


async def invited(world: World, actor: Actor, email: str = "new@example.com", **body) -> Response:
    return await actor.client.post(
        f"/workspaces/{world.acme}/invites",
        json={"email": email, "role": "viewer", "clearance_rank": 0, **body},
    )


# --- Who gives them ------------------------------------------------------------------


async def test_only_an_owner_gives_a_duty(api: Api, world: World, db: AsyncSession) -> None:
    refused = await put(world, world.admin, world.editor, 403, duties=["people"])
    assert refused["code"] == "permission.owner_only"
    token, _ = await api.token(world.owner)
    by_token = await token.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}", json={"duties": ["people"]}
    )
    assert by_token.status_code == 403

    await give(world, world.editor, Duty.AI, Duty.SECURITY)
    shown = (await world.editor.client.get(f"/workspaces/{world.acme}")).json()
    assert (shown["role"], shown["duties"]) == ("editor", ["ai", "security"])
    event = await db.scalar(select(AuditEvent).where(AuditEvent.action == "member.change_duties"))
    assert event is not None
    assert (event.details["from"], event.details["to"]) == ([], ["ai", "security"])


async def test_a_duty_is_for_editors_and_viewers_of_the_company(world: World) -> None:
    assert (await put(world, world.owner, world.admin, 409, duties=["ai"]))["code"] == (
        "member.duty_role"
    )
    await give(world, world.editor, Duty.AI)
    # An admin has them all, and starts again without when they are one no longer.
    await put(world, world.owner, world.editor, 200, role="admin")
    await put(world, world.owner, world.editor, 200, role="editor")
    shown = (await world.editor.client.get(f"/workspaces/{world.acme}")).json()
    assert shown["duties"] == []
    await give(world, world.editor, Duty.AI)
    external = await put(
        world,
        world.owner,
        world.editor,
        409,
        is_external=True,
        all_projects=False,
        projects=[{"project_id": world.general}],
    )
    assert external["code"] == "member.external_duty"


async def test_a_duty_is_never_of_a_token(api: Api, world: World, keeper: Actor) -> None:
    await give(world, keeper, Duty.PEOPLE, Duty.AI, Duty.SECURITY)
    token, _ = await api.token(keeper)
    for path in ("invites", "access", "models", "usage", "audit", "settings", "public-links"):
        assert (await keeper.client.get(f"/workspaces/{world.acme}/{path}")).status_code == 200
        response = await token.get(f"/workspaces/{world.acme}/{path}")
        assert refusal(response) == (403, "permission.duty_required"), path
    assert (await token.get(f"/workspaces/{world.acme}")).json()["duties"] == []
    changed = await token.patch(
        f"/workspaces/{world.acme}/members/{world.viewer.id}", json={"status": "suspended"}
    )
    assert changed.status_code == 403


async def test_a_duty_ends_when_it_is_taken(api: Api, world: World, keeper: Actor) -> None:
    created = await invited(world, keeper)
    assert created.status_code == 201, created.text
    await give(world, keeper)
    denied = await invited(world, keeper, "other@example.com")
    assert refusal(denied) == (403, "permission.duty_required")
    # What they had started does not go on in their name.
    waiting = await world.owner.client.get(f"/workspaces/{world.acme}/invites")
    [entry] = waiting.json()
    assert datetime.fromisoformat(entry["expires_at"]) <= datetime.now(UTC)
    accepted = await api.client().post(
        f"/auth/invites/{created.json()['token']}/accept",
        json={"name": "New", "password": PASSWORD},
    )
    assert accepted.status_code == 404
    # Whoever manages the workspace may still let them in.
    renewed = await world.owner.client.post(
        f"/workspaces/{world.acme}/invites/{entry['id']}/regenerate"
    )
    assert renewed.is_success, renewed.text


# --- People ------------------------------------------------------------------------------


async def test_who_looks_after_people_invites_within_what_they_have(
    api: Api, world: World, keeper: Actor
) -> None:
    await api.create_project(world.owner, world.acme, "Open")
    assert (await invited(world, keeper, role="editor", clearance_rank=10)).status_code == 201
    for body in (
        {"role": "admin"},
        {"role": "owner"},
        {"clearance_rank": 20},
        {
            "all_projects": False,
            "projects": [{"project_id": world.secret, "role": "viewer"}],
        },
        {
            "all_projects": False,
            "projects": [{"project_id": world.general, "role": "admin"}],
        },
    ):
        response = await invited(world, keeper, "more@example.com", **body)
        assert response.status_code == 403, (body, response.text)
    # Who only reads lets nobody write.
    await put(world, world.owner, keeper, 200, role="viewer")
    refused = await invited(world, keeper, "more@example.com", role="editor")
    assert refusal(refused) == (403, "duty.more_than_own")


async def test_an_invitation_gives_no_more_than_who_invited_has_when_it_is_accepted(
    api: Api, world: World, keeper: Actor, db: AsyncSession
) -> None:
    async def accept(token: str) -> int:
        response = await api.client().post(
            f"/auth/invites/{token}/accept", json={"name": "New", "password": PASSWORD}
        )
        return response.status_code

    first = (await invited(world, keeper, role="editor")).json()["token"]
    second = (await invited(world, keeper, "second@example.com")).json()["token"]
    await put(world, world.owner, keeper, 200, role="viewer")
    assert await accept(first) >= 400
    assert await accept(second) == 200
    third = (await invited(world, keeper, "third@example.com")).json()["token"]
    # Their time here is over, nobody touched the duty.
    await db.execute(
        update(WorkspaceMember)
        .where(WorkspaceMember.user_id == keeper.id)
        .values(valid_until=WorkspaceMember.created_at)
    )
    await db.commit()
    assert await accept(third) >= 400


@pytest.fixture
async def reading_general(world: World, keeper: Actor) -> str:
    """The one who looks after the people writes everywhere, and in General only reads."""
    added = await world.owner.client.post(
        f"/projects/{world.general}/members", json={"user_id": str(keeper.id), "role": "viewer"}
    )
    assert added.status_code == 201, added.text
    return world.general


async def test_a_role_in_the_workspace_is_no_more_than_theirs_in_each_project(
    api: Api, world: World, keeper: Actor, reading_general: str
) -> None:
    more = (403, "duty.more_than_own")
    base = f"/workspaces/{world.acme}/invites"
    named = {"all_projects": False, "projects": [opens(reading_general, "editor")]}
    for fields in ({}, named, {"projects": [{"project_id": reading_general}]}):
        response = await invited(world, keeper, role="editor", **fields)
        assert refusal(response) == more, fields
    shown = await keeper.client.post(
        f"{base}/preview", json={"role": "editor", "clearance_rank": 0}
    )
    assert refusal(shown) == more
    assert (await invited(world, world.admin, "a@example.com", role="editor")).status_code == 201
    waiting = (await world.owner.client.get(base)).json()[0]["id"]
    assert refusal(await keeper.client.post(f"{base}/{waiting}/regenerate")) == more
    assert refusal(await invited(world, keeper, "a@example.com", role="editor")) == more
    raised = await put(world, keeper, world.viewer, 403, role="editor")
    assert raised["code"] == more[1]

    # With a lower role said there it is within what they have.
    lower = [opens(reading_general, "viewer")]
    made = await invited(world, keeper, role="editor", projects=lower)
    assert made.status_code == 201, made.text
    assert (await invited(world, keeper, "b@example.com", role="viewer")).status_code == 201
    # And it is asked again when it is accepted.
    await api.create_project(world.owner, world.acme, "Later")
    [later] = [
        one["id"]
        for one in (await world.owner.client.get(f"/workspaces/{world.acme}/projects")).json()
        if one["name"] == "Later"
    ]
    await world.owner.client.post(
        f"/projects/{later}/members", json={"user_id": str(keeper.id), "role": "viewer"}
    )
    accepted = await api.client().post(
        f"/auth/invites/{made.json()['token']}/accept", json={"name": "New", "password": PASSWORD}
    )
    assert accepted.status_code == 404


async def test_the_role_of_a_group_is_no_more_than_theirs_in_each_project(
    world: World, keeper: Actor, reading_general: str
) -> None:
    group = await new_group(world, "Writers")
    await change(world, group, role="editor")
    [seen] = await groups_of(world, keeper)
    assert seen["adds"] is False
    owner_needed = (403, "duty.group_needs_owner")
    more = state(seen, people=[person(world.viewer)])
    assert refusal(await keeper.client.put(url(world, seen), json=more)) == owner_needed
    response = await invited(world, keeper, group_ids=[group["id"]])
    assert refusal(response) == owner_needed


async def test_the_role_of_a_group_counts_in_the_private_projects_of_a_person(
    world: World, keeper: Actor
) -> None:
    """Who has no role of their own there takes the one of the workspace."""
    added = await world.owner.client.post(
        f"/projects/{world.secret}/members", json={"user_id": str(world.viewer.id), "role": None}
    )
    assert added.status_code == 201, added.text
    group = await new_group(world, "Writers")
    await change(world, group, role="editor")
    [seen] = await groups_of(world, keeper)
    assert seen["adds"] is True
    for path, method in ((url(world, seen, "preview"), "POST"), (url(world, seen), "PUT")):
        response = await keeper.client.request(
            method, path, json=state(seen, people=[person(world.viewer)])
        )
        assert refusal(response) == (403, "duty.more_than_own")
    assert (await reach(world, world.viewer))[world.secret][0] == "viewer"
    # Of an invitation the same.
    response = await invited(
        world, keeper, projects=[{"project_id": world.secret}], group_ids=[group["id"]]
    )
    assert response.status_code == 403
    # Unless an owner lets them add anybody.
    [whole] = await groups_of(world, world.owner)
    await change(world, whole, people_duty_adds=True)
    [seen] = await groups_of(world, keeper)
    await change(world, seen, keeper, people=[person(world.viewer)])


async def test_a_role_that_ends_is_not_had_for_good(world: World, keeper: Actor) -> None:
    """A second group, or the hand, would make it last in a project the caller does not open."""
    more = (403, "duty.more_than_own")
    added = await world.owner.client.post(
        f"/projects/{world.secret}/members", json={"user_id": str(world.viewer.id), "role": None}
    )
    assert added.status_code == 201, added.text
    until = (datetime.now(UTC) + timedelta(days=5)).date().isoformat()
    first = await new_group(world, "Writers")
    await change(world, first, role="editor", people=[person(world.viewer, ends_on=until)])
    second = await new_group(world, "Authors")
    await change(world, second, role="editor")
    seen = {group["name"]: group for group in await groups_of(world, keeper)}
    assert (await reach(world, world.viewer))[world.secret][0] == "editor"
    for name in ("Writers", "Authors"):
        body = state(seen[name], people=[person(world.viewer)])
        for path, method in (("preview", "POST"), (None, "PUT")):
            where = url(world, seen[name], *([path] if path else []))
            assert refusal(await keeper.client.request(method, where, json=body)) == more, name
    refused = await put(world, keeper, world.viewer, 403, role="editor")
    assert refused["code"] == more[1]
    # What they have for good from another group is given by nobody again.
    await change(
        world, await new_group(world, "Staff"), role="editor", people=[person(world.viewer)]
    )
    await change(world, seen["Authors"], keeper, people=[person(world.viewer)])


async def test_a_role_of_their_own_in_a_private_project_stops_no_longer_stay(
    world: World, keeper: Actor
) -> None:
    added = await world.owner.client.post(
        f"/projects/{world.secret}/members",
        json={"user_id": str(world.viewer.id), "role": "editor"},
    )
    assert added.status_code == 201, added.text
    until = (datetime.now(UTC) + timedelta(days=5)).date().isoformat()
    group = await new_group(world, "Writers")
    await change(world, group, role="editor", people=[person(world.viewer, ends_on=until)])
    [seen] = await groups_of(world, keeper)
    await change(world, seen, keeper, people=[person(world.viewer)])


async def test_the_link_of_an_invitation_opens_no_rows_kept_from_them(
    api: Api, world: World, keeper: Actor
) -> None:
    base = f"/workspaces/{world.acme}/invites"
    needs_admin = (403, "duty.needs_admin")
    database, owner = await table(world, "Reviews")
    response = await world.owner.client.patch(
        f"/databases/{database['id']}", json={"restricted_by": [owner]}
    )
    assert response.is_success, response.text
    theirs = await invited(world, world.owner, "nora@example.com", role="editor")
    mine = (await invited(world, keeper, "luca@example.com", role="editor")).json()
    client = api.client()
    link = f"/auth/invites/{mine['token']}"
    assert (await client.get(link)).status_code == 200
    for invite_id in (theirs.json()["id"], mine["id"]):
        await create_row(world.owner, database, "Kept", values={owner: [invite_id]})

    # Neither of somebody else's invitation, nor of theirs once it opens more.
    for email, invite_id in (
        ("nora@example.com", theirs.json()["id"]),
        ("luca@example.com", mine["id"]),
    ):
        renewed = await keeper.client.post(f"{base}/{invite_id}/regenerate")
        assert refusal(renewed) == needs_admin, email
        assert refusal(await invited(world, keeper, email, role="editor")) == needs_admin, email
    joining = {"name": "New", "password": PASSWORD}
    assert (await client.get(link)).status_code == 404
    assert (await client.post(f"{link}/accept", json=joining)).status_code == 404
    # What an administrator sends again is not in the hands of who invited first.
    again = await world.admin.client.post(f"{base}/{mine['id']}/regenerate")
    accepted = await client.post(f"/auth/invites/{again.json()['token']}/accept", json=joining)
    assert accepted.status_code == 200, accepted.text


async def test_the_link_opens_no_rows_kept_where_only_a_group_reaches(
    api: Api, world: World, keeper: Actor
) -> None:
    """An owner lets them add to a group that opens a project they do not reach."""
    group = await change(world, await new_group(world, "Board"), projects=[opens(world.secret)])
    group = await change(world, group, people_duty_adds=True)
    made = (await invited(world, keeper, group_ids=[group["id"]])).json()
    database = await create_database(world.owner, world.secret, "Reviews", level_rank=0)
    owner = (await add_property(world.owner, database, "Owner", "person"))["id"]
    row = await create_row(world.owner, database, "One", values={owner: [made["id"]]})
    link = f"/auth/invites/{made['token']}"
    # Rows the whole project reads are what the group opens.
    assert (await api.client().get(link)).status_code == 200
    limited = await world.owner.client.patch(
        f"/databases/{database['id']}", json={"restricted_by": [owner]}
    )
    assert limited.is_success, limited.text
    assert (await keeper.client.get(f"/database-rows/{row['id']}")).status_code == 404
    accepted = await api.client().post(f"{link}/accept", json={"name": "New", "password": PASSWORD})
    assert accepted.status_code == 404
    renewed = await keeper.client.post(f"/workspaces/{world.acme}/invites/{made['id']}/regenerate")
    assert refusal(renewed) == (403, "duty.needs_admin")
    again = await invited(world, keeper, group_ids=[group["id"]])
    assert refusal(again) == (403, "duty.needs_admin")


async def test_rows_everybody_reads_stop_no_invitation(
    world: World, keeper: Actor, api: Api
) -> None:
    database, owner = await table(world, "Work")
    mine = (await invited(world, keeper, role="editor")).json()
    await create_row(world.owner, database, "Welcome", values={owner: [mine["id"]]})
    assert (await api.client().get(f"/auth/invites/{mine['token']}")).status_code == 200
    renewed = await keeper.client.post(f"/workspaces/{world.acme}/invites/{mine['id']}/regenerate")
    assert renewed.is_success, renewed.text


async def test_who_sends_an_invitation_again_is_who_invites(
    api: Api, world: World, keeper: Actor
) -> None:
    made = (await invited(world, keeper)).json()
    await put(world, world.owner, keeper, 200, status="suspended")
    renewed = await world.admin.client.post(
        f"/workspaces/{world.acme}/invites/{made['id']}/regenerate"
    )
    assert renewed.json()["invited_by_name"] == "Admin"
    accepted = await api.client().post(
        f"/auth/invites/{renewed.json()['token']}/accept",
        json={"name": "New", "password": PASSWORD},
    )
    assert accepted.status_code == 200, accepted.text


async def test_the_list_of_invitations_names_no_project_they_do_not_open(
    world: World, keeper: Actor
) -> None:
    created = await invited(
        world,
        world.owner,
        all_projects=False,
        projects=[
            {"project_id": world.secret, "role": "viewer"},
            {"project_id": world.general, "role": "viewer"},
        ],
    )
    shown = await keeper.client.get(f"/workspaces/{world.acme}/invites")
    assert world.secret not in shown.text
    [entry] = shown.json()
    assert [one["project_id"] for one in entry["projects"]] == [world.general]
    # Nor a link to what is more than theirs.
    link = await keeper.client.post(
        f"/workspaces/{world.acme}/invites/{created.json()['id']}/regenerate"
    )
    assert link.status_code == 403
    admin = await invited(world, world.owner, "boss@example.com", role="admin")
    gone = await keeper.client.delete(f"/workspaces/{world.acme}/invites/{admin.json()['id']}")
    assert gone.status_code == 403


async def test_who_looks_after_people_withdraws_but_passes_nothing_on(
    world: World, keeper: Actor
) -> None:
    base = f"/workspaces/{world.acme}/invites"
    made = (await invited(world, world.owner, role="editor")).json()["id"]
    assert (await keeper.client.get(f"{base}/{made}/assignments")).json() == {"count": 0}
    passed = {"reassign_to": str(world.editor.id)}
    refused = await keeper.client.delete(f"{base}/{made}", params=passed)
    assert (refused.status_code, refused.json()["code"]) == (403, "duty.needs_admin")
    assert (await keeper.client.delete(f"{base}/{made}")).status_code == 204


async def test_inviting_again_takes_no_place_of_an_admin(world: World, keeper: Actor) -> None:
    admin = (await invited(world, world.owner, role="admin")).json()["id"]
    assert (await invited(world, keeper)).json()["id"] != admin
    taken = (await invited(world, world.owner, "other@example.com", role="editor")).json()["id"]
    assert (await invited(world, keeper, "other@example.com")).json()["id"] == taken


async def test_an_invitation_with_groups_says_no_more_than_they_open(
    api: Api, world: World, keeper: Actor, db: AsyncSession
) -> None:
    async def foreseen(*group_ids: str, **body) -> Response:
        return await keeper.client.post(
            f"/workspaces/{world.acme}/invites/preview",
            json={"role": "viewer", "clearance_rank": 0, "group_ids": group_ids, **body},
        )

    group = await new_group(world, "Closed", world.viewer)
    await change(world, group, projects=[opens(world.secret), opens(world.general)])
    assert refusal(await foreseen(group["id"])) == (403, "duty.group_needs_owner")
    assert refusal(await foreseen(role="admin")) == (403, "duty.people_role")
    [whole] = await groups_of(world, world.owner)
    await change(world, whole, people_duty_adds=True)
    shown = await foreseen(group["id"])
    assert shown.status_code == 200, shown.text
    assert world.secret not in shown.text
    assert [one["project_id"] for one in shown.json()["projects"]] == [world.general]
    assert shown.json()["hidden_projects"] == 1

    # A group that is gone gives nothing: the invitation is still good.
    invite = (await invited(world, keeper, group_ids=[group["id"]])).json()

    async def is_good() -> bool:
        db.expire_all()
        return await invites.still_grants(db, await db.get_one(Invite, uuid.UUID(invite["id"])))

    assert await is_good()
    [whole] = await groups_of(world, world.owner)
    await change(world, whole, people_duty_adds=False)
    assert not await is_good()
    await db.execute(delete(Group).where(Group.id == uuid.UUID(group["id"])))
    assert await is_good()


async def test_who_looks_after_people_changes_only_some_things_of_some(
    api: Api, world: World, keeper: Actor
) -> None:
    other = await api.join(world.owner, world.acme, "other@example.com")
    await give(world, other, Duty.AI)
    for protected in (world.owner, world.admin, other, keeper):
        for fields in ({"role": "viewer"}, {"status": "suspended"}, {"clearance_rank": 0}):
            refused = await put(world, keeper, protected, 403, **fields)
            assert refused["code"] == "duty.protected_person"

    await put(world, keeper, world.viewer, 200, role="editor", clearance_rank=10)
    await put(world, keeper, world.viewer, 200, status="suspended")
    await put(world, keeper, world.viewer, 200, status="active")
    for fields in (
        {"role": "admin"},
        {"role": "owner"},
        {"clearance_rank": 20},
        {"duties": ["people"]},
        {"all_projects": False, "projects": [{"project_id": world.general}]},
        {"projects": [{"project_id": world.secret, "role": "viewer"}]},
        {"ends_on": "2099-01-01"},
        {"is_external": True},
    ):
        await put(world, keeper, world.viewer, 403, **fields)
    removed = await keeper.client.delete(f"/workspaces/{world.acme}/members/{world.viewer.id}")
    assert removed.status_code == 403


async def test_giving_back_access_gives_no_more_than_their_own(world: World, keeper: Actor) -> None:
    """A person who opens a private project, suspended: an admin lets them in again."""
    added = await world.owner.client.post(
        f"/projects/{world.secret}/members", json={"user_id": str(world.viewer.id)}
    )
    assert added.status_code == 201, added.text
    await put(world, keeper, world.viewer, 200, status="suspended")
    refused = await put(world, keeper, world.viewer, 403, status="active")
    assert refused["code"] == "duty.more_than_own"
    assert await reach(world, world.viewer) == {}
    # Raising what they read there is more, too.
    await put(world, world.owner, world.viewer, 200, status="active")
    refused = await put(world, keeper, world.viewer, 403, clearance_rank=10)
    assert refused["code"] == "duty.more_than_own"


async def test_the_overview_leaves_out_what_they_do_not_open(world: World, keeper: Actor) -> None:
    group = await new_group(world, "Closed", world.viewer)
    await change(world, group, projects=[opens(world.secret)])
    shown = await keeper.client.get(f"/workspaces/{world.acme}/access")
    assert shown.status_code == 200, shown.text
    assert world.secret not in shown.text
    assert "Secret" not in shown.text
    assert world.general in shown.text


# --- Groups ----------------------------------------------------------------------------------


async def test_who_looks_after_people_fills_groups_that_open_no_more_than_theirs(
    world: World, keeper: Actor
) -> None:
    group = await new_group(world, "Readers", world.viewer, actor=keeper)
    assert group["manages"] == "people"
    group = await change(world, group, keeper, people=[person(world.viewer), person(world.editor)])
    for changes in (
        {"name": "Other"},
        {"role": "editor"},
        {"clearance_rank": 10},
        {"projects": [opens(world.general)]},
        {"people": [person(world.viewer, is_responsible=True), person(world.editor)]},
    ):
        response = await keeper.client.put(url(world, group), json=state(group, **changes))
        assert refusal(response) == (403, "group.people_only"), changes
    assert (await keeper.client.delete(url(world, group))).status_code == 403

    # Now it opens something of theirs: people in and out, not themselves.
    group = await change(world, group, projects=[opens(world.general, "editor")])
    group = (await groups_of(world, keeper))[0]
    assert group["adds"] is True
    group = await change(world, group, keeper, people=[person(world.viewer)])
    own = await keeper.client.put(
        url(world, group), json=state(group, people=[*group_people(group), person(keeper)])
    )
    assert own.status_code == 403
    boss = await keeper.client.put(
        url(world, group), json=state(group, people=[*group_people(group), person(world.admin)])
    )
    assert refusal(boss) == (403, "duty.protected_person")


def group_people(group: dict) -> list[dict]:
    return [
        {key: one[key] for key in ("user_id", "is_responsible", "ends_on")}
        for one in group["people"]
    ]


@pytest.mark.parametrize(
    "gives",
    ["private", "clearance", "more"],
)
async def test_a_group_that_opens_more_takes_the_word_of_an_owner(
    world: World, keeper: Actor, gives: str
) -> None:
    group = await new_group(world, "Closed", world.viewer)
    wanted = {
        "private": {"projects": [opens(world.secret), opens(world.general)]},
        "clearance": {"clearance_rank": 10},
        "more": {"projects": [opens(world.general, "admin")]},
    }[gives]
    await change(world, group, **wanted)
    [seen] = await groups_of(world, keeper)
    assert seen["adds"] is False
    if gives == "private":
        assert seen["hidden_projects"] == 1
        assert [one["project_id"] for one in seen["projects"]] == [world.general]
    more = [*group_people(seen), person(world.editor)]
    for method, path in (("POST", url(world, seen, "preview")), ("PUT", url(world, seen))):
        response = await keeper.client.request(method, path, json=state(seen, people=more))
        assert refusal(response) == (403, "duty.group_needs_owner")
    # Taking somebody out takes nobody's word, and drops nothing they are not told of.
    shown = await preview(world, seen, keeper, people=[])
    assert world.secret not in str(shown)
    assert "Secret" not in str(shown)

    # Not even an admin lets them; an owner does.
    [whole] = await groups_of(world, world.owner)
    refused = await world.admin.client.put(
        url(world, whole), json=state(whole, people_duty_adds=True)
    )
    assert refusal(refused) == (403, "permission.owner_only")
    await change(world, whole, people_duty_adds=True)
    [seen] = await groups_of(world, keeper)
    assert (seen["adds"], seen["people_duty_adds"]) == (True, True)
    await change(world, seen, keeper, people=more)
    [after] = await groups_of(world, world.owner)
    assert len(after["people"]) == 2
    assert len(after["projects"]) == len(wanted.get("projects", []))
    if gives == "private":
        assert world.secret in await reach(world, world.editor)


async def test_a_group_that_lets_do_what_they_may_not_takes_an_owner(
    world: World, keeper: Actor
) -> None:
    group = await new_group(world, "Creators", world.viewer)
    await switch(world, create_projects="groups", allowed_groups={"create_projects": [group["id"]]})
    [seen] = await groups_of(world, keeper)
    assert (seen["allows"], seen["adds"]) == (["create_projects"], False)
    more = [*group_people(seen), person(world.editor)]
    response = await keeper.client.put(url(world, seen), json=state(seen, people=more))
    assert refusal(response) == (403, "duty.group_needs_owner")
    # What it lets do is said to who changes it.
    [whole] = await groups_of(world, world.owner)
    shown = await preview(world, whole, people=more)
    assert [(e["gains"], e["what"], e["action"]) for e in shown["effects"]] == [
        (True, "action", "create_projects")
    ]


async def test_a_group_chosen_for_what_is_left_to_others_lets_do_nothing(
    world: World, keeper: Actor
) -> None:
    group = await new_group(world, "Creators", world.viewer)
    await switch(world, create_projects="groups", allowed_groups={"create_projects": [group["id"]]})
    await switch(world, create_projects="admins")
    [seen] = await groups_of(world, keeper)
    assert (seen["allows"], seen["adds"]) == ([], True)
    more = [*group_people(seen), person(world.editor)]
    response = await keeper.client.put(url(world, seen), json=state(seen, people=more))
    assert response.status_code == 200, response.text


# --- AI ------------------------------------------------------------------------------------------


async def test_who_looks_after_ai_chooses_among_what_is_approved(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from syna import net

    async def anywhere(*args, **kwargs) -> None:
        return None

    monkeypatch.setattr(net, "check_destination", anywhere)
    models = f"/workspaces/{world.acme}/models"
    first = {"provider": "openai_compatible", "model": "small", "base_url": "https://ai.example/v1"}
    for slot, model in (("chat", "large"), ("fast", "small")):
        response = await world.owner.client.put(
            f"{models}/{slot}", json={**first, "model": model, "api_key": "k"}
        )
        assert response.status_code == 200, response.text
    await give(world, world.editor, Duty.AI)
    editor = world.editor.client
    slots = {slot["slot"]: slot for slot in (await editor.get(models)).json()}
    assert {choice["model"] for choice in slots["chat"]["choices"]} >= {"large", "small"}
    assert (await editor.put(f"{models}/chat", json=first)).status_code == 200
    for change_ in (
        {"model": "unknown"},
        {"base_url": "https://elsewhere.example/v1"},
        {"api_key": "mine"},
    ):
        response = await editor.put(f"{models}/chat", json={**first, **change_})
        assert refusal(response) == (403, "models.not_approved"), change_
    # The key of the workspace is not theirs to delete.
    assert refusal(await editor.delete(f"{models}/chat")) == (403, "models.not_approved")


async def test_who_looks_after_ai_stops_agents_and_limits_them(
    world: World,
    agent: ScriptedAgent,  # noqa: F811
) -> None:
    keeper_ = await create_agent(world.owner, world)
    path = f"/agents/{keeper_['id']}"
    plain = (await world.viewer.client.get(path)).json()
    assert plain["costs"] is None
    denied = await world.viewer.client.put(f"{path}/budget", json={"monthly_budget_usd": "3"})
    assert denied.status_code == 403

    await give(world, world.viewer, Duty.AI)
    client = world.viewer.client
    shown = (await client.get(path)).json()
    # What it costs, not what it is told to do.
    assert shown["costs"] is not None
    assert setup(world)["instructions"] not in str(shown)
    limited = await client.put(f"{path}/budget", json={"monthly_budget_usd": "3"})
    assert limited.status_code == 200, limited.text
    assert (await client.put(f"{path}/enabled", json={"enabled": False})).status_code == 200
    # Turning it on again, or changing it, is of who manages it.
    assert (await client.put(f"{path}/enabled", json={"enabled": True})).status_code == 403
    assert (await client.put(path, json=setup(world, name="Mine"))).status_code == 403
    questions = await client.get(f"/workspaces/{world.acme}/ask/unanswered")
    assert questions.status_code == 403


# --- Security -------------------------------------------------------------------


async def test_who_looks_after_security_protects_and_opens_nothing(api: Api, world: World) -> None:
    await give(world, world.editor, Duty.SECURITY)
    client = world.editor.client
    path = f"/workspaces/{world.acme}/settings"
    assert (await client.patch(path, json={"external_processing_max_rank": 10})).status_code == 200
    # Not above their own clearance, nor without a limit.
    for rank in (20, None):
        response = await client.patch(path, json={"external_processing_max_rank": rank})
        assert response.status_code == 403, rank
    for fields in (
        {"legal_hold": True},
        {"legal_hold": False},
        {"public_links": "editors"},
        {"connect_apps": "off"},
        {"allowed_groups": {}},
        {"time_zone": "Europe/Rome"},
        {"require_two_step": False, "stale_page_days": 30},
    ):
        response = await client.patch(path, json=fields)
        assert response.status_code == 403, fields


async def test_who_looks_after_security_ends_the_public_pages_they_open(world: World) -> None:
    await switch(world, public_links="editors")
    links = f"/workspaces/{world.acme}/public-links"
    open_ = await page(world.owner, world.general, "Open", level_rank=0)
    closed = await page(world.owner, world.secret, "Closed", level_rank=0)
    for one in (open_, closed):
        await publish(world.owner, one["id"])
    await give(world, world.viewer, Duty.SECURITY)
    listed = (await world.viewer.client.get(links)).json()
    assert [link["page_id"] for link in listed] == [open_["id"]]
    [hidden] = [
        link
        for link in (await world.owner.client.get(links)).json()
        if link["page_id"] == closed["id"]
    ]
    assert (await world.viewer.client.delete(f"{links}/{hidden['id']}")).status_code == 404
    assert (await world.viewer.client.delete(f"{links}/{listed[0]['id']}")).status_code == 204


async def test_the_log_is_silent_on_what_they_do_not_open(
    api: Api, world: World, keeper: Actor
) -> None:
    await give(world, keeper, Duty.SECURITY)
    await page(world.owner, world.secret, "Hidden title")
    group = await new_group(world, "Closed", world.viewer)
    await change(world, group, projects=[opens(world.secret)])
    await world.owner.client.patch(f"/projects/{world.secret}", json={"name": "Renamed"})
    whole = await api.audit(world.owner, world.acme)
    assert any(world.secret in str(event) for event in whole)
    shown = await api.audit(keeper, world.acme)
    assert shown != []
    for word in (world.secret, "Renamed", "Secret", "Hidden title"):
        assert word not in str(shown), word


# --- Owners ---------------------------------------------------------------------


async def test_the_last_owner_stays(world: World, keeper: Actor) -> None:
    await give(world, keeper, *Duty)
    for actor in (keeper, world.admin, world.owner):
        for fields in ({"role": "viewer"}, {"status": "suspended"}):
            response = await actor.client.patch(
                f"/workspaces/{world.acme}/members/{world.owner.id}", json=fields
            )
            assert response.status_code in (403, 409), response.text
    owner = await world.owner.client.get(f"/workspaces/{world.acme}")
    assert owner.json()["role"] == "owner"


async def test_nobody_raises_themselves(world: World, keeper: Actor) -> None:
    await give(world, keeper, *Duty)
    before = await reach(world, keeper)
    for fields in (
        {"role": "admin"},
        {"clearance_rank": 30},
        {"duties": []},
        {"projects": [{"project_id": world.secret}]},
    ):
        await put(world, keeper, keeper, 403, **fields)
    added = await keeper.client.post(
        f"/projects/{world.secret}/members", json={"user_id": str(keeper.id)}
    )
    assert added.status_code == 404
    assert await reach(world, keeper) == before


async def test_a_duty_of_one_workspace_is_nothing_in_another(world: World) -> None:
    await give(world, world.editor, *Duty)
    for path in ("invites", "access", "models", "audit", "settings", "public-links"):
        response = await world.editor.client.get(f"/workspaces/{world.other}/{path}")
        assert response.status_code == 403, path
    assert uuid.UUID(world.other) != uuid.UUID(world.acme)
