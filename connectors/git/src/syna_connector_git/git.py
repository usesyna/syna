"""The git program, driven with the smallest surface that reads a remote repository.

What runs and what does not:

- Only ``ls-remote``, ``init --bare``, a shallow single-branch ``fetch`` from an address given
  on the command line (no remote is configured, so nothing about it is stored), ``ls-tree``,
  ``cat-file --batch``, ``rev-parse`` and ``update-ref``. No working tree is ever checked out,
  so the files of the repository are never written to disk as files: hooks, symbolic links,
  attributes, filters, submodules and LFS have nothing to act on. Contents are read from the
  object database as they are stored.
- No configuration but ours: system and global files are ignored, ``HOME`` is an empty
  private folder (no ``.gitconfig``, no ``.netrc``), templates come from an empty folder and
  hooks point to ``/dev/null``. Only the configured transport is allowed, redirects are not
  followed, submodules are never fetched, background maintenance is off.
- Arguments are passed as a list, never through a shell, with ``--`` before the address.
- HTTPS credentials and the SSH deploy key are read from files in a private folder
  removed when the operation ends: never on the command line, in the environment, in the
  repository configuration or in a log. Error output is scrubbed before it is shown.
- Every command has a timeout; the process group is killed when it runs out. A fetch is
  watched while it downloads and stopped as soon as it exceeds the download limit.
"""

import asyncio
import contextlib
import fcntl
import json
import logging
import os
import re
import shlex
import shutil
import signal
import tempfile
import time
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import TYPE_CHECKING, Any

from syna_connector_sdk import (
    AuthenticationError,
    ConnectorError,
    InvalidConfigurationError,
    PermissionLostError,
    TransientError,
)

from .files import TreeEntry

if TYPE_CHECKING:
    from .ssh import SshTransport

CACHE_VARIABLE = "SYNA_CONNECTOR_CACHE_DIR"
#: The one proxy git may use. A proxy resolves server names itself, outside the pinned
#: addresses, so it must enforce the same destination policy.
PROXY_VARIABLE = "SYNA_CONNECTOR_GIT_PROXY"
HEAD_REF = "refs/syna/head"
SYNCED_REF = "refs/syna/synced"
BASELINE_FILE = "syna-baseline.json"

LS_REMOTE_TIMEOUT = 60.0
FETCH_TIMEOUT = 900.0
LOCAL_TIMEOUT = 120.0
POLL_INTERVAL = 0.2
MAX_LISTING_BYTES = 64 * 1024 * 1024
MAX_ERROR_BYTES = 64 * 1024

#: Environment variables of the operator that git may see: certificates. Proxy variables are
#: left out: a proxy would reach whatever its own lookup returns, past the pinned addresses.
PASSED_THROUGH = (
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "GIT_SSL_CAINFO",
)

ASKPASS = """#!/bin/sh
case "$1" in
  [Uu]sername*) exec cat "$SYNA_GIT_SECRETS/username" ;;
  *) exec cat "$SYNA_GIT_SECRETS/password" ;;
esac
"""

#: Replaced in tests to record the commands and their environment.
_spawn = asyncio.create_subprocess_exec


@dataclass(frozen=True)
class Credentials:
    username: str
    password: str


@dataclass(frozen=True)
class RemoteRefs:
    heads: dict[str, str]
    default: str | None


class CacheProblem(Exception):
    """The cached repository cannot be used: the caller wipes it and fetches again."""


class DownloadTooLarge(ConnectorError):
    def __init__(self, limit_mb: int) -> None:
        super().__init__(
            f"The repository needs more than the download limit of {limit_mb} MB, so the "
            "download was stopped.",
            fix=(
                "Raise 'Download limit' in the connection settings, or connect a smaller "
                "repository."
            ),
        )


class _Failed(Exception):
    def __init__(self, errors: str) -> None:
        super().__init__(errors)
        self.errors = errors


