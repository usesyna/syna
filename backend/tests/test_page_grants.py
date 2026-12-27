"""Pages and databases shared with single people: guests, and members without the project.

Whatever is not shared carries a word of its own (``zq…zq``). The walks ask every readable
route, the reads by POST and the tools of agents as the people something was shared with, and
look for those words: only the routes of ``syna.grants`` may show what was shared, and none
may show anything else.
"""

import asyncio
import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import realtime
from syna.config import get_settings
from syna.db import SessionLocal
from syna.grants.models import GrantAccess, PageGrant
from syna.notifications.models import Notification
from syna.pages import service as pages
from syna.pages.models import Page
from syna.workspaces.models import WorkspaceMember

from .conftest import Actor, Api, Streams, World
from .database_support import add_property, create_database, create_row, update_row
from .mcp_support import call, connect
from .messaging import create_channel
from .route_walk import api_routes
from .test_database_view_block import view_block
from .test_guests import invite_guest
from .test_pages_realtime import Collaborator, Server, server  # noqa: F401
from .test_private_pages import change as change_privacy
from .test_sharing import (
    allow,
    attachment_url,
    cells_of,
    cite,
    image,
    level,
    link_to,
    page,
    paragraph,
    person,
    publish,
    store,
    t,
    upload,
)


@pytest.fixture(autouse=True)
def _storage(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path / "blobs")


@pytest.fixture
async def guest(api: Api, world: World) -> Actor:
    channel = await create_channel(world.editor, world.general, "with-partner", level_rank=0)
    return await invite_guest(
        api, world.owner, world.acme, "gina@partner.example.com", channel, clearance_rank=0
    )


@pytest.fixture
async def helper(api: Api, world: World) -> Actor:
    """A member of the workspace, with clearance 10, who has no project."""
    actor = await api.join(world.owner, world.acme, "helper@example.com", clearance_rank=10)
    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{actor.id}", json={"all_projects": False, "projects": []}
    )
    assert response.is_success, response.text
    return actor


async def give(actor: Actor, page_id: str, to: Actor, expect: int = 200, **body) -> dict:
    response = await actor.client.put(f"/pages/{page_id}/grants/{to.id}", json=body)
    assert response.status_code == expect, response.text
    return response.json()


async def take(actor: Actor, page_id: str, to: Actor, expect: int = 200) -> dict:
    response = await actor.client.delete(f"/pages/{page_id}/grants/{to.id}")
    assert response.status_code == expect, response.text
    return response.json()


async def mine(actor: Actor) -> list[dict]:
    response = await actor.client.get("/shared-pages")
    assert response.status_code == 200, response.text
    return response.json()


async def grant_of(actor: Actor, page_id: str) -> str:
    return next(item["id"] for item in await mine(actor) if item["page_id"] == page_id)


async def opens(actor: Actor, grant_id: str, page_id: str | None = None) -> dict | None:
    """The page as the person reads it, or None when it is not there."""
    url = f"/shared-pages/{grant_id}" + (f"/pages/{page_id}" if page_id else "")
    response = await actor.client.get(url)
    if response.status_code == 404:
        return None
    assert response.status_code == 200, response.text
    return response.json()


def rows_of(read: dict) -> set[str]:
    return {cells["title"][0]["text"] for cells in cells_of(read["page"]["view"]).values()}


async def people_of(actor: Actor, page_id: str) -> dict[str, dict]:
    response = await actor.client.get(f"/pages/{page_id}/access")
    assert response.status_code == 200, response.text
    return {entry["user_id"]: entry for entry in response.json()["people"]}


# --- What a guest reads -----------------------------------------------------


async def test_a_guest_reads_the_page_and_only_by_choice_the_pages_inside(
    world: World, guest: Actor
) -> None:
    brief = await page(world.owner, world.general, "Brief", level_rank=0)
    inside = await page(world.owner, world.general, "zqinsidezq", parent_id=brief["id"])
    await level(world.owner, inside["id"], 0)
    await store(brief["id"], paragraph(t("Terms "), link_to(inside["id"])))
    await store(inside["id"], paragraph(t("Prices")))
    assert await mine(guest) == []

    await give(world.owner, brief["id"], guest)
    [shared] = await mine(guest)
    assert (shared["title"], shared["kind"], shared["can_comment"]) == ("Brief", "doc", False)
    grant = shared["id"]
    read = await opens(guest, grant)
    assert "Terms" in json.dumps(read["page"]["content"])
    assert "zqinsidezq" not in json.dumps(read)
    assert inside["id"] not in json.dumps(read)
    assert read["page"]["workspace_name"] is None
    assert await opens(guest, grant, inside["id"]) is None

    await give(world.owner, brief["id"], guest, include_inside=True)
    assert await grant_of(guest, brief["id"]) == grant
    assert "zqinsidezq" in json.dumps(await opens(guest, grant))
    assert "Prices" in json.dumps((await opens(guest, grant, inside["id"]))["page"]["content"])


async def test_what_is_added_or_raised_later_follows_the_ceiling_of_the_guest(
    world: World, guest: Actor
) -> None:
    brief = await page(world.owner, world.general, "Brief", level_rank=0)
    await give(world.owner, brief["id"], guest, include_inside=True)
    grant = await grant_of(guest, brief["id"])
    later = await page(world.owner, world.general, "Later", parent_id=brief["id"], level_rank=0)
    above = await page(
        world.owner, world.general, "zqabovezq", parent_id=brief["id"], level_rank=10
    )
    below_above = await page(
        world.owner, world.general, "zqbelowzq", parent_id=above["id"], level_rank=10
    )
    private = await page(
        world.owner, world.general, "zqprivatezq", parent_id=brief["id"], level_rank=0
    )
    await change_privacy(world.owner, private, "self")
    await store(
        brief["id"],
        paragraph(*(link_to(p["id"]) for p in (later, above, below_above, private))),
    )
    read = json.dumps(await opens(guest, grant))
    assert "Later" in read
    for hidden in (above, below_above, private):
        assert hidden["id"] not in read
        assert await opens(guest, grant, hidden["id"]) is None
    assert "zq" not in read

    # Raised above the guest: closed, and out of their list, at once.
    await level(world.owner, later["id"], 10)
    assert await opens(guest, grant, later["id"]) is None
    await level(world.owner, brief["id"], 10)
    assert await opens(guest, grant) is None
    assert await mine(guest) == []
    # Who shared it is told why nobody new can have it.
    refused = await give(world.owner, brief["id"], guest, 422)
    assert refused["code"] == "page_grant.clearance"


