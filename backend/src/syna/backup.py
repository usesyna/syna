"""Backups of an instance: the database, the blob store and a manifest in one archive.

``syna backup create [--output PATH]`` writes an uncompressed tar archive (the
dump is compressed by ``pg_dump``, and stored files mostly are already):

* ``database.dump``: ``pg_dump --format=custom`` of the database, taken in the
  snapshot the manifest's revision and counts were read in, so it is consistent
  on a running instance.
* ``blobs/<key>``: every file of the blob store, read through ``syna.storage``
  after the dump. A file is stored before the row that refers to it is
  committed, so every file the dump refers to is there, except one purged from
  the trash in between; files stored after the dump are extra and harmless.
* ``manifest.json``, last: format version, application version, Alembic
  revision, PostgreSQL versions, creation time, row counts of the main tables,
  size and SHA-256 of every other member, and a fingerprint of the secret key
  (an HMAC, from which the key cannot be recovered). Never the key itself: it
  must be kept separately, and a restore needs it.

The archive is written under a hidden temporary name next to the destination
and renamed when complete, so an interrupted backup never leaves a file that
looks like one.

``syna backup verify PATH`` checks the manifest, every checksum and that
``pg_restore`` can read the dump, without connecting to any database.

``syna backup restore PATH [--force]`` checks the whole archive and the target
before it changes anything: an archive from a newer Syna is refused, the
secret key must be the one of the backed-up instance, and the database and the
blob store must be empty. ``--force`` replaces a database that holds data (it
says what it replaces) when nothing else is connected to it, but never one
whose schema is newer than this version of Syna; files of the blob store that
the archive does not have are left alone. The dump is restored, then the files,
then an older archive is migrated to the current revision. It ends by checking
that the key decrypts the restored secrets and that the counts match.

``pg_dump`` and ``pg_restore`` come from PATH (the backend image installs those
of the database server's major version) and must not be older than the server
or than the ``pg_dump`` that made the archive. In development they can run
inside the database container instead (``SYNA_BACKUP_DOCKER_CONTAINER``).
"""

import asyncio
import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import IO, Any

import psycopg
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from alembic.script.revision import RevisionError
from alembic.util import CommandError
from psycopg import sql
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from syna import crypto, events
from syna.config import get_settings
from syna.storage.backend import CHUNK_SIZE, BlobNotFound, BlobStorage, get_storage

FORMAT = "syna-backup"
FORMAT_VERSION = 1
MANIFEST = "manifest.json"
DUMP = "database.dump"
BLOBS = "blobs/"
# Reported in the manifest and compared after a restore.
COUNTED_TABLES = ("users", "workspaces", "projects", "pages", "memory_items", "attachments")
# Files up to this size are copied into the archive through memory, larger ones
# through a temporary file: the size must be known before a tar member is written.
SPOOL_BYTES = 8 * 1024 * 1024
# backend/src/syna/backup.py -> backend
BACKEND_DIR = Path(__file__).resolve().parents[2]

KEY_ADVICE = (
    "The backup does not contain SYNA_SECRET_KEY: keep the key separately and safely "
    "(a password manager, not next to the backups). A restore needs it: without it the "
    "encrypted settings cannot be read: model provider keys, connection secrets, single "
    "sign-on client secrets, two-step verification of every member, public links, the "
    "secrets of bots and incoming webhooks and push subscription keys."
)


class BackupError(Exception):
    """A problem to report to the operator, without a traceback."""


@dataclass(frozen=True, slots=True)
class Target:
    """The database and blob store a backup is taken from or restored into."""

    database_url: str
    storage: BlobStorage
    docker_container: str | None = None

    @classmethod
    def configured(cls) -> "Target":
        settings = get_settings()
        return cls(settings.database_url, get_storage(), settings.backup_docker_container)

    @property
    def database(self) -> str:
        return make_url(self.database_url).database or ""


def key_fingerprint(secret_key: str | None = None) -> str:
    """Identifies a secret key without revealing it."""
    key = secret_key or get_settings().secret_key.get_secret_value()
    digest = hmac.new(key.encode(), b"syna backup key fingerprint v1", hashlib.sha256)
    return digest.hexdigest()[:16]


def alembic_config(database_url: str | None = None) -> Config:
    config = Config(BACKEND_DIR / "alembic.ini")
    if database_url is not None:
        config.attributes["database_url"] = database_url
    return config


