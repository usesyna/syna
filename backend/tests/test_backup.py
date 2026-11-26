"""Backup and restore: a round trip into a second database and blob store.

The second database is ``SYNA_TEST_RESTORE_DATABASE`` (default: the test
database's name followed by ``_restore``) on the same server; it is wiped by
these tests. ``pg_dump`` and ``pg_restore`` come from PATH when they are not
older than the server, otherwise from the database container
``SYNA_TEST_BACKUP_CONTAINER`` (default ``syna-db-1``) once it is known to run
that same server; without either, the tests that need them are skipped.
"""

import asyncio
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tarfile
import uuid
from datetime import UTC, datetime
from functools import cache
from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.script import ScriptDirectory
from psycopg import sql
from pydantic import SecretStr
from sqlalchemy import make_url
from sqlalchemy.ext.asyncio import AsyncSession

from syna import backup, cli, crypto
from syna.config import get_settings
from syna.db import engine
from syna.storage.backend import LocalStorage

from .conftest import (
    TEST_DATABASE_URL,
    TEST_DATABASES,
    Api,
    World,
    require_connected_to_test_database,
    require_test_database,
)
from .connection_fakes import TOKEN, Scenario, install
from .mcp_support import call, connect, ok
from .test_connections_api import create as create_connection
from .test_page_memory import create

RESTORE_DATABASE = os.environ.get(
    "SYNA_TEST_RESTORE_DATABASE", f"{TEST_DATABASE_URL.database}_restore"
)
if "restore" not in RESTORE_DATABASE:
    raise RuntimeError("SYNA_TEST_RESTORE_DATABASE must contain 'restore': the tests wipe it")
require_test_database(RESTORE_DATABASE, "SYNA_TEST_RESTORE_DATABASE")
TEST_DATABASES.add(RESTORE_DATABASE)
CONTAINER = os.environ.get("SYNA_TEST_BACKUP_CONTAINER", "syna-db-1")


def _libpq(database: str) -> str:
    url = TEST_DATABASE_URL.set(drivername="postgresql", database=database)
    return url.render_as_string(hide_password=False)


def _output(*command: str) -> str | None:
    try:
        result = subprocess.run(command, capture_output=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.decode() if result.returncode == 0 else None


@cache
def _tools() -> tuple[bool, str | None, str]:
    """``(available, docker container or None, reason when not available)``."""
    with psycopg.connect(_libpq("postgres")) as conn:
        server = int(conn.execute("SHOW server_version_num").fetchone()[0]) // 10000
        system = str(
            conn.execute("SELECT system_identifier FROM pg_control_system()").fetchone()[0]
        )
    if shutil.which("pg_dump") and shutil.which("pg_restore"):
        found = re.search(r"\(PostgreSQL\) (\d+)", _output("pg_dump", "--version") or "")
        if found and int(found.group(1)) >= server:
            return True, None, ""
    if shutil.which("docker") is None:
        return False, None, f"no pg_dump {server} or later here, and docker is not installed"
    query = "SELECT system_identifier FROM pg_control_system()"
    user = TEST_DATABASE_URL.username or "postgres"
    inside = _output(
        "docker", "exec", CONTAINER, "psql", "-U", user, "-d", "postgres", "-Atc", query
    )
    if inside is None or inside.strip() != system:
        return False, None, f"no pg_dump {server} or later here, and {CONTAINER} is not this server"
    return True, CONTAINER, ""


@pytest.fixture
def container() -> str | None:
    available, name, reason = _tools()
    if not available:
        pytest.skip(f"pg_dump and pg_restore are not reachable: {reason}")
    return name


@pytest.fixture(autouse=True)
def _guard_backup_connections(monkeypatch: pytest.MonkeyPatch) -> None:
    """The connections the backup opens itself, with psycopg outside the pool the run guards
    (a forced restore drops the schema on one): each must be on the database its target
    names, a test database, before anything runs on it."""
    opened = backup._connect

    def checked(target: backup.Target) -> psycopg.Connection:
        conn = opened(target)
        try:
            current = conn.execute("SELECT current_database()").fetchone()[0]
            require_connected_to_test_database(
                current, "a backup connection", make_url(target.database_url).database
            )
        except BaseException:
            conn.close()
            raise
        return conn

    monkeypatch.setattr(backup, "_connect", checked)


@pytest.fixture
def source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> backup.Target:
    """The test database, with a blob store of its own where uploads go."""
    root = tmp_path / "blobs"
    monkeypatch.setattr(get_settings(), "storage_dir", root)
    return backup.Target(
        TEST_DATABASE_URL.render_as_string(hide_password=False), LocalStorage(root)
    )


@pytest.fixture
def restored(tmp_path: Path) -> backup.Target:
    """An empty second database and blob store."""
    with psycopg.connect(_libpq("postgres"), autocommit=True) as conn:
        exists = conn.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", (RESTORE_DATABASE,)
        ).fetchone()
        if exists is None:
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(RESTORE_DATABASE)))
    with psycopg.connect(_libpq(RESTORE_DATABASE), autocommit=True) as conn:
        current = conn.execute("SELECT current_database()").fetchone()[0]
        require_connected_to_test_database(current, "the restore target", RESTORE_DATABASE)
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
    url = make_url(TEST_DATABASE_URL).set(database=RESTORE_DATABASE)
    return backup.Target(
        url.render_as_string(hide_password=False), LocalStorage(tmp_path / "restored-blobs")
    )