async def test_a_grant_never_opens_what_who_gave_it_could_not_read(api: Api, world: World) -> None:
    channel = await create_channel(world.owner, world.general, "partners")
    cleared = await invite_guest(
        api, world.owner, world.acme, "cleared@partner.example.com", channel, clearance_rank=20
    )
    async with SessionLocal() as session:
        await session.execute(
            update(WorkspaceMember)
            .where(WorkspaceMember.user_id == cleared.id)
            .values(clearance_rank=20, given_clearance_rank=20)
        )
        await session.commit()
    await _guest_setting(world, "managers")
    brief = await page(world.editor, world.general, "Brief", level_rank=0)
    await give(world.editor, brief["id"], cleared, include_inside=True)
    grant = await grant_of(cleared, brief["id"])
    above = await page(
        world.owner, world.general, "zqabovezq", parent_id=brief["id"], level_rank=20
    )
    # The guest is cleared for 20, the editor who shared it only for 10.
    assert await opens(cleared, grant, above["id"]) is None
    assert "zq" not in json.dumps(await opens(cleared, grant))
    await give(world.owner, brief["id"], cleared, include_inside=True)
    assert await opens(cleared, grant, above["id"]) is not None


@pytest.mark.parametrize("how", ["taken", "expired", "trashed", "private", "left", "moved"])
async def test_access_ends_at_once(
    api: Api, world: World, guest: Actor, streams: Streams, how: str
) -> None:
    brief = await page(world.owner, world.general, "Brief", level_rank=0)
    picture = await upload(world.owner, world.general, 0)
    # A page with files is never made private.
    pictures = [] if how == "private" else [image(attachment_url(picture))]
    await store(brief["id"], paragraph(t("Terms")), *pictures)
    await give(world.owner, brief["id"], guest, access="comment")
    grant = await grant_of(guest, brief["id"])
    file = f"/shared-pages/{grant}/pages/{brief['id']}/attachments/{picture}"
    assert "Terms" in json.dumps(await opens(guest, grant))
    assert (await guest.client.get(file)).status_code == (200 if pictures else 404)
    stream = await streams.connect(guest)

    if how == "taken":
        await take(world.owner, brief["id"], guest)
    elif how == "expired":
        async with SessionLocal() as session:
            past = datetime.now(UTC) - timedelta(seconds=1)
            await session.execute(update(PageGrant).values(expires_at=past))
            await session.commit()
    elif how == "trashed":
        assert (await world.owner.client.delete(f"/pages/{brief['id']}")).is_success
    elif how == "private":
        await change_privacy(world.owner, brief, "self")
    elif how == "left":
        gone = await world.owner.client.delete(f"/workspaces/{world.acme}/members/{guest.id}")
        assert gone.is_success, gone.text
        async with SessionLocal() as session:
            assert await session.scalar(select(PageGrant.id)) is None
    elif how == "moved":
        async with SessionLocal() as session:
            values = {
                "workspace_id": uuid.UUID(world.other),
                "project_id": uuid.UUID(world.other_general),
            }
            await session.execute(
                update(Page).where(Page.id == uuid.UUID(brief["id"])).values(**values)
            )
            await session.commit()

    if how in ("taken", "trashed", "private"):
        # What they keep open is told to read again.
        assert (await stream.expect("access.changed"))["data"] == {"workspace_id": world.acme}
    assert await opens(guest, grant) is None
    assert (await guest.client.get(file)).status_code == 404
    comments = f"/shared-pages/{grant}/pages/{brief['id']}/discussions"
    assert (await guest.client.get(comments)).status_code == 404
    assert (await guest.client.post(comments, json={"text": "Hi"})).status_code == 404
    assert await mine(guest) == []


# --- Who may share ----------------------------------------------------------


async def _guest_setting(world: World, value: str) -> None:
    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"guests": value}
    )
    assert response.status_code == 200, response.text


async def test_who_may_share_with_guests_follows_the_setting_of_the_workspace(
    api: Api, world: World, guest: Actor
) -> None:
    own = await page(world.editor, world.general, "Own", level_rank=0)
    other = await page(world.owner, world.general, "Other", level_rank=0)
    await _guest_setting(world, "admins")
    await give(world.editor, own["id"], guest, 403)
    await give(world.admin, own["id"], guest)
    await take(world.editor, own["id"], guest, 403)
    await _guest_setting(world, "managers")
    await give(world.editor, own["id"], guest)
    # Not a page of someone else, nor as a viewer.
    await give(world.editor, other["id"], guest, 403)
    await give(world.viewer, own["id"], guest, 403)
    await _guest_setting(world, "off")
    await give(world.owner, other["id"], guest, 403)
    # What was shared can still be taken back.
    await take(world.owner, own["id"], guest)
    await take(world.owner, own["id"], guest, 404)