def _version_key(value: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", value)[:3])


def _counts_text(counts: dict[str, int]) -> str:
    return ", ".join(f"{count} {table.replace('_', ' ')}" for table, count in counts.items())


# --- PostgreSQL -------------------------------------------------------------


def _connect(target: Target) -> psycopg.Connection:
    url = make_url(target.database_url).set(drivername="postgresql")
    try:
        return psycopg.connect(url.render_as_string(hide_password=False), autocommit=True)
    except psycopg.OperationalError as exc:
        raise BackupError(
            f"Cannot connect to the database {url.database} on {url.host}: check that it is "
            "running and that SYNA_DATABASE_URL is right"
        ) from exc


def _scalar(conn: psycopg.Connection, query: str | sql.Composable, *params: object) -> Any:
    row = conn.execute(query, params or None).fetchone()
    return row[0] if row else None


@dataclass(frozen=True, slots=True)
class _State:
    revision: str | None
    server_major: int
    tables: int
    counts: dict[str, int]
    other_sessions: int


def _state(conn: psycopg.Connection) -> _State:
    """What the database holds, read in the connection's transaction."""
    tables = _scalar(
        conn, "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'"
    )
    revision = None
    if _scalar(conn, "SELECT to_regclass('public.alembic_version')"):
        revision = _scalar(conn, "SELECT version_num FROM alembic_version")
    counts = {}
    for table in COUNTED_TABLES:
        if _scalar(conn, "SELECT to_regclass(%s)", f"public.{table}"):
            query = sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))
            counts[table] = _scalar(conn, query)
    others = _scalar(
        conn,
        "SELECT count(*) FROM pg_stat_activity "
        "WHERE datname = current_database() AND pid <> pg_backend_pid()",
    )
    return _State(
        revision=revision,
        server_major=int(_scalar(conn, "SHOW server_version_num")) // 10000,
        tables=tables,
        counts=counts,
        other_sessions=others,
    )


class _Tools:
    """Runs pg_dump and pg_restore, from PATH or inside a Docker container."""

    def __init__(self, target: Target) -> None:
        self.url = make_url(target.database_url).set(drivername="postgresql")
        self.container = target.docker_container
        if self.container and shutil.which("docker") is None:
            raise BackupError(
                f"SYNA_BACKUP_DOCKER_CONTAINER is {self.container}, but docker is not installed"
            )

    def _command(self, tool: str, args: list[str], *, database: bool) -> list[str]:
        if self.container is None:
            if not database:
                return [tool, *args]
            # The password goes through the environment, never on the command line.
            url = self.url.set(password=None).render_as_string(hide_password=False)
            return [tool, *args, f"--dbname={url}"]
        # Inside the container of the database server: its local socket.
        command = ["docker", "exec", "-i", "-e", "PGPASSWORD", self.container, tool, *args]
        if database:
            command += [f"--username={self.url.username}", f"--dbname={self.url.database}"]
        return command

    def _run(
        self,
        tool: str,
        args: list[str],
        *,
        database: bool,
        stdin: IO[bytes] | None = None,
        stdout: IO[bytes] | int | None = subprocess.DEVNULL,
    ) -> subprocess.CompletedProcess[bytes]:
        if self.container is None and shutil.which(tool) is None:
            raise BackupError(
                f"{tool} is not installed here. Install the PostgreSQL client tools of the "
                "database server's version (the Syna backend image contains them), or run "
                "the command in the api container"
            )
        env = {**os.environ, "PGPASSWORD": self.url.password or ""}
        try:
            result = subprocess.run(
                self._command(tool, args, database=database),
                stdin=stdin,
                stdout=stdout,
                stderr=subprocess.PIPE,
                env=env,
                check=False,
            )
        except OSError as exc:
            raise BackupError(f"{tool} could not be started: {exc}") from exc
        if result.returncode != 0:
            detail = result.stderr.decode(errors="replace").strip()[-2000:]
            raise BackupError(f"{tool} failed: {detail}")
        return result

    def require(self, tool: str, major: int, of_what: str) -> int:
        """The major version of the tool; refuses one older than ``major``."""
        output = self._run(tool, ["--version"], database=False, stdout=subprocess.PIPE).stdout
        found = re.search(rb"\(PostgreSQL\) (\d+)", output)
        if found is None:
            raise BackupError(f"Cannot tell the version of {tool}: {output.decode().strip()}")
        actual = int(found.group(1))
        if actual < major:
            raise BackupError(
                f"{tool} is version {actual}, older than {of_what} (version {major}): install "
                f"the PostgreSQL {major} client tools or later"
            )
        return actual

    def dump(self, path: Path, snapshot: str) -> None:
        args = ["--format=custom", "--no-owner", "--no-privileges", f"--snapshot={snapshot}"]
        if self.container is None:
            self._run("pg_dump", [*args, f"--file={path}"], database=True)
            return
        with path.open("wb") as out:
            self._run("pg_dump", args, database=True, stdout=out)

    def _read(self, tool_args: list[str], path: Path, *, database: bool) -> None:
        if self.container is None:
            self._run("pg_restore", [*tool_args, str(path)], database=database)
            return
        with path.open("rb") as dump:
            self._run("pg_restore", tool_args, database=database, stdin=dump)

    def check_readable(self, path: Path) -> None:
        """Reads the table of contents of the dump; touches no database."""
        self._read(["--list"], path, database=False)

    def restore(self, path: Path) -> None:
        self._read(["--no-owner", "--no-privileges", "--exit-on-error"], path, database=True)


