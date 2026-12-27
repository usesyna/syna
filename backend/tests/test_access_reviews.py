"""The periodic check of who has access: who answers for whom, and what an answer does."""

import asyncio
import csv
import io
import uuid
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select, text, update

from syna import permissions
from syna.audit.models import AuditEvent
from syna.auth.models import User
from syna.db import SessionLocal
from syna.permissions import Role
from syna.reviews import answers, lists, running, tasks
from syna.reviews.models import AccessReview, AccessReviewEntry, AccessReviewPlan
from syna.workspaces.models import GroupMember, WorkspaceMember

from .conftest import Actor, Api, World
from .test_access import reach
from .test_ends import day
from .test_groups import change, new_group, opens, person


def url(world: World, *rest: str) -> str:
    return "/".join((f"/workspaces/{world.acme}/access-reviews", *rest))


async def start(world: World) -> dict:
    made = await world.owner.client.post(url(world))
    assert made.status_code == 201, made.text
    return made.json()["reviews"][0]


async def mine(world: World, actor: Actor) -> dict[str, dict]:
    found = await actor.client.get(url(world, "mine"))
    assert found.status_code == 200, found.text
    return {item["name"]: item for item in found.json()["lists"]}


def entry(listed: dict, actor: Actor) -> dict:
    [found] = [item for item in listed["people"] if item["user_id"] == str(actor.id)]
    return found


async def answer(world, actor: Actor, item: dict, what: str, status: int = 204) -> None:
    path = url(world, "entries", item["id"])
    given = await actor.client.post(path, json={"answer": what})
    assert given.status_code == status, given.text


async def told(actor: Actor) -> int:
    found = (await actor.client.get("/notifications")).json()["items"]
    return sum(item["kind"] == "access_review" for item in found)


async def a_week_later() -> None:
    async with SessionLocal() as session:
        await session.execute(
            update(AccessReview).values(stage_at=AccessReview.stage_at - timedelta(days=7))
        )
        await session.commit()
    await tasks.go_on.func()


async def of_design(world: World) -> dict:
    """The group of the viewer, that the editor is responsible for and that opens a project."""
    group = await new_group(world, "Design", world.editor, world.viewer)
    return await change(
        world,
        group,
        people=[person(world.editor, is_responsible=True), person(world.viewer)],
        projects=[opens(world.secret)],
    )


async def test_only_owners_decide_when_and_nothing_starts_by_itself(world: World) -> None:
    for actor in (world.admin, world.editor):
        for method, path, body in (
            ("GET", url(world), None),
            ("POST", url(world), None),
            ("PUT", url(world, "schedule"), {"months": 6}),
        ):
            refused = await actor.client.request(method, path, json=body)
            assert refused.status_code == 403, refused.text
    owner = world.owner.client
    assert (await owner.get(url(world))).json() == {"months": None, "next_on": None, "reviews": []}
    await tasks.go_on.func()
    wrong = await owner.put(url(world, "schedule"), json={"months": 5})
    assert wrong.status_code == 422
    turned_on = (await owner.put(url(world, "schedule"), json={"months": 6})).json()
    assert turned_on["months"] == 6
    assert turned_on["reviews"] == []
    in_months = date.fromisoformat(turned_on["next_on"]) - datetime.now(UTC).date()
    assert 180 <= in_months.days <= 185
    await tasks.go_on.func()
    assert (await owner.get(url(world))).json()["reviews"] == []

    async with SessionLocal() as session:
        await session.execute(update(AccessReviewPlan).values(next_on=datetime.now(UTC).date()))
        await session.commit()
    await tasks.go_on.func()
    started = (await owner.get(url(world))).json()
    assert len(started["reviews"]) == 1
    assert started["next_on"] == turned_on["next_on"]
    await tasks.go_on.func()
    assert len((await owner.get(url(world))).json()["reviews"]) == 1
    assert (await owner.post(url(world))).json()["code"] == "access_review.open"
    off = (await owner.put(url(world, "schedule"), json={"months": None})).json()
    assert (off["months"], off["next_on"]) == (None, None)


