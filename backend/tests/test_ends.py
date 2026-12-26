"""Access until a day: in the workspace, in a project, in a group."""

import uuid
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.models import PersonalAccessToken
from syna.db import SessionLocal
from syna.errors import ApiError
from syna.workspaces import access, end_notices, ends, tasks
from syna.workspaces.models import GroupMember, ProjectMember, WorkspaceMember

from .conftest import Actor, Api, World
from .test_access import _membership, in_the_past, reach
from .test_groups import change, new_group, opens, person
from .test_groups import groups_of as _groups_of


def day(after: int) -> str:
    return (datetime.now(ZoneInfo("UTC")).date() + timedelta(days=after)).isoformat()


async def update_member(world: World, actor: Actor, by: Actor | None = None, **fields):
    return await (by or world.owner).client.patch(
        f"/workspaces/{world.acme}/members/{actor.id}", json=fields
    )


async def add(world: World, actor: Actor, project_id: str, by: Actor | None = None, **fields):
    return await (by or world.owner).client.post(
        f"/projects/{project_id}/members", json={"user_id": str(actor.id), **fields}
    )


async def overview(world: World, actor: Actor) -> dict:
    found = await world.owner.client.get(f"/workspaces/{world.acme}/access")
    return next(m for m in found.json()["members"] if m["user_id"] == str(actor.id))


async def notices(actor: Actor) -> list[dict]:
    found = await actor.client.get("/notifications")
    assert found.status_code == 200, found.text
    return [
        (item["place"], item["ending"]["of"], item["ending"]["person"], item["ending"]["ends_on"])
        for item in found.json()["items"]
        if item["kind"] == "access_end"
    ]


async def tell() -> None:
    await tasks.tell_ends.func()


# --- The day --------------------------------------------------------------------


def test_the_last_day_lasts_until_midnight_where_the_workspace_is() -> None:
    rome = ZoneInfo("Europe/Rome")
    now = datetime(2027, 3, 1, 12, tzinfo=UTC)
    # Midnight of 28 March, the night the clocks change, is already in summer time.
    assert ends.end_of(date(2027, 3, 27), rome, now=now) == datetime(2027, 3, 27, 23, tzinfo=UTC)
    assert ends.end_of(date(2027, 3, 28), rome, now=now) == datetime(2027, 3, 28, 22, tzinfo=UTC)
    for wanted in (date(2027, 3, 1), date(2027, 3, 28)):
        assert ends.last_day(ends.end_of(wanted, rome, now=now), rome) == wanted
    # Today there, though not yet in Greenwich.
    late = datetime(2027, 3, 1, 23, 30, tzinfo=UTC)
    with pytest.raises(ApiError):
        ends.end_of(date(2027, 3, 1), rome, now=late)
    assert ends.end_of(date(2027, 3, 2), rome, now=late) is not None


async def test_a_stay_in_the_workspace_ends_with_its_tokens(world: World, api: Api) -> None:
    answer = await update_member(world, world.editor, ends_on=day(3))
    assert answer.status_code == 200, answer.text
    assert (await overview(world, world.editor))["ends_on"] == day(3)
    assert world.general in await reach(world, world.editor)
    script, created = await api.token(world.editor, workspace_id=world.acme)
    assert (await script.get(f"/workspaces/{world.acme}/projects")).status_code == 200
    await in_the_past(WorkspaceMember, _membership(world, world.editor))
    # Nothing, though no job ran.
    assert await reach(world, world.editor) == {}
    for client in (script, world.editor.client):
        refused = await client.get(f"/workspaces/{world.acme}/projects")
        assert refused.status_code in (401, 404) or refused.json() == []
    await tasks.end_access.func()
    member = await overview(world, world.editor)
    assert (member["status"], member["ends_on"], member["projects"]) == ("suspended", None, [])
    async with SessionLocal() as session:
        kept = select(PersonalAccessToken.id).where(
            PersonalAccessToken.id == uuid.UUID(created["id"])
        )
        assert await session.scalar(kept) is None
    # Let in again, without an end and without the tokens of before.
    assert (await update_member(world, world.editor, status="active")).status_code == 200
    assert world.general in await reach(world, world.editor)


