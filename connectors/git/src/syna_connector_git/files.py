"""Which files of a repository are imported, and how a file becomes an item."""

import hashlib
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from urllib.parse import quote

from syna_connector_sdk import Item, ItemType

from .config import DOCUMENTATION_PATTERNS, GitConfig
from .remote import RemoteUrl

MARKDOWN = frozenset({"md", "mdx", "markdown"})
TEXT = frozenset({"rst", "adoc", "asciidoc", "txt", "text"})
#: Documentation files often written without an extension; read as plain text.
DOCUMENT_NAMES = ("readme", "changelog", "changes", "history", "contributing", "security")
REGULAR_FILE_MODES = frozenset({"100644", "100755"})
SYMLINK_MODE = "120000"
TITLE_LENGTH = 200
LFS_POINTER = b"version https://git-lfs.github.com/spec/"

LANGUAGES = {
    "py": "python",
    "pyi": "python",
    "js": "javascript",
    "mjs": "javascript",
    "cjs": "javascript",
    "jsx": "jsx",
    "ts": "typescript",
    "tsx": "tsx",
    "go": "go",
    "rs": "rust",
    "java": "java",
    "kt": "kotlin",
    "kts": "kotlin",
    "scala": "scala",
    "rb": "ruby",
    "php": "php",
    "cs": "csharp",
    "fs": "fsharp",
    "c": "c",
    "h": "c",
    "cc": "cpp",
    "cpp": "cpp",
    "cxx": "cpp",
    "hpp": "cpp",
    "m": "objectivec",
    "swift": "swift",
    "dart": "dart",
    "ex": "elixir",
    "exs": "elixir",
    "erl": "erlang",
    "hs": "haskell",
    "clj": "clojure",
    "lua": "lua",
    "r": "r",
    "pl": "perl",
    "sh": "bash",
    "bash": "bash",
    "zsh": "zsh",
    "ps1": "powershell",
    "sql": "sql",
    "graphql": "graphql",
    "proto": "protobuf",
    "tf": "hcl",
    "hcl": "hcl",
    "yaml": "yaml",
    "yml": "yaml",
    "json": "json",
    "toml": "toml",
    "ini": "ini",
    "xml": "xml",
    "html": "html",
    "css": "css",
    "scss": "scss",
    "vue": "vue",
    "svelte": "svelte",
}
LANGUAGE_BY_NAME = {"dockerfile": "dockerfile", "makefile": "makefile"}


@dataclass(frozen=True)
class TreeEntry:
    """One line of ``git ls-tree -r -l``."""

    path: str
    mode: str
    kind: str
    oid: str
    size: int | None


@dataclass(frozen=True)
class RepoFile:
    """A file selected for import."""

    key: str
    path: str
    oid: str
    size: int
    kind: str  # "documentation" or "code"

    @property
    def external_id(self) -> str:
        return external_id(self.key)


@dataclass
class Selection:
    """The files to import, by key, and what was left out with the reason."""

    files: dict[str, RepoFile] = field(default_factory=dict)
    too_large: list[str] = field(default_factory=list)
    over_limit: list[str] = field(default_factory=list)
    links: list[str] = field(default_factory=list)
    submodules: list[str] = field(default_factory=list)


def compile_patterns(patterns: Iterable[str]) -> re.Pattern[str] | None:
    """One case-insensitive regular expression matching any of the glob patterns.

    ``*`` matches within a folder, ``**`` across folders, ``?`` one character. A pattern
    without '/' matches the file name in any folder, like in ``.gitignore``; one with '/'
    matches the whole path from the root, and a trailing '/' means everything below.
    """
    parts = [_translate(pattern) for pattern in patterns if pattern.strip().strip("/")]
    if not parts:
        return None
    return re.compile("|".join(f"(?:{part})" for part in parts), re.IGNORECASE)


def _translate(pattern: str) -> str:
    pattern = pattern.strip().lstrip("/")
    if pattern.endswith("/"):
        pattern += "**"
    regex = "" if "/" in pattern else "(?:.*/)?"
    index = 0
    while index < len(pattern):
        if pattern.startswith("**/", index):
            regex += "(?:.*/)?"
            index += 3
        elif pattern.startswith("**", index):
            regex += ".*"
            index += 2
        elif pattern[index] == "*":
            regex += "[^/]*"
            index += 1
        elif pattern[index] == "?":
            regex += "[^/]"
            index += 1
        else:
            regex += re.escape(pattern[index])
            index += 1
    return regex


