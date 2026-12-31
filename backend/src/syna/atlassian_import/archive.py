"""Reading a backup of Confluence or Jira without trusting it and without holding it in memory.

A backup is a ZIP, or the folder it was unpacked in, with one or two XML files of up to many
GB and an attachment for each file people uploaded: millions of them on an old site. The rules
of ``syna.imports.archive`` hold here too, for sizes it is not made for. Three pieces, and the
readers of both products use all of them:

* :class:`Index`, a SQLite file in a folder the caller gives. A reader puts there what it
  found and answers from it. It holds what the backup holds, restricted pages and addresses of
  people included: only its owner may read it, and the caller removes the folder at the end.
  An index that was finished for the same archive is used again, so work that stops and goes on
  hours later does not read the XML twice.

* :func:`open_archive`, the files of a ZIP or of a folder. The list of files goes to the index
  and not in memory. What is refused as a whole: something that is not a ZIP, more files or
  bytes than the limits, an XML file or an archive compressed suspiciously, files that share
  their bytes. What is left out with a reason
  (:meth:`Archive.skipped`): paths that leave the archive, symbolic links, entries under a
  password or in a compression nobody here reads. A file is only ever read, never written
  elsewhere: :meth:`Archive.open` gives a stream that stops at the size the archive declares and
  raises :class:`Damaged` when the bytes are not those it promises.

* :func:`elements`, the XML as a stream of small trees, one for each element at a given depth.
  Declarations are refused, so there is nothing to expand and nothing to fetch, and what an
  element takes in memory is counted, whatever it is made of. What a
  strict parser would stop at and real backups are full of is repaired on the way: control
  characters, halves of emoji, bytes that are not UTF-8, a declaration of XML 1.1.

The usual shape of a reader::

    index = Index.of(index_dir, "jira", SCHEMA, fingerprint(source))
    archive = None
    try:
        archive = open_archive(source, index, limits)
        if not index.complete:
            with archive.open(archive.find("entities.xml")) as xml:
                for element in elements(xml):  # the children of the root
                    index.add("issue", (element.get("id"), element.get("summary")))
            index.script("CREATE INDEX ...")
            index.finish()
    except BaseException:
        index.close()  # removes what is not finished
        if archive is not None:
            archive.close()
        raise

Everything is blocking: call it in a thread. An index and an archive may be used from several
threads, one call at a time each.
"""

import codecs
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import stat
import struct
import threading
import zlib
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from sys import getsizeof
from typing import IO, Any
from xml.parsers import expat

from syna.imports.archive import MAX_PATH_LENGTH, ArchiveRejected, Issue, Limits, safe_path

__all__ = [
    "KEPT_FREE",
    "LIMITS",
    "Archive",
    "ArchiveRejected",
    "Damaged",
    "Element",
    "Index",
    "Issue",
    "Limits",
    "Source",
    "elements",
    "fingerprint",
    "no_room",
    "open_archive",
    "text_of",
]

# A path on the server, or an open file that can seek (an upload).
type Source = str | os.PathLike[str] | IO[bytes]
# Told how many bytes of how many are read; what it raises stops the reading.
type Progress = Callable[[int, int], None]

# For a caller that has no limits of its own, as the analyser an admin runs by hand.
LIMITS = Limits(max_files=10_000_000, max_unpacked_bytes=2 * 2**40)

# An XML file larger than the first that unpacks to more than RATIO times its size is refused.
# The XML of real backups takes from 4 to 43 times its compressed size.
_XML_RATIO = (2**20, 200)
# Images and logs of one colour compress far better than text, and are real: only what no file
# of a person looks like is refused.
_FILE_RATIO = (256 * 2**20, 500)
# All of it together: over three times the XML that shrinks most, and the files people attach
# hardly shrink at all.
_WHOLE_RATIO = (2**30, 150)
# No disk is filled to its end: what else is on it, often the database, has to go on.
KEPT_FREE = 2**30
# The list of files of an archive may take this many bytes per file, on average.
_RECORD_MAX_BYTES = 1024
_READ = 1 << 20
_JUNK_NAMES = frozenset({".DS_Store", "Thumbs.db", "desktop.ini"})


class Damaged(OSError):
    """A file of the archive cannot be read, or is not what the archive says."""


def _not_zip() -> ArchiveRejected:
    return ArchiveRejected("import.archive_not_zip", "This file is not a ZIP archive")


def _suspect() -> ArchiveRejected:
    return ArchiveRejected(
        "import.archive_suspicious",
        "The archive is compressed suspiciously (it may be a ZIP bomb): it was not opened",
    )


def no_room(size: int, free: int) -> ArchiveRejected:
    """``size``: what was still to be written, 0 when nobody knows."""
    return ArchiveRejected(
        "atlassian_import.no_room",
        "There is not enough room on the disk of the server for what the backup holds",
        needed_mb=(size + KEPT_FREE) // 2**20,
        free_mb=free // 2**20,
    )


# --- The index --------------------------------------------------------------

