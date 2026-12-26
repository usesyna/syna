"""The access scope and the checks built on it (``syna.permissions``)."""

import uuid
from dataclasses import replace

import pytest
from fastapi import HTTPException
from sqlalchemy import Column, Integer, MetaData, Table, Uuid, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.extensions import registry
from syna.permissions import UNLIMITED_CLEARANCE, Principal, Role

from .conftest import Actor, Api, World

LEVELS = (0, 10, 20, 30)

# Stand-in for a content table: anything with a project and a level.
items = Table(
    "scope_test_items",
    MetaData(),
    Column("project_id", Uuid),
    Column("level_rank", Integer),
)


async def scope(
    db: AsyncSession, principal: Principal, **filters: uuid.UUID
) -> dict[str, tuple[Role, int]]:
    """The access scope as {project_id: (role, clearance_rank)}."""
    rows = await permissions.list_project_access(db, principal, **filters)
    assert len({row.project_id for row in rows}) == len(rows), "one row per project"
    return {str(row.project_id): (row.role, row.clearance_rank) for row in rows}


async def visible_items(
    db: AsyncSession,
    world: World,
    principal: Principal,
    *,
    levels: tuple[int, ...] = LEVELS,
    **filters: uuid.UUID,
) -> set[tuple[str, int]]:
    """Join a content table holding one item per level in each Acme project and in Other."""
    await db.execute(
        text("CREATE TEMP TABLE scope_test_items (project_id uuid, level_rank int) ON COMMIT DROP")
    )
    await db.execute(
        items.insert(),
        [
            {"project_id": uuid.UUID(project), "level_rank": level}
            for project in (world.general, world.secret, world.other_general)
            for level in levels
        ],
    )
    visible = permissions.access_scope_cte(principal, **filters)
    rows = await db.execute(
        select(items.c.project_id, items.c.level_rank).join(
            visible,
            permissions.content_visible(principal, visible, items.c.project_id, items.c.level_rank),
        )
    )
    found = {(str(project_id), level_rank) for project_id, level_rank in rows}
    await db.rollback()
    return found


def up_to(project: str, clearance: int) -> set[tuple[str, int]]:
    return {(project, level) for level in LEVELS if level <= clearance}


async def add_to_project(
    manager: Actor, project_id: str, actor: Actor, role: str | None = None
) -> None:
    response = await manager.client.post(
        f"/projects/{project_id}/members", json={"user_id": str(actor.id), "role": role}
    )
    assert response.status_code == 201, response.text


async def member_role(reader: Actor, workspace_id: str, actor: Actor) -> str:
    members = (await reader.client.get(f"/workspaces/{workspace_id}/members")).json()
    return next(m["role"] for m in members if m["user_id"] == str(actor.id))


# --- Scope by workspace role ------------------------------------------------


async def test_owner_reaches_every_project_with_unlimited_clearance(
    db: AsyncSession, world: World
) -> None:
    acme_scope = await scope(db, world.owner.principal, workspace_id=uuid.UUID(world.acme))

    assert acme_scope == {
        world.general: (Role.OWNER, UNLIMITED_CLEARANCE),
        world.secret: (Role.OWNER, UNLIMITED_CLEARANCE),
    }
    # Unlimited also covers levels created after the owner joined.
    response = await world.owner.client.post(
        f"/workspaces/{world.acme}/levels",
        json={"name": "Board only", "rank": 99, "color": "#000000"},
    )
    assert response.status_code == 201
    found = await visible_items(db, world, world.owner.principal, levels=(99,))
    assert (world.general, 99) in found


async def test_owner_scope_spans_all_their_workspaces(db: AsyncSession, world: World) -> None:
    rows = await permissions.list_project_access(db, world.owner.principal)

    # Personal workspace, Acme and Other.
    assert len({row.workspace_id for row in rows}) == 3
    assert {str(row.project_id) for row in rows} >= {
        world.general,
        world.secret,
        world.other_general,
    }


async def test_admin_reaches_private_projects_with_their_own_clearance(
    db: AsyncSession, world: World
) -> None:
    acme_scope = await scope(db, world.admin.principal, workspace_id=uuid.UUID(world.acme))

    assert acme_scope == {
        world.general: (Role.ADMIN, 20),
        world.secret: (Role.ADMIN, 20),
    }


async def test_editor_and_viewer_reach_only_workspace_visible_projects(
    db: AsyncSession, world: World
) -> None:
    acme = uuid.UUID(world.acme)

    assert await scope(db, world.editor.principal, workspace_id=acme) == {
        world.general: (Role.EDITOR, 10)
    }
    assert await scope(db, world.viewer.principal, workspace_id=acme) == {
        world.general: (Role.VIEWER, 0)
    }


