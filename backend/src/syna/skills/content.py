"""What a skill is made of, independently of the database: limits, paths, hashes,
validation, diffs and the automatic reading of what a script touches.

A skill is the ``SKILL.md`` of the Agent Skills format (front matter with its
``name`` and ``description``, then the instructions) plus attached text files and small
images. ``SKILL.md`` is rendered from the fields, so it is reviewed, diffed and hashed
like any other file.

An image is held as :data:`IMAGE_MARK` and a ``data:`` URI of its bytes (:func:`image_text`):
digests and sizes are those of the bytes, and the database keeps only the base64 with its
encoding (:func:`stored`, :func:`loaded`). The mark is a Unicode noncharacter no text file
starts with, so a text that reads like a data URI stays text. APIs show an image as the
plain data URI (:func:`to_api`, :func:`from_api`).
"""

import base64
import binascii
import difflib
import hashlib
import io
import json
import re
import unicodedata
import warnings
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from PIL import Image

# The limits of Claude Code, the strictest client, for text; images are a little larger.
MAX_FILE_BYTES = 100 * 1024
MAX_IMAGE_BYTES = 512 * 1024
MAX_SKILL_BYTES = 2 * 1024 * 1024
MAX_SKILLS_PER_PROJECT = 100
MAX_FILES = 100
MAX_PATH_LENGTH = 255
MAX_NAME_LENGTH = 120
MAX_SLUG_LENGTH = 64
MAX_DESCRIPTION_LENGTH = 1024
# A draft keeps a longer description: the limit above is checked when it is proposed.
MAX_DRAFT_DESCRIPTION_LENGTH = 4096

SKILL_FILE = "SKILL.md"
# SKILL.md is generated. Older sync helpers used .syna.json for installation state.
RESERVED_PATHS = {SKILL_FILE.lower(), ".syna.json"}

SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
RESERVED_SLUG_WORDS = ("anthropic", "claude")
_SEGMENT = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]*$")

ARCHIVE_OR_BINARY = {
    "7z", "a", "apk", "bin", "bz2", "class", "deb", "dll", "dmg", "dylib", "egg", "exe",
    "gz", "iso", "jar", "lz", "lzma", "msi", "o", "pyc", "pyo", "rar", "rpm", "so", "tar",
    "tgz", "war", "whl", "xz", "zip", "zst",
}  # fmt: skip
# How archives and executables start, whatever their file name says. Text that went through
# a decoder byte by byte keeps these characters too.
ARCHIVE_SIGNATURES = (
    "!<arch>\n",  # ar, Debian packages
    "PK\x03\x04", "PK\x05\x06", "PK\x07\x08",  # zip, jar, wheel
    "\x1f\x8b",  # gzip
    "BZh",  # bzip2, with its block magic below
    "\xfd7zXZ",  # xz
    "7z\xbc\xaf\x27\x1c",  # 7-Zip
    "Rar!\x1a\x07",  # rar
    "\x28\xb5\x2f\xfd",  # zstd
    "MSCF",  # cab
    "070701", "070702", "070707",  # cpio, in its text forms too
    "\x7fELF",  # executables
)  # fmt: skip
# What Windows maps to a device, with any extension: ``con.txt`` is ``CON``.
WINDOWS_DEVICES = {
    "con", "prn", "aux", "nul", "conin$", "conout$",
    *(f"{port}{n}" for port in ("com", "lpt") for n in range(10)),
}  # fmt: skip
SCRIPT_EXTENSIONS = {
    "bash", "bat", "cjs", "cmd", "fish", "go", "js", "lua", "mjs", "php", "pl", "ps1", "py",
    "r", "rb", "sh", "swift", "ts", "zsh",
}  # fmt: skip
SHELL_EXTENSIONS = {"bash", "sh", "zsh", "fish"}


