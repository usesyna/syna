"""What an archive becomes: the page tree, the files to store and every problem found.

The same code serves the dry run and the import itself: :func:`build_plan`
reads the archive and renders every page once with placeholder targets, which
tells which files are linked and what will be degraded; the import renders
the pages again with the ids of what it created. Both runs are deterministic,
so the analysis announces exactly what the import does.

Notion (export as "Markdown & CSV")
-----------------------------------
File and folder names end with a 32-hex id, which is dropped from titles. A
page ``Name <id>.md`` keeps its children in the folder ``Name <id>/``; a
database is ``Name <id>.csv`` (or ``Name <id>_all.csv``, preferred) with its
row pages in ``Name <id>/``. The first ``# Title`` line of a page is its title.
A database becomes a database: the type of each column is read from its cells
(:mod:`syna.imports.tables`), each row keeps its page, and columns that link rows
of one exported database become relations. Relative links and ``notion.so`` links
to exported pages become links between the new pages.

Obsidian (a vault folder, zipped)
---------------------------------
Folders become parent pages. Front matter: ``title`` names the page,
``aliases`` are extra names for ``[[wikilinks]]``, and ``tags`` with every
other key are shown in a small properties table at the top of the page.
``[[Note]]``, ``[[Note|alias]]`` and ``[[Note#Heading]]`` become page links;
``![[image.png]]`` an image, ``![[file.pdf]]`` a link to the stored file and
``![[Note]]`` a link to that page (reported as degraded). Hidden folders
(``.obsidian``, ``.trash``) are not imported.

Both: images and files referenced by a page are stored as attachments, one
copy for each page that links them, so that each copy follows the level,
trash and purge of its page. Files nobody links to are stored too and listed
at the end of the page of their folder. Links that cannot be resolved keep
their text and are reported.
"""

import csv
import datetime as dt
import enum
import posixpath
import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import unquote, urlsplit

import yaml

from syna.files.extract import decode
from syna.imports import tables
from syna.imports.archive import Archive, Entry, Issue
from syna.pages.markdown import (
    PAGE_LINK_PREFIX,
    Image,
    Json,
    markdown_blocks,
    page_content,
    safe_image,
    safe_link,
    table_block,
    take_inserted_answer,
)

MAX_TITLE_LENGTH = 255
_FRONT_MATTER_MAX = 64 * 1024
_PROPERTY_MAX = 500

_NOTION_ID = re.compile(r"(?<!\s)\s+([0-9a-f]{32})$")
_NOTION_URL = re.compile(r"notion\.(?:so|site)/.*?([0-9a-f]{32})(?:[?#]|$)")
_FRONT_MATTER = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
_TITLE_LINE = re.compile(r"\A\s*#[ \t]+(.+?)[ \t#]*(?:\r?\n|\Z)")
_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
MARKDOWN_EXTENSIONS = (".md", ".markdown")
# Shown inline by the attachments endpoint; other images are linked as files.
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp")
# The key of the import's root page.
ROOT_KEY = "/"


class ImportFormat(enum.StrEnum):
    NOTION = "notion"
    OBSIDIAN = "obsidian"


@dataclass
class PlannedPage:
    # The archive path of its source, or of its folder followed by "/".
    key: str
    title: str
    # Key of the parent page; None for pages directly under the import's root page.
    parent: str | None
    # A row without a page in the archive has no source.
    kind: Literal["markdown", "database", "folder", "row"]
    source: str | None = None
    # Stored files nobody links to, listed at the end of this page.
    files: list[str] = field(default_factory=list)