async def test_who_is_responsible_answers_for_the_people_of_the_group(world: World) -> None:
    await of_design(world)
    await start(world)
    lists = await mine(world, world.editor)
    assert list(lists) == ["Design"]
    design = lists["Design"]
    assert design["is_yours"]
    assert design["waiting_for"] == [entry(design, world.editor)["name"]]
    myself, viewer = entry(design, world.editor), entry(design, world.viewer)
    assert myself["holds"] == ["responsible"]
    assert not myself["can_answer"]
    assert viewer["can_answer"]
    assert viewer["can_remove"]
    await answer(world, world.editor, myself, "keep", 404)
    await answer(world, world.viewer, viewer, "keep", 404)
    await answer(world, world.admin, viewer, "keep", 404)
    assert await mine(world, world.viewer) == {}
    assert world.secret in await reach(world, world.viewer)

    await answer(world, world.editor, viewer, "keep")
    assert world.secret in await reach(world, world.viewer)
    await answer(world, world.editor, viewer, "remove")
    assert world.secret not in await reach(world, world.viewer)
    await answer(world, world.editor, viewer, "keep", 409)
    async with SessionLocal() as session:
        left = await session.scalars(select(GroupMember.user_id))
        assert set(left) == {world.editor.id}


async def test_who_administers_a_private_project_answers_for_who_was_added(world: World) -> None:
    owner = world.owner.client
    members = f"/projects/{world.secret}/members"
    for actor, role in ((world.editor, "admin"), (world.viewer, "viewer")):
        body = {"user_id": str(actor.id), "role": role, "ends_on": day(9)}
        added = await owner.post(members, json=body)
        assert added.status_code == 201, added.text
    await start(world)
    [listed] = (await mine(world, world.editor)).values()
    assert listed["kind"] == "project"
    assert listed["target_id"] == world.secret
    viewer = entry(listed, world.viewer)
    assert (viewer["holds"], viewer["ends_on"]) == (["viewer"], day(9))
    # Who no longer administers it answers for nobody.
    await owner.patch(f"{members}/{world.editor.id}", json={"role": "editor"})
    await answer(world, world.editor, viewer, "remove", 404)
    assert await mine(world, world.editor) == {}
    await owner.patch(f"{members}/{world.editor.id}", json={"role": "admin"})
    await answer(world, world.editor, viewer, "remove")
    assert world.secret not in await reach(world, world.viewer)


async def test_owners_answer_for_admins_and_duties(world: World) -> None:
    member = f"/workspaces/{world.acme}/members/{world.editor.id}"
    given = await world.owner.client.patch(member, json={"duties": ["people", "ai"]})
    assert given.status_code == 200, given.text
    await start(world)
    assert await mine(world, world.admin) == {}
    [listed] = (await mine(world, world.owner)).values()
    assert listed["kind"] == "admins"
    assert listed["is_yours"]
    assert listed["waiting_for"] == []
    assert entry(listed, world.editor)["holds"] == ["ai", "people"]
    alone = entry(listed, world.owner)
    # The only owner says it of themselves, and does not take it away.
    assert alone["can_answer"]
    assert not alone["can_remove"]
    await answer(world, world.owner, alone, "remove", 403)
    await answer(world, world.owner, entry(listed, world.admin), "remove")
    await answer(world, world.owner, entry(listed, world.editor), "remove")
    async with SessionLocal() as session:
        for actor in (world.admin, world.editor):
            now = await session.scalar(
                select(WorkspaceMember).where(
                    WorkspaceMember.user_id == actor.id,
                    WorkspaceMember.workspace_id == uuid.UUID(world.acme),
                )
            )
            assert (now.role, list(now.duties)) == (Role.EDITOR, [])
    await answer(world, world.owner, alone, "keep")
    [done] = (await world.owner.client.get(url(world))).json()["reviews"]
    assert done["finished_at"]
    assert (done["people"], done["answered"], done["removed"]) == (3, 3, 2)
    assert await mine(world, world.owner) == {}


