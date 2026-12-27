"""Workspaces, members, levels, projects and project members."""

import asyncio
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.auth.models import User
from syna.db import SessionLocal
from syna.permissions import UNLIMITED_CLEARANCE, Role
from syna.workspaces import invites
from syna.workspaces import service as workspaces_service
from syna.workspaces.models import (
    FactReviewMode,
    Invite,
    ProjectVisibility,
    WorkspaceKind,
    WorkspaceMember,
)

from .conftest import Actor, Api, World, wait_until_blocked

DEFAULT_LEVELS = [("Public", 0), ("Internal", 10), ("Restricted", 20), ("Confidential", 30)]


async def member(actor: Actor, workspace_id: str, user: Actor) -> dict:
    members = (await actor.client.get(f"/workspaces/{workspace_id}/members")).json()
    return next(m for m in members if m["user_id"] == str(user.id))


# --- Workspaces -------------------------------------------------------------


async def test_new_workspace_has_default_levels_and_general_project(api: Api) -> None:
    owner = await api.setup()

    created = await owner.client.post("/workspaces", json={"name": "Acme Corp"})

    assert created.status_code == 201
    acme = created.json()
    assert (acme["name"], acme["slug"], acme["kind"]) == ("Acme Corp", "acme-corp", "company")
    assert (acme["role"], acme["clearance_rank"]) == ("owner", UNLIMITED_CLEARANCE)

    levels = (await owner.client.get(f"/workspaces/{acme['id']}/levels")).json()
    assert [(level["name"], level["rank"]) for level in levels] == DEFAULT_LEVELS

    [general] = (await owner.client.get(f"/workspaces/{acme['id']}/projects")).json()
    assert (general["name"], general["slug"], general["is_default"]) == ("General", "general", True)
    assert (general["visibility"], general["fact_review_mode"]) == ("workspace", "auto")
    assert general["role"] == "owner"

    [creator] = (await owner.client.get(f"/workspaces/{acme['id']}/members")).json()
    assert (creator["user_id"], creator["role"]) == (str(owner.id), "owner")


async def test_new_workspace_enables_all_page_display_defaults(api: Api) -> None:
    owner = await api.setup()
    workspace = await api.create_workspace(owner, "Acme")
    assert workspace["page_display"] == {
        "full_width": True,
        "show_subpages": True,
        "show_backlinks": True,
        "page_layout": None,
    }


async def test_every_user_gets_a_personal_workspace(api: Api, world: World) -> None:
    for actor in (world.owner, world.editor, world.outsider):
        workspaces = (await actor.client.get("/workspaces")).json()
        [personal] = [w for w in workspaces if w["kind"] == "personal"]
        assert personal["role"] == "owner"

        levels = (await actor.client.get(f"/workspaces/{personal['id']}/levels")).json()
        assert [(level["name"], level["rank"]) for level in levels] == DEFAULT_LEVELS
        general = await api.default_project(actor, personal["id"])
        assert general["name"] == "General"
        [only_member] = (await actor.client.get(f"/workspaces/{personal['id']}/members")).json()
        assert only_member["user_id"] == str(actor.id)


async def test_workspace_slugs_are_unique(api: Api) -> None:
    owner = await api.setup()

    first = await api.create_workspace(owner, "Acme")
    second = await api.create_workspace(owner, "Acme")
    explicit = await owner.client.post("/workspaces", json={"name": "Acme", "slug": "acme"})
    invalid = await owner.client.post("/workspaces", json={"name": "Acme", "slug": "Not A Slug"})

    assert first["slug"] == "acme"
    assert second["slug"].startswith("acme-")
    assert second["slug"] != first["slug"]
    assert explicit.status_code == 409
    assert invalid.status_code == 422


async def test_workspaces_are_listed_and_read_only_by_their_members(
    anonymous: AsyncClient, world: World
) -> None:
    listed = (await world.outsider.client.get("/workspaces")).json()

    assert world.acme not in {workspace["id"] for workspace in listed}
    assert world.other in {workspace["id"] for workspace in listed}
    assert (await world.outsider.client.get(f"/workspaces/{world.acme}")).status_code == 404
    assert (await world.outsider.client.get(f"/workspaces/{world.acme}/members")).status_code == 404
    assert (await world.outsider.client.get(f"/workspaces/{world.acme}/levels")).status_code == 404
    assert (await anonymous.get("/workspaces")).status_code == 401
    assert (await anonymous.get(f"/workspaces/{world.acme}")).status_code == 401

    viewed = await world.viewer.client.get(f"/workspaces/{world.acme}")
    assert (viewed.json()["role"], viewed.json()["clearance_rank"]) == ("viewer", 0)


async def test_update_workspace(world: World) -> None:
    url = f"/workspaces/{world.acme}"

    renamed = await world.admin.client.patch(url, json={"name": "Acme Inc", "slug": "acme-inc"})
    assert renamed.status_code == 200
    assert (renamed.json()["name"], renamed.json()["slug"]) == ("Acme Inc", "acme-inc")
    assert (renamed.json()["role"], renamed.json()["clearance_rank"]) == ("admin", 20)

    assert (await world.owner.client.patch(url, json={"slug": "other"})).status_code == 409
    assert (await world.editor.client.patch(url, json={"name": "Mine"})).status_code == 403
    assert (await world.viewer.client.patch(url, json={"name": "Mine"})).status_code == 403
    assert (await world.outsider.client.patch(url, json={"name": "Mine"})).status_code == 404


# --- Members ----------------------------------------------------------------


async def test_members_are_visible_to_every_member(world: World) -> None:
    members = (await world.viewer.client.get(f"/workspaces/{world.acme}/members")).json()

    summary = {m["email"]: (m["role"], m["clearance_rank"]) for m in members}
    assert summary == {
        "owner@example.com": ("owner", UNLIMITED_CLEARANCE),
        "admin@example.com": ("admin", 20),
        "editor@example.com": ("editor", 10),
        "viewer@example.com": ("viewer", 0),
    }


