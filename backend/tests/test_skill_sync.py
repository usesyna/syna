"""Approved skills delivered to Claude Code and downloaded for Claude.ai."""

import asyncio
import hashlib
import io
import json
import stat
import subprocess
from email.message import Message
from urllib.error import HTTPError
from uuid import UUID, uuid4
from zipfile import ZipFile

import pytest
from sqlalchemy import update

from syna.claude_code import hook_client
from syna.main import app
from syna.skills.models import SkillVersionFile

from .conftest import serve_app
from .test_claude_code import PREFIX, credential, prepare, redeem_confirmed
from .test_claude_code import api as api
from .test_skills import BODY, SCRIPT, approve, create, propose, publish, save, see_all

HOOK = PREFIX + "/hooks/skills"
LOST = "A skill is no longer available to you."


def digest(data):
    return hashlib.sha256(data.encode()).hexdigest()


async def context_token(api, world, installation=None):
    grant = await prepare(world.admin, world.general, ["context"])
    return (await redeem_confirmed(api, world.admin, grant, installation)).text.strip()


async def test_hook_manifest_pins_access_and_usage(api, world):
    installation = uuid4()
    client = credential(api, await context_token(api, world, installation))
    skill = await create(world.editor, world.general)
    version = await publish(world.editor, world.owner, skill)
    await create(world.editor, world.general, "Draft")
    other = await create(world.owner, world.secret)
    restricted = await create(world.admin, world.general, "Restricted", level_rank=20)
    await publish(world.admin, world.owner, restricted)

    listing = await client.get(HOOK)
    assert listing.status_code == 200
    files = {"SKILL.md": version["skill_md"], "scripts/check.py": SCRIPT}
    pin = version["approved_hash"]
    assert listing.json() == [
        {
            "id": skill["id"],
            "slug": version["slug"],
            "name": version["name"],
            "version": 1,
            "content_hash": pin,
            "approved_by": "Olivia Owner",
            "approved_at": version["decided_at"],
            "files": [
                {"path": path, "sha256": digest(text), "size": len(text.encode())}
                for path, text in files.items()
            ],
        }
    ]
    url = f"{HOOK}/{skill['id']}/files"
    contents = await client.get(url, params={"content_hash": pin})
    assert contents.json()["files"] == [
        {"path": path, "sha256": digest(text), "content": text} for path, text in files.items()
    ]
    for skill_id, wrong_pin in (
        (other["id"], pin),
        (restricted["id"], pin),
        (skill["id"], "0" * 64),
    ):
        response = await client.get(f"{HOOK}/{skill_id}/files", params={"content_hash": wrong_pin})
        assert (response.status_code, response.json()["code"]) == (404, "skill.not_found")

    report = {
        "skills": [{"skill_id": s["id"], "content_hash": pin} for s in (other, restricted, skill)]
    }
    assert (await client.post(HOOK + "/usage", json=report)).status_code == 204
    usage = (await world.owner.client.get(f"/skills/{skill['id']}/usage")).json()["entries"]
    assert len(usage) == 1
    assert (
        usage[0]["user"]["user_id"],
        usage[0]["version_number"],
        usage[0]["client"],
        usage[0]["installation_id"],
    ) == (str(world.admin.id), 1, "claude_code", str(installation))
    for hidden in (other, restricted):
        assert (await world.owner.client.get(f"/skills/{hidden['id']}/usage")).json()[
            "entries"
        ] == []
    assert (await client.post(f"/skills/{skill['id']}/usage", json={})).status_code == 403
    assert (await world.admin.client.post(f"/skills/{skill['id']}/trash")).status_code == 200
    assert (await client.get(HOOK)).json() == []
    assert (await client.get(url, params={"content_hash": pin})).status_code == 404


