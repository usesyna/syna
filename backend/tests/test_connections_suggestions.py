"""Suggestions for what waits, rules worth adding, and routing decisions in the Inbox."""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import event, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.connections import rules, service
from syna.connections.models import RouteState, RoutingRule, UnroutedItem
from syna.connections.routing import Matcher
from syna.db import engine

from .conftest import Api, World
from .connection_fakes import TOKEN, Scenario, install, item
from .search_support import run_jobs
from .test_connections_engine import connect, sync
from .test_connections_routing import add_rule, create_instance, held, seen, set_state


def _infra(n: int, repository: str = "acme/infra"):
    return item(n, metadata={"repository": repository})


async def _waiting(client, connection_id: uuid.UUID) -> dict[str, dict]:
    response = await client.get(f"/connections/{connection_id}/unrouted-items")
    assert response.status_code == 200, response.text
    return {row["external_id"]: row for row in response.json()}


async def _file(client, row: dict, project_id: str, level_rank: int | None = None) -> None:
    response = await client.post(
        f"/unrouted-items/{row['id']}/file",
        json={"project_id": project_id, "level_rank": level_rank},
    )
    assert response.status_code == 200, response.text


async def test_what_waits_is_suggested_where_items_of_the_same_field_went(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[_infra(1), _infra(2), _infra(3), _infra(4, "acme/web")]]))
    connection_id = await create_instance(world)
    await sync(connection_id)

    waiting = await _waiting(world.owner.client, connection_id)
    assert waiting["1"]["fields"] == {"repository": "acme/infra"}
    # Nothing of that repository is anywhere yet: no suggestion.
    assert (waiting["1"]["suggestion"], waiting["1"]["manageable"]) == (None, True)

    await _file(world.owner.client, waiting["1"], world.secret, 20)
    await _file(world.owner.client, waiting["2"], world.secret, 20)

    waiting = await _waiting(world.owner.client, connection_id)
    suggestion = waiting["3"]["suggestion"]
    assert suggestion == {
        "workspace_id": world.acme,
        "project_id": world.secret,
        # Never below the level the others have there.
        "level_rank": 20,
        "field": "repository",
        "value": "acme/infra",
        "count": 2,
    }
    assert waiting["4"]["suggestion"] is None
    # A suggestion files nothing.
    assert set(await held(db)) == {"3", "4"}


async def test_a_suggestion_never_goes_below_the_project_level(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[_infra(1), _infra(2)]]))
    connection_id = await create_instance(world)
    await sync(connection_id)
    waiting = await _waiting(world.owner.client, connection_id)
    await _file(world.owner.client, waiting["1"], world.general, 10)
    response = await world.owner.client.patch(
        f"/projects/{world.general}", json={"default_level_rank": 20}
    )
    assert response.status_code == 200, response.text

    suggestion = (await _waiting(world.owner.client, connection_id))["2"]["suggestion"]

    assert (suggestion["project_id"], suggestion["level_rank"]) == (world.general, 20)


async def test_a_suggestion_never_goes_below_the_items_it_rests_on(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[_infra(n) for n in range(1, 5)]]))
    connection_id = await create_instance(world)
    await sync(connection_id)
    waiting = await _waiting(world.owner.client, connection_id)
    for external_id, level_rank in (("1", 10), ("2", 10), ("3", 20)):
        await _file(world.owner.client, waiting[external_id], world.general, level_rank)

    suggestion = (await _waiting(world.owner.client, connection_id))["4"]["suggestion"]

    assert (suggestion["count"], suggestion["level_rank"]) == (3, 20)


async def test_no_rule_is_suggested_for_a_value_a_rule_cannot_test_alone(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[_infra(1, "a*b"), _infra(2, "a*b")]]))
    connection_id = await create_instance(world)
    await sync(connection_id)
    waiting = await _waiting(world.owner.client, connection_id)
    await _file(world.owner.client, waiting["1"], world.general)

    assert (await _waiting(world.owner.client, connection_id))["2"]["suggestion"] is not None
    url = f"/connections/{connection_id}/routing-rules/suggestions"
    assert (await world.owner.client.get(url)).json() == []