async def test_editors_and_viewers_cannot_manage_the_workspace(world: World) -> None:
    acme = f"/workspaces/{world.acme}"
    level_id = (await world.owner.client.get(f"{acme}/levels")).json()[0]["id"]

    for actor in (world.editor, world.viewer):
        client = actor.client
        attempts = [
            client.patch(acme, json={"name": "Mine"}),
            client.patch(f"{acme}/members/{world.viewer.id}", json={"role": "admin"}),
            client.patch(f"{acme}/members/{actor.id}", json={"clearance_rank": 30}),
            client.delete(f"{acme}/members/{world.admin.id}"),
            client.post(f"{acme}/levels", json={"name": "X", "rank": 5, "color": "#ffffff"}),
            client.patch(f"{acme}/levels/{level_id}", json={"name": "X"}),
            client.post(f"{acme}/projects", json={"name": "P", "default_level_rank": 0}),
            client.patch(f"/projects/{world.general}", json={"name": "Mine"}),
            client.post(f"/projects/{world.general}/members", json={"user_id": str(actor.id)}),
        ]
        for attempt in attempts:
            response = await attempt
            assert response.status_code == 403, response.request


async def test_admin_manages_members_within_their_own_clearance(world: World) -> None:
    url = f"/workspaces/{world.acme}/members/{world.viewer.id}"
    admin = world.admin.client

    promoted = await admin.patch(url, json={"role": "editor", "clearance_rank": 20})
    assert promoted.status_code == 200
    assert (promoted.json()["role"], promoted.json()["clearance_rank"]) == ("editor", 20)

    # Only an owner makes somebody an admin.
    assert (await admin.patch(url, json={"role": "admin"})).status_code == 403
    assert (await admin.patch(url, json={"clearance_rank": 30})).status_code == 403
    assert (await admin.patch(url, json={"role": "owner"})).status_code == 403
    # Not even for themselves.
    own = f"/workspaces/{world.acme}/members/{world.admin.id}"
    assert (await admin.patch(own, json={"clearance_rank": 30})).status_code == 403
    assert (await admin.patch(own, json={"role": "owner"})).status_code == 403

    unchanged = await member(world.owner, world.acme, world.viewer)
    assert (unchanged["role"], unchanged["clearance_rank"]) == ("editor", 20)


async def test_admin_cannot_modify_or_remove_an_owner(world: World) -> None:
    url = f"/workspaces/{world.acme}/members/{world.owner.id}"

    assert (await world.admin.client.patch(url, json={"role": "viewer"})).status_code == 403
    assert (await world.admin.client.patch(url, json={"clearance_rank": 0})).status_code == 403
    assert (await world.admin.client.delete(url)).status_code == 403

    owner = await member(world.owner, world.acme, world.owner)
    assert owner["role"] == "owner"


async def test_owner_grants_any_role_and_clearance(world: World) -> None:
    url = f"/workspaces/{world.acme}/members/{world.viewer.id}"

    raised = await world.owner.client.patch(url, json={"role": "admin", "clearance_rank": 30})
    assert raised.status_code == 200
    assert (raised.json()["role"], raised.json()["clearance_rank"]) == ("admin", 30)

    co_owner = await world.owner.client.patch(url, json={"role": "owner"})
    assert co_owner.status_code == 200
    assert co_owner.json()["clearance_rank"] == UNLIMITED_CLEARANCE


async def test_clearance_must_be_an_existing_level(world: World) -> None:
    url = f"/workspaces/{world.acme}/members/{world.viewer.id}"

    assert (await world.owner.client.patch(url, json={"clearance_rank": 15})).status_code == 422
    assert (await member(world.owner, world.acme, world.viewer))["clearance_rank"] == 0


async def test_last_owner_cannot_be_demoted_or_removed(world: World) -> None:
    owner_url = f"/workspaces/{world.acme}/members/{world.owner.id}"
    admin_url = f"/workspaces/{world.acme}/members/{world.admin.id}"
    owner = world.owner.client

    assert (await owner.patch(owner_url, json={"role": "admin"})).status_code == 409
    assert (await owner.delete(owner_url)).status_code == 409
    assert (await member(world.owner, world.acme, world.owner))["role"] == "owner"

    # With a second owner, the first one can step down and is then a regular admin.
    assert (await owner.patch(admin_url, json={"role": "owner"})).status_code == 200
    stepped_down = await owner.patch(owner_url, json={"role": "admin", "clearance_rank": 10})
    assert stepped_down.status_code == 200
    assert (stepped_down.json()["role"], stepped_down.json()["clearance_rank"]) == ("admin", 10)
    assert (await owner.patch(admin_url, json={"role": "admin"})).status_code == 403

    # The remaining owner is the last one again.
    assert (await world.admin.client.delete(admin_url)).status_code == 409
    assert (await world.admin.client.delete(owner_url)).status_code == 204


async def test_owner_of_a_personal_workspace_cannot_leave_it(api: Api) -> None:
    owner = await api.setup()
    [personal] = (await owner.client.get("/workspaces")).json()

    left = await owner.client.delete(f"/workspaces/{personal['id']}/members/{owner.id}")

    assert left.status_code == 409


async def test_remove_member_and_leave(world: World) -> None:
    acme = f"/workspaces/{world.acme}"

    assert (
        await world.editor.client.delete(f"{acme}/members/{world.viewer.id}")
    ).status_code == 403
    assert (await world.admin.client.delete(f"{acme}/members/{world.viewer.id}")).status_code == 204
    assert (await world.viewer.client.get(acme)).status_code == 404
    assert (await world.admin.client.delete(f"{acme}/members/{world.viewer.id}")).status_code == 404
    assert (
        await world.admin.client.delete(f"{acme}/members/{world.outsider.id}")
    ).status_code == 404

    # Anyone can leave.
    assert (
        await world.editor.client.delete(f"{acme}/members/{world.editor.id}")
    ).status_code == 204
    assert (await world.editor.client.get(acme)).status_code == 404
    remaining = (await world.owner.client.get(f"{acme}/members")).json()
    assert {m["email"] for m in remaining} == {"owner@example.com", "admin@example.com"}


# --- Levels -----------------------------------------------------------------


