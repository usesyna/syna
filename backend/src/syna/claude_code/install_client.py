"""Merge generated Claude Code settings when a person runs the installer."""

import fcntl
import json
import os
import subprocess
import tempfile
from pathlib import Path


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


def install(entries):
    if any(kind == "mcp" and not destination.startswith("~/") for kind, destination, _ in entries):
        root = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=False
        )
        if root.returncode:
            raise SystemExit("Run this command from inside the repository you want to connect.")
        os.chdir(root.stdout.rstrip("\n"))

    managed = Path.home() / ".claude" / "syna"
    managed.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (managed / ".install.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        writes = []
        for kind, destination, content in entries:
            if kind == "readme":
                continue
            path = Path(destination).expanduser()
            if kind in ("settings", "mcp"):
                try:
                    existing = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
                    content = (
                        json.dumps(merge(existing, json.loads(content), kind), indent=2) + "\n"
                    )
                except (ValueError, AttributeError, TypeError) as error:
                    raise SystemExit(
                        f"Fix the JSON in {path} and generate a new install link."
                    ) from error
            else:
                path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                path.parent.chmod(0o700)
            writes.append((kind, path, content))

        # Credentials and the helper must be in place before Claude Code reads either config.
        order = {"token": 0, "helper": 1, "mcp": 2, "settings": 3}
        for _, path, content in sorted(writes, key=lambda entry: order[entry[0]]):
            atomic_write(path, content)
    print("Syna is installed. Open Claude Code and check /mcp.")