async def test_rules_are_suggested_from_what_waits_until_one_takes_it(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[_infra(1), _infra(2), _infra(3), _infra(4, "acme/web")]]))
    connection_id = await create_instance(world)
    await sync(connection_id)
    url = f"/connections/{connection_id}/routing-rules/suggestions"
    assert (await world.owner.client.get(url)).json() == []
    waiting = await _waiting(world.owner.client, connection_id)
    await _file(world.owner.client, waiting["1"], world.secret, 20)

    suggested = (await world.owner.client.get(url)).json()

    assert [(found["conditions"]["fields"], found["waiting"]) for found in suggested] == [
        ({"repository": ["acme/infra"]}, 2)
    ]
    found = suggested[0]
    assert (found["suggestion"]["project_id"], found["suggestion"]["level_rank"]) == (
        world.secret,
        20,
    )
    # Only who manages the connection sees them.
    assert (await world.admin.client.get(url)).status_code == 404

    rule = await add_rule(
        world.owner,
        connection_id,
        conditions=found["conditions"],
        project_id=found["suggestion"]["project_id"],
        level_rank=found["suggestion"]["level_rank"],
    )
    assert rule["state"] == "active"
    await run_jobs()

    assert set(await held(db)) == {"4"}
    assert (await world.owner.client.get(url)).json() == []


async def test_what_waits_reaches_the_inbox_of_who_can_file_it(
    db: AsyncSession, world: World, api: Api, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[_infra(1)]]))
    connection_id = await create_instance(world)
    await sync(connection_id)

    response = await world.owner.client.get("/me/inbox/routing")
    assert response.status_code == 200, response.text
    routing = response.json()
    assert [row["external_id"] for row in routing["items"]] == ["1"]
    assert routing["items"][0]["manageable"] is True
    assert routing["rules"] == []
    # Nothing says what the level of an item without one is: admins cleared for the top see it.
    for actor in (world.admin, world.editor, world.viewer, world.outsider):
        assert (await actor.client.get("/me/inbox/routing")).json() == {
            "items": [],
            "rules": [],
            "next_cursor": None,
        }
        assert (await actor.client.get("/me/inbox/routing/counts")).json() == {
            "items": [],
            "rules": [],
        }
    assert (await world.owner.client.get("/me/inbox/routing/counts")).json() == {
        "items": [{"workspace_id": world.acme, "connection_id": str(connection_id), "count": 1}],
        "rules": [],
    }
    # What waits is in no agent's reach.
    client, _ = await api.token(world.owner)
    assert (await client.get("/me/inbox/routing")).status_code == 403
    assert (await client.get("/me/inbox/routing/counts")).status_code == 403


@pytest.mark.parametrize("private", [True, False])
async def test_a_rule_waiting_to_be_accepted_reaches_the_inbox_of_the_workspace_admins(
    db: AsyncSession, world: World, monkeypatch, private: bool
) -> None:
    install(
        monkeypatch,
        Scenario(pages=[[item(1, labels=("ops",)), item(2), item(3, labels=("ops",))]]),
    )
    response = await world.editor.client.post(
        f"/workspaces/{world.acme}/connections",
        json={
            "connector": "fake",
            "name": "Mine",
            "scope": "personal",
            "private": private,
            "secrets": {"token": TOKEN},
        },
    )
    assert response.status_code == 201, response.text
    connection_id = uuid.UUID(response.json()["id"])
    await service.activate(db, world.editor.principal, connection_id)
    await db.commit()
    response = await world.owner.client.post(
        f"/projects/{world.general}/members",
        json={"user_id": str(world.editor.id), "role": "admin"},
    )
    assert response.status_code == 201, response.text
    rule = await add_rule(
        world.editor, connection_id, conditions={"labels": ["ops"]}, project_id=world.general
    )
    assert (rule["state"], rule["private"]) == ("pending", private)
    await sync(connection_id)
    # Counted beyond what one page shows.
    monkeypatch.setattr(rules, "MAX_WAITING", 1)
    monkeypatch.setattr(rules, "INBOX_PAGE", 1)

    routing = (await world.admin.client.get("/me/inbox/routing")).json()

    # The name of someone's personal source is theirs; what it holds for its owner alone is
    # not even counted.
    assert [
        (found["rule"]["id"], found["connection_name"], found["waiting"])
        for found in routing["rules"]
    ] == [(rule["id"], None, 0 if private else 2)]
    assert routing["rules"][0]["author_name"]
    assert len(routing["items"]) == (0 if private else 1)
    assert (await world.admin.client.get("/me/inbox/routing/counts")).json() == {
        "items": []
        if private
        else [{"workspace_id": world.acme, "connection_id": str(connection_id), "count": 2}],
        "rules": [{"workspace_id": world.acme, "count": 1}],
    }
    if not private:
        # The next page brings the rest of the items, and no rule again.
        following = (
            await world.admin.client.get(
                "/me/inbox/routing", params={"cursor": routing["next_cursor"]}
            )
        ).json()
        assert (len(following["items"]), following["rules"], following["next_cursor"]) == (
            1,
            [],
            None,
        )
        assert following["items"][0]["id"] != routing["items"][0]["id"]
    assert (await world.viewer.client.get("/me/inbox/routing")).json()["rules"] == []
    owner = (await world.editor.client.get("/me/inbox/routing")).json()
    assert owner == {"items": [], "rules": [], "next_cursor": None}

    response = await world.admin.client.post(
        f"/connections/{connection_id}/routing-rules/{rule['id']}/accept",
        params=await seen(db, rule),
    )
    assert response.status_code == 200, response.text
    assert (await world.admin.client.get("/me/inbox/routing")).json()["rules"] == []


