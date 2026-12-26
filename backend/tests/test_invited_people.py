"""Rows assigned to people who are invited and have not joined yet."""

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.models import User
from syna.databases import handover
from syna.databases.models import DatabaseRow, DatabaseTemplate, DatabaseView
from syna.db import Base, SessionLocal
from syna.workspaces import invites
from syna.workspaces.models import Invite

from .automation_support import create_rule, only_defaults, run_due, runs_of
from .conftest import PASSWORD, Actor, Api, World, wait_until_blocked
from .database_support import (
    add_property,
    create_database,
    create_row,
    get_row,
    run_query,
    titles,
    update_row,
)
from .mcp_support import call, connect, ok
from .messaging import create_channel
from .test_mcp import token as mcp_token
from .test_sso import FakeIdentityProvider, add_provider, idp, sign_in, sso_error  # noqa: F401

EMAIL = "luca.bianchi@partner.example"
KIND = "invited_assignments"


class Invited:
    def __init__(self, id: str, token: str) -> None:
        self.id = id
        self.token = token


async def invite(world: World, email: str = EMAIL, **fields) -> Invited:
    made = await world.owner.client.post(
        f"/workspaces/{world.acme}/invites",
        json={"email": email, "role": "editor", "clearance_rank": 10, **fields},
    )
    assert made.status_code == 201, made.text
    return Invited(made.json()["id"], made.json()["token"])


async def accept(api: Api, invited: Invited, email: str = EMAIL, name: str = "Luca") -> Actor:
    client = api.client()
    done = await client.post(
        f"/auth/invites/{invited.token}/accept", json={"name": name, "password": PASSWORD}
    )
    assert done.status_code == 200, done.text
    return Actor(client, uuid.UUID(done.json()["user"]["id"]), email)


async def tasks(actor: Actor) -> set[str]:
    listed = await actor.client.get("/me/tasks")
    assert listed.status_code == 200, listed.text
    return {task["title"] for task in listed.json()}


async def notices(actor: Actor) -> list[dict]:
    listed = await actor.client.get("/notifications")
    assert listed.status_code == 200, listed.text
    return [item for item in listed.json()["items"] if item["kind"] == KIND]


async def withdraw(actor: Actor, world: World, invited: Invited, **choice) -> Response:
    return await actor.client.delete(
        f"/workspaces/{world.acme}/invites/{invited.id}", params=choice
    )


async def expire(invited: Invited) -> None:
    async with SessionLocal() as session:
        await session.execute(
            update(Invite)
            .where(Invite.id == uuid.UUID(invited.id))
            .values(expires_at=datetime.now(UTC) - timedelta(days=1))
        )
        await session.commit()


async def table(world: World, title: str = "Work", **fields) -> tuple[dict, str]:
    database = await create_database(world.owner, world.general, title, level_rank=0, **fields)
    return database, (await add_property(world.owner, database, "Owner", "person"))["id"]


async def places_naming(session: AsyncSession, value: str) -> set[str]:
    """Every column of every table that holds the text ``value`` somewhere."""
    found = set()
    for item in Base.metadata.sorted_tables:
        for column in item.columns:
            if await session.scalar(
                text(
                    f'SELECT EXISTS (SELECT 1 FROM "{item.name}" '
                    f"WHERE \"{column.name}\"::text LIKE '%' || :value || '%')"
                ),
                {"value": value},
            ):
                found.add(f"{item.name}.{column.name}")
    return found


# --- Joining ----------------------------------------------------------------------------


@pytest.mark.parametrize("existing", [False, True], ids=["new account", "existing account"])
async def test_what_waits_for_someone_becomes_theirs_when_they_join(
    api: Api, world: World, existing: bool
) -> None:
    email = world.outsider.email if existing else EMAIL
    invited = await invite(world, email)
    work, owner = await table(world)
    calls, caller = await table(world, "Calls")
    await create_row(world.editor, work, "Write the brief", values={owner: [invited.id]})
    await create_row(
        world.editor, work, "Together", values={owner: [str(world.editor.id), invited.id]}
    )
    await create_row(world.editor, calls, "Call Anna", values={caller: [invited.id]})
    if existing:
        # Nothing before they accept: no task, notification or row.
        assert await tasks(world.outsider) == set()
        assert await notices(world.outsider) == []
        assert (await world.outsider.client.get(f"/databases/{work['id']}")).status_code == 404
        done = await world.outsider.client.post(f"/auth/invites/{invited.token}/accept", json={})
        assert done.status_code == 200, done.text
        joined = world.outsider
    else:
        joined = await accept(api, invited)
    assert await tasks(joined) == {"Write the brief", "Together", "Call Anna"}
    rows = {row["title"]: row for row in (await run_query(world.editor, work))["rows"]}
    assert rows["Together"]["values"][owner] == [str(world.editor.id), str(joined.id)]
    [notice] = await notices(joined)
    assert notice["count"] == 3
    assert notice["path"].endswith("/tasks")
    assert notice["actor_id"] is None
    # Once: not again for a row given to them later.
    await create_row(world.editor, work, "Later", values={owner: [str(joined.id)]})
    assert len(await notices(joined)) == 1


async def test_single_sign_on_hands_over_too(
    api: Api,
    idp: FakeIdentityProvider,  # noqa: F811
    world: World,
) -> None:
    provider = await add_provider(world.owner)
    invited = await invite(world)
    work, owner = await table(world)
    await create_row(world.editor, work, "Write the brief", values={owner: [invited.id]})
    client = api.client()
    done = await sign_in(client, provider["id"], idp, email=EMAIL)
    assert sso_error(done) is None
    me = (await client.get("/auth/me")).json()["user"]
    joined = Actor(client, uuid.UUID(me["id"]), EMAIL)
    assert await tasks(joined) == {"Write the brief"}
    assert [item["count"] for item in await notices(joined)] == [1]


