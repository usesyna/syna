"""What a workspace lets people do (``permissions.ensure_may``): each way of doing it follows
the setting, and none goes around it."""

import ast
import asyncio
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from httpx import Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import syna
from syna import permissions
from syna.agents import credential
from syna.agents.models import AgentRun
from syna.automations import database_rules
from syna.db import SessionLocal
from syna.workspaces import settings, tasks
from syna.workspaces.models import Action, GroupMember, ProjectMember, Workspace

from .agents_support import create_agent
from .agents_support import setup as agent_setup
from .conftest import Actor, Api, World, wait_until_blocked
from .connection_fakes import Scenario, install, load
from .database_support import create_database
from .mcp_support import call, connect
from .search_support import run_jobs
from .test_access import in_the_past, reach
from .test_ask_agent import ScriptedAgent, agent  # noqa: F401
from .test_connections_api import activate, create
from .test_database_forms import intake  # noqa: F401
from .test_database_forms import publish as publish_form
from .test_exports import request as request_export
from .test_exports import storage_dir  # noqa: F401
from .test_groups import change, groups_of, new_group, person, url
from .test_guests import channel, guest  # noqa: F401
from .test_oauth import approved_code, authorize, http_client, pkce, register, request_of
from .test_sharing import page, preview, publish, read
from .test_sites import PUBLIC
from .test_sites import publish as publish_site

NOT_ALLOWED = (403, "permission.not_allowed_here")


async def switch(
    world: World, *, existing: str = "stop", actor: Actor | None = None, **fields
) -> dict:
    response = await (actor or world.owner).client.patch(
        f"/workspaces/{world.acme}/settings", json=fields, params={"existing": existing}
    )
    assert response.status_code == 200, response.text
    return response.json()


async def to_group(world: World, action: Action, *people: Actor) -> dict:
    """Only the people of a new group may do it."""
    group = await new_group(world, f"May {action.name.lower()}", *people)
    await switch(world, **{action: "groups", "allowed_groups": {action: [group["id"]]}})
    return group


def refusal(response: Response) -> tuple[int, str | None]:
    is_json = "json" in response.headers.get("content-type", "")
    return response.status_code, response.json().get("code") if is_json else None


async def create_project(actor: Actor, world: World, **fields) -> Response:
    return await actor.client.post(
        f"/workspaces/{world.acme}/projects",
        json={"name": "Ours", "default_level_rank": 0, **fields},
    )


# --- No way around ----------------------------------------------------------------

# What makes each thing a switch is about, and the check in the function that makes it; or why
# none is asked there.
MADE_IN: dict[str, dict[str, str]] = {
    "Project": {
        "workspaces/service.py:create_project": "ensure_may",
        "workspaces/service.py:create_workspace": "the first project of a new workspace",
        "atlassian_import/jira/backup.py:projects": "a project of Jira, as its backup says it",
    },
    "PublicLink": {"sharing/service.py:create_link": "_ensure_confirmed"},
    "PublicSite": {
        "sites/service.py:_preview": "ensure_may",
        "sites/service.py:publish": "_preview",
    },
    "Connection": {
        "connections/service.py:create_connection": "ensure_may",
        "pages/realtime.py:serve": "a socket",
        "realtime/hub.py:serve": "a stream",
    },
    "Agent": {"agents/service.py:create": "ensure_may"},
    "Export": {
        "exports/service.py:request_export": "ensure_can_export",
        "slack_import/export.py:open_export": "the archive of Slack that is read",
    },
    "PersonalAccessToken": {
        "auth/service.py:create_access_token": "ensure_may_connect",
        "agents/credential.py:issue": "of a run of an agent, whose sponsor may_run",
        "messaging/bots.py:create_token": "of a bot of the admins",
    },
    "export_csv": {"databases/router.py:export_database_csv": "asked by export_csv"},
    "rows_csv": {
        "databases/csvio.py:export_csv": "ensure_may",
        "exports/service.py:_write_rows": "in an export that was asked for",
    },
    # The one place a project is written without the switch, and who uses it.
    "by_system": {
        "workspaces/trash.py:move_to_trash": "a workspace always has a project",
        "atlassian_import/places.py:make": "of an import, which only admins run",
    },
}


