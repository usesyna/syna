"""Every way into Syna belongs to a duty, to a switch of the settings, to who administers, or
is said to be governed by none (``who_may``)."""

import ast
from collections.abc import Iterable
from pathlib import Path
from typing import get_args

from fastapi.routing import APIRoute, iter_route_contexts
from httpx import AsyncClient, Response
from pydantic import BaseModel

import syna
from syna.automations import schemas
from syna.main import app
from syna.mcp import tools
from syna.sharing.limits import public_limiter
from syna.workspaces.models import Action, Duty

from .conftest import Actor, Api, World
from .route_walk import Route, api_routes
from .test_switches import _functions
from .who_may import JOBS, ROUTES, STEPS, TOOLS

DECLARED = {
    (method, path): frozenset(kinds.split())
    for kinds, lines in ROUTES.items()
    for methods, path in (line.split() for line in lines.split("\n") if line)
    for method in methods.split(",")
}
# What a walk of everything must not do: end the session it walks with.
ENDS_THE_SESSION = {("POST", "/auth/logout"), ("DELETE", "/auth/sessions")}
# Makes something the first time only, then answers otherwise: of the person alone.
ONCE = {("POST", "/sample-workspace"), ("DELETE", "/sample-workspace")}


def _dependencies(dependant) -> Iterable:
    for one in dependant.dependencies:
        yield one.call
        yield from _dependencies(one)


def test_every_route_says_who_may_use_it() -> None:
    """A new route fails here until it is written in ``who_may``."""
    routes = {(route.method, route.path) for route in api_routes()}
    assert sorted(routes - DECLARED.keys()) == [], "who may use these is not said"
    assert sorted(DECLARED.keys() - routes) == [], "these are no longer there"
    known = {*Duty, *Action, "admin", "project_admin", "instance", "reach"}
    assert {kind for kinds in DECLARED.values() for kind in kinds} == known


def test_what_a_route_asks_first_is_what_is_said_of_it() -> None:
    wrong = {}
    for context in iter_route_contexts(app.routes):
        if not isinstance(route := context.original_route, APIRoute):
            continue
        asked = set()
        for call in _dependencies(route.dependant):
            if duty := getattr(call, "duty", None):
                asked.add(str(duty))
            if getattr(call, "minimum", None) in ("admin", "owner"):
                of_project = "require_project_role" in call.__qualname__
                asked.add("project_admin" if of_project else "admin")
        path = context.path_format.removeprefix("/api/v1")
        for method in context.methods - {"HEAD", "OPTIONS"}:
            said = DECLARED[method, path]
            if asked - said or (not asked and said & {"security"}):
                wrong[method, path] = (asked, said)
    assert wrong == {}


def _listed(table: dict[str, str]) -> list[str]:
    return [name for names in table.values() for name in names.split()]


def test_every_tool_says_who_may_use_it() -> None:
    """The tools of assistants and applications, of which an agent has some."""
    assert sorted(_listed(TOOLS)) == sorted(tools.TOOLS)
    functions = _functions()
    asked = functions["mcp/organisation.py:create_project"]
    assert "ensure_may" in asked


def test_every_step_of_an_automation_says_who_may() -> None:
    """A step added to the rules fails here until it says which switch it is about."""
    steps = {
        value
        for name, model in vars(schemas).items()
        if isinstance(model, type)
        and issubclass(model, BaseModel)
        and name.startswith("R")
        and "type" in model.model_fields
        and "Trigger" not in name
        for value in get_args(model.model_fields["type"].annotation)
    }
    assert sorted(_listed(STEPS)) == sorted(steps)


# What asks again, when a job works for a person whose right may be gone.
ASKED_BY = {
    "agents/tasks.py:run_agent": ("agents/credential.py:may_run", "is_allowed"),
    "automations/tasks.py:run_rule": (
        "automations/database_rules.py:_create_project",
        "is_allowed",
    ),
    "exports/tasks.py:build_export": ("exports/service.py:build", "ensure_can_export"),
    "connections/tasks.py:sync": ("connections/engine.py:_start", "pause_if_owner_lost"),
    "connections/tasks.py:apply_delivery": (
        "connections/engine.py:apply_delivery",
        "pause_if_owner_lost",
    ),
    "connections/tasks.py:file_waiting": ("connections/engine.py:file_waiting", "owner_problem"),
    "connections/tasks.py:check_owners": ("connections/engine.py:owner_problem", "is_allowed"),
}


