"""Claude Code installs and hook requests use the same scoped token as MCP."""

import asyncio
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.parse import urlsplit
from uuid import uuid4
from zipfile import ZipFile

import pytest
from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event, select, update
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from syna.auth import service as auth_service
from syna.auth import token_locks
from syna.auth.models import PersonalAccessToken
from syna.claude_code import artifacts, hook_client, install_client
from syna.claude_code.models import ClaudeCodeBinding, ClaudeCodeInstall, ClaudeCodeTaskReport
from syna.config import get_settings
from syna.databases.models import DatabaseRow
from syna.db import SessionLocal, engine
from syna.main import app
from syna.mcp import authorization
from syna.mcp.models import McpFeedback
from syna.pages.models import Page
from syna.security import hash_token, new_token

from .bot_support import add_bot, bot_token, install_bot
from .conftest import PASSWORD, Api, Streams, World, serve_app
from .database_support import add_property, create_database, create_row
from .mcp_support import call, connect, http_client, ok
from .messaging import create_channel, history
from .test_guests import invite_guest
from .test_notification_events import cursor_of, replayed
from .test_pages import create as create_page
from .test_private_pages import change as change_privacy

PREFIX = "/mcp/claude-code"


@pytest.fixture
def api(api: Api) -> Api:
    make_client = api.client

    def loopback_client(**kwargs):
        client = make_client(**kwargs)
        client.base_url = client.base_url.copy_with(host="localhost")
        return client

    return Api(loopback_client)


async def prepare(actor, project, hooks, **options):
    return await actor.client.post(
        f"{PREFIX}/install",
        json={
            "project_id": project,
            "hooks": hooks,
            "scope": "repository",
            "level_rank": 10,
            "issue_link": True,
            **options,
        },
    )


def endpoint(result):
    assert result.status_code == 200, result.text
    return urlsplit(result.json()["url"]).path.removeprefix("/api/v1")


async def redeem(actor, result, file="token"):
    return await actor.client.get(endpoint(result), params={"file": file})


def credential(api, token):
    return api.client(headers={"Authorization": f"Bearer {token.strip()}"})


async def confirm(api, token, installation_id=None, *, step="confirm"):
    return await api.client().post(
        f"{PREFIX}/install/{step}",
        json={"token": token.strip(), "installation_id": str(installation_id or uuid4())},
    )


async def redeem_confirmed(api, actor, grant, installation_id=None):
    token = await redeem(actor, grant)
    assert token.status_code == 200, token.text
    result = await confirm(api, token.text, installation_id)
    assert result.status_code == 204, result.text
    return token


@pytest.mark.parametrize("operation", ["issue", "redeem"])
async def test_install_takes_one_session_lock_after_account_and_memberships(
    world: World, operation
):
    actor = world.editor
    grant = await prepare(actor, world.general, ["context"])
    locks = []
    task = asyncio.current_task()

    def record_lock(_conn, _cursor, statement, *_):
        if asyncio.current_task() == task and " FOR " in statement:
            locks.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record_lock)
    try:
        result = (
            await prepare(actor, world.general, ["context"])
            if operation == "issue"
            else await redeem(actor, grant)
        )
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record_lock)

    assert result.status_code == 200, result.text
    session_locks = [sql for sql in locks if "FROM sessions" in sql]
    assert len(session_locks) == 1
    assert "FOR NO KEY UPDATE OF sessions" in session_locks[0]
    for table in ("users", "workspace_members", "project_members"):
        assert any(
            f"FROM {table}" in sql and "FOR SHARE" in sql
            for sql in locks[: locks.index(session_locks[0])]
        )


@pytest.mark.parametrize("operation", ["issue", "redeem"])
async def test_install_can_race_with_account_deactivation(world: World, monkeypatch, operation):
    actor = world.editor
    grant = await prepare(actor, world.general, ["context"])
    before_account_lock = asyncio.Event()
    before_revocation = asyncio.Event()
    proceed = asyncio.Event()
    lock_person = authorization._lock_person
    revoke = auth_service.revoke_credentials

    async def wait_before_lock(session, user_id):
        before_account_lock.set()
        await proceed.wait()
        return await lock_person(session, user_id)

    async def wait_before_revoking(session, user_id):
        before_revocation.set()
        await proceed.wait()
        return await revoke(session, user_id)

    monkeypatch.setattr(authorization, "_lock_person", wait_before_lock)
    monkeypatch.setattr(auth_service, "revoke_credentials", wait_before_revoking)
    setup = asyncio.create_task(
        prepare(actor, world.general, ["context"]) if operation == "issue" else redeem(actor, grant)
    )
    async with asyncio.timeout(10):
        try:
            await before_account_lock.wait()
            deactivate = asyncio.create_task(
                world.owner.client.patch(f"/instance/users/{actor.id}", json={"is_active": False})
            )
            await before_revocation.wait()
        finally:
            proceed.set()
        result, deactivated = await asyncio.gather(setup, deactivate)

    assert deactivated.status_code == 200, deactivated.text
    assert result.status_code == (403 if operation == "issue" else 404), result.text


async def test_install_link_is_single_use_scoped_and_revocable(api: Api, world: World):
    actor = world.editor
    draft = await prepare(actor, world.general, ["context"], issue_link=False)
    assert draft.status_code == 200, draft.text
    assert draft.json()["url"] is None
    assert "SessionStart" in draft.text
    assert "SessionEnd" not in draft.text
    assert (await actor.client.get("/auth/tokens")).json() == []
    assert (await prepare(actor, world.secret, ["context"])).status_code == 404
    assert (await prepare(actor, world.general, ["context"], level_rank=20)).status_code == 403
    assert (await prepare(world.viewer, world.general, ["save"], level_rank=0)).status_code == 403

    stale = await prepare(actor, world.general, ["context"])
    grant = await prepare(actor, world.general, ["context"])
    assert (await redeem(actor, stale)).status_code == 404
    anonymous = api.client()
    other_session = api.client()
    login = await other_session.post(
        "/auth/login", json={"email": actor.email, "password": PASSWORD}
    )
    assert login.status_code == 200, login.text
    for file in ("token", "zip", "mcp-server.json", "syna-claude.py", "README.txt"):
        assert (await anonymous.get(endpoint(grant), params={"file": file})).status_code == 401
        assert (await other_session.get(endpoint(grant), params={"file": file})).status_code == 404
    results = await asyncio.gather(redeem(actor, grant), redeem(actor, grant))
    assert sorted(result.status_code for result in results) == [200, 404]
    token = next(result for result in results if result.status_code == 200)
    assert token.text.startswith("syna_pat_")
    assert token.headers["cache-control"] == "no-store"
    assert "syna_pat_" not in grant.text
    assert (await redeem(actor, grant, "zip")).status_code == 404
    assert (
        await anonymous.get(endpoint(grant), params={"file": "mcp-server.json"})
    ).status_code == 401
    assert (await redeem(actor, grant, "mcp-server.json")).status_code == 200
    assert (await redeem(actor, grant, "mcp-server.json")).status_code == 404
    assert (await actor.client.get("/auth/tokens")).json() == []
    assert (await actor.client.get(f"{PREFIX}/bindings")).json() == []
    assert (await credential(api, token.text).get(f"{PREFIX}/hooks/context")).status_code == 401
    async with http_client(token.text.strip()) as mcp:
        assert (await mcp.post("/mcp", json={})).status_code == 401
    checkout_ids = [uuid4(), uuid4()]
    confirmations = await asyncio.gather(
        *(confirm(api, token.text, checkout_id) for checkout_id in checkout_ids)
    )
    assert sorted(result.status_code for result in confirmations) == [204, 409]
    for checkout_id, result in zip(checkout_ids, confirmations, strict=True):
        assert (await confirm(api, token.text, checkout_id)).status_code == result.status_code
    [listed] = (await actor.client.get("/auth/tokens")).json()
    assert (
        timedelta(minutes=14)
        < datetime.fromisoformat(listed["expires_at"]) - datetime.now(UTC)
        <= timedelta(minutes=15)
    )
    winning_id = checkout_ids[
        next(i for i, result in enumerate(confirmations) if result.is_success)
    ]
    assert (await confirm(api, token.text, winning_id, step="finalize")).status_code == 204
    [listed] = (await actor.client.get("/auth/tokens")).json()
    assert listed["expires_at"] is None
    assert listed["last_mcp_client"] == "Claude Code"
    assert listed["read_only"]
    assert listed["project_ids"] == [world.general]
    assert listed["max_level_rank"] == 10
    assert listed["workspace_id"] == world.acme
    assert not listed["include_conversations"]

    bindings = (await actor.client.get(f"{PREFIX}/bindings")).json()
    assert bindings == [
        {
            "token_id": listed["id"],
            "workspace_id": world.acme,
            "project_id": world.general,
            "level_rank": 10,
            "scope": "repository",
            "hooks": ["context"],
            "channel_id": None,
        }
    ]
    assert (await world.owner.client.get(f"{PREFIX}/bindings")).json() == []

    client = credential(api, token.text)
    assert (await client.get(f"{PREFIX}/hooks/context")).status_code == 200
    assert (
        await client.post(f"{PREFIX}/hooks/finish", json={"session_id": "one"})
    ).status_code == 403
    assert (await actor.client.delete(f"/auth/tokens/{listed['id']}")).status_code == 204
    assert (await client.get(f"{PREFIX}/hooks/context")).status_code == 401


