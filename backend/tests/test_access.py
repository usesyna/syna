"""The access of people as one module works it out: from what was given by hand and from
groups, with an end or without. After each test here, as after any other, the slow second
calculation has to agree (``tests/access_oracle.py``)."""

import ast
import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, and_, event, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions
from syna.audit.models import AuditEvent
from syna.db import SessionLocal, engine
from syna.jobs import load_tasks
from syna.permissions import Principal
from syna.workspaces import access, access_check, tasks
from syna.workspaces.models import (
    Group,
    GroupMember,
    GroupProject,
    MembershipStatus,
    Project,
    ProjectMember,
    ProjectVisibility,
    Role,
    WorkspaceMember,
)

from .conftest import BACKEND_DIR, Actor, Api, World, wait_until_blocked
from .migration_support import run_migration
from .test_derived_text_readers import _place
from .test_derived_text_readers import model as writing_model  # noqa: F401
from .test_invited_people import accept, invite
from .test_limited_members import limit

SOON = timedelta(hours=1)
BEFORE = "c6f2d9a57b48"
BEFORE_SCREENS = "e6b2d9f4a183"


async def group_of(
    world: World,
    name: str,
    *people: Actor,
    role: Role | None = None,
    clearance: int | None = None,
    projects: dict[str, Role] | None = None,
    ends_at: datetime | None = None,
) -> uuid.UUID:
    """A group that opens something, as the screens of groups will make it."""
    workspace_id = uuid.UUID(world.acme)
    async with SessionLocal() as session:
        group = Group(workspace_id=workspace_id, name=name, role=role, clearance_rank=clearance)
        session.add(group)
        await session.flush()
        session.add_all(
            GroupProject(
                workspace_id=workspace_id, group_id=group.id, project_id=uuid.UUID(project), role=r
            )
            for project, r in (projects or {}).items()
        )
        session.add_all(
            GroupMember(
                workspace_id=workspace_id, group_id=group.id, user_id=person.id, ends_at=ends_at
            )
            for person in people
        )
        await session.flush()
        await access.settle(session, workspace_id, [p.id for p in people], reason="group")
        await session.commit()
        return group.id


async def set_people(group_id: uuid.UUID, *people: Actor) -> None:
    async with SessionLocal() as session:
        group = await session.get_one(Group, group_id)
        await access.set_group_people(session, group, [person.id for person in people])
        await session.commit()


async def reach(world: World, person: Actor) -> dict[str, tuple[Role, int]]:
    async with SessionLocal() as session:
        return {
            str(found.project_id): (found.role, found.clearance_rank)
            for found in await permissions.list_project_access(
                session, Principal(user_id=person.id), workspace_id=uuid.UUID(world.acme)
            )
        }


def _membership(world: World, person: Actor):
    return and_(
        WorkspaceMember.workspace_id == uuid.UUID(world.acme),
        WorkspaceMember.user_id == person.id,
    )


async def in_the_past(table, *where) -> None:
    """The end of something that is saved comes."""
    async with SessionLocal() as session:
        for column in ("ends_at", "valid_until"):
            if hasattr(table, column):
                await session.execute(
                    update(table)
                    .where(*where, getattr(table, column).is_not(None))
                    .values({column: datetime.now(UTC) - timedelta(minutes=1)})
                )
        await session.commit()


# --- Groups -------------------------------------------------------------------


async def test_a_group_opens_a_private_project_and_closes_it_again(world: World) -> None:
    before = await reach(world, world.editor)
    assert world.secret not in before
    group = await group_of(world, "direction", world.editor, projects={world.secret: Role.VIEWER})
    assert await reach(world, world.editor) == {**before, world.secret: (Role.VIEWER, 10)}
    await set_people(group)
    assert await reach(world, world.editor) == before


async def test_the_most_that_is_given_counts(world: World) -> None:
    viewer = world.viewer
    one = await group_of(world, "one", viewer, role=Role.EDITOR, projects={world.secret: "viewer"})
    two = await group_of(world, "two", viewer, clearance=20, projects={world.secret: "admin"})
    found = await reach(world, viewer)
    assert found[world.general] == (Role.EDITOR, 20)
    assert found[world.secret] == (Role.ADMIN, 20)
    await set_people(two)
    assert (await reach(world, viewer))[world.secret] == (Role.VIEWER, 0)
    await set_people(one)
    assert world.secret not in await reach(world, viewer)