async def test_non_member_has_no_scope_in_the_workspace(db: AsyncSession, world: World) -> None:
    principal = world.outsider.principal

    assert await scope(db, principal, workspace_id=uuid.UUID(world.acme)) == {}
    assert await permissions.get_workspace_access(db, principal, uuid.UUID(world.acme)) is None
    assert await permissions.get_project_access(db, principal, uuid.UUID(world.general)) is None
    assert world.general not in await scope(db, principal)


async def test_unknown_user_has_an_empty_scope(db: AsyncSession, world: World) -> None:
    assert await scope(db, Principal(user_id=uuid.uuid4())) == {}


async def test_instance_admin_reaches_content_only_through_membership(
    api: Api, db: AsyncSession, world: World
) -> None:
    """The owner of the world is the instance admin, and not a member of this workspace."""
    theirs = await api.create_workspace(world.outsider, "Theirs")

    assert await scope(db, world.owner.principal, workspace_id=uuid.UUID(theirs["id"])) == {}
    assert (await world.owner.client.get(f"/workspaces/{theirs['id']}")).status_code == 404
    listed = (await world.owner.client.get("/workspaces")).json()
    assert theirs["id"] not in {workspace["id"] for workspace in listed}


# --- Private projects and project roles -------------------------------------


async def test_private_project_is_reachable_only_by_explicit_members(
    db: AsyncSession, world: World
) -> None:
    secret = uuid.UUID(world.secret)
    assert await permissions.get_project_access(db, world.editor.principal, secret) is None

    await add_to_project(world.owner, world.secret, world.editor)

    access = await permissions.get_project_access(db, world.editor.principal, secret)
    assert access is not None
    assert (access.role, access.clearance_rank) == (Role.EDITOR, 10)
    assert await permissions.get_project_access(db, world.viewer.principal, secret) is None

    response = await world.owner.client.delete(
        f"/projects/{world.secret}/members/{world.editor.id}"
    )
    assert response.status_code == 204
    assert await permissions.get_project_access(db, world.editor.principal, secret) is None


async def test_private_project_is_hidden_from_the_api(world: World) -> None:
    for actor in (world.editor, world.viewer, world.outsider):
        assert (await actor.client.get(f"/projects/{world.secret}")).status_code == 404
        assert (await actor.client.get(f"/projects/{world.secret}/members")).status_code == 404

    listed = await world.editor.client.get(f"/workspaces/{world.acme}/projects")
    assert [project["id"] for project in listed.json()] == [world.general]

    listed = await world.admin.client.get(f"/workspaces/{world.acme}/projects")
    assert {project["id"] for project in listed.json()} == {world.general, world.secret}


async def test_making_a_project_private_removes_it_from_other_members(
    db: AsyncSession, world: World
) -> None:
    response = await world.owner.client.patch(
        f"/projects/{world.general}", json={"visibility": "private"}
    )
    assert response.status_code == 200

    assert await scope(db, world.editor.principal, workspace_id=uuid.UUID(world.acme)) == {}
    assert world.general in await scope(db, world.admin.principal)


async def test_project_role_replaces_the_workspace_role_inside_the_project(
    db: AsyncSession, world: World
) -> None:
    acme = uuid.UUID(world.acme)
    await add_to_project(world.owner, world.secret, world.viewer, role="editor")
    await add_to_project(world.owner, world.general, world.editor, role="viewer")

    # Raised in Secret, unchanged in General; the clearance never changes.
    assert await scope(db, world.viewer.principal, workspace_id=acme) == {
        world.general: (Role.VIEWER, 0),
        world.secret: (Role.EDITOR, 0),
    }
    # Lowered in General.
    assert await scope(db, world.editor.principal, workspace_id=acme) == {
        world.general: (Role.VIEWER, 10)
    }


async def test_project_membership_without_role_keeps_the_workspace_role(
    db: AsyncSession, world: World
) -> None:
    await add_to_project(world.owner, world.secret, world.viewer)

    acme_scope = await scope(db, world.viewer.principal, workspace_id=uuid.UUID(world.acme))
    assert acme_scope[world.secret] == (Role.VIEWER, 0)


async def test_project_role_never_lowers_a_workspace_owner_or_admin(
    db: AsyncSession, world: World
) -> None:
    await add_to_project(world.owner, world.secret, world.admin, role="viewer")
    await add_to_project(world.owner, world.secret, world.owner, role="viewer")

    assert (await scope(db, world.admin.principal))[world.secret] == (Role.ADMIN, 20)
    assert (await scope(db, world.owner.principal))[world.secret] == (
        Role.OWNER,
        UNLIMITED_CLEARANCE,
    )