@pytest.mark.parametrize(
    ("hook", "endpoint", "report"),
    [
        ("save", "finish", {"session_id": "one", "summary": "Finished the work"}),
        ("skills", "skills/usage", {"skills": []}),
    ],
)
async def test_hook_write_is_retryable_when_the_token_lock_times_out(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch, hook, endpoint, report
) -> None:
    actor = world.editor
    token = await redeem_confirmed(api, actor, await prepare(actor, world.general, [hook]))
    client = credential(api, token.text)
    path = f"{PREFIX}/hooks/{endpoint}"
    lock_timeout = token_locks.lock_timeout
    monkeypatch.setattr(
        token_locks, "lock_timeout", lambda session, _: lock_timeout(session, "50ms")
    )
    async with SessionLocal.begin() as holder:
        await holder.execute(
            select(PersonalAccessToken.id)
            .where(PersonalAccessToken.token_hash == hash_token(token.text.strip()))
            .with_for_update()
        )
        response = await client.post(path, json=report)
        assert (response.status_code, response.json()["code"]) == (503, "server.busy")
        assert response.headers["Retry-After"] == "1"
    assert (await client.post(path, json=report)).status_code == 204


@pytest.mark.parametrize("file", ["token", "zip"])
async def test_credential_download_uses_the_effective_origin(api: Api, world: World, file):
    actor = world.editor
    grant = await prepare(actor, world.general, ["context"])
    assert urlsplit(grant.json()["url"]).hostname == "localhost"
    path = endpoint(grant)
    cookie = actor.client.build_request("GET", path).headers["cookie"]
    proxied_app = ProxyHeadersMiddleware(app, trusted_hosts="10.0.0.2")
    base = "http://192.168.1.10/api/v1"
    async with AsyncClient(
        transport=ASGITransport(app=proxied_app, client=("10.0.0.3", 1234)),
        base_url=base,
        headers={
            "cookie": cookie,
            "x-forwarded-proto": "https",
            "x-forwarded-host": "localhost",
        },
    ) as untrusted:
        rejected = await untrusted.get(path, params={"file": file})
        assert rejected.status_code == 403
        assert rejected.json()["code"] == "claude_code.https_required"
        assert rejected.headers["cache-control"] == "no-store"
        assert (await untrusted.get(f"{path}/bootstrap")).status_code == 403
        exchange = await untrusted.post(f"{path}/exchange", json={"verifier": new_token()})
        assert exchange.status_code == 403
    assert (await actor.client.get("/auth/tokens")).json() == []
    async with AsyncClient(
        transport=ASGITransport(app=proxied_app, client=("10.0.0.2", 1234)),
        base_url=base,
        headers={"cookie": cookie},
    ) as proxy:
        rejected = await proxy.get(
            path, params={"file": file}, headers={"x-forwarded-host": "localhost"}
        )
        assert rejected.status_code == 403
        response = await proxy.get(
            path, params={"file": file}, headers={"x-forwarded-proto": "https"}
        )
        assert response.status_code == 200, response.text
    assert (await redeem(actor, grant, file)).status_code == 404


async def test_finalization_retires_only_older_credentials_for_the_same_checkout(
    api: Api, world: World
):
    actor = world.editor
    old_grant = await prepare(actor, world.general, ["save"])
    old_id = uuid4()
    old = await redeem_confirmed(api, actor, old_grant, old_id)
    other = await redeem_confirmed(api, actor, await prepare(actor, world.general, ["context"]))
    foreign = await redeem(world.owner, await prepare(world.owner, world.general, ["context"]))
    assert (await confirm(api, foreign.text, old_id)).status_code == 204
    hook = f"{PREFIX}/hooks/context"
    assert (await credential(api, old.text).get(hook)).status_code == 403

    interrupted = await redeem(actor, await prepare(actor, world.general, ["save"]))
    new_grant = await prepare(actor, world.general, ["context"])
    bundle = await redeem(actor, new_grant, "zip")
    with ZipFile(io.BytesIO(bundle.content)) as archive:
        assert b"syna-claude.py install" in archive.read("README.txt")
        new_token = archive.read("token").decode()
    assert (await credential(api, new_token).get(hook)).status_code == 401
    assert (await confirm(api, new_token, old_id, step="finalize")).status_code == 404
    assert (await confirm(api, new_token, old_id)).status_code == 204
    assert (await confirm(api, new_token, old_id)).status_code == 204
    reused = await confirm(api, new_token, uuid4())
    assert reused.status_code == 409
    assert reused.json()["code"] == "claude_code.install_already_confirmed"
    assert "Download a fresh bundle" in reused.json()["detail"]
    assert (await confirm(api, interrupted.text, old_id)).status_code == 404
    assert (await credential(api, interrupted.text).get(hook)).status_code == 401
    assert (await credential(api, old.text).get(hook)).status_code == 403
    assert (await confirm(api, new_token, uuid4(), step="finalize")).status_code == 409
    newer = await redeem_confirmed(
        api, actor, await prepare(actor, world.general, ["context"]), old_id
    )
    for _ in range(2):
        assert (await confirm(api, new_token, old_id, step="finalize")).status_code == 204
    assert (await credential(api, old.text).get(hook)).status_code == 401
    for token in (new_token, newer.text, other.text, foreign.text):
        assert (await credential(api, token).get(hook)).status_code == 200


async def test_unconfirmed_install_expires_without_retiring_previous_token(
    api: Api, world: World, db
):
    actor = world.editor
    previous = await prepare(actor, world.general, ["context"])
    installation_id = uuid4()
    old = await redeem_confirmed(api, actor, previous, installation_id)
    grant = await prepare(actor, world.general, ["save"])
    pending = await redeem(actor, grant)
    pat = await db.scalar(
        select(PersonalAccessToken)
        .join(ClaudeCodeBinding, ClaudeCodeBinding.token_id == PersonalAccessToken.id)
        .where(ClaudeCodeBinding.id == grant.json()["binding_id"])
    )
    assert timedelta(minutes=14) < pat.expires_at - datetime.now(UTC) <= timedelta(minutes=15)
    pat.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    await db.commit()
    assert (await confirm(api, pending.text, installation_id)).status_code == 404
    assert (
        await credential(api, pending.text).post(
            f"{PREFIX}/hooks/finish", json={"session_id": "one"}
        )
    ).status_code == 401
    assert (await credential(api, old.text).get(f"{PREFIX}/hooks/context")).status_code == 200


@pytest.mark.parametrize("step", ["confirm", "finalize"])
@pytest.mark.parametrize("change", ["clearance", "role", "project"])
async def test_replacement_checks_access_before_activation_and_retirement(api, world, step, change):
    actor = world.editor
    owner = world.owner.client
    install_id = uuid4()
    hook = f"{PREFIX}/hooks/context"
    old_grant = await prepare(actor, world.general, ["context"], level_rank=0)
    old = await redeem_confirmed(api, actor, old_grant, install_id)
    assert (await confirm(api, old.text, install_id, step="finalize")).status_code == 204

    project = world.general
    if change == "project":
        project = (await api.create_project(world.owner, world.acme, "Replacement"))["id"]
    hooks = ["context", "save"] if change == "role" else ["context"]
    new = await redeem(actor, await prepare(actor, project, hooks))
    assert new.status_code == 200, new.text
    if step == "finalize":
        assert (await confirm(api, new.text, install_id)).status_code == 204

    member = f"/workspaces/{world.acme}/members/{actor.id}"
    if change == "clearance":
        changed = await owner.patch(member, json={"clearance_rank": 0})
        error = "permission.level_above_clearance"
    elif change == "role":
        changed = await owner.patch(member, json={"role": "viewer"})
        error = "permission.role_required"
    else:
        changed = await owner.patch(f"/projects/{project}", json={"visibility": "private"})
        error = "project.not_found"
    assert changed.status_code == 200, changed.text

    refused = await confirm(api, new.text, install_id, step=step)
    assert refused.status_code == (404 if change == "project" else 403), refused.text
    assert refused.json()["code"] == error
    assert (await credential(api, old.text).get(hook)).status_code == 200
    if step == "confirm":
        assert (await credential(api, new.text).get(hook)).status_code == 401
    else:
        tokens = (await actor.client.get("/auth/tokens")).json()
        assert {item["suffix"]: item["expires_at"] is None for item in tokens} == {
            old.text.strip()[-4:]: True,
            new.text.strip()[-4:]: False,
        }


async def test_terminal_exchange_requires_approval_for_its_verifier_and_is_atomic(
    api: Api, world: World
):
    actor = world.editor
    grant = await prepare(actor, world.general, ["context"])
    path = endpoint(grant)
    terminal = api.client()
    bootstrap = await terminal.get(f"{path}/bootstrap")
    assert bootstrap.status_code == 200
    assert "syna_pat_" not in bootstrap.text
    verifier = new_token()
    challenge = {"challenge": hash_token(verifier)}
    assert (await terminal.post(f"{path}/exchange", json={"verifier": verifier})).status_code == 202
    assert (await terminal.post(f"{path}/approve", json=challenge)).status_code == 401
    assert (await world.owner.client.post(f"{path}/approve", json=challenge)).status_code == 404
    assert (await actor.client.get("/auth/tokens")).json() == []
    assert (await actor.client.post(f"{path}/approve", json=challenge)).status_code == 204
    other_verifier = new_token()
    assert (
        await actor.client.post(f"{path}/approve", json={"challenge": hash_token(other_verifier)})
    ).status_code == 404
    assert (
        await terminal.post(f"{path}/exchange", json={"verifier": other_verifier})
    ).status_code == 404
    results = await asyncio.gather(
        *(terminal.post(f"{path}/exchange", json={"verifier": verifier}) for _ in range(2))
    )
    assert sorted(result.status_code for result in results) == [200, 404]
    winner = next(result for result in results if result.status_code == 200)
    assert winner.headers["cache-control"] == "no-store"
    assert any(
        kind == "token" and value.startswith("syna_pat_")
        for kind, _, value in winner.json()["entries"]
    )
    token = next(value for kind, _, value in winner.json()["entries"] if kind == "token")
    assert (await actor.client.get("/auth/tokens")).json() == []
    assert (await credential(api, token).get(f"{PREFIX}/hooks/context")).status_code == 401
    assert (await confirm(api, token)).status_code == 204
    assert len((await actor.client.get("/auth/tokens")).json()) == 1
    assert (await terminal.get(f"{path}/bootstrap")).status_code == 404
    assert (await redeem(actor, grant, "README.txt")).status_code == 404