async def test_a_group_never_takes_away(world: World) -> None:
    before = await reach(world, world.admin)
    owner = await reach(world, world.owner)
    await group_of(
        world,
        "readers",
        world.admin,
        world.owner,
        role=Role.VIEWER,
        clearance=0,
        projects={world.general: Role.VIEWER},
    )
    assert await reach(world, world.admin) == before
    assert await reach(world, world.owner) == owner


async def test_a_lower_role_given_by_hand_stays_until_a_group_gives_more(world: World) -> None:
    editor, url = world.editor, f"/projects/{world.general}/members"
    added = await world.owner.client.post(
        url, json={"user_id": str(editor.id), "role": Role.VIEWER}
    )
    assert added.status_code == 201, added.text
    readers = await group_of(world, "r", editor, projects={world.general: Role.VIEWER})
    assert (await reach(world, editor))[world.general][0] is Role.VIEWER
    writers = await group_of(world, "w", editor, projects={world.general: Role.EDITOR})
    assert (await reach(world, editor))[world.general][0] is Role.EDITOR
    await set_people(writers)
    assert (await reach(world, editor))[world.general][0] is Role.VIEWER
    await set_people(readers)
    assert (await reach(world, editor))[world.general][0] is Role.VIEWER


async def test_added_by_hand_and_by_a_group_are_two_things(world: World) -> None:
    """Taking away one leaves the other."""
    editor, url = world.editor, f"/projects/{world.secret}/members"
    await group_of(world, "g", editor, projects={world.secret: Role.VIEWER})
    added = await world.owner.client.post(url, json={"user_id": str(editor.id)})
    assert added.status_code == 201, added.text
    again = await world.owner.client.post(url, json={"user_id": str(editor.id)})
    assert again.status_code == 409
    assert (await reach(world, editor))[world.secret][0] is Role.EDITOR
    assert (await world.owner.client.delete(f"{url}/{editor.id}")).status_code == 204
    assert (await reach(world, editor))[world.secret][0] is Role.VIEWER


async def test_a_limited_person_reaches_what_their_groups_open(world: World) -> None:
    await limit(world, world.editor)
    assert await reach(world, world.editor) == {}
    group = await group_of(world, "g", world.editor, projects={world.general: Role.EDITOR})
    assert list(await reach(world, world.editor)) == [world.general]
    async with SessionLocal() as session:
        await access.remove_group(session, await session.get_one(Group, group))
        await session.commit()
    assert await reach(world, world.editor) == {}


async def test_a_suspended_person_gets_back_what_the_group_gives_then(world: World) -> None:
    url = f"/workspaces/{world.acme}/members/{world.editor.id}"
    group = await group_of(world, "g", world.editor, clearance=20)
    await world.owner.client.patch(url, json={"status": "suspended"})
    assert await reach(world, world.editor) == {}
    async with SessionLocal() as session:
        session.add(
            GroupProject(
                workspace_id=uuid.UUID(world.acme),
                group_id=group,
                project_id=uuid.UUID(world.secret),
                role=Role.VIEWER,
            )
        )
        await session.flush()
        await access.settle(session, uuid.UUID(world.acme), [world.editor.id], reason="group")
        await session.commit()
    assert await reach(world, world.editor) == {}
    await world.owner.client.patch(url, json={"status": "active"})
    assert (await reach(world, world.editor))[world.secret] == (Role.VIEWER, 20)


async def test_text_from_a_project_goes_when_a_group_lets_a_reader_in(
    api: Api,
    world: World,
    writing_model,  # noqa: F811
    db: AsyncSession,
) -> None:
    place = await _place(api, world, db)
    await limit(world, world.editor)
    assert await place.written()
    await group_of(world, "g", world.editor, projects={place.alpha: Role.VIEWER})
    assert await place.reads(world.editor) == (False, False, False)