@dataclass
class Plan:
    format: ImportFormat
    root_title: str
    pages: list[PlannedPage]
    # Archive paths of the files to store as attachments.
    attachments: list[str]
    attachment_bytes: int
    skipped: list[Issue]
    degraded: list[Issue]
    # Stored files nobody links to that sit at the top of the archive: on the root page.
    root_files: list[str] = field(default_factory=list)
    # The pages that get a copy of each stored file: those linking it, else its folder's.
    file_pages: dict[str, list[str]] = field(default_factory=dict)
    index: "_Index | None" = None
    oversized: dict[str, str] = field(default_factory=dict)
    # What each page of kind "database" holds, by its key.
    table_of: dict[str, tables.Table] = field(default_factory=dict)
    table_issues: list[Issue] = field(default_factory=list)

    def row_key(self, notion_id: str) -> str | None:
        """The key of the row whose page has this id in the export."""
        assert self.index is not None
        return self.index.row_key(notion_id)

    def render(
        self, *, page_url: Callable[[str], str], file_url: Callable[[str, str], str]
    ) -> tuple[dict[str, Json], Json, list[Issue], set[str]]:
        """Page and root content, degraded entries, and pages with inserted answers.

        ``file_url`` takes the path of a file and the key of the page linking it.
        """
        assert self.index is not None
        renderer = _Renderer(self.format, self.index, self.oversized, page_url, file_url)
        contents = {
            page.key: renderer.render(page) for page in self.pages if page.kind != "database"
        }
        root = renderer.render(
            PlannedPage(ROOT_KEY, self.root_title, None, "folder", files=self.root_files)
        )
        return (
            contents,
            root,
            _unique([*self.table_issues, *renderer.degraded]),
            renderer.marked_pages,
        )

    def read(self, path: str) -> bytes:
        assert self.index is not None
        return self.index.files[path].read()

    @property
    def stored_bytes(self) -> int:
        """What storing the files takes, with a copy for each page that links one."""
        assert self.index is not None
        return sum(
            self.index.files[path].size * len(self.file_pages[path]) for path in self.attachments
        )

    @property
    def databases(self) -> int:
        return sum(1 for page in self.pages if page.kind == "database")

    def summary(self) -> dict[str, Any]:
        """The numbers announced by the dry run, root page included."""
        return {
            "pages": len(self.pages) + 1,
            "databases": self.databases,
            "attachments": len(self.attachments),
            "attachment_bytes": self.attachment_bytes,
            "skipped": [issue.as_dict() for issue in self.skipped],
            "degraded": [issue.as_dict() for issue in self.degraded],
        }


def _stem(path: str) -> str:
    return posixpath.splitext(posixpath.basename(path))[0]


def clean_title(name: str) -> str:
    """A Notion file name without its trailing id; never empty."""
    title = _NOTION_ID.sub("", name).strip()
    return (title or "Untitled")[:MAX_TITLE_LENGTH]


def detect_format(paths: list[str]) -> ImportFormat:
    sources = [path for path in paths if path.lower().endswith((*MARKDOWN_EXTENSIONS, ".csv"))]
    with_id = [path for path in sources if _NOTION_ID.search(_stem(path).removesuffix("_all"))]
    if sources and len(with_id) * 2 >= len(sources):
        return ImportFormat.NOTION
    return ImportFormat.OBSIDIAN


def _is_markdown(path: str) -> bool:
    return path.lower().endswith(MARKDOWN_EXTENSIONS)


def _is_image(path: str) -> bool:
    return path.lower().endswith(IMAGE_EXTENSIONS)


# --- Front matter -----------------------------------------------------------


def _property(value: Any, budget: list[int], depth: int = 0) -> str:
    """A front matter value as short text; aliases and deep nesting cannot blow it up."""
    if budget[0] <= 0 or depth > 3:
        return "…"
    if isinstance(value, list | tuple):
        parts = []
        for item in value:
            parts.append(_property(item, budget, depth + 1))
            if budget[0] <= 0:
                break
        text = ", ".join(parts)
    elif isinstance(value, dict):
        parts = []
        for key, item in value.items():
            parts.append(f"{key}: {_property(item, budget, depth + 1)}")
            if budget[0] <= 0:
                break
        text = "; ".join(parts)
    elif isinstance(value, dt.date | dt.datetime):
        text = value.isoformat()
    elif value is None:
        text = ""
    else:
        text = str(value)
    budget[0] -= len(text)
    return text[:_PROPERTY_MAX]


def _names(value: Any) -> list[str]:
    if isinstance(value, str):
        return [part.strip() for part in re.split(r"[,\n]", value) if part.strip()]
    if isinstance(value, list):
        return [str(item).strip() for item in value if isinstance(item, str | int) and str(item)]
    return []


@dataclass
class FrontMatter:
    title: str | None = None
    aliases: list[str] = field(default_factory=list)
    properties: list[tuple[str, str]] = field(default_factory=list)
    problem: str | None = None