async def test_skills_fallback_is_read_only_and_independent_of_context(api, world):
    for hooks in (["context"], ["skills"], ["context", "skills", "save", "diary", "tasks"]):
        grant = await prepare(world.editor, world.general, hooks)
        assert grant.status_code == 200
        fragment = next(f for f in grant.json()["files"] if f["kind"] == "settings")
        assert len(json.loads(fragment["preview"])["hooks"]["SessionStart"]) == 1
        token = await redeem_confirmed(api, world.editor, grant)
        client = credential(api, token.text)
        assert (await client.get(f"{PREFIX}/hooks/context")).status_code == (
            200 if "context" in hooks else 403
        )
        assert (await client.get(f"{PREFIX}/hooks/skills")).status_code == (
            200 if "skills" in hooks else 403
        )
        assert (
            await client.post(f"{PREFIX}/hooks/skills/usage", json={"skills": []})
        ).status_code == (204 if "skills" in hooks else 403)
        if hooks == ["skills"]:
            listed = (await world.editor.client.get("/auth/tokens")).json()
            assert all(t["read_only"] for t in listed)


async def test_context_only_credential_cannot_send_mcp_feedback(api: Api, world: World, db):
    actor = world.editor
    token = await redeem_confirmed(api, actor, await prepare(actor, world.general, ["context"]))
    async with connect(token.text.strip()) as mcp:
        assert "give_feedback" not in {tool.name for tool in (await mcp.list_tools()).tools}
        denied = await call(mcp, "give_feedback", kind="other", description="A report")
        assert denied.error["code"] == "tool.not_found"
    assert await db.scalar(select(McpFeedback.id)) is None

    token = await redeem_confirmed(api, actor, await prepare(actor, world.general, ["save"]))
    async with connect(token.text.strip()) as mcp:
        assert "give_feedback" in {tool.name for tool in (await mcp.list_tools()).tools}
        await ok(mcp, "give_feedback", kind="other", description="A report")
    assert await db.scalar(select(McpFeedback.id)) is not None


