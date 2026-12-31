"""The text an import made of each element, worked out again from the backup.

``recount`` compares the words of the source with those that are here, and cannot tell a word
the import turned into something else from one somebody changed since. Here the plan of the
import is run again: what is in the workspace and is not what it says was changed after, or
written wrong.
"""

import uuid
from collections import OrderedDict
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.atlassian_import import recount_places, recount_traits
from syna.atlassian_import.confluence import plan as confluence_plan
from syna.atlassian_import.jira import plan as jira_plan
from syna.atlassian_import.jira.columns import property_id
from syna.atlassian_import.model import Backup, Content, Issue
from syna.atlassian_import.models import (
    AtlassianImport,
    AtlassianObject,
    AtlassianOutcome,
    Product,
)
from syna.atlassian_import.people import address
from syna.atlassian_import.recount import Element, Found, change_text, comment_text, joined
from syna.atlassian_import.rows import FilePlan
from syna.atlassian_import.service import matched_groups
from syna.config import get_settings
from syna.databases import views
from syna.databases.models import DatabaseViewLayout
from syna.storage.service import safe_content_type, shown_file_name

# The language of the few words an import adds is that of who ran it, on that day.
LANGUAGES = ("en", "it")
# The property of an issue that holds its files.
FILES = property_id("attachments")
# Pages or issues kept at hand: one, and all that is on it, are asked one after the other.
_KEPT = 300


async def authors_of(session: AsyncSession, import_id: uuid.UUID) -> dict[str, uuid.UUID]:
    """The accounts an import gave to the people of the source, as its report says."""
    rows = await session.execute(
        select(AtlassianOutcome.source_id, AtlassianOutcome.target_id).where(
            AtlassianOutcome.import_id == import_id,
            AtlassianOutcome.kind == "person",
            AtlassianOutcome.target_id.is_not(None),
        )
    )
    return {row.source_id: row.target_id for row in rows}


@dataclass(frozen=True, slots=True)
class Around:
    """What was in the workspace when an import wrote, and decided some of its words."""

    authors: Mapping[str, uuid.UUID]
    # The groups the admin matched, as :func:`service.matched_groups` has them.
    groups: Mapping[str, Mapping[str, uuid.UUID]]
    # Spaces or projects of the same site that were there before.
    earlier: frozenset[str]
    # Issues by key.
    issues: Mapping[str, uuid.UUID]
    # Pages of a Confluence, by its site and their id there.
    pages: Mapping[tuple[str, str], uuid.UUID]
    # Of each person, the accounts this import or one before it took them for: what an earlier
    # one wrote stays signed as it did.
    signed: Mapping[str, Collection[uuid.UUID]]


async def around(session: AsyncSession, row: AtlassianImport) -> Around:
    """What other imports made since does not count: this one did not know it."""
    then = select(AtlassianImport.id).where(
        AtlassianImport.workspace_id == row.workspace_id,
        AtlassianImport.id != row.id,
        AtlassianImport.finished_at < row.finished_at,
    )
    before = select(AtlassianObject.source_id, AtlassianObject.target_id).where(
        AtlassianObject.workspace_id == row.workspace_id, AtlassianObject.import_id.in_(then)
    )
    projects = await session.execute(
        before.where(AtlassianObject.kind == "project", AtlassianObject.site == row.site)
    )
    issues = await session.execute(before.where(AtlassianObject.kind == "issue_key"))
    pages = await session.execute(
        before.add_columns(AtlassianObject.site).where(AtlassianObject.kind == "page")
    )
    signed: dict[str, set[uuid.UUID]] = {}
    for key, account in await session.execute(
        select(AtlassianOutcome.source_id, AtlassianOutcome.target_id)
        .join(AtlassianImport, AtlassianImport.id == AtlassianOutcome.import_id)
        .where(
            AtlassianImport.workspace_id == row.workspace_id,
            AtlassianImport.site == row.site,
            or_(AtlassianImport.id == row.id, AtlassianImport.id.in_(then)),
            AtlassianOutcome.kind == "person",
            AtlassianOutcome.target_id.is_not(None),
        )
    ):
        signed.setdefault(key, set()).add(account)
    return Around(
        await authors_of(session, row.id),
        await matched_groups(session, row),
        frozenset(one.source_id for one in projects),
        {one.source_id: one.target_id for one in issues},
        {(one.site, one.source_id): one.target_id for one in pages},
        signed,
    )