def test_every_job_says_whose_right_it_asks_again() -> None:
    source = Path(syna.__file__).parent
    jobs = {
        f"{path.relative_to(source)}:{node.name}"
        for path in source.rglob("*.py")
        for node in ast.walk(ast.parse(path.read_text()))
        if isinstance(node, ast.AsyncFunctionDef | ast.FunctionDef)
        for one in node.decorator_list
        if isinstance(one, ast.Call)
        and (getattr(one.func, "attr", None) or getattr(one.func, "id", ""))
        in ("task", "periodic", "sweeper")
    }
    assert sorted(_listed(JOBS)) == sorted(jobs)
    functions = _functions()
    assert ASKED_BY.keys() == set(_listed({k: v for k, v in JOBS.items() if k != "reach"}))
    for job, (place, check) in ASKED_BY.items():
        assert check in functions[place], job


# --- Who gets past the door ---------------------------------------------------


def _outcome(response: Response) -> tuple[int, str | None]:
    if response.status_code < 400:
        return 200, None
    is_json = "json" in response.headers.get("content-type", "") and response.content
    return response.status_code, response.json().get("code") if is_json else None


async def _walk(client: AsyncClient, world: World) -> dict[tuple[str, str], tuple]:
    """What each route answers to a request without content, about things that are not there
    but the workspace, a project and a person."""
    values = {
        "workspace_id": world.acme,
        "project_id": world.general,
        "user_id": str(world.editor.id),
        "slot": "chat",
    }
    # A fast machine would meet the limit of requests on public addresses.
    public_limiter.clear()
    answers = {}
    for route in api_routes():
        key = (route.method, route.path)
        if key in ENDS_THE_SESSION | ONCE or route.path.startswith(
            ("/linked", "/google", "/auth/oidc")
        ):
            continue
        answers[key] = _outcome(await _ask(client, route, values))
    return answers


async def _ask(client: AsyncClient, route: Route, values: dict[str, str]) -> Response:
    body = {} if route.method in ("POST", "PUT", "PATCH") else None
    return await client.request(route.method, route.url(values), json=body)


async def _give(world: World, actor: Actor, *duties: Duty) -> None:
    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{actor.id}", json={"duties": list(duties)}
    )
    assert response.status_code == 200, response.text


async def test_a_duty_opens_its_routes_and_no_other(world: World) -> None:
    """The same person before and after: what answers otherwise is of the duty."""
    before = await _walk(world.viewer.client, world)
    for duty in Duty:
        await _give(world, world.viewer, duty)
        after = await _walk(world.viewer.client, world)
        opened = {key for key in after if after[key] != before[key]}
        refused = {key for key in opened if after[key][0] in (401, 403)}
        assert refused == set()
        assert {key: DECLARED[key] for key in opened if duty not in DECLARED[key]} == {}
        shut = {
            key: after[key]
            for key, kinds in DECLARED.items()
            if duty in kinds and after.get(key, (0,))[0] == 403
        }
        assert shut == {}, duty
        await _give(world, world.viewer)
    assert await _walk(world.viewer.client, world) == before


async def test_what_only_admins_open_is_said(world: World) -> None:
    editor = await _walk(world.editor.client, world)
    admin = await _walk(world.admin.client, world)
    hidden = {
        key: DECLARED[key]
        for key in admin
        if editor[key][0] == 403 != admin[key][0] and "reach" in DECLARED[key]
    }
    assert hidden == {}


async def test_the_app_opens_what_the_browser_opens(world: World, api: Api) -> None:
    """The Syna app of a person is that person: no route answers it otherwise."""
    for actor in (world.viewer, world.admin, world.owner):
        # What a walk changes, the first one does.
        await _walk(actor.client, world)
        in_app = await _walk(await api.app(actor), world)
        browser = await _walk(actor.client, world)
        assert {key for key in browser if in_app[key] != browser[key]} == set()