# --- Backup -----------------------------------------------------------------


def _output_path(output: Path | None) -> Path:
    name = f"syna-backup-{datetime.now(UTC):%Y%m%d-%H%M%S}.tar"
    path = (output or Path.cwd()).resolve()
    if path.is_dir():
        path = path / name
    if path.exists():
        raise BackupError(f"{path} already exists: choose another name")
    if not path.parent.is_dir():
        raise BackupError(f"The folder {path.parent} does not exist")
    return path


def _add_member(tar: tarfile.TarFile, name: str, source: IO[bytes], size: int) -> None:
    info = tarfile.TarInfo(name)
    info.size = size
    info.mtime = int(datetime.now(UTC).timestamp())
    info.mode = 0o600
    tar.addfile(info, source)


def _add_dump(tar: tarfile.TarFile, dump: Path) -> dict[str, Any]:
    digest = hashlib.sha256()
    with dump.open("rb") as source:
        while chunk := source.read(CHUNK_SIZE):
            digest.update(chunk)
        size = source.tell()
        source.seek(0)
        _add_member(tar, DUMP, source, size)
    return {"size": size, "sha256": digest.hexdigest()}


async def _add_blobs(
    tar: tarfile.TarFile, storage: BlobStorage, work: Path
) -> dict[str, dict[str, Any]]:
    members: dict[str, dict[str, Any]] = {}
    async for key in storage.list_keys():
        try:
            chunks = await storage.open(key)
        except BlobNotFound:
            continue  # purged since it was listed
        digest = hashlib.sha256()
        size = 0
        with tempfile.SpooledTemporaryFile(max_size=SPOOL_BYTES, dir=work) as spool:
            async for chunk in chunks:
                digest.update(chunk)
                size += len(chunk)
                spool.write(chunk)
            spool.seek(0)
            _add_member(tar, BLOBS + key, spool, size)
        members[BLOBS + key] = {"size": size, "sha256": digest.hexdigest()}
    return members


async def _record(database_url: str, action: str, metadata: dict[str, Any]) -> None:
    """Audit a backup or finalize a restore in the target database."""
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with AsyncSession(engine) as session:
            if action == "instance.restore":
                await crypto.verify_secret_key(session)
                # The archive can reuse feed positions that clients already checkpointed.
                await session.execute(text("UPDATE recent_changes_feed SET generation = DEFAULT"))
                # Restored positions are settled and their transaction IDs are cluster-local.
                for table in ("memory_items", "pages", "whiteboards"):
                    await session.execute(
                        text(f"UPDATE {table} SET change_xid = NULL WHERE change_xid IS NOT NULL")
                    )
            await events.emit(
                session, action, target_type="instance", metadata={**metadata, "via": "cli"}
            )
            await session.commit()
    finally:
        await engine.dispose()