async def test_single_sign_on_accepts_only_the_invitations_it_holds(
    api: Api,
    idp: FakeIdentityProvider,  # noqa: F811
    world: World,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = await add_provider(world.owner)
    await invite(world)
    hold = handover.hold_writers

    async def another_meanwhile(session: AsyncSession, *workspaces: uuid.UUID) -> None:
        await hold(session, *workspaces)
        monkeypatch.setattr(handover, "hold_writers", hold)
        made = await world.owner.client.post(
            f"/workspaces/{world.other}/invites",
            json={"email": EMAIL, "role": "editor", "clearance_rank": 0},
        )
        assert made.status_code == 201, made.text

    monkeypatch.setattr(handover, "hold_writers", another_meanwhile)
    client = api.client()
    assert sso_error(await sign_in(client, provider["id"], idp, email=EMAIL)) is None
    mine = {space["id"] for space in (await client.get("/auth/me")).json()["workspaces"]}
    assert world.acme in mine
    assert world.other not in mine


async def test_only_what_they_can_open_is_theirs_and_counted(api: Api, world: World) -> None:
    invited = await invite(world, role="viewer", clearance_rank=0)
    work, owner = await table(world)
    hidden = await create_database(world.owner, world.secret, "Hidden")
    keeper = (await add_property(world.owner, hidden, "Owner", "person"))["id"]
    await create_row(world.owner, work, "Open", values={owner: [invited.id]})
    await create_row(world.owner, work, "Too high", level_rank=20, values={owner: [invited.id]})
    await create_row(world.owner, hidden, "Secret row", values={keeper: [invited.id]})
    joined = await accept(api, invited)
    assert await tasks(joined) == {"Open"}
    assert [item["count"] for item in await notices(joined)] == [1]
    listed = await joined.client.get("/notifications")
    assert "Secret row" not in listed.text
    assert "Too high" not in listed.text


async def test_nothing_to_count_sends_nothing(api: Api, world: World) -> None:
    first, second = await invite(world), await invite(world, "second@partner.example")
    hidden = await create_database(world.owner, world.secret, "Hidden")
    keeper = (await add_property(world.owner, hidden, "Owner", "person"))["id"]
    await create_row(world.owner, hidden, "Secret row", values={keeper: [first.id]})
    assert await notices(await accept(api, first)) == []
    assert await notices(await accept(api, second, "second@partner.example")) == []


async def test_rows_limited_to_their_people_open_only_after_joining(api: Api, world: World) -> None:
    invited = await invite(world, world.outsider.email)
    work, owner = await table(world)
    limited = await world.owner.client.patch(
        f"/databases/{work['id']}", json={"restricted_by": [owner]}
    )
    assert limited.status_code == 200, limited.text
    row = await create_row(world.owner, work, "Theirs", values={owner: [invited.id]})
    await create_row(world.owner, work, "Of nobody")
    url = f"/database-rows/{row['id']}"
    assert (await world.outsider.client.get(url)).status_code == 404
    assert (await world.editor.client.get(url)).status_code == 404
    done = await world.outsider.client.post(f"/auth/invites/{invited.token}/accept", json={})
    assert done.status_code == 200, done.text
    assert await titles(world.outsider, work) == ["Theirs"]
    assert [item["count"] for item in await notices(world.outsider)] == [1]


async def test_every_place_that_names_them_follows(
    api: Api, world: World, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    invited = await invite(world)
    work, owner = await table(world)
    base = f"/databases/{work['id']}"
    leaf = {"property": owner, "operator": "contains", "value": invited.id}
    label = await add_property(
        world.owner, work, "Label", "select", options=[{"name": "Luca"}, {"name": "Olivia"}]
    )
    luca = label["config"]["options"][0]["id"]
    row = await create_row(
        world.owner, work, "Kept", values={owner: [invited.id], label["id"]: luca}
    )
    trashed = await create_row(world.owner, work, "Trashed", values={owner: [invited.id]})
    assert (await world.owner.client.delete(f"/pages/{trashed['id']}")).is_success
    gone, keeper = await table(world, "Trashed database")
    lost = await create_row(world.owner, gone, "In the trash", values={keeper: [invited.id]})
    assert (await world.owner.client.delete(f"/pages/{gone['id']}")).is_success
    dropped = (await add_property(world.owner, work, "Dropped", "person"))["id"]
    await update_row(world.owner, row, {dropped: [invited.id, str(world.owner.id)]})
    assert (await world.owner.client.delete(f"{base}/properties/{dropped}")).is_success
    template = await world.owner.client.post(
        f"{base}/templates", json={"name": "Brief", "values": {owner: [invited.id]}}
    )
    assert template.status_code == 201, template.text
    config = {
        "filter": {"and": [leaf]},
        "group_by": owner,
        "group_order": [invited.id, str(world.owner.id)],
        "hidden_groups": [invited.id],
    }
    views = []
    for name in ("Board", "Removed"):
        view = await world.owner.client.post(
            f"{base}/views", json={"name": name, "layout": "board", "config": config}
        )
        assert view.status_code == 201, view.text
        views.append(view.json()["id"])
    assert (await world.owner.client.delete(f"/database-views/{views[1]}")).is_success
    parents, _ = await table(world, "Projects")
    relation = await add_property(world.owner, parents, "Work", "relation", database_id=work["id"])
    await add_property(
        world.owner,
        parents,
        "Of Luca",
        "rollup",
        relation_property_id=relation["id"],
        target_property_id="title",
        function="count",
        filter={"and": [leaf]},
    )
    converted = await world.owner.client.post(
        f"{base}/properties/{label['id']}/convert",
        json={"type": "person", "mapping": {"Luca": [invited.id]}},
    )
    assert converted.status_code == 200, converted.text
    await create_rule(
        world.owner,
        world.acme,
        project_id=world.general,
        name="Give it to Luca",
        trigger={"type": "property_changed", "property": owner, "to": [invited.id]},
        action={
            "type": "database_action",
            "database_id": work["id"],
            "operation": "steps",
            "filter": {"and": [leaf]},
            "steps": [
                {
                    "type": "set_properties",
                    "values": [{"property": owner, "source": "value", "value": [invited.id]}],
                }
            ],
        },
    )
    before = await places_naming(db, invited.id)
    assert {
        "database_rows.values",
        "database_templates.values",
        "database_views.config",
        "databases.properties",
        "databases.conversion_undo",
        "automation_rules.action",
        "automation_rules.trigger",
    } <= before
    await db.rollback()

    joined = await accept(api, invited)
    after = await places_naming(db, invited.id)
    # What is left is the invitation itself and the record of what happened.
    assert after <= {
        "invites.id",
        "audit_events.target_id",
        "notifications.source_id",
        "notifications.target_id",
        "realtime_events.data",
        "realtime_events.recipients",
        "realtime_events.payload",
    }, after
    me = str(joined.id)
    values = {
        str(id_): kept for id_, kept in await db.execute(select(DatabaseRow.id, DatabaseRow.values))
    }
    assert values[row["id"]][owner] == [me]
    assert values[row["id"]][dropped] == [me, str(world.owner.id)]
    assert values[trashed["id"]][owner] == values[lost["id"]][keeper] == [me]
    assert (await db.scalar(select(DatabaseTemplate.values))) == {owner: [me]}
    for view_id in views:
        view = await db.get_one(DatabaseView, uuid.UUID(view_id))
        assert view.config["filter"] == {"and": [{**leaf, "value": me}]}
        assert view.config["group_order"] == [me, str(world.owner.id)]
        assert view.config["hidden_groups"] == [me]
    assert await titles(world.owner, work, view_id=views[0]) == ["Kept"]


async def test_no_one_is_named_twice(api: Api, world: World) -> None:
    invited = await invite(world, world.outsider.email)
    again = await invite(world, "other@partner.example")
    work, owner = await table(world)
    row = await create_row(world.owner, work, "Both", values={owner: [invited.id, again.id]})
    # The row already names the account: they were a member before.
    async with SessionLocal() as session:
        await session.execute(
            update(DatabaseRow)
            .where(DatabaseRow.id == uuid.UUID(row["id"]))
            .values(values={owner: [again.id, str(world.outsider.id), invited.id]})
        )
        await session.commit()
    done = await world.outsider.client.post(f"/auth/invites/{invited.token}/accept", json={})
    assert done.status_code == 200, done.text
    assert (await get_row(world.owner, row))["values"][owner] == [
        again.id,
        str(world.outsider.id),
    ]


async def test_a_client_that_still_says_the_invitation_names_the_account(
    api: Api, world: World
) -> None:
    invited = await invite(world)
    work, owner = await table(world)
    row = await create_row(world.owner, work, "Old", values={owner: [invited.id]})
    joined = await accept(api, invited)
    leaf = {"property": owner, "operator": "contains", "value": invited.id}
    assert await titles(world.editor, work, filter={"and": [leaf]}) == ["Old"]
    await create_row(world.editor, work, "New", values={owner: [invited.id]})
    assert await tasks(joined) == {"Old", "New"}
    said = await world.editor.client.get(
        f"/workspaces/{world.acme}/invited-people", params={"ids": [invited.id]}
    )
    assert said.json() == [
        {"id": invited.id, "state": "joined", "email": None, "user_id": str(joined.id)}
    ]
    assert (await get_row(world.editor, row))["values"][owner] == [str(joined.id)]


# --- Before joining: rules, notifications, live ----------------------------------------


async def test_rules_tell_nobody_and_joining_starts_none(
    api: Api, world: World, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    invited = await invite(world)
    work, owner = await table(world)
    stage = (await add_property(world.owner, work, "Stage", "text"))["id"]
    telling = await create_rule(
        world.owner,
        world.acme,
        project_id=world.general,
        name="Tell the owner",
        trigger={"type": "property_changed", "property": stage},
        action={
            "type": "database_action",
            "database_id": work["id"],
            "operation": "steps",
            "steps": [{"type": "notify", "recipient_property": owner}],
        },
    )
    watching = await create_rule(
        world.owner,
        world.acme,
        project_id=world.general,
        name="Watch the owner",
        trigger={"type": "property_changed", "property": owner},
        action={
            "type": "database_action",
            "database_id": work["id"],
            "operation": "steps",
            "steps": [
                {
                    "type": "set_properties",
                    "values": [{"property": stage, "source": "value", "value": "moved"}],
                }
            ],
        },
    )
    row = await create_row(world.owner, work, "Brief", values={owner: [invited.id]})
    await run_due()
    await update_row(world.owner, row, {stage: "ready"})
    await run_due()
    [run] = await runs_of(telling["id"])
    assert (run.status, run.error) == ("succeeded", None)
    assert await db.scalar(text("SELECT count(*) FROM notifications")) == 0
    ran = len(await runs_of(watching["id"]))
    version = (await get_row(world.owner, row))["version"]
    joined = await accept(api, invited)
    await run_due()
    assert len(await runs_of(watching["id"])) == ran
    now = await get_row(world.owner, row)
    assert now["values"] == {owner: [str(joined.id)], stage: "ready"} | {
        key: value for key, value in now["values"].items() if key not in (owner, stage)
    }
    assert now["version"] == version + 1


# --- The invitation: again, expired, withdrawn -------------------------------------------


async def test_the_assignment_outlives_the_link(api: Api, world: World) -> None:
    invited = await invite(world)
    work, owner = await table(world)
    await create_row(world.owner, work, "Brief", values={owner: [invited.id]})
    url = f"/workspaces/{world.acme}"

    async def state() -> list[str]:
        listed = await world.owner.client.get(f"{url}/invited-people", params={"ids": [invited.id]})
        return [person["state"] for person in listed.json()]

    async def to_choose() -> list[str]:
        listed = (await world.owner.client.get(f"{url}/invited-people")).json()
        return [person["email"] for person in listed]

    assert await state() == ["pending"]
    assert await to_choose() == [EMAIL]
    await expire(invited)
    assert await state() == ["expired"]
    assert await to_choose() == []
    [listed] = (await world.owner.client.get(f"{url}/invites")).json()
    assert listed["id"] == invited.id
    made = await world.owner.client.post(f"{url}/invites/{invited.id}/regenerate")
    assert made.status_code == 200, made.text
    assert made.json()["id"] == invited.id
    assert await state() == ["pending"]
    # Expired again, and invited anew instead of renewing: the same invitation.
    await expire(invited)
    again = await invite(world, role="viewer", clearance_rank=0)
    assert again.id == invited.id
    joined = await accept(api, again)
    assert await tasks(joined) == {"Brief"}
    assert (await world.owner.client.get(f"{url}/invites")).json() == []


async def test_withdrawing_asks_what_becomes_of_the_rows(
    api: Api, world: World, db: AsyncSession
) -> None:
    invited = await invite(world)
    work, owner = await table(world)
    row = await create_row(world.owner, work, "Brief", values={owner: [invited.id]})
    both = await create_row(
        world.owner, work, "Both", values={owner: [invited.id, str(world.editor.id)]}
    )
    counted = await world.owner.client.get(
        f"/workspaces/{world.acme}/invites/{invited.id}/assignments"
    )
    assert counted.json() == {"count": 2}
    refused = await withdraw(world.owner, world, invited)
    assert refused.status_code == 409
    assert refused.json()["code"] == "invite.has_assignments"
    assert refused.json()["params"] == {"count": 2}
    assert (await get_row(world.owner, row))["values"][owner] == [invited.id]
    for wrong in (
        {"reassign_to": str(world.outsider.id)},
        {"reassign_to": str(world.editor.id), "assignments": "clear"},
    ):
        assert (await withdraw(world.owner, world, invited, **wrong)).status_code == 422
    passed = await withdraw(world.owner, world, invited, reassign_to=str(world.editor.id))
    assert passed.status_code == 204, passed.text
    for item in (row, both):
        assert (await get_row(world.owner, item))["values"][owner] == [str(world.editor.id)]
    assert await notices(world.editor) == []

    # Invited again after that, they start from nothing.
    again = await invite(world)
    assert again.id != invited.id
    await update_row(world.owner, row, {owner: [again.id]})
    assert (await withdraw(world.owner, world, again, assignments="clear")).status_code == 204
    assert (await get_row(world.owner, row))["values"].get(owner) in (None, [])
    assert again.id not in str(list(await db.scalars(select(DatabaseRow.values))))
    third = await invite(world)
    assert await tasks(await accept(api, third)) == set()


async def test_rows_are_passed_only_to_who_has_access_now(world: World) -> None:
    invited = await invite(world)
    work, owner = await table(world)
    row = await create_row(world.owner, work, "Brief", values={owner: [invited.id]})
    url = f"/workspaces/{world.acme}/members/{world.editor.id}"
    suspended = await world.owner.client.patch(url, json={"status": "suspended"})
    assert suspended.is_success, suspended.text
    refused = await withdraw(world.owner, world, invited, reassign_to=str(world.editor.id))
    assert (refused.status_code, refused.json()["code"]) == (422, "invite.reassign_to_member")
    assert (await get_row(world.owner, row))["values"][owner] == [invited.id]


async def test_withdrawing_never_tells_of_rows_the_admin_cannot_open(world: World) -> None:
    invited = await invite(world)
    work, owner = await table(world)
    high = await create_row(
        world.owner, work, "Board only", level_rank=30, values={owner: [invited.id]}
    )
    url = f"/workspaces/{world.acme}/invites/{invited.id}"
    assert (await world.admin.client.get(f"{url}/assignments")).json() == {"count": 0}
    assert (await world.editor.client.get(f"{url}/assignments")).status_code == 403
    seen = await create_row(world.owner, work, "Seen", values={owner: [invited.id]})
    refused = await world.admin.client.delete(url)
    assert refused.json()["params"] == {"count": 1}
    assert "Board only" not in refused.text
    done = await world.admin.client.delete(url, params={"reassign_to": str(world.admin.id)})
    assert done.status_code == 204, done.text
    # The choice is for all of them, also those not told of.
    for row in (high, seen):
        assert (await get_row(world.owner, row))["values"][owner] == [str(world.admin.id)]


async def test_passing_rows_limited_to_their_people_opens_them_to_the_member(
    world: World,
) -> None:
    invited = await invite(world)
    work, owner = await table(world)
    limited = await world.owner.client.patch(
        f"/databases/{work['id']}", json={"restricted_by": [owner]}
    )
    assert limited.status_code == 200, limited.text
    await create_row(world.owner, work, "Theirs", values={owner: [invited.id]})
    assert await titles(world.editor, work) == []
    done = await withdraw(world.owner, world, invited, reassign_to=str(world.editor.id))
    assert done.status_code == 204, done.text
    assert await titles(world.editor, work) == ["Theirs"]


@pytest.mark.parametrize("passed", [True, False], ids=["passed on", "left unassigned"])
async def test_withdrawing_gives_nobody_the_work_to_come(
    world: World, db: AsyncSession, passed: bool
) -> None:
    await only_defaults(world.acme)
    invited = await invite(world)
    work, owner = await table(world)
    stage = (await add_property(world.owner, work, "Stage", "text"))["id"]

    async def giving(name: str, *people: str, **trigger) -> dict:
        return await create_rule(
            world.owner,
            world.acme,
            project_id=world.general,
            name=name,
            trigger={"type": "property_changed", "property": stage, **trigger},
            action={
                "type": "database_action",
                "database_id": work["id"],
                "operation": "steps",
                "steps": [
                    {
                        "type": "set_properties",
                        "values": [{"property": owner, "source": "value", "value": list(people)}],
                    }
                ],
            },
        )

    alone = await giving("Only to Luca", invited.id)
    shared = await giving("To both", invited.id, str(world.owner.id))
    waiting = await create_rule(
        world.owner,
        world.acme,
        project_id=world.general,
        name="Once it is his",
        trigger={"type": "property_changed", "property": owner, "to": [invited.id]},
        action={
            "type": "database_action",
            "database_id": work["id"],
            "operation": "steps",
            "steps": [
                {
                    "type": "set_properties",
                    "values": [{"property": stage, "source": "value", "value": "his"}],
                }
            ],
        },
    )
    template = await world.owner.client.post(
        f"/databases/{work['id']}/templates",
        json={"name": "Brief", "values": {owner: [invited.id]}},
    )
    assert template.status_code == 201, template.text
    row = await create_row(world.owner, work, "Brief", values={owner: [invited.id]})
    alice = str(world.editor.id)
    done = await withdraw(
        world.owner,
        world,
        invited,
        **({"reassign_to": alice} if passed else {"assignments": "clear"}),
    )
    assert done.status_code == 204, done.text
    held = (await get_row(world.owner, row))["values"].get(owner) or []
    assert held == ([alice] if passed else [])
    assert (await db.scalar(select(DatabaseTemplate.values))) == {}

    async def rule(made: dict) -> dict:
        return (await world.owner.client.get(f"/automation-rules/{made['id']}")).json()

    for made in (alone, shared, waiting):
        assert alice not in json.dumps(await rule(made))
    assert (await rule(shared))["state"] == "active"
    [step] = (await rule(shared))["action"]["steps"]
    assert step["values"][0]["value"] == [str(world.owner.id)]
    for made in (alone, waiting):
        found = await rule(made)
        assert (found["state"], found["pause_code"]) == ("paused", "invite_withdrawn")
    told = (await world.owner.client.get("/notifications")).json()["items"]
    assert sorted(item["place"] for item in told if item["kind"] == "automation_paused") == [
        "Once it is his",
        "Only to Luca",
    ]


@pytest.mark.parametrize("passed", [True, False], ids=["passed on", "left unassigned"])
async def test_a_rule_change_can_be_undone_after_the_withdrawal(world: World, passed: bool) -> None:
    invited, _, owner, row = await _freed_by_a_rule(world)
    choice = {"reassign_to": str(world.editor.id)} if passed else {"assignments": "clear"}
    assert (await withdraw(world.owner, world, invited, **choice)).status_code == 204
    await _undo_the_rule(world, row)
    held = (await get_row(world.owner, row))["values"].get(owner) or []
    assert held == ([str(world.editor.id)] if passed else [])


async def test_an_edit_on_the_row_as_it_was_does_not_undo_the_handover(
    api: Api, world: World
) -> None:
    invited = await invite(world)
    work, owner = await table(world)
    row = await create_row(world.owner, work, "Brief", values={owner: [invited.id]})
    before = await get_row(world.editor, row)
    joined = await accept(api, invited)
    stale = await world.editor.client.patch(
        f"/database-rows/{row['id']}",
        json={"base_version": before["version"], "values": {owner: []}},
    )
    assert stale.status_code == 409, stale.text
    assert (await get_row(world.owner, row))["values"][owner] == [str(joined.id)]


async def test_an_undone_conversion_brings_back_filters_met_by_a_handover(
    api: Api, world: World
) -> None:
    invited = await invite(world)
    work, owner = await table(world)
    base = f"/databases/{work['id']}"
    label = await add_property(world.owner, work, "Label", "select", options=[{"name": "Luca"}])
    luca = label["config"]["options"][0]["id"]
    await create_row(world.owner, work, "Brief", values={owner: [invited.id], label["id"]: luca})
    both = {
        "and": [
            {"property": label["id"], "operator": "equals", "value": luca},
            {"property": owner, "operator": "contains", "value": invited.id},
        ]
    }
    view = await world.owner.client.post(
        f"{base}/views", json={"name": "His", "layout": "table", "config": {"filter": both}}
    )
    assert view.status_code == 201, view.text
    parents, _ = await table(world, "Projects")
    relation = await add_property(world.owner, parents, "Work", "relation", database_id=work["id"])
    rollup = await add_property(
        world.owner,
        parents,
        "Of Luca",
        "rollup",
        relation_property_id=relation["id"],
        target_property_id="title",
        function="count",
        filter=both,
    )
    change = {"type": "person", "mapping": {"Luca": [invited.id]}}
    url = f"{base}/properties/{label['id']}/convert"
    preview = await world.owner.client.post(url, json={**change, "dry_run": True})
    assert preview.status_code == 200, preview.text
    converted = await world.owner.client.post(
        url,
        json={
            **change,
            "preview_token": preview.json()["preview_token"],
            "confirm_loss": True,
        },
    )
    assert converted.status_code == 200, converted.text
    joined = await accept(api, invited)
    undone = await world.owner.client.post(
        f"{base}/properties/{label['id']}/undo-conversion",
        json={"undo_id": converted.json()["undo_id"]},
    )
    assert undone.status_code == 200, undone.text
    now = json.loads(json.dumps(both).replace(invited.id, str(joined.id)))

    def read(tree: dict) -> dict:
        # What an operand is about is noted by any conversion, undone or not.
        return {
            "and": [{k: v for k, v in leaf.items() if k != "reference"} for leaf in tree["and"]]
        }

    views = (await world.owner.client.get(f"{base}/views")).json()
    his = next(item for item in views if item["name"] == "His")
    assert read(his["config"]["filter"]) == now
    shown = (await world.owner.client.get(f"/databases/{parents['id']}")).json()
    kept = next(prop for prop in shown["properties"] if prop["id"] == rollup["id"])
    assert read(kept["config"]["filter"]) == now


# --- At the same moment ------------------------------------------------------------------


async def test_two_people_joining_at_once_lose_nothing(api: Api, world: World) -> None:
    people = [await invite(world, f"p{index}@partner.example") for index in range(2)]
    work, owner = await table(world)
    for index in range(20):
        await create_row(
            world.owner, work, f"Row {index}", values={owner: [person.id for person in people]}
        )
    joined = await asyncio.gather(
        *(
            accept(api, person, f"p{index}@partner.example", f"Person {index}")
            for index, person in enumerate(people)
        )
    )
    both = {str(person.id) for person in joined}
    for row in (await run_query(world.owner, work, limit=50))["rows"]:
        assert set(row["values"][owner]) == both
    for person in joined:
        assert len(await tasks(person)) == 20
        assert [item["count"] for item in await notices(person)] == [20]


async def test_rows_written_while_someone_joins_lose_nothing(api: Api, world: World) -> None:
    invited = await invite(world)
    work, owner = await table(world)
    note = (await add_property(world.owner, work, "Note", "text"))["id"]
    rows = [
        await create_row(world.owner, work, f"Row {index}", values={owner: [invited.id]})
        for index in range(8)
    ]

    async def write(row: dict, index: int) -> None:
        values = {note: f"note {index}"}
        done = await world.editor.client.patch(
            f"/database-rows/{row['id']}", json={"base_version": row["version"], "values": values}
        )
        if done.status_code == 409:  # The handover came first: read again, as the app does.
            await update_row(world.editor, await get_row(world.editor, row), values)
        else:
            assert done.status_code == 200, done.text
        await create_row(world.owner, work, f"New {index}", values={owner: [invited.id]})
        await create_database(world.owner, world.general, f"Other {index}")

    joined, *_ = await asyncio.gather(
        accept(api, invited), *(write(row, index) for index, row in enumerate(rows))
    )
    found = (await run_query(world.owner, work, limit=50))["rows"]
    assert len(found) == 16
    assert all(row["values"][owner] == [str(joined.id)] for row in found)
    assert {row["values"].get(note) for row in found if row["title"].startswith("Row")} == {
        f"note {index}" for index in range(8)
    }


async def test_a_write_waits_for_the_acceptance_it_meets(world: World, db: AsyncSession) -> None:
    invited = await invite(world, world.outsider.email)
    work, owner = await table(world)
    row = await create_row(world.owner, work, "Brief")
    pending = await invites.get_pending_invite(db, invited.token, lock=True)
    await invites.accept_invite(db, pending, await db.get_one(User, world.outsider.id))
    writing = asyncio.create_task(update_row(world.editor, row, {owner: [invited.id]}))
    await wait_until_blocked(writing)
    assert not writing.done()
    await db.commit()
    assert (await writing)["values"][owner] == [str(world.outsider.id)]


async def test_withdrawn_while_accepted_or_accepted_while_withdrawn(
    world: World, db: AsyncSession
) -> None:
    invited = await invite(world, world.outsider.email)
    work, owner = await table(world)
    row = await create_row(world.owner, work, "Brief", values={owner: [invited.id]})
    # Withdrawn first: the acceptance that waited finds nothing to accept.
    await handover.withdraw(
        db,
        world.owner.principal,
        uuid.UUID(world.acme),
        uuid.UUID(invited.id),
        clear=False,
        reassign_to=world.editor.id,
    )
    accepting = asyncio.create_task(
        world.outsider.client.post(f"/auth/invites/{invited.token}/accept", json={})
    )
    await wait_until_blocked(accepting)
    assert not accepting.done()
    await db.rollback()
    # That withdrawal failed: the invitation is whole and so is what waits for it.
    assert (await accepting).status_code == 200
    assert (await get_row(world.owner, row))["values"][owner] == [str(world.outsider.id)]
    # Accepted first: withdrawing reports it is no longer there, and takes nothing back.
    late = await withdraw(world.owner, world, invited, assignments="clear")
    assert late.status_code == 404
    assert (await get_row(world.owner, row))["values"][owner] == [str(world.outsider.id)]


async def test_an_acceptance_and_a_withdrawal_racing_leave_one_outcome(
    api: Api, world: World
) -> None:
    for index in range(4):
        email = f"race{index}@partner.example"
        invited = await invite(world, email)
        work, owner = await table(world, f"Race {index}")
        row = await create_row(world.owner, work, "Brief", values={owner: [invited.id]})
        client = api.client()
        accepted, withdrawn = await asyncio.gather(
            client.post(
                f"/auth/invites/{invited.token}/accept",
                json={"name": "Racer", "password": PASSWORD},
            ),
            withdraw(world.owner, world, invited, reassign_to=str(world.editor.id)),
        )
        assert {accepted.status_code, withdrawn.status_code} in ({200, 404}, {404, 204})
        expected = accepted.json()["user"]["id"] if accepted.is_success else str(world.editor.id)
        assert (await get_row(world.owner, row))["values"][owner] == [expected]


# --- Labels to people --------------------------------------------------------------------


@pytest.mark.parametrize("join_first", [False, True])
async def test_labels_become_members_and_invited_people_and_back(
    api: Api, world: World, join_first: bool
) -> None:
    invited = await invite(world)
    work, _ = await table(world)
    label = await add_property(
        world.owner, work, "Who", "multi_select", options=[{"name": "Luca"}, {"name": "Eda"}]
    )
    luca, eda = (option["id"] for option in label["config"]["options"])
    row = await create_row(world.owner, work, "Pair", values={label["id"]: [luca, eda]})
    base = f"/databases/{work['id']}/properties/{label['id']}"
    converted = await world.owner.client.post(
        f"{base}/convert",
        json={
            "type": "person",
            "mapping": {"Luca": [invited.id], "Eda": [str(world.editor.id)]},
        },
    )
    assert converted.status_code == 200, converted.text
    assert (await get_row(world.owner, row))["values"][label["id"]] == [
        invited.id,
        str(world.editor.id),
    ]
    if join_first:
        joined = await accept(api, invited)
        assert (await get_row(world.owner, row))["values"][label["id"]] == [
            str(joined.id),
            str(world.editor.id),
        ]
    undone = await world.owner.client.post(
        f"{base}/undo-conversion", json={"undo_id": converted.json()["undo_id"]}
    )
    assert undone.status_code == 200, undone.text
    assert (await get_row(world.owner, row))["values"][label["id"]] == [luca, eda]


async def test_agents_give_rows_to_invited_people(api: Api, world: World) -> None:
    invited = await invite(world)
    work, _ = await table(world)
    await add_property(world.owner, work, "Who", "select", options=[{"name": "Luca"}])
    async with connect(await mcp_token(api, world.owner)) as client:
        listed = await ok(client, "list_members", workspace_id=world.acme)
        assert {"id": invited.id, "name": EMAIL, "status": "invited"} in listed.data["members"]
        by_project = await ok(client, "list_members", project_id=world.general)
        assert EMAIL not in by_project.text
        made = await ok(
            client,
            "create_rows",
            database_id=work["id"],
            rows=[
                {"title": "Brief", "values": {"Owner": [invited.id], "Who": "Luca"}},
                {"title": "Other"},
            ],
        )
        ids = [row["id"] for row in made.data["rows"]]
        await ok(
            client,
            "update_rows",
            database_id=work["id"],
            rows=[{"row_id": ids[1], "values": {"Owner": [invited.id]}}],
        )
        changed = await ok(
            client,
            "update_property",
            database_id=work["id"],
            property="Who",
            type="person",
            mapping={"Luca": [invited.id]},
        )
        assert not changed.is_error
        read = await ok(client, "query_database", database_id=work["id"])
        assert "Invited person" in read.text
        assert EMAIL not in read.text
    joined = await accept(api, invited)
    assert await tasks(joined) == {"Brief", "Other"}


# --- The address stays with who sees the invitations -------------------------------------


async def test_the_address_is_told_only_to_who_sees_the_invitations(
    api: Api, world: World, db: AsyncSession
) -> None:
    invited = await invite(world)
    work, owner = await table(world)
    base = f"/databases/{work['id']}"
    formula = await add_property(
        world.owner, work, "Who", "formula", expression='join(prop("Owner"), "; ")'
    )
    await create_row(world.owner, work, "Brief", values={owner: [invited.id]})
    await create_row(world.owner, work, "Mine", values={owner: [str(world.owner.id)]})
    view = await world.owner.client.post(
        f"{base}/views",
        json={"name": "Board", "layout": "board", "config": {"group_by": owner}},
    )
    assert view.status_code == 201, view.text
    ids = {"ids": [invited.id]}
    people = f"/workspaces/{world.acme}/invited-people"
    from .search_support import run_jobs

    await run_due()
    await run_jobs()

    async def answers(client: AsyncClient) -> list[Response]:
        sort = [{"property": owner, "direction": "ascending"}]
        return [
            await client.get(base),
            await client.post(f"{base}/query", json={"sorts": sort}),
            await client.post(f"{base}/query", json={"view_id": view.json()["id"]}),
            await client.get(f"{base}/export"),
            await client.get(people),
            await client.get(people, params=ids),
            await client.get(f"/workspaces/{world.acme}/members"),
            await client.get("/search", params={"q": "partner.example"}),
            await client.get("/search", params={"q": "Brief"}),
        ]

    for actor in (world.editor, world.viewer):
        for response in await answers(actor.client):
            assert "bianchi" not in response.text.lower(), response.url
        exported = (await actor.client.get(f"{base}/export")).text
        assert "Invited person" in exported
        said = (await actor.client.get(people, params=ids)).json()
        assert said == [{"id": invited.id, "state": "invited", "email": None, "user_id": None}]
        assert (await actor.client.get(people)).json() == []
        async with connect(await mcp_token(api, actor)) as client:
            for tool, arguments in (
                ("list_members", {"workspace_id": world.acme}),
                ("query_database", {"database_id": work["id"]}),
                ("get_database", {"database_id": work["id"]}),
                ("search", {"query": "Brief"}),
            ):
                result = await call(client, tool, **arguments)
                assert "bianchi" not in result.text.lower(), tool
                assert "bianchi" not in json.dumps(result.data, default=str).lower(), tool

    # Written and computed text says it for the admins too: it may end up before others.
    found = await run_query(world.owner, work, sorts=[{"property": owner}])
    # "invited person" comes before "olivia owner".
    assert [row["title"] for row in found["rows"]] == ["Brief", "Mine"]
    assert found["rows"][0]["values"][formula["id"]]["value"] == "Invited person"
    assert {"id": invited.id, "name": "Invited person", "invited": True} in found["users"]
    listed = (await world.owner.client.get(people, params=ids)).json()
    assert listed[0]["email"] == EMAIL
    everywhere = await places_naming(db, "bianchi")
    assert everywhere <= {"invites.email", "audit_events.metadata"}, everywhere


async def test_guests_and_strangers_learn_nothing(api: Api, world: World) -> None:
    from .messaging import create_channel
    from .test_guests import invite_guest

    invited = await invite(world)
    channel = await create_channel(world.owner, world.general, "partners")
    guest = await invite_guest(api, world.owner, world.acme, "gina@example.org", channel)
    url = f"/workspaces/{world.acme}/invited-people"
    for client in (guest.client, world.outsider.client, api.client()):
        refused = await client.get(url, params={"ids": [invited.id]})
        assert refused.status_code in (401, 403, 404)
        assert "bianchi" not in refused.text
    # A guest has no rows: who is invited as one is not among the people to choose.
    waiting = (await world.owner.client.get(url)).json()
    assert [person["email"] for person in waiting] == [EMAIL]


async def test_live_events_carry_no_address(
    api: Api, world: World, db: AsyncSession, streams
) -> None:
    invited = await invite(world)
    work, owner = await table(world)
    stream = await streams.connect(world.editor)
    await create_row(world.owner, work, "Brief", values={owner: [invited.id]})
    await accept(api, invited)
    seen = []
    while not any(frame["type"] == "database_rows.changed" for frame in seen):
        seen.append(await stream.next())
    assert "bianchi" not in json.dumps(seen).lower()
    assert "bianchi" not in str((await db.execute(text("SELECT * FROM realtime_events"))).all())


async def test_public_readers_exports_and_history_read_no_address(
    api: Api, world: World, db: AsyncSession, tmp_path, monkeypatch
) -> None:
    from syna.config import get_settings

    from .test_exports import build, download, request
    from .test_sharing import allow, page, publish, read
    from .test_sites import PUBLIC
    from .test_sites import publish as publish_site

    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path / "blobs")
    await allow(world)
    invited = await invite(world)
    work, owner = await table(world)
    row = await create_row(world.owner, work, "Brief", values={owner: [invited.id]})
    grouped = await world.owner.client.post(
        f"/databases/{work['id']}/views",
        json={"name": "By person", "layout": "table", "config": {"group_by": owner}},
    )
    assert grouped.status_code == 201, grouped.text
    embedding = await page(
        world.owner, world.general, markdown=f"::database[Work]{{#{work['id']}}}", level_rank=0
    )
    anonymous = api.client()
    shares = [
        (await publish(world.owner, target))["link"]["token"]
        for target in (work["id"], embedding["id"])
    ]
    await publish_site(world, actor=world.owner)
    answers = [await read(anonymous, token) for token in shares]
    answers += [
        await anonymous.get(f"{PUBLIC}/items/{work['id']}"),
        await anonymous.get(f"{PUBLIC}/items/{row['id']}"),
        await anonymous.get(f"{PUBLIC}/search", params={"q": "Brief"}),
        await anonymous.get(f"{PUBLIC}/search", params={"q": "partner.example"}),
    ]
    # A site names nobody: the cell only says that something is there.
    [shown] = answers[len(shares)].json()["views"][0]["groups"][0]["rows"]
    assert [cell["text"] for cell in shown["cells"][owner]] == [None]
    for reader in (world.editor, world.viewer):
        answers += [
            await reader.client.get(f"/database-rows/{row['id']}"),
            await reader.client.get(f"/database-rows/{row['id']}/automation-history"),
            await reader.client.get(f"/pages/{row['id']}/history"),
            await reader.client.post(
                f"/databases/{work['id']}/calculations",
                json={"calculations": {owner: "count_unique"}},
            ),
            await reader.client.get(f"/workspaces/{world.acme}/audit"),
        ]
    for answer in answers:
        assert answer.status_code < 500, answer.url
        assert "bianchi" not in answer.text.lower(), answer.url
    export = await build(
        await request(world.owner, world.acme, project_id=world.general, level_rank=40)
    )
    archive = await download(world.owner, export)
    everything = b"".join(archive.read(name) for name in archive.namelist())
    assert b"bianchi" not in everything.lower()
    assert b"Invited person" in everything


async def test_the_assistant_says_nothing_of_who_they_are(world: World, db: AsyncSession) -> None:
    from .test_ask_proposals import _apply, _conversation, _propose, _stored

    invited = await invite(world)
    work, owner = await table(world)
    conversation = await _conversation(db, world.owner, world.acme)
    proposed = await _propose(
        world.owner,
        conversation,
        "create_rows",
        {
            "database_id": work["id"],
            "rows": [{"title": "Brief", "values": {"Owner": [invited.id]}}],
        },
    )
    assert "bianchi" not in proposed.text.lower()
    shown = await world.owner.client.get(f"/ask/conversations/{conversation.id}/proposals")
    assert shown.status_code == 200, shown.text
    assert "bianchi" not in shown.text.lower()
    assert "Invited person" in shown.text
    stored = await db.scalar(text("SELECT id FROM ask_proposals"))
    applied = await _apply(world.owner, conversation, stored)
    assert applied.status_code == 200, applied.text
    assert "bianchi" not in str((await _stored(db, stored)).__dict__).lower()
    [row] = (await run_query(world.owner, work))["rows"]
    assert row["values"][owner] == [invited.id]


async def test_a_form_names_members_only(world: World) -> None:
    invited = await invite(world)
    work, owner = await table(world)
    view = await world.owner.client.post(
        f"/databases/{work['id']}/views", json={"name": "Ask", "layout": "form"}
    )
    title = {"property_id": "title", "property_type": "title", "required": True}
    person = {"property_id": owner, "property_type": "person", "hidden": True}
    refused = await world.owner.client.put(
        f"/databases/{work['id']}/forms/{view.json()['id']}",
        json={"enabled": True, "fields": [title, {**person, "default": [invited.id]}]},
    )
    assert refused.status_code == 422, refused.text


async def test_a_project_that_changes_workspace_leaves_them_behind(api: Api, world: World) -> None:
    from .test_project_merge import route

    invited = await invite(world)
    moving = await api.create_project(world.owner, world.acme, "Field notes")
    work = await create_database(world.owner, moving["id"], "Work", level_rank=0)
    owner = (await add_property(world.owner, work, "Owner", "person"))["id"]
    row = await create_row(
        world.owner, work, "Brief", values={owner: [invited.id, str(world.owner.id)]}
    )
    stays, kept = await table(world, "Stays")
    left = await create_row(world.owner, stays, "Here", values={kept: [invited.id]})
    params = {"target_workspace_id": world.other}
    shown = await world.owner.client.get(f"{route(moving['id'])}/preview", params=params)
    assert shown.status_code == 200, shown.text
    assert {"user_id": invited.id, "name": "Invited person"} in shown.json()[
        "people_not_in_destination"
    ]
    assert "bianchi" not in shown.text.lower()
    moved = await world.owner.client.post(
        route(moving["id"]), json={**params, "confirm_name": "Field notes"}
    )
    assert moved.status_code == 200, moved.text
    assert (await get_row(world.owner, row))["values"][owner] == [str(world.owner.id)]
    assert (await get_row(world.owner, left))["values"][kept] == [invited.id]


async def _freed_by_a_rule(world: World) -> tuple[Invited, dict, str, dict]:
    """A row a rule took from an invited person, which can be undone."""
    await only_defaults(world.acme)
    invited = await invite(world)
    work, owner = await table(world)
    stage = (await add_property(world.owner, work, "Stage", "text"))["id"]
    await create_rule(
        world.owner,
        world.acme,
        project_id=world.general,
        name="Free it",
        trigger={"type": "property_changed", "property": stage},
        action={
            "type": "database_action",
            "database_id": work["id"],
            "operation": "steps",
            "steps": [
                {
                    "type": "set_properties",
                    "values": [{"property": owner, "source": "value", "value": []}],
                }
            ],
        },
    )
    row = await create_row(world.owner, work, "Brief", values={owner: [invited.id]})
    await update_row(world.owner, row, {stage: "done"})
    await run_due()
    assert not (await get_row(world.owner, row))["values"].get(owner)
    return invited, work, owner, row


async def _undo_the_rule(world: World, row: dict) -> None:
    history = f"/database-rows/{row['id']}/automation-history"
    [change] = (await world.owner.client.get(history)).json()
    undone = await world.owner.client.post(f"{history}/{change['id']}/undo")
    assert undone.status_code == 204, undone.text


async def test_a_rule_change_undone_after_they_joined_names_the_account(
    api: Api, world: World
) -> None:
    invited, _, owner, row = await _freed_by_a_rule(world)
    luca = await accept(api, invited)
    await _undo_the_rule(world, row)
    assert (await get_row(world.owner, row))["values"][owner] == [str(luca.id)]


async def test_a_rule_change_the_handover_meets_can_still_be_undone(api: Api, world: World) -> None:
    """The row is written again, by the handover, after the rule."""
    await only_defaults(world.acme)
    invited = await invite(world)
    work, owner = await table(world)
    stage = (await add_property(world.owner, work, "Stage", "text"))["id"]
    note = (await add_property(world.owner, work, "Note", "text"))["id"]
    values = [{"property": note, "source": "value", "value": "seen"}]
    await create_rule(
        world.owner,
        world.acme,
        project_id=world.general,
        name="Note it",
        trigger={"type": "property_changed", "property": stage},
        action={
            "type": "database_action",
            "database_id": work["id"],
            "operation": "steps",
            "steps": [{"type": "set_properties", "values": values}],
        },
    )
    row = await create_row(world.owner, work, "Brief", values={owner: [invited.id]})
    await update_row(world.owner, row, {stage: "done"})
    await run_due()
    assert (await get_row(world.owner, row))["values"][note] == "seen"
    luca = await accept(api, invited)
    await _undo_the_rule(world, row)
    kept = (await get_row(world.owner, row))["values"]
    assert (kept.get(note), kept[owner]) == (None, [str(luca.id)])


def test_the_notification_says_how_many_outside_syna_too() -> None:
    from syna.notifications.email import _subject, headline

    assert headline("it", None, KIND, None, 1) == "Hai 1 cosa assegnata"
    assert headline("it", None, KIND, None, 12) == "Hai 12 cose assegnate"
    assert headline("en", None, KIND, None, 12) == "You have 12 things assigned"
    assert _subject("en", "Acme", KIND, None, 1, 3) == "You have 3 things assigned"


async def test_an_invitation_accepted_elsewhere_names_nobody_here(world: World) -> None:
    made = await world.owner.client.post(
        f"/workspaces/{world.other}/invites",
        json={"email": world.viewer.email, "role": "editor", "clearance_rank": 0},
    )
    assert made.status_code == 201, made.text
    done = await world.viewer.client.post(f"/auth/invites/{made.json()['token']}/accept", json={})
    assert done.status_code == 200, done.text
    work, owner = await table(world)
    await create_row(world.owner, work, "Theirs", values={owner: [str(world.viewer.id)]})
    elsewhere = made.json()["id"]
    refused = await world.owner.client.post(
        f"/databases/{work['id']}/rows", json={"title": "No", "values": {owner: [elsewhere]}}
    )
    assert refused.status_code == 422, refused.text
    leaf = {"property": owner, "operator": "contains", "value": elsewhere}
    assert await titles(world.owner, work, filter={"and": [leaf]}) == []


async def test_sorting_reads_the_invitations_of_the_workspace_only(world: World) -> None:
    from sqlalchemy import event

    from syna.db import engine

    work, owner = await table(world)
    await create_row(world.owner, work, "Brief", values={owner: [(await invite(world)).id]})
    said: list[str] = []

    def note(_conn, _cursor, statement, *_rest) -> None:
        if "jsonb_object_agg" in statement:
            said.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", note)
    try:
        await run_query(world.owner, work, sorts=[{"property": owner}])
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", note)
    assert said
    assert all("invites.workspace_id" in statement for statement in said)


async def test_an_exported_invited_person_is_nobody_else_when_imported(
    api: Api, world: World
) -> None:
    async def member(email: str, name: str) -> Actor:
        return await accept(api, await invite(world, email), email, name)

    namesake = await member("namesake@example.com", "Invited person")
    first = await member("a1@example.com", "Andrea Rossi")
    await member("a2@example.com", "Andrea Rossi")
    invited = await invite(world)
    work, owner = await table(world)
    await create_row(world.owner, work, "Alone", values={owner: [invited.id]})
    await create_row(
        world.owner, work, "Mixed", values={owner: [invited.id, str(first.id), str(world.owner.id)]}
    )
    base = f"/databases/{work['id']}"
    exported = (await world.owner.client.get(f"{base}/export")).text
    copy, copied = await table(world, "Copy")
    done = await world.owner.client.post(
        f"/databases/{copy['id']}/import", json={"csv": exported, "dry_run": False}
    )
    assert done.status_code == 200, done.text
    rows = {row["title"]: row for row in (await run_query(world.owner, copy))["rows"]}
    assert str(namesake.id) not in json.dumps(rows["Alone"]["values"])
    # A cell with someone unknown is left empty, and said: here it named two people exactly.
    assert not rows["Mixed"]["values"].get(copied)
    assert str(first.id) in exported
    assert "Andrea Rossi" not in exported


async def test_an_id_of_another_workspace_is_refused(world: World) -> None:
    made = await world.owner.client.post(
        f"/workspaces/{world.other}/invites",
        json={"email": EMAIL, "role": "viewer", "clearance_rank": 0},
    )
    work, owner = await table(world)
    refused = await world.owner.client.post(
        f"/databases/{work['id']}/rows",
        json={"title": "Brief", "values": {owner: [made.json()["id"]]}},
    )
    assert refused.status_code == 422
    said = await world.owner.client.get(
        f"/workspaces/{world.acme}/invited-people", params={"ids": [made.json()["id"]]}
    )
    assert said.json() == []


async def test_a_member_who_leaves_stays_as_before(api: Api, world: World) -> None:
    invited = await invite(world)
    work, owner = await table(world)
    row = await create_row(world.owner, work, "Brief", values={owner: [invited.id]})
    joined = await accept(api, invited)
    removed = await world.owner.client.delete(f"/workspaces/{world.acme}/members/{joined.id}")
    assert removed.is_success, removed.text
    again = await invite(world)
    assert again.id != invited.id
    assert (await get_row(world.owner, row))["values"][owner] == [str(joined.id)]


# --- Two invitations for one address -----------------------------------------------------


async def _bring(world: World, *emails: str, title: str = "mine") -> tuple[dict, list[Invited]]:
    """Guests invited by the manager of a channel, who is not an admin."""
    allowed = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"guests": "managers"}
    )
    assert allowed.status_code == 200, allowed.text
    channel = await create_channel(world.editor, world.general, title)
    made = await world.editor.client.post(
        f"/workspaces/{world.acme}/guests",
        json={"emails": list(emails), "conversation_ids": [channel["id"]]},
    )
    assert made.status_code == 201, made.text
    return channel, [Invited(item["id"], item["token"]) for item in made.json()["invites"]]


