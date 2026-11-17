"""The knowledge tools of one project: its review inbox count and the rules that apply to it.

A project the caller cannot reach answers like a project that does not exist,
and without a project every answer is the one of the whole workspace.
"""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from .automation_support import create_rule, only_defaults
from .conftest import Actor, World
from .test_memory_api import extracted, imported, queue_reviews

MANUAL = {"type": "manual"}
SUMMARISE = {"type": "summarise"}


async def review_count(actor: Actor, **params) -> int:
    response = await actor.client.get("/memory/review/count", params=params)
    assert response.status_code == 200, response.text
    return response.json()["count"]


async def review_titles(actor: Actor, **params) -> set[str]:
    response = await actor.client.get("/memory/review", params=params)
    assert response.status_code == 200, response.text
    return {
        entry["item"]["excerpt"] or entry["item"]["title"] for entry in response.json()["items"]
    }


# --- Review inbox ----------------------------------------------------------------


async def test_review_count_and_inbox_follow_the_project(db: AsyncSession, world: World) -> None:
    await queue_reviews(world, world.general)
    await queue_reviews(world, world.secret)
    general_source = await imported(db, world.general, "general-1", level_rank=0)
    secret_source = await imported(db, world.secret, "secret-1", level_rank=0)
    await extracted(db, "Pending in general", general_source)
    await extracted(db, "Pending in secret", secret_source)

    # Without a project: the whole workspace, as before.
    assert await review_count(world.owner, workspace_id=world.acme) == 2
    assert await review_titles(world.owner, workspace_id=world.acme) == {
        "Pending in general",
        "Pending in secret",
    }
    assert await review_count(world.editor, workspace_id=world.acme) == 1
    # One project: only what waits there.
    assert await review_count(world.owner, project_id=world.general) == 1
    assert await review_titles(world.owner, project_id=world.general) == {"Pending in general"}
    assert await review_count(world.owner, project_id=world.secret) == 1
    assert await review_titles(world.owner, project_id=world.secret) == {"Pending in secret"}
    # A project out of reach answers like one that does not exist.
    missing = str(uuid.uuid4())
    assert await review_count(world.editor, project_id=world.secret) == 0
    assert await review_count(world.editor, project_id=missing) == 0
    assert await review_titles(world.editor, project_id=world.secret) == set()
    assert await review_count(world.outsider, project_id=world.general) == 0
    # Readers review nothing, in the workspace or in a project.
    assert await review_count(world.viewer, workspace_id=world.acme) == 0
    assert await review_count(world.viewer, project_id=world.general) == 0


async def test_review_count_never_counts_what_the_inbox_hides(
    db: AsyncSession, world: World
) -> None:
    await queue_reviews(world, world.general)
    low = await imported(db, world.general, "low", level_rank=0)
    high = await imported(db, world.general, "high", level_rank=20)
    await extracted(db, "Pending on a low source", low)
    await extracted(db, "Pending on a high source", high, level_rank=20)
    reported = await imported(db, world.general, "reported", level_rank=20)
    response = await world.owner.client.post(
        f"/memory/items/{reported.id}/reports", json={"reason": "wrong"}
    )
    assert response.status_code == 201, response.text

    for actor in (world.owner, world.admin, world.editor, world.viewer, world.outsider):
        for params in (
            {"workspace_id": world.acme},
            {"project_id": world.general},
            {},
        ):
            assert await review_count(actor, **params) == len(
                await review_titles(actor, **params)
            ), (actor.email, params)
    assert await review_count(world.editor, project_id=world.general) == 1
    assert await review_count(world.admin, project_id=world.general) == 3


async def test_review_count_needs_a_session(anonymous) -> None:
    assert (await anonymous.get("/memory/review/count")).status_code == 401


# --- Automations ---------------------------------------------------------------------


async def rule_names(actor: Actor, workspace_id: str, **params) -> set[str]:
    response = await actor.client.get(f"/workspaces/{workspace_id}/automation-rules", params=params)
    assert response.status_code == 200, response.text
    return {rule["name"] for rule in response.json()}


async def overview_names(actor: Actor, workspace_id: str, **params) -> set[str]:
    response = await actor.client.get(
        f"/workspaces/{workspace_id}/automation-overview", params=params
    )
    assert response.status_code == 200, response.text
    return {rule["name"] for rule in response.json()["rules"]}


async def four_rules(world: World) -> None:
    await only_defaults(world.acme)
    await create_rule(world.admin, world.acme, name="Everywhere", trigger=MANUAL, action=SUMMARISE)
    await create_rule(
        world.admin,
        world.acme,
        name="Only in secret",
        trigger=MANUAL,
        conditions={"project_ids": [world.secret]},
        action=SUMMARISE,
    )
    await create_rule(
        world.editor,
        world.acme,
        name="General",
        project_id=world.general,
        trigger=MANUAL,
        action=SUMMARISE,
    )
    await create_rule(
        world.admin,
        world.acme,
        name="Secret",
        project_id=world.secret,
        trigger=MANUAL,
        action=SUMMARISE,
    )


async def test_rules_of_a_project_are_its_own_and_the_workspace_rules_that_run_there(
    world: World,
) -> None:
    await four_rules(world)
    custom = {"Everywhere", "Only in secret", "General", "Secret"}

    general = await rule_names(world.editor, world.acme, project_id=world.general)
    assert {"Everywhere", "General"} <= general
    assert not {"Only in secret", "Secret"} & general
    secret = await rule_names(world.admin, world.acme, project_id=world.secret)
    assert {"Everywhere", "Only in secret", "Secret"} <= secret
    assert "General" not in secret
    # The overview lists the same rules as the list.
    assert await overview_names(world.editor, world.acme, project_id=world.general) == general
    assert await overview_names(world.admin, world.acme, project_id=world.secret) == secret
    # Without a project: everything the caller could see before.
    assert custom <= await rule_names(world.admin, world.acme)
    assert await rule_names(world.editor, world.acme) & custom == {
        "Everywhere",
        "Only in secret",
        "General",
    }
    assert await overview_names(world.admin, world.acme) == await rule_names(
        world.admin, world.acme
    )


async def test_rules_of_a_project_out_of_reach_are_not_found(world: World) -> None:
    await four_rules(world)
    missing = str(uuid.uuid4())
    answers = []
    for actor, workspace_id, project_id in (
        (world.editor, world.acme, world.secret),
        (world.editor, world.acme, missing),
        (world.admin, world.acme, world.other_general),
        (world.outsider, world.acme, world.general),
    ):
        for path in ("automation-rules", "automation-overview"):
            response = await actor.client.get(
                f"/workspaces/{workspace_id}/{path}", params={"project_id": project_id}
            )
            assert response.status_code == 404, (actor.email, path, response.text)
            answers.append(response.json()["code"])
    # The project the caller cannot reach answers like one that does not exist.
    assert answers[:4] == ["project.not_found"] * 4
    # A workspace the caller is not in stays the workspace that does not exist.
    assert answers[6:] == ["workspace.not_found"] * 2


async def test_a_reader_sees_the_rules_of_a_project_without_changing_them(
    world: World,
) -> None:
    await four_rules(world)
    response = await world.viewer.client.get(
        f"/workspaces/{world.acme}/automation-rules", params={"project_id": world.general}
    )
    assert response.status_code == 200, response.text
    seen = {rule["name"]: rule["can_edit"] for rule in response.json()}
    assert seen["General"] is False
    assert seen["Everywhere"] is False
    assert "Secret" not in seen
