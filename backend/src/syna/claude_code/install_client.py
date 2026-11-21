"""Approve the terminal exchange and install the generated Claude Code settings."""

import fcntl
import hashlib
import json
import os
import secrets
import stat
import subprocess
import sys
import time
from contextlib import contextmanager, suppress
from functools import partial
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request
from uuid import UUID, uuid4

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


INSTALLATION_ENV = "SYNA_INSTALLATION"
CONFIG_PATHS = {
    "repository": {"settings": ".claude/settings.local.json", "mcp": ".mcp.json"},
    "global": {"settings": ".claude/settings.json", "mcp": ".claude.json"},
}
_DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


@contextmanager
def open_directory(path, *, parent=None, create=False):
    if create:
        with suppress(FileExistsError):
            os.mkdir(path, mode=0o700, dir_fd=parent)
    descriptor = os.open(path, _DIRECTORY, dir_fd=parent)
    try:
        yield descriptor
    finally:
        os.close(descriptor)


def read_file(directory, name):
    try:
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    except FileNotFoundError:
        return None
    with os.fdopen(descriptor, encoding="utf-8") as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise ValueError("Invalid configuration file")
        return source.read()


def validate_file(directory, name):
    try:
        current = os.stat(name, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return
    if not stat.S_ISREG(current.st_mode):
        raise ValueError("Invalid configuration file")


def atomic_write(directory, name, content, *, check=None):
    if check is not None:
        check()
    validate_file(directory, name)
    temp = f".syna-{secrets.token_hex(12)}"
    descriptor = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            output.write(content)
        if check is not None:
            check()
        validate_file(directory, name)
        os.replace(temp, name, src_dir_fd=directory, dst_dir_fd=directory)
    finally:
        with suppress(FileNotFoundError):
            os.unlink(temp, dir_fd=directory)


def installation_id(settings, fingerprint):
    value = settings.get("env", {}).get(INSTALLATION_ENV, "")
    if isinstance(value, str):
        checkout, _, previous = value.partition(":")
        if checkout == fingerprint:
            try:
                return str(UUID(previous))
            except ValueError:
                pass
    return None


def save_configuration(entries, paths, scope, root, private, confirm_url, token):
    with (
        open_directory("." if scope == "repository" else root) as checkout,
        open_directory(".claude", parent=checkout, create=True) as claude,
    ):
        info = os.fstat(checkout)
        # A checkout keeps its directory identity when renamed. A fresh clone or
        # a copied configuration cannot inherit that identity from the old path.
        fingerprint = hashlib.sha256(
            f"{confirm_url} {scope} {info.st_dev} {info.st_ino}".encode()
        ).hexdigest()
        dirs = {"settings": claude, "mcp": checkout}
        names = {kind: Path(path).name for kind, path in paths.items()}
        originals = {kind: read_file(dirs[kind], name) for kind, name in names.items()}
        existing = {
            kind: json.loads(value) if value is not None else {}
            for kind, value in originals.items()
        }
        previous = installation_id(existing["settings"], fingerprint)
        checkout_id = previous or str(uuid4())
        for kind, config in existing.items():
            merge(config, json.loads(entries[kind][1]), kind)
        existing["settings"].setdefault("env", {})[INSTALLATION_ENV] = (
            f"{fingerprint}:{checkout_id}"
        )

        def check_path(kind):
            if not os.path.samestat(info, os.stat(root, follow_symlinks=False)):
                raise ValueError("Installation root moved")
            if kind == "settings" and not os.path.samestat(
                os.fstat(claude), os.stat(".claude", dir_fd=checkout, follow_symlinks=False)
            ):
                raise ValueError("Configuration directory moved")

        def rollback():
            for kind in reversed(changed):
                check = partial(check_path, kind)
                # A moved or inaccessible destination must not block the other restore.
                with suppress(OSError, ValueError):
                    original = originals[kind]
                    if original is None:
                        check()
                        os.unlink(names[kind], dir_fd=dirs[kind])
                    else:
                        atomic_write(dirs[kind], names[kind], original, check=check)

        atomic_write(private, "token", token)
        atomic_write(private, "syna-claude.py", entries["helper"][1])
        changed = []
        try:
            for kind in ("mcp", "settings"):
                atomic_write(
                    dirs[kind],
                    names[kind],
                    json.dumps(existing[kind], indent=2) + "\n",
                    check=partial(check_path, kind),
                )
                changed.append(kind)
            for kind, name in names.items():
                check_path(kind)
                validate_file(dirs[kind], name)
        except (OSError, ValueError, KeyboardInterrupt):
            rollback()
            raise

        # A lost response can follow a committed confirmation. Keep the saved
        # configuration in that case so the same installation can be retried.
        try:
            with post(
                confirm_url, {"token": token.strip(), "installation_id": checkout_id}
            ) as response:
                if response.status != 204:
                    raise ValueError("Install confirmation failed")
        except HTTPError as error:
            if error.code in (403, 404, 409):
                rollback()
            raise
        if previous is None and any(
            value and ("/.claude/syna/" in value or INSTALLATION_ENV in value)
            for value in originals.values()
        ):
            print(
                message(
                    "If this replaced an older installation, select its token in Tokens and "
                    "agents to revoke it.",
                    "Se hai sostituito un'installazione precedente, seleziona il suo token in "
                    "Token e agenti per revocarlo.",
                ),
                file=sys.stderr,
            )


def install(entries, confirm_url, scope):
    entries = {kind: (destination, content) for kind, destination, content in entries}
    paths = CONFIG_PATHS[scope]
    home = Path.home().resolve()
    root = Path.cwd() if scope == "repository" else home
    for kind, path in paths.items():
        expected = path if scope == "repository" else f"~/{path}"
        if entries[kind][0] != expected:
            raise ValueError("Invalid configuration path")

    token_path, token = entries["token"]
    binding = str(UUID(Path(token_path).parent.name))
    private_path = f"~/.claude/syna/{binding}"
    if (
        token_path != f"{private_path}/token"
        or entries["helper"][0] != f"{private_path}/syna-claude.py"
    ):
        raise ValueError("Invalid credential path")

    with (
        open_directory(home) as home_dir,
        open_directory(".claude", parent=home_dir, create=True) as claude,
        open_directory("syna", parent=claude, create=True) as managed,
    ):
        lock_fd = os.open(
            ".install.lock",
            os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
            0o600,
            dir_fd=managed,
        )
        with os.fdopen(lock_fd, "a") as lock:
            if not stat.S_ISREG(os.fstat(lock.fileno()).st_mode):
                raise ValueError("Invalid lock file")
            fcntl.flock(lock, fcntl.LOCK_EX)
            with open_directory(binding, parent=managed, create=True) as private:
                save_configuration(entries, paths, scope, root, private, confirm_url, token)
    print(
        message(
            "Syna is installed. Open Claude Code to check your setup.",
            "Syna è installato. Apri Claude Code per verificare la configurazione.",
        )
    )


def enter_repository(scope):
    if scope != "repository":
        return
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


def finish_install(entries, confirm_url, scope):
    try:
        install(entries, confirm_url, scope)
    except (OSError, ValueError, AttributeError, TypeError, KeyError) as error:
        if isinstance(error, HTTPError) and error.code == 409:
            raise SystemExit(
                message(
                    "This installation was already confirmed in another checkout. "
                    "Download a fresh bundle or generate a new install link.",
                    "Questa installazione è già stata confermata in un'altra copia del repository. "
                    "Scarica un nuovo pacchetto o genera un nuovo link di installazione.",
                )
            ) from None
        raise SystemExit(
            message(
                "Could not update Claude Code. Check its configuration files and use a fresh "
                "install link or download a fresh bundle.",
                "Impossibile aggiornare Claude Code. Controlla i file di configurazione e usa "
                "un nuovo link o scarica un nuovo pacchetto.",
            )
        ) from None


def run_installer(url, approval_url, scope):
    enter_repository(scope)
    try:
        entries = exchange(url, approval_url)
    except (OSError, ValueError):
        raise SystemExit(
            message(
                "Could not complete approval. Generate a fresh link and try again.",
                "Impossibile completare l'approvazione. Genera un nuovo link e riprova.",
            )
        ) from None
    finish_install(entries, url.rsplit("/", 1)[0] + "/confirm", scope)