async def test_project_admin_manages_only_that_project(world: World) -> None:
    await add_to_project(world.owner, world.secret, world.editor, role="admin")
    client = world.editor.client

    renamed = await client.patch(f"/projects/{world.secret}", json={"name": "Skunkworks"})
    assert renamed.status_code == 200
    assert renamed.json()["role"] == "admin"
    added = await client.post(
        f"/projects/{world.secret}/members", json={"user_id": str(world.viewer.id)}
    )
    assert added.status_code == 201

    # Still an editor everywhere else.
    assert (await client.patch(f"/projects/{world.general}", json={"name": "x"})).status_code == 403
    created = await client.post(
        f"/workspaces/{world.acme}/projects", json={"name": "New", "default_level_rank": 0}
    )
    assert created.status_code == 403


async def test_project_membership_ends_with_the_workspace_membership(
    api: Api, db: AsyncSession, world: World
) -> None:
    await add_to_project(world.owner, world.secret, world.editor)
    removed = await world.owner.client.delete(f"/workspaces/{world.acme}/members/{world.editor.id}")
    assert removed.status_code == 204
    assert await scope(db, world.editor.principal, workspace_id=uuid.UUID(world.acme)) == {}

    # Joining again does not bring the old private access back.
    await api.add(world.owner, world.acme, world.editor)
    assert await scope(db, world.editor.principal, workspace_id=uuid.UUID(world.acme)) == {
        world.general: (Role.EDITOR, 10)
    }


# --- Clearance filtering ----------------------------------------------------


async def test_content_join_filters_by_project_and_clearance(
    db: AsyncSession, world: World
) -> None:
    acme = uuid.UUID(world.acme)

    owner = await visible_items(db, world, world.owner.principal, workspace_id=acme)
    assert owner == up_to(world.general, 30) | up_to(world.secret, 30)

    admin = await visible_items(db, world, world.admin.principal)
    assert admin == up_to(world.general, 20) | up_to(world.secret, 20)

    viewer = await visible_items(db, world, world.viewer.principal)
    assert viewer == up_to(world.general, 0)

    outsider = await visible_items(db, world, world.outsider.principal)
    assert outsider == up_to(world.other_general, 30)


async def test_content_join_uses_the_clearance_of_each_workspace(
    db: AsyncSession, world: World
) -> None:
    """The editor has clearance 10 in Acme and 30 in Other."""
    principal = world.editor.principal

    everywhere = await visible_items(db, world, principal)
    assert everywhere == up_to(world.general, 10) | up_to(world.other_general, 30)

    one_workspace = await visible_items(db, world, principal, workspace_id=uuid.UUID(world.other))
    assert one_workspace == up_to(world.other_general, 30)

    one_project = await visible_items(db, world, principal, project_id=uuid.UUID(world.general))
    assert one_project == up_to(world.general, 10)


async def test_private_project_member_sees_content_up_to_their_clearance(
    db: AsyncSession, world: World
) -> None:
    await add_to_project(world.owner, world.secret, world.viewer, role="editor")

    found = await visible_items(db, world, world.viewer.principal)

    assert found == up_to(world.general, 0) | up_to(world.secret, 0)


async def test_changing_clearance_changes_what_is_visible(db: AsyncSession, world: World) -> None:
    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.viewer.id}", json={"clearance_rank": 20}
    )
    assert response.status_code == 200

    assert await visible_items(db, world, world.viewer.principal) == up_to(world.general, 20)


# --- A user in two workspaces -----------------------------------------------


async def test_user_in_two_workspaces_has_a_role_and_clearance_in_each(
    db: AsyncSession, world: World
) -> None:
    principal = world.editor.principal

    by_workspace = {
        str(access.workspace_id): (access.role, access.clearance_rank)
        for access in await permissions.list_workspace_access(db, principal)
    }
    assert by_workspace[world.acme] == (Role.EDITOR, 10)
    assert by_workspace[world.other] == (Role.VIEWER, 30)
    assert len(by_workspace) == 3  # plus the personal workspace, as its owner

    full_scope = await scope(db, principal)
    assert full_scope[world.general] == (Role.EDITOR, 10)
    assert full_scope[world.other_general] == (Role.VIEWER, 30)
    assert await scope(db, principal, workspace_id=uuid.UUID(world.other)) == {
        world.other_general: (Role.VIEWER, 30)
    }


