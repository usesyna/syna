"""Claude Code installs and hook requests use the same scoped token as MCP."""

import asyncio
import io
import json
import os
import re
import subprocess
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit
from zipfile import ZipFile

import pytest
from sqlalchemy import select, update

from syna.claude_code.models import ClaudeCodeInstall
from syna.config import get_settings
from syna.databases.models import DatabaseRow
from syna.main import app
from syna.pages.models import Page

from .conftest import Api, World, serve_app
from .database_support import add_property, create_database, create_row
from .mcp_support import connect, ok

PREFIX = "/mcp/claude-code"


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


async def redeem(api, result, file="token"):
    return await api.client().get(endpoint(result), params={"file": file})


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
    assert (await redeem(api, stale)).status_code == 404
    results = await asyncio.gather(redeem(api, grant), redeem(api, grant))
    assert sorted(result.status_code for result in results) == [200, 404]
    token = next(result for result in results if result.status_code == 200)
    assert token.text.startswith("syna_pat_")
    assert token.headers["cache-control"] == "no-store"
    assert "syna_pat_" not in grant.text
    assert (await redeem(api, grant, "zip")).status_code == 404
    assert (await redeem(api, grant, "mcp-server.json")).status_code == 200
    assert (await redeem(api, grant, "mcp-server.json")).status_code == 404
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


async def test_expiry_and_skill_download(api: Api, world: World, db):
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
    assert (await redeem(api, grant, "script")).status_code == 404
    assert (await world.editor.client.get("/auth/tokens")).json() == []

    global_grant = await prepare(world.editor, world.general, ["context"], scope="global")
    bundle = await redeem(api, global_grant, "zip")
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
        assert b"syna_pat_" not in archive.read("mcp-server.json")
    assert (await redeem(api, global_grant)).status_code == 404

    response = await world.editor.client.get(f"{PREFIX}/skill")
    with ZipFile(io.BytesIO(response.content)) as archive:
        [name] = archive.namelist()
        skill = archive.read(name).decode()
        assert name == "syna/SKILL.md"
        for tool in ("search", "get_page", "create_note", "add_fact", "give_feedback"):
            assert f"`{tool}`" in skill
        assert "syna_pat_" not in skill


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

    token = await redeem(api, await prepare(actor, world.general, ["context"]))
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
    env = {**os.environ, "HOME": str(home)}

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
        installed = await redeem(api, grant, "script")
        assert installed.status_code == 200, installed.text
        for _ in range(2):
            result = await asyncio.to_thread(
                subprocess.run,
                ["sh"],
                input=installed.text,
                text=True,
                capture_output=True,
                env=env,
                cwd=repo,
                check=False,
            )
            assert result.returncode == 0, result.stderr
        configured = json.loads(config.read_text())
        assert configured["env"] == settings["env"]
        assert set(configured["hooks"]) == {"Stop", "SessionEnd"}
        assert len(configured["hooks"]["Stop"]) == 2
        assert configured["hooks"]["Stop"][0] == settings["hooks"]["Stop"][0]
        assert "syna_pat_" not in (repo / ".mcp.json").read_text()
        [token_file] = list((home / ".claude" / "syna").glob("*/token"))
        assert token_file.stat().st_mode & 0o777 == 0o600
        [helper] = list(token_file.parent.glob("*.py"))
        client = credential(api, token_file.read_text())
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

        global_grant = await prepare(actor, world.general, ["context"], scope="global")
        package = await redeem(api, global_grant, "zip")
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
    activity = (await actor.client.get("/mcp/activity")).json()["items"]
    assert {item["metadata"]["tool"] for item in activity} == {
        "claude_code_save",
        "claude_code_diary",
        "claude_code_tasks",
    }
    messages = await actor.client.get(f"/conversations/{channel_id}/messages")
    assert messages.status_code == 200, messages.text
    assert messages.text.count("Claude Code reported new tasks.") == 1
    assert "Update labels" not in messages.text