async def _role(world: World, person: Actor) -> tuple[str, int]:
    listed = await world.owner.client.get(f"/workspaces/{world.acme}/members")
    assert listed.status_code == 200, listed.text
    found = next(item for item in listed.json() if item["user_id"] == str(person.id))
    return found["role"], found["clearance_rank"]


async def _channels(person: Actor, world: World) -> set[str]:
    listed = await person.client.get(f"/workspaces/{world.acme}/conversations")
    assert listed.status_code == 200, listed.text
    return {item["id"] for item in listed.json()}


async def test_inviting_a_guest_neither_tells_nor_touches_the_invitation_of_an_admin(
    api: Api, world: World
) -> None:
    invited = await invite(world)
    work, owner = await table(world)
    row = await create_row(world.owner, work, "Brief", values={owner: [invited.id]})
    _, [_, guest] = await _bring(world, "nobody@partner.example", EMAIL)
    assert guest.id != invited.id
    # Nor the other way round: an admin who invites them again leaves the guest one alone.
    again = await invite(world)
    assert again.id == invited.id
    assert (await get_row(world.editor, row))["values"][owner] == [invited.id]
    for token, role in ((again.token, "editor"), (guest.token, "guest")):
        seen = await api.client().get(f"/auth/invites/{token}")
        assert (seen.status_code, seen.json()["role"]) == (200, role)
    # Their own is still made anew: one link at a time.
    _, [renewed] = await _bring(world, EMAIL, title="other")
    assert renewed.id == guest.id