async def test_download_records_exact_approved_version_even_after_rollback(api, world):
    user = world.editor
    skill = await create(user, world.general)
    first = await publish(user, world.admin, skill)
    await save(user, skill, body=BODY + "Version two.")
    second = await publish(user, world.admin, skill)
    rollback = await user.client.post(
        f"/skills/{skill['id']}/rollback", json={"version_id": first["id"]}
    )
    third = rollback.json()
    await see_all(world.owner, third)
    assert (await approve(world.owner, third)).status_code == 200
    assert first["content_hash"] == third["content_hash"]
    for version in (third, second, first):
        url = f"/skill-versions/{version['id']}/download"
        response = await user.client.get(url)
        assert response.status_code == 200
        assert response.headers["content-type"] == "application/zip"
        assert (
            response.headers["content-disposition"]
            == f'attachment; filename="{skill["slug"]}-v{version["number"]}.zip"'
        )
        assert response.headers["cache-control"] == "no-store"
        with ZipFile(io.BytesIO(response.content)) as archive:
            prefix = skill["slug"] + "/"
            assert archive.namelist() == [prefix + "SKILL.md", prefix + "scripts/check.py"]
            assert archive.read(prefix + "SKILL.md").decode() == version["skill_md"]
            assert archive.read(prefix + "scripts/check.py").decode() == SCRIPT
        entries = (await world.admin.client.get(f"/skills/{skill['id']}/usage")).json()["entries"]
        assert [
            (u["user"]["user_id"], u["client"], u["installation_id"], u["version_number"])
            for u in entries
        ] == [(str(user.id), "claude_ai", "", version["number"])]

    url = f"/skill-versions/{third['id']}/download"
    assert (await world.viewer.client.get(url)).json()["code"] == "skill.version_not_found"
    pat = credential(api, await context_token(api, world))
    assert (await pat.get(url)).json()["code"] == "auth.session_required"
    await save(user, skill, body="Unreviewed changes.")
    draft = await propose(user, skill)
    assert (await user.client.get(f"/skill-versions/{draft['id']}/download")).status_code == 404
    assert (await world.admin.client.post(f"/skills/{skill['id']}/suspend")).status_code == 200
    assert (await user.client.get(url)).json()["code"] == "skill.version_not_found"
    assert (await user.client.post(f"/skills/{skill['id']}/trash")).status_code == 200
    assert (await user.client.get(f"/skill-versions/{first['id']}/download")).status_code == 404


async def test_corrupted_approved_content_is_withheld_from_both_channels(api, world, db):
    skill = await create(world.editor, world.general)
    version = await publish(world.editor, world.admin, skill)
    client = credential(api, await context_token(api, world))
    await db.execute(
        update(SkillVersionFile)
        .where(SkillVersionFile.version_id == UUID(version["id"]))
        .values(content="changed after approval")
    )
    await db.commit()
    assert (await client.get(HOOK)).json() == []
    files = await client.get(
        f"{HOOK}/{skill['id']}/files", params={"content_hash": version["content_hash"]}
    )
    download = await world.editor.client.get(f"/skill-versions/{version['id']}/download")
    assert (files.status_code, files.json()["code"]) == (404, "skill.not_found")
    assert (download.status_code, download.json()["code"]) == (404, "skill.version_not_found")
    assert (await world.owner.client.get(f"/skills/{skill['id']}/usage")).json()["entries"] == []


async def test_repository_sync_against_server(api, world, tmp_path, monkeypatch):
    skill = await create(world.editor, world.general)
    first = await publish(world.editor, world.admin, skill)
    data = tmp_path / "private"
    data.mkdir()
    (data / "token").write_text(await context_token(api, world))
    repo = tmp_path / "repo"
    await asyncio.to_thread(subprocess.run, ["git", "init", "-q", str(repo)], check=True)
    cwd = repo / "work"
    cwd.mkdir()
    monkeypatch.setattr(hook_client, "DATA", data)
    monkeypatch.setenv("LC_ALL", "C")
    target = repo / ".claude" / "skills" / skill["slug"]
    body = target / "SKILL.md"
    script = target / "scripts" / "check.py"
    marker = target / ".syna.json"
    async with serve_app(app) as url:
        monkeypatch.setattr(
            hook_client, "API_URL", url.replace("ws:", "http:") + "/api/v1" + PREFIX + "/hooks"
        )

        async def sync():
            return await asyncio.to_thread(hook_client.sync_skills, cwd)

        assert await sync() == ['Skill "Release notes" added (v1)']
        assert body.read_text() == first["skill_md"]
        assert script.read_text() == SCRIPT
        assert (stat.S_IMODE(body.stat().st_mode), stat.S_IMODE(script.stat().st_mode)) == (
            0o644,
            0o755,
        )
        assert json.loads(marker.read_text()) == {
            "version": 1,
            "content_hash": first["content_hash"],
            "files": {"SKILL.md": digest(first["skill_md"]), "scripts/check.py": digest(SCRIPT)},
        }
        mtime = marker.stat().st_mtime_ns
        assert await sync() == []
        assert marker.stat().st_mtime_ns == mtime
        body.write_bytes(b"my edit\xff")
        script.unlink()
        await save(world.editor, skill, body=BODY + "New version.")
        second = await publish(world.editor, world.admin, skill)
        notices = await sync()
        assert 'Skill "Release notes" updated to v2' in notices
        (copy,) = (data / "edited" / skill["slug"]).glob("*/SKILL.md")
        assert any(str(copy.parent) in notice and skill["name"] in notice for notice in notices)
        assert copy.read_bytes() == b"my edit\xff"
        assert body.read_text() == second["skill_md"]
        assert script.read_text() == SCRIPT
        entries = (await world.owner.client.get(f"/skills/{skill['id']}/usage")).json()["entries"]
        assert entries[0]["version_number"] == 2
        script.write_text("last edit")
        assert (await world.admin.client.post(f"/skills/{skill['id']}/suspend")).status_code == 200
        assert await sync() == [LOST]
        assert not target.exists()
        assert next((data / "edited").glob("*/*/scripts/check.py")).read_text() == "last edit"


