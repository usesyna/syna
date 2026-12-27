"""Groups as people keep them: what they open, who changes them, what is said before."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import psycopg
import pytest
from sqlalchemy import Engine, event, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audit.models import AuditEvent
from syna.db import SessionLocal, engine
from syna.workspaces import access, ends
from syna.workspaces.models import GroupMember, MembershipStatus, Project, WorkspaceMember

from .automation_support import install_model
from .conftest import PASSWORD, Actor, Api, World, wait_until_blocked
from .mcp_support import call, connect, ok
from .test_access import reach
from .test_derived_text_readers import _place
from .test_limited_members import limit


async def new_group(world: World, name: str, *people: Actor, actor: Actor | None = None) -> dict:
    response = await (actor or world.owner).client.post(
        f"/workspaces/{world.acme}/groups",
        json={"name": name, "user_ids": [str(person.id) for person in people]},
    )
    assert response.status_code == 201, response.text
    return response.json()


def url(world: World, group: dict, *rest: str) -> str:
    return "/".join([f"/workspaces/{world.acme}/groups/{group['id']}", *rest])


def person(actor: Actor, **fields) -> dict:
    return {"user_id": str(actor.id), **fields}


def opens(project_id: str, role: str = "viewer") -> dict:
    return {"project_id": project_id, "role": role}


def state(group: dict, **changes) -> dict:
    kept = ("name", "people", "role", "clearance_rank", "projects", "revision")
    return {**{key: group[key] for key in kept}, **changes}


async def preview(world: World, group: dict, actor: Actor | None = None, **changes) -> dict:
    client = (actor or world.owner).client
    response = await client.post(url(world, group, "preview"), json=state(group, **changes))
    assert response.status_code == 200, response.text
    return response.json()


async def change(world: World, group: dict, actor: Actor | None = None, **changes) -> dict:
    """Look at what the change does, then make it."""
    shown = await preview(world, group, actor, **changes)
    response = await (actor or world.owner).client.put(
        url(world, group), json=state(group, **changes, confirm=shown["confirm"])
    )
    assert response.status_code == 200, response.text
    return response.json()


async def refused(world, group: dict, actor: Actor, status: int, code: str, **changes) -> None:
    for method, path in (("POST", url(world, group, "preview")), ("PUT", url(world, group))):
        response = await actor.client.request(method, path, json=state(group, **changes))
        assert (response.status_code, response.json()["code"]) == (status, code), response.text


async def groups_of(world: World, actor: Actor) -> list[dict]:
    response = await actor.client.get(f"/workspaces/{world.acme}/groups")
    assert response.status_code == 200, response.text
    return response.json()


# --- What a group opens ---------------------------------------------------------


async def test_a_group_opens_projects_to_its_people_after_saying_so(world: World) -> None:
    before = await reach(world, world.editor)
    group = await new_group(world, "Risorse umane", world.editor)
    assert (group["name"], group["mention"]) == ("Risorse umane", "risorse-umane")
    assert await reach(world, world.editor) == before

    wanted = {"projects": [opens(world.secret, "editor")]}
    shown = await preview(world, group, **wanted)
    [effect] = shown["effects"]
    assert (effect["gains"], effect["what"], effect["project_name"], effect["role"]) == (
        True,
        "project",
        "Secret",
        "editor",
    )
    assert effect["user_ids"] == [str(world.editor.id)]
    assert await reach(world, world.editor) == before

    unsaid = await world.owner.client.put(url(world, group), json=state(group, **wanted))
    assert (unsaid.status_code, unsaid.json()["code"]) == (409, "group.confirmation_required")
    assert unsaid.json()["params"]["change"] == shown
    assert await reach(world, world.editor) == before

    group = await change(world, group, **wanted)
    assert world.secret in await reach(world, world.editor)
    # Out of the group, out of the project.
    shown = await preview(world, group, people=[])
    assert [(e["gains"], e["project_name"]) for e in shown["effects"]] == [(False, "Secret")]
    await change(world, group, people=[])
    assert await reach(world, world.editor) == before


async def test_a_change_other_than_the_one_shown_is_not_made(world: World) -> None:
    group = await new_group(world, "Sales", world.editor)
    shown = await preview(world, group, projects=[opens(world.secret)])
    response = await world.owner.client.put(
        url(world, group),
        json=state(
            group,
            projects=[opens(world.secret)],
            people=[person(world.editor), person(world.viewer)],
            confirm=shown["confirm"],
        ),
    )
    assert response.json()["code"] == "group.confirmation_required"
    assert world.secret not in await reach(world, world.viewer)
    # Nor is one made on a group that is another by now.
    await change(world, group, people=[person(world.editor), person(world.viewer)])
    await refused(world, group, world.owner, 409, "group.changed", projects=[opens(world.secret)])


async def test_a_role_and_a_clearance_are_said_once_for_the_whole_workspace(world: World) -> None:
    group = await new_group(world, "Direction", world.viewer)
    shown = await preview(world, group, role="editor", clearance_rank=20)
    assert [(e["what"], e["role"], e["clearance_rank"]) for e in shown["effects"]] == [
        ("clearance", None, 20),
        ("role", "editor", None),
    ]
    await change(world, group, role="editor", clearance_rank=20)
    assert (await reach(world, world.viewer))[world.general] == ("editor", 20)


async def test_a_group_that_gives_nobody_anything_new_asks_nothing(world: World) -> None:
    group = await new_group(world, "Direction", world.owner)
    assert (await preview(world, group, projects=[opens(world.secret)]))["confirm"] is None
    saved = await change(world, group, projects=[opens(world.secret)], name="The Direction")
    assert (saved["name"], saved["mention"]) == ("The Direction", "the-direction")


async def test_deleting_a_group_says_what_is_lost(world: World) -> None:
    group = await new_group(world, "Sales", world.editor)
    group = await change(world, group, projects=[opens(world.secret)])
    response = await world.owner.client.delete(url(world, group))
    assert response.json()["code"] == "group.confirmation_required"
    shown = response.json()["params"]["change"]
    assert [(e["gains"], e["project_name"]) for e in shown["effects"]] == [(False, "Secret")]
    assert world.secret in await reach(world, world.editor)
    response = await world.owner.client.delete(
        url(world, group), params={"confirm": shown["confirm"]}
    )
    assert response.status_code == 204
    assert world.secret not in await reach(world, world.editor)
    assert await groups_of(world, world.owner) == []


async def test_closing_a_project_leaves_what_a_group_gives_there(world: World, api: Api) -> None:
    project = await api.create_project(world.owner, world.acme, "Offers")
    group = await new_group(world, "Sales", world.editor)
    await change(world, group, projects=[opens(project["id"])])
    path = f"/projects/{project['id']}"
    for visibility, role in (("private", "viewer"), ("workspace", "editor")):
        body = {"visibility": visibility, "confirm_widening": True}
        assert (await world.owner.client.patch(path, json=body)).status_code == 200
        assert (await reach(world, world.editor))[project["id"]][0] == role


# --- Who changes it -------------------------------------------------------------


async def test_who_is_responsible_chooses_only_the_people(world: World) -> None:
    group = await new_group(world, "Sales", world.editor)
    group = await change(
        world,
        group,
        projects=[opens(world.secret, "editor")],
        people=[person(world.editor, is_responsible=True)],
    )
    assert await groups_of(world, world.viewer) == []
    [mine] = await groups_of(world, world.editor)
    assert mine["manages"] == "people"
    editor = person(world.editor, is_responsible=True)
    mine = await change(world, mine, world.editor, people=[editor, person(world.viewer)])
    assert world.secret in await reach(world, world.viewer)
    for changes in (
        {"projects": [opens(world.secret, "admin")]},
        {"clearance_rank": 10},
        {"role": "editor"},
        {"name": "Mine"},
        {"people": [editor, person(world.viewer, is_responsible=True)]},
        {"people": [person(world.viewer)]},
        {"people": [{**editor, "ends_on": "2027-01-31"}]},
    ):
        await refused(world, mine, world.editor, 403, "group.people_only", **changes)
    refusal = await world.editor.client.delete(url(world, mine))
    assert refusal.status_code == 403
    await refused(world, mine, world.viewer, 404, "mention_group.not_found")
    await refused(world, mine, world.outsider, 404, "workspace.not_found")
    # No longer in the group, no longer in charge of it.
    [group] = await groups_of(world, world.owner)
    await change(world, group, people=[person(world.viewer)])
    assert await groups_of(world, world.editor) == []


async def test_nobody_but_an_owner_puts_themselves_in(world: World) -> None:
    group = await new_group(world, "Sales", world.editor)
    group = await change(world, group, projects=[opens(world.secret)])
    people = [person(world.editor), person(world.admin)]
    await refused(world, group, world.admin, 403, "group.not_yourself", people=people)
    group = await change(world, group, people=people)
    await refused(
        world, group, world.admin, 403, "group.not_yourself", people=people, clearance_rank=20
    )
    await refused(
        world,
        group,
        world.admin,
        403,
        "group.not_yourself",
        people=[people[0], {**people[1], "ends_on": "2027-06-30"}],
    )


async def test_nobody_gives_a_clearance_above_their_own(world: World) -> None:
    group = await new_group(world, "Direction", world.editor)
    code = "permission.clearance_above_own"
    await refused(world, group, world.admin, 403, code, clearance_rank=30)
    group = await change(world, group, clearance_rank=30)
    people = [person(world.editor), person(world.viewer)]
    await refused(world, group, world.admin, 403, code, people=people)
    # Taking somebody out takes no clearance.
    await change(world, group, world.admin, people=[])


async def test_only_members_are_put_in_and_who_is_suspended_stays(world: World) -> None:
    group = await new_group(world, "Sales", world.editor, world.viewer)
    group = await change(world, group, projects=[opens(world.secret)])
    code = "mention_group.not_a_member"
    people = [*group["people"], person(world.outsider)]
    await refused(world, group, world.owner, 422, code, people=people)
    member = f"/workspaces/{world.acme}/members/{world.viewer.id}"
    response = await world.owner.client.patch(member, json={"status": MembershipStatus.SUSPENDED})
    assert response.status_code == 200
    [group] = await groups_of(world, world.owner)
    assert [p["has_access"] for p in group["people"]] == [True, False]
    assert await reach(world, world.viewer) == {}
    await change(world, group, name="Sales team")
    response = await world.owner.client.patch(member, json={"status": MembershipStatus.ACTIVE})
    assert world.secret in await reach(world, world.viewer)


async def test_a_token_changes_no_group_that_opens_something(world: World, api: Api) -> None:
    group = await new_group(world, "sales", world.editor)
    script, created = await api.token(world.owner, include_conversations=True)
    body = {"name": "sales", "member_ids": [str(world.editor.id), str(world.viewer.id)]}
    mention = f"/workspaces/{world.acme}/mention-groups/{group['id']}"
    save = {"workspace_id": world.acme, "group_id": group["id"], **body}
    before = await reach(world, world.viewer)
    async with connect(created["token"]) as agent:
        # Only mentioned: as before.
        await ok(agent, "save_mention_group", **save)
        assert (await script.put(mention, json=body)).status_code == 200
        [group] = await groups_of(world, world.owner)
        await change(world, group, projects=[opens(world.secret)], people=[])
        delete = {"workspace_id": world.acme, "group_id": group["id"]}
        for name, arguments in (("save_mention_group", save), ("delete_mention_group", delete)):
            assert (await call(agent, name, **arguments)).is_error
    [group] = await groups_of(world, world.owner)
    people = [person(world.viewer)]
    answers = [
        await script.put(mention, json=body),
        await script.delete(mention),
        await script.put(url(world, group), json=state(group, people=people)),
        await script.post(url(world, group, "preview"), json=state(group, people=people)),
        await script.delete(url(world, group)),
        await script.post(f"/workspaces/{world.acme}/groups", json={"name": "Mine"}),
    ]
    assert {(a.status_code, a.json()["code"]) for a in answers} == {(403, "auth.session_required")}
    # A person at a browser is sent to where the change is shown first.
    for answer in (
        await world.owner.client.put(mention, json=body),
        await world.owner.client.delete(mention),
    ):
        assert (answer.status_code, answer.json()["code"]) == (409, "mention_group.opens_access")
    assert await reach(world, world.viewer) == before


async def test_two_changes_of_a_group_at_once_leave_one(world: World) -> None:
    group = await new_group(world, "Sales")
    answers = await asyncio.gather(
        *(
            world.owner.client.put(url(world, group), json=state(group, people=[person(actor)]))
            for actor in (world.editor, world.viewer)
        )
    )
    assert sorted(answer.status_code for answer in answers) == [200, 409]


async def test_a_group_is_changed_only_from_what_was_shown(world: World) -> None:
    """Somebody saves while the groups are read."""
    group = await new_group(world, "Sales", world.editor)
    saved = []

    def save(connection, cursor, statement: str, *_) -> None:
        if saved or "FROM group_members" not in statement or "is_responsible" not in statement:
            return
        saved.append(statement)
        url_ = engine.url.set(drivername="postgresql").render_as_string(hide_password=False)
        with psycopg.connect(url_, autocommit=True) as other:
            other.execute(
                "UPDATE group_members SET is_responsible = true WHERE group_id = %s", [group["id"]]
            )

    event.listen(Engine, "after_cursor_execute", save)
    try:
        [shown] = await groups_of(world, world.owner)
    finally:
        event.remove(Engine, "after_cursor_execute", save)
    assert saved
    assert not shown["people"][0]["is_responsible"]
    response = await world.owner.client.put(url(world, group), json=state(shown, name="Sold"))
    assert (response.status_code, response.json()["code"]) == (409, "group.changed")


async def test_a_project_back_from_the_trash_is_not_taken_from_the_group(world: World) -> None:
    group = await new_group(world, "Board", world.viewer)
    await change(world, group, projects=[opens(world.secret)])
    gone = await world.owner.client.post(f"/trash/project/{world.secret}", json={"name": "Secret"})
    assert gone.status_code < 300, gone.text
    [shown] = await groups_of(world, world.owner)
    assert shown["projects"] == []
    back = await world.owner.client.post(f"/trash/project/{world.secret}/restore")
    assert back.status_code < 300, back.text
    await refused(world, shown, world.owner, 409, "group.changed", name="Directors")
    assert world.secret in await reach(world, world.viewer)


async def test_a_change_takes_everybody_in_the_group_at_once(
    world: World, db: AsyncSession
) -> None:
    """Also who is there with an end that has come: two groups that swap such people never
    wait for one another."""
    memberships = await db.execute(
        select(WorkspaceMember.user_id, WorkspaceMember.id)
        .where(WorkspaceMember.workspace_id == uuid.UUID(world.acme))
        .order_by(WorkspaceMember.id)
    )
    of = dict(memberships.tuples().all())
    was, comes = sorted((world.editor, world.viewer), key=lambda one: of[one.id])
    group = await new_group(world, "Sales", was)
    await db.execute(
        update(GroupMember)
        .where(GroupMember.user_id == was.id)
        .values(ends_at=datetime.now(UTC) - timedelta(minutes=1))
    )
    await db.commit()
    [group] = await groups_of(world, world.owner)

    def held(actor: Actor, **how):
        return (
            select(WorkspaceMember.id)
            .where(WorkspaceMember.id == of[actor.id])
            .with_for_update(key_share=True, **how)
        )

    await db.execute(held(was))
    body = state(group, people=[person(comes)])
    task = asyncio.create_task(world.owner.client.put(url(world, group), json=body))
    await wait_until_blocked(task)
    assert not task.done()
    # Nobody after them is held meanwhile.
    async with SessionLocal() as other:
        await other.execute(held(comes, nowait=True))
    await db.commit()
    response = await task
    assert response.status_code == 200, response.text


async def test_a_group_is_written_in_the_audit_log(world: World, db: AsyncSession) -> None:
    group = await new_group(world, "Sales")
    await change(world, group, projects=[opens(world.secret)], people=[person(world.editor)])
    details = await db.scalar(
        select(AuditEvent.details).where(AuditEvent.action == "mention_group.update")
    )
    assert details["added"] == [str(world.editor.id)]
    assert details["project_ids"] == [world.secret]


# --- Until a day ------------------------------------------------------------------


async def test_a_place_in_a_group_lasts_through_its_last_day(world: World, db) -> None:
    group = await new_group(world, "Advisers", world.editor)
    today = datetime.now(ZoneInfo("Europe/Rome")).date()
    day = today + timedelta(days=10)
    people = [person(world.editor, ends_on=day.isoformat())]
    group = await change(world, group, projects=[opens(world.secret)], people=people)
    assert group["people"][0]["ends_on"] == day.isoformat()
    until = await db.scalar(select(GroupMember.ends_at))
    zone = ends.zone_of(await _acme(db, world))
    assert until.astimezone(zone).date() == day + timedelta(days=1)
    assert until.astimezone(zone).hour == 0
    late = (datetime.now(UTC) - timedelta(days=2)).date().isoformat()
    people = [person(world.editor, ends_on=late)]
    await refused(world, group, world.owner, 422, "access.invalid_end", people=people)


async def _acme(db: AsyncSession, world: World):
    from syna.workspaces.models import Workspace

    return await db.get_one(Workspace, uuid.UUID(world.acme))


# --- Invitations and the overview -------------------------------------------------


async def invite(world: World, actor: Actor, email: str, **fields):
    return await actor.client.post(
        f"/workspaces/{world.acme}/invites",
        json={"email": email, "role": "viewer", "clearance_rank": 0, **fields},
    )


async def accept(world: World, api: Api, token: str) -> Actor:
    client = api.client()
    response = await client.post(
        f"/auth/invites/{token}/accept",
        json={"name": "Sara", "password": PASSWORD},
    )
    assert response.status_code in (200, 201), response.text
    return Actor(client, uuid.UUID(response.json()["user"]["id"]), "")


async def test_an_invitation_puts_in_groups(world: World, api: Api) -> None:
    group = await change(
        world, await new_group(world, "Sales"), projects=[opens(world.secret, "editor")]
    )
    ids = {"group_ids": [group["id"]]}
    response = await invite(world, world.admin, "sara@example.com", all_projects=False, **ids)
    assert response.status_code == 201, response.text
    assert response.json()["group_ids"] == [group["id"]]
    sara = await accept(world, api, response.json()["token"])
    assert await reach(world, sara) == {world.secret: ("editor", 0)}
    [group] = await groups_of(world, world.owner)
    assert [p["user_id"] for p in group["people"]] == [str(sara.id)]


async def test_who_accepts_waits_for_a_change_of_the_group_holding_no_project(
    world: World, api: Api, db: AsyncSession
) -> None:
    group = await change(world, await new_group(world, "Sales"), projects=[opens(world.secret)])
    made = await invite(world, world.owner, "sara@example.com", group_ids=[group["id"]])
    secret = uuid.UUID(world.secret)
    await access.hold_group_people(db, secret)
    joining = asyncio.create_task(accept(world, api, made.json()["token"]))
    await wait_until_blocked(joining)
    assert not joining.done()
    await db.execute(select(Project.id).where(Project.id == secret).with_for_update(nowait=True))
    await db.commit()
    assert world.secret in await reach(world, await joining)


async def test_an_invitation_gives_no_clearance_above_that_of_who_invites(
    world: World, api: Api, db: AsyncSession
) -> None:
    high = await change(world, await new_group(world, "Direction"), clearance_rank=30)
    low = await new_group(world, "Sales")
    response = await invite(world, world.admin, "a@example.com", group_ids=[high["id"]])
    assert response.json()["code"] == "permission.clearance_above_own"
    response = await invite(world, world.admin, "a@example.com", group_ids=[str(uuid.uuid4())])
    assert response.json()["code"] == "invite.unknown_group"
    # Nor one given to the group while the invitation waited.
    response = await invite(world, world.admin, "a@example.com", group_ids=[low["id"]])
    low = await change(world, low, clearance_rank=30)
    sara = await accept(world, api, response.json()["token"])
    assert (await reach(world, sara))[world.general] == ("viewer", 0)
    assert await db.scalar(select(GroupMember.id)) is None


async def test_the_overview_says_where_an_access_comes_from(world: World) -> None:
    group = await new_group(world, "Sales", world.editor)
    group = await change(world, group, projects=[opens(world.secret, "admin")], role="editor")
    response = await world.owner.client.post(
        f"/projects/{world.secret}/members",
        json={"user_id": str(world.editor.id), "role": "viewer"},
    )
    assert response.status_code == 201, response.text
    assert response.json()["role"] == "viewer"
    overview = (await world.owner.client.get(f"/workspaces/{world.acme}/access")).json()
    assert [g["name"] for g in overview["groups"]] == ["Sales"]
    member = next(m for m in overview["members"] if m["user_id"] == str(world.editor.id))
    assert [place["group_id"] for place in member["groups"]] == [group["id"]]
    secret = next(g for g in member["projects"] if g["project_id"] == world.secret)
    assert (secret["role"], secret["added"], secret["own_role"]) == ("admin", True, "viewer")
    assert secret["added_by"] == "Olivia Owner"
    assert secret["group_ids"] == [group["id"]]
    general = next(g for g in member["projects"] if g["project_id"] == world.general)
    assert (general["added"], general["own_role"], general["group_ids"]) == (False, None, [])


async def test_the_people_of_a_project_say_who_comes_from_a_group(world: World) -> None:
    group = await new_group(world, "Sales", world.editor)
    await change(world, group, projects=[opens(world.secret)])
    path = f"/projects/{world.secret}/members"
    [member] = (await world.owner.client.get(path)).json()
    assert (member["by_hand"], member["groups"], member["role"]) == (False, ["Sales"], "viewer")
    # Nothing was given here to change or take away.
    response = await world.owner.client.delete(f"{path}/{world.editor.id}")
    assert response.json()["code"] == "project_member.not_found"


async def test_limiting_a_person_keeps_what_their_groups_open(world: World) -> None:
    group = await new_group(world, "Sales", world.viewer)
    await change(world, group, projects=[opens(world.secret)])
    await limit(world, world.viewer)
    assert set(await reach(world, world.viewer)) == {world.secret}


@pytest.mark.parametrize("first", ["project", "person"])
async def test_text_a_rule_wrote_from_elsewhere_is_kept_from_who_joins(
    world: World, api: Api, db: AsyncSession, monkeypatch: pytest.MonkeyPatch, first: str
) -> None:
    """Whether the group already opens the project, or starts to with the person in it."""
    install_model(monkeypatch)
    place = await _place(api, world, db)
    await place.limit(world.editor, world.general)
    people, projects = [person(world.editor)], [opens(place.alpha)]
    group = await new_group(world, "Alphas")
    one, other = {"projects": projects}, {"people": people}
    if first == "person":
        one, other = other, one
    group = await change(world, group, **one)
    # Nobody new reads it yet.
    assert await place.written()
    await change(world, group, **other)
    assert await place.reads(world.editor) == (False, False, False)