async def test_items_the_caller_may_not_see_never_crowd_out_those_they_may(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[_infra(1)]]))
    connection_id = await create_instance(world)
    await sync(connection_id)
    monkeypatch.setattr(rules, "MAX_WAITING", 2)
    # Newer items that only the owner of a personal connection may see.
    hidden = await create_instance(world)
    await db.execute(
        update(UnroutedItem)
        .where(UnroutedItem.connection_id == connection_id)
        .values(created_at=datetime(2026, 1, 1, tzinfo=UTC))
    )
    await db.commit()
    install(monkeypatch, Scenario(pages=[[_infra(2), _infra(3), _infra(4)]]))
    await sync(hidden)
    await db.execute(
        update(UnroutedItem).where(UnroutedItem.connection_id == hidden).values(private=True)
    )
    await db.commit()

    routing = (await world.owner.client.get("/me/inbox/routing")).json()

    assert [row["external_id"] for row in routing["items"]] == ["1"]


async def test_a_level_given_as_a_floor_rises_to_the_project_level_now(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[_infra(1), _infra(2)]]))
    connection_id = await create_instance(world)
    await sync(connection_id)
    waiting = await _waiting(world.owner.client, connection_id)
    # The project's level rises after the suggestion was shown at 10.
    response = await world.owner.client.patch(
        f"/projects/{world.general}", json={"default_level_rank": 20}
    )
    assert response.status_code == 200, response.text

    response = await world.owner.client.post(
        f"/unrouted-items/{waiting['1']['id']}/file",
        json={"project_id": world.general, "level_rank": 10, "at_least_project_level": True},
    )
    assert response.status_code == 200, response.text
    assert response.json()["level_rank"] == 20
    # A level chosen as such stays as it is.
    response = await world.owner.client.post(
        f"/unrouted-items/{waiting['2']['id']}/file",
        json={"project_id": world.general, "level_rank": 10},
    )
    assert response.json()["level_rank"] == 10

    rule = await add_rule(
        world.owner,
        connection_id,
        conditions={"labels": ["ops"]},
        project_id=world.general,
        level_rank=10,
        at_least_project_level=True,
    )
    assert rule["level_rank"] == 20
    response = await world.owner.client.patch(
        f"/connections/{connection_id}/routing-rules/{rule['id']}",
        json={"level_rank": 0, "at_least_project_level": True},
    )
    assert response.json()["level_rank"] == 20


