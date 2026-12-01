"""Which files of a repository are imported, and how a file becomes an item.

Every pattern is a glob matched against the path of a file inside the repository, ignoring
case: ``*`` stays inside one folder, ``**`` crosses folders, ``{a,b}`` offers alternatives. A
pattern without a slash matches the name of a file at any depth, so ``README*`` finds the
README of every package of a monorepo.
"""

import re
from collections import Counter
from collections.abc import Iterable
from typing import Any
from urllib.parse import quote

from syna_connector_sdk import Item

from .config import GitHubConfig
from .mapping import Repository, files_scope

#: What the ``documentation`` option imports. Exclusions below still apply.
DOCUMENTATION_PATTERNS = (
    "README*",
    "CHANGELOG*",
    "CONTRIBUTING*",
    "docs/**",
    "doc/**",
    "adr/**",
    "**/*.md",
    "**/*.mdx",
    "**/*.rst",
    "**/*.adoc",
)

#: Extensions of source files, with the language named on the fence that wraps their text.
LANGUAGES = {
    "py": "python",
    "js": "javascript",
    "mjs": "javascript",
    "jsx": "jsx",
    "ts": "typescript",
    "tsx": "tsx",
    "go": "go",
    "rs": "rust",
    "java": "java",
    "kt": "kotlin",
    "scala": "scala",
    "rb": "ruby",
    "php": "php",
    "c": "c",
    "h": "c",
    "cc": "cpp",
    "cpp": "cpp",
    "hpp": "cpp",
    "cs": "csharp",
    "swift": "swift",
    "sh": "bash",
    "bash": "bash",
    "sql": "sql",
    "lua": "lua",
    "r": "r",
    "dart": "dart",
    "ex": "elixir",
    "exs": "elixir",
    "html": "html",
    "css": "css",
    "scss": "scss",
    "vue": "vue",
    "svelte": "svelte",
    "json": "json",
    "yaml": "yaml",
    "yml": "yaml",
    "toml": "toml",
    "xml": "xml",
    "tf": "hcl",
    "proto": "protobuf",
    "graphql": "graphql",
}
_MARKDOWN = {"md", "markdown", "mdx"}
_FRONT_MATTER = re.compile(r"\A---[ \t]*\n.*?\n---[ \t]*(?:\n|\Z)", re.S)
_HEADING = re.compile(r"#{1,6}[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$")
_MAX_TITLE = 300


class PathFilter:
    """Decides whether a path is imported, and as what."""

    def __init__(self, config: GitHubConfig) -> None:
        self._documentation = _compile(DOCUMENTATION_PATTERNS) if config.documentation else None
        self._code = _compile(config.code_paths) if config.code and config.code_paths else None
        self._excluded = _compile(config.exclude_paths)

    def classify(self, path: str) -> str | None:
        """``"document"``, ``"code"``, or None when the file is left out."""
        if self._excluded.match(path):
            return None
        if self._documentation and self._documentation.match(path):
            return "document"
        if self._code and self._code.match(path):
            return "code"
        return None

    def prunes(self, directory: str) -> bool:
        """Whether nothing inside the folder can be imported, so it need not be read."""
        return bool(self._excluded.match(f"{directory}/x"))


def select_files(
    entries: Iterable[dict[str, Any]], config: GitHubConfig
) -> tuple[list[dict[str, Any]], Counter[str]]:
    """The tree entries to import, sorted by path, and how many were left out and why.

    Files that merely do not match the patterns are not counted: only the ones the admin
    would expect to see.
    """
    found, skipped = eligible_files(entries, config)
    chosen = found[: config.max_files_per_repository]
    if len(found) > len(chosen):
        skipped["over_limit"] = len(found) - len(chosen)
    return chosen, skipped


def eligible_files(
    entries: Iterable[dict[str, Any]], config: GitHubConfig
) -> tuple[list[dict[str, Any]], Counter[str]]:
    """The tree entries that match and fit the size limit, sorted by path, before the cap.

    The cap keeps the first ones: ``select_files`` is this list cut at the limit.
    """
    filter_ = PathFilter(config)
    skipped: Counter[str] = Counter()
    found = []
    for entry in sorted(entries, key=lambda entry: entry["path"]):
        if entry.get("mode") == "120000" or not filter_.classify(entry["path"]):
            continue  # symbolic links hold a path, not content
        if entry.get("size", 0) > config.max_file_size_kb * 1024:
            skipped["too_large"] += 1
        else:
            found.append(entry)
    return found, skipped


