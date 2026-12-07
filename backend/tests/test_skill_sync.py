"""Approved skills delivered to Claude Code and downloaded for Claude.ai."""

import asyncio
import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
from email.message import Message
from urllib.error import HTTPError
from uuid import UUID, uuid4
from zipfile import ZipFile

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text, update

from syna.claude_code import hook_client, install_client
from syna.main import app
from syna.skills.models import SkillVersion, SkillVersionFile

from .conftest import serve_app
from .test_claude_code import PREFIX, credential, prepare, redeem_confirmed
from .test_claude_code import api as api
from .test_skills import BODY, SCRIPT, approve, create, propose, publish, save, see_all

HOOK = PREFIX + "/hooks/skills"
LOST = "A skill is no longer available to you."


def digest(data):
    return hashlib.sha256(data.encode()).hexdigest()


async def skills_token(api, world, installation=None):
    grant = await prepare(world.admin, world.general, ["skills"])
    return (await redeem_confirmed(api, world.admin, grant, installation)).text.strip()


async def test_hook_manifest_pins_access_and_usage(api, world):
    installation = uuid4()
    client = credential(api, await skills_token(api, world, installation))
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
            "version_id": version["id"],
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
        {"path": path, "sha256": digest(text), "content": text, "encoding": "text"}
        for path, text in files.items()
    ]
    for skill_id, wrong_pin in (
        (other["id"], pin),
        (restricted["id"], pin),
        (skill["id"], "0" * 64),
    ):
        response = await client.get(f"{HOOK}/{skill_id}/files", params={"content_hash": wrong_pin})
        assert (response.status_code, response.json()["code"]) == (404, "skill.not_found")

    report = {
        "skills": [
            {"skill_id": s["id"], "version_id": version["id"], "content_hash": pin}
            for s in (other, restricted, skill)
        ]
    }
    for version_id, content_hash in ((str(uuid4()), pin), (version["id"], "0" * 64)):
        invalid = {
            "skills": [
                {"skill_id": skill["id"], "version_id": version_id, "content_hash": content_hash}
            ]
        }
        assert (await client.post(HOOK + "/usage", json=invalid)).status_code == 204
    assert (await world.owner.client.get(f"/skills/{skill['id']}/usage")).json()["entries"] == []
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
            assert archive.getinfo(prefix + "SKILL.md").external_attr >> 16 & 0o777 == 0o600
            assert archive.getinfo(prefix + "scripts/check.py").external_attr >> 16 & 0o777 == 0o700
            assert archive.read(prefix + "SKILL.md").decode() == version["skill_md"]
            assert archive.read(prefix + "scripts/check.py").decode() == SCRIPT
        entries = (await world.admin.client.get(f"/skills/{skill['id']}/usage")).json()["entries"]
        assert [
            (u["user"]["user_id"], u["client"], u["installation_id"], u["version_number"])
            for u in entries
        ] == [(str(user.id), "claude_ai", "", version["number"])]

    generic = await user.client.post(
        f"/skills/{skill['id']}/usage",
        json={"client": "claude_ai", "installation_id": "", "content_hash": second["content_hash"]},
    )
    assert generic.status_code == 204
    events = await api.audit(world.owner, world.acme, action="skill.download")
    assert [
        (
            e["actor"]["user_id"],
            e["target_id"],
            e["metadata"]["version_id"],
            e["metadata"]["content_hash"],
        )
        for e in events
    ] == [(str(user.id), skill["id"], v["id"], v["content_hash"]) for v in (first, second, third)]
    token = credential(api, await skills_token(api, world))
    report = {
        "skills": [
            {
                "skill_id": skill["id"],
                "version_id": first["id"],
                "content_hash": first["content_hash"],
            }
        ]
    }
    assert (await token.post(HOOK + "/usage", json=report)).status_code == 204
    usage = (await world.admin.client.get(f"/skills/{skill['id']}/usage")).json()["entries"]
    assert [entry["version_number"] for entry in usage if entry["client"] == "claude_code"] == [1]

    url = f"/skill-versions/{third['id']}/download"
    assert (await world.viewer.client.get(url)).json()["code"] == "skill.version_not_found"
    pat = credential(api, await skills_token(api, world))
    assert (await pat.get(url)).json()["code"] == "auth.session_required"
    await save(user, skill, body="Unreviewed changes.")
    draft = await propose(user, skill)
    assert (await user.client.get(f"/skill-versions/{draft['id']}/download")).status_code == 404
    assert (await world.admin.client.post(f"/skills/{skill['id']}/suspend")).status_code == 200
    assert (await user.client.get(url)).json()["code"] == "skill.version_not_found"
    assert (await user.client.get(f"/skill-versions/{first['id']}/download")).status_code == 404
    await see_all(world.admin, draft)
    assert (await approve(world.admin, draft)).status_code == 200
    assert (await user.client.get(f"/skill-versions/{first['id']}/download")).status_code == 200
    assert (await user.client.get(url)).status_code == 404
    assert (await user.client.post(f"/skills/{skill['id']}/trash")).status_code == 200
    assert (await user.client.get(f"/skill-versions/{first['id']}/download")).status_code == 404