async def test_only_what_can_be_shared_is_with_who_can_have_it(
    api: Api, world: World, guest: Actor, helper: Actor
) -> None:
    brief = await page(world.owner, world.general, "Brief", level_rank=0)
    # Never edit, though the code knows the word.
    await give(world.owner, brief["id"], guest, 422, access="edit")
    assert GrantAccess.EDIT.allows(GrantAccess.COMMENT)
    past = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    refused = await give(world.owner, brief["id"], guest, 422, expires_at=past)
    assert refused["code"] == "page_grant.expiry_past"
    # Pages go to guests; members get the project, or a database.
    assert (await give(world.owner, brief["id"], helper, 422))["code"] == "page_grant.guests_only"
    assert (await give(world.owner, brief["id"], world.outsider, 404))[
        "code"
    ] == "page_grant.unknown_person"
    private = await page(world.owner, world.general, "Private", level_rank=0)
    await change_privacy(world.owner, private, "self")
    assert (await give(world.owner, private["id"], guest, 409))["code"] == "page_grant.private_page"
    database = await create_database(world.owner, world.general, "Cases", level_rank=0)
    row = await create_row(world.owner, database, "Row")
    assert (await give(world.owner, row["id"], guest, 409))["code"] == "page_grant.unsupported_kind"
    assert (await give(world.owner, database["id"], world.editor, 409))[
        "code"
    ] == "page_grant.already_reads"
    # The person it is about cannot share it on, nor see who else has it.
    await give(world.owner, brief["id"], guest)
    for method, url in (
        ("PUT", f"/pages/{brief['id']}/grants/{guest.id}"),
        ("GET", f"/pages/{brief['id']}/access"),
        ("GET", f"/pages/{brief['id']}/grant-candidates"),
        ("GET", f"/workspaces/{world.acme}/page-grants"),
    ):
        assert (await guest.client.request(method, url, json={})).status_code == 403, url
    # A token never shares, takes back or reads what was shared.
    tokens, _ = await api.token(world.owner)
    assert (await tokens.put(f"/pages/{brief['id']}/grants/{guest.id}", json={})).status_code == 403
    assert (await tokens.delete(f"/pages/{brief['id']}/grants/{guest.id}")).status_code == 403


async def test_who_can_see_a_page_and_why(world: World, guest: Actor, helper: Actor) -> None:
    brief = await page(world.owner, world.general, "Brief", level_rank=0)
    inside = await page(world.owner, world.general, "In", parent_id=brief["id"], level_rank=0)
    above = await page(world.owner, world.general, "Up", parent_id=brief["id"], level_rank=10)
    await give(world.owner, brief["id"], guest, access="comment", include_inside=True)
    people = await people_of(world.owner, brief["id"])
    assert people[str(world.owner.id)]["reason"] == "workspace_admin"
    assert people[str(world.editor.id)]["reason"] == "workspace"
    assert str(helper.id) not in people
    entry = people[str(guest.id)]
    assert (entry["external"], entry["reason"], entry["role"]) == (True, "shared", None)
    assert (entry["grant"]["access"], entry["grant"]["via"]) == ("comment", None)
    assert [e["external"] for u, e in people.items() if u != str(guest.id)] == [False] * (
        len(people) - 1
    )
    # On a page inside, the page it was given with is named.
    entry = (await people_of(world.owner, inside["id"]))[str(guest.id)]
    assert entry["grant"]["via"] == {"page_id": brief["id"], "title": "Brief"}
    assert str(guest.id) not in await people_of(world.owner, above["id"])
    assert str(world.viewer.id) not in await people_of(world.owner, above["id"])
    # A private page lists the people it is kept for.
    await change_privacy(world.owner, inside, "self")
    people = await people_of(world.owner, inside["id"])
    assert {u: e["reason"] for u, e in people.items()} == {str(world.owner.id): "chosen"}

    listed = await world.admin.client.get(f"/workspaces/{world.acme}/page-grants")
    assert [(g["user_id"], g["title"]) for g in listed.json()] == [(str(guest.id), "Brief")]
    # An admin is not told the titles of pages they cannot open.
    await level(world.owner, brief["id"], 30)
    listed = await world.admin.client.get(f"/workspaces/{world.acme}/page-grants")
    assert listed.json() == []
    refused = await world.editor.client.get(f"/workspaces/{world.acme}/page-grants")
    assert refused.status_code == 403


async def test_every_change_is_in_the_audit_log_without_titles(
    api: Api, world: World, guest: Actor
) -> None:
    brief = await page(world.owner, world.general, "zqtitlezq", level_rank=0)
    until = (datetime.now(UTC) + timedelta(days=3)).isoformat()
    await give(world.owner, brief["id"], guest)
    await give(world.owner, brief["id"], guest, access="comment", expires_at=until)
    await take(world.owner, brief["id"], guest)
    events = [e for e in await api.audit(world.owner, world.acme) if "person" in e["action"]]
    assert [event["action"] for event in reversed(events)] == [
        "page.share_with_person",
        "page.change_person_access",
        "page.stop_sharing_with_person",
    ]
    assert all(event["metadata"]["user_id"] == str(guest.id) for event in events)
    assert all(event["metadata"]["email"] == guest.email for event in events)
    assert events[1]["metadata"]["access"] == "comment"
    assert "zq" not in json.dumps([event["metadata"] for event in events])


async def test_letting_a_guest_read_more_is_told_before_it_happens(
    api: Api, world: World, guest: Actor
) -> None:
    brief = await page(world.owner, world.general, "Brief", level_rank=0)
    other = await page(world.owner, world.general, "Other", level_rank=0)
    high = await page(world.owner, world.general, "High", level_rank=10)
    await give(world.owner, brief["id"], guest)

    async def move(actor_client, page_id: str, **body):
        return await actor_client.post(
            f"/pages/{page_id}/move", json={"parent_id": brief["id"], **body}
        )

    # Without the pages inside, nobody gains anything by a move.
    preview = await move(world.owner.client, other["id"], dry_run=True)
    assert preview.json()["move_change"] is None
    await give(world.owner, brief["id"], guest, include_inside=True)
    preview = await move(world.owner.client, other["id"], dry_run=True)
    change = preview.json()["move_change"]
    assert (change["widening"], change["gained_total"]) == (True, 1)
    assert change["gained_access"] == [{"role": "guest", "clearance_rank": 0, "count": 1}]
    refused = await move(world.owner.client, other["id"])
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "page.widening_confirmation_required"
    tokens, _ = await api.token(world.owner)
    assert (await move(tokens, other["id"], confirm_widening=True)).status_code == 403
    # Above the guest, nothing to confirm.
    assert (await move(world.owner.client, high["id"])).status_code == 200
    moved = await move(world.owner.client, other["id"], confirm_widening=True)
    assert moved.status_code == 200, moved.text
    grant = await grant_of(guest, brief["id"])
    assert await opens(guest, grant, other["id"]) is not None
    assert await opens(guest, grant, high["id"]) is None

    lower = f"/pages/{high['id']}/level"
    told = await world.owner.client.post(lower, json={"level_rank": 0, "dry_run": True})
    if told.status_code == 405:
        told = await world.owner.client.put(lower, json={"level_rank": 0, "dry_run": True})
    assert "Gina Guest" in [who["name"] for who in told.json()["gained_access"]], told.text