async def test_a_guest_link_gives_no_more_than_it_says_and_the_admins_link_all_of_it(
    api: Api, world: World
) -> None:
    invited = await invite(world)
    work, owner = await table(world)
    row = await create_row(world.owner, work, "Brief", values={owner: [invited.id]})
    channel, [guest] = await _bring(world, EMAIL)
    luca = await accept(api, guest)
    # Who brought the guest holds that link too: it opens the channel, not the work.
    assert (await _role(world, luca))[0] == "guest"
    assert (await get_row(world.owner, row))["values"][owner] == [invited.id]
    waiting = await world.owner.client.get(f"/workspaces/{world.acme}/invites")
    assert invited.id in {item["id"] for item in waiting.json()}
    done = await luca.client.post(f"/auth/invites/{invited.token}/accept", json={})
    assert done.status_code == 200, done.text
    assert await _role(world, luca) == ("editor", 10)
    assert (await get_row(world.owner, row))["values"][owner] == [str(luca.id)]
    assert await tasks(luca) == {"Brief"}
    assert channel["id"] in await _channels(luca, world)


async def test_the_admins_link_first_closes_the_guest_one(api: Api, world: World) -> None:
    invited = await invite(world)
    work, owner = await table(world)
    row = await create_row(world.owner, work, "Brief", values={owner: [invited.id]})
    _, [guest] = await _bring(world, EMAIL)
    luca = await accept(api, invited)
    assert await _role(world, luca) == ("editor", 10)
    assert (await get_row(world.owner, row))["values"][owner] == [str(luca.id)]
    late = await luca.client.post(f"/auth/invites/{guest.token}/accept", json={})
    assert late.status_code == 404, late.text
    assert await _role(world, luca) == ("editor", 10)


