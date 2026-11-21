"""Local Claude Code hook runner. Only explicit, bounded reports leave this process."""

import json
import os
import re
import subprocess
import sys
import tempfile
from contextlib import suppress
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request

if __package__:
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


def context():
    result = request("context")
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
                "systemMessage": f"{heading}: {', '.join(counts)}.",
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
            context()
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