def create(output: Path | None = None, target: Target | None = None) -> str:
    """Write the archive of the database and the blob store; returns the report."""
    target = target or Target.configured()
    path = _output_path(output)
    tools = _Tools(target)
    partial = path.with_name(f".{path.name}.partial")
    try:
        with tempfile.TemporaryDirectory(dir=path.parent, prefix=".syna-backup-") as work:
            dump = Path(work) / DUMP
            with _connect(target) as conn:
                conn.autocommit = False
                conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
                conn.read_only = True
                state = _state(conn)
                if state.revision is None:
                    raise BackupError(
                        "The database has no Syna schema: there is nothing to back up"
                    )
                dump_major = tools.require("pg_dump", state.server_major, "the database server")
                # pg_dump reads the snapshot of this transaction, kept open until it is done.
                tools.dump(dump, _scalar(conn, "SELECT pg_export_snapshot()"))
            partial.touch(mode=0o600)  # the archive holds every secret but the key
            with tarfile.open(partial, "w", format=tarfile.PAX_FORMAT) as tar:
                members = {DUMP: _add_dump(tar, dump)}
                dump.unlink()
                blobs = asyncio.run(_add_blobs(tar, target.storage, Path(work)))
                members.update(blobs)
                manifest = {
                    "format": FORMAT,
                    "format_version": FORMAT_VERSION,
                    "created_at": datetime.now(UTC).isoformat(),
                    "app_version": version("syna"),
                    "alembic_revision": state.revision,
                    "postgres_version": state.server_major,
                    "pg_dump_version": dump_major,
                    "secret_key_fingerprint": key_fingerprint(),
                    "counts": state.counts,
                    "blobs": {
                        "files": len(blobs),
                        "bytes": sum(blob["size"] for blob in blobs.values()),
                    },
                    "members": members,
                }
                data = json.dumps(manifest, indent=2).encode()
                with tempfile.SpooledTemporaryFile(max_size=SPOOL_BYTES, dir=work) as source:
                    source.write(data)
                    source.seek(0)
                    _add_member(tar, MANIFEST, source, len(data))
            with partial.open("rb") as written:
                os.fsync(written.fileno())
            os.replace(partial, path)
    finally:
        partial.unlink(missing_ok=True)
    asyncio.run(
        _record(
            target.database_url,
            "instance.backup",
            {"archive": path.name, "revision": state.revision, "files": len(blobs)},
        )
    )
    size = path.stat().st_size / 2**20
    return (
        f"Backup written to {path} ({size:.1f} MB): database at revision {state.revision} "
        f"({_counts_text(state.counts)}), {len(blobs)} stored file(s).\n"
        f"{KEY_ADVICE} Fingerprint of the key: {manifest['secret_key_fingerprint']}."
    )


# --- Verify -----------------------------------------------------------------


def _hash_member(source: IO[bytes], out: IO[bytes] | None = None) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    while chunk := source.read(CHUNK_SIZE):
        digest.update(chunk)
        size += len(chunk)
        if out is not None:
            out.write(chunk)
    return digest.hexdigest(), size


def _blob_members(tar: tarfile.TarFile) -> Iterator[tuple[str, tarfile.TarInfo]]:
    for member in tar:
        if member.isfile() and member.name.startswith(BLOBS):
            yield member.name.removeprefix(BLOBS), member


def _read_archive(path: Path, work: Path) -> dict[str, Any]:
    """The manifest, once every member matches it; the dump is copied to ``work``."""
    seen: dict[str, dict[str, Any]] = {}
    manifest: Any = None
    try:
        with tarfile.open(path, "r:*") as tar:
            for member in tar:
                if (
                    not member.isfile()
                    or member.name in seen
                    or (member.name == MANIFEST and manifest is not None)
                ):
                    raise BackupError(f"{path} holds an unexpected entry: {member.name}")
                source = tar.extractfile(member)
                assert source is not None
                if member.name == MANIFEST:
                    manifest = json.loads(source.read())
                elif member.name == DUMP:
                    with (work / DUMP).open("wb") as out:
                        sha256, size = _hash_member(source, out)
                    seen[DUMP] = {"size": size, "sha256": sha256}
                elif member.name.startswith(BLOBS):
                    sha256, size = _hash_member(source)
                    seen[member.name] = {"size": size, "sha256": sha256}
                else:
                    raise BackupError(f"{path} holds an unexpected entry: {member.name}")
    except (OSError, tarfile.TarError, ValueError) as exc:
        raise BackupError(f"{path} is not a readable Syna backup: {exc}") from exc
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
        raise BackupError(f"{path} is not a Syna backup, or it is incomplete (it has no manifest)")
    if manifest.get("format_version") != FORMAT_VERSION:
        raise BackupError(
            f"{path} is in backup format {manifest.get('format_version')}, which this version "
            "of Syna cannot read: upgrade Syna first"
        )
    expected = manifest.get("members")
    if not isinstance(expected, dict) or DUMP not in expected:
        raise BackupError(f"The manifest of {path} does not list the database dump")
    for name, entry in expected.items():
        if name not in seen:
            raise BackupError(f"{path} is incomplete: {name} is missing")
        if seen[name] != entry:
            raise BackupError(f"{path} is damaged: {name} does not match its checksum")
    if extra := sorted(set(seen) - set(expected)):
        raise BackupError(f"{path} holds files its manifest does not list: {extra[0]}")
    return manifest