_INDEX_SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT) WITHOUT ROWID;
CREATE TABLE file (
    path TEXT PRIMARY KEY, size INTEGER NOT NULL,
    -- Of a ZIP: where its header is, its compressed size, how it is compressed, its checksum.
    start INTEGER, packed INTEGER, method INTEGER, crc INTEGER,
    -- Of a folder: the name as the disk has it, when it is not text.
    raw BLOB
) WITHOUT ROWID;
CREATE TABLE skipped (path TEXT NOT NULL, reason TEXT NOT NULL);
"""
# How many rows wait before they are written, over all tables, and how much text of theirs.
_ROWS_AT_ONCE = 20_000
_TEXT_AT_ONCE = 32 * 2**20
_FETCH = 500


class Index:
    """A SQLite file for what a reader found in one archive.

    ``schema`` is the SQL that makes the tables of the reader; the tables ``meta``, ``file`` and
    ``skipped`` are of this module. Indexes on the tables are faster made after the rows are in:
    run them with :meth:`script` before :meth:`finish`.
    """

    def __init__(self, path: Path, schema: str, identity: str) -> None:
        self.path = path
        self.complete = False
        self._lock = threading.RLock()
        self._waiting: dict[str, list[tuple[Any, ...]]] = {}
        self._count = 0
        self._weight = 0
        self._closed = False
        # A new version of the reader writes another schema: what an old one left is not used.
        self._identity = hashlib.sha256(
            f"{identity}\0{_INDEX_SCHEMA}\0{schema}".encode()
        ).hexdigest()
        if path.exists() and self._reuse():
            return
        self._remove()
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        self._db = self._connect(f"{path.absolute().as_uri()}?mode=rw")
        # Until it is finished it is worth nothing: no journal to go back with.
        for pragma in ("journal_mode=OFF", "synchronous=OFF", "cache_size=-65536"):
            self._db.execute(f"PRAGMA {pragma}")
        self._db.executescript(_INDEX_SCHEMA + schema)
        self._db.execute("BEGIN")

    @classmethod
    def of(
        cls, directory: str | os.PathLike[str], name: str, schema: str, identity: str
    ) -> "Index":
        """The index of the archive with this :func:`fingerprint`: the finished one that is in
        ``directory`` (``complete`` is true), or a new empty one in its place."""
        return cls(Path(directory) / f"{name}.sqlite", schema, identity)

    @staticmethod
    def _connect(uri: str) -> sqlite3.Connection:
        # ``isolation_level=None``: transactions are only those written here.
        return sqlite3.connect(uri, uri=True, check_same_thread=False, isolation_level=None)

    def _reuse(self) -> bool:
        db = None
        try:
            db = self._connect(f"{self.path.absolute().as_uri()}?mode=ro")
            row = db.execute("SELECT value FROM meta WHERE key = 'complete'").fetchone()
        except sqlite3.Error:
            row = None
        if row is None or row[0] != self._identity:
            if db is not None:
                db.close()
            return False
        self._db, self.complete = db, True
        return True

    def _remove(self) -> None:
        for suffix in ("", "-journal", "-wal", "-shm"):
            Path(f"{self.path}{suffix}").unlink(missing_ok=True)

    def add(self, table: str, row: tuple[Any, ...]) -> None:
        """Adds a row, with a value for each column. One whose key is there already is left out:
        the first wins."""
        rows = self._waiting.get(table)
        if rows is None:
            rows = self._waiting[table] = []
        rows.append(row)
        self._count += 1
        for value in row:
            if value.__class__ is str:
                self._weight += len(value)
        if self._count >= _ROWS_AT_ONCE or self._weight >= _TEXT_AT_ONCE:
            self.flush()
            free = shutil.disk_usage(self.path.parent).free
            if free < KEPT_FREE:
                raise no_room(0, free)

    def flush(self) -> None:
        with self._lock:
            for table, rows in self._waiting.items():
                if rows:
                    marks = ",".join("?" * len(rows[0]))
                    self._db.executemany(f"INSERT OR IGNORE INTO {table} VALUES ({marks})", rows)
                    rows.clear()
            self._count = self._weight = 0

    def run(self, sql: str, params: Iterable[Any] | dict[str, Any] = ()) -> int:
        """Runs a statement that changes rows; how many it changed."""
        with self._lock:
            self.flush()
            return self._db.execute(sql, params).rowcount

    def run_many(self, sql: str, rows: Iterable[tuple[Any, ...]]) -> None:
        """Runs a statement that changes rows once for each of these."""
        with self._lock:
            self.flush()
            self._db.executemany(sql, rows)

    def script(self, sql: str) -> None:
        """Runs several statements, none with a ``;`` inside, such as those that make indexes."""
        for statement in sql.split(";"):
            if statement.strip():
                self.run(statement)

    def rows(self, sql: str, params: Iterable[Any] | dict[str, Any] = ()) -> Iterator[tuple]:
        """The rows of a query, some at a time: other queries may run in between."""
        with self._lock:
            self.flush()
            cursor = self._db.execute(sql, params)
            batch = cursor.fetchmany(_FETCH)
        try:
            while batch:
                yield from batch
                with self._lock:
                    batch = cursor.fetchmany(_FETCH)
        finally:
            # An open query would keep the file busy for the writes of others.
            with self._lock:
                cursor.close()

    def one(self, sql: str, params: Iterable[Any] | dict[str, Any] = ()) -> tuple | None:
        """The first row of a query."""
        with self._lock:
            self.flush()
            return self._db.execute(sql, params).fetchone()

    def set(self, key: str, value: Any) -> None:
        """Keeps a value that JSON can write."""
        self.run("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, json.dumps(value)))

    def get(self, key: str, default: Any = None) -> Any:
        row = self.one("SELECT value FROM meta WHERE key = ?", (key,))
        return default if row is None else json.loads(row[0])

    def finish(self) -> None:
        """Everything is in: from here on the index is only read, also by a later run."""
        with self._lock:
            self.flush()
            self._db.execute("ANALYZE")
            self._db.execute(
                "INSERT OR REPLACE INTO meta VALUES ('complete', ?)", (self._identity,)
            )
            self._db.execute("COMMIT")
            self._db.close()
            fd = os.open(self.path, os.O_RDWR)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
            if not self._reuse():  # pragma: no cover: only when someone else removes it.
                raise Damaged("The index of the backup is gone")

    def close(self) -> None:
        """An index that was not finished is removed: nobody could use it."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._db.close()
            if not self.complete:
                self._remove()