async def test_roles_do_not_leak_across_workspaces(world: World) -> None:
    """The editor of Acme is only a viewer in Other, and the outsider is nobody in Acme."""
    editor = world.editor.client
    project = {"name": "New", "default_level_rank": 0}

    assert (await editor.get(f"/workspaces/{world.other}")).json()["role"] == "viewer"
    assert (await editor.patch(f"/projects/{world.other_general}", json={})).status_code == 403
    assert (await world.outsider.client.get(f"/workspaces/{world.acme}")).status_code == 404
    response = await world.outsider.client.post(f"/workspaces/{world.acme}/projects", json=project)
    assert response.status_code == 404


# --- Personal access tokens -------------------------------------------------


async def test_workspace_scoped_token_only_reaches_that_workspace(
    api: Api, db: AsyncSession, world: World
) -> None:
    client, created = await api.token(world.editor, workspace_id=world.acme)
    principal = replace(world.editor.principal, workspace_id=uuid.UUID(world.acme))

    assert await scope(db, principal) == {world.general: (Role.EDITOR, 10)}
    assert await scope(db, principal, workspace_id=uuid.UUID(world.other)) == {}
    assert (
        await permissions.get_project_access(db, principal, uuid.UUID(world.other_general)) is None
    )

    me = (await client.get("/auth/me")).json()
    assert [workspace["id"] for workspace in me["workspaces"]] == [world.acme]
    listed = (await client.get("/workspaces")).json()
    assert [workspace["id"] for workspace in listed] == [world.acme]
    assert (await client.get(f"/workspaces/{world.acme}")).status_code == 200
    assert (await client.get(f"/projects/{world.general}")).status_code == 200
    assert (await client.get(f"/workspaces/{world.other}")).status_code == 404
    assert (await client.get(f"/projects/{world.other_general}")).status_code == 404
    assert (await client.post("/workspaces", json={"name": "Escape"})).status_code == 403
    assert created["workspace_id"] == world.acme


async def test_unscoped_token_reaches_every_workspace_of_its_owner(api: Api, world: World) -> None:
    client, _ = await api.token(world.editor)

    listed = (await client.get("/workspaces")).json()

    assert {world.acme, world.other} <= {workspace["id"] for workspace in listed}
    assert len(listed) == 3
    assert (await client.get(f"/projects/{world.other_general}")).status_code == 200


async def test_token_inherits_role_and_clearance_of_its_owner(api: Api, world: World) -> None:
    client, _ = await api.token(world.admin, workspace_id=world.acme)

    workspace = (await client.get(f"/workspaces/{world.acme}")).json()
    assert (workspace["role"], workspace["clearance_rank"]) == ("admin", 20)
    renamed = await client.patch(f"/workspaces/{world.acme}", json={"name": "Acme Inc"})
    assert renamed.status_code == 200
    # The limits of the owner apply to the token as well.
    too_high = await client.post(
        f"/workspaces/{world.acme}/projects", json={"name": "Vault", "default_level_rank": 30}
    )
    assert too_high.status_code == 403


async def test_token_cannot_be_scoped_to_a_workspace_of_someone_else(world: World) -> None:
    response = await world.outsider.client.post(
        "/auth/tokens", json={"name": "sneaky", "workspace_id": world.acme}
    )

    assert response.status_code == 404


async def test_leaving_a_workspace_revokes_access_through_tokens(api: Api, world: World) -> None:
    scoped, _ = await api.token(world.editor, workspace_id=world.acme)
    limited, _ = await api.token(world.editor, project_ids=[world.general])
    unscoped, _ = await api.token(world.editor)
    left = await world.editor.client.delete(f"/workspaces/{world.acme}/members/{world.editor.id}")
    assert left.status_code == 204

    # The tokens bound to the workspace are revoked, the other one no longer reaches it.
    assert (await scoped.get("/workspaces")).status_code == 401
    assert (await limited.get("/workspaces")).status_code == 401
    assert (await unscoped.get(f"/workspaces/{world.acme}")).status_code == 404
    assert (await unscoped.get(f"/workspaces/{world.other}")).status_code == 200

    # Joining again does not revive the revoked tokens.
    await api.add(world.owner, world.acme, world.editor)
    assert (await scoped.get("/workspaces")).status_code == 401
    assert (await limited.get("/workspaces")).status_code == 401
    assert (await unscoped.get(f"/workspaces/{world.acme}")).status_code == 200