def _with_tools(target: backup.Target, container: str | None) -> backup.Target:
    return backup.Target(target.database_url, target.storage, container)


def _query(target: backup.Target, query: str) -> list[tuple]:
    url = make_url(target.database_url).set(drivername="postgresql")
    with psycopg.connect(url.render_as_string(hide_password=False)) as conn:
        return conn.execute(query).fetchall()


def _count(target: backup.Target, query: str) -> int:
    return _query(target, query)[0][0]


def _files(target: backup.Target) -> dict[str, bytes]:
    assert isinstance(target.storage, LocalStorage)
    root = target.storage.root
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }


def _archive(path: Path, manifest: dict, *members: tuple[str, bytes]) -> Path:
    """A hand-made archive whose manifest lists its members."""
    members = ((backup.DUMP, b"PGDMP not really"), *members)
    listed = {
        name: {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        for name, data in members
    }
    with tarfile.open(path, "w") as tar:
        for name, data in (
            *members,
            ("manifest.json", json.dumps({**manifest, "members": listed}).encode()),
        ):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return path


def _manifest(**changes) -> dict:
    script = ScriptDirectory.from_config(backup.alembic_config())
    return {
        "format": backup.FORMAT,
        "format_version": backup.FORMAT_VERSION,
        "app_version": "0.1.0",
        "alembic_revision": script.get_current_head(),
        "pg_dump_version": 17,
        "secret_key_fingerprint": backup.key_fingerprint(),
        "counts": {},
        **changes,
    }


async def test_a_backup_restores_into_another_database_and_blob_store(
    api: Api,
    db: AsyncSession,
    world: World,
    source: backup.Target,
    restored: backup.Target,
    container: str | None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source, restored = _with_tools(source, container), _with_tools(restored, container)
    install(monkeypatch, Scenario(pages=[]))
    await create(world.owner, world.general, "Runbook", level_rank=0)
    uploaded = await world.owner.client.post(
        f"/projects/{world.general}/attachments",
        files={"file": ("plan.txt", b"the plan", "text/plain")},
    )
    assert uploaded.status_code == 201, uploaded.text
    connection = await create_connection(world.admin, world.acme, secrets={"token": TOKEN})

    message = await asyncio.to_thread(backup.create, tmp_path, source)

    [name] = [name for name in os.listdir(tmp_path) if name.endswith(".tar")]
    assert re.fullmatch(r"syna-backup-\d{8}-\d{6}\.tar", name)
    assert not [name for name in os.listdir(tmp_path) if name.startswith(".")]
    archive = tmp_path / name
    assert "keep the key separately" in message
    data = archive.read_bytes()
    assert get_settings().secret_key.get_secret_value().encode() not in data
    assert TOKEN.encode() not in data
    with tarfile.open(archive) as tar:
        names = tar.getnames()
    assert names[0] == "database.dump"
    assert names[-1] == "manifest.json"
    assert [name for name in names if name.startswith("blobs/")] == [
        "blobs/" + key for key in _files(source)
    ]
    report = await asyncio.to_thread(backup.verify, archive, source)
    assert "complete and readable" in report
    assert "is the key it was made with" in report
    [event] = await api.audit(world.owner, action="instance.backup")  # the instance admin's log
    assert event["metadata"]["archive"] == name
    assert event["metadata"]["via"] == "cli"

    notes: list[str] = []
    message = await asyncio.to_thread(backup.restore, archive, target=restored, notify=notes.append)

    assert "decrypts the stored secrets" in message
    assert "Now check" in message
    assert notes == []
    for table in ("users", "pages", "attachments", "workspaces", "connections"):
        query = f"SELECT count(*) FROM {table}"
        assert _count(restored, query) == _count(source, query) > 0
    assert _files(restored) == _files(source)
    [(secrets,)] = _query(
        restored, f"SELECT secrets FROM connections WHERE id = '{connection['id']}'"
    )
    assert json.loads(crypto.decrypt(secrets))["token"] == TOKEN
    [(details,)] = _query(
        restored, "SELECT metadata FROM audit_events WHERE action = 'instance.restore'"
    )
    assert details["archive"] == archive.name
    assert details["via"] == "cli"

    # A database or a blob store that holds data is only replaced on request.
    with pytest.raises(backup.BackupError, match="already hold data"):
        await asyncio.to_thread(backup.restore, archive, target=restored)
    await asyncio.to_thread(
        backup.restore, archive, force=True, target=restored, notify=notes.append
    )
    [note] = notes
    assert f"replacing the database {RESTORE_DATABASE}" in note
    assert _count(restored, "SELECT count(*) FROM pages") == 1


async def test_restore_rejects_a_checkpoint_from_before_the_restore(
    api: Api, world: World, source: backup.Target, container: str | None, tmp_path: Path
) -> None:
    source = _with_tools(source, container)
    archive = tmp_path / "feed.tar"
    since = datetime.now(UTC).isoformat()
    _, credential = await api.token(world.editor)
    await create(world.owner, world.general, "Before backup", level_rank=0)
    assert _count(source, "SELECT count(change_xid) FROM pages") == 1
    await asyncio.to_thread(backup.create, archive, source)

    for index in range(3):
        await create(world.owner, world.general, f"After backup {index}", level_rank=0)
    options = {"project_id": world.general, "kinds": ["doc"]}
    async with connect(credential["token"]) as client:
        first = await ok(client, "recent_changes", since=since, limit=1, **options)
        complete = await ok(client, "recent_changes", since=since, **options)
    max_position = "SELECT max(change_seq) FROM pages"
    old_position = _count(source, max_position)

    await engine.dispose()
    await asyncio.to_thread(backup.restore, archive, force=True, target=source)
    assert _count(source, "SELECT count(change_xid) FROM pages") == 0
    after = await create(world.owner, world.general, "After restore", level_rank=0)
    assert _count(source, max_position) <= old_position

    async with connect(credential["token"]) as client:
        for start in (
            {"checkpoint": complete.data["checkpoint"]},
            {"since": since, "cursor": first.data["next_cursor"]},
        ):
            invalid = await call(client, "recent_changes", **start, **options)
            assert invalid.error["code"] == "request.invalid"
            assert "Restart with since" in invalid.text
        restarted = await ok(client, "recent_changes", since=since, **options)
        assert restarted.data["changes"][0]["id"] == after["id"]


def test_an_older_backup_is_migrated_forward(
    restored: backup.Target, container: str | None, tmp_path: Path
) -> None:
    restored = _with_tools(restored, container)
    head = ScriptDirectory.from_config(backup.alembic_config()).get_current_head()
    older = "be6e6f13dae8"
    command.upgrade(backup.alembic_config(restored.database_url), older)
    archive = tmp_path / "older.tar"
    backup.create(archive, restored)

    message = backup.restore(archive, force=True, target=restored, notify=lambda _: None)

    assert f"migrated from revision {older}" in message
    assert _count(restored, "SELECT count(*) FROM alembic_version") == 1
    assert _query(restored, "SELECT version_num FROM alembic_version") == [(head,)]
    for table in ("memory_items", "pages", "whiteboards"):
        assert _query(restored, f"SELECT change_at, created_change_at FROM {table}") == []
    assert _query(restored, "SELECT evidence_needs_confirmation FROM memory_items") == []


def test_verify_finds_damaged_and_incomplete_archives(
    restored: backup.Target, container: str | None, tmp_path: Path
) -> None:
    restored = _with_tools(restored, container)
    command.upgrade(backup.alembic_config(restored.database_url), "head")
    asyncio.run(restored.storage.write("w1/blob", _chunks(b"stored file")))
    archive = tmp_path / "good.tar"
    backup.create(archive, restored)
    assert "complete and readable" in backup.verify(archive, restored)
    data = archive.read_bytes()
    with tarfile.open(archive) as tar:
        offset = tar.getmember("blobs/w1/blob").offset_data

    damaged = tmp_path / "damaged.tar"
    damaged.write_bytes(data[:offset] + b"S" + data[offset + 1 :])
    with pytest.raises(backup.BackupError, match="damaged: blobs/w1/blob"):
        backup.verify(damaged, restored)

    truncated = tmp_path / "truncated.tar"
    truncated.write_bytes(data[: offset + 5])
    with pytest.raises(backup.BackupError, match=r"not a readable Syna backup|incomplete"):
        backup.verify(truncated, restored)

    with tarfile.open(archive) as tar:
        assert tar.extractfile(backup.DUMP).read().startswith(b"PGDMP")
    unreadable = _archive(tmp_path / "unreadable.tar", _manifest())
    with pytest.raises(backup.BackupError, match="pg_restore failed"):
        backup.verify(unreadable, restored)


async def _chunks(data: bytes):
    yield data


def test_a_backup_from_a_newer_version_is_refused(restored: backup.Target, tmp_path: Path) -> None:
    newer_schema = _archive(tmp_path / "schema.tar", _manifest(alembic_revision="ffffffffffff"))
    newer_app = _archive(tmp_path / "app.tar", _manifest(app_version="99.0.0"))

    with pytest.raises(backup.BackupError, match="newer version of Syna"):
        backup.restore(newer_schema, target=restored)
    with pytest.raises(backup.BackupError, match=r"comes from Syna 99\.0\.0, newer than this one"):
        backup.restore(newer_app, target=restored)
    assert _count(restored, "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'") == 0


def test_a_backup_needs_the_key_it_was_made_with(
    restored: backup.Target, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = _archive(tmp_path / "other-key.tar", _manifest())
    monkeypatch.setattr(get_settings(), "secret_key", SecretStr("another-secret-key"))

    with pytest.raises(backup.BackupError, match="not the key this backup was made with") as error:
        backup.restore(archive, target=restored)

    assert "connection secrets" in str(error.value)
    assert "Nothing was changed" in str(error.value)
    assert _count(restored, "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'") == 0


def test_a_target_that_holds_data_is_refused_before_anything_changes(
    restored: backup.Target, tmp_path: Path
) -> None:
    archive = _archive(tmp_path / "ok.tar", _manifest())
    asyncio.run(restored.storage.write("kept", _chunks(b"x")))

    with pytest.raises(backup.BackupError, match="the blob store \\(files\\) already hold"):
        backup.restore(archive, target=restored)
    assert _files(restored) == {"kept": b"x"}

    _query_commit(restored, "CREATE TABLE notes (id int)")
    with pytest.raises(backup.BackupError, match=f"the database {RESTORE_DATABASE} .* and the"):
        backup.restore(archive, target=restored)

    # --force replaces a database only when nothing else uses it,
    url = make_url(restored.database_url).set(drivername="postgresql")
    with (
        psycopg.connect(url.render_as_string(hide_password=False)),
        pytest.raises(backup.BackupError, match="1 other connection"),
    ):
        backup.restore(archive, force=True, target=restored)
    # and never one of a newer version of Syna.
    _query_commit(restored, "CREATE TABLE alembic_version (version_num varchar(32))")
    _query_commit(restored, "INSERT INTO alembic_version VALUES ('ffffffffffff')")
    with pytest.raises(backup.BackupError, match="schema newer than this version"):
        backup.restore(archive, force=True, target=restored)
    assert _count(restored, "SELECT count(*) FROM notes") == 0


def _query_commit(target: backup.Target, statement: str) -> None:
    url = make_url(target.database_url).set(drivername="postgresql")
    with psycopg.connect(url.render_as_string(hide_password=False), autocommit=True) as conn:
        conn.execute(statement)


def test_archives_that_are_not_backups_are_refused(restored: backup.Target, tmp_path: Path) -> None:
    junk = tmp_path / "junk.tar"
    junk.write_bytes(b"not an archive")
    with pytest.raises(backup.BackupError, match="not a readable Syna backup"):
        backup.restore(junk, target=restored)
    other = _archive(tmp_path / "other.tar", {"format": "zip"})
    with pytest.raises(backup.BackupError, match="not a Syna backup"):
        backup.restore(other, target=restored)
    unlisted = _archive(tmp_path / "unlisted.tar", _manifest())
    with tarfile.open(unlisted, "a") as tar:
        info = tarfile.TarInfo("blobs/extra")
        tar.addfile(info, io.BytesIO(b""))
    with pytest.raises(backup.BackupError, match="does not list: blobs/extra"):
        backup.verify(unlisted, restored)


def test_missing_or_old_client_tools_are_reported(
    restored: backup.Target, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    command.upgrade(backup.alembic_config(restored.database_url), "head")
    monkeypatch.setattr(shutil, "which", lambda name: None)
    with pytest.raises(backup.BackupError, match="pg_dump is not installed here"):
        backup.create(tmp_path, restored)

    def old_tool(self, tool, args, **kwargs):
        return subprocess.CompletedProcess(args, 0, stdout=f"{tool} (PostgreSQL) 15.4\n".encode())

    monkeypatch.setattr(backup._Tools, "_run", old_tool)
    with pytest.raises(backup.BackupError, match="pg_dump is version 15, older than the database"):
        backup.create(tmp_path, restored)
    assert list(tmp_path.iterdir()) == []


def test_an_interrupted_backup_leaves_nothing_that_looks_valid(
    restored: backup.Target, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    command.upgrade(backup.alembic_config(restored.database_url), "head")
    monkeypatch.setattr(backup._Tools, "require", lambda self, tool, major, of_what: major)
    monkeypatch.setattr(backup._Tools, "dump", lambda self, path, snapshot: path.write_bytes(b"x"))

    async def failing(*args) -> dict:
        raise OSError("No space left on device")

    monkeypatch.setattr(backup, "_add_blobs", failing)
    out = tmp_path / "out"
    out.mkdir()

    with pytest.raises(OSError, match="No space left"):
        backup.create(out / "syna.tar", restored)
    assert list(out.iterdir()) == []


def test_the_command_line_reports_problems_without_a_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["backup", "restore", str(tmp_path / "missing.tar")]) == 1
    assert "not a readable Syna backup" in capsys.readouterr().err
    assert cli.main(["backup", "verify", str(tmp_path / "missing.tar")]) == 1
    assert "not a readable Syna backup" in capsys.readouterr().err
    nowhere = tmp_path / "nowhere" / f"{uuid.uuid4()}.tar"
    assert cli.main(["backup", "create", "--output", str(nowhere)]) == 1
    assert "does not exist" in capsys.readouterr().err