async def test_levels_can_be_added_renamed_and_recolored_but_keep_their_rank(world: World) -> None:
    url = f"/workspaces/{world.acme}/levels"
    admin = world.admin.client

    created = await admin.post(url, json={"name": "Secret", "rank": 40, "color": "#111111"})
    assert created.status_code == 201
    level = created.json()
    assert (level["name"], level["rank"], level["color"]) == ("Secret", 40, "#111111")

    updated = await admin.patch(
        f"{url}/{level['id']}", json={"name": "Top secret", "color": "#222222", "rank": 5}
    )
    assert updated.status_code == 200
    assert updated.json() == {**level, "name": "Top secret", "color": "#222222"}

    levels = (await world.viewer.client.get(url)).json()
    assert [(item["name"], item["rank"]) for item in levels] == [
        *DEFAULT_LEVELS,
        ("Top secret", 40),
    ]


async def test_level_rank_and_name_are_unique_in_a_workspace(world: World) -> None:
    url = f"/workspaces/{world.acme}/levels"
    owner = world.owner.client
    levels = (await owner.get(url)).json()

    same_rank = await owner.post(url, json={"name": "Other", "rank": 10, "color": "#111111"})
    same_name = await owner.post(url, json={"name": "Public", "rank": 5, "color": "#111111"})
    renamed = await owner.patch(f"{url}/{levels[0]['id']}", json={"name": "Internal"})
    assert same_rank.status_code == same_name.status_code == renamed.status_code == 409

    # Another workspace has its own list.
    other = f"/workspaces/{world.other}/levels"
    created = await owner.post(other, json={"name": "Extra", "rank": 5, "color": "#111111"})
    assert created.status_code == 201
    assert len((await owner.get(url)).json()) == 4
    foreign = await owner.patch(f"{url}/{created.json()['id']}", json={"name": "Hijacked"})
    assert foreign.status_code == 404


async def test_level_input_is_validated(world: World) -> None:
    url = f"/workspaces/{world.acme}/levels"
    valid = {"name": "Extra", "rank": 5, "color": "#111111"}

    for invalid in ({"color": "red"}, {"rank": -1}, {"rank": UNLIMITED_CLEARANCE}, {"name": " "}):
        response = await world.owner.client.post(url, json={**valid, **invalid})
        assert response.status_code == 422, invalid


# --- Projects ---------------------------------------------------------------


async def test_admin_creates_and_updates_projects(world: World) -> None:
    admin = world.admin.client

    created = await admin.post(
        f"/workspaces/{world.acme}/projects",
        json={"name": "Road Map", "default_level_rank": 20, "visibility": "private"},
    )
    assert created.status_code == 201
    project = created.json()
    assert (project["name"], project["slug"]) == ("Road Map", "road-map")
    assert (project["visibility"], project["default_level_rank"]) == ("private", 20)
    assert (project["fact_review_mode"], project["is_default"]) == ("auto", False)
    assert (project["workspace_id"], project["role"]) == (world.acme, "admin")

    updated = await admin.patch(
        f"/projects/{project['id']}",
        json={
            "name": "Roadmap",
            "visibility": "workspace",
            "default_level_rank": 0,
            "fact_review_mode": "queue",
            "confirm_widening": True,
        },
    )
    assert updated.status_code == 200
    assert updated.json() == {
        **project,
        "name": "Roadmap",
        "visibility": "workspace",
        "default_level_rank": 0,
        "fact_review_mode": "queue",
        "applied": True,
        "visibility_change": {
            "from_visibility": "private",
            "to_visibility": "workspace",
            "gained_total": 2,
            "gained_access": [
                {"role": "editor", "clearance_rank": 10, "count": 1},
                {"role": "viewer", "clearance_rank": 0, "count": 1},
            ],
        },
    }
    assert (await world.viewer.client.get(f"/projects/{project['id']}")).json()["role"] == "viewer"


async def test_personal_workspace_owner_can_update_project_settings(api: Api, world: World) -> None:
    owner = world.editor
    [personal] = [
        workspace
        for workspace in (await owner.client.get("/workspaces")).json()
        if workspace["kind"] == "personal"
    ]
    project = await api.default_project(owner, personal["id"])
    url = f"/projects/{project['id']}"
    changes = {
        "name": "Research notes",
        "icon": "📚",
        "default_level_rank": 20,
        "fact_review_mode": "queue",
    }

    refused = await world.owner.client.patch(url, json=changes)
    assert refused.status_code == 404
    updated = await owner.client.patch(url, json=changes)
    assert updated.status_code == 200
    assert updated.json()["role"] == "owner"
    assert updated.json()["visibility_change"] is None

    saved = (await owner.client.get(url)).json()
    assert saved == {**project, **changes}
    cleared = await owner.client.patch(url, json={"icon": None})
    assert cleared.status_code == 200
    assert cleared.json()["icon"] is None


async def test_widening_a_project_needs_a_preview_and_a_confirmation(
    api: Api, world: World
) -> None:
    url = f"/projects/{world.secret}"
    gained = {
        "from_visibility": "private",
        "to_visibility": "workspace",
        "gained_total": 2,
        "gained_access": [
            {"role": "editor", "clearance_rank": 10, "count": 1},
            {"role": "viewer", "clearance_rank": 0, "count": 1},
        ],
    }

    refused = await world.admin.client.patch(url, json={"visibility": "workspace"})
    assert refused.status_code == 409
    assert refused.json()["code"] == "project.widening_confirmation_required"
    assert refused.json()["params"] == {"visibility_change": gained}
    assert (await world.editor.client.get(url)).status_code == 404

    preview = await world.admin.client.patch(url, json={"visibility": "workspace", "dry_run": True})
    assert preview.status_code == 200
    assert (preview.json()["applied"], preview.json()["visibility"]) == (False, "private")
    assert preview.json()["visibility_change"] == gained
    assert (await world.editor.client.get(url)).status_code == 404
    assert await api.audit(world.owner, world.acme, action="project.change_visibility") == []

    applied = await world.admin.client.patch(
        url, json={"visibility": "workspace", "confirm_widening": True}
    )
    assert applied.status_code == 200, applied.text
    assert (applied.json()["applied"], applied.json()["visibility"]) == (True, "workspace")
    assert (await world.editor.client.get(url)).status_code == 200
    [event] = await api.audit(world.owner, world.acme, action="project.change_visibility")
    assert event["metadata"]["gained_access"] == 2
    assert event["metadata"]["gained_by_role_and_clearance"] == gained["gained_access"]

    # Narrowing needs no confirmation.
    narrowed = await world.admin.client.patch(url, json={"visibility": "private"})
    assert narrowed.status_code == 200, narrowed.text
    assert narrowed.json()["visibility_change"]["gained_total"] == 0
    assert (await world.editor.client.get(url)).status_code == 404

    # Widening is confirmed even when nobody is there yet to gain access.
    for member in (world.editor, world.viewer):
        removed = await world.owner.client.delete(f"/workspaces/{world.acme}/members/{member.id}")
        assert removed.status_code == 204
    empty = await world.admin.client.patch(url, json={"visibility": "workspace"})
    assert empty.status_code == 409
    assert empty.json()["params"]["visibility_change"]["gained_total"] == 0


