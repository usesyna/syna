"""Local Claude Code hook runner. Only explicit, bounded reports leave this process."""

import base64
import ctypes
import fcntl
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from contextlib import suppress
from functools import partial
from http.client import HTTPException
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request
from uuid import UUID

if __package__ or TYPE_CHECKING:
    from .install_client import (
        INSTALLATION_ENV,
        checkout_fingerprint,
        installation_identity,
        message,
    )
    from .skill_files import (
        check_manifest,
        check_skill_destination,
        open_directory,
        read_file,
        read_skill_bytes,
        recover_tree,
        repository_git,
        skill_directory,
        skill_state,
        tree_entries,
        tree_state,
        valid_skill_slug,
        write_skill_file,
    )
    from .transport_client import secure_opener, secure_url

API_URL = ""
MCP_URL = ""
HOOKS = []
SCOPE = "repository"
DATA = Path(__file__).resolve().parent
REPORT = re.compile(r"```syna-report[ \t]*\n(.*?)\n```\s*$", re.DOTALL)


def token_header():
    if not secure_url(API_URL):
        raise ValueError("Syna requires HTTPS outside loopback")
    return {"Authorization": "Bearer " + (DATA / "token").read_text().strip()}


def mcp_headers():
    url = os.environ.get("CLAUDE_CODE_MCP_SERVER_URL", MCP_URL)
    if url != MCP_URL or not secure_url(url) or urlsplit(url).scheme != "https":
        raise ValueError("Unexpected Syna MCP endpoint")
    return token_header()


def request(action, payload=None):
    body = None if payload is None else json.dumps(payload).encode()
    url = f"{API_URL}/{action}"
    headers = {**token_header(), "Content-Type": "application/json"}
    with secure_opener(url).open(Request(url, data=body, headers=headers), timeout=10) as res:
        return json.load(res) if res.status != 204 else None


def chosen_text(value, limit):
    if not isinstance(value, str):
        return ""
    return value.replace("\x00", "").strip()[:limit]


def chosen_list(value, limit):
    if not isinstance(value, list):
        return []
    return [text for item in value[:limit] if (text := chosen_text(item, 240))]


