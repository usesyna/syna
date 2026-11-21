"""Claude Code installs and hook requests use the same scoped token as MCP."""

import asyncio
import io
import json
import os
import re
import shlex
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from urllib.error import HTTPError
from urllib.parse import urlsplit
from uuid import uuid4
from zipfile import ZipFile

import pytest
from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from syna.claude_code import artifacts, hook_client, install_client
from syna.claude_code.models import ClaudeCodeInstall
from syna.config import get_settings
from syna.databases.models import DatabaseRow
from syna.main import app
from syna.mcp.models import McpFeedback
from syna.pages.models import Page
from syna.security import hash_token, new_token

from .conftest import PASSWORD, Api, World, serve_app
from .database_support import add_property, create_database, create_row
from .mcp_support import call, connect, ok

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
    [listed] = (await actor.client.get("/auth/tokens")).json()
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


async def test_manual_replacement_can_revoke_the_exact_previous_binding(api: Api, world: World):
    actor = world.editor
    previous = await prepare(actor, world.general, ["save"])
    previous_token = await redeem(actor, previous)
    replacement = await prepare(actor, world.general, ["context"])
    bundle = await redeem(actor, replacement, "zip")
    with ZipFile(io.BytesIO(bundle.content)) as archive:
        assert b"click Revoke previous token" in archive.read("README.txt")
        replacement_token = archive.read("token").decode()
    revoke = f"{PREFIX}/bindings/{previous.json()['binding_id']}"
    assert (await world.admin.client.delete(revoke)).status_code == 404
    assert len((await actor.client.get("/auth/tokens")).json()) == 2
    assert (await actor.client.delete(revoke)).status_code == 204
    assert (
        await credential(api, previous_token.text).get(f"{PREFIX}/hooks/context")
    ).status_code == 401
    assert (
        await credential(api, replacement_token).get(f"{PREFIX}/hooks/context")
    ).status_code == 200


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
    assert len((await actor.client.get("/auth/tokens")).json()) == 1
    assert (await terminal.get(f"{path}/bootstrap")).status_code == 404
    assert (await redeem(actor, grant, "README.txt")).status_code == 404


async def test_context_only_credential_cannot_send_mcp_feedback(api: Api, world: World, db):
    actor = world.editor
    token = await redeem(actor, await prepare(actor, world.general, ["context"]))
    async with connect(token.text.strip()) as mcp:
        assert "give_feedback" not in {tool.name for tool in (await mcp.list_tools()).tools}
        denied = await call(mcp, "give_feedback", kind="other", description="A report")
        assert denied.error["code"] == "tool.not_found"
    assert await db.scalar(select(McpFeedback.id)) is None

    token = await redeem(actor, await prepare(actor, world.general, ["save"]))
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


def test_installer_retires_only_bindings_tracked_for_the_canonical_destination(
    tmp_path, monkeypatch, capsys
):
    home = tmp_path / "home"
    repo_a = tmp_path / "a"
    repo_b = tmp_path / "b"
    repo_a.mkdir()
    repo_b.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(get_settings(), "public_base_url", "https://syna.example")
    retire_url = "https://syna.example/api/v1/mcp/claude-code/install/retire"
    retired = []
    monkeypatch.setattr(install_client, "retire", lambda url, token: retired.append((url, token)))

    def install(binding, token):
        files = artifacts.files_for(binding, "repository", {"context"})
        contents = artifacts.file_contents(files, "repository", {"context"}, token)
        install_client.install(
            [(file.kind, file.destination, contents[file.name]) for file in files], retire_url
        )
        return home / ".claude" / "syna" / str(binding) / "token"

    monkeypatch.chdir(repo_a)
    token_a = install(uuid4(), "a")
    shutil.copyfile(repo_a / ".mcp.json", repo_b / ".mcp.json")
    monkeypatch.chdir(repo_b)
    token_b = install(uuid4(), "b")
    assert not retired
    assert token_a.read_text() == "a\n"
    assert "revoke any remaining previous token" in capsys.readouterr().err

    # Losing the helper entry or changing the spelling of the repository path
    # does not lose the private association.
    (repo_a / ".mcp.json").write_text('{"mcpServers": {"syna": {}}}')
    alias = tmp_path / "alias"
    alias.symlink_to(repo_a, target_is_directory=True)
    monkeypatch.chdir(alias)
    replacement = install(uuid4(), "a-replacement")
    assert retired == [(retire_url, "a\n")]
    assert not token_a.exists()
    assert token_b.read_text() == "b\n"
    assert replacement.read_text() == "a-replacement\n"
    state_path = home / ".claude" / "syna" / "installations.json"
    assert state_path.stat().st_mode & 0o777 == 0o600
    state = json.loads(state_path.read_text())
    assert set(state) == {str(repo.resolve() / ".mcp.json") for repo in (repo_a, repo_b)}
    assert state[str(repo_a.resolve() / ".mcp.json")] == [[replacement.parent.name, retire_url]]
    assert "a-replacement" not in state_path.read_text()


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

    token = await redeem(actor, await prepare(actor, world.general, ["context"]))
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
                    assert b"revoke any remaining previous token" in stderr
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
        assert configured["env"] == settings["env"]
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

        async def run_hook(action, event, runner=helper):
            proc = await asyncio.create_subprocess_exec(
                "python3",
                str(runner),
                action,
                env=env,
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
        assert not token_file.exists()
        assert (await client.get(f"{PREFIX}/hooks/context")).status_code == 401
        replaced = json.loads(config.read_text())
        assert replaced["hooks"]["Stop"] == settings["hooks"]["Stop"]
        assert set(replaced["hooks"]) == {"Stop", "SessionStart"}
        [replacement] = list((home / ".claude" / "syna").glob("*/token"))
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
        global_runner = global_install / "syna-claude.py"
        assert await run_hook("context", {"cwd": str(repo)}, global_runner) == b""
        startup = json.loads(await run_hook("context", {"cwd": str(tmp_path)}, global_runner))
        assert startup["hookSpecificOutput"]["hookEventName"] == "SessionStart"
        assert startup["systemMessage"].startswith("Syna context:")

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
    assert messages.text.count("Claude Code reported new tasks.") == 1
    assert "Update labels" not in messages.text
