"""Filesystem operations shared by the standalone installer and skill sync hook."""

import fcntl
import hashlib
import json
import os
import re
import secrets
import stat
import subprocess
import time
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path

SKILL_STATE = ".syna.json"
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
    with os.fdopen(descriptor, encoding="utf-8", newline="") as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise ValueError("Invalid configuration file")
        return source.read()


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


def valid_skill_slug(slug):
    return len(slug) <= 64 and re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", slug) is not None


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
    with skill_directory(Path(path).parent, directory) as parent:
        fd = os.open(Path(path).name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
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


def skill_state(directory, filename=SKILL_STATE):
    raw = read_file(directory, filename)
    if raw is None:
        return {}
    state = json.loads(raw)
    if not isinstance(state, dict):
        raise ValueError("Invalid skill state")
    check_manifest(state["files"])
    if "pending" in state:
        check_manifest(state["pending"])
    return state


def backup_directory(slug, data_root):
    base = data_root / "edited" / slug
    now = time.time()
    with skill_directory(base, create=True) as parent:
        while True:
            stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(now))
            try:
                os.mkdir(stamp, mode=0o700, dir_fd=parent)
                return base / stamp
            except FileExistsError:
                now += 1


def tree_entries(directory, prefix=""):
    """Walk held directories and identify links and special files without opening them."""
    for name in os.listdir(directory):
        path = prefix + name
        mode = os.stat(name, dir_fd=directory, follow_symlinks=False).st_mode
        if stat.S_ISDIR(mode):
            with open_directory(name, parent=directory) as child:
                yield from tree_entries(child, path + "/")
        yield path, mode


def tree_state(state, info):
    # After an interrupted exchange either the live or the detached directory
    # can be the new tree. Its inode is stable across the exchange.
    if "staged" not in state:
        return state
    if info is not None and info.st_ino == state["staged"]["inode"]:
        return {"files": state["staged"]["files"]}
    return {k: v for k, v in state.items() if k != "staged"}


def recover_tree(work, slot, slug, state, data_root):
    """Recover regular-file edits from the detached tree. Never follow a displaced link."""
    try:
        info = os.stat(slot, dir_fd=work, follow_symlinks=False)
    except FileNotFoundError:
        return None
    # A stage still in its original slot was never published. A killed writer
    # may have left temporary or incomplete files there, none of them local edits.
    unpublished = slot == slug and info.st_ino == state.get("staged", {}).get("inode")
    state = tree_state(state, info)
    if unpublished or not stat.S_ISDIR(info.st_mode):
        remove_tree(work, slot)
        return None
    with open_directory(slot, parent=work) as directory:
        backup = backup_tree_edits(directory, slug, state, data_root, remove=True)
    os.rmdir(slot, dir_fd=work)
    return backup


def backup_tree_edits(directory, slug, state, data_root, *, remove=False):
    backup = None
    for path, mode in tree_entries(directory):
        with skill_directory(Path(path).parent, directory) as parent:
            name = Path(path).name
            if stat.S_ISDIR(mode):
                if remove:
                    os.rmdir(name, dir_fd=parent)
                continue
            if stat.S_ISLNK(mode) and not remove:
                # The installer preserves a local link itself in its private backup.
                backup = backup or backup_directory(slug, data_root)
                with skill_directory(backup / Path(path).parent, create=True) as dest:
                    os.symlink(os.readlink(name, dir_fd=parent), name, dir_fd=dest)
            if stat.S_ISREG(mode) and path != SKILL_STATE:
                data = read_skill_bytes(parent, name)
                digest = hashlib.sha256(data).hexdigest()
                if digest not in (
                    state.get("files", {}).get(path),
                    state.get("pending", {}).get(path),
                ):
                    backup = backup or backup_directory(slug, data_root)
                    with skill_directory(backup) as dest:
                        write_skill_file(dest, path, data, 0o600)
            if remove:
                os.unlink(name, dir_fd=parent)
    return backup


def remove_tree(parent, name):
    if stat.S_ISDIR(os.stat(name, dir_fd=parent, follow_symlinks=False).st_mode):
        with open_directory(name, parent=parent) as directory:
            for entry in os.listdir(directory):
                remove_tree(directory, entry)
        os.rmdir(name, dir_fd=parent)
    else:
        os.unlink(name, dir_fd=parent)


def repository_git(root, *args):
    # The event's environment may point Git at a different checkout or index.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        return subprocess.run(
            ["git", "-C", root, *args], env=env, capture_output=True, timeout=5, check=True
        ).stdout
    except subprocess.SubprocessError as error:
        raise ValueError("Cannot verify repository skill destination") from error


def protect_repository_paths(root, paths, *, publish):
    tracked = repository_git(root, "ls-files", "-z", "--", ":(icase).claude").lower().split(b"\0")
    for path in paths:
        parent = root / path
        while parent != root:
            with suppress(FileNotFoundError):
                if stat.S_ISDIR(parent.lstat().st_mode):
                    break
            parent = parent.parent
        if os.fsdecode(repository_git(parent, "rev-parse", "--show-toplevel").rstrip(b"\n")) != str(
            root
        ):
            raise ValueError("Skill destination belongs to another checkout")
        name = os.fsencode(path).lower()
        if any(
            p and (p == name or p.startswith(name + b"/") or name.startswith(p + b"/"))
            for p in tracked
        ):
            raise ValueError("Skill destination is tracked")
    if not publish:
        return
    exclude = Path(
        os.fsdecode(
            repository_git(
                root, "rev-parse", "--path-format=absolute", "--git-path", "info/exclude"
            ).rstrip(b"\n")
        )
    )
    with skill_directory(exclude.parent, create=True) as parent:
        fd = os.open(
            exclude.name,
            os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK,
            0o600,
            dir_fd=parent,
        )
        with os.fdopen(fd, "a+b") as output:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError("Invalid Git exclude file")
            fcntl.flock(fd, fcntl.LOCK_EX)
            output.seek(0)
            rules = set(output.read().splitlines())
            missing = sorted({os.fsencode(f"/{path}/") for path in paths} - rules)
            if missing:
                output.write(b"\n" + b"\n".join(missing) + b"\n")
    for path in paths:
        repository_git(root, "check-ignore", "-q", "--", path + "/")


def check_skill_destination(root, directories, paths, *, publish, scope):
    for path, directory in directories:
        with skill_directory(root / path) as current:
            if not os.path.samestat(os.fstat(current), os.fstat(directory)):
                raise ValueError("Skill destination moved")
    if scope == "repository":
        protect_repository_paths(root, paths, publish=publish)