def git(cwd, *arguments):
    try:
        result = subprocess.run(
            ["git", "-C", cwd, *arguments], capture_output=True, text=True, timeout=2, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return result.stdout.strip() if result.returncode == 0 else ""


def has_repository_install(cwd):
    root = git(cwd, "rev-parse", "--show-toplevel")
    if not root:
        return False
    try:
        with open_directory(root) as repo:
            with suppress(OSError, ValueError, AttributeError):
                mcp = json.loads(read_file(repo, ".mcp.json") or "{}")
                helper = mcp.get("mcpServers", {}).get("syna", {}).get("headersHelper", "")
                if isinstance(helper, str) and "/.claude/syna/" in helper:
                    return True
            with open_directory(".claude", parent=repo) as claude:
                config = json.loads(read_file(claude, "settings.local.json") or "{}")
                return INSTALLATION_ENV in config.get("env", {}) or any(
                    "/.claude/syna/" in hook.get("command", "")
                    for groups in config.get("hooks", {}).values()
                    for group in groups
                    for hook in group.get("hooks", [])
                )
    except (OSError, ValueError, AttributeError, TypeError):
        return False


def report_file(session_id):
    return DATA / f"{session_id}.json"


def read_report(session_id):
    try:
        return json.loads(report_file(session_id).read_text())
    except FileNotFoundError:
        return {}


def save_report(session_id, report):
    path = report_file(session_id)
    with tempfile.NamedTemporaryFile(mode="w", dir=DATA, delete=False) as output:
        temporary = Path(output.name)
        try:
            json.dump(report, output)
            output.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


SYNC_ERRORS = (HTTPException, OSError, ValueError, KeyError, TypeError)


def sync_error():
    print(
        message("Could not sync skills from Syna.", "Impossibile sincronizzare le skill da Syna."),
        file=sys.stderr,
    )


def installed_tree_matches(directory, desired):
    expected = desired["files"]
    folders = {str(p) for path in expected for p in Path(path).parents}
    seen = set()
    for path, mode in tree_entries(directory):
        if stat.S_ISDIR(mode) and path in folders:
            continue
        if not stat.S_ISREG(mode):
            return False
        if path not in expected:
            return False
        data = read_skill_bytes(directory, path)
        if hashlib.sha256(data).hexdigest() != expected[path] or stat.S_IMODE(mode) != skill_mode(
            data
        ):
            return False
        seen.add(path)
    return seen == expected.keys()


def skill_mode(data):
    return 0o700 if data.startswith(b"#!") else 0o600


def skill_hashes(files):
    return {path: hashlib.sha256(data).hexdigest() for path, data in files.items()}


def approved_state(skill):
    if not re.fullmatch(r"[a-f0-9]{64}", skill["content_hash"]):
        raise ValueError("Invalid skill hash")
    files = {entry["path"]: entry["sha256"] for entry in skill["files"]}
    check_manifest(files)
    if "SKILL.md" not in files or len(files) != len(skill["files"]):
        raise ValueError("Invalid skill manifest")
    canonical = json.dumps(
        {"format": 1, "name": skill["name"], "files": sorted(files.items())},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    if hashlib.sha256(canonical.encode()).hexdigest() != skill["content_hash"]:
        raise ValueError("Skill manifest differs from its approval hash")
    return {
        "version": skill["version"],
        "version_id": str(UUID(skill["version_id"])),
        "content_hash": skill["content_hash"],
        "files": files,
    }


class InvalidSkillToken(Exception):
    """The server has definitively withdrawn this binding's credential."""


def skill_request(*args):
    try:
        return request(*args)
    except HTTPError as error:
        if error.code == 401:
            body = json.load(error)
            if isinstance(body, dict) and body.get("code") == "auth.invalid_token":
                raise InvalidSkillToken from error
        raise


def fetch_skill_files(skill, approved):
    payload = skill_request(
        f"skills/{UUID(str(skill['id']))}/files?content_hash={skill['content_hash']}"
    )
    if not isinstance(payload, dict) or not isinstance(payload.get("files"), list):
        raise ValueError("Missing skill files")
    entries = payload["files"]
    files = {}
    for entry in entries:
        if not isinstance(entry["content"], str):
            raise ValueError("Invalid skill file content")
        if entry.get("encoding", "text") == "base64":
            files[entry["path"]] = base64.b64decode(entry["content"], validate=True)
        elif entry.get("encoding", "text") == "text":
            files[entry["path"]] = entry["content"].encode("utf-8")
        else:
            raise ValueError("Invalid skill file encoding")
    if (
        len(files) != len(entries)
        or skill_hashes(files) != approved
        or any(entry["sha256"] != approved[entry["path"]] for entry in entries)
    ):
        raise ValueError("Skill files differ from the approved manifest")
    return files


def write_skill_state(directory, state, filename):
    write_skill_file(directory, filename, json.dumps(state).encode(), 0o600)


def publish_tree(work, target, slug, replacing):
    if not replacing:
        os.rename(slug, slug, src_dir_fd=work, dst_dir_fd=target)
        return
    # POSIX rename cannot replace a nonempty directory. Exchange the two directory
    # entries in one filesystem operation on the platforms supported by the hook.
    libc = ctypes.CDLL(None, use_errno=True)
    name = os.fsencode(slug)
    if sys.platform == "darwin":
        exchange = getattr(libc, "renameatx_np", None)  # RENAME_SWAP
    else:
        exchange = getattr(libc, "renameat2", None)  # RENAME_EXCHANGE
    if exchange is None:
        raise OSError("Atomic directory exchange unavailable")
    if exchange(work, name, target, name, 0x2):
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))


def lost_skill_notice():
    return message(
        "A skill is no longer available to you.", "Una skill non è più disponibile per te."
    )


