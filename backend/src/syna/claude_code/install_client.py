"""Approve the terminal exchange and install the generated Claude Code settings."""

import ast
import fcntl
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import Request, build_opener

if __package__:
    from .transport_client import NoRedirect, secure_url

_HELPER = re.compile(
    r'python3 (?:-I -S )?"\$HOME/\.claude/syna/([a-f0-9-]{36})/syna-claude\.py" headers'
)


def message(english, italian):
    locale = os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES") or os.environ.get("LANG", "")
    return italian if locale.lower().startswith("it") else english


def post(url, payload):
    if not secure_url(url):
        raise ValueError("Syna requires HTTPS outside loopback")
    request = Request(
        url, json.dumps(payload).encode(), headers={"Content-Type": "application/json"}
    )
    return build_opener(NoRedirect).open(request, timeout=10)


def exchange(url, approval_url):
    verifier = secrets.token_urlsafe(32)
    challenge = hashlib.sha256(verifier.encode()).hexdigest()
    grant = url.rsplit("/", 1)[-1]
    print(
        message(
            "Open this link in the browser that generated the command.",
            "Apri questo link nel browser che ha generato il comando.",
        ),
        f"{approval_url}#approve={grant}.{challenge}",
        message("Approval code", "Codice di approvazione") + ": " + challenge[:12].upper(),
        sep="\n",
        flush=True,
    )
    deadline = time.monotonic() + 900
    while time.monotonic() < deadline:
        with post(f"{url}/exchange", {"verifier": verifier}) as response:
            if response.status == 200:
                return json.load(response)["entries"]
            if response.status != 202:
                break
        time.sleep(2)
    raise ValueError("Install approval expired")


def merge(existing, fragment, kind):
    if kind == "mcp":
        existing.setdefault("mcpServers", {}).update(fragment["mcpServers"])
        return existing

    hooks = existing.setdefault("hooks", {})
    for event, groups in list(hooks.items()):
        keep = []
        for group in groups:
            commands = [
                hook
                for hook in group.get("hooks", [])
                if "/.claude/syna/" not in hook.get("command", "")
            ]
            if commands:
                keep.append({**group, "hooks": commands})
        if keep:
            hooks[event] = keep
        else:
            del hooks[event]
    for event, groups in fragment["hooks"].items():
        hooks.setdefault(event, []).extend(groups)
    return existing


def atomic_write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False
    ) as new:
        temporary = Path(new.name)
        try:
            new.write(content)
            new.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def retire(url, token):
    with post(url, {"token": token.strip()}) as response:
        if response.status != 204:
            raise ValueError("Credential revocation failed")


def retire_previous(managed, binding):
    directory = managed / binding
    token = directory / "token"
    if directory.is_symlink() or token.is_symlink():
        raise ValueError("Invalid credential path")
    if not token.exists():
        return
    # The destination comes from the installed helper, never from repository configuration.
    helper = directory / "syna-claude.py"
    if helper.is_symlink():
        raise ValueError("Invalid helper path")
    source = helper.read_text(encoding="utf-8")
    api_url = ast.literal_eval(source.rsplit("\nAPI_URL = ", 1)[1].splitlines()[0])
    base, suffix, tail = api_url.rpartition("/api/v1/mcp/claude-code/hooks")
    if not suffix or tail:
        raise ValueError("Invalid hook endpoint")
    retire(base + "/api/v1/mcp/claude-code/install/retire", token.read_text(encoding="utf-8"))
    token.unlink()


def install(entries, retire_url):
    managed = Path.home() / ".claude" / "syna"
    managed.mkdir(parents=True, exist_ok=True, mode=0o700)
    if managed.is_symlink():
        raise ValueError("Invalid credential directory")
    _, destination, token = next(entry for entry in entries if entry[0] == "token")
    token_path = Path(destination).expanduser()
    pending_file = token_path.with_name("pending-retirements")

    with (managed / ".install.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        writes = []
        changed = []
        retirements = []
        try:
            for kind, destination, content in entries:
                if kind == "readme":
                    continue
                path = Path(destination).expanduser()
                original = None
                if kind in ("settings", "mcp"):
                    original = path.read_text(encoding="utf-8") if path.exists() else None
                    existing = json.loads(original) if original is not None else {}
                    if kind == "mcp":
                        helper = existing.get("mcpServers", {}).get("syna", {}).get("headersHelper")
                        previous = _HELPER.fullmatch(helper) if isinstance(helper, str) else None
                        if previous and previous[1] != token_path.parent.name:
                            retirements.append(previous[1])
                            prior = managed / previous[1] / pending_file.name
                            if (
                                not prior.parent.is_symlink()
                                and prior.is_file()
                                and not prior.is_symlink()
                            ):
                                retirements.extend(
                                    binding
                                    for binding in prior.read_text().splitlines()
                                    if re.fullmatch(r"[a-f0-9-]{36}", binding)
                                )
                    content = (
                        json.dumps(merge(existing, json.loads(content), kind), indent=2) + "\n"
                    )
                writes.append((kind, path, content, original))

            token_path.parent.mkdir(mode=0o700)
            if retirements:
                atomic_write(pending_file, "\n".join(dict.fromkeys(retirements)) + "\n")
            # Credentials and the helper must be in place before Claude Code reads either config.
            order = {"token": 0, "helper": 1, "mcp": 2, "settings": 3}
            for kind, path, content, original in sorted(writes, key=lambda entry: order[entry[0]]):
                atomic_write(path, content)
                if kind in ("settings", "mcp"):
                    changed.append((path, original))
        except (OSError, ValueError, AttributeError, TypeError, KeyboardInterrupt):
            for path, original in reversed(changed):
                if original is None:
                    path.unlink(missing_ok=True)
                else:
                    atomic_write(path, original)
            retire(retire_url, token)
            token_path.unlink(missing_ok=True)
            raise

        if retirements:
            try:
                for binding in dict.fromkeys(retirements):
                    retire_previous(managed, binding)
                pending_file.unlink()
            except (OSError, ValueError, SyntaxError, IndexError, AttributeError):
                print(
                    message(
                        "Could not retire a previous Syna token. Revoke it in Tokens and agents "
                        "and remove its token file, or rerun setup with a fresh link.",
                        "Impossibile revocare un token Syna precedente. Revocalo in Token e agenti "
                        "ed elimina il suo file, oppure ripeti la configurazione "
                        "con un nuovo link.",
                    ),
                    file=sys.stderr,
                )
    print(
        message(
            "Syna is installed. Open Claude Code and check /mcp.",
            "Syna è installato. Apri Claude Code e controlla /mcp.",
        )
    )


def run_installer(url, approval_url, scope):
    if scope == "repository":
        root = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=False
        )
        if root.returncode:
            raise SystemExit(
                message(
                    "Run this command from inside the repository you want to connect.",
                    "Esegui questo comando nel repository che vuoi collegare.",
                )
            )
        os.chdir(root.stdout.rstrip("\n"))

    try:
        entries = exchange(url, approval_url)
    except (OSError, ValueError):
        raise SystemExit(
            message(
                "Could not complete approval. Generate a fresh link and try again.",
                "Impossibile completare l'approvazione. Genera un nuovo link e riprova.",
            )
        ) from None
    try:
        install(entries, url.rsplit("/", 1)[0] + "/retire")
    except (OSError, ValueError, AttributeError, TypeError):
        raise SystemExit(
            message(
                "Could not update Claude Code. Check its configuration files "
                "and Tokens and agents.",
                "Impossibile aggiornare Claude Code. Controlla i file di configurazione "
                "e Token e agenti.",
            )
        ) from None