async def test_a_group_keeps_its_people_in_a_project_closed_and_opened_again(
    world: World,
) -> None:
    owner, editor, url = world.owner.client, world.editor, f"/projects/{world.general}"
    await group_of(world, "g", editor, projects={world.general: Role.VIEWER})
    assert (await reach(world, editor))[world.general][0] is Role.EDITOR
    closed = await owner.patch(url, json={"visibility": "private"})
    assert closed.is_success, closed.text
    assert (await reach(world, editor))[world.general][0] is Role.VIEWER
    assert world.general not in await reach(world, world.viewer)
    opened = await owner.patch(url, json={"visibility": "workspace", "confirm_widening": True})
    assert opened.is_success, opened.text
    # The least of the two no longer counts.
    assert (await reach(world, editor))[world.general][0] is Role.EDITOR


@pytest.mark.parametrize("first", ["group", "project"])
async def test_a_group_gets_somebody_while_its_project_closes(world: World, first: str) -> None:
    editor, general, acme = world.editor, uuid.UUID(world.general), uuid.UUID(world.acme)
    group_id = await group_of(world, "g", projects={world.general: Role.VIEWER})
    async with SessionLocal() as session:
        if first == "group":
            group = await session.get_one(Group, group_id)
            await access.set_group_people(session, group, [editor.id])
            other = asyncio.create_task(
                world.owner.client.patch(
                    f"/projects/{world.general}", json={"visibility": "private"}
                )
            )
        else:
            await access.hold_group_people(session, general)
            project = await session.get_one(Project, general, with_for_update=True)
            project.visibility = ProjectVisibility.PRIVATE
            await session.flush()
            people = await access.hold_group_people(session, general)
            await access.settle(session, acme, people, reason="group")
            other = asyncio.create_task(set_people(group_id, editor))
        await wait_until_blocked(other)
        await session.commit()
    await other
    assert (await reach(world, editor))[world.general][0] is Role.VIEWER


# --- Ends ---------------------------------------------------------------------


async def test_the_end_of_a_project_closes_what_was_written_from_it_at_once(
    api: Api,
    world: World,
    writing_model,  # noqa: F811
    db: AsyncSession,
) -> None:
    place = await _place(api, world, db)
    editor = world.editor
    await group_of(
        world,
        "g",
        editor,
        projects={place.beta: Role.VIEWER},
        ends_at=datetime.now(UTC) + SOON,
    )
    await limit(world, editor, place.alpha)
    assert await place.reads(editor) == (True, True, True)
    await in_the_past(ProjectMember, ProjectMember.user_id == editor.id)
    await in_the_past(GroupMember, GroupMember.user_id == editor.id)
    assert await reach(world, editor) == {}
    page = await editor.client.get(f"/pages/{place.page['id']}")
    assert page.status_code == 404
    await tasks.end_access.func()
    assert set(await reach(world, editor)) == {place.alpha}
    assert await place.reads(editor) == (False, False, False)


async def test_an_end_counts_when_reading_and_what_is_left_comes_back_after(world: World) -> None:
    editor = world.editor
    before = await reach(world, editor)
    ends_at = datetime.now(UTC) + SOON
    await group_of(world, "g", editor, projects={world.secret: Role.ADMIN}, ends_at=ends_at)
    assert world.secret in await reach(world, editor)
    await in_the_past(ProjectMember, ProjectMember.user_id == editor.id)
    await in_the_past(GroupMember, GroupMember.user_id == editor.id)
    # Nobody has worked it out again yet.
    assert await reach(world, editor) == before
    await tasks.end_access.func()
    assert await reach(world, editor) == before
    async with SessionLocal() as session:
        assert not await session.scalar(
            select(ProjectMember.id).where(ProjectMember.user_id == editor.id)
        )