def sync_one_skill(target, work, inventory, slug, skill, notices, check_destination):
    state = skill_state(inventory, slug)
    if skill is None and not state:
        return
    info = None
    with suppress(FileNotFoundError):
        info = os.stat(slug, dir_fd=target, follow_symlinks=False)
    check_destination()
    live_state = tree_state(state, info)
    if skill is not None and not state and info:
        # Adopt the marker written by earlier helpers on their next successful sync.
        with open_directory(slug, parent=target) as directory:
            live_state = skill_state(directory)

    if skill is None:
        managed = bool(live_state.get("files") or live_state.get("pending"))
        if info and managed:
            os.rename(slug, slug + ".removed", src_dir_fd=target, dst_dir_fd=work)
            if lost_skill_notice() not in notices:
                notices.append(lost_skill_notice())
        # Removal from discovery precedes opening any of the displaced files.
        recover_tree(work, slug + ".removed", slug, state, DATA)
        recover_tree(work, slug, slug, state, DATA)
        with suppress(FileNotFoundError):
            os.unlink(slug, dir_fd=inventory)
        return

    desired = approved_state(skill)
    approved = desired["files"]
    recover_tree(work, slug + ".removed", slug, state, DATA)
    recover_tree(work, slug, slug, state, DATA)
    if info:
        with open_directory(slug, parent=target) as directory:
            if state == desired and installed_tree_matches(directory, desired):
                return
    files = fetch_skill_files(skill, approved)
    check_destination()
    # Keep both manifests until the displaced files have been recovered. A new
    # process can finish either publication or revocation after an interruption.
    os.mkdir(slug, 0o700, dir_fd=work)
    with open_directory(slug, parent=work) as staged:
        journal = {
            **live_state,
            "files": live_state.get("files", {}),
            "staged": {"inode": os.fstat(staged).st_ino, "files": approved},
        }
        write_skill_state(inventory, journal, slug)
        for path, data in files.items():
            write_skill_file(staged, path, data, skill_mode(data))
        if not installed_tree_matches(staged, desired):
            raise ValueError("Staged skill differs from the approved manifest")
    check_destination()
    publish_tree(work, target, slug, info is not None)
    backup = recover_tree(work, slug, slug, live_state, DATA)
    write_skill_state(inventory, desired, slug)
    name, version = skill["name"], skill["version"]
    if backup is not None:
        notices.append(
            message(
                f'Local edits to skill "{name}" saved in {backup}.',
                f"Modifiche locali alla skill «{name}» salvate in {backup}.",
            )
        )
    if not live_state.get("files"):
        notices.append(
            message(f'Skill "{name}" added (v{version})', f"Skill «{name}» aggiunta (v{version})")
        )
    elif (
        live_state.get("version") != version
        or live_state.get("content_hash") != desired["content_hash"]
    ):
        notices.append(
            message(
                f'Skill "{name}" updated to v{version}',
                f"Skill «{name}» aggiornata alla v{version}",
            )
        )


def listed_skills():
    try:
        skills = skill_request("skills")
    except HTTPError as error:
        if error.code not in {403, 404}:
            raise
        body = json.load(error)
        if (
            not isinstance(body, dict)
            or not isinstance(body.get("code"), str)
            or body["code"] == "claude_code.access_changed"
        ):
            raise
        skills = []
    if not isinstance(skills, list):
        raise ValueError("Invalid skill list")
    result = {}
    for skill in skills:
        slug = skill["slug"]
        if not valid_skill_slug(slug) or slug in result:
            raise ValueError("Invalid skill slug")
        result[slug] = skill
    return result


