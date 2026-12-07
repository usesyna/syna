"""A skill read from a zip in the Agent Skills format: ``SKILL.md`` with its ``name`` and
``description`` front matter, and the files beside it.

The archive is only read, never written to disk. Every entry is checked before its content
is read: a path stays inside the skill (no absolute path, no ``..``, no backslash), no link
or special file, no encryption, a known compression, and the sizes it declares within the
limits of a skill, which bounds what is decompressed whatever the archive claims. What is
read is then held to the rules of the editor (:func:`syna.skills.content.problems`). Every
problem found is reported, not only the first, so that one fix of the archive is enough.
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

from syna.skills import content
from syna.skills.content import ContentError

# A stored zip of a skill at its limits takes a little more than 400 KB.
MAX_ARCHIVE_BYTES = 1024 * 1024
# Entries of any kind, folders included.
MAX_ENTRIES = 512
MAX_FRONT_MATTER_BYTES = 16 * 1024
# Folders and files the archivers of macOS and Windows add, never part of a skill.
_JUNK_FOLDERS = ("__MACOSX/",)
_JUNK_FILES = {".DS_Store", "Thumbs.db", "desktop.ini"}
_DRIVE = re.compile(r"^[A-Za-z]:")
_FRONT_MATTER = re.compile(r"\A---[ \t]*\n(.*?\n)?---[ \t]*(?:\n|\Z)", re.DOTALL)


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
    """What the archive holds: the front matter, the instructions and the other files."""

    name: str
    description: str
    body: str
    files: dict[str, str]


def _unsafe(name: str) -> bool:
    """A name that would leave the skill folder, or that no system writes as it is."""
    if (
        not name
        or name.startswith("/")
        or "\\" in name
        or _DRIVE.match(name)
        or any(ord(char) < 32 or ord(char) == 127 for char in name)
    ):
        return True
    segments = name.removesuffix("/").split("/")
    return any(segment in ("", ".", "..") for segment in segments)


def _junk(name: str) -> bool:
    return name.startswith(_JUNK_FOLDERS) or name.rsplit("/", 1)[-1] in _JUNK_FILES


def _kind(info: zipfile.ZipInfo) -> int:
    """The type of the entry as Unix records it, 0 when the archiver did not say."""
    return stat.S_IFMT(info.external_attr >> 16) if info.create_system == 3 else 0


def _key(path: str) -> str:
    """Two paths with the same key are one file where case or Unicode forms do not count."""
    return unicodedata.normalize("NFKC", path).casefold()


def _problem(code: str, detail: str, path: str | None = None, **params: object) -> Problem:
    return Problem(code, detail, path, params)


def _entries(
    archive: zipfile.ZipFile,
) -> tuple[list[zipfile.ZipInfo], list[str], list[Problem]]:
    """The files of the archive that can be read, in order, the names of every file, and
    what is wrong with the rest."""
    infos = archive.infolist()
    if len(infos) > MAX_ENTRIES:
        raise ArchiveError(
            [
                _problem(
                    "skill.archive_too_many_entries",
                    f"A zip of a skill has at most {MAX_ENTRIES} entries",
                    limit=MAX_ENTRIES,
                )
            ]
        )
    problems: list[Problem] = []
    files: list[zipfile.ZipInfo] = []
    seen: dict[str, str] = {}
    for info in infos:
        name = info.filename
        if _unsafe(name):
            problems.append(
                _problem(
                    "skill.archive_path_unsafe",
                    "A path in the zip is absolute, goes up with .., or uses a backslash",
                    name,
                )
            )
            continue
        if _junk(name):
            continue
        kind = _kind(info)
        if info.is_dir() or kind == stat.S_IFDIR:
            continue
        if kind not in (0, stat.S_IFREG):
            problems.append(
                _problem(
                    "skill.archive_not_a_file",
                    "The zip holds a link or a special file: only plain files are imported",
                    name,
                )
            )
            continue
        key = _key(name)
        if key in seen:
            problems.append(
                _problem(
                    "skill.file_path_conflict",
                    "Two files have the same path, letter case aside",
                    name,
                    other=seen[key],
                )
            )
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
        elif info.file_size > content.MAX_FILE_BYTES:
            problems.append(Problem.of(_too_large(name)))
        else:
            files.append(info)
    declared = sum(info.file_size for info in files)
    if declared > content.MAX_SKILL_BYTES:
        problems.append(
            _problem(
                "skill.too_large",
                "A skill is at most 400 KB, its files together",
                limit=content.MAX_SKILL_BYTES,
            )
        )
        # Nothing more is decompressed.
        raise ArchiveError(problems)
    return files, list(seen.values()), problems


def _too_large(path: str) -> ContentError:
    return ContentError(
        "skill.file_too_large",
        "A file of a skill is at most 100 KB",
        status=413,
        path=path,
        limit=content.MAX_FILE_BYTES,
    )


def _read(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
    """The content of an entry, never more than it declares: a size or a checksum that does
    not match is a damaged archive."""
    with archive.open(info) as stream:
        data = stream.read(content.MAX_FILE_BYTES + 1)
        if len(data) != info.file_size or stream.read(1):
            raise zipfile.BadZipFile("size mismatch")
    return data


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
        data = yaml.safe_load(block) if block.strip() else {}
    except (yaml.YAMLError, RecursionError, ValueError):
        data = None
    if not isinstance(data, dict):
        return _problem(
            "skill.archive_front_matter_invalid",
            "The front matter of SKILL.md is not valid YAML with name and description",
            where,
        )
    # SKILL.md as Syna writes it leaves a blank line before the instructions.
    body = text[match.end() :]
    return data, body.removeprefix("\n")


def read_archive(data: bytes, *, new_skill: bool) -> Imported:
    """The skill a zip holds, or :class:`ArchiveError` with every problem found. The name
    in the front matter is the agent name of a ``new_skill``; a new version of a skill keeps
    the agent name it has."""
    if len(data) > MAX_ARCHIVE_BYTES:
        raise ArchiveError(
            [
                _problem(
                    "skill.archive_too_large",
                    "A zip of a skill is at most 1 MB",
                    limit=MAX_ARCHIVE_BYTES,
                )
            ]
        )
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, zipfile.LargeZipFile, ValueError, EOFError, OSError, struct.error):
        raise ArchiveError(
            [_problem("skill.archive_invalid", "The file is not a zip, or it is damaged")]
        ) from None
    with archive:
        infos, names, problems = _entries(archive)
        texts: dict[str, str] = {}
        for info in infos:
            try:
                raw = _read(archive, info)
            except (
                zipfile.BadZipFile,
                zlib.error,
                EOFError,
                ValueError,
                NotImplementedError,
                OSError,
                struct.error,
            ):
                problems.append(
                    _problem("skill.archive_invalid", "A file in the zip is damaged", info.filename)
                )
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
        # Read but unreadable: already reported.
        raise ArchiveError(problems)
    parsed = _front_matter(skill_md.removeprefix("\ufeff").replace("\r\n", "\n"), where)
    if isinstance(parsed, Problem):
        problems.append(parsed)
        raise ArchiveError(problems)
    front, body = parsed
    name, description = front.get("name"), front.get("description")
    if not isinstance(name, str) or not name.strip():
        problems.append(
            _problem(
                "skill.archive_name_missing",
                "The front matter of SKILL.md has no name",
                where,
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
    elif len(description) > content.MAX_DESCRIPTION_LENGTH:
        problems.append(
            _problem(
                "skill.archive_description_too_long",
                "The description is at most 1024 characters",
                where,
                limit=content.MAX_DESCRIPTION_LENGTH,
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
            _problem(
                "skill.file_type_not_allowed",
                "Archives and binaries are not allowed",
                where,
            )
        )
    snapshot = content.Snapshot(name or "skill", name, description, body, files)
    # Named as in the zip, like the problems of its entries.
    for error in content.problems(snapshot):
        problem = Problem.of(error)
        if problem.path is not None:
            path = where if problem.path == content.SKILL_FILE else root + problem.path
            problem = replace(problem, path=path)
        problems.append(problem)
    if problems:
        raise ArchiveError(_unique(problems))
    return Imported(name, description, body, files)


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
    seen: set[tuple[str, str | None]] = set()
    kept = []
    for problem in problems:
        if (problem.code, problem.path) not in seen:
            seen.add((problem.code, problem.path))
            kept.append(problem)
    return kept
