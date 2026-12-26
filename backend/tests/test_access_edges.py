"""Access at its edges: two changes at once, an end that has just come, a group that is full,
and what an invitation says against what it gives."""

import asyncio
import uuid
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.models import PersonalAccessToken
from syna.db import SessionLocal
from syna.workspaces import access, ends, groups, tasks
from syna.workspaces.models import GroupMember, Role, WorkspaceMember

from .conftest import PASSWORD, Actor, Api, World, wait_for_waiters
from .test_access import _membership, in_the_past, reach
from .test_ends import add, day, overview, update_member
from .test_groups import accept, change, groups_of, invite, new_group, opens, person, state, url


async def _grant(world: World, actor: Actor, project_id: str) -> dict:
    grants = (await overview(world, actor))["projects"]
    return next(grant for grant in grants if grant["project_id"] == project_id)


# --- A change against another ---------------------------------------------------


async def test_a_lower_role_and_an_end_are_given_together(world: World) -> None:
    assert (await add(world, world.editor, world.secret, role="admin")).status_code == 201
    projects = [{"project_id": world.secret, "role": "viewer", "ends_on": day(5)}]
    assert (await update_member(world, world.editor, projects=projects)).status_code == 200
    grant = await _grant(world, world.editor, world.secret)
    assert (grant["role"], grant["ends_on"]) == ("viewer", day(5))
    assert (await reach(world, world.editor))[world.secret][0] == "viewer"


async def test_an_end_somebody_brought_nearer_is_not_moved_back(world: World) -> None:
    await add(world, world.editor, world.secret, role="editor", ends_on=day(30))
    read = {"project_id": world.secret, "role": "editor", "ends_on": day(30)}
    path = f"/projects/{world.secret}/members/{world.editor.id}"
    nearer = await world.owner.client.patch(path, json={"role": "editor", "ends_on": day(3)})
    assert nearer.status_code == 200, nearer.text
    answer = await update_member(
        world,
        world.editor,
        projects=[read, {"project_id": world.general, "role": None}],
        before={"all_projects": True, "projects": [read]},
    )
    assert (answer.status_code, answer.json()["code"]) == (409, "member.projects_changed")
    assert (await _grant(world, world.editor, world.secret))["ends_on"] == day(3)


async def test_another_end_leaves_the_role_somebody_lowered(world: World) -> None:
    await add(world, world.editor, world.secret, role="editor")
    path = f"/projects/{world.secret}/members/{world.editor.id}"
    assert (await world.owner.client.patch(path, json={"role": "viewer"})).status_code == 200
    # From a screen that still shows the role of before: it says only what it changes.
    moved = await world.owner.client.patch(path, json={"ends_on": day(3)})
    assert moved.status_code == 200, moved.text
    assert (moved.json()["role"], moved.json()["ends_on"]) == ("viewer", day(3))


async def test_who_becomes_external_meanwhile_is_not_made_responsible(world: World) -> None:
    group = await new_group(world, "Sales", world.editor)
    async with SessionLocal() as session:
        member = await session.scalar(
            select(WorkspaceMember).where(_membership(world, world.editor)).with_for_update()
        )
        await access.give(session, member, all_projects=False, is_external=True)
        saving = asyncio.create_task(
            world.owner.client.put(
                url(world, group),
                json=state(group, people=[person(world.editor, is_responsible=True)]),
            )
        )
        await wait_for_waiters(1)
        await session.commit()
    answer = await saving
    assert (answer.status_code, answer.json()["code"]) == (422, "group.external_responsible")


async def test_an_external_person_looks_after_no_group(world: World) -> None:
    group = await new_group(world, "Sales", world.editor)
    await change(world, group, people=[person(world.editor, is_responsible=True)])
    assert len(await groups_of(world, world.editor)) == 1
    async with SessionLocal() as session:
        await session.execute(
            update(WorkspaceMember)
            .where(_membership(world, world.editor))
            .values(is_external=True, all_projects=False)
        )
        await session.commit()
    assert await groups_of(world, world.editor) == []


# --- An end that has just come ---------------------------------------------------