async def test_a_place_in_a_project_ends_and_what_a_group_gives_stays(world: World) -> None:
    answer = await add(world, world.editor, world.secret, role="editor", ends_on=day(3))
    assert answer.status_code == 201, answer.text
    assert answer.json()["ends_on"] == day(3)
    group = await new_group(world, "Sales", world.editor)
    await change(world, group, projects=[opens(world.secret)])
    assert (await reach(world, world.editor))[world.secret][0] == "editor"
    await in_the_past(
        ProjectMember,
        ProjectMember.user_id == world.editor.id,
        ProjectMember.project_id == uuid.UUID(world.secret),
    )
    await tasks.end_access.func()
    assert (await reach(world, world.editor))[world.secret][0] == "viewer"
    [member] = (await world.owner.client.get(f"/projects/{world.secret}/members")).json()
    assert (member["by_hand"], member["ends_on"], member["groups"]) == (False, None, ["Sales"])
    # Added again, without the end of before.
    answer = await add(world, world.editor, world.secret)
    assert (answer.status_code, answer.json()["ends_on"]) == (201, None)


async def test_an_end_is_moved_and_taken_away(world: World) -> None:
    path = f"/projects/{world.secret}/members/{world.editor.id}"
    await add(world, world.editor, world.secret, role="viewer", ends_on=day(3))
    kept = await world.owner.client.patch(path, json={"role": "editor"})
    assert (kept.json()["role"], kept.json()["ends_on"]) == ("editor", day(3))
    moved = await world.owner.client.patch(path, json={"role": "editor", "ends_on": day(9)})
    assert moved.json()["ends_on"] == day(9)
    gone = await world.owner.client.patch(path, json={"role": "editor", "ends_on": None})
    assert gone.json()["ends_on"] is None
    projects = [{"project_id": world.secret, "role": "editor", "ends_on": day(5)}]
    assert (await update_member(world, world.editor, projects=projects)).status_code == 200
    [grant] = [
        g
        for g in (await overview(world, world.editor))["projects"]
        if g["project_id"] == world.secret
    ]
    assert grant["ends_on"] == day(5)


async def test_an_end_is_only_for_who_can_have_one(world: World, api: Api) -> None:
    answer = await update_member(world, world.owner, ends_on=day(3))
    assert answer.json()["code"] == "member.owner_end"
    await update_member(world, world.admin, ends_on=day(3))
    answer = await update_member(world, world.admin, role="owner")
    assert answer.json()["code"] == "member.owner_end"
    for wanted in (None, day(30)):
        answer = await update_member(world, world.admin, by=world.admin, ends_on=wanted)
        assert (answer.status_code, answer.json()["code"]) == (403, "access.not_yourself")
    assert (await update_member(world, world.editor, ends_on=day(-1))).status_code == 422
    # Never with a token.
    script, _ = await api.token(world.owner, scope="write")
    answer = await script.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}", json={"ends_on": day(3)}
    )
    assert (answer.status_code, answer.json()["code"]) == (403, "auth.session_required")


async def test_nobody_keeps_what_a_group_gives_them_for_a_time(world: World) -> None:
    """Who administers a project until a day cannot add themselves to it for good."""
    group = await new_group(world, "Advisers", world.editor)
    people = [person(world.editor, ends_on=day(3))]
    await change(world, group, projects=[opens(world.secret, "admin")], people=people)
    answer = await add(world, world.editor, world.secret, by=world.editor)
    assert (answer.status_code, answer.json()["code"]) == (403, "access.not_yourself")
    # Somebody else they may add.
    assert (await add(world, world.viewer, world.secret, by=world.editor)).status_code == 201
    await add(world, world.editor, world.secret, role="admin", ends_on=day(3))
    answer = await world.editor.client.patch(
        f"/projects/{world.secret}/members/{world.editor.id}",
        json={"role": "admin", "ends_on": None},
    )
    assert (answer.status_code, answer.json()["code"]) == (403, "access.not_yourself")
    # Nor a clearance.
    group = await new_group(world, "Direction", world.admin)
    await change(world, group, clearance_rank=30)
    answer = await update_member(world, world.admin, by=world.admin, clearance_rank=30)
    assert (answer.status_code, answer.json()["code"]) == (403, "access.not_yourself")