async def test_a_page_made_private_is_taken_back_and_says_so(
    api: Api, world: World, guest: Actor
) -> None:
    top = await page(world.owner, world.general, "Top", level_rank=0)
    draft = await page(world.owner, world.general, "Draft", parent_id=top["id"], level_rank=0)
    inside = await page(world.owner, world.general, "Inside", parent_id=draft["id"], level_rank=0)
    for one in (draft, inside):
        await give(world.owner, one["id"], guest)
    told = await change_privacy(world.owner, draft, "self", confirm=False)
    assert "Gina Guest" in [person["name"] for person in told["lost"]]
    assert [person["name"] for person in told["unshared"]] == ["Gina Guest"]
    assert len(await mine(guest)) == 2
    await change_privacy(world.owner, draft, "self")
    assert await mine(guest) == []
    ended = [
        event
        for event in await api.audit(world.owner, world.acme)
        if event["action"] == "page.stop_sharing_with_person"
    ]
    assert {event["target_id"] for event in ended} == {draft["id"], inside["id"]}

    told = await change_privacy(world.owner, draft, "project", confirm=False)
    assert "Gina Guest" not in [person["name"] for person in told["gained"]]
    await change_privacy(world.owner, draft, "project")
    assert await mine(guest) == []

    # Opened again where the pages inside are shared too: said among those who gain it.
    await change_privacy(world.owner, draft, "self")
    await give(world.owner, top["id"], guest, include_inside=True)
    told = await change_privacy(world.owner, draft, "project", confirm=False)
    assert "Gina Guest" in [person["name"] for person in told["gained"]]


async def test_a_page_in_a_row_is_taken_back_when_the_row_is_limited(
    world: World, guest: Actor
) -> None:
    deals = await create_database(world.owner, world.general, "Deals", level_rank=0)
    who = await add_property(world.owner, deals, "Who", "person")
    row = await create_row(world.owner, deals, "One")
    notes = await page(world.owner, world.general, "Notes", parent_id=row["id"], level_rank=0)
    await give(world.owner, notes["id"], guest)
    url = f"/databases/{deals['id']}"
    # Keeping the database for some people waits for a person to take it back.
    refused = await world.owner.client.patch(url, json={"restricted_to": []})
    assert (refused.status_code, refused.json()["code"]) == (409, "page_grant.still_shared")
    limited = await world.owner.client.patch(url, json={"restricted_by": [who["id"]]})
    assert limited.is_success, limited.text
    assert await mine(guest) == []
    opened = await world.owner.client.patch(url, json={"restricted_by": None})
    assert opened.is_success, opened.text
    assert await mine(guest) == []


async def test_a_grant_goes_no_further_than_who_shared_it_reads_today(
    api: Api, world: World, guest: Actor, streams: Streams
) -> None:
    lead = await api.join(
        world.owner, world.acme, "lead@example.com", role="admin", clearance_rank=20
    )
    channel = await create_channel(world.owner, world.general, "cleared", level_rank=0)
    cleared = await invite_guest(
        api, world.owner, world.acme, "cleared@partner.example.com", channel, clearance_rank=0
    )
    async with SessionLocal() as session:
        await session.execute(
            update(WorkspaceMember)
            .where(WorkspaceMember.user_id == cleared.id)
            .values(clearance_rank=20, given_clearance_rank=20)
        )
        await session.commit()
    brief = await page(world.owner, world.general, "Brief", level_rank=0)
    inside = await page(world.owner, world.general, "In", parent_id=brief["id"], level_rank=10)
    await give(lead, brief["id"], cleared, include_inside=True)
    grant = await grant_of(cleared, brief["id"])
    assert await opens(cleared, grant, inside["id"]) is not None
    member = f"/workspaces/{world.acme}/members/{lead.id}"

    async def lead_becomes(**change) -> None:
        response = await world.owner.client.patch(member, json=change)
        assert response.is_success, response.text

    await lead_becomes(clearance_rank=0)
    assert await opens(cleared, grant, inside["id"]) is None
    assert await opens(cleared, grant) is not None
    entry = (await people_of(world.owner, brief["id"]))[str(cleared.id)]
    assert not entry["grant"]["stopped"]

    live = await streams.connect(cleared)
    await lead_becomes(status="suspended")
    await live.expect("access.changed")
    assert await mine(cleared) == []
    assert await opens(cleared, grant) is None
    entry = (await people_of(world.owner, brief["id"]))[str(cleared.id)]
    assert entry["grant"]["stopped"]
    # What nobody answers for is not said to widen anything.
    other = await page(world.owner, world.general, "Other", level_rank=0)
    moved = await world.owner.client.post(
        f"/pages/{other['id']}/move", json={"parent_id": brief["id"], "dry_run": True}
    )
    assert moved.json()["move_change"] is None
    # Somebody else who may share it confirms it.
    await give(world.owner, brief["id"], cleared, include_inside=True)
    assert await opens(cleared, grant, inside["id"]) is not None
    assert not (await people_of(world.owner, brief["id"]))[str(cleared.id)]["grant"]["stopped"]


async def test_sharing_waits_for_a_change_of_who_reads_the_page(world: World, guest: Actor) -> None:
    brief = await page(world.owner, world.general, "Brief", level_rank=0)
    async with SessionLocal() as session:
        await pages.lock_tree(session, uuid.UUID(world.general))
        sharing = asyncio.create_task(
            world.owner.client.put(
                f"/pages/{brief['id']}/grants/{guest.id}",
                json={"access": "read", "include_inside": False, "expires_at": None},
            )
        )
        await asyncio.wait([sharing], timeout=1)
        assert not sharing.done()
        await session.execute(
            update(Page).where(Page.id == uuid.UUID(brief["id"])).values(level_rank=30)
        )
        await session.commit()
    refused = await sharing
    assert (refused.status_code, refused.json()["code"]) == (422, "page_grant.clearance")
    assert await mine(guest) == []