def path_key(identity: str, path: str) -> str:
    """Stable key of a file of a repository: the same address and path give the same key."""
    return hashlib.sha256(f"{identity}\n{path}".encode()).hexdigest()[:24]


def external_id(key: str) -> str:
    return f"file:{key}"


def select_files(entries: Iterable[TreeEntry], config: GitConfig, identity: str) -> Selection:
    """Apply the patterns and the limits of the connection to the files of a tree."""
    documentation = compile_patterns(DOCUMENTATION_PATTERNS) if config.documentation else None
    code = compile_patterns(config.code_paths) if config.code else None
    excluded = compile_patterns(config.exclude_paths)
    max_bytes = config.max_file_kb * 1024
    selection = Selection()
    candidates: list[tuple[str, TreeEntry]] = []
    for entry in entries:
        if entry.kind == "commit":
            selection.submodules.append(entry.path)
            continue
        if entry.kind != "blob":
            continue
        if documentation and documentation.fullmatch(entry.path):
            kind = "documentation"
        elif code and code.fullmatch(entry.path):
            kind = "code"
        else:
            continue
        if excluded and excluded.fullmatch(entry.path):
            continue
        if entry.mode == SYMLINK_MODE:
            selection.links.append(entry.path)
        elif entry.mode in REGULAR_FILE_MODES:
            candidates.append((kind, entry))
    # Documentation first, so a code pattern matching too much never pushes it out.
    candidates.sort(key=lambda pair: (pair[0] != "documentation", pair[1].path))
    for kind, entry in candidates:
        size = entry.size or 0
        if size > max_bytes:
            selection.too_large.append(entry.path)
        elif len(selection.files) >= config.max_files:
            selection.over_limit.append(entry.path)
        else:
            key = path_key(identity, entry.path)
            selection.files[key] = RepoFile(key, entry.path, entry.oid, size, kind)
    return selection


def unreadable_reason(content: bytes) -> str | None:
    """Why a file cannot be imported as text, or None when it can."""
    if content.startswith(LFS_POINTER):
        return "lfs"
    if b"\0" in content[:8000]:
        return "binary"
    return None


def describe_skipped(
    selection: Selection,
    config: GitConfig,
    *,
    binary: Sequence[str] = (),
    lfs: Sequence[str] = (),
) -> str | None:
    """What was left out, in one plain sentence, or None when nothing was."""
    parts = []
    if selection.too_large:
        parts.append(_count(selection.too_large, f"larger than {config.max_file_kb} KB"))
    if selection.over_limit:
        parts.append(_count(selection.over_limit, f"beyond the limit of {config.max_files} files"))
    if binary:
        parts.append(_count(binary, "that are binary"))
    if lfs:
        parts.append(_count(lfs, "stored in Git LFS (only their pointer is in the repository)"))
    if selection.links:
        parts.append(_count(selection.links, "that are symbolic links (never followed)"))
    if selection.submodules:
        parts.append(_count(selection.submodules, "that are submodules (never fetched)", "entry"))
    if not parts:
        return None
    return "Not imported: " + "; ".join(parts) + "."


def _count(paths: Sequence[str], reason: str, noun: str = "file") -> str:
    plural = noun if len(paths) == 1 else ("entries" if noun == "entry" else f"{noun}s")
    shown = ", ".join(paths[:3])
    more = f" and {len(paths) - 3} more" if len(paths) > 3 else ""
    return f"{len(paths)} {plural} {reason} ({shown}{more})"


def default_web_template(remote: RemoteUrl) -> str | None:
    """How the well-known hosts show a file, or None when the host is unknown."""
    base = remote.web_url
    host = remote.host
    labels = set(host.split("."))
    if host == "github.com":
        return f"{base}/blob/{{branch}}/{{path}}"
    if host == "bitbucket.org":
        return f"{base}/src/{{branch}}/{{path}}"
    if (host == "dev.azure.com" or host.endswith(".visualstudio.com")) and "/_git/" in base:
        return f"{base}?path=/{{path}}&version=GB{{branch}}"
    if host == "gitlab.com" or "gitlab" in labels:
        return f"{base}/-/blob/{{branch}}/{{path}}"
    if host == "codeberg.org" or labels & {"gitea", "forgejo", "codeberg"}:
        return f"{base}/src/branch/{{branch}}/{{path}}"
    return None