@pytest.mark.parametrize("fields", [{"ends_on": 9}, {"ends_on": None}, {"status": "active"}])
async def test_a_longer_stay_brings_back_nothing_of_the_one_that_ended(
    world: World, api: Api, fields: dict
) -> None:
    await update_member(world, world.editor, ends_on=day(3))
    _, created = await api.token(world.editor, workspace_id=world.acme)
    await in_the_past(WorkspaceMember, _membership(world, world.editor))
    # Before the job that closes the stay.
    if isinstance(fields.get("ends_on"), int):
        fields = {"ends_on": day(9)}
    answer = await update_member(world, world.editor, **fields)
    assert answer.status_code == 200, answer.text
    # Closed first: only who lets them in again, saying so, does.
    assert answer.json()["status"] == ("active" if "status" in fields else "suspended")
    async with SessionLocal() as session:
        kept = select(PersonalAccessToken.id).where(
            PersonalAccessToken.id == uuid.UUID(created["id"])
        )
        assert await session.scalar(kept) is None


async def test_a_charge_that_ended_does_not_stand_in_the_way(
    world: World, db: AsyncSession
) -> None:
    # The group opens nothing: no access of theirs ends with it.
    group = await new_group(world, "Sales", world.editor)
    await change(world, group, people=[person(world.editor, is_responsible=True, ends_on=day(2))])
    await in_the_past(GroupMember, GroupMember.user_id == world.editor.id)
    answer = await update_member(world, world.editor, all_projects=False, is_external=True)
    assert answer.status_code == 200, answer.text
    await tasks.end_access.func()
    assert await db.scalar(select(func.count()).select_from(GroupMember)) == 0