async def test_project_slug_is_unique_per_workspace(api: Api, world: World) -> None:
    first = await api.create_project(world.owner, world.acme, "Docs")
    second = await api.create_project(world.owner, world.acme, "Docs")
    elsewhere = await api.create_project(world.owner, world.other, "Docs")
    explicit = await world.owner.client.post(
        f"/workspaces/{world.acme}/projects",
        json={"name": "Docs", "slug": "docs", "default_level_rank": 0},
    )

    assert first["slug"] == elsewhere["slug"] == "docs"
    assert second["slug"].startswith("docs-")
    assert explicit.status_code == 409


async def test_nobody_assigns_a_project_level_above_their_clearance(world: World) -> None:
    """The admin has clearance 20."""
    admin = world.admin.client
    url = f"/workspaces/{world.acme}/projects"

    above = await admin.post(url, json={"name": "Vault", "default_level_rank": 30})
    assert above.status_code == 403
    raised = await admin.patch(f"/projects/{world.general}", json={"default_level_rank": 30})
    assert raised.status_code == 403
    assert (await admin.get(f"/projects/{world.general}")).json()["default_level_rank"] == 10

    at_own_level = await admin.post(url, json={"name": "Vault", "default_level_rank": 20})
    assert at_own_level.status_code == 201
    by_owner = await world.owner.client.patch(
        f"/projects/{world.general}", json={"default_level_rank": 30}
    )
    assert by_owner.status_code == 200


async def test_project_level_must_exist(world: World) -> None:
    owner = world.owner.client

    created = await owner.post(
        f"/workspaces/{world.acme}/projects", json={"name": "P", "default_level_rank": 15}
    )
    updated = await owner.patch(f"/projects/{world.general}", json={"default_level_rank": 15})

    assert created.status_code == updated.status_code == 422


# --- Project members --------------------------------------------------------


async def test_project_members_are_managed_by_project_admins(world: World) -> None:
    url = f"/projects/{world.secret}/members"
    admin = world.admin.client

    added = await admin.post(url, json={"user_id": str(world.editor.id)})
    assert added.status_code == 201
    assert added.json() == {
        "user_id": str(world.editor.id),
        "email": "editor@example.com",
        "name": "Editor",
        "role": None,
        "all_projects": True,
        "by_hand": True,
        "ends_on": None,
        "groups": [],
    }
    assert (await admin.post(url, json={"user_id": str(world.editor.id)})).status_code == 409

    changed = await admin.patch(f"{url}/{world.editor.id}", json={"role": "viewer"})
    assert changed.status_code == 200
    assert changed.json()["role"] == "viewer"
    assert (await world.editor.client.get(f"/projects/{world.secret}")).json()["role"] == "viewer"
    # A member sees who else is in, but does not manage.
    assert [m["user_id"] for m in (await world.editor.client.get(url)).json()] == [
        str(world.editor.id)
    ]
    assert (
        await world.editor.client.post(url, json={"user_id": str(world.viewer.id)})
    ).status_code == 403

    reset = await admin.patch(f"{url}/{world.editor.id}", json={"role": None})
    assert reset.json()["role"] is None
    assert (await world.editor.client.get(f"/projects/{world.secret}")).json()["role"] == "editor"

    assert (await admin.delete(f"{url}/{world.editor.id}")).status_code == 204
    assert (await admin.delete(f"{url}/{world.editor.id}")).status_code == 404
    assert (await admin.get(url)).json() == []


async def test_project_member_must_belong_to_the_workspace(world: World) -> None:
    url = f"/projects/{world.secret}/members"

    outsider = await world.owner.client.post(url, json={"user_id": str(world.outsider.id)})
    as_owner = await world.owner.client.post(
        url, json={"user_id": str(world.editor.id), "role": "owner"}
    )

    assert outsider.status_code == 404
    assert as_owner.status_code == 422


# --- Suspending members -----------------------------------------------------


async def test_members_are_suspended_and_reactivated_by_owners_and_admins(world: World) -> None:
    url = f"/workspaces/{world.acme}/members/{world.viewer.id}"

    assert (await world.editor.client.patch(url, json={"status": "suspended"})).status_code == 403
    suspended = await world.admin.client.patch(url, json={"status": "suspended"})
    assert suspended.json()["status"] == "suspended"
    # Still listed as a member, with the role and clearance they will get back.
    listed = await member(world.owner, world.acme, world.viewer)
    assert (listed["status"], listed["role"], listed["clearance_rank"]) == (
        "suspended",
        "viewer",
        0,
    )
    assert listed["account_active"] is True

    assert (await world.viewer.client.patch(url, json={"status": "active"})).status_code == 404
    reactivated = await world.admin.client.patch(url, json={"status": "active"})
    assert reactivated.json()["status"] == "active"
    assert (await world.viewer.client.get(f"/workspaces/{world.acme}")).status_code == 200