def _functions() -> dict[str, set[str]]:
    """Each function of the product, with the names it calls and the arguments it names."""
    source = Path(syna.__file__).parent
    found: dict[str, set[str]] = {}
    for path in source.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            names = set()
            for one in ast.walk(node):
                if isinstance(one, ast.Call):
                    names.add(getattr(one.func, "id", None) or getattr(one.func, "attr", ""))
                    names |= {keyword.arg or "" for keyword in one.keywords}
            # A method and a function of one name count as one.
            found.setdefault(f"{path.relative_to(source)}:{node.name}", set()).update(names)
    return found


def test_what_a_switch_is_about_is_made_only_where_it_is_asked() -> None:
    functions = _functions()
    for made, places in MADE_IN.items():
        assert {name for name, calls in functions.items() if made in calls} == places.keys(), made
        for place, check in places.items():
            if check.isidentifier():
                assert check in functions[place], (made, place)


def test_every_setting_belongs_to_somebody() -> None:
    declared = (settings.DUTY_OF.keys(), settings.OF_ADMINS, settings.READ_ONLY)
    fields = set(settings.WorkspaceSettings.model_fields)
    assert set().union(*declared) == fields
    assert sum(map(len, declared)) == len(fields)


# --- Who may, for every action -------------------------------------------------------


async def _may(db: AsyncSession, world: World, actor: Actor, action: Action) -> bool:
    access = await permissions.get_workspace_access(db, actor.principal, uuid.UUID(world.acme))
    assert access is not None
    return await permissions.is_allowed(db, access, action)


@pytest.mark.parametrize("action", list(Action))
async def test_each_choice_lets_whom_it_says(
    db: AsyncSession, world: World, action: Action
) -> None:
    people = [world.owner, world.admin, world.editor, world.viewer]
    base = permissions._ACTIONS[action][1]

    async def allowed() -> list[bool]:
        await db.rollback()
        return [await _may(db, world, one, action) for one in people]

    async def set_to(who: str, status: int = 200) -> None:
        response = await world.owner.client.patch(
            f"/workspaces/{world.acme}/settings", json={action: who}
        )
        assert response.status_code == status, response.text

    await set_to("off")
    # Not even the owner.
    assert await allowed() == [False, False, False, False]
    await set_to("admins")
    assert await allowed() == [True, True, False, False]
    if action is Action.GUESTS:
        await set_to("editors", 422)
    else:
        await set_to("editors")
        assert await allowed() == [True, True, True, False]
    if action in (Action.EXPORT, Action.CONNECT_APPS):
        await set_to("everyone")
        assert await allowed() == [True, True, True, True]
    else:
        await set_to("everyone", 422)
    # With no group chosen, nobody but who administers; a group never gives the role.
    await set_to("groups")
    assert await allowed() == [True, True, False, False]
    group = await to_group(world, action, world.viewer, world.editor)
    assert await allowed() == [True, True, True, permissions.Role.VIEWER.at_least(base)]
    await change(world, group, people=[])
    assert await allowed() == [True, True, False, False]


async def test_two_groups_where_one_lets_are_enough(db: AsyncSession, world: World) -> None:
    lets = await new_group(world, "Lets", world.editor)
    await new_group(world, "Other", world.editor)
    await switch(world, create_projects="groups", allowed_groups={"create_projects": [lets["id"]]})
    assert await _may(db, world, world.editor, Action.CREATE_PROJECTS)


async def test_a_switch_is_changed_by_who_administers_in_the_browser(
    api: Api, world: World
) -> None:
    url = f"/workspaces/{world.acme}/settings"
    refused = await world.editor.client.patch(url, json={"create_projects": "editors"})
    assert refused.status_code == 403
    token, _ = await api.token(world.owner)
    for body in ({"create_projects": "editors"}, {"allowed_groups": {}}, {"kept": {}}):
        response = await token.patch(url, json=body)
        if body != {"allowed_groups": {}}:
            assert response.status_code in (403, 422), response.text
    kept = await world.owner.client.patch(url, json={"kept": {"export": [str(world.editor.id)]}})
    assert refusal(kept) == (422, "settings.kept_read_only")
    unknown = await world.owner.client.patch(
        url, json={"allowed_groups": {"export": [str(uuid.uuid4())]}}
    )
    assert refusal(unknown) == (404, "group.not_found")