class Git:
    """Runs git for one remote. Use it as a context manager: it owns a private scratch folder."""

    def __init__(
        self,
        location: str,
        *,
        credentials: Credentials | None = None,
        ssh: "SshTransport | None" = None,
        pins: Sequence[str] = (),
        protocols: Sequence[str] = ("https",),
        logger: logging.Logger | logging.LoggerAdapter | None = None,
    ) -> None:
        self.location = location
        self._credentials = credentials
        self._pins = tuple(pins)
        self._ssh = ssh
        self._protocols = ("ssh",) if ssh else tuple(protocols)
        self._logger = logger or logging.getLogger(__name__)
        self._scratch: Path | None = None

    @property
    def host_fingerprint(self) -> str | None:
        return self._ssh.fingerprint if self._ssh else None

    @property
    def host_key_record(self) -> str | None:
        return self._ssh.record if self._ssh else None

    def __enter__(self) -> "Git":
        scratch = Path(tempfile.mkdtemp(prefix="syna-git-"))  # mode 0700
        self._scratch = scratch
        (scratch / "home").mkdir(mode=0o700)
        (scratch / "template").mkdir(mode=0o700)
        if self._credentials is not None:
            secrets = scratch / "secrets"
            secrets.mkdir(mode=0o700)
            _write_private(secrets / "username", self._credentials.username)
            _write_private(secrets / "password", self._credentials.password)
            askpass = scratch / "askpass"
            _write_private(askpass, ASKPASS)
            askpass.chmod(0o700)
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        if self._scratch is not None:
            shutil.rmtree(self._scratch, ignore_errors=True)
            self._scratch = None

    # --- Remote operations --------------------------------------------------

    async def ls_remote(self, time_limit: float | None = None) -> RemoteRefs:
        """The branches of the remote and its default branch, without downloading anything."""
        try:
            output = await self._run_remote(
                ["ls-remote", "--symref", "--", self.location, "HEAD", "refs/heads/*"],
                time_limit=LS_REMOTE_TIMEOUT if time_limit is None else time_limit,
            )
        except _Failed as failed:
            raise self._remote_error(failed.errors) or self._unexplained(failed.errors) from None
        heads: dict[str, str] = {}
        default = None
        for line in output.decode("utf-8", errors="replace").splitlines():
            value, _, ref = line.partition("\t")
            if value.startswith("ref: ") and ref == "HEAD":
                default = value.removeprefix("ref: ").removeprefix("refs/heads/")
            elif ref.startswith("refs/heads/") and re.fullmatch(r"[0-9a-f]{40,64}", value):
                heads[ref.removeprefix("refs/heads/")] = value
        return RemoteRefs(heads, default)

    async def fetch(
        self, repo: Path, branch: str, *, max_bytes: int, limit_mb: int, time_limit: float
    ) -> str:
        """Download the last commit of ``branch`` into ``repo`` and return its id."""
        before = pack_size(repo)

        def too_large() -> bool:
            return pack_size(repo) - before > max_bytes

        try:
            await self._run_remote(
                [
                    "fetch",
                    "--depth=1",
                    "--no-tags",
                    "--no-recurse-submodules",
                    "--no-write-fetch-head",
                    "--quiet",
                    "--",
                    self.location,
                    f"+refs/heads/{branch}:{HEAD_REF}",
                ],
                repo=repo,
                time_limit=time_limit,
                watch=too_large,
            )
        except _Failed as failed:
            explained = self._remote_error(failed.errors, branch=branch)
            if explained is not None:
                raise explained from None
            raise CacheProblem(self._scrub(failed.errors)) from None
        except _WatchTriggered:
            raise DownloadTooLarge(limit_mb) from None
        if too_large():
            raise DownloadTooLarge(limit_mb)
        return await self.rev_parse(repo, HEAD_REF)

    # --- Local operations on the cached repository ---------------------------

    async def is_repository(self, repo: Path) -> bool:
        if not (repo / "HEAD").is_file() or not (repo / "objects").is_dir():
            return False
        try:
            output = await self._run(
                ["rev-parse", "--is-bare-repository"], repo=repo, time_limit=LOCAL_TIMEOUT
            )
        except _Failed:
            return False
        except TimeoutError:
            raise _timed_out(LOCAL_TIMEOUT) from None
        return output.strip() == b"true"

    async def init(self, repo: Path) -> None:
        template = self._scratch_path("template")
        await self._local(["init", "--bare", "--quiet", f"--template={template}", "--", str(repo)])

    async def rev_parse(self, repo: Path, ref: str) -> str:
        output = await self._local(["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], repo)
        return output.decode().strip()

    async def update_ref(self, repo: Path, ref: str, commit: str) -> None:
        await self._local(["update-ref", ref, commit], repo)

    async def ls_tree(self, repo: Path, commit: str) -> list[TreeEntry]:
        """Every file of a commit, with its mode, kind, blob id and size."""
        output = await self._local(
            ["ls-tree", "-r", "-l", "-z", "--full-tree", commit], repo, max_output=MAX_LISTING_BYTES
        )
        entries = []
        for record in output.split(b"\0"):
            if not record:
                continue
            meta, _, raw_path = record.partition(b"\t")
            try:
                mode, kind, oid, size = meta.decode().split()
                path = raw_path.decode("utf-8")
            except (UnicodeDecodeError, ValueError):
                continue  # A path that is not UTF-8 cannot be matched or shown.
            entries.append(TreeEntry(path, mode, kind, oid, int(size) if size.isdigit() else None))
        return entries

    async def read_blobs(self, repo: Path, blobs: Sequence[tuple[str, int]]) -> dict[str, bytes]:
        """Contents of blobs given as (id, size), read as stored: no filter, no conversion."""
        if not blobs:
            return {}
        request = "".join(f"{oid}\n" for oid, _ in blobs).encode()
        budget = sum(size + 100 for _, size in blobs)
        output = await self._local(["cat-file", "--batch"], repo, input=request, max_output=budget)
        contents: dict[str, bytes] = {}
        position = 0
        while position < len(output):
            end = output.index(b"\n", position)
            header = output[position:end].decode().split()
            position = end + 1
            if len(header) != 3:
                continue  # "<oid> missing"
            oid, _, size = header
            contents[oid] = output[position : position + int(size)]
            position += int(size) + 1
        return contents

    async def _local(
        self,
        args: list[str],
        repo: Path | None = None,
        *,
        input: bytes | None = None,
        max_output: int = MAX_LISTING_BYTES,
    ) -> bytes:
        try:
            return await self._run(
                args, repo=repo, time_limit=LOCAL_TIMEOUT, input=input, max_output=max_output
            )
        except _Failed as failed:
            raise CacheProblem(self._scrub(failed.errors)) from None
        except TimeoutError:
            raise _timed_out(LOCAL_TIMEOUT) from None

    # --- Running git ---------------------------------------------------------

    async def _run_remote(
        self,
        args: list[str],
        *,
        time_limit: float,
        repo: Path | None = None,
        watch: Callable[[], bool] | None = None,
    ) -> bytes:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + time_limit

        def remaining() -> float:
            left = deadline - loop.time()
            if left <= 0:
                raise TimeoutError
            return left

        async def probe(argv: list[str]) -> bytes:
            return await self._execute(argv, time_limit=remaining())

        try:
            async with asyncio.timeout_at(deadline):
                while True:
                    try:
                        if self._ssh:
                            await self._ssh.verify(self._scratch_path(), probe, remaining())
                        return await self._run(args, time_limit=remaining(), repo=repo, watch=watch)
                    except _Failed as failed:
                        if self._ssh is None:
                            raise
                        if changed := self._ssh.changed_key(failed.errors):
                            raise changed from None
                        if not self._ssh.advance(failed.errors):
                            raise
        except TimeoutError:
            raise _timed_out(time_limit) from None

    async def _run(
        self,
        args: list[str],
        *,
        time_limit: float,
        repo: Path | None = None,
        input: bytes | None = None,
        watch: Callable[[], bool] | None = None,
        max_output: int = MAX_LISTING_BYTES,
    ) -> bytes:
        return await self._execute(
            ["git", *self._options(), *args],
            time_limit=time_limit,
            repo=repo,
            input=input,
            watch=watch,
            max_output=max_output,
        )

    async def _execute(
        self,
        argv: list[str],
        *,
        time_limit: float,
        repo: Path | None = None,
        input: bytes | None = None,
        watch: Callable[[], bool] | None = None,
        max_output: int = MAX_LISTING_BYTES,
    ) -> bytes:
        self._logger.debug("Running %s", " ".join(argv))
        try:
            process = await _spawn(
                *argv,
                stdin=asyncio.subprocess.PIPE if input is not None else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=self._environment(repo),
                cwd=self._scratch_path(),
                start_new_session=True,
            )
        except FileNotFoundError:
            raise ConnectorError(
                f"The {argv[0]} program is not installed on the Syna server.",
                fix=f"The operator must install {argv[0]} where Syna runs.",
            ) from None
        try:
            async with asyncio.timeout(time_limit):
                output, errors, overflow = await _communicate(process, input, watch, max_output)
                code = await process.wait()
        finally:
            _kill(process)
        if overflow:
            raise ConnectorError(
                "The repository has too many files to be listed.",
                fix="Connect a smaller repository.",
            )
        if code != 0:
            detail = errors.decode("utf-8", errors="replace")
            raise _Failed(self._scrub(detail) if self._ssh else detail)
        return output

    def _options(self) -> list[str]:
        options = [
            "protocol.allow=never",
            *(f"protocol.{name}.allow=always" for name in self._protocols),
            "http.followRedirects=false",
            "http.sslVerify=true",
            "http.lowSpeedLimit=1024",
            "http.lowSpeedTime=60",
            "credential.helper=",
            f"core.hooksPath={os.devnull}",
            "core.fsmonitor=false",
            "safe.bareRepository=explicit",
            "submodule.recurse=false",
            "fetch.recurseSubmodules=false",
            "gc.auto=0",
            "maintenance.auto=false",
            "fetch.unpackLimit=1",
            "transfer.unpackLimit=1",
            *(f"http.curloptResolve={pin}" for pin in self._pins),
        ]
        if not os.environ.get(PROXY_VARIABLE):
            options.append("http.proxy=")  # no proxy, whatever the environment says
        return [argument for option in options for argument in ("-c", option)]

    def _environment(self, repo: Path | None) -> dict[str, str]:
        scratch = self._scratch_path()
        home = str(scratch / "home")
        env = {name: os.environ[name] for name in PASSED_THROUGH if name in os.environ}
        env.update(
            PATH=os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            HOME=home,
            XDG_CONFIG_HOME=home,
            LC_ALL="C",
            LANG="C",
            GIT_TERMINAL_PROMPT="0",
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_SYSTEM=os.devnull,
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_ATTR_NOSYSTEM="1",
            GIT_ALLOW_PROTOCOL=":".join(self._protocols),
            GIT_PROTOCOL_FROM_USER="0",
            GIT_NO_REPLACE_OBJECTS="1",
            GIT_LFS_SKIP_SMUDGE="1",
            GIT_CEILING_DIRECTORIES=str(scratch.parent),
        )
        if self._ssh:
            env["GIT_SSH_COMMAND"] = shlex.join(self._ssh.command(scratch))
            env["GIT_SSH_VARIANT"] = "ssh"
        elif proxy := os.environ.get(PROXY_VARIABLE):
            env["HTTPS_PROXY"] = proxy
        if repo is not None:
            env["GIT_DIR"] = str(repo)
        if self._credentials is not None:
            env["GIT_ASKPASS"] = str(scratch / "askpass")
            env["SYNA_GIT_SECRETS"] = str(scratch / "secrets")
        return env

    def _scratch_path(self, name: str = "") -> Path:
        if self._scratch is None:
            raise RuntimeError("use Git as a context manager")
        return self._scratch / name if name else self._scratch

    # --- Explaining failures -------------------------------------------------

    def _scrub(self, text: str) -> str:
        """Error text without credentials, control characters or excessive length."""
        if self._credentials is not None:
            for secret in (self._credentials.password, self._credentials.username):
                if secret:
                    text = text.replace(secret, "***")
        if self._ssh:
            for line in self._ssh.private_key.get_secret_value().splitlines():
                if line:
                    text = text.replace(line, "***")
        text = re.sub(r"(https?://)[^/@\s]*@", r"\1***@", text)
        text = re.sub(r"(?i)(authorization:\s*)\S.*", r"\1***", text)
        return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", text)

    def _unexplained(self, errors: str) -> ConnectorError:
        lines = [line.strip() for line in self._scrub(errors).splitlines() if line.strip()]
        detail = (lines[-1] if lines else "no details")[:300]
        return ConnectorError(
            f"Git could not read the repository: {detail}",
            fix="Check the address of the repository and the credentials, then try again.",
        )

    def _remote_error(self, errors: str, branch: str | None = None) -> ConnectorError | None:
        """The error to show for a failed remote operation, or None when it is not recognized."""
        text = errors.lower()
        if self._ssh and ("permission denied" in text or "load key " in text):
            return AuthenticationError(
                "The Git server could not authenticate the SSH deploy key.",
                fix="Save a private key without a passphrase and grant its public key "
                "read access to the repository.",
            )
        if branch is not None and "couldn't find remote ref" in text:
            return InvalidConfigurationError(
                f"The branch {branch} does not exist in the repository.",
                fix="Choose an existing branch, or leave the branch empty to use the default one.",
            )
        if "redirect" in text or re.search(r"returned error: 30[12378]\b", text):
            return InvalidConfigurationError(
                "The server answered with a redirection to another address, which is not "
                "followed for safety.",
                fix=(
                    "Open the repository in a browser and copy the HTTPS clone address shown "
                    "there, which is its final address."
                ),
            )
        if any(
            marker in text
            for marker in (
                "authentication failed",
                "could not read username",
                "could not read password",
                "invalid username or password",
                "access denied",
                "returned error: 401",
            )
        ):
            if self._credentials is None:
                return AuthenticationError(
                    "The server asks for credentials to read this repository.",
                    fix=(
                        "If the repository is private, save a user name and an access token "
                        "with read access to its code in the connection secrets."
                    ),
                )
            return AuthenticationError(
                "The server refused the credentials: they are wrong, expired or revoked.",
                fix="Create a new access token on the Git host and save it in the connection.",
            )
        if "returned error: 403" in text:
            return PermissionLostError(
                "The server refused access to this repository with these credentials.",
                fix="Give the token read access to the code of the repository.",
            )
        if any(
            marker in text
            for marker in (
                "repository not found",
                "returned error: 404",
                "not found",
                "does not appear to be a git repository",
                "is this a git repository",
            )
        ):
            return InvalidConfigurationError(
                "No repository was found at this address. A private repository can look "
                "missing until valid credentials are given.",
                fix=(
                    f"Copy the {'SSH' if self._ssh else 'HTTPS'} clone address from the repository "
                    "page, and check the credentials if it is private."
                ),
            )
        if "could not resolve host" in text:
            return ConnectorError(
                "The server name of the repository could not be found.",
                fix="Check the address of the repository, or try again if the network is down.",
            )
        if "certificate" in text or "ssl" in text:
            return ConnectorError(
                "The security certificate of the Git server could not be verified.",
                fix=(
                    "If the server uses a certificate from a private authority, the operator "
                    "must add that authority to the certificates trusted by Syna."
                ),
            )
        if any(
            marker in text
            for marker in (
                "failed to connect",
                "couldn't connect",
                "connection refused",
                "no route to host",
                "network is unreachable",
                "connection timed out",
                "operation timed out",
                "connection reset",
                "returned error: 5",
                "remote end hung up",
                "early eof",
                "transfer closed",
                "operation too slow",
            )
        ):
            return TransientError(
                "The Git server could not be reached or stopped answering.",
                fix="Check that the server is up; the import is retried on its own.",
            )
        return None


def _timed_out(time_limit: float) -> TransientError:
    return TransientError(
        f"Git did not finish within {time_limit:g} seconds and was stopped.",
        fix="Check that the Git server is answering; the import is retried on its own.",
    )


class _WatchTriggered(Exception):
    pass


async def _communicate(
    process: asyncio.subprocess.Process,
    input: bytes | None,
    watch: Callable[[], bool] | None,
    max_output: int,
) -> tuple[bytes, bytes, bool]:
    """Feed stdin, read stdout up to ``max_output`` and the tail of stderr, while watching."""
    overflow = False

    async def feed() -> None:
        if input is None or process.stdin is None:
            return
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            process.stdin.write(input)
            await process.stdin.drain()
            process.stdin.close()

    async def collect() -> bytes:
        nonlocal overflow
        assert process.stdout is not None
        chunks: list[bytes] = []
        total = 0
        while chunk := await process.stdout.read(65536):
            total += len(chunk)
            if total > max_output:
                overflow = True
                _kill(process)
                break
            chunks.append(chunk)
        return b"".join(chunks)

    async def collect_errors() -> bytes:
        assert process.stderr is not None
        data = b""
        while chunk := await process.stderr.read(65536):
            data = (data + chunk)[-MAX_ERROR_BYTES:]
        return data

    async def everything() -> tuple[bytes, bytes]:
        _, output, errors = await asyncio.gather(feed(), collect(), collect_errors())
        return output, errors

    reading = asyncio.ensure_future(everything())
    try:
        while watch is not None and not reading.done():
            await asyncio.wait({reading}, timeout=POLL_INTERVAL)
            if not reading.done() and watch():
                raise _WatchTriggered
        output, errors = await reading
    finally:
        if not reading.done():
            _kill(process)
            reading.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await reading
    return output, errors, overflow


def _kill(process: asyncio.subprocess.Process) -> None:
    """Stop git and the helpers it started (remote-https, index-pack)."""
    if process.returncode is not None:
        return
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)


def _write_private(path: Path, text: str) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        handle.write(text)


def pack_size(repo: Path) -> int:
    """Bytes in the pack folder, including a pack being downloaded."""
    total = 0
    with contextlib.suppress(FileNotFoundError):
        for entry in os.scandir(repo / "objects" / "pack"):
            with contextlib.suppress(FileNotFoundError):
                total += entry.stat(follow_symlinks=False).st_size
    return total


def folder_size(path: Path) -> int:
    total = 0
    for root, _, names in os.walk(path):
        for name in names:
            with contextlib.suppress(FileNotFoundError):
                total += os.lstat(os.path.join(root, name)).st_size
    return total


# --- Cache -------------------------------------------------------------------


def cache_root() -> Path:
    configured = os.environ.get(CACHE_VARIABLE)
    return Path(configured) if configured else Path(tempfile.gettempdir()) / "syna-connectors"


class CacheEntry:
    """A path in the private connector cache with a lock shared across processes."""

    def __init__(self, key: str) -> None:
        self.root = cache_root()
        self.path = self.root / key
        self._lock = self.root / f"{key}.lock"

    @contextlib.asynccontextmanager
    async def locked(self, time_limit: float) -> AsyncIterator[None]:
        """Hold this entry for the operation while other users of the entry wait."""
        _private_folder(self.root)
        descriptor = os.open(self._lock, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            deadline = time.monotonic() + time_limit
            while True:
                try:
                    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise TransientError(
                            "Another import of this repository is still running.",
                            fix="Nothing to do: it is retried on its own.",
                        ) from None
                    await asyncio.sleep(POLL_INTERVAL)
            try:
                yield
            finally:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
        finally:
            os.close(descriptor)


class RepositoryCache(CacheEntry):
    """A bare repository kept between runs, only to download less. Losing it costs a fetch."""

    def wipe(self) -> None:
        shutil.rmtree(self.path, ignore_errors=True)

    def size(self) -> int:
        return folder_size(self.path)

    def baseline(self) -> dict[str, Any] | None:
        """The commit and settings of the last completed sync, for webhooks."""
        try:
            data = json.loads((self.path / BASELINE_FILE).read_text())
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def save_baseline(self, data: dict[str, Any]) -> None:
        target = self.path / BASELINE_FILE
        temporary = target.with_suffix(".tmp")
        temporary.write_text(json.dumps(data))
        temporary.replace(target)


def _private_folder(path: Path) -> None:
    path.mkdir(parents=True, mode=0o700, exist_ok=True)
    status = os.lstat(path)
    if not os.path.isdir(path) or os.path.islink(path) or status.st_uid != os.getuid():
        raise ConnectorError(
            f"The cache folder of the connectors ({path}) cannot be used safely.",
            fix=(
                f"The operator must set {CACHE_VARIABLE} to a folder owned by the user "
                "running Syna."
            ),
        )
    if status.st_mode & 0o077:
        path.chmod(0o700)