@pytest.fixture
def local_skill(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("LC_ALL", "it_IT.UTF-8")
    monkeypatch.setattr(hook_client, "SCOPE", "global")
    monkeypatch.setattr(hook_client, "HOOKS", ["context"])
    monkeypatch.setattr(hook_client, "DATA", tmp_path / "private")
    files = {"SKILL.md": "approved", "scripts/check": "#!test"}
    manifest = {
        "slug": "one",
        "name": "One",
        "id": str(uuid4()),
        "version": 1,
        "content_hash": "1" * 64,
        "files": [{"path": p, "sha256": digest(t), "size": len(t)} for p, t in files.items()],
    }
    calls = []

    def request(action, payload=None):
        calls.append((action, payload))
        if action == "skills":
            return [manifest]
        if action == "context":
            return {"decisions": 1, "pages": 0, "tasks": 0, "context": "Reference"}
        if action == "skills/usage":
            return None
        assert action == f"skills/{manifest['id']}/files?content_hash={manifest['content_hash']}"
        return {"files": [{"path": p, "content": t, "sha256": digest(t)} for p, t in files.items()]}

    monkeypatch.setattr(hook_client, "request", request)
    return tmp_path / ".claude" / "skills" / "one", manifest, files, calls


def test_local_edits_and_locale(local_skill, tmp_path, capsys):
    target, manifest, _, calls = local_skill
    target.mkdir(parents=True)
    body = target / "SKILL.md"
    body.write_text("my original")
    hook_client.context(tmp_path)
    output = json.loads(capsys.readouterr().out)
    assert "Skill «One» aggiunta (v1)" in output["systemMessage"]
    assert "Modifiche locali" in output["systemMessage"]
    assert next((tmp_path / "private/edited").glob("*/*/SKILL.md")).read_text() == "my original"
    calls.clear()
    assert hook_client.sync_skills(tmp_path) == []
    assert [action for action, _ in calls] == ["skills", "skills/usage"]
    manifest.update(version=2, content_hash="2" * 64)
    assert hook_client.sync_skills(tmp_path) == ["Skill «One» aggiornata alla v2"]
    body.unlink()
    assert hook_client.sync_skills(tmp_path) == []
    assert body.read_text() == "approved"


@pytest.mark.parametrize(
    "bad_path", ["../x", "/etc/x", "a//b", "a/./b", "a\\b", "a\x00b", ".syna.json"]
)
def test_unsafe_path_is_refused(local_skill, tmp_path, capsys, bad_path):
    target, manifest, _, calls = local_skill
    manifest["files"][1]["path"] = bad_path
    assert hook_client.sync_skills(tmp_path) == []
    assert not (target / ".syna.json").exists()
    assert capsys.readouterr().err
    assert [action for action, _ in calls] == ["skills"]


@pytest.mark.parametrize("change", ["symlink", "digest", "missing", "extra", "slug"])
def test_invalid_update_preserves_installation(local_skill, tmp_path, capsys, change):
    target, manifest, files, calls = local_skill
    hook_client.sync_skills(tmp_path)
    marker = (target / ".syna.json").read_bytes()
    manifest.update(version=2, content_hash="2" * 64)
    if change == "symlink":
        (target / "scripts").rename(tmp_path / "outside")
        (target / "scripts").symlink_to(tmp_path / "outside")
    elif change == "digest":
        files["scripts/check"] = "different"
    elif change == "missing":
        del files["scripts/check"]
    elif change == "extra":
        files["other"] = "unexpected"
    else:
        manifest["slug"] = "../outside"
    calls.clear()
    assert hook_client.sync_skills(tmp_path) == []
    assert (target / ".syna.json").read_bytes() == marker
    assert (target / "scripts/check").read_text() == "#!test"
    assert capsys.readouterr().err
    assert "skills/usage" not in [action for action, _ in calls]


@pytest.mark.parametrize(
    ("status", "code", "removed"),
    [
        (403, "permission.denied", True),
        (404, "project.not_found", True),
        (403, "claude_code.access_changed", False),
        (500, "server.error", False),
        (None, None, False),
    ],
)
def test_list_failure_in_session_start(
    local_skill, tmp_path, monkeypatch, capsys, status, code, removed
):
    target, _, _, _ = local_skill
    hook_client.sync_skills(tmp_path)
    (target / "unmanaged.txt").write_text("mine")
    original = hook_client.request

    def request(action, payload=None):
        if action == "skills":
            if status is None:
                raise TimeoutError
            raise HTTPError(
                "http://localhost",
                status,
                "",
                Message(),
                io.BytesIO(json.dumps({"code": code}).encode()),
            )
        return original(action, payload)

    monkeypatch.setattr(hook_client, "request", request)
    hook_client.context(tmp_path)
    output = json.loads(capsys.readouterr().out)
    assert output["hookSpecificOutput"]["additionalContext"] == "Reference"
    assert ("Una skill non è più disponibile per te." in output["systemMessage"]) == removed
    assert "One" not in output["systemMessage"]
    assert (target / "SKILL.md").exists() != removed
    assert (target / "unmanaged.txt").read_text() == "mine"


def test_skill_sync_runs_when_context_is_empty(local_skill, tmp_path, monkeypatch, capsys):
    target, _, _, _ = local_skill
    original = hook_client.request
    monkeypatch.setattr(
        hook_client,
        "request",
        lambda action, payload=None: None if action == "context" else original(action, payload),
    )
    hook_client.context(tmp_path)
    assert (target / ".syna.json").is_file()
    assert not capsys.readouterr().out


def test_failed_repair_omits_usage_and_retries(local_skill, tmp_path, monkeypatch, capsys):
    target, _, files, calls = local_skill
    hook_client.sync_skills(tmp_path)
    (target / "scripts/check").write_text("hand edited")
    files["scripts/check"] = "corrupt download"
    calls.clear()
    assert hook_client.sync_skills(tmp_path) == []
    assert (target / "scripts/check").read_text() == "hand edited"
    assert all(action != "skills/usage" for action, _ in calls)
    assert capsys.readouterr().err
    files["scripts/check"] = "#!test"
    original = hook_client.request

    def request(action, payload=None):
        if action == "skills/usage":
            raise TimeoutError
        return original(action, payload)

    monkeypatch.setattr(hook_client, "request", request)
    notices = hook_client.sync_skills(tmp_path)
    assert len(notices) == 1
    assert (target / "scripts/check").read_text() == "#!test"
    assert not capsys.readouterr().err


@pytest.mark.parametrize("revoked", [False, True])
def test_interrupted_first_install_can_be_repaired_or_revoked(
    local_skill, tmp_path, monkeypatch, revoked
):
    target, _, _, calls = local_skill
    write = hook_client.write_skill_file

    def interrupt(directory, path, data, mode):
        if path == "scripts/check":
            raise OSError("interrupted write")
        write(directory, path, data, mode)

    monkeypatch.setattr(hook_client, "write_skill_file", interrupt)
    assert hook_client.sync_skills(tmp_path) == []
    assert (target / "SKILL.md").is_file()
    assert all(action != "skills/usage" for action, _ in calls)
    monkeypatch.setattr(hook_client, "write_skill_file", write)
    if revoked:
        monkeypatch.setattr(hook_client, "request", lambda action: [])
        assert hook_client.sync_skills(tmp_path) == ["Una skill non è più disponibile per te."]
        assert not target.exists()
    else:
        assert hook_client.sync_skills(tmp_path) == ["Skill «One» aggiunta (v1)"]
        assert (target / "scripts/check").read_text() == "#!test"
        assert "pending" not in json.loads((target / ".syna.json").read_text())