async def test_two_reminders_then_the_owners_and_silence_removes_nobody(world: World) -> None:
    await of_design(world)
    await world.owner.client.put(url(world, "schedule"), json={"months": 3})
    review = await start(world)
    assert (await told(world.editor), await told(world.owner)) == (1, 1)
    assert await told(world.admin) == await told(world.viewer) == 0
    await tasks.go_on.func()
    assert await told(world.editor) == 1
    await a_week_later()
    await tasks.go_on.func()
    await a_week_later()
    assert await told(world.editor) == 3
    assert (await mine(world, world.owner))["Design"]["waiting_for"]
    await a_week_later()
    await a_week_later()
    # Passed: the editor is not told again, and may still answer.
    assert (await told(world.editor), await told(world.owner)) == (3, 4)
    assert (await world.owner.client.get(url(world))).json()["reviews"][0]["with_owners"]
    listed = (await mine(world, world.owner))["Design"]
    assert listed["waiting_for"] == []
    assert listed["is_yours"]
    before = await reach(world, world.viewer)

    async with SessionLocal() as session:
        await session.execute(update(AccessReviewPlan).values(next_on=datetime.now(UTC).date()))
        await session.commit()
    await tasks.go_on.func()
    now = (await world.owner.client.get(url(world))).json()["reviews"]
    assert len(now) == 2
    assert now[1]["id"] == review["id"]
    assert now[1]["finished_at"]
    assert now[1]["answered"] == 0
    assert await reach(world, world.viewer) == before
    # What was asked in the review that ended is no longer shown.
    assert await told(world.editor) == 1


async def test_a_responsible_person_who_left_passes_it_on(world: World) -> None:
    group = await of_design(world)
    await start(world)
    member = f"/workspaces/{world.acme}/members/{world.editor.id}"
    gone = await world.owner.client.patch(member, json={"status": "suspended"})
    assert gone.status_code == 200, gone.text
    listed = (await mine(world, world.owner))["Design"]
    assert listed["is_yours"]
    assert listed["waiting_for"] == []
    group = (await world.owner.client.get(f"/workspaces/{world.acme}/groups")).json()[0]
    await change(
        world,
        group,
        people=[person(world.viewer), person(world.admin, is_responsible=True)],
    )
    assert await told(world.admin) == 0
    await tasks.go_on.func()
    assert await told(world.admin) == 1
    await answer(
        world, world.admin, entry((await mine(world, world.admin))["Design"], world.viewer), "keep"
    )
    assert await told(world.admin) == 0


async def test_who_lost_it_meanwhile_is_not_waited_for(world: World) -> None:
    group = await of_design(world)
    review = await start(world)
    await change(world, group, people=[person(world.editor, is_responsible=True)])
    listed = (await mine(world, world.owner))["Design"]
    viewer = entry(listed, world.viewer)
    assert not viewer["is_there"]
    assert not viewer["can_answer"]
    await answer(world, world.owner, viewer, "keep", 409)
    for listed in (await mine(world, world.owner)).values():
        for item in listed["people"]:
            if item["can_answer"]:
                await answer(world, world.owner, item, "keep")
    [done] = (await world.owner.client.get(url(world))).json()["reviews"]
    assert done["id"] == review["id"]
    assert done["finished_at"]
    assert done["answered"] + done["gone"] == done["people"]