def describe_skipped(skipped: Counter[str], config: GitHubConfig) -> list[str]:
    """Plain-language sentences for what ``select_files`` or the reading of files left out."""
    sentences = []
    if skipped["too_large"]:
        sentences.append(
            f"Skipped {_files(skipped['too_large'])} larger than {config.max_file_size_kb} KB."
        )
    if skipped["over_limit"]:
        sentences.append(
            f"Skipped {_files(skipped['over_limit'])} beyond the limit of "
            f"{config.max_files_per_repository} per repository."
        )
    if skipped["binary"]:
        sentences.append(f"Skipped {_files(skipped['binary'])} that could not be read as text.")
    return sentences


def file_item(
    repository: Repository,
    branch: str,
    path: str,
    blob_sha: str,
    content: bytes,
    kind: str,
    *,
    restricted: bool = False,
) -> Item | None:
    """The item of a file, or None when its content is not text."""
    if b"\0" in content[:8192]:
        return None
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None
    text = text.replace("\r\n", "\n")
    name = path.rsplit("/", 1)[-1]
    extension = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    metadata: dict[str, Any] = {
        "repository": repository.full_name,
        "path": path,
        "branch": branch,
        "sha": blob_sha,
    }
    title = name
    if extension in _MARKDOWN:
        body, body_format = _FRONT_MATTER.sub("", text, count=1), "markdown"
        title = _first_heading(body) or name
    elif extension in LANGUAGES:
        language = LANGUAGES[extension]
        metadata["language"] = language
        body, body_format = _fenced(text, language), "markdown"
    else:
        body, body_format = text, "text"
    return Item(
        external_id=file_external_id(repository, path),
        type=kind,
        title=title[:_MAX_TITLE],
        body=body,
        body_format=body_format,
        url=f"{repository.html_url}/blob/{quote(branch, safe='/')}/{quote(path, safe='/')}",
        parent_external_id=files_scope(repository.id),
        parent_is_scope=True,
        restricted=restricted,
        metadata=metadata,
    )


def file_external_id(repository: Repository, path: str) -> str:
    """Identifier of a file: the numeric id of the repository and the path.

    It does not depend on the branch or on the name of the repository.
    """
    return f"{repository.id}:file:{path}"


def _compile(patterns: Iterable[str]) -> re.Pattern[str]:
    regexes = [_glob(expanded) for pattern in patterns for expanded in _braces(pattern.strip())]
    return re.compile("|".join(regexes) if regexes else r"(?!)", re.IGNORECASE | re.DOTALL)


def _braces(pattern: str) -> list[str]:
    found = re.search(r"\{([^{}]*)\}", pattern)
    if not found:
        return [pattern]
    return [
        expanded
        for option in found.group(1).split(",")
        for expanded in _braces(pattern[: found.start()] + option + pattern[found.end() :])
    ]


def _glob(pattern: str) -> str:
    pattern = pattern.lstrip("/")
    regex, index = [], 0
    while index < len(pattern):
        if pattern.startswith("**/", index):
            regex.append("(?:.*/)?")
            index += 3
        elif pattern.startswith("**", index):
            regex.append(".*")
            index += 2
        elif pattern[index] == "*":
            regex.append("[^/]*")
            index += 1
        elif pattern[index] == "?":
            regex.append("[^/]")
            index += 1
        else:
            regex.append(re.escape(pattern[index]))
            index += 1
    prefix = "" if "/" in pattern else "(?:.*/)?"
    return f"(?:{prefix}{''.join(regex)})\\Z"


def _first_heading(markdown: str) -> str | None:
    fence = None
    for line in markdown.splitlines():
        stripped = line.lstrip()
        if stripped.startswith(("```", "~~~")):
            fence = None if fence == stripped[:3] else fence or stripped[:3]
        elif fence is None and (heading := _HEADING.match(line)):
            return heading.group(1).strip()
    return None


def _fenced(text: str, language: str) -> str:
    """Source code as a Markdown block, with a fence longer than any run of backticks in it."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}{language}\n{text.rstrip()}\n{fence}\n"


def _files(count: int) -> str:
    return f"{count} file" if count == 1 else f"{count} files"