async def test_a_guest_made_a_member_takes_what_waited_for_them(api: Api, world: World) -> None:
    invited = await invite(world)
    work, owner = await table(world)
    row = await create_row(world.owner, work, "Brief", values={owner: [invited.id]})
    _, [guest] = await _bring(world, EMAIL)
    luca = await accept(api, guest)
    made = await world.owner.client.post(
        f"/workspaces/{world.acme}/guests/{luca.id}/conversion",
        json={"role": "editor", "clearance_rank": 10, "confirm": True},
    )
    assert made.status_code == 200, made.text
    assert (await get_row(world.owner, row))["values"][owner] == [str(luca.id)]
    assert await tasks(luca) == {"Brief"}
    waiting = await world.owner.client.get(f"/workspaces/{world.acme}/invites")
    assert invited.id not in {item["id"] for item in waiting.json()}


async def test_single_sign_on_with_both_invitations_gives_the_better(
    api: Api,
    world: World,
    idp: FakeIdentityProvider,  # noqa: F811
) -> None:
    provider = await add_provider(world.owner)
    invited = await invite(world)
    work, owner = await table(world)
    row = await create_row(world.owner, work, "Brief", values={owner: [invited.id]})
    await _bring(world, EMAIL)
    client = api.client()
    assert sso_error(await sign_in(client, provider["id"], idp, email=EMAIL)) is None
    me = await client.get("/auth/me")
    assert me.status_code == 200, me.text
    luca = Actor(client, uuid.UUID(me.json()["user"]["id"]), EMAIL)
    assert await _role(world, luca) == ("editor", 10)
    assert (await get_row(world.owner, row))["values"][owner] == [str(luca.id)]