async def test_a_move_counts_every_grant_that_opens_the_new_place(
    world: World, guest: Actor
) -> None:
    top = await page(world.owner, world.general, "Top", level_rank=0)
    middle = await page(world.owner, world.general, "Middle", parent_id=top["id"], level_rank=0)
    other = await page(world.owner, world.general, "Other", level_rank=0)
    below = await page(world.owner, world.general, "Below", parent_id=other["id"], level_rank=0)
    await give(world.owner, top["id"], guest, include_inside=True)
    # The nearest grant says less than the one around it.
    await give(world.owner, middle["id"], guest)
    url = f"/pages/{other['id']}/move"
    told = await world.owner.client.post(url, json={"parent_id": middle["id"], "dry_run": True})
    assert told.json()["move_change"]["gained_total"] == 1, told.text
    refused = await world.owner.client.post(url, json={"parent_id": middle["id"]})
    assert refused.json()["code"] == "page.widening_confirmation_required"
    # Given on its own already, but not with what is inside it.
    await give(world.owner, other["id"], guest)
    refused = await world.owner.client.post(url, json={"parent_id": middle["id"]})
    assert refused.json()["code"] == "page.widening_confirmation_required"
    body = {"parent_id": middle["id"], "confirm_widening": True}
    assert (await world.owner.client.post(url, json=body)).is_success
    assert await opens(guest, await grant_of(guest, top["id"]), below["id"]) is not None


# --- Comments ---------------------------------------------------------------


async def test_a_guest_comments_and_reads_only_the_discussions_they_opened(
    world: World, guest: Actor
) -> None:
    brief = await page(world.owner, world.general, "Brief", level_rank=0)
    secret = await page(world.owner, world.general, "zqsecretzq", level_rank=10)
    team = await world.owner.client.post(
        "/comment-threads",
        json={
            "target_type": "page",
            "target_id": brief["id"],
            "body": [{"type": "text", "text": "zqteamzq"}],
        },
    )
    assert team.is_success, team.text
    await give(world.owner, brief["id"], guest)
    grant = await grant_of(guest, brief["id"])
    url = f"/shared-pages/{grant}/pages/{brief['id']}/discussions"
    # Reading only.
    assert (await guest.client.get(url)).status_code == 404
    assert (await guest.client.post(url, json={"text": "Hi"})).status_code == 404

    await give(world.owner, brief["id"], guest, access="comment")
    assert (await guest.client.get(url)).json() == []
    said = await guest.client.post(url, json={"text": "Which price?"})
    assert said.status_code == 201, said.text
    [discussion] = said.json()
    assert [(c["text"], c["mine"]) for c in discussion["comments"]] == [("Which price?", True)]
    # The team finds it with the other comments, and answers.
    threads = await world.editor.client.get(
        "/comment-threads", params={"target_type": "page", "target_id": brief["id"]}
    )
    assert "Which price?" in threads.text
    body = [
        {"type": "text", "text": "See "},
        {"type": "pageMention", "attrs": {"pageId": secret["id"]}},
        {"type": "userMention", "attrs": {"userId": str(world.editor.id)}},
    ]
    replied = await world.owner.client.post(
        f"/comment-threads/{discussion['id']}/comments", json={"body": body}
    )
    assert replied.is_success, replied.text
    shown = await guest.client.get(url)
    reply = shown.json()[0]["comments"][1]
    assert (reply["author"], reply["mine"], reply["text"]) == ("Olivia Owner", False, "See …@…")
    assert "zq" not in shown.text
    # Not in a discussion of the team, not in the comments of the workspace.
    replies = f"{url}/{team.json()['thread']['id']}/replies"
    assert (await guest.client.post(replies, json={"text": "Hi"})).status_code == 404
    again = await guest.client.post(f"{url}/{discussion['id']}/replies", json={"text": "Thanks"})
    assert again.status_code == 201, again.text
    direct = await guest.client.post(
        f"/comment-threads/{discussion['id']}/comments", json={"body": body}
    )
    assert direct.status_code == 403
    async with SessionLocal() as session:
        told = select(Notification.id).where(Notification.user_id == guest.id)
        assert (await session.scalars(told)).all() == []


# --- Databases --------------------------------------------------------------


async def test_a_database_shared_with_a_member_keeps_its_row_rules(
    world: World, helper: Actor, guest: Actor
) -> None:
    owner = world.owner
    cases = await create_database(owner, world.general, "Cases", level_rank=0)
    who = await add_property(owner, cases, "Who", "person")
    note = await add_property(owner, cases, "Note", "text")
    theirs = await create_row(
        owner, cases, "Theirs", values={who["id"]: [str(helper.id)], note["id"]: "Hello"}
    )
    other = await create_row(owner, cases, "zqotherzq", values={who["id"]: [str(owner.id)]})
    above = await create_row(owner, cases, "zqabovezq", level_rank=20)
    inner = await page(owner, world.general, "zqinnerzq", parent_id=theirs["id"], level_rank=0)
    for person_ in (helper, guest):
        await give(owner, cases["id"], person_)
    grants = {p.id: await grant_of(p, cases["id"]) for p in (helper, guest)}
    # Without a rule: every row within the ceiling.
    assert rows_of(await opens(helper, grants[helper.id])) == {"Theirs", "zqotherzq"}

    limited = await owner.client.patch(
        f"/databases/{cases['id']}", json={"restricted_by": [who["id"]]}
    )
    assert limited.is_success, limited.text
    read = await opens(helper, grants[helper.id])
    assert rows_of(read) == {"Theirs"}
    assert "zq" not in json.dumps(read)
    # A member sees who is who; a guest never does.
    assert cells_of(read["page"]["view"])[theirs["id"]][who["id"]][0]["text"] == "Helper"
    assert rows_of(await opens(guest, grants[guest.id])) == set()
    assert await opens(helper, grants[helper.id], theirs["id"]) is not None
    for hidden in (other, above, inner):
        assert await opens(helper, grants[helper.id], hidden["id"]) is None
    assert await opens(guest, grants[guest.id], theirs["id"]) is None

    # The row changes hands: so do its readers.
    await update_row(owner, theirs, {who["id"]: [str(owner.id)]})
    assert rows_of(await opens(helper, grants[helper.id])) == set()
    assert await opens(helper, grants[helper.id], theirs["id"]) is None
    # Choosing the pages inside never opens a closed row either.
    await give(owner, cases["id"], helper, include_inside=True)
    assert rows_of(await opens(helper, grants[helper.id])) == set()
    # The rest of the workspace is where it was for the member.
    assert (await helper.client.get(f"/databases/{cases['id']}")).status_code == 404
    assert (await helper.client.get(f"/pages/{theirs['id']}")).status_code == 404