async def test_the_outcome_is_a_file_a_spreadsheet_does_not_run(world: World) -> None:
    group = await of_design(world)
    await change(world, group, name="=HYPERLINK(1)")
    async with SessionLocal() as session:
        await session.execute(
            update(User).where(User.id == world.viewer.id).values(name='@SUM(1), "x"')
        )
        await session.commit()
    review = await start(world)
    listed = (await mine(world, world.editor))["=HYPERLINK(1)"]
    await answer(world, world.editor, entry(listed, world.viewer), "remove")
    path = url(world, review["id"], "file")
    assert (await world.admin.client.get(path)).status_code == 403
    assert (await world.outsider.client.get(path)).status_code == 404
    missing = url(world, str(uuid.uuid4()), "file")
    assert (await world.owner.client.get(missing)).status_code == 404
    file = await world.owner.client.get(path)
    assert file.status_code == 200
    assert "attachment" in file.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(file.text)))
    assert not any(cell.startswith(("=", "+", "-", "@")) for row in rows for cell in row.values())
    [removed] = [row for row in rows if row["Answer"] == "Removed"]
    assert removed["Name"] == "'=HYPERLINK(1)"
    assert removed["Person"] == '\'@SUM(1), "x"'
    assert removed["E-mail"] == world.viewer.email
    assert removed["Answered on"]
    assert {row["Answer"] for row in rows} == {"Removed", "No answer yet"}


async def test_a_token_reads_and_answers_nothing(world: World, api: Api) -> None:
    await of_design(world)
    await start(world)
    script, _ = await api.token(world.owner)
    for method, path in (("GET", url(world)), ("GET", url(world, "mine")), ("POST", url(world))):
        assert (await script.request(method, path)).status_code == 403


@pytest.mark.parametrize(
    ("day", "months", "later"),
    [
        (date(2027, 8, 31), 6, date(2028, 2, 29)),
        (date(2027, 12, 1), 12, date(2028, 12, 1)),
        (date(2027, 11, 30), 3, date(2028, 2, 29)),
    ],
)
def test_months_later_is_a_day_that_exists(day: date, months: int, later: date) -> None:
    assert running._later(day, months) == later


async def test_a_workspace_in_the_trash_waits(world: World) -> None:
    await start(world)
    async with SessionLocal() as session:
        await session.execute(
            text("UPDATE workspaces SET trashed_at = now() WHERE id = :id"), {"id": world.acme}
        )
        await session.commit()
        assert await running.going(session) == []


# --- At the same time -------------------------------------------------------------


async def give(session, world: World, item: dict, *, keep: bool) -> None:
    caller = await permissions.require_workspace_access(
        session, world.owner.principal, uuid.UUID(world.acme)
    )
    await answers.give(session, world.owner.principal, caller, uuid.UUID(item["id"]), keep=keep)


async def test_a_review_does_not_end_under_an_answer(world: World) -> None:
    await of_design(world)
    await world.owner.client.put(url(world, "schedule"), json={"months": 3})
    await start(world)
    viewer = entry((await mine(world, world.owner))["Design"], world.viewer)
    async with SessionLocal() as session:
        await session.execute(update(AccessReviewPlan).values(next_on=datetime.now(UTC).date()))
        await session.commit()
    async with SessionLocal() as answering:
        await give(answering, world, viewer, keep=False)
        ending = asyncio.create_task(tasks.go_on.func())
        await asyncio.sleep(0.5)
        assert not ending.done()
        await answering.commit()
    await asyncio.wait_for(ending, 20)
    async with SessionLocal() as session:
        ended = await session.scalar(
            select(AuditEvent).where(AuditEvent.action == "access_review.finish")
        )
    assert ended.details["removed"] == 1


async def test_the_last_two_answers_at_once_end_it(world: World) -> None:
    await start(world)
    listed = next(iter((await mine(world, world.owner)).values()))
    async with SessionLocal() as one, SessionLocal() as two:
        await give(one, world, entry(listed, world.owner), keep=True)
        other = asyncio.create_task(give(two, world, entry(listed, world.admin), keep=True))
        await asyncio.sleep(0.5)
        await one.commit()
        await asyncio.wait_for(other, 10)
        await two.commit()
    [done] = (await world.owner.client.get(url(world))).json()["reviews"]
    assert done["finished_at"]


# --- What is said -----------------------------------------------------------------


async def test_a_list_is_of_the_owner_while_only_they_can_answer_in_it(world: World) -> None:
    await of_design(world)
    await start(world)
    design = (await mine(world, world.owner))["Design"]
    assert (design["is_yours"], design["waiting_for"]) == (True, [name_of(design, world.editor)])
    assert entry(design, world.editor)["is_yours"]
    assert not entry(design, world.viewer)["is_yours"]
    await answer(world, world.owner, entry(design, world.editor), "keep")
    assert not (await mine(world, world.owner))["Design"]["is_yours"]