async def _pending_personal_rule(
    db: AsyncSession, world: World, monkeypatch, *, private: bool = False, **rule
) -> tuple[uuid.UUID, dict]:
    """The editor's personal connection, with a rule into General that waits for the admins
    of Acme, and the items it holds there."""
    install(
        monkeypatch,
        Scenario(pages=[[item(1, labels=("ops",)), item(2), item(3, labels=("ops",))]]),
    )
    response = await world.editor.client.post(
        f"/workspaces/{world.acme}/connections",
        json={
            "connector": "fake",
            "name": "Mine",
            "scope": "personal",
            "private": private,
            "secrets": {"token": TOKEN},
        },
    )
    assert response.status_code == 201, response.text
    connection_id = uuid.UUID(response.json()["id"])
    await service.activate(db, world.editor.principal, connection_id)
    await db.commit()
    response = await world.owner.client.post(
        f"/projects/{world.general}/members",
        json={"user_id": str(world.editor.id), "role": "admin"},
    )
    assert response.status_code == 201, response.text
    created = await add_rule(
        world.editor,
        connection_id,
        conditions=rule.get("conditions", {"labels": ["ops"]}),
        project_id=world.general,
        level_rank=rule.get("level_rank"),
    )
    assert created["state"] == "pending"
    await sync(connection_id)
    return connection_id, created