def split_front_matter(text: str) -> tuple[FrontMatter, str]:
    match = _FRONT_MATTER.match(text)
    if match is None:
        return FrontMatter(), text
    body = text[match.end() :]
    raw = match.group(1)
    if len(raw) > _FRONT_MATTER_MAX:
        return FrontMatter(problem="The front matter is too long and was left out"), body
    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError:
        return FrontMatter(problem="The front matter could not be read and was left out"), body
    if data is None:
        return FrontMatter(), body
    if not isinstance(data, dict):
        return FrontMatter(problem="The front matter could not be read and was left out"), body
    front = FrontMatter()
    title = data.pop("title", None)
    if isinstance(title, str | int | float) and str(title).strip():
        front.title = str(title).strip()[:MAX_TITLE_LENGTH]
    front.aliases = _names(data.pop("aliases", None) or data.pop("alias", None))
    tags = data.pop("tags", None) or data.pop("tag", None)
    if tags:
        front.properties.append(("Tags", ", ".join(_names(tags) or [_property(tags, [2000])])))
    if front.aliases:
        front.properties.append(("Aliases", ", ".join(front.aliases)))
    for key, value in data.items():
        front.properties.append((str(key)[:_PROPERTY_MAX], _property(value, [2000])))
    return front, body


# --- Building the tree ------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Target:
    kind: Literal["page", "file"]
    key: str


class _Index:
    """Everything a link may point to, for one archive."""

    def __init__(self, files: dict[str, Entry], pages: dict[str, PlannedPage]) -> None:
        self.files = files
        self.pages = pages
        self.by_path: dict[str, Target] = {}
        self.by_name: dict[str, list[Target]] = defaultdict(list)
        self.aliases: dict[str, Target] = {}
        self.notion_ids: dict[str, Target] = {}
        # The names of the columns of each table, folded.
        self.columns: dict[str, set[str]] = {}

    def add(self, path: str, target: Target) -> None:
        self.by_path[path] = target
        name = posixpath.basename(path).lower()
        self.by_name[name].append(target)
        if _is_markdown(path):
            self.by_name[_stem(path).lower()].append(target)
        notion_id = _NOTION_ID.search(_stem(path).removesuffix("_all"))
        if notion_id:
            self.notion_ids.setdefault(notion_id.group(1), target)

    def row_key(self, notion_id: str) -> str | None:
        target = self.notion_ids.get(notion_id)
        if target is None or target.kind != "page":
            return None
        return target.key if self.pages[target.key].kind == "row" else None

    def by_basename(self, name: str, base_dir: str) -> Target | None:
        candidates = self.by_name.get(name.lower(), [])
        if not candidates:
            return None

        def rank(target: Target) -> tuple[int, int, str]:
            path = target.key if target.kind == "file" else self.pages[target.key].source or ""
            near = 0 if posixpath.dirname(path) == base_dir else 1
            return near, path.count("/"), path

        return min(candidates, key=rank)