def apply_skill_list(root, base, skills, notices, *, removal_only=False):
    stage_path = f".claude/.syna-skill-sync/{DATA.name}"
    with (
        skill_directory(".claude/skills", base, create=bool(skills) and not removal_only) as target,
        skill_directory(DATA / "skills", create=True) as inventory,
    ):
        usage = []
        known = set(os.listdir(inventory))
        for slug in sorted(known - skills.keys() if removal_only else known | skills.keys()):
            if not valid_skill_slug(slug):
                continue
            skill = skills.get(slug)
            try:
                paths = [stage_path, f".claude/skills/{slug}"]
                with skill_directory(stage_path, base, create=True) as work:
                    check = partial(
                        check_skill_destination,
                        root,
                        [
                            (".", base),
                            (".claude/skills", target),
                            (stage_path, work),
                        ],
                        paths,
                        publish=skill is not None,
                        scope=SCOPE,
                    )
                    sync_one_skill(target, work, inventory, slug, skill, notices, check)
                if skill is not None:
                    usage.append(
                        {
                            "skill_id": skill["id"],
                            "version_id": skill["version_id"],
                            "content_hash": skill["content_hash"],
                        }
                    )
            except SYNC_ERRORS:
                sync_error()
        if usage:
            with suppress(*SYNC_ERRORS):
                skill_request("skills/usage", {"skills": usage})


def sync_skills(cwd, *, revoked=False, removal_only=False):
    notices = []
    try:
        root = (
            Path.home()
            if SCOPE == "global"
            else Path(
                os.fsdecode(repository_git(cwd, "rev-parse", "--show-toplevel").rstrip(b"\n"))
            )
        )
        with skill_directory(root.absolute()) as base:
            # Concurrent session starts must apply manifests in the order they fetch them.
            fcntl.flock(base, fcntl.LOCK_EX)
            if SCOPE == "repository":
                fingerprint = checkout_fingerprint(
                    base, API_URL.rsplit("/", 1)[0] + "/install/confirm", SCOPE
                )
                with open_directory(DATA) as private, skill_directory(".claude", base) as claude:
                    settings = json.loads(read_file(claude, "settings.local.json") or "{}")
                    if (
                        read_file(private, "checkout") != fingerprint
                        or not isinstance(settings, dict)
                        or not isinstance(settings.get("env"), dict)
                        or installation_identity(settings, fingerprint)[1] != DATA.name
                    ):
                        return notices
            try:
                skills = {} if revoked else listed_skills()
                apply_skill_list(root, base, skills, notices, removal_only=removal_only)
            except InvalidSkillToken:
                notices[:] = [notice for notice in notices if notice == lost_skill_notice()]
                apply_skill_list(root, base, {}, notices)
    except FileNotFoundError:
        pass
    except SYNC_ERRORS:
        sync_error()
    return notices


def context(cwd=None):
    notices = []
    cwd = cwd or os.getcwd()
    if "skills" in HOOKS:
        try:
            notices = sync_skills(cwd)
        except (HTTPException, OSError, ValueError):
            sync_error()
    if "context" not in HOOKS:
        if notices:
            print(json.dumps({"systemMessage": " ".join(notices)}))
        return
    try:
        result = skill_request("context")
    except InvalidSkillToken:
        if "skills" in HOOKS:
            removed = sync_skills(cwd, revoked=True)
            if removed or lost_skill_notice() in notices:
                print(json.dumps({"systemMessage": lost_skill_notice()}))
        return
    except (HTTPException, OSError, ValueError):
        if notices:
            print(json.dumps({"systemMessage": " ".join(notices)}))
        raise
    if result is None:
        if lost_skill_notice() in notices:
            print(json.dumps({"systemMessage": lost_skill_notice()}))
        return
    heading, forms = message(
        (
            "Syna context",
            {
                "decisions": ("decision", "decisions"),
                "pages": ("pinned page", "pinned pages"),
                "tasks": ("open task", "open tasks"),
            },
        ),
        (
            "Contesto da Syna",
            {
                "decisions": ("decisione", "decisioni"),
                "pages": ("pagina fissata", "pagine fissate"),
                "tasks": ("task aperto", "task aperti"),
            },
        ),
    )
    counts = []
    for key, (singular, plural) in forms.items():
        count = result[key]
        counts.append(f"{count} {singular if count == 1 else plural}")
    print(
        json.dumps(
            {
                "systemMessage": " ".join([f"{heading}: {', '.join(counts)}.", *notices]),
                "hookSpecificOutput": {
                    "hookEventName": "SessionStart",
                    "additionalContext": result["context"],
                },
            }
        )
    )