# --- The files --------------------------------------------------------------

_LOCAL = struct.Struct("<4s5H3I2H")
_CENTRAL = struct.Struct("<4s6H3I5H2I")
_END = struct.Struct("<4s4H2IH")
_ZIP64_LOCATOR = struct.Struct("<4sIQI")
_ZIP64_END = struct.Struct("<4sQ2H2I4Q")
_STORED, _DEFLATED = 0, 8


class _File:
    """The archive itself, read at a position: several entries may be open at once."""

    def __init__(self, handle: IO[bytes], *, own: bool) -> None:
        self.handle = handle
        self.own = own
        self.lock = threading.Lock()
        self.size = handle.seek(0, io.SEEK_END)

    def read(self, start: int, size: int) -> bytes:
        with self.lock:
            self.handle.seek(start)
            return self.handle.read(size)

    def close(self) -> None:
        if self.own:
            self.handle.close()


@dataclass(frozen=True, slots=True)
class _Directory:
    """Where the list of files of a ZIP is."""

    records: int
    start: int
    size: int
    # What stands before the archive in the file; its offsets do not count it.
    before: int


def _directory(file: _File) -> _Directory:
    tail_size = min(file.size, _END.size + 0xFFFF + _ZIP64_LOCATOR.size)
    base = file.size - tail_size
    tail = file.read(base, tail_size)
    at = tail.rfind(b"PK\x05\x06")
    if at < 0 or len(tail) - at < _END.size:
        raise _not_zip()
    _, disk, first_disk, _, records, size, start, _ = _END.unpack_from(tail, at)
    end = base + at
    locator = at - _ZIP64_LOCATOR.size
    if locator >= 0 and tail[locator : locator + 4] == b"PK\x06\x07":
        _, disk, where, _ = _ZIP64_LOCATOR.unpack_from(tail, locator)
        # Where it says, or right before the locator when something stands before the archive.
        for position in (where, base + locator - _ZIP64_END.size):
            data = file.read(position, _ZIP64_END.size) if 0 <= position < file.size else b""
            if len(data) == _ZIP64_END.size and data.startswith(b"PK\x06\x06"):
                *_, first_disk, _, records, size, start = _ZIP64_END.unpack(data)
                end = position
                break
        else:
            raise _not_zip()
    before = end - size - start
    if disk or first_disk or before < 0:
        # One of several parts, or a file that was cut.
        raise ArchiveRejected(
            "atlassian_import.archive_incomplete",
            "The archive is one of several parts, or it was cut: a part of it is missing",
        )
    return _Directory(records, start + before, size, before)


def _entry_name(raw: bytes, flags: int) -> str:
    # Old versions of Java write UTF-8 without saying so.
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("utf-8", "replace") if flags & 0x800 else raw.decode("cp437")


def _records(file: _File, directory: _Directory) -> Iterator[tuple[str, tuple[int, ...]]]:
    """The entries of a ZIP: name, and (flags, method, crc, packed, size, mode, start)."""
    data, at, position = b"", 0, directory.start
    end = directory.start + directory.size

    def need(size: int) -> bool:
        nonlocal data, at, position
        if len(data) - at < size:
            more = file.read(position, min(max(_READ, size), end - position))
            position += len(more)
            data, at = data[at:] + more, 0
        return len(data) - at >= size

    for _ in range(directory.records):
        if not need(_CENTRAL.size) or data[at : at + 4] != b"PK\x01\x02":
            raise _not_zip()
        fields = _CENTRAL.unpack_from(data, at)
        _, made_by, _, flags, method, _, _, crc, packed, size = fields[:10]
        name_size, extra_size, note_size, disk, _, attributes, start = fields[10:]
        length = _CENTRAL.size + name_size + extra_size + note_size
        if not need(length):
            raise _not_zip()
        at_name = at + _CENTRAL.size
        name = _entry_name(data[at_name : at_name + name_size], flags)
        extra = data[at_name + name_size : at_name + name_size + extra_size]
        if 0xFFFFFFFF in (packed, size, start) or disk == 0xFFFF:
            size, packed, start = _zip64(extra, size, packed, start)
        mode = attributes >> 16 if made_by >> 8 == 3 else 0
        at += length
        yield name, (flags, method, crc, packed, size, mode, start + directory.before)


def _zip64(extra: bytes, *values: int) -> list[int]:
    """The sizes and the position of an entry, from the extra field when they do not fit."""
    result = list(values)
    at = 0
    while at + 4 <= len(extra):
        kind, size = struct.unpack_from("<HH", extra, at)
        if kind == 1:
            field = extra[at + 4 : at + 4 + size]
            numbers = iter(struct.unpack_from(f"<{len(field) // 8}Q", field))
            try:
                return [next(numbers) if value == 0xFFFFFFFF else value for value in result]
            except StopIteration:
                raise _not_zip() from None
        at += 4 + size
    return result