@dataclass(slots=True)
class Texts:
    """Of a page or an issue, the text of itself and of all that is on it, by their ids here."""

    text: dict[uuid.UUID, str] = field(default_factory=dict)
    # A comment too long for one is in several: those after the first.
    parts: dict[uuid.UUID, list[uuid.UUID]] = field(default_factory=dict)
    # What else each is told from another by, as ``recount_traits`` has it.
    traits: dict[uuid.UUID, recount_traits.Traits] = field(default_factory=dict)
    # Of an issue, the values of its row.
    values: dict[str, Any] = field(default_factory=dict)


class AsWritten:
    """What the import made of the elements of a backup."""

    def __init__(self, backup: Backup, row: AtlassianImport, then: Around) -> None:
        self.backup = backup
        start, self._make, self._place = _JIRA if row.product is Product.JIRA else _CONFLUENCE
        self._sites = {language: start(backup, row, then, language) for language in LANGUAGES}
        self._found: OrderedDict[tuple[str, str], Texts] = OrderedDict()

    def same(self, element: Element, id: uuid.UUID, text: str) -> bool | None:
        """Whether this is what the import wrote; None when it wrote nothing of the kind."""
        said = self.texts(element, id)
        return any(one == text for one in said) if said else None

    def texts(self, element: Element, id: uuid.UUID) -> list[str]:
        """What it writes there, in each language."""
        if element.page is None:
            return []
        said = (self._texts(element.page, language).text.get(id) for language in LANGUAGES)
        return [one for one in said if one is not None]

    def differs(self, element: Element, id: uuid.UUID, now: Found) -> list[str]:
        """The traits that are not those the import wrote, by name."""
        if element.page is None:
            return []
        found: list[str] | None = None
        for language in LANGUAGES:
            texts = self._texts(element.page, language)
            written = texts.traits.get(id)
            if written is None:
                continue
            other = [name for name, value in written.items() if now.traits.get(name) != value]
            if found is None or len(other) < len(found):
                found = other
            if not found:
                break
        return found or []

    def parts(self, element: Element, id: uuid.UUID) -> list[uuid.UUID]:
        if element.page is None:
            return []
        return self._texts(element.page, LANGUAGES[0]).parts.get(id, [])

    def files_of(self, element: Element) -> list[str]:
        """The files that the row of an issue was to hold, by their ids here."""
        assert element.page is not None
        return self._texts(element.page, LANGUAGES[0]).values.get(FILES, [])

    def values_changed(
        self, element: Element, stored: Mapping[str, Any], absent: Collection[str] = ()
    ) -> int:
        """Of how many properties a row has another value than the import gave it. ``absent``:
        the files that are not here, as those the backup names and does not have. Each says it
        by itself."""
        assert element.page is not None
        written = self._texts(element.page, LANGUAGES[0]).values
        if absent:
            left = [id for id in written[FILES] if id not in absent]
            written = {**written, FILES: left or None}
        return sum(written.get(key) != stored.get(key) for key in written.keys() | stored.keys())

    def around(self, place: str) -> list[recount_places.Made]:
        """What it makes in a space or a project besides its elements, in each language."""
        return [self._place(site, place) for site in self._sites.values()]

    def _texts(self, page: Content | Issue, language: str) -> Texts:
        key = (page.id, language)
        if key not in self._found:
            self._found[key] = self._make(self._sites[language], page)
            while len(self._found) > _KEPT * len(LANGUAGES):
                self._found.popitem(last=False)
        self._found.move_to_end(key)
        return self._found[key]


# --- Of each product --------------------------------------------------------


def _by_address(backup: Backup, authors: Mapping[str, uuid.UUID]) -> dict[str, uuid.UUID]:
    return {
        email: authors[person.key]
        for person in backup.people()
        if person.key in authors and (email := address(person.email)) is not None
    }


def _said(row: AtlassianImport) -> dict[str, Any]:
    """What the admin chose, as the contexts of both products have it."""
    targets = {key: one for key, one in row.targets.items() if not one.get("skipped")}
    return {
        "workspace_id": row.workspace_id,
        "site": row.site or "",
        "levels": {key: one["level_rank"] for key, one in targets.items()},
        "max_file_bytes": get_settings().atlassian_import_max_attachment_mb * 2**20,
        "opened": frozenset(key for key, one in targets.items() if one.get("open")),
        **(
            {"people_active": bool(row.choices.get("people_active"))}
            if row.product is Product.CONFLUENCE
            else {}
        ),
    }