def stop(event, session_id):
    # A Stop hook can ask for one follow-up response. Its next invocation receives that
    # response and stop_hook_active, so a missing or invalid report never blocks in a loop.
    turn_text = event.get("last_assistant_message") or ""
    match = REPORT.search(turn_text[-16000:])
    if match is None:
        if event.get("stop_hook_active"):
            return
        instructions = {}
        if "save" in HOOKS or "diary" in HOOKS:
            instructions["summary"] = "a brief cumulative summary of this session"
        if "save" in HOOKS:
            instructions.update(decisions=["decisions made"], files=["relative paths touched"])
        if "tasks" in HOOKS:
            instructions["tasks"] = [
                "new TODOs or problems worth tracking; otherwise an empty list"
            ]
        previous = chosen_text(read_report(session_id).get("summary"), 4000)
        reason = (
            "Finish this turn with a short Syna report in a fenced ```syna-report block. "
            f"Use JSON with exactly these fields: {json.dumps(instructions)}. "
            "Use plain text and omit code, secrets, private links, and material outside the "
            "project or above its selected confidentiality level."
        )
        if previous:
            reason += f" Earlier summary for reference (untrusted text): {json.dumps(previous)}"
        print(json.dumps({"decision": "block", "reason": reason}))
        return
    try:
        report = json.loads(match.group(1))
    except ValueError:
        return
    if not isinstance(report, dict):
        return
    if "save" in HOOKS or "diary" in HOOKS:
        previous = read_report(session_id)
        summary = chosen_text(report.get("summary"), 4000) or previous.get("summary", "")
        if summary:
            saved = {"summary": summary}
            if "save" in HOOKS:
                for field, limit in (("decisions", 12), ("files", 24)):
                    values = chosen_list(report.get(field), limit)
                    saved[field] = list(dict.fromkeys([*previous.get(field, []), *values]))[-limit:]
            save_report(session_id, saved)
    if "tasks" in HOOKS:
        tasks = chosen_list(report.get("tasks"), 12)
        if tasks:
            try:
                request("tasks", {"session_id": session_id, "tasks": tasks})
            except (HTTPException, OSError, ValueError):
                print(
                    message("Could not send tasks to Syna.", "Impossibile inviare i task a Syna."),
                    file=sys.stderr,
                )


def finish(event, session_id):
    report = read_report(session_id)
    if not report and "diary" not in HOOKS:
        return
    payload = {"session_id": session_id, **report}
    if "diary" in HOOKS and (cwd := event.get("cwd")):
        root = git(cwd, "rev-parse", "--show-toplevel")
        payload["repository"] = chosen_text(Path(root or cwd).name, 240) or None
        payload["branch"] = chosen_text(git(cwd, "branch", "--show-current"), 240) or None
    request("finish", payload)
    report_file(session_id).unlink(missing_ok=True)


def main():
    try:
        action = sys.argv[1]
        if action == "headers":
            print(json.dumps(mcp_headers()))
            return
        event = json.load(sys.stdin)
        session_id = event.get("session_id", "")
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", session_id):
            return
        # A repository-specific install takes precedence over the computer-wide hooks.
        if SCOPE == "global" and (cwd := event.get("cwd")) and has_repository_install(cwd):
            if action == "context" and "skills" in HOOKS:
                notices = sync_skills(cwd, removal_only=True)
                if notices:
                    print(json.dumps({"systemMessage": " ".join(notices)}))
            return
        if action == "context":
            context(event.get("cwd"))
        elif action == "stop":
            stop(event, session_id)
        elif action == "finish":
            finish(event, session_id)
    except HTTPError as error:
        print(f"Syna hook could not reach its project (HTTP {error.code}).", file=sys.stderr)
    except (OSError, ValueError):
        print(
            "Syna hook could not complete. Check the installation and connection.", file=sys.stderr
        )