async def test_owner_suspension_follows_the_owner_rules(world: World) -> None:
    owner_url = f"/workspaces/{world.acme}/members/{world.owner.id}"
    admin_url = f"/workspaces/{world.acme}/members/{world.admin.id}"

    assert (
        await world.admin.client.patch(owner_url, json={"status": "suspended"})
    ).status_code == 403
    assert (
        await world.owner.client.patch(owner_url, json={"status": "suspended"})
    ).status_code == 409

    # A suspended co-owner cannot act, so the active one is still the last owner.
    await world.owner.client.patch(admin_url, json={"role": "owner"})
    await world.owner.client.patch(admin_url, json={"status": "suspended"})
    assert (await world.owner.client.patch(owner_url, json={"role": "admin"})).status_code == 409
    assert (await world.owner.client.delete(owner_url)).status_code == 409

    await world.owner.client.patch(admin_url, json={"status": "active"})
    assert (
        await world.owner.client.patch(owner_url, json={"status": "suspended"})
    ).status_code == 200
    assert (await world.owner.client.get(f"/workspaces/{world.acme}")).status_code == 404


async def test_co_owner_with_a_deactivated_account_cannot_act(world: World) -> None:
    owner_url = f"/workspaces/{world.acme}/members/{world.owner.id}"
    admin_url = f"/workspaces/{world.acme}/members/{world.admin.id}"
    owner = world.owner.client
    assert (await owner.patch(admin_url, json={"role": "owner"})).status_code == 200
    deactivated = await owner.patch(f"/instance/users/{world.admin.id}", json={"is_active": False})
    assert deactivated.status_code == 200

    # The remaining active owner is the last one able to act.
    assert (await owner.patch(owner_url, json={"role": "admin"})).status_code == 409
    assert (await owner.patch(owner_url, json={"status": "suspended"})).status_code == 409
    assert (await owner.delete(owner_url)).status_code == 409
    assert (await member(world.owner, world.acme, world.owner))["role"] == "owner"


# --- Access overview --------------------------------------------------------


async def test_access_overview_shows_who_reaches_which_project(world: World) -> None:
    await world.owner.client.post(
        f"/projects/{world.secret}/members",
        json={"user_id": str(world.viewer.id), "role": "editor"},
    )
    await world.owner.client.post(
        f"/projects/{world.general}/members",
        json={"user_id": str(world.editor.id), "role": "viewer"},
    )

    response = await world.admin.client.get(f"/workspaces/{world.acme}/access")

    assert response.status_code == 200
    overview = response.json()
    assert [(p["id"], p["visibility"]) for p in overview["projects"]] == [
        (world.general, "workspace"),
        (world.secret, "private"),
    ]
    # What someone was given in a project, apart from what their role in the workspace opens.
    given = {
        (m["email"], grant["project_id"]): (grant["added"], grant["own_role"])
        for m in overview["members"]
        for grant in m["projects"]
    }
    assert given["editor@example.com", world.general] == (True, "viewer")
    assert given["owner@example.com", world.general] == (False, None)
    by_email = {
        m["email"]: (
            m["role"],
            m["clearance_rank"],
            {grant["project_id"]: grant["role"] for grant in m["projects"]},
        )
        for m in overview["members"]
    }
    assert by_email == {
        "owner@example.com": (
            "owner",
            UNLIMITED_CLEARANCE,
            {world.general: "owner", world.secret: "owner"},
        ),
        "admin@example.com": ("admin", 20, {world.general: "admin", world.secret: "admin"}),
        "editor@example.com": ("editor", 10, {world.general: "viewer"}),
        "viewer@example.com": ("viewer", 0, {world.general: "viewer", world.secret: "editor"}),
    }
    # "Who can see this project": read the same data the other way round.
    in_secret = {m["email"] for m in overview["members"] if world.secret in by_email[m["email"]][2]}
    assert in_secret == {"owner@example.com", "admin@example.com", "viewer@example.com"}


async def test_access_overview_shows_members_without_access(world: World) -> None:
    await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}", json={"status": "suspended"}
    )
    await world.owner.client.patch(f"/instance/users/{world.viewer.id}", json={"is_active": False})

    overview = (await world.owner.client.get(f"/workspaces/{world.acme}/access")).json()

    by_email = {m["email"]: m for m in overview["members"]}
    assert by_email["editor@example.com"]["status"] == "suspended"
    assert by_email["editor@example.com"]["projects"] == []
    assert by_email["viewer@example.com"]["account_active"] is False
    assert by_email["viewer@example.com"]["projects"] == []
    assert len(by_email["admin@example.com"]["projects"]) == 2


async def test_access_overview_is_for_owners_and_admins(world: World) -> None:
    url = f"/workspaces/{world.acme}/access"

    assert (await world.editor.client.get(url)).status_code == 403
    assert (await world.viewer.client.get(url)).status_code == 403
    assert (await world.outsider.client.get(url)).status_code == 404


# --- Workspace settings -----------------------------------------------------

# Public links are off by default in a company workspace.
DEFAULT_SHARING = {"public_links": "off", "public_links_show_workspace": False}
DEFAULT_MESSAGING = {
    "link_previews": True,
    "integration_link_previews": False,
    "index_direct_messages": True,
    "guests": "admins",
    "notification_text": "summary",
    "notification_text_limit": "full",
    "custom_emoji": "everyone",
    "calls": "off",
    "call_link_template": None,
    "call_link_hosts": [],
    "call_database_id": None,
}
# As it was before there were settings for them.
DEFAULT_ACTIONS = {
    "create_projects": "admins",
    "export": "everyone",
    "personal_sources": "editors",
    "connect_apps": "everyone",
    "create_agents": "admins",
    "allowed_groups": {},
    "kept": {},
}


async def test_workspace_settings_start_without_an_external_processing_ceiling(
    world: World,
) -> None:
    url = f"/workspaces/{world.acme}/settings"

    assert (await world.owner.client.get(url)).json() == {
        "external_processing_max_rank": None,
        "stale_page_days": 180,
        "require_two_step": False,
        "time_zone": "UTC",
        "who_knows": False,
        "agents_monthly_usd": 5,
        "legal_hold": False,
        "models": {},
        **DEFAULT_SHARING,
        **DEFAULT_MESSAGING,
        **DEFAULT_ACTIONS,
    }
    assert (await world.editor.client.get(url)).status_code == 403
    assert (await world.editor.client.patch(url, json={})).status_code == 403
    assert (await world.outsider.client.get(url)).status_code == 404