class _Renderer:
    """Renders the pages of a plan; collects the files they link and what is degraded."""

    def __init__(
        self,
        plan_format: ImportFormat,
        index: _Index,
        oversized: dict[str, str],
        page_url: Callable[[str], str],
        file_url: Callable[[str, str], str],
    ) -> None:
        self.format = plan_format
        self.index = index
        self.oversized = oversized
        self.page_url = page_url
        self.file_url = file_url
        # Each linked file and the pages that link it, in order.
        self.referenced: dict[str, list[str]] = {}
        self.degraded: list[Issue] = []
        self.marked_pages: set[str] = set()
        self.current: str = ""

    def _lookup(self, target: str, base_dir: str, wiki: bool) -> Target | None:
        if wiki:
            name = re.split(r"[#^]", target, maxsplit=1)[0].strip()
            if not name:
                return None
            for candidate in (name, f"{name}.md"):
                found = self.index.by_path.get(posixpath.normpath(candidate))
                if found:
                    return found
            return self.index.by_basename(
                posixpath.basename(name), base_dir
            ) or self.index.aliases.get(name.lower())
        path = unquote(urlsplit(target).path)
        if not path:
            return None
        for base in (base_dir, ""):
            joined = posixpath.normpath(posixpath.join(base, path))
            if joined.startswith(".."):
                continue
            for candidate in (joined, f"{joined}.md"):
                if candidate in self.index.by_path:
                    return self.index.by_path[candidate]
        if self.format is ImportFormat.OBSIDIAN:
            return self.index.by_basename(posixpath.basename(path), base_dir)
        return None

    def _resolve(self, source: str, target: str, wiki: bool) -> Target | Literal[False] | None:
        """The target of a link; None when it is not internal, False when it is missing."""
        target = target.strip()
        if not target or target.startswith("#"):
            return None
        if not wiki and _SCHEME.match(target):
            notion = _NOTION_URL.search(target) if self.format is ImportFormat.NOTION else None
            return self.index.notion_ids.get(notion.group(1)) if notion else None
        found = self._lookup(target, posixpath.dirname(source), wiki)
        if found is not None and found.kind == "file" and found.key in self.oversized:
            self.degraded.append(Issue(source, self.oversized[found.key]))
            return False
        return found if found is not None else False

    def _href(self, found: Target) -> str:
        if found.kind == "page":
            return self.page_url(found.key)
        pages = self.referenced.setdefault(found.key, [])
        if self.current not in pages:
            pages.append(self.current)
        return self.file_url(found.key, self.current)

    def link_resolver(self, source: str) -> Callable[[str, bool], str | None]:
        def link(target: str, wiki: bool) -> str | None:
            found = self._resolve(source, target, wiki)
            if found is None:
                return None if wiki else safe_link(target)
            if found is False:
                if not target.strip().startswith("#"):
                    self.degraded.append(
                        Issue(
                            source,
                            f"Link to “{unquote(target.strip())}” kept as text: not in the export",
                        )
                    )
                return None
            return self._href(found)

        return link

    def image_resolver(self, source: str) -> Callable[[str, bool], Image | None]:
        def image(target: str, wiki: bool) -> Image | None:
            found = self._resolve(source, target, wiki)
            if found is None:
                return None if wiki else safe_image(target)
            if found is False:
                return None  # the link fallback reports it
            if found.kind == "page":
                self.degraded.append(
                    Issue(source, f"Embedded note “{target.strip()}” is shown as a link")
                )
                return None
            if not _is_image(found.key):
                return None  # a file: linked by the fallback
            return Image(self._href(found), posixpath.basename(found.key))

        return image

    def render(self, page: PlannedPage) -> Json:
        self.current = page.key
        blocks: list[Json] = []
        if page.kind in ("markdown", "row") and page.source:
            blocks = self._markdown(page)
        if page.files:
            listing = "\n".join(
                f"- [{_link_text(posixpath.basename(path))}](<{self._href(Target('file', path))}>)"
                for path in page.files
            )
            blocks += markdown_blocks(listing)
        return page_content(blocks)

    def _markdown(self, page: PlannedPage) -> list[Json]:
        source = page.source or ""
        text = decode(self.index.files[source].read())
        blocks: list[Json] = []
        if self.format is ImportFormat.OBSIDIAN:
            front, text = split_front_matter(text)
            if front.problem:
                self.degraded.append(Issue(source, front.problem))
            if front.properties:
                blocks.append(table_block([["Property", "Value"], *map(list, front.properties)]))
        else:
            match = _TITLE_LINE.match(text)
            if match:
                text = text[match.end() :]
            elif (header := _FRONT_MATTER.match(text)) and take_inserted_answer(
                text[header.end() :]
            )[1]:
                text = text[header.end() :]
            if page.kind == "row":
                _, text = tables.split_values(text, self.index.columns[page.parent or ""])
        text, marked = take_inserted_answer(text)
        if marked:
            self.marked_pages.add(page.key)
        blocks += markdown_blocks(
            text,
            link=self.link_resolver(source),
            image=self.image_resolver(source),
            wikilinks=self.format is ImportFormat.OBSIDIAN,
        )
        return blocks


def _link_text(name: str) -> str:
    return re.sub(r"([\\`*_\[\]<>])", r"\\\1", name)


def _hidden(path: str) -> str | None:
    """The first hidden folder or file of a path (``.obsidian``), if any."""
    parts = path.split("/")
    for depth, part in enumerate(parts):
        if part.startswith("."):
            return "/".join(parts[: depth + 1])
    return None


def _common_root(paths: list[str]) -> str | None:
    tops = {path.split("/", 1)[0] for path in paths}
    if len(tops) == 1 and all("/" in path for path in paths):
        return tops.pop()
    return None