def _check_readable(tools: _Tools, manifest: dict[str, Any], work: Path) -> None:
    tools.require("pg_restore", int(manifest.get("pg_dump_version", 0)), "the backup's pg_dump")
    tools.check_readable(work / DUMP)


def _describe(manifest: dict[str, Any]) -> str:
    return (
        f"created {manifest.get('created_at')} by Syna {manifest.get('app_version')}, database "
        f"at revision {manifest.get('alembic_revision')} "
        f"({_counts_text(manifest.get('counts', {}))}), "
        f"{manifest.get('blobs', {}).get('files', 0)} stored file(s), key fingerprint "
        f"{manifest.get('secret_key_fingerprint')}"
    )


def verify(path: Path, target: Target | None = None) -> str:
    """Check an archive without connecting to any database; returns the report."""
    tools = _Tools(target or Target.configured())
    with tempfile.TemporaryDirectory(prefix="syna-verify-") as work:
        manifest = _read_archive(path, Path(work))
        _check_readable(tools, manifest, Path(work))
    matches = manifest.get("secret_key_fingerprint") == key_fingerprint()
    key = (
        "SYNA_SECRET_KEY here is the key it was made with."
        if matches
        else "SYNA_SECRET_KEY here is NOT the key it was made with: a restore needs that key."
    )
    return f"{path} is complete and readable: {_describe(manifest)}.\n{key}"


# --- Restore ----------------------------------------------------------------


def _check_compatible(manifest: dict[str, Any]) -> bool:
    """Refuses an archive from a newer Syna; whether it must be migrated forward."""
    archive_version = str(manifest.get("app_version", ""))
    if _version_key(archive_version) > _version_key(version("syna")):
        raise BackupError(
            f"This backup comes from Syna {archive_version}, newer than this one "
            f"({version('syna')}): upgrade Syna to that version or later, then restore. "
            "Nothing was changed."
        )
    revision = str(manifest.get("alembic_revision"))
    if not _known_revision(revision):
        raise BackupError(
            f"This backup comes from a newer version of Syna (database revision {revision}): "
            "upgrade Syna to that version or later, then restore. Nothing was changed."
        )
    return revision not in ScriptDirectory.from_config(alembic_config()).get_heads()


def _known_revision(revision: str) -> bool:
    try:
        return ScriptDirectory.from_config(alembic_config()).get_revision(revision) is not None
    except (RevisionError, CommandError):
        return False


def _check_key(manifest: dict[str, Any]) -> None:
    if manifest.get("secret_key_fingerprint") == key_fingerprint():
        return
    raise BackupError(
        "SYNA_SECRET_KEY is not the key this backup was made with (its fingerprint is "
        f"{manifest.get('secret_key_fingerprint')}, the current key's {key_fingerprint()}). "
        "With another key Syna refuses to start, and the encrypted settings could not be "
        "read: model provider keys, connection secrets and single sign-on client secrets "
        "would have to be entered again, every member would have to set up two-step "
        "verification again and public links would stop working. "
        "Set SYNA_SECRET_KEY to the key of the backed-up instance and restore again. "
        "Nothing was changed."
    )


async def _has_blobs(storage: BlobStorage) -> bool:
    async for _ in storage.list_keys():
        return True
    return False