class _Entry(io.RawIOBase):
    """One file of a ZIP, unpacked while it is read, and checked."""

    def __init__(self, file: _File, start: int, packed: int, size: int, method: int, crc: int):
        header = file.read(start, _LOCAL.size)
        if len(header) < _LOCAL.size or not header.startswith(b"PK\x03\x04"):
            raise Damaged("The file is not where the archive says")
        *_, name_size, extra_size = _LOCAL.unpack(header)
        self._file = file
        self._at = start + _LOCAL.size + name_size + extra_size
        self._packed, self._left, self._promised = packed, size, crc
        self._crc = 0
        self._unpack = zlib.decompressobj(-15) if method == _DEFLATED else None

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        if not self._left or not len(buffer):
            return 0
        want = min(len(buffer), self._left)
        data = self._stored(want) if self._unpack is None else self._inflated(want)
        if not data:
            raise Damaged("The file ends before its size")
        self._left -= len(data)
        self._crc = zlib.crc32(data, self._crc)
        if not self._left and self._crc != self._promised:
            raise Damaged("The file is damaged: its checksum is not the one in the archive")
        buffer[: len(data)] = data
        return len(data)

    def _take(self, size: int) -> bytes:
        data = self._file.read(self._at, min(size, self._packed))
        self._at += len(data)
        self._packed -= len(data)
        return data

    def _stored(self, want: int) -> bytes:
        return self._take(want)

    def _inflated(self, want: int) -> bytes:
        unpack = self._unpack
        try:
            # At most ``want`` bytes come out, whatever the entry unpacks to.
            data = unpack.decompress(unpack.unconsumed_tail, want)
            while not data and not unpack.eof:
                more = self._take(1 << 16)
                if not more:
                    break
                data = unpack.decompress(more, want)
        except zlib.error as exc:
            raise Damaged("The file is damaged") from exc
        return data


