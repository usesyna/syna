"""Local Claude Code hook runner. Only explicit, bounded reports leave this process."""

import fcntl
import hashlib
import json
import os
import re
import secrets
import stat
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, contextmanager, suppress
from http.client import HTTPException
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request
from uuid import UUID

if __package__ or TYPE_CHECKING:
    from .install_client import INSTALLATION_ENV, message, open_directory, read_file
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


SKILL_STATE = ".syna.json"
SYNC_ERRORS = (HTTPException, OSError, ValueError, KeyError, TypeError)


def sync_error():
    print(
        message("Could not sync skills from Syna.", "Impossibile sincronizzare le skill da Syna."),
        file=sys.stderr,
    )


@contextmanager
def skill_directory(path, parent=None, *, create=False):
    """Open each component relative to its held parent, with O_NOFOLLOW."""
    with ExitStack() as stack:
        for part in Path(path).parts:
            if part == "..":
                raise ValueError("Invalid skill directory")
            parent = stack.enter_context(
                open_directory(part, parent=parent, create=create and part != "/")
            )
        if parent is None:
            raise ValueError("Missing skill directory")
        yield parent


def check_skill_path(path):
    if (
        not isinstance(path, str)
        or "\\" in path
        or "\x00" in path
        or any(part.lower() in {"", ".", "..", SKILL_STATE} for part in path.split("/"))
    ):
        raise ValueError("Invalid skill file path")


def check_manifest(files):
    if not isinstance(files, dict):
        raise ValueError("Invalid skill manifest")
    for path, digest in files.items():
        check_skill_path(path)
        if not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise ValueError("Invalid skill file hash")


def read_skill_bytes(directory, path):
    parts = path.split("/")
    with ExitStack() as stack:
        for folder in parts[:-1]:
            if stat.S_ISREG(os.lstat(folder, dir_fd=directory).st_mode):
                return None  # An earlier version may have a file at this prefix.
            directory = stack.enter_context(open_directory(folder, parent=directory))
        mode = os.lstat(parts[-1], dir_fd=directory).st_mode
        if stat.S_ISDIR(mode):
            return None
        if not stat.S_ISREG(mode):
            raise ValueError("Invalid skill file")
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as source:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError("Invalid skill file")
            return source.read()


def write_skill_file(directory, path, data, mode):
    with skill_directory(Path(path).parent, directory, create=True) as parent:
        temp = f".syna-{secrets.token_hex(12)}"
        fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=parent)
        try:
            with os.fdopen(fd, "wb") as target:
                target.write(data)
                os.fchmod(fd, mode)
            os.replace(temp, Path(path).name, src_dir_fd=parent, dst_dir_fd=parent)
        finally:
            with suppress(FileNotFoundError):
                os.unlink(temp, dir_fd=parent)


def skill_state(directory):
    raw = read_file(directory, SKILL_STATE)
    if raw is None:
        return {}
    state = json.loads(raw)
    if not isinstance(state, dict):
        raise ValueError("Invalid skill state")
    check_manifest(state["files"])
    if "pending" in state:
        check_manifest(state["pending"])
    return state


def backup_directory(slug):
    base = DATA / "edited" / slug
    now = time.time()
    with skill_directory(base, create=True) as parent:
        while True:
            stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(now))
            try:
                os.mkdir(stamp, mode=0o700, dir_fd=parent)
                return base / stamp
            except FileExistsError:
                now += 1


def prune_skill_files(directory, obsolete, disk):
    folders = set()
    for path in obsolete:
        if path in disk:
            with skill_directory(Path(path).parent, directory) as parent:
                os.unlink(Path(path).name, dir_fd=parent)
        folders.update(Path(path).parents)
    for folder in sorted(folders - {Path(".")}, key=lambda p: len(p.parts), reverse=True):
        with suppress(OSError), skill_directory(folder.parent, directory) as parent:
            os.rmdir(folder.name, dir_fd=parent)


def skill_disk_files(directory, paths):
    disk = {}
    for path in paths:
        with suppress(FileNotFoundError):
            data = read_skill_bytes(directory, path)
            if data is not None:
                disk[path] = data
    return disk


def skill_hashes(files):
    return {path: hashlib.sha256(data).hexdigest() for path, data in files.items()}


def approved_state(skill):
    if not re.fullmatch(r"[a-f0-9]{64}", skill["content_hash"]):
        raise ValueError("Invalid skill hash")
    files = {entry["path"]: entry["sha256"] for entry in skill["files"]}
    check_manifest(files)
    if "SKILL.md" not in files or len(files) != len(skill["files"]):
        raise ValueError("Invalid skill manifest")
    return {"version": skill["version"], "content_hash": skill["content_hash"], "files": files}


def fetch_skill_files(skill, approved):
    payload = request(f"skills/{UUID(str(skill['id']))}/files?content_hash={skill['content_hash']}")
    if not isinstance(payload, dict) or not isinstance(payload.get("files"), list):
        raise ValueError("Missing skill files")
    entries = payload["files"]
    files = {}
    for entry in entries:
        if not isinstance(entry["content"], str):
            raise ValueError("Invalid skill file content")
        files[entry["path"]] = entry["content"].encode("utf-8")
    if (
        len(files) != len(entries)
        or skill_hashes(files) != approved
        or any(entry["sha256"] != approved[entry["path"]] for entry in entries)
    ):
        raise ValueError("Skill files differ from the approved manifest")
    return files