async def test_external_processing_ceiling_is_a_level_within_the_clearance_of_who_sets_it(
    world: World,
) -> None:
    """The admin has clearance 20."""
    url = f"/workspaces/{world.acme}/settings"
    admin, owner = world.admin.client, world.owner.client

    lowered = await admin.patch(url, json={"external_processing_max_rank": 20})
    assert lowered.status_code == 200
    assert lowered.json() == {
        "external_processing_max_rank": 20,
        "stale_page_days": 180,
        "require_two_step": False,
        "time_zone": "UTC",
        "who_knows": False,
        "agents_monthly_usd": 5,
        "legal_hold": False,
        "models": {},
        **DEFAULT_SHARING,
        **DEFAULT_MESSAGING,
        **DEFAULT_ACTIONS,
    }
    assert (await admin.patch(url, json={"external_processing_max_rank": 0})).status_code == 200
    # An empty patch changes nothing.
    assert (await admin.patch(url, json={})).json() == {
        "external_processing_max_rank": 0,
        "stale_page_days": 180,
        "require_two_step": False,
        "time_zone": "UTC",
        "who_knows": False,
        "agents_monthly_usd": 5,
        "legal_hold": False,
        "models": {},
        **DEFAULT_SHARING,
        **DEFAULT_MESSAGING,
        **DEFAULT_ACTIONS,
    }

    assert (await admin.patch(url, json={"external_processing_max_rank": 30})).status_code == 403
    assert (await admin.patch(url, json={"external_processing_max_rank": None})).status_code == 403
    assert (await owner.patch(url, json={"external_processing_max_rank": 15})).status_code == 422
    assert (await owner.patch(url, json={"external_processing_max_rank": -1})).status_code == 422
    assert (await owner.get(url)).json() == {
        "external_processing_max_rank": 0,
        "stale_page_days": 180,
        "require_two_step": False,
        "time_zone": "UTC",
        "who_knows": False,
        "agents_monthly_usd": 5,
        "legal_hold": False,
        "models": {},
        **DEFAULT_SHARING,
        **DEFAULT_MESSAGING,
        **DEFAULT_ACTIONS,
    }

    assert (await owner.patch(url, json={"external_processing_max_rank": 30})).status_code == 200
    removed = await owner.patch(url, json={"external_processing_max_rank": None})
    assert removed.json() == {
        "external_processing_max_rank": None,
        "stale_page_days": 180,
        "require_two_step": False,
        "time_zone": "UTC",
        "who_knows": False,
        "agents_monthly_usd": 5,
        "legal_hold": False,
        "models": {},
        **DEFAULT_SHARING,
        **DEFAULT_MESSAGING,
        **DEFAULT_ACTIONS,
    }


RULE_FIELDS = {
    "require_two_step",
    "notification_text_limit",
    "external_processing_max_rank",
    "index_direct_messages",
    "calls",
    "custom_emoji",
    "public_links",
    "guests",
    "who_knows",
    "create_projects",
    "export",
    "personal_sources",
    "connect_apps",
    "create_agents",
    "models",
}


async def test_every_member_reads_the_rules_that_apply_to_them(world: World) -> None:
    settings_url = f"/workspaces/{world.acme}/settings"
    changed = await world.owner.client.patch(
        settings_url,
        json={
            "notification_text_limit": "summary",
            "external_processing_max_rank": 10,
            "calls": "rooms",
            "call_link_template": "https://meet.example.com/{room}",
            "call_link_hosts": ["meet.example.com"],
            "custom_emoji": "admins",
            "stale_page_days": 30,
        },
    )
    assert changed.status_code == 200, changed.text
    url = f"/workspaces/{world.acme}/rules"

    for actor in (world.owner, world.admin, world.editor, world.viewer):
        response = await actor.client.get(url)
        assert response.status_code == 200, response.text
        rules = response.json()
        assert set(rules) == RULE_FIELDS
        assert {key: value for key, value in rules.items() if key != "models"} == {
            "require_two_step": False,
            "notification_text_limit": "summary",
            "external_processing_max_rank": 10,
            "index_direct_messages": True,
            "calls": "rooms",
            "custom_emoji": "admins",
            "public_links": "off",
            "guests": "admins",
            "who_knows": False,
            "create_projects": "admins",
            "export": "everyone",
            "personal_sources": "editors",
            "connect_apps": "everyone",
            "create_agents": "admins",
        }
        assert [slot["slot"] for slot in rules["models"]] == ["chat", "fast", "embedding"]
        for slot in rules["models"]:
            assert set(slot) == {"slot", "configured", "source", "provider", "model"}
        # The call service's address and the admins' own choices stay with the admins.
        assert "meet.example.com" not in response.text

    # Reading is all a member gets: the full settings stay with owners and admins.
    assert (await world.editor.client.get(settings_url)).status_code == 403
    assert (await world.outsider.client.get(url)).status_code == 404


async def test_a_guest_reads_no_rule(api: Api, world: World) -> None:
    from .messaging import create_channel
    from .test_guests import invite_guest

    channel = await create_channel(world.editor, world.general, "partners")
    guest = await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", channel)

    assert (await guest.client.get(f"/workspaces/{world.acme}/rules")).status_code == 403


# --- Managing invites -------------------------------------------------------