@pytest.mark.parametrize("way", ["switch", "model"])
async def test_two_changes_of_the_settings_at_once_both_stay(world: World, way: str) -> None:
    client, url = world.owner.client, f"/workspaces/{world.acme}"
    async with SessionLocal() as other:
        workspace = await other.get_one(
            Workspace, uuid.UUID(world.acme), with_for_update={"key_share": True}
        )
        workspace.settings = {**workspace.settings, "stale_page_days": 30}
        await other.flush()
        if way == "switch":
            request = client.patch(f"{url}/settings", json={"create_projects": "editors"})
        else:
            body = {"provider": "openai_compatible", "model": "small"}
            request = client.put(f"{url}/models/chat", json=body)
        task = asyncio.create_task(request)
        await wait_until_blocked(task)
        assert not task.done()
        await other.commit()
    response = await task
    assert response.status_code == 200, response.text
    saved = (await client.get(f"{url}/settings")).json()
    assert saved["stale_page_days"] == 30
    if way == "switch":
        assert saved["create_projects"] == "editors"


async def test_a_group_that_is_gone_is_chosen_for_nothing(world: World) -> None:
    group = await to_group(world, Action.CREATE_PROJECTS, world.editor)
    stays = await new_group(world, "Stays")
    await switch(world, allowed_groups={"export": [group["id"], stays["id"]]})
    path = f"/workspaces/{world.acme}/groups/{group['id']}"
    response = await world.owner.client.delete(path)
    if response.status_code == 409:
        confirm = response.json()["params"]["change"]["confirm"]
        response = await world.owner.client.delete(path, params={"confirm": confirm})
    assert response.status_code == 204, response.text
    found = (await world.owner.client.get(f"/workspaces/{world.acme}/settings")).json()
    assert found["allowed_groups"] == {"create_projects": [], "export": [stays["id"]]}
    # What was chosen can be sent back as it is.
    await switch(world, allowed_groups=found["allowed_groups"])


# --- Creating projects ------------------------------------------------------------------


async def test_projects_are_created_by_who_may_in_every_way(
    api: Api, db: AsyncSession, world: World
) -> None:
    token, created = await api.token(world.editor)
    everywhere = {
        "web": lambda: create_project(world.editor, world),
        "token": lambda: token.post(
            f"/workspaces/{world.acme}/projects", json={"name": "Ours", "default_level_rank": 0}
        ),
    }
    for way, attempt in everywhere.items():
        response = await attempt()
        assert refusal(response) == NOT_ALLOWED, way
        assert response.json()["params"] == {
            "action": "create_projects",
            "who": "admins",
            "workspace_id": world.acme,
        }
    async with connect(created["token"]) as client:
        result = await call(client, "create_project", workspace_id=world.acme, name="Ours")
        assert result.error["code"] == "permission.not_allowed_here"

    await to_group(world, Action.CREATE_PROJECTS, world.editor)
    for way, attempt in everywhere.items():
        assert (await attempt()).status_code == 201, way
    async with connect(created["token"]) as client:
        assert not (
            await call(client, "create_project", workspace_id=world.acme, name="Ours")
        ).is_error
    # Reading is not enough, in a group or not.
    assert (await create_project(world.viewer, world)).status_code == 403


async def test_who_creates_a_private_project_opens_and_administers_it(
    db: AsyncSession, world: World
) -> None:
    await switch(world, create_projects="editors")
    made = await create_project(world.editor, world, visibility="private")
    assert (made.status_code, made.json()["role"]) == (201, "admin")
    project_id = made.json()["id"]
    assert (await world.editor.client.get(f"/projects/{project_id}")).json()["role"] == "admin"
    renamed = await world.editor.client.patch(f"/projects/{project_id}", json={"name": "Mine"})
    assert renamed.status_code == 200
    # Of an admin nothing is written: they open every project already.
    other = (await create_project(world.admin, world, visibility="private")).json()["id"]
    assert (
        await db.scalar(
            select(ProjectMember.id).where(ProjectMember.project_id == uuid.UUID(other))
        )
        is None
    )