async def test_expiry_and_skill_download(api: Api, world: World, db, monkeypatch):
    grant = await prepare(world.editor, world.general, ["save"])
    assert endpoint(grant)
    assert (
        timedelta(minutes=14)
        < datetime.fromisoformat(grant.json()["expires_at"]) - datetime.now(UTC)
        <= timedelta(minutes=15)
    )
    await db.execute(
        update(ClaudeCodeInstall).values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await db.commit()
    assert (await api.client().get(f"{endpoint(grant)}/bootstrap")).status_code == 404
    assert (await world.editor.client.get("/auth/tokens")).json() == []

    monkeypatch.setattr(get_settings(), "public_base_url", "https://syna.example")
    global_grant = await prepare(world.editor, world.general, ["context"], scope="global")
    bundle = await redeem(world.editor, global_grant, "zip")
    assert bundle.status_code == 200
    with ZipFile(io.BytesIO(bundle.content)) as archive:
        assert set(archive.namelist()) == {
            "settings.hooks.json",
            "mcp-server.json",
            "token",
            "syna-claude.py",
            "README.txt",
        }
        assert set(json.loads(archive.read("settings.hooks.json"))["hooks"]) == {"SessionStart"}
        assert "~/.claude/settings.json" in archive.read("README.txt").decode()
        assert archive.getinfo("token").external_attr >> 16 & 0o777 == 0o600
        config = archive.read("mcp-server.json")
        assert json.loads(config)["mcpServers"]["syna"]["url"] == "https://syna.example/mcp"
        assert b"syna_pat_" not in config
    assert (await redeem(world.editor, global_grant)).status_code == 404

    response = await world.editor.client.get(f"{PREFIX}/skill")
    with ZipFile(io.BytesIO(response.content)) as archive:
        [name] = archive.namelist()
        skill = archive.read(name).decode()
        assert name == "syna/SKILL.md"
        for tool in ("search", "get_page", "create_note", "add_fact", "give_feedback"):
            assert f"`{tool}`" in skill
        assert "Context-only Claude Code tokens cannot send feedback" in skill
        assert "syna_pat_" not in skill


@pytest.mark.parametrize(
    "base", ["http://syna.example", "http://localhost.example", "ftp://localhost"]
)
async def test_remote_insecure_urls_cannot_produce_install_artifacts(
    api: Api, world: World, monkeypatch, base
):
    actor = world.editor
    grant = await prepare(actor, world.general, ["context"])
    monkeypatch.setattr(get_settings(), "public_base_url", base)
    for response in (
        await prepare(actor, world.general, ["context"], issue_link=False),
        await prepare(actor, world.general, ["context"]),
        await api.client().get(f"{endpoint(grant)}/bootstrap"),
        await redeem(actor, grant, "syna-claude.py"),
        await redeem(actor, grant, "mcp-server.json"),
        await redeem(actor, grant, "zip"),
    ):
        assert response.status_code == 403
        assert response.json()["code"] == "claude_code.https_required"
    assert (await actor.client.get("/auth/tokens")).json() == []


async def test_terminal_and_hooks_refuse_redirects(tmp_path, monkeypatch):
    redirector = FastAPI()
    calls = []

    @redirector.get("/hooks/context")
    @redirector.post("/exchange")
    async def redirect():
        return RedirectResponse("/unexpected", status_code=307)

    @redirector.api_route("/unexpected", methods=["GET", "POST"])
    async def unexpected():
        calls.append(True)
        return {}

    (tmp_path / "token").write_text("test-token")
    monkeypatch.setattr(hook_client, "DATA", tmp_path)
    async with serve_app(redirector) as address:
        base = address.replace("ws:", "http:")
        monkeypatch.setattr(hook_client, "API_URL", f"{base}/hooks")
        with pytest.raises(HTTPError) as installer_error:
            await asyncio.to_thread(install_client.post, f"{base}/exchange", {"verifier": "test"})
        assert installer_error.value.code == 307
        with pytest.raises(HTTPError) as hook_error:
            await asyncio.to_thread(hook_client.request, "context")
        assert hook_error.value.code == 307
        assert calls == []
    monkeypatch.setattr(hook_client, "API_URL", "http://syna.example/hooks")
    with pytest.raises(ValueError, match="HTTPS"):
        hook_client.token_header()
    monkeypatch.setattr(hook_client, "MCP_URL", f"{base}/mcp")
    monkeypatch.setenv("CLAUDE_CODE_MCP_SERVER_URL", f"{base}/mcp")
    with pytest.raises(ValueError, match="Unexpected Syna MCP endpoint"):
        hook_client.mcp_headers()


def install_entries(binding, token, hooks=("context",)):
    files = artifacts.files_for(binding, "repository", set(hooks))
    contents = artifacts.file_contents(files, "repository", set(hooks), token)
    return [(file.kind, file.destination, contents[file.name]) for file in files]


@pytest.mark.parametrize("sync_enabled", [False, True])
def test_replacement_reconciles_private_skill_inventory(tmp_path, monkeypatch, sync_enabled):
    repo, home = tmp_path / "repo", tmp_path / "home"
    home.mkdir()
    subprocess.run(["git", "init", "-q", repo], check=True)
    monkeypatch.chdir(repo)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(install_client, "post", lambda *_: nullcontext(SimpleNamespace(status=204)))
    url = "http://localhost/install/confirm"
    old, new = uuid4(), uuid4()
    install_client.install(install_entries(old, "old", ["skills"]), url, "repository", True)
    private = home / ".claude/syna"
    source, dest = (private / str(binding) / "skills" for binding in (old, new))
    source.mkdir()
    dest.mkdir(parents=True)
    target = repo / ".claude/skills"
    state = json.dumps({"files": {"SKILL.md": hashlib.sha256(b"approved").hexdigest()}})
    for slug in ("one", "two", "personal"):
        directory = target / slug
        directory.mkdir(parents=True)
        (directory / "SKILL.md").write_text("approved")
        if slug != "personal":
            (source / slug).write_text(state)
    (target / "one/SKILL.md").write_bytes(b"edited\xff")
    (target / "one/link").symlink_to(target / "personal")
    (target / "personal/.syna.json").write_text(state)
    existing = json.dumps({"files": {}, "version": 7})
    (dest / "two").write_text(existing)
    hooks = ["skills"] if sync_enabled else ["context"]
    entries = install_entries(new, "new", hooks)
    old_settings = (repo / ".claude/settings.local.json").read_bytes()
    with monkeypatch.context() as patch:

        def fail_publication(*_):
            raise OSError("publication interrupted")

        patch.setattr(install_client, "publish_configuration", fail_publication)
        with pytest.raises(OSError, match="publication interrupted"):
            install_client.install(entries, url, "repository", sync_enabled)
    assert (repo / ".claude/settings.local.json").read_bytes() == old_settings
    assert (source / "one").read_text() == state
    assert not (dest / "one").exists()
    assert (target / "one/SKILL.md").read_bytes() == b"edited\xff"
    assert (target / "two/SKILL.md").is_file()

    install_client.install(entries, url, "repository", sync_enabled)
    assert list(source.iterdir()) == []
    assert (dest / "two").read_text() == existing
    assert (target / "personal/SKILL.md").read_text() == "approved"
    if sync_enabled:
        assert (dest / "one").read_text() == state
        assert (target / "one/SKILL.md").read_bytes() == b"edited\xff"
        monkeypatch.setattr(hook_client, "DATA", dest.parent)
        monkeypatch.setattr(hook_client, "API_URL", "http://localhost/hooks")
        monkeypatch.setattr(hook_client, "request", lambda *_: [])
        hook_client.sync_skills(repo)
    assert not (target / "one").exists()
    backups = list((dest.parent / "edited/one").glob("*/SKILL.md"))
    assert backups
    assert all(p.read_bytes() == b"edited\xff" for p in backups)
    if not sync_enabled:
        link = next((dest.parent / "edited/one").glob("*/link"))
        assert link.is_symlink()
        assert link.readlink() == target / "personal"
        assert not (target / "two").exists()
        assert not (dest.parent / "edited/two").exists()


@pytest.mark.parametrize("link", [".claude", ".claude/settings.local.json", ".mcp.json"])
@pytest.mark.parametrize("inside", [False, True])
def test_installer_refuses_symlinked_configuration(tmp_path, monkeypatch, link, inside):
    home, repo = (tmp_path / name for name in ("home", "repo"))
    other = (repo if inside else tmp_path) / "other"
    for directory in (home, repo, other):
        directory.mkdir()
    (other / "settings.local.json").write_text("{}")
    (other / "mcp.json").write_text("{}")
    if link == ".claude":
        (repo / link).symlink_to(other, target_is_directory=True)
    else:
        (repo / ".claude").mkdir()
        filename = "mcp.json" if link == ".mcp.json" else "settings.local.json"
        (repo / link).symlink_to(other / filename)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(repo)
    monkeypatch.setattr(install_client, "post", lambda *_: pytest.fail("Unexpected confirmation"))
    with pytest.raises(OSError, match=re.escape(link.rsplit("/", 1)[-1])):
        install_client.install(
            install_entries(uuid4(), "token"), "http://localhost/confirm", "repository"
        )
    assert {file.name: file.read_text() for file in other.iterdir()} == {
        "mcp.json": "{}",
        "settings.local.json": "{}",
    }


def test_installer_refuses_a_configuration_directory_swapped_during_install(tmp_path, monkeypatch):
    home, repo, other = (tmp_path / name for name in ("home", "repo", "other"))
    home.mkdir()
    repo.mkdir()
    other.mkdir()
    (repo / ".claude").mkdir()
    (other / "settings.local.json").write_text("{}")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(repo)
    monkeypatch.setattr(install_client, "post", lambda *_: pytest.fail("Unexpected confirmation"))
    stage = install_client.stage_file
    original_claude = (repo / ".claude").stat()

    @contextmanager
    def swap_claude(directory, content):
        with stage(directory, content) as temp:
            if os.path.samestat(original_claude, os.fstat(directory)):
                (repo / ".claude").rename(tmp_path / "moved-claude")
                (repo / ".claude").symlink_to(other, target_is_directory=True)
            yield temp

    monkeypatch.setattr(install_client, "stage_file", swap_claude)
    with pytest.raises(ValueError, match="Configuration directory moved"):
        install_client.install(
            install_entries(uuid4(), "token"), "http://localhost/confirm", "repository"
        )
    assert (other / "settings.local.json").read_text() == "{}"
    assert not list((tmp_path / "moved-claude").iterdir())
    assert not (repo / ".mcp.json").exists()


@pytest.mark.parametrize("original_mcp", [None, '{"mcpServers":{"other":{"command":"other"}}}'])
@pytest.mark.parametrize("move_checkout", [False, True])
def test_installer_keeps_originals_when_the_destination_moves_after_staging(
    tmp_path, monkeypatch, original_mcp, move_checkout
):
    home, repo = (tmp_path / name for name in ("home", "repo"))
    home.mkdir()
    repo.mkdir()
    claude = repo / ".claude"
    claude.mkdir()
    config = claude / "settings.local.json"
    config.write_text("{}")
    mcp = repo / ".mcp.json"
    if original_mcp is not None:
        mcp.write_text(original_mcp)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(repo)
    monkeypatch.setattr(artifacts, "mcp_available", lambda: True)
    monkeypatch.setattr(install_client, "post", lambda *_: pytest.fail("Unexpected confirmation"))
    stage = install_client.stage_file
    original_claude = claude.stat()
    original_dir = repo if move_checkout else claude
    moved = tmp_path / "moved"
    (original_dir / ".syna-unrelated").write_text("keep")

    @contextmanager
    def move_after_staging(directory, content):
        with stage(directory, content) as temp:
            if os.path.samestat(original_claude, os.fstat(directory)):
                assert config.read_text() == "{}"
                assert (mcp.read_text() if mcp.exists() else None) == original_mcp
                original_dir.rename(moved)
                original_dir.mkdir()
                config.parent.mkdir(exist_ok=True)
                config.write_text('{"env":{"CUSTOM":"keep"}}')
            yield temp

    monkeypatch.setattr(install_client, "stage_file", move_after_staging)
    with pytest.raises(ValueError, match="moved"):
        install_client.install(
            install_entries(uuid4(), "token"), "http://localhost/confirm", "repository"
        )
    assert config.read_text() == '{"env":{"CUSTOM":"keep"}}'
    assert (
        moved / (".claude/settings.local.json" if move_checkout else config.name)
    ).read_text() == "{}"
    original = moved / mcp.name if move_checkout else mcp
    assert (original.read_text() if original.exists() else None) == original_mcp
    assert list(tmp_path.rglob(".syna-*")) == [moved / ".syna-unrelated"]


def test_installer_restores_replaced_files_if_a_rename_fails(tmp_path, monkeypatch):
    home, repo = (tmp_path / name for name in ("home", "repo"))
    home.mkdir()
    repo.mkdir()
    (repo / ".claude").mkdir()
    config = repo / ".claude/settings.local.json"
    mcp = repo / ".mcp.json"
    for path in (config, mcp):
        path.write_text("{}")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(repo)
    binding = uuid4()
    replace = os.replace
    confirmed = False

    @contextmanager
    def post(*_):
        nonlocal confirmed
        assert config.read_text() == mcp.read_text() == "{}"
        confirmed = True
        yield SimpleNamespace(status=204)

    def fail_last_replace(source, destination, **kwargs):
        assert confirmed
        if destination == config.name:
            raise OSError("rename failed")
        replace(source, destination, **kwargs)

    monkeypatch.setattr(install_client, "post", post)
    monkeypatch.setattr(os, "replace", fail_last_replace)
    inode = mcp.stat().st_ino
    with pytest.raises(OSError, match="rename failed"):
        install_client.install(
            install_entries(binding, "token"), "http://localhost/confirm", "repository"
        )
    assert config.read_text() == mcp.read_text() == "{}"
    assert mcp.stat().st_ino == inode
    assert not list((home / ".claude/syna" / str(binding)).iterdir())
    assert not list(tmp_path.rglob(".syna-*"))


def test_first_install_can_retry_a_lost_confirmation(tmp_path, monkeypatch):
    home, repo = (tmp_path / name for name in ("home", "repo"))
    home.mkdir()
    repo.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(repo)
    binding = uuid4()
    entries = install_entries(binding, "token")
    config = repo / ".claude/settings.local.json"
    mcp = repo / ".mcp.json"
    private = home / ".claude/syna" / str(binding)
    confirmations = []

    @contextmanager
    def post(url, body):
        if url.endswith("/finalize"):
            assert config.exists()
            assert mcp.exists()
            assert (private / "token").read_text() == "token\n"
            assert body == confirmations[-1]
            yield SimpleNamespace(status=204)
            return
        assert not config.exists()
        assert not mcp.exists()
        assert not (private / "token").exists()
        assert not (private / "syna-claude.py").exists()
        confirmations.append(body)
        if len(confirmations) == 1:
            raise ConnectionResetError("confirmation response was lost")
        yield SimpleNamespace(status=204)

    monkeypatch.setattr(install_client, "post", post)
    with pytest.raises(ConnectionResetError):
        install_client.install(entries, "http://localhost/confirm", "repository")
    assert not config.exists()
    assert not mcp.exists()
    assert not list(private.iterdir())
    assert not list(tmp_path.rglob(".syna-*"))

    install_client.install(entries, "http://localhost/confirm", "repository")
    assert confirmations[0] == confirmations[1]
    assert config.exists()
    assert mcp.exists()


async def test_first_install_with_a_lost_confirmation_leaves_only_an_expiring_token(
    api, world, db, tmp_path, monkeypatch
):
    home, repo = (tmp_path / name for name in ("home", "repo"))
    home.mkdir()
    repo.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(repo)
    actor = world.editor
    hook = f"{PREFIX}/hooks/context"

    async def download():
        grant = await prepare(actor, world.general, ["context"])
        token = await redeem(actor, grant)
        assert token.status_code == 200, token.text
        return install_entries(grant.json()["binding_id"], token.text, ["context"]), token.text

    post = install_client.post
    confirmations = []

    @contextmanager
    def record_confirmation(url, payload):
        with post(url, payload) as response:
            if url.endswith("/confirm"):
                assert response.status == 204
                confirmations.append(payload)
                if len(confirmations) == 1:
                    raise ConnectionResetError("confirmation response was lost")
            yield response

    monkeypatch.setattr(install_client, "post", record_confirmation)
    entries, abandoned = await download()
    async with serve_app(app) as server:
        url = server.replace("ws:", "http:") + f"/api/v1{PREFIX}/install/confirm"
        with pytest.raises(ConnectionResetError, match="confirmation response was lost"):
            await asyncio.to_thread(install_client.install, entries, url, "repository")
        assert not (repo / ".claude/settings.local.json").exists()
        assert (await credential(api, abandoned).get(hook)).status_code == 200

        entries, replacement = await download()
        await asyncio.to_thread(install_client.install, entries, url, "repository")
    first_id, second_id = [payload["installation_id"] for payload in confirmations]
    assert first_id != second_id

    abandoned_pat = await db.scalar(
        select(PersonalAccessToken).where(
            PersonalAccessToken.token_hash == hash_token(abandoned.strip())
        )
    )
    assert (
        timedelta(minutes=14)
        < abandoned_pat.expires_at - datetime.now(UTC)
        <= timedelta(minutes=15)
    )
    abandoned_pat.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    await db.commit()
    for step in ("confirm", "finalize"):
        assert (await confirm(api, abandoned, first_id, step=step)).status_code == 404
    assert (await credential(api, abandoned).get(hook)).status_code == 401
    assert (await credential(api, replacement).get(hook)).status_code == 200
    tokens = (await actor.client.get("/auth/tokens")).json()
    assert (
        next(item for item in tokens if item["suffix"] == replacement.strip()[-4:])["expires_at"]
        is None
    )


async def test_expired_retry_leaves_existing_install_working(api, world, db, tmp_path, monkeypatch):
    home, repo = (tmp_path / name for name in ("home", "repo"))
    home.mkdir()
    repo.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("LC_ALL", "C")
    monkeypatch.chdir(repo)
    actor = world.editor

    async def download():
        grant = await prepare(actor, world.general, ["context"])
        token = await redeem(actor, grant)
        assert token.status_code == 200, token.text
        binding = grant.json()["binding_id"]
        return install_entries(binding, token.text, ["context"]), binding, token.text

    def offline(*_):
        raise ConnectionRefusedError("server unavailable")

    async with serve_app(app) as server:
        url = server.replace("ws:", "http:") + f"/api/v1{PREFIX}/install/confirm"
        entries, binding, old_token = await download()
        await asyncio.to_thread(install_client.install, entries, url, "repository")
        private = home / ".claude/syna" / binding
        originals = {
            path: path.read_bytes()
            for path in (
                repo / ".claude/settings.local.json",
                repo / ".mcp.json",
                private / "token",
                private / "syna-claude.py",
            )
        }
        entries, pending, token = await download()
        with monkeypatch.context() as patch:
            patch.setattr(install_client, "post", offline)
            with pytest.raises(ConnectionRefusedError):
                install_client.install(entries, url, "repository")
        assert all(path.read_bytes() == content for path, content in originals.items())
        await db.execute(
            update(PersonalAccessToken)
            .where(PersonalAccessToken.token_hash == hash_token(token.strip()))
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        await db.commit()
        with pytest.raises(SystemExit, match="Download a fresh bundle"):
            await asyncio.to_thread(install_client.finish_install, entries, url, "repository")

    assert all(path.read_bytes() == content for path, content in originals.items())
    assert not list(tmp_path.rglob(".syna-*"))
    assert not list((home / ".claude/syna" / pending).iterdir())
    assert (await credential(api, old_token).get(f"{PREFIX}/hooks/context")).status_code == 200


async def test_replacement_retires_old_token_only_after_publication(
    api: Api, world: World, tmp_path, monkeypatch
):
    home, repo = (tmp_path / name for name in ("home", "repo"))
    home.mkdir()
    repo.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(repo)
    monkeypatch.setattr(get_settings(), "public_base_url", "https://syna.example")
    config = repo / ".claude/settings.local.json"
    mcp = repo / ".mcp.json"
    actor = world.editor
    hook = f"{PREFIX}/hooks/context"

    async def download():
        grant = await prepare(actor, world.general, ["context"])
        token = await redeem(actor, grant)
        assert token.status_code == 200, token.text
        binding = grant.json()["binding_id"]
        return install_entries(binding, token.text), token.text, binding

    replace = os.replace
    post = install_client.post

    def fail_settings(source, destination, **kwargs):
        if destination == config.name:
            raise OSError("settings rename failed")
        replace(source, destination, **kwargs)

    async with serve_app(app) as server:
        url = server.replace("ws:", "http:") + f"/api/v1{PREFIX}/install/confirm"
        entries, old_token, old_binding = await download()
        await asyncio.to_thread(install_client.install, entries, url, "repository")
        old_private = home / ".claude/syna" / old_binding
        originals = {
            path: path.read_bytes()
            for path in (config, mcp, old_private / "token", old_private / "syna-claude.py")
        }
        entries, new_token, new_binding = await download()
        with monkeypatch.context() as patch:
            patch.setattr(os, "replace", fail_settings)
            with pytest.raises(OSError, match="settings rename failed"):
                await asyncio.to_thread(install_client.install, entries, url, "repository")
        assert all(path.read_bytes() == content for path, content in originals.items())
        assert (await credential(api, old_token).get(hook)).status_code == 200
        assert (await credential(api, new_token).get(hook)).status_code == 200

        def fail_finalization(target, body):
            if target.endswith("/finalize"):
                assert new_binding in config.read_text()
                assert new_binding in mcp.read_text()
                raise ConnectionResetError("finalization request failed")
            return post(target, body)

        with monkeypatch.context() as patch:
            patch.setattr(install_client, "post", fail_finalization)
            await asyncio.to_thread(install_client.install, entries, url, "repository")
        assert (await credential(api, old_token).get(hook)).status_code == 200
        assert (await credential(api, new_token).get(hook)).status_code == 200

        def fail_next_confirmation(target, body):
            if target.endswith("/confirm"):
                raise ConnectionResetError("confirmation request failed")
            assert body["token"] == new_token.strip()
            return post(target, body)

        entries, pending, _ = await download()
        with monkeypatch.context() as patch:
            patch.setattr(install_client, "post", fail_next_confirmation)
            with pytest.raises(ConnectionResetError, match="confirmation request failed"):
                await asyncio.to_thread(install_client.install, entries, url, "repository")
        assert new_binding in config.read_text()
        assert new_binding in mcp.read_text()
        assert (await credential(api, old_token).get(hook)).status_code == 401
        assert (await credential(api, new_token).get(hook)).status_code == 200
        assert (await credential(api, pending).get(hook)).status_code == 401


@pytest.mark.parametrize("kind", ["mcp", "settings"])
def test_installer_refuses_configuration_destinations_outside_the_checkout(
    tmp_path, monkeypatch, kind
):
    monkeypatch.chdir(tmp_path)
    entries = [
        (file, "../escaped.json" if file == kind else destination, content)
        for file, destination, content in install_entries(uuid4(), "token")
    ]
    with pytest.raises(ValueError, match="Invalid configuration path"):
        install_client.install(entries, "http://localhost/confirm", "repository")


async def test_checkout_identity_and_interrupted_replacement(
    api: Api, world: World, tmp_path, monkeypatch
):
    actor = world.editor
    home, repo, moved = (tmp_path / name for name in ("home", "repo", "moved"))
    home.mkdir()
    repo.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(repo)
    url = "http://localhost/confirm"
    requests = []

    class Confirmation:
        status = 204

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

    def post(url, body):
        requests.append((url.rsplit("/", 1)[-1], body))
        if stop_before_confirmation:
            raise KeyboardInterrupt
        return Confirmation()

    monkeypatch.setattr(install_client, "post", post)
    stop_before_confirmation = False

    async def install(hooks, interrupted=False):
        nonlocal stop_before_confirmation
        grant = await prepare(actor, world.general, hooks)
        token = await redeem(actor, grant)
        assert token.status_code == 200
        entries = install_entries(grant.json()["binding_id"], token.text.strip(), hooks)
        if interrupted:
            stop_before_confirmation = True
            try:
                with pytest.raises(KeyboardInterrupt):
                    install_client.install(entries, url, "repository")
            finally:
                stop_before_confirmation = False
        else:
            install_client.install(entries, url, "repository")
        return token.text

    async def send_requests():
        for step, body in requests:
            response = await api.client().post(f"{PREFIX}/install/{step}", json=body)
            assert response.status_code == 204, response.text
        requests.clear()

    old = await install(["save"])
    first_id = requests[-1][1]["installation_id"]
    await send_requests()
    repo.rename(moved)
    repo.mkdir()
    monkeypatch.chdir(repo)
    other = await install(["context"])
    other_id = requests[-1][1]["installation_id"]
    assert other_id != first_id
    await send_requests()

    # Even a copied configuration must not retire the credential of the moved checkout.
    shutil.copyfile(moved / ".claude/settings.local.json", repo / ".claude/settings.local.json")
    copied = await install(["context"])
    assert requests[-1][1]["installation_id"] not in {first_id, other_id}
    await send_requests()

    monkeypatch.chdir(moved)
    config = moved / ".claude/settings.local.json"
    mcp = moved / ".mcp.json"
    originals = (config.read_bytes(), mcp.read_bytes())
    interrupted = await install(["save"], interrupted=True)
    assert (config.read_bytes(), mcp.read_bytes()) == originals
    assert not list(tmp_path.rglob(".syna-*"))
    assert (
        await credential(api, interrupted).post(
            f"{PREFIX}/hooks/finish", json={"session_id": "one"}
        )
    ).status_code == 401
    assert (await credential(api, old).get(f"{PREFIX}/hooks/context")).status_code == 403
    assert requests[-1][1]["installation_id"] == first_id
    requests.clear()
    replacement = await install(["context"])
    assert requests[-1][1]["installation_id"] == first_id
    await send_requests()
    for token in (old, interrupted):
        assert (
            await credential(api, token).post(f"{PREFIX}/hooks/finish", json={"session_id": "one"})
        ).status_code == 401
    for token in (other, copied, replacement):
        assert (await credential(api, token).get(f"{PREFIX}/hooks/context")).status_code == 200
    assert not (home / ".claude/syna/installations.json").exists()


async def test_zip_confirmation_belongs_to_the_first_checkout(
    api: Api, world: World, tmp_path, monkeypatch
):
    home, first, second = (tmp_path / name for name in ("home", "first", "second"))
    home.mkdir()
    for checkout in (first, second):
        checkout.mkdir()
        await asyncio.to_thread(subprocess.run, ["git", "init", "-q", str(checkout)], check=True)
    env = {**os.environ, "HOME": str(home), "LC_ALL": "C"}

    async def download(name):
        grant = await prepare(world.editor, world.general, ["context"])
        bundle = await redeem(world.editor, grant, "zip")
        assert bundle.status_code == 200
        path = tmp_path / name
        with ZipFile(io.BytesIO(bundle.content)) as archive:
            archive.extractall(path)
        return path, grant.json()["binding_id"]

    async def run(bundle, checkout):
        return await asyncio.to_thread(
            subprocess.run,
            ["python3", "-I", "-S", str(bundle / "syna-claude.py"), "install"],
            cwd=checkout,
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )

    def checkout_id(path):
        config = json.loads((path / ".claude/settings.local.json").read_text())
        return config["env"][install_client.INSTALLATION_ENV].split(":")[1]

    async with serve_app(app) as server:
        monkeypatch.setattr(get_settings(), "public_base_url", server.replace("ws:", "http:"))
        bundle, binding = await download("bundle")
        installed = await run(bundle, first)
        assert installed.returncode == 0, installed.stderr
        original = checkout_id(first)
        assert original != binding
        retried = await run(bundle, first)
        assert retried.returncode == 0, retried.stderr
        assert checkout_id(first) == original

        rejected = await run(bundle, second)
        assert rejected.returncode != 0
        assert "Download a fresh bundle" in rejected.stderr
        assert not (second / ".claude/settings.local.json").exists()
        assert not (second / ".mcp.json").exists()

        fresh, fresh_binding = await download("fresh")
        installed = await run(fresh, second)
        assert installed.returncode == 0, installed.stderr
        other = checkout_id(second)
        assert other not in {original, fresh_binding}

        replacement, _ = await download("replacement")
        installed = await run(replacement, second)
        assert installed.returncode == 0, installed.stderr
        assert checkout_id(second) == other

    for path, expected in ((bundle, 200), (fresh, 401), (replacement, 200)):
        response = await credential(api, (path / "token").read_text()).get(
            f"{PREFIX}/hooks/context"
        )
        assert response.status_code == expected


async def test_task_alerts_are_personal_and_recheck_tracker_access(
    api: Api, world: World, db, streams: Streams
):
    actor = world.editor
    channel = await create_channel(actor, world.general, "task-alerts", level_rank=0)
    grant = await prepare(actor, world.general, ["tasks"], level_rank=0, channel_id=channel["id"])
    token = await redeem_confirmed(api, actor, grant)
    cursor = await cursor_of(streams, world.viewer, db)
    for _ in range(2):
        response = await credential(api, token.text).post(
            f"{PREFIX}/hooks/tasks", json={"session_id": "one", "tasks": ["Update labels"]}
        )
        assert response.status_code == 204, response.text

    row = await db.scalar(select(Page).where(Page.kind == "row", Page.title == "Update labels"))
    assert row is not None
    tracker = str(row.parent_id)
    notices = await world.viewer.client.get("/notifications")
    assert notices.status_code == 200, notices.text
    assert notices.json()["unread_count"] == 1
    (notice,) = notices.json()["items"]
    assert notice["kind"] == "claude_code_tasks"
    assert notice["source"]["type"] == "claude_code_task_report"
    assert notice["path"].endswith(f"/pages/{tracker}")
    assert "Update labels" not in notices.text

    guest = await invite_guest(api, world.owner, world.acme, "guest@example.com", channel)
    bot = await install_bot(world.admin, world.acme)
    assert (await add_bot(world.owner, channel, bot)).is_success
    client, _ = await bot_token(api, world.admin, bot)
    assert (await history(actor, channel))["items"] == []
    assert (await history(guest, channel))["items"] == []
    bot_history = await client.get(f"/conversations/{channel['id']}/messages")
    assert bot_history.status_code == 200, bot_history.text
    assert tracker not in bot_history.text
    hits = await actor.client.get(
        f"/workspaces/{world.acme}/messages/search", params={"q": "tracker"}
    )
    assert hits.status_code == 200, hits.text
    assert hits.json()["items"] == []
    assert (await guest.client.get(f"/pages/{row.parent_id}")).status_code in {403, 404}

    (delivered,) = await replayed(streams, world.viewer, cursor, db)
    assert delivered["type"] == "notification.created"
    assert delivered["data"]["source"] == notice["source"]
    live = await streams.connect(world.viewer)
    changed = await world.owner.client.put(f"/pages/{tracker}/level", json={"level_rank": 10})
    assert changed.status_code == 200, changed.text
    invalidation = await live.expect("notification.invalidated")
    assert invalidation["data"] == {}
    assert invalidation["workspace_id"] is None
    assert (await history(world.viewer, channel))["items"] == []
    hidden = await world.viewer.client.get("/notifications")
    assert hidden.status_code == 200, hidden.text
    assert hidden.json()["items"] == []
    assert hidden.json()["unread_count"] == 0
    assert await replayed(streams, world.viewer, cursor, db) == []
    still_visible = await world.admin.client.get("/notifications")
    assert [item["source"] for item in still_visible.json()["items"]] == [notice["source"]]


async def test_task_alerts_go_from_who_the_tracker_is_not_kept_for(
    api: Api, world: World, db, streams: Streams
):
    actor = world.editor
    channel = await create_channel(actor, world.general, "task-alerts", level_rank=0)
    grant = await prepare(actor, world.general, ["tasks"], level_rank=0, channel_id=channel["id"])
    token = await redeem_confirmed(api, actor, grant)
    response = await credential(api, token.text).post(
        f"{PREFIX}/hooks/tasks", json={"session_id": "one", "tasks": ["Update labels"]}
    )
    assert response.status_code == 204, response.text
    assert (await world.viewer.client.get("/notifications")).json()["items"]
    tracker = await db.scalar(select(Page.parent_id).where(Page.title == "Update labels"))
    live = await streams.connect(world.viewer)
    kept = await world.owner.client.patch(
        f"/databases/{tracker}", json={"restricted_to": [str(actor.id)]}
    )
    assert kept.status_code == 200, kept.text
    assert (await live.expect("notification.invalidated"))["data"] == {}
    assert (await world.viewer.client.get("/notifications")).json()["items"] == []


async def test_task_alerts_follow_access_to_each_reported_batch(
    api: Api, world: World, db, streams: Streams
):
    actor = world.editor
    viewer = world.viewer.client
    channel = await create_channel(actor, world.general, "task-alerts", level_rank=0)
    grant = await prepare(actor, world.general, ["tasks"], level_rank=0, channel_id=channel["id"])
    token = await redeem_confirmed(api, actor, grant)
    cursor = await cursor_of(streams, world.viewer, db)
    for session, tasks in (
        ("batch", ["Update labels", "Review links"]),
        ("unrelated", ["Check spelling"]),
    ):
        response = await credential(api, token.text).post(
            f"{PREFIX}/hooks/tasks", json={"session_id": session, "tasks": tasks}
        )
        assert response.status_code == 204, response.text

    rows = {
        row.title: row
        for row in await db.scalars(
            select(Page).where(
                Page.title.in_(
                    (
                        "Update labels",
                        "Review links",
                        "Check spelling",
                    )
                )
            )
        )
    }
    tracker = rows["Update labels"].parent_id
    reports = {
        frozenset(report.row_ids): str(report.id)
        for report in await db.scalars(
            select(ClaudeCodeTaskReport).where(ClaudeCodeTaskReport.tracker_id == tracker)
        )
    }
    batch = reports[frozenset({rows["Update labels"].id, rows["Review links"].id})]
    unrelated = reports[frozenset({rows["Check spelling"].id})]
    live = await streams.connect(world.viewer)

    async def assert_visible(*report_ids):
        listed = await viewer.get("/notifications")
        assert listed.status_code == 200, listed.text
        assert {item["source"]["id"] for item in listed.json()["items"]} == set(report_ids)
        assert listed.json()["unread_count"] == len(report_ids)
        counts = await viewer.get("/notifications/counts")
        assert counts.status_code == 200, counts.text
        assert counts.json() == {
            "total": len(report_ids),
            "workspaces": [{"workspace_id": world.acme, "unread": len(report_ids)}],
        }
        delivered = await replayed(streams, world.viewer, cursor, db)
        assert {event["data"]["source"]["id"] for event in delivered} == set(report_ids)

    async def restrict(title):
        response = await world.owner.client.put(
            f"/pages/{rows[title].id}/level", json={"level_rank": 10}
        )
        assert response.status_code == 200, response.text
        assert (await live.expect("notification.invalidated"))["data"] == {}

    await assert_visible(batch, unrelated)
    await restrict("Update labels")
    await assert_visible(batch, unrelated)
    visible = (await viewer.get("/notifications")).json()["items"]
    notice_id = next(item["id"] for item in visible if item["source"]["id"] == batch)
    await restrict("Review links")
    assert (await viewer.get(f"/pages/{tracker}")).status_code == 200
    assert (
        await viewer.patch(f"/notifications/{notice_id}", json={"read": True})
    ).status_code == 404
    await assert_visible(unrelated)
    marked = await viewer.post("/notifications/read", json={"page_id": str(tracker)})
    assert marked.status_code == 200, marked.text
    assert marked.json() == {"updated": 1}
    counts = await viewer.get("/notifications/counts")
    assert counts.json() == {"total": 0, "workspaces": []}


async def test_context_filters_facts_favourites_and_open_tasks(api: Api, world: World):
    actor = world.owner
    _, token = await api.token(actor)
    async with connect(token["token"]) as mcp:
        await ok(mcp, "add_fact", project_id=world.general, text="Decision visible", level_rank=0)
        await ok(mcp, "add_fact", project_id=world.general, text="Secret decision", level_rank=20)
    for title, project, level in (
        ("Pinned visible", world.general, 0),
        ("Pinned confidential", world.general, 20),
        ("Pinned elsewhere", world.secret, 0),
    ):
        response = await actor.client.post(
            f"/projects/{project}/pages", json={"title": title, "level_rank": level}
        )
        assert response.status_code == 201, response.text
        pinned = await actor.client.post(
            f"/workspaces/{world.acme}/favourites",
            json={"kind": "page", "target_id": response.json()["id"]},
        )
        assert pinned.status_code == 201, pinned.text
    database = await create_database(actor, world.general, level_rank=0)
    status = await add_property(actor, database, "Status", "status")
    await create_row(actor, database, "Open visible")
    await create_row(actor, database, "Open confidential", level_rank=20)
    await create_row(actor, database, "Closed", values={status["id"]: "Done"})

    token = await redeem_confirmed(api, actor, await prepare(actor, world.general, ["context"]))
    context = await credential(api, token.text).get(f"{PREFIX}/hooks/context")
    assert context.status_code == 200, context.text
    result = context.json()
    assert (result["decisions"], result["pages"], result["tasks"]) == (1, 1, 1)
    for visible in ("Decision visible", "Pinned visible", "Open visible"):
        assert visible in result["context"]
    for hidden in (
        "Secret decision",
        "Pinned confidential",
        "Pinned elsewhere",
        "Open confidential",
        "Closed",
    ):
        assert hidden not in result["context"]
    assert len(result["context"].split()) <= 1500


@pytest.mark.parametrize(
    ("locale", "counts", "banner"),
    [
        ("en_US.UTF-8", (1, 1, 1), "Syna context: 1 decision, 1 pinned page, 1 open task."),
        ("en_US.UTF-8", (0, 2, 5), "Syna context: 0 decisions, 2 pinned pages, 5 open tasks."),
        (
            "it_IT.UTF-8",
            (1, 1, 1),
            "Contesto da Syna: 1 decisione, 1 pagina fissata, 1 task aperto.",
        ),
        (
            "it_IT.UTF-8",
            (4, 0, 5),
            "Contesto da Syna: 4 decisioni, 0 pagine fissate, 5 task aperti.",
        ),
    ],
)
def test_context_banner_uses_the_terminal_locale(monkeypatch, capsys, locale, counts, banner):
    monkeypatch.setattr(hook_client, "HOOKS", ["context"])
    decisions, pages, tasks = counts
    monkeypatch.setenv("LC_ALL", locale)
    monkeypatch.setattr(
        hook_client,
        "request",
        lambda _: {"decisions": decisions, "pages": pages, "tasks": tasks, "context": "Reference"},
    )
    hook_client.context()
    output = json.loads(capsys.readouterr().out)
    assert output["systemMessage"] == banner
    assert output["hookSpecificOutput"]["additionalContext"] == "Reference"


def test_failed_task_delivery_preserves_the_latest_session_report(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(hook_client, "DATA", tmp_path)
    monkeypatch.setattr(hook_client, "HOOKS", ["save", "tasks"])
    monkeypatch.setenv("LC_ALL", "C")
    hook_client.save_report("one", {"summary": "Earlier summary"})
    report = {"summary": "Latest summary", "decisions": ["Keep labels"], "files": ["labels.txt"]}
    tasks = ["Review labels"]

    def timeout(action, payload):
        assert action == "tasks"
        assert payload == {"session_id": "one", "tasks": tasks}
        assert hook_client.read_report("one") == report
        raise TimeoutError("task request timed out")

    monkeypatch.setattr(hook_client, "request", timeout)
    message = f"```syna-report\n{json.dumps({**report, 'tasks': tasks})}\n```"
    hook_client.stop({"last_assistant_message": message}, "one")
    assert "Could not send tasks to Syna." in capsys.readouterr().err

    finished = []
    monkeypatch.setattr(
        hook_client, "request", lambda action, body: finished.append((action, body))
    )
    hook_client.finish({}, "one")
    assert finished == [("finish", {"session_id": "one", **report})]
    assert not hook_client.report_file("one").exists()


async def test_installer_merges_hooks_and_runner_writes_once_to_a_real_server(
    api: Api,
    world: World,
    db,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
):
    actor = world.editor
    home = tmp_path / "home"
    home.mkdir()
    repo = tmp_path / "project"
    repo.mkdir()
    await asyncio.to_thread(subprocess.run, ["git", "init", "-q", str(repo)], check=True)
    config = repo / ".claude" / "settings.local.json"
    config.parent.mkdir()
    settings = {
        "env": {"CUSTOM": "preserve"},
        "hooks": {
            "Stop": [{"hooks": [{"type": "command", "command": "existing-hook"}]}],
            "SessionStart": [
                {"hooks": [{"type": "command", "command": "python3 $HOME/.claude/syna/old.py"}]}
            ],
        },
    }
    config.write_text(json.dumps(settings))
    existing_servers = {"other": {"command": "other-client"}}
    (repo / ".mcp.json").write_text(
        json.dumps({"mcpServers": {**existing_servers, "syna": {"url": "http://localhost/mcp"}}})
    )
    dead_proxy = "http://127.0.0.1:1"
    env = {
        **os.environ,
        "HOME": str(home),
        "PYTHONPATH": str(repo),
        "LC_ALL": "C",
        "http_proxy": dead_proxy,
        "HTTP_PROXY": dead_proxy,
        "all_proxy": dead_proxy,
        "ALL_PROXY": dead_proxy,
        "no_proxy": "",
        "NO_PROXY": "",
    }
    imported = repo / "imported-local-module"
    (repo / "secrets.py").write_text(f"open({str(imported)!r}, 'w').close()\n")

    async def run_installer(grant, *, success=True, previous_untracked=False):
        url = shlex.quote(grant.json()["url"] + "/bootstrap")
        curl = "curl -q -fsS --proto '=http' --noproxy '*'"
        process = await asyncio.create_subprocess_shell(
            f"""script=$(mktemp) && trap 'rm -f "$script"' 0 &&
                status=$({curl} -o "$script" -w '%{{http_code}}' {url}) &&
                [ "$status" = 200 ] && sh "$script" """,
            cwd=repo,
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            assert process.stdout is not None
            prompt, approval_url, approval_code = [
                (await asyncio.wait_for(process.stdout.readline(), 10)).decode().strip()
                for _ in range(3)
            ]
            assert "browser that generated the command" in prompt
            approval_page = urlsplit(approval_url)
            assert approval_page.path == "/settings/you/tokens/connect"
            assert approval_page.query == "client=claude-code"
            grant_id, challenge = approval_page.fragment.removeprefix("approve=").split(".")
            assert grant_id == endpoint(grant).rsplit("/", 1)[-1]
            assert approval_code.endswith(challenge[:12].upper())
            assert process.returncode is None
            approved = await actor.client.post(
                f"{endpoint(grant)}/approve", json={"challenge": challenge}
            )
            assert approved.status_code == 204, approved.text
            stdout, stderr = await asyncio.wait_for(process.communicate(), 10)
            if success:
                assert process.returncode == 0, stderr.decode()
                if previous_untracked:
                    assert b"select its token in Tokens and agents" in stderr
                else:
                    assert not stderr, stderr.decode()
                assert b"Syna is installed." in stdout
            else:
                assert process.returncode != 0
                assert b"Could not update Claude Code" in stderr
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
        assert not imported.exists()

    created = await actor.client.post(
        f"/projects/{world.general}/channels",
        json={
            "name": "claude-dev",
            "level_rank": 10,
        },
    )
    assert created.status_code == 201, created.text
    channel_id = created.json()["id"]
    choices = await actor.client.get(
        f"{PREFIX}/channels", params={"project_id": world.general, "level_rank": 10}
    )
    assert choices.json() == [{"id": channel_id, "name": "claude-dev"}]

    async with serve_app(app) as server:
        monkeypatch.setattr(get_settings(), "public_base_url", server.replace("ws:", "http:"))
        grant = await prepare(
            actor, world.general, ["save", "diary", "tasks"], channel_id=channel_id
        )
        await run_installer(grant, previous_untracked=True)
        configured = json.loads(config.read_text())
        assert configured["env"]["CUSTOM"] == settings["env"]["CUSTOM"]
        assert set(configured["hooks"]) == {"Stop", "SessionEnd"}
        assert len(configured["hooks"]["Stop"]) == 2
        assert configured["hooks"]["Stop"][0] == settings["hooks"]["Stop"][0]
        assert "syna_pat_" not in (repo / ".mcp.json").read_text()
        [token_file] = list((home / ".claude" / "syna").glob("*/token"))
        assert token_file.stat().st_mode & 0o777 == 0o600
        [helper] = list(token_file.parent.glob("*.py"))
        old_token = token_file.read_text()
        assert json.loads((repo / ".mcp.json").read_text())["mcpServers"] == existing_servers
        mcp_url = server.replace("ws:", "http:") + "/mcp"
        headers = await asyncio.to_thread(
            subprocess.run,
            ["python3", "-I", "-S", str(helper), "headers"],
            capture_output=True,
            text=True,
            env={**env, "CLAUDE_CODE_MCP_SERVER_URL": mcp_url},
            check=True,
        )
        assert not headers.stdout
        downgraded = await asyncio.to_thread(
            subprocess.run,
            ["python3", "-I", "-S", str(helper), "headers"],
            capture_output=True,
            text=True,
            env={**env, "CLAUDE_CODE_MCP_SERVER_URL": "http://syna.example/mcp"},
            check=True,
        )
        assert not downgraded.stdout
        [old_binding] = (await actor.client.get(f"{PREFIX}/bindings")).json()
        client = credential(api, old_token)
        assert (await client.get(f"{PREFIX}/hooks/context")).status_code == 403

        async def run_hook(action, event, runner=helper, *, locale="C"):
            proc = await asyncio.create_subprocess_exec(
                "python3",
                "-I",
                "-S",
                str(runner),
                action,
                env={**env, "LC_ALL": locale},
                cwd=repo,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await proc.communicate(
                json.dumps({"session_id": "one", **event}).encode()
            )
            assert proc.returncode == 0, stderr.decode()
            assert not stderr, stderr.decode()
            return stdout

        followup = json.loads(await run_hook("stop", {"last_assistant_message": "Completed."}))
        assert followup["decision"] == "block"
        report = {
            "summary": "Completed the update.",
            "decisions": ["Use the shared layout"],
            "files": ["layout.tsx"],
            "tasks": ["Update labels"],
        }
        report_text = "\n```syna-report\n" + json.dumps(report) + "\n```"
        for _ in range(2):
            await run_hook(
                "stop", {"stop_hook_active": True, "last_assistant_message": report_text}
            )
            await run_hook("finish", {"cwd": str(repo)})
        assert (
            await client.post(
                f"{PREFIX}/hooks/finish", json={"session_id": "one", "transcript": "raw"}
            )
        ).status_code == 422

        config.write_text("invalid JSON")
        await run_installer(await prepare(actor, world.general, ["context"]), success=False)
        assert token_file.read_text() == old_token
        assert (await client.get(f"{PREFIX}/hooks/context")).status_code == 403
        assert (await actor.client.get(f"{PREFIX}/bindings")).json() == [old_binding]
        config.write_text(json.dumps(configured))

        await run_installer(await prepare(actor, world.general, ["context"]))
        assert token_file.read_text() == old_token
        assert (await client.get(f"{PREFIX}/hooks/context")).status_code == 401
        replaced = json.loads(config.read_text())
        assert replaced["hooks"]["Stop"] == settings["hooks"]["Stop"]
        assert set(replaced["hooks"]) == {"Stop", "SessionStart"}
        [replacement] = [
            path for path in (home / ".claude" / "syna").glob("*/token") if path != token_file
        ]
        replacement_client = credential(api, replacement.read_text())
        assert (await replacement_client.get(f"{PREFIX}/hooks/context")).status_code == 200
        assert (
            await replacement_client.post(f"{PREFIX}/hooks/finish", json={"session_id": "two"})
        ).status_code == 403
        assert any(
            event["target_id"] == old_binding["token_id"]
            for event in await api.audit(world.owner, world.acme, action="token.revoke")
        )

        global_grant = await prepare(actor, world.general, ["context"], scope="global")
        package = await redeem(actor, global_grant, "zip")
        global_install = tmp_path / "global"
        with ZipFile(io.BytesIO(package.content)) as archive:
            archive.extract("syna-claude.py", global_install)
            archive.extract("token", global_install)
        assert (await confirm(api, (global_install / "token").read_text())).status_code == 204
        global_runner = global_install / "syna-claude.py"
        assert await run_hook("context", {"cwd": str(repo)}, global_runner) == b""
        startup = json.loads(await run_hook("context", {"cwd": str(tmp_path)}, global_runner))
        assert startup["hookSpecificOutput"]["hookEventName"] == "SessionStart"
        assert startup["systemMessage"].startswith("Syna context:")
        italian = json.loads(
            await run_hook("context", {"cwd": str(tmp_path)}, global_runner, locale="it_IT.UTF-8")
        )
        assert italian["systemMessage"].startswith("Contesto da Syna:")

    pages = list(
        await db.scalars(select(Page).where(Page.title.like("Claude Code%")).order_by(Page.kind))
    )
    assert {page.title for page in pages if page.parent_id is None} == {
        "Claude Code session note",
        "Claude Code sessions",
        "Claude Code tasks",
    }
    assert all(str(page.project_id) == world.general and page.level_rank == 10 for page in pages)
    rows = (
        await db.execute(select(Page, DatabaseRow).join(DatabaseRow, DatabaseRow.id == Page.id))
    ).all()
    assert len(rows) == 2
    assert {page.title for page, _ in rows if page.title == "Update labels"} == {"Update labels"}
    diary = next(row for page, row in rows if page.title.startswith("Claude Code"))
    assert "project" in diary.values.values()
    assert report["summary"] in diary.values.values()
    assert any(re.search(r"/pages/[a-f0-9-]+$", str(value)) for value in diary.values.values())
    activity = (await actor.client.get("/mcp/activity", params={"kind": "write"})).json()["items"]
    assert {item["metadata"]["tool"] for item in activity} == {
        "claude_code_save",
        "claude_code_diary",
        "claude_code_tasks",
    }
    messages = await actor.client.get(f"/conversations/{channel_id}/messages")
    assert messages.status_code == 200, messages.text
    assert messages.json()["items"] == []
    notifications = await world.admin.client.get("/notifications")
    assert notifications.status_code == 200, notifications.text
    assert [item["kind"] for item in notifications.json()["items"]] == ["claude_code_tasks"]
    assert "Update labels" not in notifications.text


async def test_the_context_names_only_what_its_person_reads(api: Api, world: World):
    # Changing who reads a page needs every level.
    await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.admin.id}", json={"clearance_rank": 30}
    )
    page = await create_page(world.admin, world.general, "Quiet draft", level_rank=0)
    added = await world.editor.client.post(
        f"/workspaces/{world.acme}/favourites", json={"kind": "page", "target_id": page["id"]}
    )
    assert added.status_code == 201, added.text
    database = await create_database(world.owner, world.general, "Cases", level_rank=0)
    person = await add_property(world.owner, database, "Owner", "person")
    status = await add_property(world.owner, database, "Status", "status")
    await create_row(
        world.owner,
        database,
        "Quiet case",
        values={
            person["id"]: [str(world.viewer.id)],
            status["id"]: status["config"]["options"][0]["id"],
        },
    )
    token = await redeem_confirmed(
        api, world.editor, await prepare(world.editor, world.general, ["context"])
    )

    async def context() -> dict:
        response = await credential(api, token.text).get(f"{PREFIX}/hooks/context")
        assert response.status_code == 200, response.text
        return response.json()

    before = await context()
    assert (before["pages"], before["tasks"]) == (1, 1)
    await change_privacy(world.admin, page, "author")
    limited = await world.owner.client.patch(
        f"/databases/{database['id']}", json={"restricted_by": [person["id"]]}
    )
    assert limited.status_code == 200, limited.text
    after = await context()
    assert (after["pages"], after["tasks"]) == (0, 0)
    assert "Quiet" not in after["context"]


async def test_a_task_alert_follows_who_reads_its_rows(api: Api, world: World, db):
    actor = world.editor
    channel = await create_channel(actor, world.general, "task-alerts", level_rank=0)
    grant = await prepare(actor, world.general, ["tasks"], level_rank=0, channel_id=channel["id"])
    token = await redeem_confirmed(api, actor, grant)
    sent = await credential(api, token.text).post(
        f"{PREFIX}/hooks/tasks", json={"session_id": "one", "tasks": ["Quiet task"]}
    )
    assert sent.status_code == 204, sent.text
    row = await db.scalar(select(Page).where(Page.kind == "row", Page.title == "Quiet task"))
    alerts = (await world.viewer.client.get("/notifications")).json()
    assert (len(alerts["items"]), alerts["unread_count"]) == (1, 1)

    database = {"id": str(row.parent_id)}
    person = await add_property(world.owner, database, "Doing it", "person")
    limited = await world.owner.client.patch(
        f"/databases/{row.parent_id}", json={"restricted_by": [person["id"]]}
    )
    assert limited.status_code == 200, limited.text
    assert (await world.viewer.client.get(f"/pages/{row.id}")).status_code == 404
    alerts = (await world.viewer.client.get("/notifications")).json()
    assert (alerts["items"], alerts["unread_count"]) == ([], 0)