async def test_pending_invites_are_listed_and_revoked(
    api: Api, anonymous: AsyncClient, world: World
) -> None:
    url = f"/workspaces/{world.acme}/invites"
    token = await api.invite(
        world.admin, world.acme, "new@example.com", role="viewer", clearance_rank=0
    )

    [pending] = (await world.owner.client.get(url)).json()
    assert pending == {
        "all_projects": True,
        "id": pending["id"],
        "email": "new@example.com",
        "role": "viewer",
        "clearance_rank": 0,
        "projects": [],
        "group_ids": [],
        "is_external": False,
        "conversation_ids": [],
        "invited_by_name": "Admin",
        "created_at": pending["created_at"],
        "expires_at": pending["expires_at"],
    }
    assert (await world.editor.client.get(url)).status_code == 403
    assert (await world.editor.client.delete(f"{url}/{pending['id']}")).status_code == 403

    assert (await world.owner.client.delete(f"{url}/{pending['id']}")).status_code == 204
    assert (await world.owner.client.get(url)).json() == []
    assert (await anonymous.get(f"/auth/invites/{token}")).status_code == 404
    assert (await world.owner.client.delete(f"{url}/{pending['id']}")).status_code == 404


async def test_accepted_invites_are_no_longer_pending(api: Api, world: World) -> None:
    await api.join(world.owner, world.acme, "new@example.com")

    assert (await world.owner.client.get(f"/workspaces/{world.acme}/invites")).json() == []


async def test_inviting_again_replaces_the_pending_invite(
    api: Api, anonymous: AsyncClient, world: World
) -> None:
    first = await api.invite(world.owner, world.acme, "new@example.com", role="viewer")
    second = await api.invite(world.owner, world.acme, "new@example.com", role="editor")

    pending = (await world.owner.client.get(f"/workspaces/{world.acme}/invites")).json()
    assert [(invite["email"], invite["role"]) for invite in pending] == [
        ("new@example.com", "editor")
    ]
    assert (await anonymous.get(f"/auth/invites/{first}")).status_code == 404
    assert (await anonymous.get(f"/auth/invites/{second}")).status_code == 200


async def test_concurrent_invites_of_the_same_email_leave_one_pending(
    db: AsyncSession, world: World
) -> None:
    owner = await permissions.require_workspace_access(
        db, world.owner.principal, uuid.UUID(world.acme)
    )
    await invites.create_invites(
        db, owner, emails=["new@example.com"], role=Role.OWNER, clearance_rank=0, projects=[]
    )

    replacement = asyncio.create_task(
        world.owner.client.post(
            f"/workspaces/{world.acme}/invites",
            json={"email": "new@example.com", "role": "viewer", "clearance_rank": 0},
        )
    )
    await wait_until_blocked(replacement)
    await db.commit()

    assert (await replacement).status_code == 201
    pending = (await world.owner.client.get(f"/workspaces/{world.acme}/invites")).json()
    assert [(invite["email"], invite["role"]) for invite in pending] == [
        ("new@example.com", "viewer")
    ]


async def test_revoking_an_invite_while_it_is_accepted_does_not_report_success(
    api: Api, db: AsyncSession, world: World
) -> None:
    token = await api.invite(world.owner, world.acme, world.outsider.email, role="viewer")
    invite = await invites.get_pending_invite(db, token, lock=True)
    await invites.accept_invite(db, invite, await db.get_one(User, world.outsider.id))

    revoke = asyncio.create_task(
        world.owner.client.delete(f"/workspaces/{world.acme}/invites/{invite.id}")
    )
    await wait_until_blocked(revoke)
    await db.commit()

    assert (await revoke).status_code == 404
    assert (await world.outsider.client.get(f"/workspaces/{world.acme}")).status_code == 200
    assert await db.scalar(select(Invite.accepted_at).where(Invite.id == invite.id)) is not None


async def test_bulk_invite_skips_members_and_returns_a_token_each(world: World) -> None:
    response = await world.owner.client.post(
        f"/workspaces/{world.acme}/invites/bulk",
        json={
            "emails": ["A@example.com", "b@example.com", "a@example.com", world.editor.email],
            "role": "editor",
            "clearance_rank": 10,
        },
    )

    assert response.status_code == 201
    result = response.json()
    assert [invite["email"] for invite in result["invites"]] == ["a@example.com", "b@example.com"]
    assert len({invite["token"] for invite in result["invites"]}) == 2
    assert result["skipped"] == [{"email": world.editor.email, "reason": "already_member"}]
    pending = (await world.owner.client.get(f"/workspaces/{world.acme}/invites")).json()
    assert {invite["email"] for invite in pending} == {"a@example.com", "b@example.com"}


async def test_bulk_invite_follows_the_rules_of_a_single_invite(world: World) -> None:
    url = f"/workspaces/{world.acme}/invites/bulk"
    invite = {"emails": ["a@example.com"], "role": "viewer", "clearance_rank": 0}

    assert (await world.editor.client.post(url, json=invite)).status_code == 403
    above = await world.admin.client.post(url, json={**invite, "clearance_rank": 30})
    assert above.status_code == 403
    assert (await world.owner.client.post(url, json={**invite, "emails": []})).status_code == 422
    assert (
        await world.owner.client.post(url, json={**invite, "clearance_rank": 15})
    ).status_code == 422
    assert (await world.owner.client.get(f"/workspaces/{world.acme}/invites")).json() == []


async def test_invite_adds_the_person_to_projects_on_acceptance(api: Api, world: World) -> None:
    removed = await api.create_project(world.owner, world.acme, "Short lived", visibility="private")
    response = await world.owner.client.post(
        f"/workspaces/{world.acme}/invites/bulk",
        json={
            "emails": ["new@example.com"],
            "role": "viewer",
            "clearance_rank": 10,
            "projects": [
                {"project_id": world.secret, "role": "editor"},
                {"project_id": removed["id"]},
            ],
        },
    )
    assert response.status_code == 201
    [invite] = response.json()["invites"]
    assert invite["projects"] == [
        {"project_id": world.secret, "role": "editor"},
        {"project_id": removed["id"], "role": None},
    ]

    client = api.client()
    accepted = await client.post(
        f"/auth/invites/{invite['token']}/accept",
        json={"name": "Nia", "password": "a-long-password"},
    )
    assert accepted.status_code == 200

    projects = (await client.get(f"/workspaces/{world.acme}/projects")).json()
    assert {project["id"]: project["role"] for project in projects} == {
        world.general: "viewer",
        world.secret: "editor",
        removed["id"]: "viewer",
    }