async def test_who_is_external_creates_no_project_nor_agent(world: World) -> None:
    await switch(world, create_projects="editors", create_agents="editors")
    limited = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}",
        json={
            "all_projects": False,
            "projects": [{"project_id": world.general, "role": "editor"}],
            "is_external": True,
        },
    )
    assert limited.status_code == 200, limited.text
    assert refusal(await create_project(world.editor, world)) == NOT_ALLOWED
    made = await world.editor.client.post(
        f"/workspaces/{world.acme}/agents", json=agent_setup(world)
    )
    assert refusal(made) == NOT_ALLOWED


def test_a_rule_creates_a_project_only_for_who_may() -> None:
    """What the rule does is in ``test_automations_database_rows``; it asks before it starts."""
    functions = _functions()
    module = Path(database_rules.__file__).name
    assert "is_allowed" in functions[f"automations/{module}:_create_project"]


# --- Publishing -----------------------------------------------------------------------


@pytest.fixture
async def published(world: World) -> dict[str, str]:
    """A link and a site of the editor, open to anybody."""
    await switch(world, public_links="editors")
    made = await page(world.editor, world.general, level_rank=0)
    link = await publish(world.editor, made["id"])
    await publish_site(world)
    return {"page": made["id"], "token": link["link"]["url"].rsplit("/", 1)[1]}


async def test_publishing_follows_the_group_in_every_way(
    world: World, published: dict[str, str]
) -> None:
    await to_group(world, Action.PUBLISH, world.viewer)
    other = await page(world.editor, world.general, "Other", level_rank=0)
    ways: list[Callable] = [
        lambda: world.editor.client.post(
            f"/pages/{other['id']}/public-link", json={"confirm": True}
        ),
        lambda: world.editor.client.post(f"/projects/{world.general}/site/preview", json={}),
    ]
    assert refusal(await ways[0]()) == NOT_ALLOWED
    site = await world.editor.client.post(
        f"/projects/{world.general}/site/preview",
        json={"slug": "other", "title": "Other", "include_databases": False},
    )
    assert site.status_code in (403, 422), site.text
    state = await world.editor.client.get(f"/projects/{world.general}/site")
    assert state.json()["can_publish"] is False
    # In the group, whoever only reads still publishes nothing.
    own = await world.viewer.client.post(
        f"/pages/{other['id']}/public-link", json={"confirm": True}
    )
    assert own.status_code == 403


async def test_what_is_public_stops_or_is_left(
    api: Api, world: World, published: dict[str, str]
) -> None:
    anonymous = api.client()

    async def open_() -> tuple[int, int]:
        link = await read(anonymous, published["token"])
        return link.status_code, (await anonymous.get(PUBLIC)).status_code

    assert await open_() == (200, 200)
    shown = await world.owner.client.post(
        f"/workspaces/{world.acme}/settings/preview", json={"public_links": "admins"}
    )
    assert shown.json() == [{"action": "public_links", "people": 1, "things": 2}]
    # Looking changes nothing.
    current = await world.owner.client.get(f"/workspaces/{world.acme}/settings")
    assert current.json()["public_links"] == "editors"
    assert await open_() == (200, 200)

    left = await switch(world, existing="keep", public_links="admins")
    assert left["kept"] == {"public_links": [str(world.editor.id)]}
    assert await open_() == (200, 200)
    # Left as it is: nothing new.
    refused = await world.editor.client.post(
        f"/pages/{published['page']}/public-link/preview", json={}
    )
    assert refused.status_code == 403
    # Off for everybody, and what is there stays when it is said again.
    await switch(world, existing="keep", public_links="off")
    assert await open_() == (200, 200)
    # The choice is made again with each change, and now it stops.
    stopped = await switch(world, public_links="admins")
    assert stopped["kept"] == {}
    assert await open_() == (404, 404)


