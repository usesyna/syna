"""A skill read from a zip in the Agent Skills format: ``SKILL.md`` with its ``name`` and
``description`` front matter, and the files beside it.

The archive is only read, never written to disk. Its end record is read first, so that an
archive of too many entries is refused before any of them is listed. Every entry is checked
before its content is read: a path stays inside the skill (no absolute path, no ``..``, no
backslash), no link or special file, no encryption, a known compression, and the sizes it
declares within the limits of a skill. Content is then inflated here, never past those
limits, and must be exactly what the entry declares, size and checksum. What is read is
held to the rules of the editor (:func:`syna.skills.content.problems`). Every problem found
is reported, not only the first, so that one fix of the archive is enough. What tools
leave beside the files (``__pycache__``, ``.pyc``, ``.DS_Store``) is skipped and listed.
"""

import io
import re
import stat
import struct
import unicodedata
import zipfile
import zlib
from collections.abc import Mapping
from dataclasses import dataclass, field, replace

import yaml

from syna.files.extract import zip_directory
from syna.skills import content
from syna.skills.content import ContentError

# A stored zip of a skill at its limits takes a little more than 2 MB.
MAX_ARCHIVE_BYTES = 4 * 1024 * 1024
# Entries of any kind, folders included.
MAX_ENTRIES = 512
# The name of an entry, a folder around the skill included.
MAX_ENTRY_NAME = 2 * content.MAX_PATH_LENGTH
MAX_FRONT_MATTER_BYTES = 16 * 1024
# What the front matter may hold: plain values, no anchors or aliases, shallow.
MAX_YAML_EVENTS = 1000
MAX_YAML_DEPTH = 16
_DRIVE = re.compile(r"^[A-Za-z]:")
_FRONT_MATTER = re.compile(r"\A---[ \t]*\r?\n(.*?\r?\n)?---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
_LOCAL_HEADER = struct.Struct("<4s5H3L2H")
_CENTRAL_HEADER = struct.Struct("<4s6H3L5H2L")
_OPENING_ERRORS = (
    zipfile.BadZipFile,
    zipfile.LargeZipFile,
    NotImplementedError,
    RuntimeError,
    ValueError,
    EOFError,
    OSError,
    struct.error,
)


@dataclass(frozen=True, slots=True)
class Problem:
    code: str
    detail: str
    path: str | None = None
    params: Mapping[str, object] = field(default_factory=dict)

    @classmethod
    def of(cls, error: ContentError) -> "Problem":
        params = dict(error.params)
        path = params.pop("path", None)
        return cls(error.code, error.detail, str(path) if path is not None else None, params)

    def out(self) -> dict[str, object]:
        return {"code": self.code, "detail": self.detail, "path": self.path, **self.params}


class ArchiveError(Exception):
    """The archive cannot be imported: every problem found."""

    def __init__(self, problems: list[Problem]) -> None:
        super().__init__(f"{len(problems)} problems")
        self.problems = problems


@dataclass(frozen=True, slots=True)
class Imported:
    """What the archive holds: the front matter, the instructions and the other files.
    ``root`` is the folder of the zip they are in, to name a path as the zip has it."""

    name: str
    description: str
    body: str
    files: dict[str, str]
    root: str = ""
    skipped: tuple[str, ...] = ()


def _problem(code: str, detail: str, path: str | None = None, **params: object) -> Problem:
    return Problem(code, detail, path, params)


def _invalid(path: str | None = None) -> Problem:
    if path is None:
        return _problem("skill.archive_invalid", "The file is not a zip, or it is damaged")
    return _problem(
        "skill.archive_invalid",
        "A file in the zip is damaged, or holds another size than it declares",
        path,
    )


def _unsafe(name: str) -> bool:
    """A name that would leave the skill folder, or that no system writes as it is."""
    if (
        not name
        or len(name) > MAX_ENTRY_NAME
        or name.startswith("/")
        or "\\" in name
        or _DRIVE.match(name)
        or any(ord(char) < 32 or ord(char) == 127 for char in name)
    ):
        return True
    segments = name.removesuffix("/").split("/")
    return any(segment in ("", ".", "..") for segment in segments)


def _junk(name: str) -> bool:
    """What the archiver of macOS and Python leave beside the files: names the editor
    refuses anyway, skipped rather than refused."""
    segments = name.removesuffix("/").split("/")
    base = segments[-1]
    return (
        base == ".DS_Store"
        or (name.startswith("__MACOSX/") and base.startswith("._"))
        or "__pycache__" in segments
        or content.extension(base) in ("pyc", "pyo")
    )


def _kind(info: zipfile.ZipInfo) -> int:
    """The type of the entry as Unix records it, 0 when the archiver did not say."""
    return stat.S_IFMT(info.external_attr >> 16) if info.create_system == 3 else 0


def _key(path: str) -> str:
    """Two paths with the same key are one file where case or Unicode forms do not count."""
    return unicodedata.normalize("NFKC", path.removesuffix("/")).casefold()


def _not_a_file(name: str) -> Problem:
    return _problem(
        "skill.archive_not_a_file",
        "The zip holds a link or a special file: only plain files are imported",
        name,
    )


def _conflict(name: str, other: str) -> Problem:
    return _problem(
        "skill.file_path_conflict",
        "Two files have the same path, letter case aside",
        name,
        other=other,
    )


def _limit(path: str) -> int:
    image = content.extension(path) in content.IMAGE_TYPES
    return content.MAX_IMAGE_BYTES if image else content.MAX_FILE_BYTES


def _too_large(path: str) -> Problem:
    limit = _limit(path)
    detail = (
        "An image of a skill is at most 512 KB"
        if limit == content.MAX_IMAGE_BYTES
        else ("A file of a skill is at most 100 KB")
    )
    return _problem("skill.file_too_large", detail, path, limit=limit)


def _entries(
    archive: zipfile.ZipFile, skipped: list[str]
) -> tuple[list[zipfile.ZipInfo], list[str], list[Problem]]:
    """The files of the archive that can be read, in order, the names of every file, and
    what is wrong with the rest. Files left out are added to ``skipped``."""
    infos = archive.infolist()
    if len(infos) > MAX_ENTRIES:
        raise ArchiveError([_too_many_entries()])
    problems: list[Problem] = []
    files: list[zipfile.ZipInfo] = []
    seen: dict[str, str] = {}
    folders: dict[str, str] = {}
    for info in infos:
        # The name as stored: ``filename`` stops at a NUL.
        name = info.orig_filename
        if name != info.filename or _unsafe(name):
            problems.append(
                _problem(
                    "skill.archive_path_unsafe",
                    "A path in the zip is absolute, goes up with .., or uses a backslash",
                    name,
                )
            )
            continue
        kind = _kind(info)
        if kind not in (0, stat.S_IFREG, stat.S_IFDIR):
            problems.append(_not_a_file(name))
            continue
        if info.is_dir():
            if _junk(name):
                continue
            if info.file_size:
                problems.append(_not_a_file(name))
            else:
                folders.setdefault(_key(name), name)
            continue
        if kind == stat.S_IFDIR:
            problems.append(_not_a_file(name))
            continue
        if _junk(name):
            skipped.append(name)
            continue
        key = _key(name)
        if key in seen:
            problems.append(_conflict(name, seen[key]))
            continue
        seen[key] = name
        if info.flag_bits & 0x1:
            problems.append(
                _problem("skill.archive_encrypted", "A file in the zip is encrypted", name)
            )
        elif info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            problems.append(
                _problem(
                    "skill.archive_compression_unsupported",
                    "A file in the zip is compressed in a way Syna does not read: use deflate",
                    name,
                )
            )
        elif info.file_size > _limit(name):
            problems.append(_too_large(name))
        else:
            files.append(info)
    # A folder entry where a file has the same path.
    problems.extend(_conflict(folders[key], name) for key, name in seen.items() if key in folders)
    declared = sum(info.file_size for info in files)
    if declared > content.MAX_SKILL_BYTES:
        problems.append(
            _problem(
                "skill.too_large",
                "A skill is at most 2 MB, its files together",
                limit=content.MAX_SKILL_BYTES,
            )
        )
        # Nothing more is inflated.
        raise ArchiveError(problems)
    return files, list(seen.values()), problems


def _too_many_entries() -> Problem:
    return _problem(
        "skill.archive_too_many_entries",
        f"A zip of a skill has at most {MAX_ENTRIES} entries",
        limit=MAX_ENTRIES,
    )


def _central_records(data: bytes) -> int | None:
    """How many records the list of entries holds, counted one by one where ``zipfile``
    will read them, but at most one past the limit; None when the list is damaged."""
    try:
        end = zipfile._EndRecData(io.BytesIO(data))  # type: ignore[attr-defined]
    except (OSError, struct.error, ValueError):
        return None
    if not end:
        return None
    size = end[zipfile._ECD_SIZE]  # type: ignore[attr-defined]
    at = end[zipfile._ECD_LOCATION] - size  # type: ignore[attr-defined]
    stop = at + size
    if at < 0 or stop > len(data):
        return None
    count = 0
    while at < stop and count <= MAX_ENTRIES:
        if at + _CENTRAL_HEADER.size > stop:
            return None
        fields = _CENTRAL_HEADER.unpack_from(data, at)
        if fields[0] != b"PK\x01\x02":
            return None
        # The lengths of the name, the extra field and the comment.
        at += _CENTRAL_HEADER.size + fields[10] + fields[11] + fields[12]
        count += 1
    return count


def _bounds(archive: zipfile.ZipFile) -> dict[int, int]:
    """Where the data of each local header has to end: at the next header, or at the list
    of entries. Two entries on one header have no room: their data would be shared."""
    offsets = sorted(info.header_offset for info in archive.infolist())
    if not offsets:
        return {}
    ends = [*offsets[1:], archive.start_dir]
    bounds: dict[int, int] = {}
    for start, end in zip(offsets, ends, strict=True):
        bounds[start] = start if start in bounds or start == end else end
    return bounds


def _read(data: bytes, info: zipfile.ZipInfo, bounds: dict[int, int]) -> bytes:
    """The content of an entry, inflated here and never past the limit of a file: its local
    header names it as the list does, its data stays before the next record, and it is
    exactly the size and checksum the entry declares, or the archive is damaged."""
    at = info.header_offset
    if at < 0 or at + _LOCAL_HEADER.size > len(data):
        raise zipfile.BadZipFile("no local header")
    signature, *_, name_length, extra_length = _LOCAL_HEADER.unpack_from(data, at)
    if signature != b"PK\x03\x04":
        raise zipfile.BadZipFile("no local header")
    name = data[at + _LOCAL_HEADER.size : at + _LOCAL_HEADER.size + name_length]
    encoding = "utf-8" if info.flag_bits & 0x800 else "cp437"
    if name.decode(encoding, errors="replace") != info.orig_filename:
        raise zipfile.BadZipFile("local name differs")
    start = at + _LOCAL_HEADER.size + name_length + extra_length
    end = start + info.compress_size
    if end > bounds.get(at, at):
        raise zipfile.BadZipFile("overlapping entries")
    raw = data[start:end]
    if info.compress_type == zipfile.ZIP_STORED:
        out = raw
    else:
        inflater = zlib.decompressobj(-zlib.MAX_WBITS)
        out = inflater.decompress(raw, max(content.MAX_FILE_BYTES, content.MAX_IMAGE_BYTES) + 1)
        if not inflater.eof or inflater.unconsumed_tail:
            raise zipfile.BadZipFile("more than declared")
    if len(out) != info.file_size or zlib.crc32(out) != info.CRC:
        raise zipfile.BadZipFile("size or checksum mismatch")
    return out


def _vetted(block: str) -> bool:
    """Front matter of plain values: no anchor or alias, which a loader expands, and a
    bounded number of nodes and depth."""
    depth = 0
    for count, event in enumerate(yaml.parse(block, Loader=yaml.SafeLoader)):
        if count > MAX_YAML_EVENTS or isinstance(event, yaml.AliasEvent):
            return False
        if getattr(event, "anchor", None) is not None:
            return False
        if isinstance(event, yaml.CollectionStartEvent):
            depth += 1
            if depth > MAX_YAML_DEPTH:
                return False
        elif isinstance(event, yaml.CollectionEndEvent):
            depth -= 1
    return True


def _front_matter(text: str, where: str) -> tuple[dict, str] | Problem:
    match = _FRONT_MATTER.match(text)
    if match is None:
        return _problem(
            "skill.archive_front_matter_invalid",
            "SKILL.md starts with front matter between two --- lines",
            where,
        )
    block = match.group(1) or ""
    if len(block.encode()) > MAX_FRONT_MATTER_BYTES:
        return _problem(
            "skill.archive_front_matter_invalid",
            "The front matter of SKILL.md is too long",
            where,
        )
    try:
        data = {} if not block.strip() else yaml.safe_load(block) if _vetted(block) else None
    except (yaml.YAMLError, RecursionError, ValueError):
        data = None
    if not isinstance(data, dict):
        return _problem(
            "skill.archive_front_matter_invalid",
            "The front matter of SKILL.md is not plain YAML with name and description",
            where,
        )
    # SKILL.md as Syna writes it leaves a blank line before the instructions, which keep
    # their own line endings.
    body = text[match.end() :]
    return data, body.removeprefix("\r\n") if body.startswith("\r\n") else body.removeprefix("\n")


def _encodable(value: object) -> bool:
    """Whether a string of the front matter is text that can be stored: YAML escapes can
    write a lone surrogate, which no encoding keeps. Other values are checked as such."""
    if not isinstance(value, str):
        return True
    try:
        value.encode()
    except UnicodeEncodeError:
        return False
    return True


def read_archive(data: bytes, *, new_skill: bool) -> Imported:
    """The skill a zip holds, or :class:`ArchiveError` with every problem found. The name
    in the front matter is the agent name of a ``new_skill``; a new version of a skill keeps
    the agent name it has."""
    if len(data) > MAX_ARCHIVE_BYTES:
        raise ArchiveError(
            [
                _problem(
                    "skill.archive_too_large",
                    "A zip of a skill is at most 4 MB",
                    limit=MAX_ARCHIVE_BYTES,
                )
            ]
        )
    # The entries, counted in the end record and in the list itself, before any is listed.
    directory = zip_directory(io.BytesIO(data))
    if directory is None or directory[1] > len(data):
        raise ArchiveError([_invalid()])
    records = _central_records(data)
    if records is None:
        raise ArchiveError([_invalid()])
    if max(directory[0], records) > MAX_ENTRIES:
        raise ArchiveError([_too_many_entries()])
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except _OPENING_ERRORS:
        raise ArchiveError([_invalid()]) from None
    skipped: list[str] = []
    with archive:
        infos, names, problems = _entries(archive, skipped)
        bounds = _bounds(archive)
    texts: dict[str, str] = {}
    for info in infos:
        try:
            raw = _read(data, info, bounds)
        except (zipfile.BadZipFile, zlib.error, struct.error):
            problems.append(_invalid(info.filename))
            continue
        if content.extension(info.filename) in content.IMAGE_TYPES:
            try:
                texts[info.filename] = content.check_image(info.filename, raw)
            except ContentError as error:
                problems.append(Problem.of(error))
            continue
        try:
            texts[info.filename] = raw.decode()
        except UnicodeDecodeError:
            problems.append(
                _problem(
                    "skill.file_type_not_allowed",
                    "Archives and binaries are not allowed",
                    info.filename,
                )
            )
    root = _root(names)
    if root is None:
        problems.append(
            _problem(
                "skill.archive_no_skill_md",
                "The zip has no SKILL.md, at its root or in a single folder",
            )
        )
        raise ArchiveError(problems)
    where = root + content.SKILL_FILE
    skill_md = texts.pop(where, None)
    files = {name.removeprefix(root): text for name, text in texts.items()}
    if skill_md is None:
        # Listed but unreadable: already reported.
        raise ArchiveError(problems)
    parsed = _front_matter(skill_md.removeprefix("﻿"), where)
    if isinstance(parsed, Problem):
        problems.append(parsed)
        raise ArchiveError(problems)
    front, body = parsed
    name, description = front.get("name"), front.get("description")
    if not (_encodable(name) and _encodable(description)):
        problems.append(
            _problem(
                "skill.archive_front_matter_invalid",
                "The front matter of SKILL.md holds characters that are not valid text",
                where,
            )
        )
        raise ArchiveError(problems)
    if not isinstance(name, str) or not name.strip():
        problems.append(
            _problem(
                "skill.archive_name_missing", "The front matter of SKILL.md has no name", where
            )
        )
        name = ""
    if not isinstance(description, str) or not description.strip():
        problems.append(
            _problem(
                "skill.archive_description_missing",
                "The front matter of SKILL.md has no description",
                where,
            )
        )
        description = ""
    elif len(description) > content.MAX_DRAFT_DESCRIPTION_LENGTH:
        problems.append(
            _problem(
                "skill.archive_description_too_long",
                "The description of a draft is at most 4096 characters, 1024 once proposed",
                where,
                limit=content.MAX_DRAFT_DESCRIPTION_LENGTH,
            )
        )
    name = name.strip()
    if name and new_skill:
        try:
            content.check_slug(name)
        except ContentError as error:
            problems.append(replace(Problem.of(error), path=where))
    if "\x00" in body or "\x00" in description:
        problems.append(
            _problem("skill.file_type_not_allowed", "Archives and binaries are not allowed", where)
        )
    snapshot = content.Snapshot(name or "skill", name, description, body, files)
    problems.extend(named_in_zip(Problem.of(error), root) for error in content.problems(snapshot))
    if problems:
        raise ArchiveError(_unique(problems))
    return Imported(name, description, body, files, root, tuple(skipped))


def named_in_zip(problem: Problem, root: str) -> Problem:
    """A problem of the skill's files, named by its path in the zip."""
    if problem.path is None:
        return problem
    return replace(problem, path=root + problem.path)


def _root(names: list[str]) -> str | None:
    """Where SKILL.md is: the root of the archive, or the one folder everything is in."""
    if content.SKILL_FILE in names:
        return ""
    folders = {name.split("/", 1)[0] for name in names}
    if len(folders) == 1 and all("/" in name for name in names):
        root = f"{next(iter(folders))}/"
        if root + content.SKILL_FILE in names:
            return root
    return None


def _unique(problems: list[Problem]) -> list[Problem]:
    seen: set[tuple[str, str | None, str | None]] = set()
    kept = []
    for problem in problems:
        other = problem.params.get("other")
        key = (problem.code, problem.path, str(other) if other is not None else None)
        if key not in seen:
            seen.add(key)
            kept.append(problem)
    return kept