def write_skill_state(directory, state):
    write_skill_file(directory, SKILL_STATE, json.dumps(state).encode(), 0o644)


def replace_skill_files(directory, slug, state, desired, files):
    previous, pending = state.get("files", {}), state.get("pending", {})
    tracked = previous.keys() | pending.keys()
    obsolete = tracked - files.keys()
    disk = skill_disk_files(directory, tracked | files.keys())
    edited = [
        path
        for path, digest in skill_hashes(disk).items()
        if digest not in (previous.get(path), pending.get(path))
    ]
    backup = None
    if edited:
        backup = backup_directory(slug)
        with skill_directory(backup) as dest:
            for path in edited:
                write_skill_file(dest, path, disk[path], 0o600)
    prune_skill_files(directory, obsolete, disk)
    if desired and state != desired:
        # Keep new paths managed if the hook is interrupted between file replacements.
        write_skill_state(
            directory, {**(state or desired), "files": previous, "pending": desired["files"]}
        )
    for path, data in files.items():
        if disk.get(path) != data or path not in tracked:
            write_skill_file(directory, path, data, 0o755 if data.startswith(b"#!") else 0o644)
    return backup


def sync_one_skill(target, slug, skill, notices):
    with ExitStack() as stack:
        directory = None
        with suppress(FileNotFoundError):
            directory = stack.enter_context(open_directory(slug, parent=target))
        state = skill_state(directory) if directory is not None else {}
        if skill is None:
            if not state:
                return False
            replace_skill_files(directory, slug, state, {}, {})
            os.unlink(SKILL_STATE, dir_fd=directory)
            return True

        name, version = skill["name"], skill["version"]
        desired = approved_state(skill)
        approved = desired["files"]
        if state == desired and skill_hashes(skill_disk_files(directory, approved)) == approved:
            return True
        files = fetch_skill_files(skill, approved)
        if directory is None:
            directory = stack.enter_context(open_directory(slug, parent=target, create=True))
        backup = replace_skill_files(directory, slug, state, desired, files)
        if backup is not None:
            notices.append(
                message(
                    f'Local edits to skill "{name}" saved in {backup}.',
                    f"Modifiche locali alla skill «{name}» salvate in {backup}.",
                )
            )
        if skill_hashes(skill_disk_files(directory, approved)) != approved:
            raise ValueError("Installed skill differs from the approved manifest")
        write_skill_state(directory, desired)
        if not state.get("files"):
            notices.append(
                message(
                    f'Skill "{name}" added (v{version})', f"Skill «{name}» aggiunta (v{version})"
                )
            )
        elif (
            state.get("version") != version or state.get("content_hash") != desired["content_hash"]
        ):
            notices.append(
                message(
                    f'Skill "{name}" updated to v{version}',
                    f"Skill «{name}» aggiornata alla v{version}",
                )
            )
        return True


def listed_skills():
    try:
        skills = request("skills")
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
        if len(slug) > 64 or not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", slug) or slug in result:
            raise ValueError("Invalid skill slug")
        result[slug] = skill
    return result


def sync_skills(cwd):
    notices = []
    root = (
        Path.home() if SCOPE == "global" else Path(git(cwd, "rev-parse", "--show-toplevel") or cwd)
    )
    try:
        with skill_directory(root.absolute()) as base:
            # Concurrent session starts must apply manifests in the order they fetch them.
            fcntl.flock(base, fcntl.LOCK_EX)
            skills = listed_skills()
            with skill_directory(".claude/skills", base, create=bool(skills)) as target:
                usage = []
                removed = False
                for slug in sorted(skills.keys() | set(os.listdir(target))):
                    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", slug) or len(slug) > 64:
                        continue
                    skill = skills.get(slug)
                    try:
                        if skill is None and not stat.S_ISDIR(
                            os.stat(slug, dir_fd=target, follow_symlinks=False).st_mode
                        ):
                            continue
                        if not sync_one_skill(target, slug, skill, notices):
                            continue
                        if skill is None:
                            removed = True
                            with suppress(OSError):
                                os.rmdir(slug, dir_fd=target)
                        else:
                            usage.append(
                                {"skill_id": skill["id"], "content_hash": skill["content_hash"]}
                            )
                    except SYNC_ERRORS:
                        sync_error()
                if removed:
                    notices.append(
                        message(
                            "A skill is no longer available to you.",
                            "Una skill non è più disponibile per te.",
                        )
                    )
                if usage:
                    with suppress(*SYNC_ERRORS):
                        request("skills/usage", {"skills": usage})
    except FileNotFoundError:
        pass
    except SYNC_ERRORS:
        sync_error()
    return notices


def context(cwd=None):
    notices = []
    if "context" in HOOKS:
        try:
            notices = sync_skills(cwd or os.getcwd())
        except (HTTPException, OSError, ValueError):
            sync_error()
    try:
        result = request("context")
    except (HTTPException, OSError, ValueError):
        if notices:
            print(json.dumps({"systemMessage": " ".join(notices)}))
        raise
    if result is None:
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