async def test_a_guest_is_told_no_name_and_no_related_row(world: World, guest: Actor) -> None:
    owner = world.owner
    cases = await create_database(owner, world.general, "Cases", level_rank=0)
    hidden = await create_database(owner, world.general, "zqhiddenzq", level_rank=0)
    target = await create_row(owner, hidden, "zqtargetzq")
    who = await add_property(owner, cases, "Who", "person")
    link = await add_property(owner, cases, "zqhiddenzq", "relation", database_id=hidden["id"])
    count = await add_property(
        owner,
        cases,
        "Count",
        "rollup",
        relation_property_id=link["id"],
        target_property_id="title",
        function="show_original",
    )
    row = await create_row(
        owner, cases, "Row", values={who["id"]: [str(owner.id)], link["id"]: [target["id"]]}
    )
    await give(owner, cases["id"], guest)
    grant = await grant_of(guest, cases["id"])
    read = await opens(guest, grant)
    cells = cells_of(read["page"]["view"])[row["id"]]
    for prop in (who, link, count):
        assert [cell["placeholder"] for cell in cells[prop["id"]]] == [True], prop["name"]
    view = read["page"]["view"]["id"]
    for text in (
        json.dumps(read),
        json.dumps(await opens(guest, grant, row["id"])),
        (await guest.client.get(f"/shared-pages/{grant}/pages/{cases['id']}/views/{view}")).text,
    ):
        for word in ("zq", "Olivia", str(owner.id), target["id"], hidden["id"]):
            assert word not in text, word


async def test_what_the_project_shows_already_is_not_listed_twice(
    world: World, helper: Actor
) -> None:
    cases = await create_database(world.owner, world.general, "Cases", level_rank=0)
    candidates = await world.owner.client.get(f"/pages/{cases['id']}/grant-candidates")
    assert [entry["user_id"] for entry in candidates.json()] == [str(helper.id)]
    await give(world.owner, cases["id"], helper)
    assert len(await mine(helper)) == 1
    candidates = await world.owner.client.get(f"/pages/{cases['id']}/grant-candidates")
    assert candidates.json() == []
    joined = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{helper.id}", json={"all_projects": True}
    )
    assert joined.is_success, joined.text
    assert await mine(helper) == []
    assert (await people_of(world.owner, cases["id"]))[str(helper.id)]["reason"] == "workspace"


# --- Nothing else -----------------------------------------------------------


@dataclass
class Scene:
    # Every id of what exists, by the name of the path parameter it can stand for.
    ids: dict[str, list[str]]
    # The words each reader may find.
    allowed: dict[str, set[str]]
    readers: dict[str, Actor]
    asked: int = 0
    leaks: set[tuple[str, str, str]] = field(default_factory=set)

    def look(self, reader: str, where: str, text: str, *, given: str = "") -> None:
        for word in set(re.findall(r"zq[a-z]+zq", text.lower())):
            if word not in self.allowed[reader] and word not in given:
                self.leaks.add((reader, where, word))