def _comments(texts: Texts, plan: Any, id_of: Any, kind: str, ids: Iterable[str]) -> None:
    """The comments of a plan, each with the others it was cut in."""
    bodies = {one["id"]: one["body"] for one in plan.comments}
    threads = {one["id"]: one for one in plan.threads}
    told = {
        one["id"]: recount_traits.comment(one, threads[one["thread_id"]]) for one in plan.comments
    }
    for source_id in ids:
        id = id_of(kind, source_id)
        if id not in bodies:
            continue
        parts: list[uuid.UUID] = []
        while (part := id_of(kind, f"{source_id}@{len(parts) + 1}")) in bodies:
            parts.append(part)
        texts.parts[id] = parts
        texts.text[id] = joined(comment_text(bodies[one]) for one in (id, *parts))
        texts.traits[id] = recount_traits.together(told[one] for one in (id, *parts))


def _page_itself(texts: Texts, row: Mapping[str, Any], **more: Any) -> None:
    texts.text[row["id"]] = row["content_text"]
    texts.traits[row["id"]] = {**recount_traits.page(row, row["content_json"]), **more}


def _files(texts: Texts, files: Iterable[FilePlan], page_id: uuid.UUID) -> None:
    """As ``common.write_files`` writes them."""
    for one in files:
        row = {
            "file_name": shown_file_name(one.name),
            "content_type": safe_content_type(one.media_type),
            "created_at": one.at,
            "created_by_id": one.author_id,
        }
        texts.traits[one.id] = recount_traits.file(row, one.origin, page_id)


def _wiki(backup: Backup, row: AtlassianImport, then: Around, language: str) -> Any:
    context = confluence_plan.Context(
        **_said(row),
        by_address=_by_address(backup, then.authors),
        authors=then.authors,
        language=language,
        groups=then.groups,
        earlier=then.earlier,
        issues=then.issues,
    )
    return confluence_plan.Wiki(backup, context)  # type: ignore[arg-type]


def _page(wiki: confluence_plan.Wiki, page: Content) -> Texts:
    texts, plan = Texts(), confluence_plan.plan(wiki, page.id)
    if not plan.page:
        return texts
    for one in plan.revisions:
        text, content = recount_traits.read(one["state"])
        texts.text[one["id"]] = text
        texts.traits[one["id"]] = recount_traits.version(one, content)
    lists = [
        recount_traits.listing(
            one.id,
            one.title,
            one.properties,
            [(row.id, row.title, row.values) for row in one.rows],
            [(one.title[:120], str(DatabaseViewLayout.TABLE), views.default_config())],
        )
        for one in plan.reports
    ]
    _page_itself(texts, plan.page, lists=lists)
    _files(texts, plan.files, plan.page["id"])
    ids = (one.id for one in wiki.backup.comments(page.id))
    _comments(texts, plan, wiki.context.id_of, "comment", ids)
    return texts


def _jira(backup: Backup, row: AtlassianImport, then: Around, language: str) -> Any:
    context = jira_plan.Context(
        **_said(row),
        by_address=_by_address(backup, then.authors),
        authors=then.authors,
        language=language,
        groups=then.groups,
        earlier=then.earlier,
        pages=then.pages,
    )
    plans = jira_plan.plan_projects(backup, context)  # type: ignore[arg-type]
    return jira_plan.Jira(backup, context, plans)  # type: ignore[arg-type]


def _issue(jira: jira_plan.Jira, issue: Issue) -> Texts:
    texts, plan = Texts(), jira_plan.plan(jira, issue)
    if not plan.page:
        return texts
    texts.text = {one["id"]: change_text(one["items"]) for one in plan.changes}
    texts.traits = {one["id"]: recount_traits.change(one) for one in plan.changes}
    _page_itself(texts, plan.page, position=plan.position)
    _files(texts, plan.files, plan.page["id"])
    texts.values = plan.values
    for kind, rows in (
        ("issue_comment", jira.backup.comments(issue.id)),
        ("worklog", jira.backup.worklogs(issue.id)),
    ):
        _comments(texts, plan, jira.context.id_of, kind, (one.id for one in rows))
    return texts


_CONFLUENCE = (_wiki, _page, recount_places.of_space)
_JIRA = (_jira, _issue, recount_places.of_project)


__all__ = ["FILES", "Around", "AsWritten", "around", "authors_of"]