async def test_suspending_a_member_revokes_their_tokens_bound_to_the_workspace(
    api: Api, world: World
) -> None:
    scoped, _ = await api.token(world.editor, workspace_id=world.acme)
    limited, _ = await api.token(world.editor, project_ids=[world.general])
    elsewhere, _ = await api.token(world.editor, workspace_id=world.other)
    unscoped, _ = await api.token(world.editor)
    url = f"/workspaces/{world.acme}/members/{world.editor.id}"

    assert (await world.owner.client.patch(url, json={"status": "suspended"})).status_code == 200
    assert (await unscoped.get(f"/workspaces/{world.acme}")).status_code == 404
    assert (await world.owner.client.patch(url, json={"status": "active"})).status_code == 200

    # Reactivation does not revive the tokens bound to the workspace.
    assert (await scoped.get("/workspaces")).status_code == 401
    assert (await limited.get("/workspaces")).status_code == 401
    assert (await unscoped.get(f"/workspaces/{world.acme}")).status_code == 200
    assert (await elsewhere.get(f"/workspaces/{world.other}")).status_code == 200


async def test_read_only_token_reads_but_never_writes(api: Api, world: World) -> None:
    client, _ = await api.token(world.owner, read_only=True)

    assert (await client.get(f"/workspaces/{world.acme}")).status_code == 200
    assert (await client.get(f"/workspaces/{world.acme}/members")).status_code == 200
    assert (await client.get(f"/projects/{world.secret}")).status_code == 200

    writes = [
        client.post("/workspaces", json={"name": "New"}),
        client.patch(f"/workspaces/{world.acme}", json={"name": "Renamed"}),
        client.post(
            f"/workspaces/{world.acme}/levels", json={"name": "X", "rank": 5, "color": "#ffffff"}
        ),
        client.post(
            f"/workspaces/{world.acme}/invites",
            json={"email": "new@example.com", "role": "viewer", "clearance_rank": 0},
        ),
        client.post(
            f"/workspaces/{world.acme}/projects", json={"name": "P", "default_level_rank": 0}
        ),
        client.patch(f"/projects/{world.general}", json={"name": "Renamed"}),
        client.post(f"/projects/{world.secret}/members", json={"user_id": str(world.editor.id)}),
        client.patch(f"/workspaces/{world.acme}/members/{world.editor.id}", json={"role": "admin"}),
        client.delete(f"/workspaces/{world.acme}/members/{world.editor.id}"),
    ]
    for write in writes:
        response = await write
        assert response.status_code == 403, response.request
        assert response.json()["detail"] == "This access token is read-only"

    assert (await world.owner.client.get(f"/workspaces/{world.acme}")).json()["name"] == "Acme"


async def test_read_only_principal_is_a_viewer_with_unchanged_clearance(
    db: AsyncSession, world: World
) -> None:
    """Holds for any caller of the scope (chat, MCP), not only for HTTP methods."""
    acme = uuid.UUID(world.acme)
    owner = replace(world.owner.principal, read_only=True)
    admin = replace(world.admin.principal, read_only=True)

    assert await scope(db, owner, workspace_id=acme) == {
        world.general: (Role.VIEWER, UNLIMITED_CLEARANCE),
        world.secret: (Role.VIEWER, UNLIMITED_CLEARANCE),
    }
    assert await scope(db, admin, workspace_id=acme) == {
        world.general: (Role.VIEWER, 20),
        world.secret: (Role.VIEWER, 20),
    }
    workspace_access = await permissions.get_workspace_access(db, owner, acme)
    assert workspace_access is not None
    assert workspace_access.role is Role.VIEWER
    with pytest.raises(HTTPException) as denied:
        await permissions.require_project_access(db, admin, uuid.UUID(world.general), Role.EDITOR)
    assert denied.value.status_code == 403


# --- Checks -----------------------------------------------------------------


async def test_require_access_distinguishes_unreachable_from_insufficient(
    db: AsyncSession, world: World
) -> None:
    acme, secret = uuid.UUID(world.acme), uuid.UUID(world.secret)

    access = await permissions.require_workspace_access(db, world.editor.principal, acme)
    assert (access.user_id, access.role, access.clearance_rank) == (
        world.editor.id,
        Role.EDITOR,
        10,
    )

    with pytest.raises(HTTPException) as hidden:
        await permissions.require_workspace_access(db, world.outsider.principal, acme)
    assert hidden.value.status_code == 404
    with pytest.raises(HTTPException) as hidden:
        await permissions.require_project_access(db, world.editor.principal, secret)
    assert hidden.value.status_code == 404
    with pytest.raises(HTTPException) as denied:
        await permissions.require_workspace_access(db, world.editor.principal, acme, Role.ADMIN)
    assert denied.value.status_code == 403