async def test_invite_projects_must_belong_to_the_workspace(world: World) -> None:
    def invite(*projects: dict):
        return world.owner.client.post(
            f"/workspaces/{world.acme}/invites",
            json={
                "email": "new@example.com",
                "role": "viewer",
                "clearance_rank": 0,
                "projects": list(projects),
            },
        )

    assert (await invite({"project_id": world.other_general})).status_code == 422
    assert (
        await invite({"project_id": world.secret}, {"project_id": world.secret})
    ).status_code == 422
    assert (await invite({"project_id": world.secret, "role": "owner"})).status_code == 422
    assert (await invite({"project_id": world.secret, "role": "admin"})).status_code == 201


async def test_created_invites_carry_their_link(world: World) -> None:
    single = await world.owner.client.post(
        f"/workspaces/{world.acme}/invites",
        json={"email": "a@example.com", "role": "viewer", "clearance_rank": 0},
    )
    bulk = await world.owner.client.post(
        f"/workspaces/{world.acme}/invites/bulk",
        json={"emails": ["b@example.com"], "role": "viewer", "clearance_rank": 0},
    )

    for invite in (single.json(), bulk.json()["invites"][0]):
        assert invite["link"] == f"http://localhost:5180/invite/{invite['token']}"


# --- Concurrent requests ----------------------------------------------------


async def _workspace_access(db: AsyncSession, actor: Actor, workspace_id: str):
    return await permissions.require_workspace_access(db, actor.principal, uuid.UUID(workspace_id))


async def test_adding_the_same_project_member_twice_at_once_is_a_conflict(
    db: AsyncSession, world: World
) -> None:
    access = await permissions.require_project_access(
        db, world.owner.principal, uuid.UUID(world.secret)
    )
    await workspaces_service.add_project_member(db, access, world.editor.id, None)

    racing = asyncio.create_task(
        world.owner.client.post(
            f"/projects/{world.secret}/members", json={"user_id": str(world.editor.id)}
        )
    )
    await wait_until_blocked(racing)
    await db.commit()

    response = await racing
    assert (response.status_code, response.json()["code"]) == (
        409,
        "project_member.already_member",
    )


async def test_a_requested_slug_taken_meanwhile_is_a_conflict(
    db: AsyncSession, world: World
) -> None:
    await workspaces_service.create_workspace(
        db, name="Taken", slug="taken", kind=WorkspaceKind.COMPANY, owner_id=world.owner.id
    )

    racing = asyncio.create_task(
        world.editor.client.post("/workspaces", json={"name": "Mine", "slug": "taken"})
    )
    await wait_until_blocked(racing)
    await db.commit()

    response = await racing
    assert (response.status_code, response.json()["code"]) == (409, "workspace.slug_taken")


async def test_a_derived_slug_taken_meanwhile_is_derived_again(
    db: AsyncSession, world: World
) -> None:
    access = await _workspace_access(db, world.owner, world.acme)
    await workspaces_service.create_project(
        db,
        access,
        name="Roadmap",
        slug=None,
        visibility=ProjectVisibility.WORKSPACE,
        default_level_rank=0,
        fact_review_mode=FactReviewMode.AUTO,
    )

    racing = asyncio.create_task(
        world.owner.client.post(
            f"/workspaces/{world.acme}/projects", json={"name": "Roadmap", "default_level_rank": 0}
        )
    )
    await wait_until_blocked(racing)
    await db.commit()

    response = await racing
    assert response.status_code == 201
    assert response.json()["slug"].startswith("roadmap-")


async def test_creating_the_same_level_twice_at_once_is_a_conflict(
    db: AsyncSession, world: World
) -> None:
    await workspaces_service.create_level(
        db, uuid.UUID(world.acme), name="Secret", rank=15, color="#000000"
    )

    racing = asyncio.create_task(
        world.owner.client.post(
            f"/workspaces/{world.acme}/levels",
            json={"name": "Other", "rank": 15, "color": "#000000"},
        )
    )
    await wait_until_blocked(racing)
    await db.commit()

    response = await racing
    assert (response.status_code, response.json()["code"]) == (409, "level.rank_taken")


# --- A removal or a suspension the database ended in a deadlock --------------------


class _Deadlock(Exception):
    sqlstate = "40P01"


def _ended_once(change, before=None):
    """``change``, ended by the database in a deadlock the first time it runs."""
    calls = []

    async def ended(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            if before is not None:
                await before()
            raise DBAPIError("SELECT", {}, _Deadlock())
        return await change(*args, **kwargs)

    return ended


async def _demote_admin(world: World) -> None:
    async with SessionLocal() as other:
        await other.execute(
            update(WorkspaceMember)
            .where(
                WorkspaceMember.workspace_id == uuid.UUID(world.acme),
                WorkspaceMember.user_id == world.admin.id,
            )
            .values(role=Role.EDITOR, given_role=Role.EDITOR)
        )
        await other.commit()


async def test_a_removal_or_a_suspension_ended_in_a_deadlock_is_done_again(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing of it was done: it is done again rather than leaving the person their access."""
    monkeypatch.setattr(
        workspaces_service, "update_member", _ended_once(workspaces_service.update_member)
    )
    monkeypatch.setattr(
        workspaces_service, "remove_member", _ended_once(workspaces_service.remove_member)
    )
    member = f"/workspaces/{world.acme}/members/{world.editor.id}"
    suspended = await world.admin.client.patch(member, json={"status": "suspended"})
    assert suspended.status_code == 200, suspended.text
    assert suspended.json()["status"] == "suspended"
    assert (await world.admin.client.delete(member)).status_code == 204
    members = (await world.owner.client.get(f"/workspaces/{world.acme}/members")).json()
    assert world.editor.id not in {uuid.UUID(m["user_id"]) for m in members}


async def test_a_removal_done_again_checks_the_caller_again(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The admin was demoted while their first attempt ran: the next one refuses."""
    monkeypatch.setattr(
        workspaces_service,
        "remove_member",
        _ended_once(workspaces_service.remove_member, lambda: _demote_admin(world)),
    )
    response = await world.admin.client.delete(
        f"/workspaces/{world.acme}/members/{world.editor.id}"
    )
    assert response.status_code == 403, response.text