async def test_the_end_of_a_group_never_leaves_more_than_was_given_by_hand(world: World) -> None:
    """A person kept to reading an open project by hand, and lifted by a group for a while."""
    editor = world.editor
    await world.owner.client.post(
        f"/projects/{world.general}/members", json={"user_id": str(editor.id), "role": "viewer"}
    )
    ends_at = datetime.now(UTC) + SOON
    await group_of(world, "g", editor, projects={world.general: Role.ADMIN}, ends_at=ends_at)
    assert (await reach(world, editor))[world.general][0] is Role.ADMIN
    await in_the_past(ProjectMember, ProjectMember.user_id == editor.id)
    await in_the_past(GroupMember, GroupMember.user_id == editor.id)
    assert world.general not in await reach(world, editor)
    await tasks.end_access.func()
    assert (await reach(world, editor))[world.general][0] is Role.VIEWER


async def test_a_role_that_ends_gives_nothing_until_it_is_worked_out_again(world: World) -> None:
    viewer = world.viewer
    ends_at = datetime.now(UTC) + SOON
    await group_of(world, "g", viewer, role=Role.EDITOR, clearance=20, ends_at=ends_at)
    assert (await reach(world, viewer))[world.general] == (Role.EDITOR, 20)
    await in_the_past(WorkspaceMember, WorkspaceMember.user_id == viewer.id)
    await in_the_past(GroupMember, GroupMember.user_id == viewer.id)
    assert await reach(world, viewer) == {}
    assert (await viewer.client.get(f"/workspaces/{world.acme}")).status_code == 404
    await tasks.end_access.func()
    assert (await reach(world, viewer))[world.general] == (Role.VIEWER, 0)


async def test_a_place_in_the_workspace_that_ends_leaves_a_suspended_member(world: World) -> None:
    async with SessionLocal() as session:
        await session.execute(
            update(WorkspaceMember)
            .where(_membership(world, world.editor))
            .values(ends_at=datetime.now(UTC) + SOON)
        )
        await access.settle(session, uuid.UUID(world.acme), [world.editor.id], reason="end")
        await session.commit()
    assert await reach(world, world.editor)
    await in_the_past(WorkspaceMember, WorkspaceMember.user_id == world.editor.id)
    assert await reach(world, world.editor) == {}
    await tasks.end_access.func()
    async with SessionLocal() as session:
        member = await session.scalar(
            select(WorkspaceMember).where(_membership(world, world.editor))
        )
        assert member is not None
        assert (member.status, member.valid_until) == (MembershipStatus.SUSPENDED, None)


async def test_another_role_in_a_project_leaves_its_end(world: World) -> None:
    editor, url = world.editor, f"/projects/{world.secret}/members"
    await world.owner.client.post(url, json={"user_id": str(editor.id)})
    async with SessionLocal() as session:
        await session.execute(
            update(ProjectMember)
            .where(ProjectMember.user_id == editor.id)
            .values(ends_at=datetime.now(UTC) + SOON)
        )
        await access.settle(session, uuid.UUID(world.acme), [editor.id], reason="end")
        await session.commit()
    changed = await world.owner.client.patch(f"{url}/{editor.id}", json={"role": "viewer"})
    assert changed.status_code == 200, changed.text
    assert (await reach(world, editor))[world.secret][0] is Role.VIEWER
    await in_the_past(ProjectMember, ProjectMember.user_id == editor.id)
    assert world.secret not in await reach(world, editor)
    await tasks.end_access.func()


async def test_a_limited_person_whose_project_ended_no_longer_counts_as_reaching_it(
    world: World,
) -> None:
    """A project open to everyone counts as private while somebody does not reach it."""
    await limit(world, world.editor)
    await group_of(
        world,
        "g",
        world.editor,
        projects={world.general: Role.EDITOR},
        ends_at=datetime.now(UTC) + SOON,
    )

    async def readership() -> str:
        async with SessionLocal() as session:
            return await session.scalar(
                select(permissions.readership()).where(Project.id == uuid.UUID(world.general))
            )

    assert await readership() == "workspace"
    await in_the_past(ProjectMember, ProjectMember.user_id == world.editor.id)
    assert await readership() == "private"


# --- One writer, one event, one check -----------------------------------------


