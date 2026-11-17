"""Reading an uploaded ZIP archive without trusting it.

Nothing is ever written to disk: entries are read in memory, one at a time,
through the size the archive declares (Python's ``zipfile`` stops there and
checks the CRC). What is refused:

* the whole archive when it is not a ZIP, holds more files than allowed
  (folders count too), declares more than the unpacked limit, compresses an
  entry suspiciously (a ZIP bomb) or has a list of files too large for that
  many files: the list is checked from the end record before ``zipfile``
  reads it;
* single entries with an unsafe or very long path (absolute, ``..``),
  symbolic links, password-protected entries and archives nested deeper than
  one level: they are listed as skipped with a reason.

An archive that holds nothing but ZIP files (a Notion export split in parts)
is opened one level down.
"""

import posixpath
import stat
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from io import BytesIO
from typing import IO

from syna.files.extract import zip_directory

# Entries that operating systems add to archives; dropped without a word.
_JUNK_NAMES = frozenset({".DS_Store", "Thumbs.db", "desktop.ini"})
_JUNK_DIRS = ("__MACOSX/",)
# An entry larger than this may not unpack more than RATIO times its compressed size.
_RATIO_THRESHOLD = 1 * 2**20
_MAX_RATIO = 100
# The list of files of an archive may take this many bytes per record allowed, on average.
_RECORD_MAX_BYTES = 1024
# Longer paths are skipped.
MAX_PATH_LENGTH = 1024


class ArchiveRejected(Exception):
    """The archive cannot be imported at all.

    ``detail`` says why in plain language; ``code`` is the stable code of the
    error the API answers with, and ``params`` the values the sentence is about.
    """

    def __init__(self, code: str, detail: str, **params: object) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.params = params


@dataclass(frozen=True, slots=True)
class Issue:
    path: str
    reason: str

    def as_dict(self) -> dict[str, str]:
        return {"path": self.path, "reason": self.reason}


@dataclass(frozen=True, slots=True)
class Entry:
    path: str
    size: int
    read: Callable[[], bytes]


@dataclass
class Archive:
    entries: dict[str, Entry] = field(default_factory=dict)
    skipped: list[Issue] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class Limits:
    max_files: int
    max_unpacked_bytes: int


def safe_path(name: str) -> str | None:
    """The normalized relative path of an entry, or None when it would leave the archive."""
    name = name.replace("\\", "/")
    if name.startswith("/") or (len(name) > 1 and name[1] == ":"):
        return None
    parts = [part for part in name.split("/") if part not in ("", ".")]
    if not parts or ".." in parts:
        return None
    return posixpath.join(*parts)


def _is_symlink(info: zipfile.ZipInfo) -> bool:
    return info.create_system == 3 and stat.S_ISLNK(info.external_attr >> 16)


def _is_junk(name: str) -> bool:
    return name.startswith(_JUNK_DIRS) or posixpath.basename(name) in _JUNK_NAMES


class _NotZip(ArchiveRejected):
    def __init__(self) -> None:
        super().__init__("import.archive_not_zip", "This file is not a ZIP archive")


def _open(source: IO[bytes] | bytes, budget: "_Budget") -> zipfile.ZipFile:
    handle = BytesIO(source) if isinstance(source, bytes) else source
    try:
        directory = zip_directory(handle)
    except (OSError, ValueError):
        raise _NotZip() from None
    if directory is None:
        raise _NotZip()
    budget.check_directory(*directory)
    try:
        return zipfile.ZipFile(handle)
    except (zipfile.BadZipFile, OSError, EOFError, ValueError):
        raise _NotZip() from None


def _reader(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> Callable[[], bytes]:
    def read() -> bytes:
        with archive.open(info) as handle:
            return handle.read(info.file_size + 1)[: info.file_size]

    return read


class _Budget:
    def __init__(self, limits: Limits) -> None:
        self.limits = limits
        self.files = 0
        self.bytes = 0

    def _too_many(self) -> ArchiveRejected:
        return ArchiveRejected(
            "import.archive_too_many_files",
            f"The archive holds more than {self.limits.max_files} files: "
            "import it in smaller parts",
            max_files=self.limits.max_files,
        )

    def check_directory(self, records: int, size: int) -> None:
        """Before an archive is opened: what its end record declares fits what is left."""
        left = self.limits.max_files - self.files
        if records > left:
            raise self._too_many()
        if size > max(left, 1) * _RECORD_MAX_BYTES:
            raise ArchiveRejected(
                "import.archive_index_too_large",
                "The list of files is too large for the number of files: "
                "import the archive in smaller parts",
            )

    def take(self, infos: list[zipfile.ZipInfo]) -> None:
        self.files += len(infos)
        self.bytes += sum(info.file_size for info in infos)
        if self.files > self.limits.max_files:
            raise self._too_many()
        if self.bytes > self.limits.max_unpacked_bytes:
            raise ArchiveRejected(
                "import.archive_too_large",
                f"The archive unpacks to more than {self.limits.max_unpacked_bytes // 2**20} MB: "
                "import it in smaller parts",
                limit_mb=self.limits.max_unpacked_bytes // 2**20,
            )
        for info in infos:
            if info.file_size > _RATIO_THRESHOLD and info.file_size > _MAX_RATIO * max(
                info.compress_size, 1
            ):
                raise ArchiveRejected(
                    "import.archive_suspicious",
                    "The archive is compressed suspiciously (it may be a ZIP bomb): "
                    "it was not opened",
                )


def _add(archive: zipfile.ZipFile, result: Archive, budget: _Budget, *, nested_ok: bool) -> None:
    # Every record counts, folders included: each one costs memory.
    infos = archive.infolist()
    budget.take(infos)
    for info in infos:
        if info.is_dir() or _is_junk(info.filename.replace("\\", "/")):
            continue
        path = safe_path(info.filename)
        if len(info.filename) > MAX_PATH_LENGTH:
            result.skipped.append(Issue(f"{info.filename[:200]}…", "The path is too long"))
        elif path is None:
            result.skipped.append(
                Issue(info.filename, "Unsafe path: it points outside the archive")
            )
        elif _is_symlink(info):
            result.skipped.append(Issue(path, "Symbolic links are not imported"))
        elif info.flag_bits & 0x1:
            result.skipped.append(Issue(path, "The file is protected by a password"))
        elif path.lower().endswith(".zip") and not nested_ok:
            result.skipped.append(
                Issue(path, "An archive inside the archive: import it on its own")
            )
        elif path in result.entries:
            result.skipped.append(Issue(path, "Another file in the archive has the same path"))
        else:
            result.entries[path] = Entry(path, info.file_size, _reader(archive, info))


def read_archive(source: IO[bytes] | bytes, limits: Limits) -> Archive:
    """The entries of an archive, or :class:`ArchiveRejected`.

    ``source`` stays open while the entries are read; ``Entry.read`` reads one.
    """
    budget = _Budget(limits)
    outer = _open(source, budget)
    result = Archive()
    _add(outer, result, budget, nested_ok=True)
    parts = [path for path in result.entries if path.lower().endswith(".zip")]
    if parts and len(parts) == len(result.entries):
        # A Notion export in parts: every part is opened, one level down only.
        entries, result.entries = result.entries, {}
        for path in parts:
            try:
                inner = _open(entries[path].read(), budget)
            except (zipfile.BadZipFile, _NotZip):
                result.skipped.append(Issue(path, "This part is not a readable ZIP archive"))
                continue
            _add(inner, result, budget, nested_ok=False)
    else:
        for path in parts:
            del result.entries[path]
            result.skipped.append(
                Issue(path, "An archive inside the archive: import it on its own")
            )
    return result