@pytest.mark.parametrize("state", ["there", "suspended", "trashed"])
@pytest.mark.parametrize("who", ["off", "admins", "groups"])
async def test_what_stopped_stays_so_when_it_is_allowed_again(
    api: Api, world: World, published: dict[str, str], who: str, state: str
) -> None:
    owner, anonymous = world.owner.client, api.client()
    member = f"/workspaces/{world.acme}/members/{world.editor.id}"
    # Also what nobody opens while the choice is made.
    if state == "suspended":
        await owner.patch(member, json={"status": "suspended"})
    elif state == "trashed":
        gone = await owner.post(f"/trash/project/{world.general}", json={"name": "General"})
        assert gone.status_code < 300, gone.text
    await switch(world, public_links=who)
    await switch(world, public_links="editors")
    if state == "suspended":
        await owner.patch(member, json={"status": "active"})
    elif state == "trashed":
        back = await owner.post(f"/trash/project/{world.general}/restore")
        assert back.status_code < 300, back.text
    assert (await read(anonymous, published["token"])).status_code == 404
    assert (await anonymous.get(PUBLIC)).status_code == 404


@pytest.mark.parametrize("state", ["suspended", "trashed"])
@pytest.mark.parametrize("who", ["off", "admins"])
async def test_what_nobody_opens_now_is_left_too(
    api: Api, world: World, published: dict[str, str], who: str, state: str
) -> None:
    owner, anonymous = world.owner.client, api.client()
    member = f"/workspaces/{world.acme}/members/{world.editor.id}"
    if state == "suspended":
        await owner.patch(member, json={"status": "suspended"})
    else:
        gone = await owner.post(f"/trash/project/{world.general}", json={"name": "General"})
        assert gone.status_code < 300, gone.text
    # Asked about first: it would stop for good.
    asked = await owner.post(
        f"/workspaces/{world.acme}/settings/preview", json={"public_links": who}
    )
    assert asked.json() == [{"action": "public_links", "people": 1, "things": 2}]
    left = await switch(world, existing="keep", public_links=who)
    assert left["kept"] == {"public_links": [str(world.editor.id)]}
    if state == "suspended":
        await owner.patch(member, json={"status": "active"})
    else:
        back = await owner.post(f"/trash/project/{world.general}/restore")
        assert back.status_code < 300, back.text
    assert (await read(anonymous, published["token"])).status_code == 200
    assert (await anonymous.get(PUBLIC)).status_code == 200


async def test_only_what_a_choice_of_groups_no_longer_lets_stops(
    api: Api, world: World, published: dict[str, str]
) -> None:
    async def is_open() -> bool:
        return (await read(api.client(), published["token"])).status_code == 200

    first = await new_group(world, "First", world.editor)
    other = await new_group(world, "Other")
    await switch(
        world, public_links="groups", allowed_groups={"public_links": [first["id"], other["id"]]}
    )
    assert await is_open()
    await switch(world, allowed_groups={"public_links": [first["id"]]})
    assert await is_open()
    await switch(world, allowed_groups={"public_links": [other["id"]]})
    await switch(world, allowed_groups={"public_links": [first["id"], other["id"]]})
    assert not await is_open()


async def test_what_is_left_ends_with_the_access_of_the_person(
    api: Api, world: World, published: dict[str, str]
) -> None:
    await switch(world, existing="keep", public_links="admins")
    await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}", json={"role": "viewer"}
    )
    assert (await read(api.client(), published["token"])).status_code == 404


async def test_a_form_stops_or_is_left(
    api: Api,
    world: World,
    intake: dict,  # noqa: F811
) -> None:
    form = intake
    path = await publish_form(world.editor, form["manager"])
    anonymous = api.client()
    assert (await anonymous.get(path)).status_code == 200
    await switch(world, existing="keep", public_links="off")
    assert (await anonymous.get(path)).status_code == 200
    await switch(world, public_links="admins")
    assert (await anonymous.get(path)).status_code == 404
    # For good, also when they may again.
    await switch(world, public_links="editors")
    assert (await anonymous.get(path)).status_code == 404
    await switch(world, public_links="admins")
    denied = await world.editor.client.get(f"{form['manager']}/public-preview")
    assert denied.status_code == 403


# --- Exporting --------------------------------------------------------------------------