async def test_what_a_rule_made_private_holds_is_hidden_at_once(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    connection_id, rule = await _pending_personal_rule(db, world, monkeypatch)
    routing = (await world.admin.client.get("/me/inbox/routing")).json()
    assert len(routing["items"]) == 2
    shown = routing["items"][0]

    response = await world.editor.client.patch(
        f"/connections/{connection_id}/routing-rules/{rule['id']}", json={"private": True}
    )
    assert response.status_code == 200, response.text
    assert response.json()["private"] is True

    # Before any job files what waits again, the admins no longer see it, count it or file it.
    routing = (await world.admin.client.get("/me/inbox/routing")).json()
    assert routing["items"] == []
    assert [found["waiting"] for found in routing["rules"]] == [0]
    response = await world.admin.client.post(
        f"/unrouted-items/{shown['id']}/file", json={"project_id": world.general}
    )
    assert response.status_code == 404


async def test_what_waits_from_a_personal_source_leaves_it_unnamed_to_others(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    await _pending_personal_rule(db, world, monkeypatch)

    routing = (await world.admin.client.get("/me/inbox/routing")).json()
    assert [row["connection_name"] for row in routing["items"]] == [None, None]
    assert [found["connection_name"] for found in routing["rules"]] == [None]
    listed = await world.admin.client.get(f"/workspaces/{world.acme}/unrouted-items")
    assert {row["connection_name"] for row in listed.json()} == {None}


async def test_what_waits_and_what_it_suggests_stay_out_of_reach_of_tokens(
    db: AsyncSession, world: World, api: Api, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",), title="Held")]]))
    connection_id = await connect(db, world)
    rule = await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.secret
    )
    await set_state(db, rule, RouteState.PENDING)
    await sync(connection_id)
    assert set(await held(db)) == {"1"}
    preview = f"/connections/{connection_id}/routing-rules/preview"
    conditions = {"conditions": {"labels": ["ops"]}, "rule_id": rule["id"]}
    shown = (await world.owner.client.post(preview, json=conditions)).json()
    assert "Held" in shown["examples"]

    client, _ = await api.token(world.owner)

    for url in (
        f"/workspaces/{world.acme}/unrouted-items",
        f"/connections/{connection_id}/unrouted-items",
        f"/connections/{connection_id}/routing-rules/suggestions",
    ):
        assert (await client.get(url)).status_code == 403, url
    response = await client.post(preview, json=conditions)
    assert response.status_code == 200, response.text
    assert "Held" not in response.json()["examples"]
    assert response.json()["checked"] == shown["checked"] - 1


async def test_a_rule_is_accepted_or_refused_only_as_it_was_seen(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    connection_id, rule = await _pending_personal_rule(db, world, monkeypatch)
    url = f"/connections/{connection_id}/routing-rules/{rule['id']}"
    [card] = (await world.admin.client.get("/me/inbox/routing")).json()["rules"]
    shown = {"expected_updated_at": card["rule"]["updated_at"]}

    # The author widens it after the admin read the card.
    response = await world.editor.client.patch(url, json={"conditions": {}})
    assert response.status_code == 200, response.text

    response = await world.admin.client.post(f"{url}/accept", params=shown)
    assert response.status_code == 409
    response = await world.admin.client.delete(url, params={**shown, "pending": True})
    assert response.status_code == 409
    [card] = (await world.admin.client.get("/me/inbox/routing")).json()["rules"]
    assert card["rule"]["conditions"]["labels"] == []
    shown = {"expected_updated_at": card["rule"]["updated_at"]}
    response = await world.admin.client.post(f"{url}/accept", params=shown)
    assert response.status_code == 200, response.text

    # A refusal sent from a card read before another admin accepted it removes nothing.
    response = await world.owner.client.delete(url, params={**shown, "pending": True})
    assert response.status_code == 409
    response = await world.owner.client.delete(url, params=shown)
    assert response.status_code == 409
    assert (await world.editor.client.get(f"/connections/{connection_id}/routing-rules")).json()


async def test_a_rule_beyond_the_clearance_of_an_admin_reaches_them_to_refuse_unread(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    connection_id, rule = await _pending_personal_rule(
        db, world, monkeypatch, conditions={"fields": {"repository": ["acme/secret-plans"]}}
    )
    [card] = (await world.admin.client.get("/me/inbox/routing")).json()["rules"]
    assert (card["hidden"], card["rule"]["conditions"]["fields"]) == (
        False,
        {"repository": ["acme/secret-plans"]},
    )
    # Above the admin's clearance (20).
    await db.execute(
        update(RoutingRule).where(RoutingRule.id == uuid.UUID(rule["id"])).values(level_rank=30)
    )
    await db.commit()

    [card] = (await world.admin.client.get("/me/inbox/routing")).json()["rules"]

    assert card["hidden"] is True
    assert card["rule"]["conditions"]["fields"] == {}
    assert card["rule"]["project_id"] == world.general
    [card] = (await world.owner.client.get("/me/inbox/routing")).json()["rules"]
    assert card["hidden"] is False
    url = f"/connections/{connection_id}/routing-rules/{rule['id']}"
    [card] = (await world.admin.client.get("/me/inbox/routing")).json()["rules"]
    shown = {"expected_updated_at": card["rule"]["updated_at"]}
    assert (await world.admin.client.post(f"{url}/accept", params=shown)).status_code == 403
    response = await world.admin.client.delete(url, params={**shown, "pending": True})
    assert response.status_code == 204, response.text


async def test_sources_list_a_rule_beyond_the_clearance_of_an_admin_unread(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    _, rule = await _pending_personal_rule(
        db, world, monkeypatch, conditions={"fields": {"repository": ["acme/secret-plans"]}}
    )
    url = f"/workspaces/{world.acme}/routing-rules"
    [listed] = (await world.admin.client.get(url)).json()
    assert (listed["hidden"], listed["conditions"]["fields"]) == (
        False,
        {"repository": ["acme/secret-plans"]},
    )
    # Above the admin's clearance (20).
    await db.execute(
        update(RoutingRule).where(RoutingRule.id == uuid.UUID(rule["id"])).values(level_rank=30)
    )
    await db.commit()

    [listed] = (await world.admin.client.get(url)).json()

    assert listed["hidden"] is True
    assert listed["conditions"]["fields"] == {}
    assert listed["project_id"] == world.general
    [listed] = (await world.owner.client.get(url)).json()
    assert (listed["hidden"], listed["conditions"]["fields"]) == (
        False,
        {"repository": ["acme/secret-plans"]},
    )


async def test_a_rule_is_never_accepted_or_refused_without_the_revision_seen(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    connection_id, rule = await _pending_personal_rule(db, world, monkeypatch)
    listed = f"/connections/{connection_id}/routing-rules"
    url = f"{listed}/{rule['id']}"

    assert (await world.admin.client.post(f"{url}/accept")).status_code == 422
    response = await world.admin.client.delete(url, params={"pending": True})
    assert response.status_code == 422
    # Nor removed by who manages the source without the revision listed to them.
    assert (await world.editor.client.delete(url)).status_code == 422
    [still] = (await world.editor.client.get(listed)).json()
    assert still["state"] == "pending"

    # Accepted by another admin meanwhile: a refusal of the card seen before removes nothing.
    shown = await seen(db, rule)
    response = await world.owner.client.post(f"{url}/accept", params=shown)
    assert response.status_code == 200, response.text
    accepted = {"expected_updated_at": response.json()["updated_at"]}
    response = await world.admin.client.delete(url, params={**accepted, "pending": True})
    assert response.status_code == 409
    # Nor does a removal from the source's list read while it waited.
    assert (await world.editor.client.delete(url, params=shown)).status_code == 409
    [still] = (await world.editor.client.get(listed)).json()
    assert still["state"] == "active"


async def test_an_item_that_waits_is_read_alone_however_old_by_who_could_file_it(
    db: AsyncSession, world: World, api: Api, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[_infra(1), _infra(2), _infra(3)]]))
    connection_id = await create_instance(world)
    await sync(connection_id)
    waiting = await _waiting(world.owner.client, connection_id)
    await _file(world.owner.client, waiting["1"], world.secret, 20)
    # Fewer listed at once than wait.
    monkeypatch.setattr(rules, "MAX_WAITING", 1)
    [newest] = (await _waiting(world.owner.client, connection_id)).values()
    older = waiting["3" if newest["external_id"] == "2" else "2"]

    response = await world.owner.client.get(f"/unrouted-items/{older['id']}")

    assert response.status_code == 200, response.text
    found = response.json()
    assert (found["id"], found["connection_id"]) == (older["id"], str(connection_id))
    assert found["suggestion"]["project_id"] == world.secret
    url = f"/unrouted-items/{older['id']}"
    assert (await world.viewer.client.get(url)).status_code == 404
    assert (await world.outsider.client.get(url)).status_code == 404
    client, _ = await api.token(world.owner)
    assert (await client.get(url)).status_code == 403


async def test_the_inbox_lists_one_workspace_before_it_limits_the_page(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[_infra(1)]]))
    quiet = await create_instance(world)
    await sync(quiet)
    # A busier workspace with newer items.
    install(monkeypatch, Scenario(pages=[[_infra(2), _infra(3)]]))
    busy = await create_instance(world, workspace_id=world.other)
    await sync(busy)
    monkeypatch.setattr(rules, "INBOX_PAGE", 1)

    first = (await world.owner.client.get("/me/inbox/routing")).json()
    acme = (
        await world.owner.client.get("/me/inbox/routing", params={"workspace_id": world.acme})
    ).json()

    assert [row["workspace_id"] for row in first["items"]] == [world.other]
    assert ([row["external_id"] for row in acme["items"]], acme["next_cursor"]) == (["1"], None)
    counts = (await world.owner.client.get("/me/inbox/routing/counts")).json()["items"]
    assert sorted((row["workspace_id"], row["count"]) for row in counts) == sorted(
        [(world.acme, 1), (world.other, 2)]
    )


async def test_the_patterns_of_a_page_are_looked_up_at_once(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[_infra(n, f"acme/repo-{n}") for n in range(1, 7)]]))
    connection_id = await create_instance(world)
    await sync(connection_id)
    lookups = []

    def count(_connection, _cursor, statement, *_):
        if "AS value" in statement and "memory_items" in statement:
            lookups.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", count)
    try:
        assert len(await _waiting(world.owner.client, connection_id)) == 6
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", count)
    # One source, one workspace, one field: one lookup for six values.
    assert len(lookups) == 1