class Archive:
    """The files of a backup. Paths are relative, with ``/``."""

    def __init__(self, index: Index, file: _File | None, folder: Path | None) -> None:
        self._index = index
        self._file = file
        self._folder = folder

    def find(self, name: str) -> str | None:
        """The path of the file with this name, in the root or in the folder nearest to it: a
        backup zipped again by hand sits in a folder."""
        if self.size(name) is not None:
            return name
        row = self._index.one(
            "SELECT path FROM file WHERE substr(path, -?) = ?"
            " ORDER BY length(path) - length(replace(path, '/', '')), path LIMIT 1",
            (len(name) + 1, f"/{name}"),
        )
        return row[0] if row else None

    def size(self, path: str) -> int | None:
        """The size of a file, or None when it is not in the archive."""
        row = self._index.one("SELECT size FROM file WHERE path = ?", (path,))
        return row[0] if row else None

    def paths(self, prefix: str = "") -> Iterator[tuple[str, int]]:
        """Path and size of the files under a prefix, in order."""
        return self._index.rows(
            "SELECT path, size FROM file WHERE path >= ? AND path < ? ORDER BY path",
            (prefix, prefix + "\U0010ffff"),
        )

    def skipped(self) -> Iterator[Issue]:
        """What was left out, and why: ``unsafe_path``, ``path_too_long``, ``symbolic_link``,
        ``password``, ``compression`` (of a kind not read here), ``suspicious`` or
        ``same_path``."""
        for path, reason in self._index.rows("SELECT path, reason FROM skipped"):
            yield Issue(path, reason)

    def open(self, path: str) -> IO[bytes]:
        """A stream of a file. ``FileNotFoundError`` when it is not in the archive,
        :class:`Damaged` here or later when it cannot be read."""
        row = self._index.one(
            "SELECT size, start, packed, method, crc, raw FROM file WHERE path = ?", (path,)
        )
        if row is None:
            raise FileNotFoundError(path)
        size, start, packed, method, crc, raw = row
        if self._file is not None:
            return io.BufferedReader(_Entry(self._file, start, packed, size, method, crc), 1 << 16)
        name = os.fsdecode(raw) if raw is not None else path
        # Something else may have taken its place since it was listed.
        fd = None
        try:
            fd = os.open(self._folder / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise Damaged("Not a file")
            return os.fdopen(fd, "rb")
        except OSError as exc:
            if fd is not None:
                os.close(fd)
            raise Damaged("The file cannot be read") from exc

    def close(self) -> None:
        if self._file is not None:
            self._file.close()


class _Budget:
    def __init__(self, limits: Limits) -> None:
        self.limits = limits
        self.files = 0
        self.bytes = 0
        self.packed = 0

    def expect(self, records: int, size: int) -> None:
        """Before the list is read: what the archive declares."""
        if records > self.limits.max_files:
            raise self._too_many()
        if size > max(records, 1) * (_RECORD_MAX_BYTES + _CENTRAL.size):
            raise ArchiveRejected(
                "import.archive_index_too_large",
                "The list of files is too large for the number of files",
            )

    def _too_many(self) -> ArchiveRejected:
        return ArchiveRejected(
            "import.archive_too_many_files",
            f"The archive holds more than {self.limits.max_files} files",
            max_files=self.limits.max_files,
        )

    def take(self, size: int) -> None:
        self.files += 1
        self.bytes += size
        if self.files > self.limits.max_files:
            raise self._too_many()
        if self.bytes > self.limits.max_unpacked_bytes:
            limit = self.limits.max_unpacked_bytes // 2**20
            raise ArchiveRejected(
                "import.archive_too_large",
                f"The archive unpacks to more than {limit} MB",
                limit_mb=limit,
            )


def _suspicious(size: int, packed: int, limit: tuple[int, int]) -> bool:
    least, ratio = limit
    return size > least and size > ratio * max(packed, 1)


# Entries that share their bytes unpack to much more than an archive of that size could hold,
# each with a ratio that looks right. No program that writes a backup makes them. The header of
# an entry takes its name too: what is certain of where it ends is enough to tell.
_OVERLAPPING = f"""
SELECT 1 FROM (
    SELECT start, packed, lead(start) OVER (ORDER BY start) AS next FROM file
) WHERE start + {_LOCAL.size} + packed > next LIMIT 1
"""


def _is_junk(path: str) -> bool:
    return path.startswith("__MACOSX/") or path.rpartition("/")[2] in _JUNK_NAMES


def _list_zip(file: _File, index: Index, limits: Limits) -> None:
    directory = _directory(file)
    budget = _Budget(limits)
    budget.expect(directory.records, directory.size)
    added = 0
    for name, (flags, method, crc, packed, size, mode, start) in _records(file, directory):
        # Folders count too: each has cost a record.
        budget.take(size)
        budget.packed += packed
        if start + _LOCAL.size + packed > directory.start or budget.packed > file.size:
            raise _suspect()
        name = name.replace("\\", "/")
        if name.endswith("/") or _is_junk(name):
            continue
        path = safe_path(name)
        reason = None
        if len(name) > MAX_PATH_LENGTH:
            reason, name = "path_too_long", name[:200]
        elif path is None or "\0" in path:
            reason = "unsafe_path"
        elif stat.S_ISLNK(mode):
            reason = "symbolic_link"
        elif flags & 0x1:
            reason = "password"
        elif method not in (_STORED, _DEFLATED):
            reason = "compression"
        elif path.lower().endswith(".xml"):
            if _suspicious(size, packed, _XML_RATIO):
                raise _suspect()
        elif _suspicious(size, packed, _FILE_RATIO):
            reason = "suspicious"
        if reason is not None:
            index.add("skipped", (text_of(name), reason))
        else:
            index.add("file", (path, size, start, packed, method, crc, None))
            added += 1
    if _suspicious(budget.bytes, budget.packed, _WHOLE_RATIO) or index.one(_OVERLAPPING):
        raise _suspect()
    # The first of two files with the same path is kept. Rare enough to look for them after.
    if index.one("SELECT count(*) FROM file") != (added,):
        for name, (*_, start) in _records(file, directory):
            path = safe_path(name) if not name.endswith("/") else None
            kept = index.one("SELECT start FROM file WHERE path = ?", (path,))
            if kept is not None and kept != (start,):
                index.add("skipped", (path, "same_path"))


def _list_folder(folder: Path, index: Index, limits: Limits) -> None:
    budget = _Budget(limits)
    waiting = [""]
    added = 0
    while waiting:
        parent = waiting.pop()
        with os.scandir(folder / parent) as entries:
            for entry in entries:
                name = f"{parent}/{entry.name}" if parent else entry.name
                path = text_of(name)
                if entry.is_symlink():
                    index.add("skipped", (path, "symbolic_link"))
                elif entry.is_dir(follow_symlinks=False):
                    budget.take(0)
                    waiting.append(name)
                elif not entry.is_file(follow_symlinks=False) or _is_junk(name):
                    continue
                elif len(name) > MAX_PATH_LENGTH:
                    index.add("skipped", (path[:200], "path_too_long"))
                else:
                    size = entry.stat(follow_symlinks=False).st_size
                    budget.take(size)
                    raw = os.fsencode(name) if path != name else None
                    index.add("file", (path, size, None, None, None, None, raw))
                    added += 1
    # Two names that differ only in what is not text.
    same = added - index.one("SELECT count(*) FROM file")[0]
    for _ in range(same):
        index.add("skipped", ("", "same_path"))


def _is_folder(source: Source) -> bool:
    return isinstance(source, str | os.PathLike) and os.path.isdir(source)


def _file(source: Source) -> _File:
    if isinstance(source, str | os.PathLike):
        try:
            return _File(open(source, "rb"), own=True)
        except FileNotFoundError:
            raise
        except OSError:
            raise _not_zip() from None
    return _File(source, own=False)


def fingerprint(source: Source) -> str:
    """Tells an archive from another, without reading all of it: from the list of files of a ZIP,
    which has the checksum of each, or from the names, sizes and times in the root of a folder.
    ``ArchiveRejected`` when it is neither."""
    digest = hashlib.sha256()
    if _is_folder(source):
        folder = Path(source).resolve()
        digest.update(os.fsencode(folder))
        for child in sorted(folder.iterdir()):
            info = child.lstat()
            digest.update(
                b"\0%s\0%d\0%d" % (os.fsencode(child.name), info.st_size, info.st_mtime_ns)
            )
        return digest.hexdigest()
    file = _file(source)
    try:
        directory = _directory(file)
        digest.update(b"%d" % file.size)
        at, left = directory.start, directory.size
        while left > 0:
            data = file.read(at, min(_READ, left))
            if not data:
                break
            digest.update(data)
            at, left = at + len(data), left - len(data)
    finally:
        file.close()
    return digest.hexdigest()


def open_archive(source: Source, index: Index, limits: Limits = LIMITS) -> Archive:
    """The files of a ZIP or of a folder; :class:`ArchiveRejected` when it cannot be used at all.

    A file given open stays open, and is the caller's to close; one given by its path is closed
    with the archive. Of an index that is ``complete`` the list is not read again.
    """
    if _is_folder(source):
        folder = Path(source).resolve()
        if not index.complete:
            _list_folder(folder, index, limits)
        return Archive(index, None, folder)
    file = _file(source)
    if not index.complete:
        try:
            _list_zip(file, index, limits)
        except BaseException:
            file.close()
            raise
    return Archive(index, file, None)


# --- The XML ----------------------------------------------------------------

# Text of one element: beyond this the rest is dropped and the element is marked ``cut``.
MAX_TEXT = 64 * 2**20
# What a tree may take in memory with all that is in it, and what those read in one go may.
MAX_MEMORY = 2**29
# How deep elements may stand in each other.
MAX_DEPTH = 100
# A tag or a comment is kept whole by the parser until it ends: how long it may be, and how many
# ``=`` it may hold, which are its attributes and those in their values.
MAX_TAG = 64 * 2**20
MAX_ATTRIBUTES = 1_000_000
# The parser keeps every name it met to the end: what all of them may take. A backup has a few
# thousand, whatever its size.
MAX_NAMES = 64 * 2**20

# What an element takes besides its attributes and its text, and a name besides its letters.
_ELEMENT_BYTES = 170
_NAME_BYTES = 200

_CDATA_START, _CDATA_END = b"<![CDATA[", b"]]>"
# Forbidden in XML 1.0. A vertical tab and a form feed parted words: they become a space.
_TO_SPACE = bytes.maketrans(b"\x0b\x0c", b"  ")
_CONTROLS = bytes(c for c in range(32) if c not in b"\t\n\r\x0b\x0c")
_REFERENCE = re.compile(rb"&#(x[0-9A-Fa-f]{1,8}|[0-9]{1,10});")
# The first half of a character that was written as two numbers.
_HALF = rb"&#(?:55(?:29[6-9]|[3-9]\d\d)|56(?:[0-2]\d\d|31\d)|[xX][dD][89abAB][0-9a-fA-F]{2});"
# At the end of a piece, what may go on in the next one: the start of a CDATA or its end, a
# number, half of a character.
_OPEN_END = re.compile(
    rb"(?:<(?:!(?:\[(?:C(?:D(?:A(?:TA?)?)?)?)?)?)?|\]\]?"
    rb"|(?:%b)?&(?:#x?[0-9A-Fa-f]{0,10})?|%b)\Z" % (_HALF, _HALF)
)
# The declaration, when there is one, ends before this.
_HEAD = 1024
_DECLARATION = re.compile(rb"\s*<\?xml\s[^>]*?\?>", re.DOTALL)
_ENCODING = re.compile(rb"encoding\s*=\s*[\"']([A-Za-z0-9._-]+)[\"']")
_NOT_CHARACTERS = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def text_of(value: str) -> str:
    """The same text, without what neither UTF-8 nor the database can store."""
    if value.isascii() and value.isprintable():
        return value
    if _NOT_CHARACTERS.search(value) is None:
        return value
    # Two halves of a character that were written apart come together here.
    value = value.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
    value = value.translate({0x0B: " ", 0x0C: " "})
    return _NOT_CHARACTERS.sub("", value)


def _wrong_bytes(error: UnicodeError) -> tuple[str, int]:
    """Half a character written on its own, as old Java does, is kept to find its other half;
    any other wrong byte becomes the replacement character."""
    if not isinstance(error, UnicodeDecodeError):
        raise error
    three = error.object[error.start : error.start + 3]
    if len(three) == 3 and three[0] == 0xED and 0xA0 <= three[1] <= 0xBF and three[2] >> 6 == 2:
        return chr(0xD000 | (three[1] & 0x3F) << 6 | three[2] & 0x3F), error.start + 3
    return "\ufffd", error.end


codecs.register_error("syna.atlassian", _wrong_bytes)


class _Cleaner:
    """Makes the bytes of a backup XML 1.0 in UTF-8, a piece at a time.

    A piece that is right already costs a few searches at the speed of memory; only one that is
    not is taken apart."""

    def __init__(self) -> None:
        self._rest = b""
        self._in_cdata = False
        self._decoder: codecs.IncrementalDecoder | None = None
        self._started = False

    def feed(self, data: bytes, *, last: bool = False) -> bytes:
        if not self._started:
            data, self._rest = self._rest + data, b""
            if len(data) < _HEAD and not last:
                # Too little to have the whole declaration.
                self._rest = data
                return b""
            self._started = True
            data = self._declared(self._marked(data))
        elif self._decoder is not None:
            data = self._decoded(data, last)
        data = self._rest + data.translate(_TO_SPACE, _CONTROLS)
        self._rest = b""
        if not last:
            data = self._hold(data)
        try:
            data.decode("utf-8")
            wrong = b"\xef\xbf\xbe" in data or b"\xef\xbf\xbf" in data
        except UnicodeDecodeError:
            wrong = True
        if wrong:
            text = data.decode("utf-8", "syna.atlassian")
            text = text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
            data = text.replace("\ufffe", "").replace("\uffff", "").encode()
        return self._references(data)

    def _decoded(self, data: bytes, last: bool = False) -> bytes:
        return self._decoder.decode(data, last).encode("utf-8", "surrogatepass")

    def _marked(self, data: bytes) -> bytes:
        """The start of the file without its byte order mark, which says the encoding."""
        for mark, encoding in (
            (codecs.BOM_UTF16_LE, "utf-16-le"),
            (codecs.BOM_UTF16_BE, "utf-16-be"),
        ):
            if data.startswith(mark):
                self._decoder = codecs.getincrementaldecoder(encoding)("replace")
                return self._decoded(data[len(mark) :])
        return data.removeprefix(codecs.BOM_UTF8)

    def _declared(self, data: bytes) -> bytes:
        """The start of the file without its declaration: the version and the encoding it says
        do not hold for what comes out of here."""
        match = _DECLARATION.match(data)
        if match is None:
            return data
        data = data[match.end() :]
        named = _ENCODING.search(match[0])
        name = named[1].decode().lower() if named else "utf-8"
        if (
            self._decoder is None
            and name not in ("utf-8", "utf8", "us-ascii", "ascii")
            and _is_encoding(name)
        ):
            self._decoder = codecs.getincrementaldecoder(name)("replace")
            return self._decoded(data)
        return data

    def _hold(self, data: bytes) -> bytes:
        """Keeps for the next piece an end that may be the start of something."""
        cut = len(data)
        # Up to the start of the last character: bytes 10xxxxxx go on from the one before.
        for back in range(1, min(4, len(data)) + 1):
            byte = data[-back]
            if byte < 0x80:
                break
            if byte >= 0xC0:
                cut = len(data) - back
                break
        tail = max(cut - 32, 0)
        if match := _OPEN_END.search(data[tail:cut]):
            cut = tail + match.start()
        # Half of a character written on its own waits for the other half.
        if cut >= 3 and data[cut - 3] == 0xED and 0xA0 <= data[cut - 2] <= 0xAF:
            cut -= 3
        self._rest = data[cut:]
        return data[:cut]

    def _references(self, data: bytes) -> bytes:
        """Repairs what is written as a number and is not a character, outside CDATA: there it
        is text, and stays as it is."""
        was_in = self._in_cdata
        start, end = data.rfind(_CDATA_START), data.rfind(_CDATA_END)
        if start != end:
            self._in_cdata = start > end
        if b"&#" not in data:
            return data
        parts = []
        at = 0
        while at < len(data):
            if was_in:
                stop = data.find(_CDATA_END, at)
                stop = len(data) if stop < 0 else stop + len(_CDATA_END)
                parts.append(data[at:stop])
            else:
                stop = data.find(_CDATA_START, at)
                stop = len(data) if stop < 0 else stop + len(_CDATA_START)
                parts.append(_repair(data[at:stop]))
            at, was_in = stop, not was_in
        return b"".join(parts)


def _is_encoding(name: str) -> bool:
    """Whether a file may be in it. Python has others by a name too, for what is packed and for
    what is written with escapes. The declaration was read as ASCII, so that is itself in it."""
    letters = bytes(range(128)).replace(b"\\", b"") + rb" \u0041 .xn--bcher-kva."
    try:
        return letters.decode(name) == letters.decode("ascii")
    except (LookupError, ValueError):
        return False


def _repair(data: bytes) -> bytes:
    if b"&#" not in data:
        return data
    half = 0
    parts = []
    at = 0
    for match in _REFERENCE.finditer(data):
        code = int(match[1][1:], 16) if match[1][:1] == b"x" else int(match[1])
        between = data[at : match.start()]
        if half and between:
            parts.append("\ufffd".encode())
            half = 0
        parts.append(between)
        at = match.end()
        if 0xDC00 <= code <= 0xDFFF and half:
            parts.append(b"&#%d;" % (0x10000 + ((half - 0xD800) << 10) + code - 0xDC00))
            half = 0
            continue
        if half:
            parts.append("\ufffd".encode())
            half = 0
        if 0xD800 <= code <= 0xDBFF:
            half = code
        elif code in (0x0B, 0x0C):
            parts.append(b" ")
        elif 0xDC00 <= code <= 0xDFFF or code > 0x10FFFF:
            parts.append("\ufffd".encode())
        elif code in (9, 10, 13) or (code >= 32 and code not in (0xFFFE, 0xFFFF)):
            parts.append(match[0])
    if half:
        parts.append("\ufffd".encode())
    parts.append(data[at:])
    return b"".join(parts)


class Element:
    """An element with what is in it.

    ``text`` is what stands directly in the element: None when there is nothing, "" when the
    file has an empty CDATA there, which is how a backup tells an empty text from no value.
    When there is CDATA, the white space around it is not part of the text.
    """

    __slots__ = ("attributes", "children", "cut", "inside", "name", "text")

    def __init__(self, name: str, attributes: dict[str, str]) -> None:
        self.name = name
        self.attributes = attributes
        self.children: list[Element] = []
        self.text: str | None = None
        # The text was longer than the limit, and its end is missing.
        self.cut = False
        # Of the elements :func:`elements` gives: those around, from the root, without content.
        self.inside: tuple[Element, ...] = ()

    def get(self, name: str, default: str | None = None) -> str | None:
        """An attribute."""
        return self.attributes.get(name, default)

    def child(self, name: str) -> "Element | None":
        """The first element with this name directly inside."""
        for child in self.children:
            if child.name == name:
                return child
        return None

    def text_in(self, name: str) -> str | None:
        """The text of the first element with this name directly inside."""
        child = self.child(name)
        return None if child is None else child.text

    def __repr__(self) -> str:
        return f"<{self.name} {self.attributes} children={len(self.children)}>"


# Asked of an element before what is in it is read: its name, its attributes, and what is around.
type Skim = Callable[[str, dict[str, str], tuple[Element, ...]], bool]


class _Trees:
    """Builds the elements at ``depth`` out of the events of the parser."""

    def __init__(self, depth: int, skim: Skim | None) -> None:
        self.depth = depth
        self.skim = skim
        # Every name the parser met, in the order it met them: it is the one that fills it.
        self.names: dict[str, str] = {}
        self.known = 0
        self.spelled = 0
        self.done: list[Element] = []
        self.around: list[Element] = []
        self.level = 0
        # The open elements of the tree being built, and the text of each.
        self.open: list[Element] = []
        self.texts: list[list[str] | None] = []
        # What the tree takes, and what those before it that nobody took yet do.
        self.weight = 0
        self.held = 0
        # The length of the last text.
        self.length = 0
        self.skipping = False

    def start(self, name: str, attributes: dict[str, str]) -> None:
        level = self.level
        self.level = level + 1
        # Also in what is skipped: the parser remembers every tag that is open.
        if level > MAX_DEPTH:
            raise _too_complex()
        if len(self.names) != self.known:
            self.learn()
        if level > self.depth:
            if self.skipping:
                return
            element = Element(name, attributes)
            self.open[-1].children.append(element)
        elif level == self.depth:
            element = Element(name, attributes)
            element.inside = tuple(self.around)
            self.weight = 0
            if self.skim is not None and self.skim(name, attributes, element.inside):
                self.skipping = True
        else:
            self.around.append(Element(name, attributes))
            # The elements inside keep it.
            self.held += _weight_of(attributes)
            return
        self.weigh(_weight_of(attributes))
        self.open.append(element)
        self.texts.append(None)
        self.length = 0

    def weigh(self, size: int) -> None:
        self.weight += size
        if self.weight + self.held > MAX_MEMORY:
            raise _too_complex()

    def learn(self) -> None:
        new = len(self.names) - self.known
        self.known += new
        self.spelled += new * _NAME_BYTES + sum(map(len, islice(reversed(self.names), new)))
        if self.spelled > MAX_NAMES:
            raise _too_complex()

    def end(self, name: str) -> None:
        self.level -= 1
        level = self.level
        if level < self.depth:
            self.around.pop()
            return
        if self.skipping and level > self.depth:
            return
        element = self.open.pop()
        parts = self.texts.pop()
        if parts is not None:
            if isinstance(parts, _Cdata):
                parts.join_after()
            element.text = "".join(parts)
            # One character of those that take four bytes makes all the others take as many.
            if (wider := getsizeof(element.text) - len(element.text)) > 100:
                self.weigh(wider)
        if level == self.depth:
            self.skipping = False
            self.held += self.weight
            self.weight = 0
            self.done.append(element)

    def characters(self, data: str) -> None:
        if not self.open or self.skipping:
            return
        parts = self.texts[-1]
        # White space between elements is not text.
        if parts is None and data.isspace():
            return
        self.length += len(data)
        if self.length > MAX_TEXT:
            self.open[-1].cut = True
            return
        self.weigh(getsizeof(data))
        if parts is None:
            self.texts[-1] = [data]
        elif isinstance(parts, _Cdata) and not parts.inside:
            parts.after.append(data)
        else:
            parts.append(data)

    def start_cdata(self) -> None:
        if not self.open or self.skipping:
            return
        parts = self.texts[-1]
        if not isinstance(parts, _Cdata):
            parts = self.texts[-1] = _Cdata(parts or ())
        parts.join_after()
        parts.inside = True

    def end_cdata(self) -> None:
        if self.open and not self.skipping:
            self.texts[-1].inside = False


class _Cdata(list):
    """The text of an element that has CDATA."""

    __slots__ = ("after", "inside")

    def __init__(self, parts: Iterable[str]) -> None:
        super().__init__(parts)
        # What came after the last CDATA: white space there is of the layout, words are text.
        self.after: list[str] = []
        self.inside = False

    def join_after(self) -> None:
        if any(not data.isspace() for data in self.after):
            self.extend(self.after)
        self.after = []


def _weight_of(attributes: dict[str, str]) -> int:
    """What an element without text takes in memory. Its names are counted once for all."""
    if not attributes:
        return _ELEMENT_BYTES + 64
    return _ELEMENT_BYTES + getsizeof(attributes) + sum(map(getsizeof, attributes.values()))


def _too_complex() -> ArchiveRejected:
    return ArchiveRejected(
        "atlassian_import.xml_too_complex", "An element of the backup holds too much to be read"
    )


def _doctype(name: str, system: str | None, public: str | None, declares: int) -> None:
    # Not only entities: an attribute may be given a value here that every element then has.
    if declares:
        _no_entities()


def _no_entities(*_: object) -> None:
    raise ArchiveRejected(
        "atlassian_import.xml_entities",
        "The XML of the backup declares entities, which no backup needs: it was not read",
    )


def elements(
    source: IO[bytes],
    *,
    depth: int = 1,
    skim: Skim | None = None,
    size: int = 0,
    progress: Progress | None = None,
) -> Iterator[Element]:
    """The elements at ``depth`` (1: the children of the root), whole, one after the other.

    Each is a tree of its own and nothing keeps it after it is given: a file of any size takes
    the memory of its largest element. ``inside`` says what stands around: for the
    ``activeobjects.xml`` of Jira, depth 2 gives the columns and then the rows of each table,
    and ``element.inside[-1]`` is the same object for all those of one table.

    ``skim`` is asked for each of them, with its name, its attributes and its ``inside``: when it
    says yes the element comes empty, which is much faster for what is only counted.

    ``size`` is that of the whole file, for ``progress``.

    :class:`ArchiveRejected` when the file is not XML, was cut, or declares entities. What came
    before is valid: a reader that wants all or nothing throws its index away.
    """
    trees = _Trees(depth, skim)
    parser = expat.ParserCreate("utf-8", None, trees.names)
    parser.buffer_text = True
    parser.buffer_size = 1 << 18
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    parser.StartElementHandler = trees.start
    parser.EndElementHandler = trees.end
    parser.CharacterDataHandler = trees.characters
    parser.StartCdataSectionHandler = trees.start_cdata
    parser.EndCdataSectionHandler = trees.end_cdata
    parser.StartDoctypeDeclHandler = _doctype
    parser.EntityDeclHandler = _no_entities
    parser.UnparsedEntityDeclHandler = _no_entities
    cleaner = _Cleaner()
    done = trees.done
    read = given = 0
    # Up to where the parser is, and how many ``=`` it was given after that.
    at = signs = 0
    try:
        while True:
            data = source.read(_READ)
            read += len(data)
            clean = cleaner.feed(data, last=not data)
            given += len(clean)
            # Before the parser makes something of each of them.
            signs += clean.count(b"=")
            if signs > MAX_ATTRIBUTES:
                raise _too_complex()
            parser.Parse(clean, not data)
            # Below zero when it only put this aside, for a tag that has yet to end.
            if (reached := parser.CurrentByteIndex) >= 0:
                at = reached
            waiting = given - at
            if data and waiting > MAX_TAG:
                raise _too_complex()
            if waiting <= len(clean):
                signs = clean.count(b"=", len(clean) - waiting)
            if progress is not None:
                progress(read, max(size, read))
            if done:
                # Out of the list before it is given: the reader may take its time.
                batch, trees.done = done, []
                done = trees.done
                batch.reverse()
                while batch:
                    yield batch.pop()
            trees.held = 0
            if not data:
                return
    except expat.ExpatError as exc:
        raise ArchiveRejected(
            "atlassian_import.xml_broken",
            f"The XML of the backup cannot be read after line {exc.lineno}: "
            "it is damaged, or the backup was cut",
            line=exc.lineno,
        ) from exc