# --- The notice -------------------------------------------------------------------


async def test_a_week_before_the_person_and_who_takes_care_are_told(world: World) -> None:
    await add(world, world.admin, world.secret, role="admin")
    await add(world, world.editor, world.secret, ends_on=day(20))
    await tell()
    assert await notices(world.editor) == []
    path = f"/projects/{world.secret}/members/{world.editor.id}"
    await world.owner.client.patch(path, json={"role": None, "ends_on": day(5)})
    await tell()
    await tell()
    assert await notices(world.editor) == [("Secret", "project", None, day(5))]
    assert await notices(world.admin) == [("Secret", "project", "Editor", day(5))]
    # The owner did not administer it by name, and hears nothing.
    assert await notices(world.owner) == []
    # Another day is said again, and an end taken away is not there any more.
    await world.owner.client.patch(path, json={"role": None, "ends_on": day(6)})
    await tell()
    assert {ends_on for *_, ends_on in await notices(world.editor)} == {day(6)}
    await world.owner.client.patch(path, json={"role": None, "ends_on": None})
    assert await notices(world.editor) == []


async def test_who_is_responsible_hears_of_the_ends_of_their_group(world: World) -> None:
    group = await new_group(world, "Advisers", world.editor, world.viewer)
    people = [person(world.editor, is_responsible=True), person(world.viewer, ends_on=day(2))]
    await change(world, group, projects=[opens(world.secret)], people=people)
    await update_member(world, world.viewer, ends_on=day(4))
    await tell()
    assert await notices(world.editor) == [("Advisers", "group", "Viewer", day(2))]
    assert sorted(await notices(world.viewer)) == [
        ("Acme", "workspace", None, day(4)),
        ("Advisers", "group", None, day(2)),
    ]
    assert await notices(world.admin) == [("Acme", "workspace", "Viewer", day(4))]
    # Out of charge, the notice about somebody else goes too.
    [group] = await _groups_of(world, world.owner)
    await change(world, group, people=[person(world.viewer, ends_on=day(2))])
    assert await notices(world.editor) == []


async def test_a_notice_that_nobody_can_get_is_not_tried_for_ever(
    world: World, db: AsyncSession
) -> None:
    await update_member(world, world.viewer, ends_on=day(4))
    await update_member(world, world.viewer, status="suspended")
    assert await end_notices.tell(db) == 1
    await db.commit()
    assert await end_notices.tell(db) == 0


async def test_an_end_is_worked_out_once_for_many(world: World, db: AsyncSession) -> None:
    group = await new_group(world, "Fair", world.editor, world.viewer)
    people = [person(world.editor, ends_on=day(2)), person(world.viewer, ends_on=day(2))]
    await change(world, group, projects=[opens(world.secret)], people=people)
    past = datetime.now(UTC) - timedelta(minutes=1)
    await db.execute(update(GroupMember).values(ends_at=past))
    await db.execute(
        update(ProjectMember)
        .where(ProjectMember.project_id == uuid.UUID(world.secret))
        .values(valid_until=past)
    )
    await db.commit()
    due = [(uuid.UUID(world.acme), actor.id) for actor in (world.editor, world.viewer)]
    assert await access.expired(db) == sorted(due)
    await tasks.end_access.func()
    db.expire_all()
    assert await db.scalar(select(func.count()).select_from(GroupMember)) == 0
    assert await access.expired(db) == []
