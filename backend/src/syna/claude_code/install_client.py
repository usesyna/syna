"""Approve the terminal exchange and install the generated Claude Code settings."""

import fcntl
import hashlib
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import Request

if __package__:
    from .transport_client import secure_opener


def message(english, italian):
    locale = os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES") or os.environ.get("LANG", "")
    return italian if locale.lower().startswith("it") else english


def post(url, payload):
    request = Request(
        url, json.dumps(payload).encode(), headers={"Content-Type": "application/json"}
    )
    return secure_opener(url).open(request, timeout=10)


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
        servers = existing.setdefault("mcpServers", {})
        servers.pop("syna", None)
        servers.update(fragment["mcpServers"])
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


def retire_previous(managed, binding, url):
    directory = managed / binding
    token = directory / "token"
    if directory.is_symlink() or token.is_symlink():
        raise ValueError("Invalid credential path")
    retire(url, token.read_text(encoding="utf-8"))
    token.unlink()


def install(entries, retire_url):
    managed = Path.home() / ".claude" / "syna"
    managed.mkdir(parents=True, exist_ok=True, mode=0o700)
    if managed.is_symlink():
        raise ValueError("Invalid credential directory")
    _, destination, token = next(entry for entry in entries if entry[0] == "token")
    token_path = Path(destination).expanduser()
    # Each destination holds its current binding followed by pending retirements.
    state_file = managed / "installations.json"

    with (managed / ".install.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        writes = []
        changed = []
        created_directory = False
        try:
            if state_file.is_symlink():
                raise ValueError("Invalid installer state path")
            state = json.loads(state_file.read_text()) if state_file.exists() else {}
            legacy = False
            for kind, destination, content in entries:
                if kind == "readme":
                    continue
                path = Path(destination).expanduser()
                original = None
                if kind in ("settings", "mcp"):
                    if path.is_symlink():
                        raise ValueError("Invalid configuration path")
                    path = path.resolve()
                    original = path.read_text(encoding="utf-8") if path.exists() else None
                    existing = json.loads(original) if original is not None else {}
                    if kind == "mcp":
                        key = str(path)
                        legacy |= "syna" in existing.get("mcpServers", {})
                    if kind == "settings" and original:
                        legacy |= "/.claude/syna/" in original
                    content = (
                        json.dumps(merge(existing, json.loads(content), kind), indent=2) + "\n"
                    )
                writes.append((kind, path, content, original))

            retirements = state.get(key, [])
            current = [token_path.parent.name, retire_url]
            state[key] = [current, *retirements]
            token_path.parent.mkdir(mode=0o700)
            created_directory = True
            # Credentials and the helper must be in place before Claude Code reads either config.
            order = {"token": 0, "helper": 1, "mcp": 2, "settings": 3}
            for kind, path, content, original in sorted(writes, key=lambda entry: order[entry[0]]):
                atomic_write(path, content)
                if kind in ("settings", "mcp"):
                    changed.append((path, original))
            atomic_write(state_file, json.dumps(state))
        except (OSError, ValueError, AttributeError, TypeError, KeyboardInterrupt):
            for path, original in reversed(changed):
                if original is None:
                    path.unlink(missing_ok=True)
                else:
                    atomic_write(path, original)
            retire(retire_url, token)
            if created_directory:
                token_path.unlink(missing_ok=True)
            raise

        pending = []
        for binding, url in retirements:
            try:
                retire_previous(managed, binding, url)
            except (OSError, ValueError):
                pending.append([binding, url])
        if retirements != pending:
            state[key] = [current, *pending]
            atomic_write(state_file, json.dumps(state))
        if pending or (legacy and not retirements):
            print(
                message(
                    "If you replaced a Syna installation, revoke any remaining previous token "
                    "in the Syna setup Files tab and delete its old token file.",
                    "Se hai sostituito un'installazione Syna, revoca il token precedente "
                    "dalla scheda File della configurazione Syna ed elimina il suo file.",
                ),
                file=sys.stderr,
            )
    print(
        message(
            "Syna is installed. Open Claude Code to check your setup.",
            "Syna è installato. Apri Claude Code per verificare la configurazione.",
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