async def test_a_suggestion_ignores_case_as_a_rule_does(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[_infra(1, "Acme/Infra"), _infra(2, "acme/infra")]]))
    connection_id = await create_instance(world)
    await sync(connection_id)
    waiting = await _waiting(world.owner.client, connection_id)
    await _file(world.owner.client, waiting["1"], world.secret, 20)

    suggestion = (await _waiting(world.owner.client, connection_id))["2"]["suggestion"]

    assert (suggestion["project_id"], suggestion["count"]) == (world.secret, 1)


async def test_a_suggestion_folds_case_beyond_ascii_as_a_rule_does(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[_infra(1, "acme/Straße"), _infra(2, "ACME/STRASSE")]]))
    connection_id = await create_instance(world)
    await sync(connection_id)
    waiting = await _waiting(world.owner.client, connection_id)
    await _file(world.owner.client, waiting["1"], world.secret, 20)

    suggestion = (await _waiting(world.owner.client, connection_id))["2"]["suggestion"]

    assert (suggestion["project_id"], suggestion["count"]) == (world.secret, 1)


async def test_no_rule_is_suggested_when_what_it_would_take_goes_to_different_places(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(
        monkeypatch,
        Scenario(
            pages=[
                [
                    item(1, metadata={"repository": "acme/infra"}),
                    item(2, metadata={"channel": "ops"}),
                    item(3, metadata={"repository": "acme/infra", "channel": "OPS"}),
                    item(4, metadata={"channel": "ops"}),
                ]
            ]
        ),
    )
    connection_id = await create_instance(world)
    await sync(connection_id)
    waiting = await _waiting(world.owner.client, connection_id)
    await _file(world.owner.client, waiting["1"], world.secret, 20)
    await _file(world.owner.client, waiting["2"], world.general, 10)

    suggested = (
        await world.owner.client.get(f"/connections/{connection_id}/routing-rules/suggestions")
    ).json()

    # "Channel is ops" would also take 3, which its repository sends to Secret.
    assert [(found["conditions"]["fields"], found["waiting"]) for found in suggested] == [
        ({"repository": ["acme/infra"]}, 1)
    ]


async def test_a_rule_is_suggested_from_everything_that_waits_not_the_newest_alone(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[_infra(n) for n in range(1, 6)]]))
    connection_id = await create_instance(world)
    await sync(connection_id)
    waiting = await _waiting(world.owner.client, connection_id)
    await _file(world.owner.client, waiting["1"], world.secret, 20)
    # The oldest of what waits may only be filed at the top level.
    oldest = await db.scalar(
        select(UnroutedItem.id).order_by(UnroutedItem.created_at, UnroutedItem.id).limit(1)
    )
    await db.execute(
        update(UnroutedItem).where(UnroutedItem.id == oldest).values(min_level_rank=30)
    )
    await db.commit()
    # Fewer listed at once than wait.
    monkeypatch.setattr(rules, "MAX_WAITING", 2)

    suggested = (
        await world.owner.client.get(f"/connections/{connection_id}/routing-rules/suggestions")
    ).json()

    assert [(found["waiting"], found["suggestion"]["level_rank"]) for found in suggested] == [
        (4, 30)
    ]