@pytest.mark.parametrize(
    ("role", "minimum", "allowed"),
    [
        (Role.OWNER, Role.OWNER, True),
        (Role.ADMIN, Role.OWNER, False),
        (Role.ADMIN, Role.EDITOR, True),
        (Role.EDITOR, Role.ADMIN, False),
        (Role.EDITOR, Role.EDITOR, True),
        (Role.VIEWER, Role.EDITOR, False),
        (Role.VIEWER, Role.VIEWER, True),
    ],
)
def test_role_order(role: Role, minimum: Role, allowed: bool) -> None:
    assert role.at_least(minimum) is allowed


def test_level_and_grant_checks() -> None:
    admin = permissions.WorkspaceAccess(uuid.uuid4(), uuid.uuid4(), Role.ADMIN, 20)
    owner = replace(admin, role=Role.OWNER, clearance_rank=UNLIMITED_CLEARANCE)
    capped_owner = replace(owner, clearance_rank=30)

    permissions.ensure_can_assign_level(admin, 20)
    permissions.ensure_can_grant(admin, role=Role.EDITOR, clearance_rank=20)
    permissions.ensure_can_grant(owner, role=Role.ADMIN)
    permissions.ensure_can_modify_member(admin, Role.ADMIN)
    permissions.ensure_can_assign_level(owner, 30)
    permissions.ensure_can_grant(owner, role=Role.OWNER, clearance_rank=30)
    permissions.ensure_can_modify_member(owner, Role.OWNER)

    for denied in (
        lambda: permissions.ensure_can_assign_level(admin, 30),
        lambda: permissions.ensure_can_grant(admin, clearance_rank=30),
        lambda: permissions.ensure_can_grant(admin, role=Role.ADMIN),
        lambda: permissions.ensure_can_grant(admin, role=Role.OWNER),
        lambda: permissions.ensure_can_modify_member(admin, Role.OWNER),
        lambda: permissions.ensure_can_grant(capped_owner, role=Role.OWNER),
        lambda: permissions.ensure_can_grant(capped_owner, role=Role.OWNER, clearance_rank=0),
    ):
        with pytest.raises(HTTPException) as error:
            denied()
        assert error.value.status_code == 403


# --- Token limits: projects and maximum level -------------------------------


async def test_token_limited_to_projects_reaches_only_those(
    api: Api, db: AsyncSession, world: World
) -> None:
    client, created = await api.token(world.owner, project_ids=[world.secret])
    principal = replace(world.owner.principal, project_ids=frozenset({uuid.UUID(world.secret)}))

    assert created["project_ids"] == [world.secret]
    assert await scope(db, principal) == {world.secret: (Role.OWNER, UNLIMITED_CLEARANCE)}
    assert await visible_items(db, world, principal) == up_to(world.secret, 30)

    assert (await client.get(f"/projects/{world.secret}")).status_code == 200
    assert (await client.get(f"/projects/{world.general}")).status_code == 404
    assert (await client.get(f"/projects/{world.other_general}")).status_code == 404
    listed = (await client.get(f"/workspaces/{world.acme}/projects")).json()
    assert [project["id"] for project in listed] == [world.secret]
    # Inside the project the token keeps the role of its owner.
    renamed = await client.patch(f"/projects/{world.secret}", json={"name": "Skunkworks"})
    assert renamed.status_code == 200


async def test_token_limited_to_projects_is_a_viewer_of_the_workspace(
    api: Api, world: World
) -> None:
    client, _ = await api.token(world.owner, project_ids=[world.secret])

    workspaces = (await client.get("/workspaces")).json()
    assert [(w["id"], w["role"]) for w in workspaces] == [(world.acme, "viewer")]
    assert (await client.get(f"/workspaces/{world.other}")).status_code == 404
    acme = f"/workspaces/{world.acme}"
    assert (await client.patch(acme, json={"name": "Mine"})).status_code == 403
    assert (await client.get(f"{acme}/audit")).status_code == 403
    invite = {"email": "x@example.com", "role": "owner", "clearance_rank": 30}
    assert (await client.post(f"{acme}/invites", json=invite)).status_code == 403
    assert (await client.post("/workspaces", json={"name": "Escape"})).status_code == 403


async def test_token_limited_to_projects_cannot_leave_the_workspace(api: Api, world: World) -> None:
    """Leaving would end access to every project of the workspace, not only its own."""
    client, _ = await api.token(world.editor, project_ids=[world.general])

    left = await client.delete(f"/workspaces/{world.acme}/members/{world.editor.id}")

    assert left.status_code == 403
    assert (await world.editor.client.get(f"/workspaces/{world.acme}")).status_code == 200