# The images a skill may carry, by extension, and how their bytes start.
IMAGE_TYPES = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "gif": "image/gif",
    "webp": "image/webp",
}
_DATA_URI = re.compile(r"data:(image/[a-z]+);base64,([A-Za-z0-9+/]*={0,2})")
# What Pillow names each type, and the largest side an image may declare.
_PIL_FORMATS = {
    "image/png": "PNG",
    "image/jpeg": "JPEG",
    "image/gif": "GIF",
    "image/webp": "WEBP",
}
MAX_IMAGE_SIDE = 8192
# The longest ``content`` an API takes for one file: an image at its limit as a data URI.
MAX_CONTENT_LENGTH = 4 * ((MAX_IMAGE_BYTES + 2) // 3) + 64


def _image_magic(mime: str, data: bytes) -> bool:
    if mime == "image/png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    if mime == "image/jpeg":
        return data.startswith(b"\xff\xd8\xff")
    if mime == "image/gif":
        return data.startswith((b"GIF87a", b"GIF89a"))
    if mime == "image/webp":
        return data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    return False


class ContentError(ValueError):
    """A file or a draft out of the limits: ``code`` and ``params`` for the API error."""

    def __init__(self, code: str, detail: str, status: int = 422, **params: object) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.status = status
        self.params = params


@dataclass(frozen=True, slots=True)
class Snapshot:
    """The content of a skill: what a version freezes and what the content hash covers."""

    slug: str
    name: str
    description: str
    body: str
    files: Mapping[str, str]


IMAGE_MARK = "\ufdd0"


def image_of(text: str) -> tuple[str, bytes] | None:
    """The type and bytes of an image held as :func:`image_text`, else None."""
    if not text.startswith(IMAGE_MARK + "data:image/"):
        return None
    match = _DATA_URI.fullmatch(text, 1)
    if match is None:
        return None
    try:
        data = base64.b64decode(match.group(2), validate=True)
    except (binascii.Error, ValueError):
        return None
    # One form for given bytes, so that equal content is equal text.
    if base64.b64encode(data).decode() != match.group(2):
        return None
    return match.group(1), data


def data_uri(mime: str, data: bytes) -> str:
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"


def image_text(mime: str, data: bytes) -> str:
    """An image as a file of a snapshot holds it."""
    return IMAGE_MARK + data_uri(mime, data)


def from_api(path: str, text: str) -> str:
    """A file as an API client sends it: a data URI in canonical base64 of the image type
    of its extension is that image, anything else is text."""
    mime = IMAGE_TYPES.get(extension(path))
    if mime is not None and text.startswith(f"data:{mime};base64,"):
        candidate = IMAGE_MARK + text
        if image_of(candidate) is not None:
            return candidate
    return text


def to_api(text: str) -> str:
    """A file as APIs show it: an image as its data URI."""
    return text[len(IMAGE_MARK) :] if image_of(text) is not None else text


def to_bytes(text: str) -> bytes:
    """What a file holds: the bytes of an image, the UTF-8 of a text."""
    image = image_of(text)
    return image[1] if image is not None else text.encode()


def is_binary(text: str) -> bool:
    return image_of(text) is not None


def mime_type(path: str, text: str | None = None) -> str:
    if text is not None and (image := image_of(text)) is not None:
        return image[0]
    ext = extension(path)
    if ext in IMAGE_TYPES:
        return IMAGE_TYPES[ext]
    return "text/markdown" if ext == "md" else "text/plain"


def stored(text: str) -> tuple[str, str]:
    """The column value and encoding a file is stored with: an image as its base64."""
    if image_of(text) is not None:
        return text.split(",", 1)[1], "base64"
    return text, "text"


def loaded(path: str, value: str, encoding: str) -> str:
    """A stored file as the text :func:`stored` took."""
    if encoding == "base64":
        mime = IMAGE_TYPES.get(extension(path), "application/octet-stream")
        return f"{IMAGE_MARK}data:{mime};base64,{value}"
    return value


def sha256(text: str) -> str:
    return hashlib.sha256(to_bytes(text)).hexdigest()


def size_of(text: str) -> int:
    return len(to_bytes(text))


def portable_slug(slug: str) -> bool:
    """Whether the folder a client writes a skill to, named after its agent name, can be
    written everywhere: Windows maps device names such as ``con`` to devices. The front
    matter names the skill as its folder does, so the name itself has to be portable."""
    return slug not in WINDOWS_DEVICES


def slugify(name: str) -> str:
    """A valid agent name from a display name, e.g. ``Note di rilascio`` -> ``note-di-rilascio``."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")
    slug = slug[:MAX_SLUG_LENGTH].strip("-") or "skill"
    return slug if portable_slug(slug) else f"{slug}-skill"


def check_slug(slug: str) -> None:
    if len(slug) > MAX_SLUG_LENGTH or not SLUG.fullmatch(slug):
        raise ContentError(
            "skill.slug_invalid",
            "The agent name uses lowercase letters, digits and single hyphens, up to 64",
            slug=slug,
        )
    if any(word in slug for word in RESERVED_SLUG_WORDS):
        raise ContentError(
            "skill.slug_reserved", "The agent name cannot contain a reserved word", slug=slug
        )
    if not portable_slug(slug):
        raise ContentError(
            "skill.slug_unportable",
            "The agent name cannot be a device name on Windows, such as con",
            slug=slug,
        )


def _render_scalar(value: str) -> str:
    # JSON strings are valid YAML double-quoted scalars.
    return json.dumps(value, ensure_ascii=False)


def render_skill_md(slug: str, description: str, body: str) -> str:
    """The ``SKILL.md`` of the Agent Skills format."""
    text = body if body.endswith("\n") or not body else body + "\n"
    # Both quoted: a name such as ``true``, ``null`` or ``123`` stays a string.
    return (
        f"---\nname: {_render_scalar(slug)}\ndescription: {_render_scalar(description)}"
        f"\n---\n\n{text}"
    )


def all_files(snapshot: Snapshot) -> dict[str, str]:
    """Every file of the skill, ``SKILL.md`` first."""
    return {
        SKILL_FILE: render_skill_md(snapshot.slug, snapshot.description, snapshot.body),
        **dict(sorted(snapshot.files.items())),
    }


def content_hash(snapshot: Snapshot) -> str:
    """The hash an approval is bound to: the display name and every file with its digest."""
    return digest_hash(
        snapshot.slug,
        snapshot.name,
        snapshot.description,
        snapshot.body,
        {path: sha256(text) for path, text in snapshot.files.items()},
    )


def digest_hash(
    slug: str, name: str, description: str, body: str, digests: Mapping[str, str]
) -> str:
    """:func:`content_hash` from the digests of the attached files."""
    files = {SKILL_FILE: sha256(render_skill_md(slug, description, body)), **digests}
    canonical = json.dumps(
        {"format": 1, "name": name, "files": sorted(files.items())},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return sha256(canonical)


# --- Files ------------------------------------------------------------------


def extension(path: str) -> str:
    name = path.rsplit("/", 1)[-1]
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def _writable(segment: str) -> bool:
    """A file or folder name every client writes as it is: Windows drops a trailing dot
    (``SKILL.md.`` would be ``SKILL.md``) and maps device names to devices."""
    return (
        _SEGMENT.fullmatch(segment) is not None
        and not segment.endswith(".")
        and segment.split(".", 1)[0].lower() not in WINDOWS_DEVICES
    )


def check_path(path: str) -> str:
    """The path of an attached file, relative to the skill folder, or ``ContentError``."""
    segments = path.split("/")
    if (
        not path
        or len(path) > MAX_PATH_LENGTH
        or not all(_writable(segment) for segment in segments)
        or segments[0].lower() in RESERVED_PATHS
    ):
        raise ContentError(
            "skill.file_path_invalid",
            "A file path is relative, made of letters, digits, dots, hyphens and underscores,"
            " and cannot be SKILL.md, a device name such as CON, or start or end a folder"
            " or file with a dot",
            path=path,
        )
    if extension(path) in ARCHIVE_OR_BINARY:
        raise ContentError(
            "skill.file_type_not_allowed", "Archives and binaries are not allowed", path=path
        )
    return path


def _archive(content: str) -> bool:
    if content.startswith("BZh"):
        return content[4:10] == "1AY&SY"
    return content.startswith(ARCHIVE_SIGNATURES) or content[257:262] == "ustar"


def _readable(mime: str, data: bytes) -> bool:
    """Whether the bytes are an image of that type that a viewer opens: its header parses,
    its declared size is bounded, and its structure checks out. Pixels are not decoded."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data), formats=[_PIL_FORMATS[mime]]) as image:
                if max(image.size) > MAX_IMAGE_SIDE or min(image.size) < 1:
                    return False
                image.verify()
    except Exception:  # any failure to read means not a readable image
        return False
    return True


def check_image(path: str, data: bytes) -> str:
    """The data URI of an image file read as bytes, or ``ContentError``: an image type by
    its extension, at most :data:`MAX_IMAGE_BYTES`, whose bytes start as that type does
    and read as such an image."""
    mime = IMAGE_TYPES.get(extension(path))
    if mime is None:
        raise ContentError(
            "skill.file_type_not_allowed", "Archives and binaries are not allowed", path=path
        )
    if len(data) > MAX_IMAGE_BYTES:
        raise ContentError(
            "skill.file_too_large",
            "An image of a skill is at most 512 KB",
            status=413,
            path=path,
            limit=MAX_IMAGE_BYTES,
        )
    if not (_image_magic(mime, data) and _readable(mime, data)):
        raise ContentError(
            "skill.image_invalid", "The file is not the image its extension says", path=path
        )
    return image_text(mime, data)


def check_file(path: str, content: str, *, new: bool = True) -> None:
    """The rules of a file. Only a ``new`` file, added or replaced, must be the image its
    extension names: text kept from before images were allowed stays as it is."""
    check_path(path)
    image = image_of(content)
    if image is not None:
        if image[0] != IMAGE_TYPES.get(extension(path)):
            raise ContentError(
                "skill.image_invalid", "The file is not the image its extension says", path=path
            )
        check_image(path, image[1])
        return
    if new and extension(path) in IMAGE_TYPES:
        raise ContentError(
            "skill.image_invalid", "The file is not the image its extension says", path=path
        )
    if "\x00" in content or content.startswith(IMAGE_MARK) or _archive(content):
        raise ContentError(
            "skill.file_type_not_allowed", "Archives and binaries are not allowed", path=path
        )
    if size_of(content) > MAX_FILE_BYTES:
        raise ContentError(
            "skill.file_too_large",
            "A file of a skill is at most 100 KB",
            status=413,
            path=path,
            limit=MAX_FILE_BYTES,
        )


def tree_problems(paths: Iterable[str]) -> list[ContentError]:
    """Paths that cannot all be written in one folder, also where case does not count: two
    paths that differ only by case, a file where another one needs a folder. Each conflict."""
    found: list[ContentError] = []
    seen: dict[str, str] = {}
    for path in sorted(paths):
        lowered = path.lower()
        if lowered in seen:
            found.append(
                ContentError(
                    "skill.file_path_conflict",
                    "Two files have the same path, letter case aside",
                    path=path,
                    other=seen[lowered],
                )
            )
            continue
        seen[lowered] = path
    for lowered, path in seen.items():
        parts = lowered.split("/")
        for depth in range(1, len(parts)):
            folder = "/".join(parts[:depth])
            if folder in seen:
                found.append(
                    ContentError(
                        "skill.file_path_conflict",
                        "A file has the path of a folder another file is in",
                        path=path,
                        other=seen[folder],
                    )
                )
    return found


def check_tree(paths: Iterable[str]) -> None:
    """Paths that can all be written in one folder (:func:`tree_problems`)."""
    if found := tree_problems(paths):
        raise found[0]


def _valid_path(path: str) -> bool:
    try:
        check_path(path)
    except ContentError:
        return False
    return True


def problems(snapshot: Snapshot) -> list[ContentError]:
    """Every limit a draft or version breaks, in the order :func:`check_snapshot` checks them."""
    found: list[ContentError] = []
    if len(snapshot.files) > MAX_FILES:
        found.append(
            ContentError(
                "skill.too_many_files", "A skill has at most 100 attached files", limit=MAX_FILES
            )
        )
    for path, text in snapshot.files.items():
        try:
            check_file(path, text, new=False)
        except ContentError as error:
            found.append(error)
    # Only paths that are valid, so bounded in length, are compared with each other.
    found.extend(tree_problems(path for path in snapshot.files if _valid_path(path)))
    files = all_files(snapshot)
    if size_of(files[SKILL_FILE]) > MAX_FILE_BYTES:
        found.append(
            ContentError(
                "skill.file_too_large",
                "A file of a skill is at most 100 KB",
                status=413,
                path=SKILL_FILE,
                limit=MAX_FILE_BYTES,
            )
        )
    if sum(size_of(text) for text in files.values()) > MAX_SKILL_BYTES:
        found.append(
            ContentError(
                "skill.too_large",
                "A skill is at most 2 MB, its files together",
                status=413,
                limit=MAX_SKILL_BYTES,
            )
        )
    return found


def check_snapshot(snapshot: Snapshot) -> None:
    """The limits every draft and version keeps, whatever else it lacks."""
    if found := problems(snapshot):
        raise found[0]


def is_script(path: str, content: str) -> bool:
    """Code an agent can run: under ``scripts/``, with the extension of a language or a shebang."""
    if is_binary(content):
        return False
    return (
        path.startswith("scripts/")
        or extension(path) in SCRIPT_EXTENSIONS
        or content.startswith("#!")
    )


# --- Validation -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Issue:
    code: str
    severity: str  # "error" blocks a proposal, "warning" does not
    path: str | None = None


def validate(snapshot: Snapshot) -> list[Issue]:
    """What a proposal checks: errors block it, warnings are shown."""
    issues: list[Issue] = []
    if not portable_slug(snapshot.slug):
        issues.append(Issue("slug.unportable", "error"))
    if not snapshot.name.strip():
        issues.append(Issue("name.missing", "error"))
    description = snapshot.description.strip()
    if not description:
        issues.append(Issue("description.missing", "error"))
    elif len(snapshot.description) > MAX_DESCRIPTION_LENGTH:
        issues.append(Issue("description.too_long", "error"))
    elif re.search(r"<[^>]*>", snapshot.description):
        issues.append(Issue("description.markup", "error"))
    if not snapshot.body.strip():
        issues.append(Issue("body.missing", "warning"))
    for path, content in sorted(snapshot.files.items()):
        if is_script(path, content) and path not in snapshot.body:
            issues.append(Issue("script.not_mentioned", "warning", path))
    return issues


# --- Diffs ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class FileChange:
    path: str
    status: str  # "added", "modified", "removed" or "unchanged"
    sha256: str | None  # of the new content; None once removed
    old_sha256: str | None
    script: bool
    added: int
    removed: int
    diff: str  # empty for an image: its bytes are not compared line by line
    binary: bool = False
    mime_type: str = "text/plain"
    size: int | None = None
    old_size: int | None = None
    # Each side of an image as its data URI, to look at what is reviewed.
    image: str | None = None
    old_image: str | None = None


def _lines(text: str | None) -> list[str]:
    return text.splitlines(keepends=True) if text else []


def file_change(path: str, old: str | None, new: str | None) -> FileChange:
    if old is None and new is None:
        raise ValueError("A file is on at least one side")
    if old is None:
        status = "added"
    elif new is None:
        status = "removed"
    else:
        status = "unchanged" if old == new else "modified"
    added = removed = 0
    diff = ""
    binary = any(text is not None and is_binary(text) for text in (old, new))
    if status != "unchanged" and not binary:
        lines = list(
            difflib.unified_diff(
                _lines(old), _lines(new), f"a/{path}", f"b/{path}", lineterm="\n", n=3
            )
        )
        lines = [line if line.endswith("\n") else line + "\n" for line in lines]
        diff = "".join(lines)
        added = sum(1 for line in lines[2:] if line.startswith("+"))
        removed = sum(1 for line in lines[2:] if line.startswith("-"))
    return FileChange(
        path=path,
        status=status,
        sha256=sha256(new) if new is not None else None,
        old_sha256=sha256(old) if old is not None else None,
        script=is_script(path, new if new is not None else old or ""),
        added=added,
        removed=removed,
        diff=diff,
        binary=binary,
        mime_type=mime_type(path, new if new is not None else old),
        size=size_of(new) if new is not None else None,
        old_size=size_of(old) if old is not None else None,
        image=to_api(new) if new is not None and is_binary(new) else None,
        old_image=to_api(old) if old is not None and is_binary(old) else None,
    )


def _order(change: FileChange) -> tuple[int, str]:
    # Scripts first, then the instructions, then the rest.
    rank = 0 if change.script else 1 if change.path == SKILL_FILE else 2
    return rank, change.path


def compare(old: Mapping[str, str], new: Mapping[str, str]) -> list[FileChange]:
    """Every file of either side, scripts first."""
    paths = set(old) | set(new)
    return sorted((file_change(path, old.get(path), new.get(path)) for path in paths), key=_order)


# --- What a script touches --------------------------------------------------

_NETWORK = [
    re.compile(p)
    for p in (
        r"\b(?:requests|httpx|aiohttp|urllib3?|http\.client|socket|websockets?|ftplib|smtplib"
        r"|paramiko|axios|XMLHttpRequest|net/http|Net::HTTP)\b",
        r"\bfetch\s*\(",
        r"(?:^|[\s;|&(`$])(?:curl|wget|nc|ssh|scp|sftp|rsync|ftp|telnet)\b",
        r"\b(?:https?|wss?|ftp)://[^\s'\"<>)`]+",
    )
]
_PROGRAMS = [
    re.compile(p)
    for p in (
        r"\bsubprocess\b",
        r"\bos\.(?:system|popen|exec\w*|spawn\w*)\b",
        r"\b(?:child_process|execSync|execFileSync|spawnSync|execFile|Deno\.run|Bun\.spawn)\b",
        r"(?<![\w.])(?:exec|eval|system|popen|spawn)\s*\(",
        r"\bRuntime\.getRuntime\b",
    )
]
_FILES = [
    re.compile(p)
    for p in (
        r"(?<![\w.])open\s*\(",
        r"\.(?:write_text|write_bytes|read_text|read_bytes|unlink|mkdir|rmdir|rename|touch)\s*\(",
        r"\bos\.(?:remove|unlink|rename|replace|makedirs|mkdir|rmdir|chmod|chown|walk|listdir)\b",
        r"\bshutil\.\w+",
        r"\bfs\.\w+",
        r"\b(?:readFileSync|writeFileSync|appendFileSync|readFile|writeFile|appendFile|rmSync)\b",
        r"(?:^|[\s;|&(])(?:rm|mv|cp|mkdir|rmdir|touch|chmod|chown|tee|dd|ln|find)\s",
        r"(?:^|[^<>&\d=])>>?\s*[\w./~$\"']",
    )
]
_SHELL_BUILTINS = {
    "", ":", "[", "[[", "]]", "alias", "break", "case", "cd", "continue", "declare", "do",
    "done", "echo", "elif", "else", "esac", "eval", "exit", "export", "false", "fi", "for",
    "function", "getopts", "if", "in", "local", "printf", "pwd", "read", "readonly",
    "return", "set", "shift", "source", "test", "then", "trap", "true", "type", "typeset",
    "unset", "until", "wait", "while", "{", "}", "(", ")", ";;",
}  # fmt: skip
MAX_HINTS = 20


@dataclass(frozen=True, slots=True)
class Hint:
    kind: str  # "files", "network" or "programs"
    line: int
    match: str


def _shell(path: str, content: str) -> bool:
    first = content.split("\n", 1)[0]
    return extension(path) in SHELL_EXTENSIONS or (
        first.startswith("#!") and re.search(r"\b(?:ba|z|fi|da|k)?sh\b", first) is not None
    )


def _add(found: dict[tuple[str, str], Hint], kind: str, line: int, match: str) -> None:
    match = match.strip()[:80]
    if match and (kind, match) not in found:
        found[(kind, match)] = Hint(kind, line, match)


def touches(path: str, content: str) -> list[Hint]:
    """What a script seems to touch: files, the network, other programs.

    A reading of the text with patterns, so a hint and never a guarantee: code can
    always do more than it shows.
    """
    found: dict[tuple[str, str], Hint] = {}
    shell = _shell(path, content)
    for number, line in enumerate(content.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or (stripped.startswith("#") and not stripped.startswith("#!")):
            continue
        if stripped.startswith("#!"):
            continue
        for kind, patterns in (("network", _NETWORK), ("programs", _PROGRAMS), ("files", _FILES)):
            for pattern in patterns:
                for match in pattern.finditer(line):
                    _add(found, kind, number, match.group(0).lstrip(" \t;|&(`$>"))
        if shell:
            for command in re.split(r"[;|&]+|\$\(|`", stripped):
                words = command.split()
                while words and "=" in words[0] and not words[0].startswith("="):
                    words.pop(0)
                if words and words[0] not in _SHELL_BUILTINS and not words[0].startswith("#"):
                    _add(found, "programs", number, words[0])
    hints = sorted(found.values(), key=lambda hint: (hint.kind, hint.line, hint.match))
    by_kind: dict[str, list[Hint]] = {}
    for hint in hints:
        by_kind.setdefault(hint.kind, []).append(hint)
    return [hint for kind in sorted(by_kind) for hint in by_kind[kind][:MAX_HINTS]]


def snapshot_of(
    slug: str, name: str, description: str, body: str, files: Iterable[tuple[str, str]]
) -> Snapshot:
    return Snapshot(slug, name, description, body, dict(files))