async def test_a_rule_is_suggested_only_for_what_no_rule_tried_before_takes(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[_infra(1), _infra(2), _infra(3)]]))
    connection_id = await create_instance(world)
    await sync(connection_id)
    url = f"/connections/{connection_id}/routing-rules/suggestions"
    waiting = await _waiting(world.owner.client, connection_id)
    await _file(world.owner.client, waiting["1"], world.secret, 20)
    # A rule on the repository and a label takes none of what waits: no label.
    await add_rule(
        world.owner,
        connection_id,
        conditions={"fields": {"repository": ["acme/infra"]}, "labels": ["ops"]},
        project_id=world.general,
    )

    suggested = (await world.owner.client.get(url)).json()
    assert [(found["conditions"]["fields"], found["waiting"]) for found in suggested] == [
        ({"repository": ["acme/infra"]}, 2)
    ]

    # A rule that takes everything, tried first, leaves nothing for a new one.
    catch_all = await add_rule(world.owner, connection_id, project_id=world.general)
    await set_state(db, catch_all, RouteState.PAUSED)
    assert (await world.owner.client.get(url)).json() == []


async def test_rule_suggestions_match_each_item_only_against_the_values_it_holds(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    filed = [_infra(n, f"acme/repo-{n}") for n in range(1, 7)]
    open_ = [_infra(n + 6, f"acme/repo-{n}") for n in range(1, 7)]
    install(monkeypatch, Scenario(pages=[[*filed, *open_, _infra(13, "ACME/REPO-1")]]))
    connection_id = await create_instance(world)
    await sync(connection_id)
    waiting = await _waiting(world.owner.client, connection_id)
    for n in range(1, 7):
        await _file(world.owner.client, waiting[str(n)], world.secret, 20)
    calls = 0
    matches = Matcher.matches

    def counted(self, source):
        nonlocal calls
        calls += 1
        return matches(self, source)

    monkeypatch.setattr(Matcher, "matches", counted)

    suggested = (
        await world.owner.client.get(f"/connections/{connection_id}/routing-rules/suggestions")
    ).json()

    # No rule to try first, and no candidate tried against every item.
    assert calls == 0
    # Both spellings of repo-1 are taken by its rule, which ignores case.
    [value] = suggested[0]["conditions"]["fields"]["repository"]
    assert (value.casefold(), suggested[0]["waiting"]) == ("acme/repo-1", 2)
    assert len(suggested) == 5
    assert {found["suggestion"]["project_id"] for found in suggested} == {world.secret}