async def test_corrupted_approved_content_is_withheld_from_both_channels(api, world, db):
    skill = await create(world.editor, world.general)
    version = await publish(world.editor, world.admin, skill)
    client = credential(api, await skills_token(api, world))
    await db.execute(
        update(SkillVersionFile)
        .where(SkillVersionFile.version_id == UUID(version["id"]))
        .values(stored_content="changed after approval")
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
    data = tmp_path / str(uuid4())
    data.mkdir()
    (data / "token").write_text(await skills_token(api, world))
    repo = tmp_path / "repo"
    await asyncio.to_thread(subprocess.run, ["git", "init", "-q", str(repo)], check=True)
    cwd = repo / "work"
    cwd.mkdir()
    monkeypatch.setattr(hook_client, "DATA", data)
    monkeypatch.setenv("LC_ALL", "C")
    target = repo / ".claude" / "skills" / skill["slug"]
    body = target / "SKILL.md"
    script = target / "scripts" / "check.py"
    inventory = data / "skills" / skill["slug"]
    async with serve_app(app) as url:
        monkeypatch.setattr(
            hook_client, "API_URL", url.replace("ws:", "http:") + "/api/v1" + PREFIX + "/hooks"
        )

        bind_repository(repo, data, hook_client.API_URL)

        async def sync():
            return await asyncio.to_thread(hook_client.sync_skills, cwd)

        assert await sync() == ['Skill "Release notes" added (v1)']
        assert body.read_text() == first["skill_md"]
        assert (
            await asyncio.to_thread(
                subprocess.check_output,
                [
                    "git",
                    "-C",
                    repo,
                    "ls-files",
                    "--others",
                    "--exclude-standard",
                    "--",
                    ".claude/skills",
                    ".claude/.syna-skill-sync",
                ],
            )
            == b""
        )
        assert script.read_text() == SCRIPT
        assert (stat.S_IMODE(body.stat().st_mode), stat.S_IMODE(script.stat().st_mode)) == (
            0o600,
            0o700,
        )
        assert json.loads(inventory.read_text()) == {
            "version": 1,
            "version_id": first["id"],
            "content_hash": first["content_hash"],
            "files": {"SKILL.md": digest(first["skill_md"]), "scripts/check.py": digest(SCRIPT)},
        }
        mtime = inventory.stat().st_mtime_ns
        assert await sync() == []
        assert inventory.stat().st_mtime_ns == mtime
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


def bind_repository(repo, data, api_url):
    with install_client.open_directory(repo) as directory:
        fingerprint = install_client.checkout_fingerprint(
            directory, api_url.rsplit("/", 1)[0] + "/install/confirm", "repository"
        )
    (data / "checkout").write_text(fingerprint)
    config = repo / ".claude/settings.local.json"
    config.parent.mkdir(exist_ok=True)
    config.write_text(
        json.dumps(
            {"env": {install_client.INSTALLATION_ENV: f"{fingerprint}:{uuid4()}:{data.name}"}}
        )
    )


def manifest_pin(name, files):
    return digest(
        json.dumps(
            {"format": 1, "name": name, "files": sorted((p, digest(t)) for p, t in files.items())},
            ensure_ascii=False,
            separators=(",", ":"),
        )
    )


@pytest.fixture
def local_skill(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("LC_ALL", "it_IT.UTF-8")
    monkeypatch.setattr(hook_client, "SCOPE", "global")
    monkeypatch.setattr(hook_client, "HOOKS", ["context", "skills"])
    monkeypatch.setattr(hook_client, "DATA", tmp_path / "private")
    files = {"SKILL.md": "approved", "scripts/check": "#!test"}
    manifest = {
        "slug": "one",
        "name": "One",
        "id": str(uuid4()),
        "version": 1,
        "version_id": str(uuid4()),
        "content_hash": manifest_pin("One", files),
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
    manifest.update(version=2, version_id=str(uuid4()))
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
    assert not target.exists()
    assert capsys.readouterr().err
    assert [action for action, _ in calls] == ["skills"]


@pytest.mark.parametrize("change", ["pin", "digest", "missing", "extra", "slug"])
def test_invalid_update_preserves_installation(local_skill, tmp_path, capsys, change):
    target, manifest, files, calls = local_skill
    hook_client.sync_skills(tmp_path)
    inventory = (tmp_path / "private/skills/one").read_bytes()
    manifest.update(version=2, version_id=str(uuid4()))
    if change == "pin":
        files["SKILL.md"] = "unapproved"
        manifest["files"][0]["sha256"] = digest(files["SKILL.md"])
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
    assert (tmp_path / "private/skills/one").read_bytes() == inventory
    assert (target / "scripts/check").read_text() == "#!test"
    assert capsys.readouterr().err
    assert "skills/usage" not in [action for action, _ in calls]


@pytest.mark.parametrize(
    ("status", "code", "removed"),
    [
        (401, "auth.invalid_token", True),
        (401, "auth.other_error", False),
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
    if removed:
        assert not target.exists()
        assert next((tmp_path / "private/edited").glob("*/*/unmanaged.txt")).read_text() == "mine"
    else:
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
    assert (target / "SKILL.md").is_file()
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
            write(directory, ".syna-incomplete", b"unfinished staged bytes", mode)
            raise OSError("interrupted write")
        write(directory, path, data, mode)

    monkeypatch.setattr(hook_client, "write_skill_file", interrupt)
    assert hook_client.sync_skills(tmp_path) == []
    assert not target.exists()
    assert all(action != "skills/usage" for action, _ in calls)
    monkeypatch.setattr(hook_client, "write_skill_file", write)
    if revoked:
        monkeypatch.setattr(hook_client, "request", lambda action: [])
        assert hook_client.sync_skills(tmp_path) == []
        assert not target.exists()
    else:
        assert hook_client.sync_skills(tmp_path) == ["Skill «One» aggiunta (v1)"]
        assert (target / "scripts/check").read_text() == "#!test"
        assert "pending" not in json.loads((tmp_path / "private/skills/one").read_text())
    assert not (tmp_path / "private/edited").exists()


def test_revocation_recovers_both_trees_after_interrupted_exchange(
    local_skill, tmp_path, monkeypatch
):
    target, manifest, files, _ = local_skill
    hook_client.sync_skills(tmp_path)
    (target / "SKILL.md").write_bytes(b"old local edit")
    files["SKILL.md"] = "new approved text"
    manifest["files"][0]["sha256"] = digest(files["SKILL.md"])
    manifest.update(version=2, version_id=str(uuid4()), content_hash=manifest_pin("One", files))
    original = hook_client.publish_tree

    def interrupt(*args):
        original(*args)
        raise OSError("interrupted after exchange")

    monkeypatch.setattr(hook_client, "publish_tree", interrupt)
    assert hook_client.sync_skills(tmp_path) == []
    assert (target / "SKILL.md").read_text() == "new approved text"
    assert not (target / ".syna.json").exists()
    (target / "local").write_bytes(b"new local edit")
    monkeypatch.setattr(hook_client, "request", lambda action: [])
    assert hook_client.sync_skills(tmp_path) == ["Una skill non è più disponibile per te."]
    assert not target.exists()
    assert not (hook_client.DATA / "skills/one").exists()
    saved = {p.name: p.read_bytes() for p in (hook_client.DATA / "edited/one").glob("*/*")}
    assert saved == {"SKILL.md": b"old local edit", "local": b"new local edit"}


@pytest.mark.parametrize("damage", ["missing", "invalid", "link"])
def test_inventory_revokes_damaged_installation(local_skill, tmp_path, monkeypatch, damage):
    target, _, _, _ = local_skill
    hook_client.sync_skills(tmp_path)
    outside = tmp_path / "outside"
    outside.write_bytes(b"private external bytes")
    marker = target / ".syna.json"
    if damage == "invalid":
        marker.write_text("{")
    elif damage == "link":
        marker.symlink_to(outside)
    (target / "scripts/check").unlink()
    (target / "scripts/check").symlink_to(outside)
    (target / "local").write_text("keep")
    monkeypatch.setattr(hook_client, "request", lambda action: [])
    assert hook_client.sync_skills(tmp_path) == ["Una skill non è più disponibile per te."]
    assert not target.exists()
    assert outside.read_bytes() == b"private external bytes"
    saved = [p for p in (tmp_path / "private/edited").rglob("*") if p.is_file()]
    assert [(p.name, p.read_text()) for p in saved] == [("local", "keep")]


def test_atomic_update_recovers_late_edit_and_local_addition(local_skill, tmp_path, monkeypatch):
    target, manifest, files, calls = local_skill
    hook_client.sync_skills(tmp_path)
    extra = target / "unlisted"
    extra.write_text("local file")
    calls.clear()
    hook_client.sync_skills(tmp_path)
    assert not extra.exists()
    assert next((tmp_path / "private/edited").glob("*/*/unlisted")).read_text() == "local file"
    files["SKILL.md"] = "second version"
    manifest["files"][0]["sha256"] = digest(files["SKILL.md"])
    manifest.update(version=2, version_id=str(uuid4()), content_hash=manifest_pin("One", files))
    publish = hook_client.publish_tree

    def interrupt(*args):
        raise OSError("publication interrupted")

    monkeypatch.setattr(hook_client, "publish_tree", interrupt)
    assert hook_client.sync_skills(tmp_path) == []
    assert (target / "SKILL.md").read_text() == "approved"
    assert (target / "scripts/check").read_text() == "#!test"
    assert json.loads((tmp_path / "private/skills/one").read_text())["version"] == 1

    def edit_then_publish(*args):
        (target / "SKILL.md").write_text("edit at publication")
        publish(*args)

    monkeypatch.setattr(hook_client, "publish_tree", edit_then_publish)
    hook_client.sync_skills(tmp_path)
    assert (target / "SKILL.md").read_text() == "second version"
    assert (
        next((tmp_path / "private/edited").glob("*/*/SKILL.md")).read_text()
        == "edit at publication"
    )


@pytest.mark.parametrize("track_during_fetch", [False, True])
def test_repository_identity_and_tracked_collision(
    local_skill, tmp_path, monkeypatch, track_during_fetch
):
    _, _, _, calls = local_skill
    data = tmp_path / str(uuid4())
    data.mkdir()
    monkeypatch.setattr(hook_client, "DATA", data)
    monkeypatch.setattr(hook_client, "SCOPE", "repository")
    repo = tmp_path / "bound"
    subprocess.run(["git", "init", "-q", repo], check=True)
    bind_repository(repo, data, hook_client.API_URL)
    nested = repo / "nested"
    subprocess.run(["git", "init", "-q", nested], check=True)
    shutil.copytree(repo / ".claude", nested / ".claude")
    for cwd in [nested, tmp_path]:
        assert hook_client.sync_skills(cwd) == []
        assert not (cwd / ".claude/skills").exists()
    assert calls == []
    target = repo / ".claude/skills/one"
    target.mkdir(parents=True)
    (target / "SKILL.md").write_text("committed locally")

    def track():
        subprocess.run(["git", "-C", repo, "add", "-f", ".claude/skills/one"], check=True)

    if track_during_fetch:
        original = hook_client.fetch_skill_files

        def fetch(skill, approved):
            track()
            return original(skill, approved)

        monkeypatch.setattr(hook_client, "fetch_skill_files", fetch)
    else:
        track()
    assert hook_client.sync_skills(repo) == []
    assert (target / "SKILL.md").read_text() == "committed locally"
    assert len(calls) == (2 if track_during_fetch else 1)
    assert all(action != "skills/usage" for action, _ in calls)


@pytest.fixture
def bound_repo(local_skill, tmp_path, monkeypatch):
    repo, data = tmp_path / "repo", tmp_path / str(uuid4())
    subprocess.run(["git", "init", "-q", repo], check=True)
    data.mkdir()
    bind_repository(repo, data, hook_client.API_URL)
    monkeypatch.setattr(hook_client, "SCOPE", "repository")
    monkeypatch.setattr(hook_client, "DATA", data)
    return repo, repo / ".claude/skills/one", data / "skills/one"


def test_mixed_case_index_blocks_skill_publication(bound_repo, local_skill):
    repo, target, _ = bound_repo
    # Write the index entry directly so this covers both kinds of filesystem.
    blob = (
        subprocess.check_output(
            ["git", "-C", repo, "hash-object", "-w", "--stdin"], input=b"tracked"
        )
        .strip()
        .decode()
    )
    subprocess.run(
        [
            "git",
            "-C",
            repo,
            "update-index",
            "--add",
            "--cacheinfo",
            f"100644,{blob},.CLAUDE/skills/One/SKILL.md",
        ],
        check=True,
    )
    assert hook_client.sync_skills(repo) == []
    assert not target.exists()
    assert [action for action, _ in local_skill[3]] == ["skills"]


def test_revocation_with_read_only_exclude(bound_repo, monkeypatch, capsys):
    repo, target, inventory = bound_repo
    hook_client.sync_skills(repo)
    (target / "SKILL.md").write_bytes(b"edited")
    exclude = repo / ".git/info/exclude"
    exclude.chmod(0o444)
    original_open = os.open

    def open_file(path, flags, *args, **kwargs):
        if path == "exclude" and flags & (os.O_RDWR | os.O_WRONLY):
            pytest.fail("Revocation opened the exclude file for writing")
        return original_open(path, flags, *args, **kwargs)

    def revoked(*_):
        raise HTTPError(
            "http://localhost", 401, "", Message(), io.BytesIO(b'{"code":"auth.invalid_token"}')
        )

    monkeypatch.setattr(os, "open", open_file)
    monkeypatch.setattr(hook_client, "request", revoked)
    monkeypatch.setenv("LC_ALL", "C")
    hook_client.context(repo)
    assert json.loads(capsys.readouterr().out) == {"systemMessage": LOST}
    assert not target.exists()
    assert not inventory.exists()
    assert next((hook_client.DATA / "edited/one").glob("*/SKILL.md")).read_bytes() == b"edited"


@pytest.mark.parametrize("owned", [True, False])
def test_tracked_skill_survives_revocation(bound_repo, local_skill, monkeypatch, owned):
    repo, target, inventory = bound_repo
    hook_client.sync_skills(repo)
    (target / ".syna.json").write_bytes(inventory.read_bytes())
    if not owned:
        inventory.unlink()
    subprocess.run(["git", "-C", repo, "add", "-f", ".claude/skills/one"], check=True)
    monkeypatch.setattr(hook_client, "request", lambda action: [])
    assert hook_client.sync_skills(repo) == []
    assert (target / "SKILL.md").read_text() == local_skill[2]["SKILL.md"]
    assert inventory.is_file() == owned


def test_legacy_marker_only_adopted_after_tracked_check(bound_repo, local_skill, monkeypatch):
    repo, target, inventory = bound_repo
    target.mkdir(parents=True)
    (target / "SKILL.md").write_text("local edit")
    marker = target / ".syna.json"
    marker.write_text(json.dumps(hook_client.approved_state(local_skill[1])))
    with monkeypatch.context() as patch:
        patch.setattr(hook_client, "request", lambda action: [])
        assert hook_client.sync_skills(repo) == []
        assert marker.is_file()
    subprocess.run(["git", "-C", repo, "add", "-f", ".claude/skills/one"], check=True)
    original_state = hook_client.skill_state

    def inventory_only(directory, filename=None):
        assert filename == "one"
        return original_state(directory, filename)

    with monkeypatch.context() as patch:
        patch.setattr(hook_client, "skill_state", inventory_only)
        assert hook_client.sync_skills(repo) == []
    assert not inventory.exists()
    assert (target / "SKILL.md").read_text() == "local edit"
    subprocess.run(["git", "-C", repo, "rm", "-qr", "--cached", ".claude/skills/one"], check=True)
    hook_client.sync_skills(repo)
    assert (target / "SKILL.md").read_text() == "approved"
    assert not marker.exists()
    assert json.loads(inventory.read_text()) == hook_client.approved_state(local_skill[1])


@pytest.mark.parametrize("loss", ["unlisted", "revoked", "denied", "missing", "listed", "disabled"])
def test_global_session_with_repository_install_only_reconciles_removals(
    local_skill, tmp_path, monkeypatch, capsys, loss
):
    target, manifest, _, _ = local_skill
    hook_client.sync_skills(tmp_path)
    (target / "SKILL.md").write_text("local edit")
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", repo], check=True)
    (repo / ".claude").mkdir()
    (repo / ".claude/settings.local.json").write_text('{"env":{"SYNA_INSTALLATION":"present"}}')
    calls = []

    def request(action):
        calls.append(action)
        assert action == "skills"
        if loss in {"revoked", "denied", "missing"}:
            status, code = {
                "revoked": (401, "auth.invalid_token"),
                "denied": (403, "permission.denied"),
                "missing": (404, "project.not_found"),
            }[loss]
            raise HTTPError(
                "http://localhost",
                status,
                "",
                Message(),
                io.BytesIO(json.dumps({"code": code}).encode()),
            )
        other = {**manifest, "slug": "new"}
        return [other, manifest] if loss == "listed" else [other]

    if loss == "disabled":
        monkeypatch.setattr(hook_client, "HOOKS", ["context"])
    monkeypatch.setattr(hook_client, "request", request)
    monkeypatch.setenv("LC_ALL", "C")
    monkeypatch.setattr(sys, "argv", ["hook", "context"])
    monkeypatch.setattr(
        sys, "stdin", io.StringIO(json.dumps({"session_id": "session", "cwd": str(repo)}))
    )
    hook_client.main()
    assert calls == ([] if loss == "disabled" else ["skills"])
    assert not (target.parent / "new").exists()
    output = capsys.readouterr().out
    if loss in {"listed", "disabled"}:
        assert not output
        assert (target / "SKILL.md").read_text() == "local edit"
    else:
        assert json.loads(output) == {"systemMessage": LOST}
        assert not target.exists()
        assert (
            next((hook_client.DATA / "edited/one").glob("*/SKILL.md")).read_text() == "local edit"
        )


@pytest.mark.parametrize("selected", ["context", "skills"])
def test_session_start_selections_are_independent(
    local_skill, tmp_path, monkeypatch, capsys, selected
):
    target, _, _, calls = local_skill
    monkeypatch.setattr(hook_client, "HOOKS", [selected])
    hook_client.context(tmp_path)
    output = json.loads(capsys.readouterr().out)
    actions = [action for action, _ in calls]
    if selected == "context":
        assert actions == ["context"]
        assert output["hookSpecificOutput"]["additionalContext"] == "Reference"
        assert not target.exists()
    else:
        assert actions[0] == "skills"
        assert actions[-1] == "skills/usage"
        assert "context" not in actions
        assert set(output) == {"systemMessage"}
        assert (target / "SKILL.md").is_file()


def test_full_size_skill_has_only_approved_files(local_skill, tmp_path):
    target, manifest, files, _ = local_skill
    files.clear()
    files.update(dict.fromkeys(("SKILL.md", "a", "b", "c"), "x" * (100 * 1024)))
    manifest.update(
        content_hash=manifest_pin("One", files),
        files=[{"path": p, "sha256": digest(t), "size": len(t)} for p, t in files.items()],
    )
    hook_client.sync_skills(tmp_path)
    assert {p.name for p in target.iterdir()} == set(files)
    assert sum(p.stat().st_size for p in target.iterdir()) == 400 * 1024
    assert json.loads((hook_client.DATA / "skills/one").read_text()) == hook_client.approved_state(
        manifest
    )


def test_download_openapi_declares_zip():
    response = app.openapi()["paths"]["/api/v1/skill-versions/{version_id}/download"]["get"][
        "responses"
    ]["200"]
    assert response["content"] == {
        "application/zip": {"schema": {"type": "string", "format": "binary"}}
    }


@pytest.mark.parametrize("endpoint", ["files", "usage", "context"])
def test_token_lost_after_listing_revokes_immediately(
    local_skill, tmp_path, monkeypatch, capsys, endpoint
):
    target, manifest, _, _ = local_skill
    hook_client.sync_skills(tmp_path)
    manifest.update(version=2, version_id=str(uuid4()))
    original = hook_client.request

    def request(action, payload=None):
        if (endpoint == "files" and "/files?" in action) or action in {
            f"skills/{endpoint}",
            endpoint,
        }:
            raise HTTPError(
                "http://localhost", 401, "", Message(), io.BytesIO(b'{"code":"auth.invalid_token"}')
            )
        return original(action, payload)

    monkeypatch.setattr(hook_client, "request", request)
    hook_client.context(tmp_path)
    output = json.loads(capsys.readouterr().out)
    assert "Una skill non è più disponibile per te." in output["systemMessage"]
    assert "One" not in output["systemMessage"]
    assert not target.exists()


def test_interrupted_adoption_preserves_unmanaged_tree(local_skill, tmp_path, monkeypatch):
    target, _, _, _ = local_skill
    target.mkdir(parents=True)
    (target / "SKILL.md").write_text("local instructions")

    def interrupt(*args):
        raise OSError("interrupted before exchange")

    monkeypatch.setattr(hook_client, "publish_tree", interrupt)
    assert hook_client.sync_skills(tmp_path) == []
    monkeypatch.setattr(hook_client, "request", lambda action: [])
    assert hook_client.sync_skills(tmp_path) == []
    assert (target / "SKILL.md").read_text() == "local instructions"


def test_repair_replaces_local_link_without_reading_its_target(local_skill, tmp_path):
    target, _, _, _ = local_skill
    hook_client.sync_skills(tmp_path)
    outside = tmp_path / "outside"
    (target / "scripts").rename(outside)
    (outside / "check").write_text("outside bytes")
    (target / "scripts").symlink_to(outside)
    hook_client.sync_skills(tmp_path)
    assert not (target / "scripts").is_symlink()
    assert (target / "scripts/check").read_text() == "#!test"
    assert (outside / "check").read_text() == "outside bytes"
    assert not (tmp_path / "private/edited").exists()


async def test_legacy_approval_project_backfill(api, world, db):
    source = await api.create_project(world.owner, world.acme, "Studio")
    skill = await create(world.owner, source["id"])
    old = await publish(world.owner, world.admin, skill)
    await save(world.owner, skill, body=BODY + "Second version.")
    second = await publish(world.owner, world.admin, skill)
    assert (await world.owner.client.post(f"/skills/{skill['id']}/suspend")).status_code == 200
    for version in (old, second):
        assert (
            await world.owner.client.get(f"/skill-versions/{version['id']}/download")
        ).status_code == 404
    merged = await world.owner.client.post(
        f"/projects/{source['id']}/merge-into",
        json={"target_project_id": world.general, "confirm_name": "Studio"},
    )
    assert merged.status_code == 200
    current = await publish(world.owner, world.admin, skill)
    await db.execute(update(SkillVersion).values(approved_project_id=None))
    migration = ScriptDirectory.from_config(Config("alembic.ini")).get_revision("8a065c31e094")
    await db.execute(text(migration.module.BACKFILL))
    await db.commit()
    assert (
        await world.owner.client.get(f"/skill-versions/{current['id']}/download")
    ).status_code == 200
    assert (
        await world.owner.client.get(f"/skill-versions/{old['id']}/download")
    ).status_code == 404


async def test_download_refuses_an_exact_version_without_a_recorded_approver(world, db):
    skill = await create(world.editor, world.general)
    first = await publish(world.editor, world.admin, skill)
    await save(world.editor, skill, body=BODY + "Version two.")
    second = await publish(world.editor, world.admin, skill)
    await db.execute(
        update(SkillVersion).where(SkillVersion.id == UUID(first["id"])).values(approved_by_id=None)
    )
    await db.commit()
    assert (
        await world.editor.client.get(f"/skill-versions/{first['id']}/download")
    ).status_code == 404
    assert (
        await world.editor.client.get(f"/skill-versions/{second['id']}/download")
    ).status_code == 200