@pytest.mark.parametrize("passed", [True, False], ids=["passed on", "left unassigned"])
async def test_withdrawing_needs_a_browser_and_is_recorded_with_the_choice(
    api: Api, world: World, db: AsyncSession, passed: bool
) -> None:
    invited = await invite(world)
    work, owner = await table(world)
    row = await create_row(world.owner, work, "High", level_rank=10, values={owner: [invited.id]})
    made = await world.owner.client.post(
        "/auth/tokens", json={"name": "low", "max_level_rank": 0, "workspace_id": world.acme}
    )
    assert made.status_code == 201, made.text
    client = api.client()
    client.headers["Authorization"] = f"Bearer {made.json()['token']}"
    choice = {"reassign_to": str(world.editor.id)} if passed else {"assignments": "clear"}
    for asked in ({}, choice):
        refused = await client.delete(
            f"/workspaces/{world.acme}/invites/{invited.id}", params=asked
        )
        assert refused.status_code == 403, refused.text
    assert (await get_row(world.owner, row))["values"][owner] == [invited.id]
    assert (await withdraw(world.owner, world, invited, **choice)).status_code == 204
    [said] = (
        await db.scalars(text("SELECT metadata FROM audit_events WHERE action = 'invite.revoke'"))
    ).all()
    assert said == {"email": EMAIL} | (
        {"assignments": "reassign", "reassign_to": str(world.editor.id)}
        if passed
        else {"assignments": "clear"}
    )