@pytest.fixture
async def scene(api: Api, world: World, guest: Actor, helper: Actor) -> Scene:
    """A page and a database shared, in the middle of everything that was not."""
    owner, general = world.owner, world.general
    renamed = await owner.client.patch(
        f"/projects/{general}", json={"name": "zqprojectzq", "description": "zqaboutzq"}
    )
    assert renamed.is_success, renamed.text
    await allow(world)
    hub = await page(owner, general, "zqhubzq", level_rank=0)
    shared = await page(owner, general, "zqsharedzq", parent_id=hub["id"], level_rank=0)
    inside = await page(owner, general, "zqinsidezq", parent_id=shared["id"], level_rank=0)
    above = await page(owner, general, "zqabovezq", parent_id=shared["id"], level_rank=10)
    private = await page(owner, general, "zqprivatezq", parent_id=shared["id"], level_rank=0)
    await change_privacy(owner, private, "self")
    tasks = await create_database(owner, general, "zqtaskszq", level_rank=0)
    task = await create_row(owner, tasks, "zqtaskzq")
    cases = await create_database(owner, general, "zqcaseszq", parent_id=hub["id"], level_rank=0)
    who = await add_property(owner, cases, "Who", "person")
    link = await add_property(owner, cases, "zqtaskszq", "relation", database_id=tasks["id"])
    limited = await owner.client.patch(
        f"/databases/{cases['id']}", json={"restricted_by": [who["id"]]}
    )
    assert limited.is_success, limited.text
    row = await create_row(
        owner,
        cases,
        "zqrowzq",
        values={who["id"]: [str(helper.id)], link["id"]: [task["id"]]},
    )
    other = await create_row(owner, cases, "zqotherzq", values={who["id"]: [str(owner.id)]})
    row_page = await page(owner, general, "zqrowpagezq", parent_id=row["id"], level_rank=0)
    picture = await upload(owner, general, 0, "zqpicturezq.png")
    closed = await upload(owner, general, 10, "zqclosedzq.png")
    note = await owner.client.post(
        "/memory/items",
        json={
            "project_id": general,
            "title": "zqnotezq",
            "body": "zqnotetextzq dossier",
            "level_rank": 0,
        },
    )
    assert note.is_success, note.text
    items = [note.json()["id"]]
    targets = (hub, inside, above, private, tasks, task, cases, row, other)
    await store(
        shared["id"],
        paragraph(t("zqtextzq dossier "), *(link_to(target["id"]) for target in targets)),
        paragraph(person(owner), *map(cite, items)),
        view_block(tasks["id"]),
        view_block(cases["id"]),
        image(attachment_url(picture)),
        image(attachment_url(closed)),
    )
    await store(hub["id"], paragraph(t("zqhubtextzq dossier "), link_to(shared["id"])))
    await store(row["id"], paragraph(t("zqrowtextzq dossier "), link_to(other["id"])))
    thread = await owner.client.post(
        "/comment-threads",
        json={
            "target_type": "page",
            "target_id": shared["id"],
            "body": [{"type": "text", "text": "zqcommentzq"}],
        },
    )
    assert thread.is_success, thread.text
    token = (await publish(owner, hub["id"], include_subpages=False))["link"]["token"]
    assert token

    # A guest here who is a member elsewhere passes the door that stops the other guest.
    channel = await create_channel(owner, general, "zqchannelzq", is_private=True, level_rank=0)
    both = world.outsider
    invited = await owner.client.post(
        f"/workspaces/{world.acme}/guests",
        json={"emails": [both.email], "conversation_ids": [channel["id"]]},
    )
    accepted = await both.client.post(
        f"/auth/invites/{invited.json()['invites'][0]['token']}/accept", json={}
    )
    assert accepted.is_success, accepted.text

    await give(owner, shared["id"], guest, access="comment", include_inside=True)
    await give(owner, shared["id"], both, access="comment")
    for reader in (guest, both, helper):
        await give(owner, cases["id"], reader, access="comment", include_inside=reader is helper)
    grants = [item["id"] for actor in (guest, both, helper) for item in await mine(actor)]
    assert len(grants) == 5
    view = (await owner.client.get(f"/databases/{cases['id']}")).json()["views"][0]["id"]
    pages = [p["id"] for p in (shared, *targets, row_page)]
    page_words = {"zqsharedzq", "zqtextzq", "zqpicturezq", "zqcaseszq"}
    return Scene(
        ids={
            "page_id": pages,
            "target_id": pages,
            "id": pages,
            "database_id": [cases["id"], tasks["id"]],
            "row_id": [row["id"], other["id"], task["id"]],
            "project_id": [general],
            "workspace_id": [world.acme],
            "user_id": [str(owner.id), str(guest.id)],
            "grant_id": grants,
            "view_id": [view],
            "attachment_id": [picture, closed],
            "file_id": [picture, closed],
            "item_id": items,
            "thread_id": [thread.json()["thread"]["id"]],
        },
        allowed={
            "guest": page_words | {"zqinsidezq"},
            "both": page_words | {"zqchannelzq"},
            "helper": {"zqcaseszq", "zqrowzq", "zqrowtextzq", "zqrowpagezq"},
        },
        readers={"guest": guest, "both": both, "helper": helper},
    )


async def test_no_route_shows_more_than_what_was_shared(scene: Scene) -> None:
    opened: dict[str, set[str]] = {name: set() for name in scene.readers}
    params = {
        "q": "zq",
        "target_type": "page",
        "target_id": scene.ids["page_id"][:3],
        "page_id": scene.ids["page_id"][0],
        "project_id": scene.ids["project_id"][0],
        "workspace_id": scene.ids["workspace_id"][0],
    }
    for route in api_routes():
        if route.method != "GET" or "oidc" in route.path or route.path.startswith("/google"):
            continue
        names = re.findall(r"\{(\w+)", route.path)
        choices: list[dict[str, str]] = [{}]
        for name in names:
            found = scene.ids.get(name)
            if found:
                choices = [{**one, name: value} for one in choices for value in found]
        for values in choices:
            url = route.url(values)
            for name, actor in scene.readers.items():
                response = await actor.client.get(url, params=params)
                assert response.status_code < 500, (url, response.text)
                scene.asked += 1
                scene.look(name, route.path, response.text, given=json.dumps(params))
                if response.is_success and "zq" in response.text.replace('"q": "zq"', ""):
                    opened[name].add(route.path)
    assert not scene.leaks, sorted(scene.leaks)
    # What was shared shows in the routes made for it, and in no other.
    reading = {
        "/shared-pages",
        "/shared-pages/{grant_id}",
        "/shared-pages/{grant_id}/pages/{page_id}",
    }
    view = "/shared-pages/{grant_id}/pages/{page_id}/views/{view_id}"
    for name, paths in opened.items():
        shown = {path for path in paths if path.startswith("/shared-pages")}
        assert reading <= shown <= reading | {view}, name
    for name in ("guest", "helper"):
        assert not {path for path in opened[name] if not path.startswith("/shared-pages")}, name