async def test_ends_are_worked_out_a_few_people_at_a_time(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    people = [world.admin, world.editor, world.viewer]
    for actor in people:
        await update_member(world, actor, ends_on=day(3))
        await in_the_past(WorkspaceMember, _membership(world, actor))
    monkeypatch.setattr(access, "BATCH", 2, raising=False)
    batches, end = [], access.end

    async def watched(session, workspace_id, user_ids):
        batches.append(len(user_ids))
        if world.editor.id in user_ids:
            raise RuntimeError("this one does not work out")
        await end(session, workspace_id, user_ids)

    monkeypatch.setattr(access, "end", watched)
    await tasks.end_access.func()
    assert max(batches) <= 2
    # Who shared a batch with the one that fails does not wait for them.
    found = {actor.id: (await overview(world, actor))["status"] for actor in people}
    assert found == {
        world.admin.id: "suspended",
        world.editor.id: "active",
        world.viewer.id: "suspended",
    }


def test_the_last_day_is_right_where_midnight_is_skipped() -> None:
    santiago = ZoneInfo("America/Santiago")
    now = datetime(2027, 9, 1, 12, tzinfo=UTC)
    # On 5 September the clocks go from midnight to one.
    for wanted in (date(2027, 9, 3), date(2027, 9, 4), date(2027, 9, 5)):
        assert ends.last_day(ends.end_of(wanted, santiago, now=now), santiago) == wanted


# --- What an invitation says, and gives ------------------------------------------


async def told(api: Api, token: str) -> dict:
    found = await api.client().get(f"/auth/invites/{token}")
    assert found.status_code == 200, found.text
    return found.json()


async def test_a_full_group_lets_nobody_else_in_and_who_manages_it_hears(
    world: World, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    group = await change(
        world,
        await new_group(world, "Sales", world.editor),
        projects=[opens(world.secret, "editor")],
        people=[person(world.editor, is_responsible=True)],
    )
    tokens = [
        (await invite(world, world.owner, f"p{n}@example.com", group_ids=[group["id"]])).json()[
            "token"
        ]
        for n in range(2)
    ]
    monkeypatch.setattr(groups, "MAX_PEOPLE", 2)
    # Both at once for the one place left.
    answers = await asyncio.gather(
        *(
            api.client().post(
                f"/auth/invites/{token}/accept", json={"name": "Sara", "password": PASSWORD}
            )
            for token in tokens
        )
    )
    assert [answer.status_code for answer in answers] == [200, 200]
    async with SessionLocal() as session:
        assert await session.scalar(select(func.count()).select_from(GroupMember)) == 2
    for actor, hears in ((world.owner, 1), (world.editor, 1), (world.viewer, 0)):
        found = (await actor.client.get("/notifications")).json()["items"]
        full = [item for item in found if item["kind"] == "group_full"]
        assert [item["place"] for item in full] == ["Sales"] * hears
    # Nor is it promised to who opens an invitation now.
    late = await invite(world, world.owner, "late@example.com", group_ids=[group["id"]])
    assert world.secret not in {
        one["id"] for one in (await told(api, late.json()["token"]))["projects"]
    }


async def test_an_invitation_says_nothing_it_will_not_give(world: World, api: Api) -> None:
    group = await change(world, await new_group(world, "Sales"), projects=[opens(world.secret)])
    made = await invite(
        world, world.admin, "sara@example.com", all_projects=False, group_ids=[group["id"]]
    )
    token = made.json()["token"]
    assert [one["id"] for one in (await told(api, token))["projects"]] == [world.secret]
    # Above what the admin who invites may give.
    await change(world, group, clearance_rank=30)
    assert (await told(api, token))["projects"] == []
    assert await reach(world, await accept(world, api, token)) == {}


@pytest.mark.parametrize("everywhere", [True, False])
@pytest.mark.parametrize("own", [None, "viewer", "editor"])
@pytest.mark.parametrize("by_group", ["viewer", "admin"])
@pytest.mark.parametrize("space", [None, "editor"])
async def test_an_invitation_says_each_role_as_it_will_be(
    world: World, api: Api, everywhere: bool, own: str | None, by_group: str, space: str | None
) -> None:
    group = await change(
        world,
        await new_group(world, "Sales"),
        projects=[opens(world.secret, by_group), opens(world.general)],
        role=space,
    )
    made = await invite(
        world,
        world.owner,
        "sara@example.com",
        role="viewer",
        all_projects=everywhere,
        projects=[{"project_id": world.secret, "role": own}],
        group_ids=[group["id"]],
    )
    token = made.json()["token"]
    said = await told(api, token)
    roles = {one["id"]: one["role"] or said["role"] for one in said["projects"]}
    sara = await accept(world, api, token)
    assert {key: Role(role) for key, role in roles.items()} == {
        key: role for key, (role, _) in (await reach(world, sara)).items()
    }


async def test_what_is_foreseen_is_what_the_person_gets(world: World, api: Api) -> None:
    group = await change(
        world,
        await new_group(world, "Sales"),
        projects=[opens(world.secret, "admin")],
        role="editor",
        clearance_rank=20,
    )
    asked = {
        "role": "viewer",
        "clearance_rank": 10,
        "all_projects": False,
        "projects": [{"project_id": world.general, "role": "viewer"}],
        "group_ids": [group["id"]],
    }
    path = f"/workspaces/{world.acme}/invites"
    found = await world.owner.client.post(f"{path}/preview", json=asked)
    assert found.status_code == 200, found.text
    promised = found.json()

    made = await world.owner.client.post(path, json={**asked, "email": "sara@example.com"})
    assert made.status_code == 201, made.text
    sara = await accept(world, api, made.json()["token"])
    given = {one["project_id"]: one["role"] or promised["role"] for one in promised["projects"]}
    assert {key: Role(role) for key, role in given.items()} == {
        key: role for key, (role, _) in (await reach(world, sara)).items()
    }
    members = (await world.owner.client.get(f"/workspaces/{world.acme}/members")).json()
    member = next(one for one in members if one["email"] == "sara@example.com")
    assert (member["role"], member["clearance_rank"]) == (
        promised["role"],
        promised["clearance_rank"],
    )

    # Only who may invite asks, and not above what they may give.
    assert (await world.editor.client.post(f"{path}/preview", json=asked)).status_code == 403
    high = await change(world, await new_group(world, "Board"), clearance_rank=30)
    above = {**asked, "group_ids": [high["id"]]}
    assert (await world.admin.client.post(f"{path}/preview", json=above)).status_code == 403