async def test_nothing_is_exported_by_who_may_not(
    api: Api,
    world: World,
    storage_dir: Path,  # noqa: F811
) -> None:
    added = await world.owner.client.post(
        f"/projects/{world.general}/members",
        json={"user_id": str(world.editor.id), "role": "admin"},
    )
    assert added.status_code == 201, added.text
    database = await create_database(world.editor, world.general)
    csv = f"/databases/{database['id']}/export"
    token, _ = await api.token(world.editor)
    ready = await request_export(world.editor, world.acme, project_id=world.general)
    assert (await world.editor.client.get(csv)).status_code == 200

    await switch(world, export="admins")
    for attempt in (
        world.editor.client.get(csv),
        token.get(csv),
        world.editor.client.post(
            f"/workspaces/{world.acme}/exports", json={"project_id": world.general}
        ),
    ):
        assert refusal(await attempt) == NOT_ALLOWED
    # What was asked for before is not finished, nor handed over.
    await run_jobs()
    download = await world.editor.client.get(f"/exports/{ready['id']}/download")
    assert download.status_code >= 400
    assert (await world.owner.client.get(csv)).status_code == 200
    await switch(world, export="off")
    assert refusal(await world.owner.client.get(csv)) == NOT_ALLOWED
    whole = await world.owner.client.post(f"/workspaces/{world.acme}/exports", json={})
    assert refusal(whole) == NOT_ALLOWED


# --- Inviting guests ----------------------------------------------------------------------


async def test_guests_are_brought_by_the_group_where_it_manages(
    world: World,
    channel: dict,  # noqa: F811
) -> None:
    url = f"/workspaces/{world.acme}/guests"
    body = {"emails": ["new@partner.example.com"], "conversation_ids": [channel["id"]]}
    assert (await world.editor.client.post(url, json=body)).status_code == 403
    await to_group(world, Action.GUESTS, world.editor, world.viewer)
    assert (await world.editor.client.post(url, json=body)).status_code == 201
    # A group does not make anybody manage a channel.
    assert (await world.viewer.client.post(url, json=body)).status_code in (403, 404)
    await switch(world, guests="off")
    assert (await world.owner.client.post(url, json=body)).status_code == 403


# --- Sources of one's own -------------------------------------------------------------------


@pytest.fixture
def scenario(monkeypatch: pytest.MonkeyPatch) -> Scenario:
    return install(monkeypatch)


async def test_sources_stop_or_are_left(world: World, scenario: Scenario, db: AsyncSession) -> None:
    mine = await activate(world.editor, await create(world.editor, world.acme, scope="personal"))
    shared = await activate(world.admin, await create(world.admin, world.acme))
    body = {"connector": "fake", "name": "Mine", "scope": "personal"}
    url = f"/workspaces/{world.acme}/connections"

    await switch(world, existing="keep", personal_sources="admins")
    assert (await load(db, mine["id"])).state == "active"
    assert refusal(await world.editor.client.post(url, json=body)) == NOT_ALLOWED
    changed = await world.editor.client.patch(f"/connections/{mine['id']}", json={"name": "More"})
    assert refusal(changed) == NOT_ALLOWED

    # For good, also when they may again before the jobs run.
    await switch(world, personal_sources="off")
    await switch(world, personal_sources="editors")
    await run_jobs()
    assert (await load(db, mine["id"])).state == "paused"
    await switch(world, personal_sources="off")
    assert (await load(db, mine["id"])).state == "paused"
    assert (await load(db, shared["id"])).state == "active"
    for step in ("resume", "sync", "activate", "retry"):
        response = await world.editor.client.post(f"/connections/{mine['id']}/{step}")
        assert response.status_code >= 400, step
    action = await world.editor.client.post(
        f"/connections/{mine['id']}/actions/create_note", json={"input": {"title": "x"}}
    )
    assert action.status_code >= 400, action.text
    # Stopping it for good stays with the person.
    assert (
        await world.editor.client.delete(f"/connections/{mine['id']}?items=keep")
    ).status_code < 300