async def test_no_read_by_post_and_no_tool_shows_more_than_what_was_shared(
    api: Api, world: World, scene: Scene
) -> None:
    pages, databases = scene.ids["page_id"], scene.ids["database_id"]
    asks = [
        *((f"/databases/{d}/query", {}) for d in databases),
        *((f"/databases/{d}/queries", {"queries": [{}]}) for d in databases),
        *(
            (f"/databases/{d}/calculations", {"calculations": {"title": "count"}})
            for d in databases
        ),
        *((f"/databases/{d}/exports", {}) for d in databases),
        *((f"/pages/{p}/public-link/preview", {"include_subpages": True}) for p in pages),
        *((f"/pages/{p}/duplicate", {}) for p in pages),
        *((f"/pages/{p}/move", {"parent_id": None, "dry_run": True}) for p in pages),
        *((f"/pages/{p}/question", {"question": "dossier"}) for p in pages),
        *(
            (
                "/comment-threads",
                {
                    "target_type": "page",
                    "target_id": p,
                    "body": [{"type": "text", "text": "Hi"}],
                },
            )
            for p in pages
        ),
        (f"/projects/{world.general}/exports", {}),
        (f"/workspaces/{world.acme}/exports", {}),
        ("/ask", {"question": "dossier", "workspace_id": world.acme}),
        ("/ask/stream", {"question": "dossier", "workspace_id": world.acme}),
    ]
    for url, body in asks:
        for name, actor in scene.readers.items():
            response = await actor.client.post(url, json=body)
            assert response.status_code < 500, (url, response.text)
            scene.look(name, url, response.text)
            if not url.startswith("/ask"):
                assert not response.is_success, (name, url, response.text)

    tools = [
        ("list_projects", {}),
        ("search", {"query": "dossier"}),
        ("search", {"query": "zqsharedzq"}),
        ("list_pages", {}),
        ("list_my_pages", {}),
        ("recent_changes", {"since": "2026-01-01T00:00:00Z"}),
        ("list_databases", {}),
        ("list_my_tasks", {}),
        ("list_notifications", {}),
        ("list_favourites", {"workspace_id": world.acme}),
        ("list_members", {}),
        ("list_files", {"project_id": world.general}),
        *(("get_page", {"id": p}) for p in pages),
        *(("get_backlinks", {"id": p}) for p in pages),
        *(("list_page_revisions", {"id": p}) for p in pages),
        *(("list_comment_threads", {"target_type": "page", "target_id": p}) for p in pages),
        *(("get_database", {"database_id": d}) for d in databases),
        *(("query_database", {"database_id": d}) for d in databases),
        *(("get_row", {"row_id": r}) for r in scene.ids["row_id"]),
    ]
    for name in ("both", "helper"):
        client, made = await api.token(scene.readers[name], include_conversations=True)
        # A token holds nothing that was shared with its person.
        assert (await client.get("/shared-pages")).status_code == 403
        # Not even what they read in the browser: the words of the grants count as leaks here.
        scene.allowed[name] = {"zqchannelzq"} if name == "both" else set()
        async with connect(made["token"]) as agent:
            for tool, arguments in tools:
                result = await call(agent, tool, **arguments)
                scene.look(name, tool, result.dump(), given=json.dumps(arguments))
    assert not scene.leaks, sorted(scene.leaks)


async def test_no_event_and_no_notification_tells_of_what_was_shared(
    world: World, scene: Scene, streams: Streams, db: AsyncSession
) -> None:
    open_streams = {name: await streams.connect(actor) for name, actor in scene.readers.items()}
    owner = world.owner
    shared = scene.ids["page_id"][0]
    for actor in scene.readers.values():
        # Named in a page they were given: guests are still told nothing.
        await store(shared, paragraph(t("zqnewszq "), person(actor)))
    renamed = await owner.client.patch(f"/pages/{shared}", json={"title": "zqrenamedzq"})
    assert renamed.is_success, renamed.text
    await create_row(owner, {"id": scene.ids["database_id"][0]}, "zqnewrowzq")
    everyone = [actor.id for actor in scene.readers.values()]
    await realtime.publish(db, "test.end", {}, realtime.to_users(everyone))
    await db.commit()
    for name, stream in open_streams.items():
        scene.allowed[name] = {"zqchannelzq"}
        for frame in await stream.until("test.end"):
            scene.look(name, frame["type"], json.dumps(frame))
    assert not scene.leaks, sorted(scene.leaks)
    told = await db.scalars(select(Notification.kind).where(Notification.user_id.in_(everyone)))
    assert not [kind for kind in told if "page" in str(kind) or "comment" in str(kind)]


async def test_the_editing_server_refuses_who_a_page_was_only_shared_with(
    scene: Scene,
    server: Server,  # noqa: F811
) -> None:
    for actor in scene.readers.values():
        for page_id in scene.ids["page_id"][:2]:
            assert await (await Collaborator.join(server, actor, page_id)).closed() == 4403


async def _keep(actor: Actor, database: dict, filter_: dict | None, view_id: str) -> None:
    current = (await actor.client.get(f"/databases/{database['id']}")).json()
    view = next(view for view in current["views"] if view["id"] == view_id)
    shown = [prop["id"] for prop in current["properties"]]
    changed = await actor.client.patch(
        f"/database-views/{view_id}",
        json={
            "filter_revision": view["filter_revision"],
            "schema_version": current["schema_version"],
            "config": {"visible_properties": shown, "filter": filter_},
        },
    )
    assert changed.status_code == 200, changed.text


async def test_a_guest_reads_only_the_rows_a_view_shows(world: World, guest: Actor) -> None:
    owner = world.owner
    cases = await create_database(owner, world.general, "Cases", level_rank=0)
    row = await create_row(owner, cases, "Shown")
    left = await create_row(owner, cases, "zqleftzq")
    inner = await page(owner, world.general, "zqinnerzq", parent_id=left["id"], level_rank=0)
    [table] = (await owner.client.get(f"/databases/{cases['id']}")).json()["views"]
    only = {"property": "title", "operator": "equals", "value": "Shown"}
    await _keep(owner, cases, only, table["id"])
    await give(owner, cases["id"], guest, include_inside=True)
    grant = await grant_of(guest, cases["id"])

    async def served() -> set[str]:
        read = await opens(guest, grant)
        assert "zq" not in json.dumps(read)
        assert await opens(guest, grant, left["id"]) is None
        assert await opens(guest, grant, inner["id"]) is None
        assert await opens(guest, grant, row["id"]) is not None
        return rows_of(read)

    assert await served() == {"Shown"}

    # A calendar alone is served as a table of titles: of the rows it shows, no others.
    dates = await add_property(owner, cases, "When", "date")
    calendar = await owner.client.post(
        f"/databases/{cases['id']}/views",
        json={
            "name": "Calendar",
            "layout": "calendar",
            "config": {"date_property": dates["id"], "filter": only},
        },
    )
    assert calendar.status_code == 201, calendar.text
    removed = await owner.client.delete(f"/database-views/{table['id']}")
    assert removed.is_success, removed.text
    assert await served() == {"Shown"}

    await _keep(owner, cases, None, calendar.json()["id"])
    assert rows_of(await opens(guest, grant)) == {"Shown", "zqleftzq"}
    assert await opens(guest, grant, inner["id"]) is not None