async def test_a_change_of_many_people_is_said_once(world: World) -> None:
    people = [world.editor, world.viewer]
    await group_of(world, "g", *people, projects={world.secret: Role.VIEWER})
    async with SessionLocal() as session:
        [said] = await session.scalars(
            select(AuditEvent).where(AuditEvent.action == "member.change_access")
        )
    assert said.details["people"] == 2
    assert set(said.details["user_ids"]) == {str(person.id) for person in people}


def test_what_follows_the_access_of_a_person_follows_a_change_of_many() -> None:
    load_tasks()
    one = {
        "member.change_clearance",
        "member.change_projects",
        "member.change_role",
        "member.change_status",
        "project_member.add",
    }
    following = [
        (handler.__qualname__, "member.change_access" in actions)
        for handler, actions in events._subscribers
        if actions is not None and one & set(actions)
    ]
    assert len(following) >= 8
    # The connections of a suspended person are looked at by ``_check_owners`` too.
    assert {name for name, follows in following if not follows} == {"_pause_for_owner"}


async def test_the_nightly_check_keeps_the_narrower_access(world: World) -> None:
    editor, viewer = world.editor, world.viewer
    await group_of(world, "g", viewer, projects={world.secret: Role.EDITOR})
    async with SessionLocal() as session:
        # Written by something else: more for one person, less for the other.
        await session.execute(
            update(WorkspaceMember)
            .where(_membership(world, editor))
            .values(role=Role.ADMIN, clearance_rank=0)
        )
        await session.execute(
            update(ProjectMember).where(ProjectMember.user_id == viewer.id).values(role=Role.VIEWER)
        )
        session.add(
            ProjectMember(
                workspace_id=uuid.UUID(world.acme),
                project_id=uuid.UUID(world.secret),
                user_id=editor.id,
                by_hand=False,
                role=Role.ADMIN,
                given_role=None,
            )
        )
        await session.commit()
    await tasks.check_access.func()
    assert await reach(world, editor) == {world.general: (Role.EDITOR, 0)}
    assert (await reach(world, viewer))[world.secret][0] is Role.VIEWER
    log = await world.owner.client.get(
        f"/workspaces/{world.acme}/audit", params={"action": "member.correct_access"}
    )
    [told] = log.json()["items"]
    assert told["metadata"]["people"] == 2
    # A change by hand puts both right.
    for person in (editor, viewer):
        async with SessionLocal() as session:
            await access.settle(session, uuid.UUID(world.acme), [person.id], reason="group")
            await session.commit()
    assert (await reach(world, editor))[world.general] == (Role.EDITOR, 10)


async def test_the_nightly_check_says_nothing_when_all_is_well(world: World) -> None:
    await group_of(
        world,
        "g",
        world.viewer,
        projects={world.secret: "editor"},
        ends_at=datetime.now(UTC) + SOON,
    )
    await tasks.check_access.func()
    async with SessionLocal() as session:
        assert not await session.scalar(
            select(func.count()).where(AuditEvent.action == "member.correct_access")
        )