def build_plan(
    archive: Archive,
    *,
    archive_name: str,
    plan_format: ImportFormat | None,
    max_file_bytes: int,
) -> Plan:
    """Analyze an archive: the page tree, the files to store and every problem found."""
    skipped = list(archive.skipped)
    paths = sorted(archive.entries)
    root = _common_root(paths) if paths else None
    files: dict[str, Entry] = {}
    hidden: dict[str, int] = {}
    for path in paths:
        relative = path[len(root) + 1 :] if root else path
        folder = _hidden(relative)
        if folder is not None:
            hidden[folder] = hidden.get(folder, 0) + 1
            continue
        files[relative] = archive.entries[path]
    for folder, count in sorted(hidden.items()):
        reason = (
            "Obsidian settings are not imported"
            if folder == ".obsidian"
            else "Hidden files are not imported"
        )
        skipped.append(Issue(folder, reason if count == 1 else f"{reason} ({count} files)"))

    plan_format = plan_format or detect_format(list(files))
    notion = plan_format is ImportFormat.NOTION
    if root:
        root_title = clean_title(root)
    else:
        stem = posixpath.splitext(archive_name)[0]
        root_title = "Notion import" if notion else clean_title(stem)

    pages: dict[str, PlannedPage] = {}
    owners: dict[str, str] = {}  # folder -> key of the page that owns it (Notion)
    csv_paths = [path for path in files if path.lower().endswith(".csv")]
    for path in csv_paths:
        stem = _stem(path)
        if not stem.endswith("_all") and f"{posixpath.splitext(path)[0]}_all.csv" in files:
            continue  # the current view; the full table is the _all file
        folder = posixpath.join(posixpath.dirname(path), stem.removesuffix("_all"))
        pages[path] = PlannedPage(path, clean_title(stem.removesuffix("_all")), None, "database")
        pages[path].source = path
        if notion:
            owners[folder] = path
    for path in files:
        if not _is_markdown(path):
            continue
        title = clean_title(_stem(path)) if notion else _stem(path)[:MAX_TITLE_LENGTH] or "Untitled"
        head = files[path].read()[:4096] if notion else b""
        if notion:
            match = _TITLE_LINE.match(decode(head))
            if match:
                title = match.group(1).strip()[:MAX_TITLE_LENGTH] or title
        pages[path] = PlannedPage(path, title, None, "markdown", source=path)
        if notion:
            owners.setdefault(posixpath.splitext(path)[0], path)

    others = [
        path for path in files if not _is_markdown(path) and not path.lower().endswith(".csv")
    ]
    oversized = {
        path: f"The file is larger than the upload limit of {max_file_bytes // 2**20} MB"
        for path in others
        if files[path].size > max_file_bytes
    }
    for path, reason in oversized.items():
        skipped.append(Issue(path, reason))

    def parent_of(path: str) -> str | None:
        folder = posixpath.dirname(path)
        if not folder:
            return None
        if folder in owners and owners[folder] != path:
            return owners[folder]
        key = folder + "/"
        if key not in pages:
            pages[key] = PlannedPage(key, clean_title(posixpath.basename(folder)), None, "folder")
            pages[key].parent = parent_of(folder)
        return key

    for page in list(pages.values()):
        if page.kind != "folder":
            page.parent = parent_of(page.source or page.key)
    unreadable: list[Issue] = []
    planned = _plan_tables(files, pages, notion, unreadable)
    stored_files = [path for path in others if path not in oversized]

    index = _Index(files, pages)
    for page in pages.values():
        if page.source:
            index.add(page.source, Target("page", page.key))
    for path in csv_paths:
        if path not in pages:
            index.by_path[path] = Target("page", f"{posixpath.splitext(path)[0]}_all.csv")
    index.columns = {
        key: {name.casefold() for name in header} for key, (header, _) in planned.items()
    }
    found_tables = _type_tables(planned, pages, index)
    for path in stored_files:
        index.add(path, Target("file", path))
    if not notion:
        for path, page in pages.items():
            if page.kind == "markdown" and page.source:
                front, _ = split_front_matter(decode(files[page.source].read()[:_FRONT_MATTER_MAX]))
                if front.title:
                    page.title = front.title
                for alias in front.aliases:
                    index.aliases.setdefault(alias.lower(), Target("page", path))

    renderer = _Renderer(
        plan_format,
        index,
        oversized,
        page_url=lambda key: f"{PAGE_LINK_PREFIX}{key}",
        file_url=lambda path, _: f"/files/{path}",
    )
    for page in _ordered(pages):
        if page.kind != "database":
            renderer.render(page)
    # Files nobody links to are listed on the page of their folder.
    root_files: list[str] = []
    file_pages: dict[str, list[str]] = {}
    for path in stored_files:
        if path in renderer.referenced:
            file_pages[path] = renderer.referenced[path]
        else:
            owner = _holder(pages, parent_of(path))
            (pages[owner].files if owner else root_files).append(path)
            file_pages[path] = [owner or ROOT_KEY]
    plan = Plan(
        format=plan_format,
        root_title=root_title,
        pages=_ordered(pages),
        attachments=stored_files,
        attachment_bytes=sum(files[path].size for path in stored_files),
        skipped=skipped,
        degraded=_unique([*unreadable, *renderer.degraded]),
        root_files=root_files,
        file_pages=file_pages,
        index=index,
        oversized=oversized,
        table_of=found_tables,
        table_issues=unreadable,
    )
    return plan


