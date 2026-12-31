"""What an import keeps for who is not here yet, and the link of an invitation that opens it."""

import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from syna.atlassian_import.models import AtlassianReader
from syna.audiences import service as audiences
from syna.permissions import Role

from .conftest import PASSWORD, Actor, Api, World
from .test_duties import invited, keeper  # noqa: F401
from .test_switches import refusal

ABSENT = "absent@example.com"
NEEDS_ADMIN = (403, "duty.needs_admin")


async def _await(db: AsyncSession, world: World, project_id: str, **what) -> None:
    db.add(
        AtlassianReader(
            workspace_id=uuid.UUID(world.acme),
            project_id=uuid.UUID(project_id),
            email=ABSENT,
            **what,
        )
    )
    await db.commit()


async def test_who_looks_after_people_makes_no_link_to_a_page_kept_from_them(
    api: Api,
    world: World,
    db: AsyncSession,
    keeper: Actor,  # noqa: F811
) -> None:
    mine = (await invited(world, keeper, ABSENT, role="editor")).json()
    kept = await audiences.create_audience(
        db, uuid.UUID(world.acme), {world.viewer.id}, page_owner_id=None
    )
    await _await(db, world, world.general, audience_id=kept.id)

    # Neither a new one, nor the one they had, nor the same again.
    assert refusal(await invited(world, keeper, ABSENT, role="editor")) == NEEDS_ADMIN
    renewed = await keeper.client.post(f"/workspaces/{world.acme}/invites/{mine['id']}/regenerate")
    assert refusal(renewed) == NEEDS_ADMIN
    client = api.client()
    joining = {"name": "Not them", "password": PASSWORD}
    used = await client.post(f"/auth/invites/{mine['token']}/accept", json=joining)
    assert used.status_code == 404
    assert (await invited(world, keeper, "other@example.com")).is_success

    # An admin invites them, and what waited is theirs.
    again = await invited(world, world.admin, ABSENT, role="editor")
    accepted = await client.post(f"/auth/invites/{again.json()['token']}/accept", json=joining)
    assert accepted.status_code == 200, accepted.text
    members = await audiences.list_audience_members(db, kept.id)
    assert uuid.UUID(accepted.json()["user"]["id"]) in members


@pytest.mark.parametrize(("role", "stopped"), [(Role.ADMIN, True), (Role.VIEWER, False)])
async def test_a_project_they_have_no_less_of_stops_no_invitation(
    world: World,
    db: AsyncSession,
    keeper: Actor,  # noqa: F811
    role: Role,
    stopped: bool,
) -> None:
    await _await(db, world, world.general, role=role)
    answer = await invited(world, keeper, ABSENT)
    assert (refusal(answer) == NEEDS_ADMIN) if stopped else answer.is_success, answer.text


async def test_a_project_they_do_not_open_stops_it(
    world: World,
    db: AsyncSession,
    keeper: Actor,  # noqa: F811
) -> None:
    await _await(db, world, world.secret, role=Role.VIEWER)
    assert refusal(await invited(world, keeper, ABSENT)) == NEEDS_ADMIN