async def test_token_with_a_maximum_level_caps_the_clearance(
    api: Api, db: AsyncSession, world: World
) -> None:
    client, created = await api.token(world.owner, workspace_id=world.acme, max_level_rank=10)
    principal = replace(
        world.owner.principal, workspace_id=uuid.UUID(world.acme), max_level_rank=10
    )

    assert created["max_level_rank"] == 10
    assert await scope(db, principal) == {
        world.general: (Role.OWNER, 10),
        world.secret: (Role.OWNER, 10),
    }
    assert await visible_items(db, world, principal) == up_to(world.general, 10) | up_to(
        world.secret, 10
    )
    assert (await client.get(f"/workspaces/{world.acme}")).json()["clearance_rank"] == 10
    # The cap applies to what the token may assign or grant, too.
    too_high = await client.post(
        f"/workspaces/{world.acme}/projects", json={"name": "Vault", "default_level_rank": 20}
    )
    assert too_high.status_code == 403
    grant = await client.patch(
        f"/workspaces/{world.acme}/members/{world.viewer.id}", json={"clearance_rank": 20}
    )
    assert grant.status_code == 403


async def test_token_with_a_maximum_level_cannot_grant_the_owner_role(
    api: Api, world: World
) -> None:
    """The owner role carries unlimited clearance, above the cap of the token."""
    client, _ = await api.token(world.owner, workspace_id=world.acme, max_level_rank=0)
    acme = f"/workspaces/{world.acme}"

    invite = {"email": "new@example.com", "role": "owner", "clearance_rank": 0}
    assert (await client.post(f"{acme}/invites", json=invite)).status_code == 403
    bulk = {"emails": ["new@example.com"], "role": "owner", "clearance_rank": 0}
    assert (await client.post(f"{acme}/invites/bulk", json=bulk)).status_code == 403
    promote = await client.patch(f"{acme}/members/{world.viewer.id}", json={"role": "owner"})
    assert promote.status_code == 403
    assert (await world.owner.client.get(f"{acme}/invites")).json() == []
    assert (await member_role(world.owner, world.acme, world.viewer)) == "viewer"

    # Within its cap the token still manages members.
    editor = await client.patch(f"{acme}/members/{world.viewer.id}", json={"role": "editor"})
    assert editor.status_code == 200


async def test_token_limits_never_raise_the_clearance_of_the_owner(
    db: AsyncSession, world: World
) -> None:
    """The viewer has clearance 0: a ceiling of 30 changes nothing."""
    principal = replace(world.viewer.principal, max_level_rank=30)

    assert await scope(db, principal, workspace_id=uuid.UUID(world.acme)) == {
        world.general: (Role.VIEWER, 0)
    }
    assert await visible_items(db, world, principal) == up_to(world.general, 0)


async def test_token_combines_project_and_level_limits(db: AsyncSession, world: World) -> None:
    principal = replace(
        world.admin.principal,
        project_ids=frozenset({uuid.UUID(world.general), uuid.uuid4()}),
        max_level_rank=0,
        read_only=True,
    )

    assert await scope(db, principal) == {world.general: (Role.VIEWER, 0)}
    assert await visible_items(db, world, principal) == up_to(world.general, 0)


async def test_token_cannot_be_limited_to_projects_its_owner_cannot_reach(world: World) -> None:
    def create(actor: Actor, **fields):
        return actor.client.post("/auth/tokens", json={"name": "t", **fields})

    # Private project the editor is not a member of; someone else's workspace.
    assert (await create(world.editor, project_ids=[world.secret])).status_code == 404
    assert (await create(world.outsider, project_ids=[world.general])).status_code == 404
    # A project outside the workspace the token is scoped to.
    mismatch = await create(world.owner, workspace_id=world.acme, project_ids=[world.other_general])
    assert mismatch.status_code == 404
    assert (await create(world.owner, project_ids=[])).status_code == 422
    assert (await create(world.owner, max_level_rank=-1)).status_code == 422
    assert (await create(world.editor, project_ids=[world.general])).status_code == 201


async def test_project_limited_token_loses_a_project_its_owner_lost(api: Api, world: World) -> None:
    await add_to_project(world.owner, world.secret, world.editor)
    client, _ = await api.token(world.editor, project_ids=[world.secret])
    assert (await client.get(f"/projects/{world.secret}")).status_code == 200

    await world.owner.client.delete(f"/projects/{world.secret}/members/{world.editor.id}")

    assert (await client.get(f"/projects/{world.secret}")).status_code == 404
    assert (await client.get("/workspaces")).json() == []