async def _chunks(source: IO[bytes]) -> AsyncIterator[bytes]:
    while chunk := source.read(CHUNK_SIZE):
        yield chunk


async def _restore_blobs(path: Path, storage: BlobStorage) -> int:
    count = 0
    with tarfile.open(path, "r:*") as tar:
        for key, member in _blob_members(tar):
            source = tar.extractfile(member)
            assert source is not None
            try:
                await storage.write(key, _chunks(source))
            except ValueError as exc:
                raise BackupError(f"The backup holds an invalid file name: {member.name}") from exc
            count += 1
    return count


def _other_sessions(target: Target, count: int) -> int:
    """Connections to the target besides ours, after waiting a little for closing ones."""
    for _ in range(10):
        if not count:
            break
        time.sleep(0.2)
        with _connect(target) as conn:
            count = _state(conn).other_sessions
    return count


def restore(
    path: Path,
    *,
    force: bool = False,
    target: Target | None = None,
    notify: Callable[[str], None] = print,
) -> str:
    """Restore an archive into the database and blob store of ``target``; returns the report."""
    target = target or Target.configured()
    tools = _Tools(target)
    with tempfile.TemporaryDirectory(prefix="syna-restore-") as work:
        manifest = _read_archive(path, Path(work))
        migrate = _check_compatible(manifest)
        _check_key(manifest)
        with _connect(target) as conn:
            state = _state(conn)
        if state.revision is not None and not _known_revision(state.revision):
            raise BackupError(
                f"The database {target.database} has a schema newer than this version of Syna "
                f"(revision {state.revision}): it is not replaced, even with --force. Restore "
                "with the version of Syna that database belongs to, or into an empty database."
            )
        has_blobs = asyncio.run(_has_blobs(target.storage))
        if (state.tables or has_blobs) and not force:
            held = [
                f"the database {target.database} ({_counts_text(state.counts) or 'tables'})"
                if state.tables
                else "",
                "the blob store (files)" if has_blobs else "",
            ]
            raise BackupError(
                f"Not restoring: {' and '.join(filter(None, held))} already hold data. Restore "
                "into an empty database and blob store, or pass --force to replace the "
                "database and write the archive's files over the blob store. Nothing was changed."
            )
        if others := _other_sessions(target, state.other_sessions):
            raise BackupError(
                f"{others} other connection(s) are open on the database {target.database}: "
                "stop the api and the worker before restoring. Nothing was changed."
            )
        _check_readable(tools, manifest, Path(work))
        if state.tables:
            notify(
                f"--force: replacing the database {target.database} (revision "
                f"{state.revision}, {_counts_text(state.counts) or 'no Syna data'}); "
                "files of the blob store with the same names are overwritten, the others are "
                "kept."
            )
            with _connect(target) as conn:
                conn.execute("DROP SCHEMA public CASCADE")
                conn.execute("CREATE SCHEMA public")
        tools.restore(Path(work) / DUMP)
    files = asyncio.run(_restore_blobs(path, target.storage))
    with _connect(target) as conn:
        restored = _state(conn).counts
    if restored != manifest.get("counts"):
        raise BackupError(
            f"The restored database does not hold what the backup lists: "
            f"{_counts_text(restored)} instead of {_counts_text(manifest.get('counts', {}))}"
        )
    revision = manifest["alembic_revision"]
    if migrate:
        command.upgrade(alembic_config(target.database_url), "head")
    try:
        asyncio.run(
            _record(
                target.database_url,
                "instance.restore",
                {"archive": path.name, "created_at": manifest.get("created_at"), "files": files},
            )
        )
    except crypto.SecretKeyMismatch as exc:
        raise BackupError(
            "The data was restored, but SYNA_SECRET_KEY cannot decrypt its stored secrets: "
            "start Syna with the key of the backed-up instance"
        ) from exc
    steps = f"migrated from revision {revision}" if migrate else f"at revision {revision}"
    return (
        f"Restored {path} into the database {target.database}: {steps}, "
        f"{_counts_text(restored)}, {files} stored file(s). The secret key decrypts the "
        "stored secrets.\n"
        "Now check: start Syna and open the status page (worker, migrations, storage); sign "
        "in and open a few pages and attachments; run a sync of one connection to confirm "
        "its secrets work. Sessions and tokens of the backup are valid again: revoke any "
        "that were revoked after the backup was made."
    )
