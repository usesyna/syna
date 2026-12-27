"""Asking to open something one cannot see, and what each answer does."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.db import SessionLocal
from syna.mcp.tools import TOOLS
from syna.requests import asking, tasks
from syna.requests.models import AccessRequest, RequestStatus
from syna.workspaces.models import WorkspaceMember

from .conftest import Actor, Api, World
from .messaging import add_member, create_channel
from .search_support import run_jobs
from .test_access import reach
from .test_ends import day
from .test_groups import change, new_group, opens
from .test_guests import invite_guest
from .test_limited_members import limit
from .test_pages import create as create_page
from .test_private_pages import change as change_privacy
from .test_private_pages import tree_sharing_clearance  # noqa: F401

NOWHERE = "/pages/00000000-0000-4000-8000-000000000000"


@pytest.fixture(autouse=True)
def _no_limit() -> None:
    asking.hourly.clear()


async def ask(actor: Actor, path: str, note: str | None = None):
    answer = await actor.client.post("/access-requests", json={"path": path, "note": note})
    assert (answer.status_code, answer.content) == (202, b""), answer.text
    await run_jobs()
    return answer


async def requests(actor: Actor, kind: str = "access_requested") -> list[dict]:
    found = await actor.client.get("/notifications")
    assert found.status_code == 200, found.text
    return [item for item in found.json()["items"] if item["kind"] == kind]


async def only(actor: Actor) -> dict:
    [notice] = await requests(actor)
    answer = await actor.client.get(f"/access-requests/{notice['source']['id']}")
    assert answer.status_code == 200, answer.text
    return answer.json()


async def reply(actor: Actor, request: dict, answer: str, status: int = 204, **fields) -> dict:
    if answer != "no":
        fields = {"shown": request.get("shown"), **fields}
    response = await actor.client.post(
        f"/access-requests/{request['id']}/answer", json={"answer": answer, **fields}
    )
    assert response.status_code == status, response.text
    return response.json() if response.content else {}


async def rows() -> list[AccessRequest]:
    async with SessionLocal() as session:
        return list(await session.scalars(select(AccessRequest).order_by(AccessRequest.created_at)))


async def opens_page(actor: Actor, page: dict) -> bool:
    return (await actor.client.get(f"/pages/{page['id']}")).status_code == 200


# --- What who asks is told ----------------------------------------------------


async def test_the_answer_is_the_same_whether_it_exists_or_not(world: World) -> None:
    page = await create_page(world.owner, world.secret, "Plan")
    answers = [
        await ask(world.viewer, path, "Please")
        for path in (
            f"/pages/{page['id']}",
            f"/pages/{page['id']}",
            NOWHERE,
            "/w/acme/p/secret",
            "/w/acme/p/nothing",
            "/w/nowhere",
            "nonsense",
        )
    ]
    assert len({(a.status_code, a.content, str(a.headers)) for a in answers}) == 1
    # Nothing before asking, nor after, tells one from the other.
    for path in (f"/pages/{page['id']}", NOWHERE):
        seen = await world.viewer.client.get(path)
        assert (seen.status_code, seen.json()["code"]) == (404, seen.json()["code"])
    assert await requests(world.viewer) == []


async def test_how_often_is_counted_before_anything_is_looked_for(world: World) -> None:
    for _ in range(asking.hourly.limit):
        await world.viewer.client.post("/access-requests", json={"path": NOWHERE})
    for path in (NOWHERE, "/w/acme/p/secret"):
        answer = await world.viewer.client.post("/access-requests", json={"path": path})
        assert (answer.status_code, answer.json()["code"]) == (429, "access_request.too_many")


async def test_tokens_neither_ask_nor_answer(api: Api, world: World) -> None:
    await ask(world.viewer, "/w/acme/p/secret")
    request = await only(world.owner)
    script, _ = await api.token(world.owner, workspace_id=world.acme)
    assert (
        await script.post("/access-requests", json={"path": "/w/acme/p/secret"})
    ).status_code == 403
    assert (await script.get(f"/access-requests/{request['id']}")).status_code == 403
    refused = await script.post(f"/access-requests/{request['id']}/answer", json={"answer": "no"})
    assert refused.status_code == 403
    listed = (await script.get("/notifications")).json()
    assert [i for i in listed.get("items", []) if i["kind"] == "access_requested"] == []


async def test_only_what_they_cannot_open_in_a_workspace_of_theirs_is_asked(world: World) -> None:
    await ask(world.viewer, "/w/acme/p/general")
    await ask(world.outsider, "/w/acme/p/secret")
    await ask(world.outsider, "/w/acme")
    assert await rows() == []


# --- Who answers ----------------------------------------------------------------


async def test_who_runs_the_project_answers_and_it_is_in_their_inbox(world: World) -> None:
    await world.owner.client.post(
        f"/projects/{world.secret}/members", json={"user_id": str(world.editor.id), "role": "admin"}
    )
    page = await create_page(world.editor, world.secret, "Plan", level_rank=0)
    path = f"/w/acme/p/secret/pages/{page['id']}"
    await ask(world.viewer, path, "For the budget")
    request = await only(world.editor)
    assert (request["title"], request["note"], request["project_name"]) == (
        "Plan",
        "For the budget",
        "Secret",
    )
    assert (request["blocked"], request["whole_project"], request["can_end"]) == (None, True, True)
    # The nearest are told; the admins of the workspace may answer all the same.
    assert await requests(world.owner) == []
    assert (await world.owner.client.get(f"/access-requests/{request['id']}")).status_code == 200
    inbox = (await world.editor.client.get("/me/inbox")).json()["notices"]
    assert [(n["kind"], n["place"], n["excerpt"]) for n in inbox] == [
        ("access_requested", "Plan", "For the budget")
    ]
    # Asking again joins it.
    await ask(world.viewer, path, "Really")
    assert (await only(world.editor))["note"] == "Really"
    assert len(await rows()) == 1
    # Who stops running the project is shown it no more.
    await world.owner.client.patch(
        f"/projects/{world.secret}/members/{world.editor.id}", json={"role": "editor"}
    )
    assert await requests(world.editor) == []
    assert (await world.editor.client.get(f"/access-requests/{request['id']}")).status_code == 404


async def test_letting_them_read_until_a_day(world: World, api: Api) -> None:
    await ask(world.viewer, "/w/acme/p/secret/files")
    request = await only(world.owner)
    await reply(world.owner, request, "read", ends_on=day(3))
    assert (await reach(world, world.viewer))[world.secret][0] == "viewer"
    [member] = (await world.owner.client.get(f"/projects/{world.secret}/members")).json()
    assert member["ends_on"] == day(3)
    [told] = await requests(world.viewer, "access_given")
    assert (told["place"], told["path"], told["actor_id"]) == ("Secret", "/w/acme/p/secret", None)
    assert await requests(world.owner) == []
    [row] = await rows()
    assert (row.status, row.note, row.decided_by_id) == ("approved", None, world.owner.id)
    actions = [
        (e["action"], e["target_type"])
        for e in await api.audit(world.owner, world.acme)
        if e["action"].startswith("access_request")
    ]
    assert actions == [("access_request.approve", "project"), ("access_request.create", "project")]
    # When it is over, what they were told is not shown either.
    await world.owner.client.delete(f"/projects/{world.secret}/members/{world.viewer.id}")
    assert await requests(world.viewer, "access_given") == []


async def test_a_no_reaches_nobody_for_a_while(world: World) -> None:
    await ask(world.viewer, "/w/acme/p/secret")
    await reply(world.owner, await only(world.owner), "no")
    assert world.secret not in await reach(world, world.viewer)
    assert await requests(world.viewer, "access_given") == []
    await ask(world.viewer, "/w/acme/p/secret")
    assert await requests(world.owner) == []
    async with SessionLocal() as session:
        long_ago = datetime.now(UTC) - timedelta(days=31)
        await session.execute(update(AccessRequest).values(decided_at=long_ago))
        await session.commit()
    await ask(world.viewer, "/w/acme/p/secret")
    assert len(await requests(world.owner)) == 1


async def test_nobody_answers_their_own(world: World) -> None:
    """An admin who reads less than a page is at: only an owner reads it."""
    page = await create_page(world.owner, world.general, "Salaries", level_rank=30)
    await ask(world.admin, f"/pages/{page['id']}")
    assert await requests(world.admin) == []
    request = await only(world.owner)
    assert (request["raises_clearance"], request["can_end"]) == (True, False)
    for answer in ("read", "no"):
        await reply(world.admin, request, answer, 404)
    await reply(world.owner, request, "read", 422, ends_on=day(3))
    await reply(world.owner, request, "read")
    assert await opens_page(world.admin, page)


async def test_above_the_clearance_of_who_answers_it_goes_to_an_owner(world: World) -> None:
    page = await create_page(world.owner, world.general, "Salaries", level_rank=30)
    await ask(world.editor, f"/pages/{page['id']}")
    assert await requests(world.admin) == []
    assert len(await requests(world.owner)) == 1


async def test_the_admin_of_a_project_does_not_raise_a_clearance(world: World) -> None:
    await world.owner.client.post(
        f"/projects/{world.general}/members",
        json={"user_id": str(world.editor.id), "role": "admin"},
    )
    page = await create_page(world.editor, world.general, "Costs", level_rank=10)
    await ask(world.viewer, f"/pages/{page['id']}")
    request = await only(world.editor)
    assert request["blocked"] == "limit"
    await reply(world.editor, request, "read", 409)
    # So the owners are told too. Who runs the workspace does not raise it either.
    assert await requests(world.admin) == []
    seen = (await world.admin.client.get(f"/access-requests/{request['id']}")).json()
    assert seen["blocked"] == "limit"
    await reply(world.admin, seen, "read", 409)
    await reply(world.owner, await only(world.owner), "read")
    assert await opens_page(world.viewer, page)


async def test_only_an_owner_answers_with_a_group_that_raises_the_clearance(world: World) -> None:
    group = await new_group(world, "Finance", world.editor)
    await change(world, group, projects=[opens(world.secret)], clearance_rank=10)
    await world.owner.client.post(
        f"/projects/{world.secret}/members", json={"user_id": str(world.admin.id), "role": "admin"}
    )
    await ask(world.viewer, "/w/acme/p/secret")
    request = await only(world.admin)
    assert (request["blocked"], request["groups"]) == (None, [])
    await reply(world.admin, request, "group", 409, group_id=group["id"])
    seen = await world.owner.client.get(f"/access-requests/{request['id']}")
    assert [found["id"] for found in seen.json()["groups"]] == [group["id"]]


async def test_a_group_opens_it_after_saying_what_else_it_does(world: World) -> None:
    group = await new_group(world, "Finance", world.editor)
    await change(world, group, projects=[opens(world.secret), opens(world.general, "editor")])
    await new_group(world, "Friends")
    await ask(world.viewer, "/w/acme/p/secret")
    request = await only(world.owner)
    assert [g["name"] for g in request["groups"]] == ["Finance"]
    chosen = {"group_id": group["id"], "ends_on": day(5)}
    shown = await reply(world.owner, request, "group", 409, **chosen)
    assert shown["code"] == "group.confirmation_required"
    assert {e["project_name"] for e in shown["params"]["change"]["effects"]} == {
        "Secret",
        "General",
    }
    assert world.secret not in await reach(world, world.viewer)
    await reply(
        world.owner, request, "group", confirm=shown["params"]["change"]["confirm"], **chosen
    )
    assert world.secret in await reach(world, world.viewer)


async def test_a_group_the_caller_does_not_keep_is_not_offered(world: World) -> None:
    group = await new_group(world, "Finance")
    await change(world, group, projects=[opens(world.secret)])
    await world.owner.client.post(
        f"/projects/{world.secret}/members", json={"user_id": str(world.editor.id), "role": "admin"}
    )
    await ask(world.viewer, "/w/acme/p/secret")
    request = await only(world.editor)
    assert request["groups"] == []
    await reply(world.editor, request, "group", 409, group_id=group["id"])


# --- What is kept for some people ---------------------------------------------


@pytest.mark.usefixtures("tree_sharing_clearance")
async def test_who_keeps_a_private_page_answers_for_it(world: World) -> None:
    page = await create_page(world.editor, world.general, "Diary", level_rank=0)
    await change_privacy(world.editor, page, "self")
    await ask(world.viewer, f"/pages/{page['id']}")
    # Not the admins, who cannot open it.
    assert await requests(world.owner) == []
    request = await only(world.editor)
    assert (request["whole_project"], request["groups"], request["can_end"]) == (False, [], False)
    await reply(world.editor, request, "read")
    assert await opens_page(world.viewer, page)
    assert not await opens_page(world.owner, page)
    # A log says nothing of it to who cannot open it.
    log = (await world.owner.client.get(f"/workspaces/{world.acme}/audit")).text
    assert page["id"] not in log


@pytest.mark.usefixtures("tree_sharing_clearance")
async def test_who_keeps_a_page_does_not_open_its_project(world: World) -> None:
    await limit(world, world.viewer)
    page = await create_page(world.editor, world.general, "Diary", level_rank=0)
    await change_privacy(world.editor, page, "self")
    await ask(world.viewer, f"/pages/{page['id']}")
    request = await only(world.editor)
    assert request["blocked"] == "project"
    await reply(world.editor, request, "read", 409)
    await reply(world.editor, request, "no")


async def test_a_private_page_its_owner_cannot_share_is_said_to_be_so(world: World) -> None:
    page = await create_page(world.owner, world.general, "Diary", level_rank=0)
    await change_privacy(world.owner, page, "self")
    inside = await create_page(world.owner, world.general, "Notes", parent_id=page["id"])
    await ask(world.viewer, f"/pages/{inside['id']}")
    request = await only(world.owner)
    assert request["blocked"] == "page"
    await reply(world.owner, request, "read", 409)


async def test_a_private_channel_is_opened_by_who_manages_it(world: World) -> None:
    channel = await create_channel(
        world.editor, world.general, "board", is_private=True, level_rank=0
    )
    await ask(world.viewer, f"/messages/{channel['id']}")
    assert await requests(world.owner) == []
    await reply(world.editor, await only(world.editor), "read")
    opened = await world.viewer.client.get(f"/conversations/{channel['id']}")
    assert opened.status_code == 200


async def test_it_closes_when_access_comes_another_way(world: World) -> None:
    channel = await create_channel(
        world.editor, world.general, "board", is_private=True, level_rank=0
    )
    await ask(world.viewer, f"/w/acme/c/{channel['id']}")
    await ask(world.viewer, "/w/acme/p/secret")
    assert (await add_member(world.editor, channel, world.viewer)).status_code < 300
    await world.owner.client.post(
        f"/projects/{world.secret}/members", json={"user_id": str(world.viewer.id)}
    )
    await run_jobs()
    assert {row.status for row in await rows()} == {RequestStatus.CLOSED}
    assert await requests(world.owner) == await requests(world.editor) == []


async def test_it_closes_when_the_thing_or_the_person_goes(world: World) -> None:
    page = await create_page(world.owner, world.secret, "Plan")
    await ask(world.viewer, f"/pages/{page['id']}")
    request = await only(world.owner)
    assert (await world.owner.client.delete(f"/pages/{page['id']}")).is_success
    await reply(world.owner, request, "read", 404)
    await tasks.look_again.func()
    assert [row.status for row in await rows()] == [RequestStatus.CLOSED]
    await ask(world.viewer, "/w/acme/p/secret")
    await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.viewer.id}", json={"status": "suspended"}
    )
    assert await requests(world.owner) == []
    await tasks.look_again.func()
    assert {row.status for row in await rows()} == {RequestStatus.CLOSED}
    await world.owner.client.delete(f"/workspaces/{world.acme}/members/{world.viewer.id}")
    assert await rows() == []


async def test_who_comes_to_run_the_project_later_is_told(world: World) -> None:
    await ask(world.viewer, "/w/acme/p/secret")
    await world.owner.client.post(
        f"/projects/{world.secret}/members", json={"user_id": str(world.editor.id), "role": "admin"}
    )
    await tasks.look_again.func()
    assert len(await requests(world.editor)) == 1
    assert len(await requests(world.owner)) == 1


# --- People from outside ------------------------------------------------------


async def test_a_guest_is_given_a_page_and_never_a_project(api: Api, world: World) -> None:
    channel = await create_channel(world.owner, world.general, "talk")
    guest = await invite_guest(api, world.owner, world.acme, "g@partner.example.com", channel)
    page = await create_page(world.owner, world.general, "Offer", level_rank=0)
    await ask(guest, "/w/acme/p/general")
    request = await only(world.owner)
    assert (request["person"]["is_guest"], request["blocked"], request["groups"]) == (
        True,
        "guest",
        [],
    )
    await reply(world.owner, request, "no")
    await ask(guest, f"/pages/{page['id']}")
    request = await only(world.owner)
    assert (request["blocked"], request["whole_project"], request["can_end"]) == (None, False, True)
    await reply(world.owner, request, "read", ends_on=day(4))
    [shared] = (await guest.client.get("/shared-pages")).json()
    assert (shared["page_id"], shared["expires_at"] is not None) == (page["id"], True)
    [told] = await requests(guest, "access_given")
    assert (told["path"], told["actor_id"]) == (f"/pages/{page['id']}", None)


async def test_a_database_is_opened_alone(world: World) -> None:
    await limit(world, world.viewer)
    database = await create_page(
        world.owner, world.general, "Clients", kind="database", level_rank=0
    )
    await ask(world.viewer, f"/pages/{database['id']}")
    request = await only(world.owner)
    assert (request["whole_project"], request["can_end"]) == (False, True)
    await reply(world.owner, request, "read")
    assert world.general not in await reach(world, world.viewer)
    assert [p["page_id"] for p in (await world.viewer.client.get("/shared-pages")).json()] == [
        database["id"]
    ]


async def test_two_answers_at_once_are_one(world: World, db: AsyncSession) -> None:
    await ask(world.viewer, "/w/acme/p/secret")
    request = await only(world.owner)
    await reply(world.admin, request, "no")
    await reply(world.owner, request, "read", 404)
    assert (await db.get(AccessRequest, uuid.UUID(request["id"]))).status == "declined"


def test_an_agent_has_no_way_to_ask() -> None:
    assert not {name for name in TOOLS if "access" in name}


# --- At the same time, and after a while ------------------------------------------


def membership(world: World):
    return select(WorkspaceMember).where(
        WorkspaceMember.user_id == world.viewer.id,
        WorkspaceMember.workspace_id == uuid.UUID(world.acme),
    )


@pytest.mark.parametrize("what", ["ask", "answer"])
async def test_who_leaves_and_their_request_do_not_wait_for_each_other(
    world: World, what: str
) -> None:
    await ask(world.viewer, "/w/acme/p/secret", "First")
    request = await only(world.owner)
    async with SessionLocal() as leaving, SessionLocal() as asking_again:
        # The membership first, and with it what they asked for.
        member = await leaving.scalar(membership(world).with_for_update())
        if what == "ask":
            other = asking.ask(asking_again, world.viewer.id, "/w/acme/p/secret", "Second")
        else:
            other = reply(world.owner, request, "read", 404)
        other = asyncio.create_task(other)
        await asyncio.sleep(1)
        assert not other.done()
        await leaving.execute(text("SET LOCAL lock_timeout = '2s'"))
        await leaving.delete(member)
        await leaving.commit()
        await asyncio.wait_for(other, 10)
        await asking_again.commit()
    assert await rows() == []


async def test_of_two_asks_at_once_the_second_note_is_kept(world: World) -> None:
    path = "/w/acme/p/secret"
    async with SessionLocal() as one, SessionLocal() as two:
        await asking.ask(one, world.viewer.id, path, "First")
        second = asyncio.create_task(asking.ask(two, world.viewer.id, path, "Second"))
        await asyncio.sleep(0.5)
        assert not second.done()
        await one.commit()
        await asyncio.wait_for(second, 10)
        await two.commit()
    assert (await only(world.owner))["note"] == "Second"


async def test_a_no_given_while_another_lets_them_in_gives_nothing(world: World) -> None:
    await ask(world.viewer, "/w/acme/p/secret")
    request = await only(world.owner)
    async with SessionLocal() as holding, SessionLocal() as saying_no:
        await holding.scalar(membership(world).with_for_update())
        letting = asyncio.create_task(reply(world.owner, request, "read", 404))
        await asyncio.sleep(1)
        assert not letting.done()
        await saying_no.execute(text("SET LOCAL lock_timeout = '2s'"))
        await saying_no.execute(update(AccessRequest).values(status=RequestStatus.DECLINED))
        await saying_no.commit()
        await holding.commit()
        await asyncio.wait_for(letting, 10)
    assert world.secret not in await reach(world, world.viewer)


async def test_a_new_note_does_not_put_off_the_look_at_a_request(world: World) -> None:
    await ask(world.viewer, "/w/acme/p/secret", "First")
    [before] = await rows()
    await ask(world.viewer, "/w/acme/p/secret", "Second")
    [after] = await rows()
    assert (after.note, after.updated_at) == ("Second", before.updated_at)


async def test_a_request_nobody_answers_ends_after_sixty_days(world: World) -> None:
    await ask(world.viewer, "/w/acme/p/secret")

    async def aged(days: int) -> None:
        async with SessionLocal() as session:
            then = datetime.now(UTC) - timedelta(days=days)
            await session.execute(update(AccessRequest).values(created_at=then))
            await session.commit()
        await tasks.look_again.func()

    await aged(59)
    assert [row.status for row in await rows()] == [RequestStatus.OPEN]
    await aged(61)
    assert [row.status for row in await rows()] == [RequestStatus.CLOSED]
    assert await requests(world.owner) == await requests(world.viewer, "access_given") == []
    # Asking again is as the first time.
    await ask(world.viewer, "/w/acme/p/secret")
    assert len(await requests(world.owner)) == 1


async def test_the_requests_are_looked_at_a_few_at_a_time_and_all_in_turn(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tasks, "BATCH", 1, raising=False)
    for actor in (world.viewer, world.editor):
        await ask(actor, "/w/acme/p/secret")
    seen = []

    async def looked(_, request_id: uuid.UUID) -> bool:
        seen.append(request_id)
        # One that cannot be looked at does not keep the others waiting.
        raise RuntimeError

    monkeypatch.setattr(asking, "close", looked)
    await tasks.look_again.func()
    assert len(seen) == 1
    await tasks.look_again.func()
    assert len(set(seen)) == 2


@pytest.mark.parametrize("what", ["raised", "moved"])
async def test_what_changed_since_it_was_shown_is_not_given(world: World, what: str) -> None:
    owner = world.owner.client
    page = await create_page(world.owner, world.secret, "Plan", level_rank=0)
    await ask(world.viewer, f"/pages/{page['id']}")
    request = await only(world.owner)
    before = await reach(world, world.viewer)
    if what == "raised":
        done = await owner.put(f"/pages/{page['id']}/level", json={"level_rank": 30})
    else:
        board = await owner.post(
            f"/workspaces/{world.acme}/projects",
            json={"name": "Board", "visibility": "private", "default_level_rank": 0},
        )
        done = await owner.post(
            f"/pages/{page['id']}/move",
            json={"project_id": board.json()["id"], "parent_id": None, "confirm_widening": True},
        )
    assert done.is_success, done.text
    refused = await reply(world.owner, request, "read", 409)
    assert refused["code"] == "access_request.changed"
    await reply(world.owner, {"id": request["id"]}, "read", 422)
    assert await reach(world, world.viewer) == before
    # What it is now, shown again, can be given.
    now = await only(world.owner)
    assert now["shown"] != request["shown"]
    await reply(world.owner, now, "read")
    assert await opens_page(world.viewer, page)


@pytest.mark.usefixtures("tree_sharing_clearance")
async def test_who_may_not_know_the_asker_does_not_answer(world: World) -> None:
    await limit(world, world.viewer, world.secret)
    page = await create_page(world.editor, world.general, "Diary", level_rank=0)
    await change_privacy(world.editor, page, "self")
    await ask(world.viewer, f"/pages/{page['id']}", "Please")
    request = await only(world.editor)
    outside = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}",
        json={
            "all_projects": False,
            "is_external": True,
            "projects": [{"project_id": world.general, "role": None}],
        },
    )
    assert outside.is_success, outside.text
    # Told while they were inside, they no longer see it.
    assert await requests(world.editor) == []
    seen = await world.editor.client.get(f"/access-requests/{request['id']}")
    assert seen.status_code == 404
    await reply(world.editor, request, "no", 404)
    async with SessionLocal() as session:
        await session.execute(update(AccessRequest).values(status=RequestStatus.CLOSED))
        await session.commit()
    # Asked again, it finds nobody who can answer.
    await ask(world.viewer, f"/pages/{page['id']}")
    assert await requests(world.editor) == []
    assert [row.status for row in await rows()] == [RequestStatus.CLOSED]