@pytest.mark.parametrize("first", ["the end", "a change", "the deletion"])
async def test_a_source_ends_with_the_place_that_let_it(
    world: World, scenario: Scenario, db: AsyncSession, first: str
) -> None:
    group = await to_group(world, Action.PERSONAL_SOURCES, world.editor)
    until = (datetime.now(UTC) + timedelta(days=5)).date().isoformat()
    await change(world, group, people=[person(world.editor, ends_on=until)])
    mine = await activate(world.editor, await create(world.editor, world.acme, scope="personal"))
    await run_jobs()
    assert (await load(db, mine["id"])).state == "active"
    # Nothing they open changes with it.
    await in_the_past(GroupMember, GroupMember.user_id == world.editor.id)
    [group] = await groups_of(world, world.owner)
    if first == "a change":
        await change(world, group, name="Others")
    elif first == "the deletion":
        gone = await world.owner.client.delete(url(world, group))
        assert gone.status_code == 204, gone.text
    await tasks.end_access.func()
    await run_jobs()
    assert (await load(db, mine["id"])).state == "paused"


# --- Applications ----------------------------------------------------------------------------


async def test_applications_stop_at_once_and_reach_nothing(api: Api, world: World) -> None:
    everywhere, whole = await api.token(world.editor)
    here, _ = await api.token(world.editor, workspace_id=world.acme)
    admin, _ = await api.token(world.admin)
    # Left or stopped, an application does not go on.
    changed = await switch(world, existing="keep", connect_apps="admins")
    assert changed["kept"] == {}

    for client in (everywhere, here):
        response = await client.get(f"/workspaces/{world.acme}/projects")
        assert refusal(response) == NOT_ALLOWED
        assert refusal(await client.get(f"/projects/{world.general}")) == NOT_ALLOWED
        assert world.acme not in (await client.get("/workspaces")).text
        assert world.general not in (await client.get("/me/projects")).text
    # Another workspace is not concerned, nor who still may.
    assert (await everywhere.get(f"/workspaces/{world.other}/projects")).status_code == 200
    assert (await admin.get(f"/projects/{world.general}")).status_code == 200
    async with connect(whole["token"]) as client:
        result = await call(client, "list_projects", workspace_id=world.acme)
        assert world.general not in result.text
        await page(world.editor, world.general, "Heron")
        found = await call(client, "search", query="Heron", workspace_id=world.acme)
        assert world.general not in found.dump()

    # The person works as before, and connects nothing new.
    assert (await world.editor.client.get(f"/projects/{world.general}")).status_code == 200
    new = await world.editor.client.post(
        "/auth/tokens", json={"name": "New", "workspace_id": world.acme}
    )
    assert refusal(new) == NOT_ALLOWED
    async with http_client() as http:
        client = await register(http)
        _, challenge = pkce()
        asked = request_of(await authorize(http, client["client_id"], challenge))
        approved = await world.editor.client.post(
            f"/oauth/requests/{asked}/approve",
            json={
                "workspace_id": world.acme,
                "read_only": False,
                "include_conversations": False,
            },
        )
        assert refusal(approved) == NOT_ALLOWED
        assert await approved_code(world.admin, asked)

    # Nothing was deleted: allowed again, it works again.
    await switch(world, connect_apps="everyone")
    assert (await everywhere.get(f"/projects/{world.general}")).status_code == 200


async def test_the_application_of_a_group_ends_with_the_group(api: Api, world: World) -> None:
    group = await to_group(world, Action.CONNECT_APPS, world.editor)
    client, _ = await api.token(world.editor)
    assert (await client.get(f"/projects/{world.general}")).status_code == 200
    await change(world, group, people=[person(world.viewer)])
    assert refusal(await client.get(f"/projects/{world.general}")) == NOT_ALLOWED


# --- Agents ------------------------------------------------------------------------------------