# --- Suspended members and deactivated accounts -----------------------------


async def test_suspended_member_has_no_scope_until_reactivated(
    api: Api, db: AsyncSession, world: World
) -> None:
    acme = uuid.UUID(world.acme)
    url = f"/workspaces/{world.acme}/members/{world.editor.id}"
    token_client, _ = await api.token(world.editor, workspace_id=world.acme)

    suspended = await world.admin.client.patch(url, json={"status": "suspended"})
    assert suspended.status_code == 200
    assert suspended.json()["status"] == "suspended"

    assert await scope(db, world.editor.principal, workspace_id=acme) == {}
    assert await permissions.get_workspace_access(db, world.editor.principal, acme) is None
    assert await visible_items(db, world, world.editor.principal) == up_to(world.other_general, 30)
    assert (await world.editor.client.get(f"/workspaces/{world.acme}")).status_code == 404
    assert (await world.editor.client.get(f"/projects/{world.general}")).status_code == 404
    # The token bound to the workspace is revoked.
    assert (await token_client.get(f"/projects/{world.general}")).status_code == 401
    me = (await world.editor.client.get("/auth/me")).json()
    assert world.acme not in {workspace["id"] for workspace in me["workspaces"]}
    # Their other workspaces are untouched.
    assert (await world.editor.client.get(f"/workspaces/{world.other}")).status_code == 200

    await world.admin.client.patch(url, json={"status": "active"})
    assert await scope(db, world.editor.principal, workspace_id=acme) == {
        world.general: (Role.EDITOR, 10)
    }
    assert (await world.editor.client.get(f"/projects/{world.general}")).status_code == 200
    assert (await token_client.get(f"/projects/{world.general}")).status_code == 401


async def test_suspended_member_of_a_private_project_loses_it_too(
    db: AsyncSession, world: World
) -> None:
    await add_to_project(world.owner, world.secret, world.viewer, role="editor")

    await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.viewer.id}", json={"status": "suspended"}
    )

    assert await scope(db, world.viewer.principal, workspace_id=uuid.UUID(world.acme)) == {}


# --- Scope policies registered by extensions --------------------------------


async def test_scope_policies_narrow_what_the_base_check_allows(
    db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[permissions.ContentTarget] = []

    def only_low_levels(target: permissions.ContentTarget):
        seen.append(target)
        return target.level_rank < 20

    def no_opinion(target: permissions.ContentTarget):
        return None

    def never_widens(target: permissions.ContentTarget):
        # A policy that would accept everything cannot bring back what the base check hides.
        return target.level_rank >= 0

    monkeypatch.setattr(registry, "scope_policies", [only_low_levels, no_opinion, never_widens])

    owner = await visible_items(
        db, world, world.owner.principal, workspace_id=uuid.UUID(world.acme)
    )
    viewer = await visible_items(db, world, world.viewer.principal)

    assert owner == up_to(world.general, 10) | up_to(world.secret, 10)
    assert viewer == up_to(world.general, 0)
    assert seen[0].principal == world.owner.principal
    assert seen[0].project_id is items.c.project_id


# --- Reverse lookups --------------------------------------------------------


async def test_reverse_lookups_agree_with_the_scope_of_each_person(
    db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    people = [world.owner, world.admin, world.editor, world.viewer, world.outsider]
    ids = [actor.id for actor in people]
    acme, general, secret = (
        uuid.UUID(value) for value in (world.acme, world.general, world.secret)
    )
    await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.viewer.id}", json={"status": "suspended"}
    )

    async def readers(project_id: uuid.UUID, level_rank: int) -> set[uuid.UUID]:
        return await permissions.readers_of(db, acme, project_id, level_rank, ids)

    assert await permissions.members_with_access(db, acme, ids) == {
        world.owner.id,
        world.admin.id,
        world.editor.id,
    }
    assert await permissions.members_with_access(db, acme, []) == set()
    assert await readers(general, 10) == {world.owner.id, world.admin.id, world.editor.id}
    assert await readers(general, 20) == {world.owner.id, world.admin.id}
    assert await readers(general, 30) == {world.owner.id}
    assert await readers(secret, 0) == {world.owner.id, world.admin.id}

    # A scope policy narrows the reverse lookup like every content query.
    monkeypatch.setattr(registry, "scope_policies", [lambda target: target.level_rank < 20])
    assert await readers(general, 10) == {world.owner.id, world.admin.id, world.editor.id}
    assert await readers(general, 20) == set()