def _holder(pages: dict[str, PlannedPage], key: str | None) -> str | None:
    """The page itself or the nearest one above it that can hold text and other pages."""
    while key is not None and pages[key].kind == "database":
        key = pages[key].parent
    return key


def _plan_tables(
    files: dict[str, Entry], pages: dict[str, PlannedPage], notion: bool, issues: list[Issue]
) -> dict[str, tuple[list[str], list[tables.Row]]]:
    """Read every table and give each of its rows a page: the one exported for it, or a new one.

    A table that cannot be read becomes an empty page, reported in ``issues``."""
    planned: dict[str, tuple[list[str], list[tables.Row]]] = {}
    children: dict[str, list[PlannedPage]] = defaultdict(list)
    for page in pages.values():
        if page.parent is not None:
            children[page.parent].append(page)
    for key, page in [item for item in pages.items() if item[1].kind == "database"]:
        try:
            header, body, problems = tables.read_table(decode(files[key].read()))
        except csv.Error:
            header, body, problems = [], [], ["The table could not be read"]
        issues += [Issue(key, problem) for problem in problems]
        if not header:
            page.kind = "folder"
            continue
        names = {name.casefold() for name in header}
        row_pages = []
        for child in children[key] if notion else []:
            if child.kind == "markdown" and child.source:
                text = decode(files[child.source].read())
                match = _TITLE_LINE.match(text)
                values, _ = tables.split_values(text[match.end() :] if match else text, names)
                row_pages.append((child.key, child.title, values))
        found, left = tables.match_pages(header, body, row_pages)
        rows = []
        for number, (record, child_key) in enumerate(zip(body, found, strict=True), start=1):
            title = " ".join(record[0].split())[:MAX_TITLE_LENGTH]
            row_key = child_key or f"{key}#{number}"
            if child_key is None:
                pages[row_key] = PlannedPage(row_key, title, key, "row")
            else:
                pages[row_key].kind = "row"
            rows.append(tables.Row(row_key, title, record[1:]))
        # A page the table does not list is still a row of it.
        for index in left[: tables.MAX_ROWS - len(rows)]:
            child_key, title, values = row_pages[index]
            pages[child_key].kind = "row"
            cells = [values.get(name.casefold(), "") for name in header[1:]]
            rows.append(tables.Row(child_key, title, cells))
        planned[key] = (header, rows)
    # A database holds rows only: anything else exported inside it goes beside it.
    for page in pages.values():
        if page.kind != "row":
            page.parent = _holder(pages, page.parent)
    return planned


def _type_tables(
    planned: dict[str, tuple[list[str], list[tables.Row]]],
    pages: dict[str, PlannedPage],
    index: _Index,
) -> dict[str, tables.Table]:
    """The type of each column, once the row behind every link is known."""

    def table_of(notion_id: str) -> str | None:
        row = index.row_key(notion_id)
        return pages[row].parent if row is not None else None

    typed: dict[str, tables.Table] = {}
    for key, (header, rows) in planned.items():
        columns = []
        for position, name in enumerate(header[1:]):
            column, cells = tables.column_of(name, [row.cells[position] for row in rows], table_of)
            columns.append(column)
            for row, cell in zip(rows, cells, strict=True):
                row.cells[position] = cell
        typed[key] = tables.Table(header[0], columns, rows)
    return typed


def _ordered(pages: dict[str, PlannedPage]) -> list[PlannedPage]:
    """Parents before children, siblings by title."""
    children: dict[str | None, list[PlannedPage]] = defaultdict(list)
    for page in pages.values():
        children[page.parent].append(page)
    ordered: list[PlannedPage] = []
    stack = sorted(children[None], key=lambda p: (p.title.lower(), p.key), reverse=True)
    while stack:
        page = stack.pop()
        ordered.append(page)
        stack.extend(
            sorted(children[page.key], key=lambda p: (p.title.lower(), p.key), reverse=True)
        )
    return ordered


def _unique(issues: list[Issue]) -> list[Issue]:
    return list(dict.fromkeys(issues))