async def test_agents_stop_or_are_left(
    db: AsyncSession,
    world: World,
    agent: ScriptedAgent,  # noqa: F811
) -> None:
    url = f"/workspaces/{world.acme}/agents"
    assert refusal(await world.editor.client.post(url, json=agent_setup(world))) == NOT_ALLOWED
    group = await to_group(world, Action.CREATE_AGENTS, world.editor)
    mine = await create_agent(world.editor, world)
    # Each their own.
    others = await create_agent(world.owner, world, name="Of the owner")
    denied = await world.editor.client.put(
        f"/agents/{others['id']}", json=agent_setup(world, name="Taken")
    )
    assert denied.status_code == 403
    assert (await world.owner.client.get(f"/agents/{mine['id']}")).json()["enabled"] is True

    await switch(world, existing="keep", create_agents="admins")
    assert (await world.owner.client.get(f"/agents/{mine['id']}")).json()["enabled"] is True
    refused = await world.editor.client.put(
        f"/agents/{mine['id']}", json=agent_setup(world, name="More")
    )
    assert refused.status_code == 403

    await switch(world, create_agents="groups", allowed_groups={"create_agents": [group["id"]]})
    assert (await world.owner.client.get(f"/agents/{mine['id']}")).json()["enabled"] is True
    # Out of the group, the agent does not start again, whatever the settings say.
    await change(world, group, people=[])
    run = await world.owner.client.post(f"/agents/{mine['id']}/runs")
    assert run.status_code >= 400 or await _never_worked(db, run.json()["id"])
    own = (await world.owner.client.get(f"/agents/{others['id']}")).json()
    assert own["enabled"] is True


async def _never_worked(db: AsyncSession, run_id: str) -> bool:
    await run_jobs()
    run = await db.get_one(AgentRun, uuid.UUID(run_id))
    return run.status != "succeeded"


# --- An existing workspace -----------------------------------------------------------------------


async def test_a_workspace_that_never_chose_is_as_before(db: AsyncSession, world: World) -> None:
    workspace = await db.get_one(Workspace, uuid.UUID(world.acme))
    workspace.settings = {}
    await db.commit()
    who = {
        action: [
            await _may(db, world, one, action)
            for one in (world.owner, world.admin, world.editor, world.viewer)
        ]
        for action in Action
    }
    assert who == {
        Action.CREATE_PROJECTS: [True, True, False, False],
        Action.PUBLISH: [False, False, False, False],
        Action.EXPORT: [True, True, True, True],
        Action.GUESTS: [True, True, False, False],
        Action.PERSONAL_SOURCES: [True, True, True, False],
        Action.CONNECT_APPS: [True, True, True, True],
        Action.CREATE_AGENTS: [True, True, False, False],
    }
    assert set(await reach(world, world.editor)) == {world.general}


async def test_the_interface_is_told_what_it_can_offer(world: World) -> None:
    await switch(world, create_projects="editors", public_links="off", export="admins")

    async def needed(actor: Actor) -> dict:
        one = (await actor.client.get(f"/workspaces/{world.acme}")).json()
        [listed] = [
            w for w in (await actor.client.get("/workspaces")).json() if w["id"] == world.acme
        ]
        assert listed == one
        return one["role_needed"]

    shown = await needed(world.editor)
    assert (shown["create_projects"], shown["public_links"], shown["export"]) == (
        "editor",
        None,
        "admin",
    )
    await to_group(world, Action.EXPORT, world.editor)
    assert (await needed(world.editor))["export"] == "guest"
    assert (await needed(world.viewer))["export"] == "admin"


async def test_preview_of_a_page_link_is_refused_with_who_may(world: World) -> None:
    """The words of before for the choices of before."""
    made = await page(world.editor, world.general, level_rank=0)
    refused = await preview(world.editor, made["id"], 403)
    assert refused["code"] == "public_link.disabled"


async def test_what_was_left_going_stops_when_its_maker_comes_from_outside(
    world: World,
    agent: ScriptedAgent,  # noqa: F811
) -> None:
    await to_group(world, Action.CREATE_AGENTS, world.editor)
    await create_agent(world.editor, world)
    await switch(world, existing="keep", create_agents="admins")
    acme = uuid.UUID(world.acme)
    async with SessionLocal() as session:
        assert await credential.may_run(session, world.editor.id, acme)
    member = f"/workspaces/{world.acme}/members/{world.editor.id}"
    outside = await world.owner.client.patch(
        member,
        json={
            "all_projects": False,
            "is_external": True,
            "projects": [{"project_id": world.general, "role": None}],
        },
    )
    assert outside.is_success, outside.text
    async with SessionLocal() as session:
        assert not await credential.may_run(session, world.editor.id, acme)