async def test_the_nightly_check_reads_one_moment(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Somebody who joins while it reads is not a membership without a person."""
    invited = await invite(world, projects=[{"project_id": world.secret, "role": None}])
    execute, joined = AsyncSession.execute, []

    async def then_join(self, statement, *args, **kwargs):
        result = await execute(self, statement, *args, **kwargs)
        # The members were read, the memberships of the projects were not.
        if not joined and "workspace_members.given_role" in str(statement):
            joined.append(True)
            await accept(api, invited)
        return result

    read = access_check._read

    async def reading(session: AsyncSession, workspace_id: uuid.UUID):
        with monkeypatch.context() as patch:
            if str(workspace_id) == world.acme:
                patch.setattr(AsyncSession, "execute", then_join)
            return await read(session, workspace_id)

    monkeypatch.setattr(access_check, "_read", reading)
    await asyncio.wait_for(tasks.check_access.func(), 30)
    assert joined
    assert "failed" not in caplog.text


async def test_a_workspace_that_cannot_be_checked_does_not_stop_the_others(
    world: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    checked, check = [], access_check.check

    async def failing(session: AsyncSession, workspace_id: uuid.UUID) -> int:
        checked.append(str(workspace_id))
        if len(checked) == 1:
            raise RuntimeError("unreadable")
        return await check(session, workspace_id)

    monkeypatch.setattr(access_check, "check", failing)
    await tasks.check_access.func()
    assert {world.acme, world.other} <= set(checked)
    assert checked[0] in caplog.text


TABLES = {"WorkspaceMember", "ProjectMember", "GroupMember", "GroupProject"}
COLUMNS = {
    "all_projects",
    "by_hand",
    "clearance_rank",
    "ends_at",
    "given_clearance_rank",
    "given_role",
    "role",
    "status",
    "valid_until",
}
WRITER = Path("src/syna/workspaces/access.py")


def _writes(tree: ast.AST) -> list[str]:
    """What in this code writes the memberships: a new row, a statement or an attribute."""
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = getattr(node.func, "id", getattr(node.func, "attr", ""))
            named = [arg.id for arg in node.args if isinstance(arg, ast.Name)]
            if name in TABLES or (name in ("insert", "update", "delete") and TABLES & {*named}):
                found.append(f"{node.lineno}: {ast.unparse(node)[:60]}")
            if name == "delete" and {"member", "membership"} & {*named}:
                found.append(f"{node.lineno}: {ast.unparse(node)[:60]}")
        elif isinstance(node, ast.Assign | ast.AugAssign):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in ast.walk(ast.Tuple(targets)):
                if (
                    isinstance(target, ast.Attribute)
                    and isinstance(target.ctx, ast.Store)
                    and target.attr in COLUMNS
                    and getattr(target.value, "id", "") in ("member", "membership", "grant")
                ):
                    found.append(f"{node.lineno}: {ast.unparse(node)[:60]}")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            words = " ".join(node.value.lower().split())
            for verb in ("insert into", "update", "delete from"):
                for table in ("workspace_members", "project_members", "group_members"):
                    if f"{verb} {table}" in words:
                        found.append(f"{node.lineno}: {verb} {table}")
    return found


# ``member`` is here a person of a conversation.
CONVERSATIONS = Path("src/syna/messaging/conversations.py")


def test_only_one_module_writes_who_has_access() -> None:
    found = {}
    for folder in ("src", "scripts"):
        for path in sorted((BACKEND_DIR / folder).rglob("*.py")):
            relative = path.relative_to(BACKEND_DIR)
            if relative not in (WRITER, CONVERSATIONS) and (
                writes := _writes(ast.parse(path.read_text()))
            ):
                found[str(relative)] = writes
    assert found == {}
    # The test sees the writes of the module that makes them.
    assert len(_writes(ast.parse((BACKEND_DIR / WRITER).read_text()))) > 5


# --- The migrations -----------------------------------------------------------

EVERYBODY = {
    "workspace_members": "id, workspace_id, user_id, role, clearance_rank, status, all_projects",
    "project_members": "id, workspace_id, project_id, user_id, role",
}
REACHED = """
    SELECT m.user_id, p.id, m.role, m.clearance_rank, pm.role
    FROM workspace_members m
    JOIN users u ON u.id = m.user_id AND u.is_active
    JOIN projects p ON p.workspace_id = m.workspace_id
    LEFT JOIN project_members pm ON pm.project_id = p.id AND pm.user_id = m.user_id
    WHERE m.status = 'active' AND m.role <> 'guest'
      AND (m.role IN ('owner', 'admin') OR pm.id IS NOT NULL
           OR p.visibility = 'workspace' AND m.all_projects)
"""


async def _saved() -> list[set[tuple]]:
    async with engine.connect() as connection:
        statements = [f"SELECT {names} FROM {table}" for table, names in EVERYBODY.items()]
        return [
            {tuple(row) for row in await connection.execute(text(statement))}
            for statement in [*statements, REACHED]
        ]


async def test_everybody_has_the_same_access_after_the_migration_and_back(world: World) -> None:
    config = Config(BACKEND_DIR / "alembic.ini")
    owner = world.owner.client
    await limit(world, world.viewer, world.general)
    await owner.post(
        f"/projects/{world.secret}/members",
        json={"user_id": str(world.editor.id), "role": "viewer"},
    )
    group = await owner.post(
        f"/workspaces/{world.acme}/mention-groups",
        json={"name": "design", "member_ids": [str(world.viewer.id), str(world.editor.id)]},
    )
    assert group.status_code == 201, group.text
    before = await _saved()
    listed = (await owner.get(f"/workspaces/{world.acme}/mention-groups")).json()
    try:
        await asyncio.to_thread(command.downgrade, config, BEFORE)
        assert await _saved() == before
        async with engine.begin() as connection:
            old = await connection.execute(text("SELECT id, name, member_ids FROM mention_groups"))
            assert [tuple(row) for row in old] == [
                (uuid.UUID(group.json()["id"]), "design", [world.viewer.id, world.editor.id])
            ]
            # Somebody who left and somebody twice, as a list of ids can hold.
            await connection.execute(
                text("UPDATE mention_groups SET member_ids = member_ids || :more"),
                {"more": [uuid.uuid4(), world.viewer.id]},
            )
    finally:
        await asyncio.to_thread(command.upgrade, config, "head")
    assert await _saved() == before
    assert (await owner.get(f"/workspaces/{world.acme}/mention-groups")).json() == listed


async def test_the_migrations_do_not_hold_the_members_while_they_go_on(world: World) -> None:
    """Each step waits a moment for its locks and gives them back before the next one: people
    keep working on the version before."""
    config = Config(BACKEND_DIR / "alembic.ini")
    url = engine.url.set(drivername="postgresql").render_as_string(hide_password=False)
    patient, holding, reading = [], [], []

    def watch(connection, cursor, statement: str, *_) -> None:
        words = statement.split()
        if words[0] not in ("ALTER", "CREATE", "DROP", "LOCK", "INSERT", "UPDATE", "DELETE"):
            return
        if "alembic_version" in statement:
            return
        changes = words[0] in ("ALTER", "LOCK") or words[:2] == ["DROP", "TABLE"]
        with psycopg.connect(url, autocommit=True) as other:
            pid = connection.connection.driver_connection.info.backend_pid
            held = other.execute(
                "SELECT count(*) FROM pg_locks WHERE pid = %s AND granted "
                "AND relation = 'workspace_members'::regclass AND mode IN "
                "('ShareRowExclusiveLock', 'ExclusiveLock', 'AccessExclusiveLock')",
                [pid],
            ).fetchone()[0]
        # The tables of the groups are made together, and are empty.
        its_own = "_members" in statement or (
            words[0] in ("CREATE", "DROP") and "group" in words[2]
        )
        if held and not its_own:
            holding.append(statement)
        if "CONCURRENTLY" not in statement and "VALIDATE" not in statement and changes:
            cursor.execute("SHOW lock_timeout")
            if cursor.fetchone()[0] == "0":
                patient.append(statement)
        if words[:2] == ["DROP", "INDEX"] and words[2] != "CONCURRENTLY":
            holding.append(statement)
        # A rule is added without reading the rows there, which is done after it on its own.
        rule = "FOREIGN KEY" in statement or "CHECK" in statement
        people = words[0] == "ALTER" and ("_members" in words[2] or words[2] == "invites")
        if people and rule and "NOT VALID" not in statement:
            reading.append(statement)

    try:
        event.listen(Engine, "before_cursor_execute", watch)
        await asyncio.to_thread(command.downgrade, config, "e7a3c5d81f26")
        # The way back is one transaction, so that a step that refuses undoes it whole.
        assert all("DROP INDEX" not in statement for statement in holding)
        holding.clear()
        reading.clear()
        # As after a run stopped halfway: what it did is found there.
        await run_migration("a1d7e4c85f30")
    finally:
        await asyncio.to_thread(command.upgrade, config, "head")
        event.remove(Engine, "before_cursor_execute", watch)
    assert (patient, holding, reading) == ([], [], [])
    async with SessionLocal() as session:
        unread = text("SELECT conname FROM pg_constraint WHERE NOT convalidated")
        assert (await session.scalars(unread)).all() == []


async def test_on_the_way_back_nobody_gains(world: World) -> None:
    config = Config(BACKEND_DIR / "alembic.ini")
    editor, viewer = world.editor, world.viewer
    before = await _saved()
    await group_of(
        world, "g", viewer, role=Role.EDITOR, clearance=20, projects={world.secret: Role.ADMIN}
    )
    # With an end: it could no longer come.
    async with SessionLocal() as session:
        await access.add_to_projects(
            session, uuid.UUID(world.acme), editor.id, {uuid.UUID(world.secret): None}
        )
        await session.execute(
            update(ProjectMember)
            .where(ProjectMember.user_id == editor.id)
            .values(ends_at=datetime.now(UTC) + SOON)
        )
        await access.settle(session, uuid.UUID(world.acme), [editor.id], reason="end")
        await session.commit()
    try:
        await asyncio.to_thread(command.downgrade, config, BEFORE)
        assert await _saved() == before
    finally:
        await asyncio.to_thread(command.upgrade, config, "head")


async def test_the_columns_of_the_screens_change_nobodys_access(world: World) -> None:
    """Row for row, whatever each table held before the migration it holds after, and back."""
    config = Config(BACKEND_DIR / "alembic.ini")
    await limit(world, world.viewer, world.general)
    projects = {world.secret: Role.ADMIN}
    await group_of(world, "g", world.editor, clearance=20, projects=projects)
    later = datetime.now(UTC) + SOON
    await group_of(world, "h", world.viewer, role=Role.EDITOR, projects=projects, ends_at=later)
    tables = ("workspace_members", "project_members", "groups", "group_members", "group_projects")

    async def rows() -> dict[str, list[dict]]:
        async with engine.connect() as connection:
            found = {
                table: [
                    dict(row._mapping)
                    for row in await connection.execute(text(f"SELECT * FROM {table} ORDER BY id"))
                ]
                for table in tables
            }
            found["reached"] = sorted(map(str, await connection.execute(text(REACHED))))
            return found

    now = await rows()
    try:
        await asyncio.to_thread(command.downgrade, config, BEFORE_SCREENS)
        then = await rows()
        added = {"title", "told_end", "added_by_id", "is_external", "duties", "people_duty_adds"}
        for table in tables:
            assert [
                {name: value for name, value in row.items() if name in old}
                for row, old in zip(now[table], then[table], strict=True)
            ] == then[table]
            assert set(now[table][0]) - set(then[table][0]) <= added
        assert then["reached"] == now["reached"]
    finally:
        await asyncio.to_thread(command.upgrade, config, "head")
    after = await rows()
    for table in tables:
        for row in now[table]:
            if table == "project_members":
                # Who added them is not in the tables of before.
                row["added_by_id"] = None
    assert after == now


async def test_on_the_way_back_an_external_person_sees_nobody(world: World) -> None:
    config = Config(BACKEND_DIR / "alembic.ini")
    await limit(world, world.viewer, world.general)
    async with SessionLocal() as session:
        member = await session.scalar(
            select(WorkspaceMember).where(_membership(world, world.viewer))
        )
        await access.give(session, member, is_external=True)
        await session.commit()
    try:
        await asyncio.to_thread(command.downgrade, config, BEFORE_SCREENS)
    finally:
        await asyncio.to_thread(command.upgrade, config, "head")
    assert await reach(world, world.viewer) == {}


async def test_the_second_calculation_sees_a_difference(world: World) -> None:
    async with SessionLocal() as session:
        await session.execute(
            update(WorkspaceMember).where(_membership(world, world.viewer)).values(role=Role.EDITOR)
        )
        [found] = await access_check.differences(session, uuid.UUID(world.acme))
        assert (found.user_id, found.expected["role"]) == (world.viewer.id, Role.VIEWER)
        await session.rollback()


async def test_a_person_gone_from_the_workspace_is_out_of_its_groups(world: World) -> None:
    group = await group_of(world, "g", world.editor, clearance=20)
    gone = await world.owner.client.delete(f"/workspaces/{world.acme}/members/{world.editor.id}")
    assert gone.status_code == 204
    async with SessionLocal() as session:
        assert not await session.scalar(select(GroupMember.id).where(GroupMember.group_id == group))