def web_template(config: GitConfig, remote: RemoteUrl) -> str | None:
    return config.web_url_template or default_web_template(remote)


def file_link(template: str | None, remote: RemoteUrl, branch: str, path: str) -> str:
    if template is None:
        return remote.web_url
    # Plain replacement, never str.format: the template comes from the settings.
    return template.replace("{branch}", quote(branch, safe="/")).replace(
        "{path}", quote(path, safe="/")
    )


def file_item(
    file: RepoFile,
    content: bytes,
    *,
    config: GitConfig,
    remote: RemoteUrl,
    branch: str,
    commit: str,
) -> Item:
    """The item of an imported file. Its text is source content: kept as it is."""
    text = content.decode("utf-8", errors="replace").removeprefix("﻿")
    name = file.path.rsplit("/", 1)[-1]
    extension = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    title = None
    if extension in MARKDOWN:
        title = markdown_title(text)
        body, body_format = f"{_path_line(file.path)}\n\n{text}", "markdown"
    elif extension in TEXT or (not extension and name.lower().startswith(DOCUMENT_NAMES)):
        if extension == "rst":
            title = rst_title(text)
        elif extension in ("adoc", "asciidoc"):
            title = asciidoc_title(text)
        body, body_format = f"Path: {file.path}\n\n{text}", "text"
    else:
        language = LANGUAGES.get(extension) or LANGUAGE_BY_NAME.get(name.lower(), "")
        body, body_format = f"{_path_line(file.path)}\n\n{fenced(text, language)}", "markdown"
    return Item(
        external_id=file.external_id,
        type=ItemType.DOCUMENT,
        title=(title or name)[:TITLE_LENGTH],
        body=body,
        body_format=body_format,
        url=file_link(web_template(config, remote), remote, branch, file.path),
        restricted=config.visibility == "restricted",
        metadata={
            "repository": remote.web_url,
            "branch": branch,
            "path": file.path,
            "commit": commit,
            "kind": file.kind,
        },
    )


def _path_line(path: str) -> str:
    return f"Path: {path}" if "`" in path else f"Path: `{path}`"


def fenced(text: str, language: str) -> str:
    """A Markdown code block whose fence no backtick run of the text can close."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}{language}\n{text.rstrip(chr(10))}\n{fence}"


def markdown_title(text: str) -> str | None:
    """The first heading of a Markdown text, outside front matter and code blocks."""
    lines = text.splitlines()
    start = 0
    if lines and lines[0].strip() == "---":
        for index in range(1, len(lines)):
            if lines[index].strip() in ("---", "..."):
                start = index + 1
                break
    fence: str | None = None
    previous = ""
    for line in lines[start:]:
        stripped = line.strip()
        marker = re.match(r"(`{3,}|~{3,})", stripped)
        if fence is not None:
            if marker and stripped.startswith(fence):
                fence = None
            continue
        if marker:
            fence = marker.group(1)
            previous = ""
            continue
        heading = re.match(r"#{1,6}\s+(.+?)\s*#*\s*$", stripped)
        if heading and not line.startswith("    "):
            return _clean(heading.group(1))
        if previous and re.fullmatch(r"=+|-+", stripped) and not previous.startswith("    "):
            return _clean(previous)
        previous = stripped
    return None


def rst_title(text: str) -> str | None:
    """The first section title of a reStructuredText document."""
    lines = text.splitlines()
    for index, line in enumerate(lines[:-1]):
        title = line.strip()
        underline = lines[index + 1].strip()
        if (
            title
            and re.fullmatch(r"([=\-~^\"'`#*+:.])\1+", title) is None
            and re.fullmatch(r"([=\-~^\"'`#*+:.])\1+", underline)
            and len(underline) >= len(title)
        ):
            return _clean(title)
    return None


def asciidoc_title(text: str) -> str | None:
    """The document title or first section title of an AsciiDoc document."""
    for line in text.splitlines():
        heading = re.match(r"={1,6}\s+(.+?)\s*$", line)
        if heading:
            return _clean(heading.group(1))
    return None


def _clean(title: str) -> str | None:
    return " ".join(title.split()) or None