def name_of(listed: dict, actor: Actor) -> str:
    return entry(listed, actor)["name"]


async def test_who_lost_it_alone_is_not_counted_as_checked(world: World) -> None:
    group = await of_design(world)
    await start(world)
    await change(world, group, people=[person(world.editor, is_responsible=True)])
    for listed in (await mine(world, world.owner)).values():
        for item in listed["people"]:
            if item["can_answer"]:
                await answer(world, world.owner, item, "keep")
    [done] = (await world.owner.client.get(url(world))).json()["reviews"]
    assert (done["people"], done["answered"], done["gone"]) == (4, 3, 1)


async def test_who_answers_for_a_group_does_not_load_the_whole_review(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    await of_design(world)
    await new_group(world, "Sales", world.admin, world.viewer, world.owner)
    await start(world)
    made = []

    class Counted(lists.ReviewPerson):
        def __init__(self, **fields) -> None:
            made.append(fields["name"])
            super().__init__(**fields)

    monkeypatch.setattr(lists, "ReviewPerson", Counted)
    assert list(await mine(world, world.editor)) == ["Design"]
    assert len(made) == 2


async def test_the_day_of_the_last_review_is_that_of_the_workspace(world: World) -> None:
    owner = world.owner.client
    await owner.patch(f"/workspaces/{world.acme}/settings", json={"time_zone": "Europe/Rome"})
    await start(world)
    # Half past midnight in Rome, still the day before in UTC.
    today = datetime.now(ZoneInfo("Europe/Rome")).date()
    started = datetime.combine(today, time(0, 30), ZoneInfo("Europe/Rome"))
    async with SessionLocal() as session:
        await session.execute(update(AccessReview).values(created_at=started))
        await session.commit()
    planned = (await owner.put(url(world, "schedule"), json={"months": 12})).json()
    assert planned["next_on"] == running._later(today, 12).isoformat()


async def test_owners_are_told_once_when_it_ends(world: World) -> None:
    await start(world)
    listed = next(iter((await mine(world, world.owner)).values()))

    async def ended(actor: Actor) -> list[dict]:
        found = (await actor.client.get("/notifications")).json()["items"]
        return [item for item in found if item["kind"] == "access_review_ended"]

    assert await ended(world.owner) == []
    await answer(world, world.owner, entry(listed, world.owner), "keep")
    await answer(world, world.owner, entry(listed, world.admin), "keep")
    await tasks.go_on.func()
    [notice] = await ended(world.owner)
    assert notice["path"].endswith("/people?open=ws.accessReview")
    assert await told(world.owner) == 0
    for actor in (world.admin, world.editor, world.viewer):
        assert await ended(actor) == []
    inbox = (await world.owner.client.get("/me/inbox", params={"kind": "people"})).json()
    assert "access_review_ended" in str(inbox)
    # Who is no longer an owner does not see it.
    member = f"/workspaces/{world.acme}/members"
    await world.owner.client.patch(f"{member}/{world.admin.id}", json={"role": "owner"})
    await world.admin.client.patch(f"{member}/{world.owner.id}", json={"role": "editor"})
    assert await ended(world.owner) == []


# --- The outcome ------------------------------------------------------------------


async def outcome(world: World, review: dict, of: str) -> list[list[str]]:
    """What the file says each person of a list has, and what became of it."""
    found = await world.owner.client.get(url(world, review["id"], "file"))
    assert found.status_code == 200, found.text
    lines = list(csv.reader(io.StringIO(found.text.lstrip("\ufeff"))))
    return [[line[7], line[9]] for line in lines[1:] if line[3] == of]


async def add_to_secret(world: World, actor: Actor, **role) -> None:
    path = f"/projects/{world.secret}/members"
    added = await world.owner.client.post(path, json={"user_id": str(actor.id), **role})
    assert added.is_success, added.text


async def test_who_has_no_role_of_their_own_in_a_project_has_that_of_the_workspace(
    world: World,
) -> None:
    await add_to_secret(world, world.viewer)
    review = await start(world)
    listed = (await mine(world, world.owner))["Secret"]
    assert entry(listed, world.viewer)["holds"] == ["viewer"]
    assert ["Viewer", "No answer yet"] in await outcome(world, review, "Secret")
    async with SessionLocal() as session:
        await session.execute(update(AccessReviewEntry).values(holds=["of the future"]))
        await session.commit()
    assert ["of the future", "No answer yet"] in await outcome(world, review, "Secret")


async def test_the_file_says_who_still_opens_a_project_through_a_group(world: World) -> None:
    group = await new_group(world, "Design", world.viewer, world.editor)
    group = await change(world, group, projects=[opens(world.secret)])
    for actor in (world.viewer, world.editor, world.admin):
        await add_to_secret(world, actor, role="viewer")
    review = await start(world)
    listed = (await mine(world, world.owner))["Secret"]
    for actor in (world.viewer, world.admin):
        await answer(world, world.owner, entry(listed, actor), "remove")
    path = f"/projects/{world.secret}/members/{world.editor.id}"
    assert (await world.owner.client.delete(path)).is_success
    assert world.secret in await reach(world, world.viewer)
    said = [what for _, what in await outcome(world, review, "Secret")]
    assert "Removed, still opens it through a group" in said
    assert "Removed" in said
    for listed in (await mine(world, world.owner)).values():
        for item in listed["people"]:
            if item["can_answer"] and item["answer"] is None:
                await answer(world, world.owner, item, "keep")
    # As it was when the review ended.
    await change(world, group, projects=[])
    said = [what for _, what in await outcome(world, review, "Secret")]
    assert "Removed, still opens it through a group" in said
    assert "Removed" in said
    assert "Already without it, still opens it through a group" in said


async def test_a_project_in_the_trash_is_not_an_access_that_was_lost(world: World) -> None:
    owner = world.owner.client
    await add_to_secret(world, world.viewer, role="viewer")
    review = await start(world)
    trashed = await owner.post(f"/trash/project/{world.secret}", json={"name": "Secret"})
    assert trashed.is_success, trashed.text
    lists_now = await mine(world, world.owner)
    assert lists_now["Secret"]["in_trash"]
    for name, listed in lists_now.items():
        for item in listed["people"]:
            if name != "Secret":
                await answer(world, world.owner, item, "keep")
    [done] = (await owner.get(url(world))).json()["reviews"]
    assert done["finished_at"]
    assert done["gone"] == 0
    assert done["trashed"] == done["people"] - done["answered"] > 0
    assert (await owner.post(f"/trash/project/{world.secret}/restore")).is_success
    said = {what for _, what in await outcome(world, review, "Secret")}
    assert said == {"Not checked, the project was in the trash"}


async def test_nobody_opens_a_project_in_the_trash_through_a_group(world: World) -> None:
    group = await new_group(world, "Design", world.viewer)
    await change(world, group, projects=[opens(world.secret)])
    await add_to_secret(world, world.viewer, role="viewer")
    review = await start(world)
    listed = (await mine(world, world.owner))["Secret"]
    await answer(world, world.owner, entry(listed, world.viewer), "remove")
    path = f"/trash/project/{world.secret}"
    trashed = await world.owner.client.post(path, json={"name": "Secret"})
    assert trashed.is_success, trashed.text
    assert "Removed" in [what for _, what in await outcome(world, review, "Secret")]
    for listed in (await mine(world, world.owner)).values():
        for item in listed["people"]:
            if item["can_answer"] and item["answer"] is None:
                await answer(world, world.owner, item, "keep")
    assert (await world.owner.client.get(url(world))).json()["reviews"][0]["finished_at"]
    assert "Removed" in [what for _, what in await outcome(world, review, "Secret")]
