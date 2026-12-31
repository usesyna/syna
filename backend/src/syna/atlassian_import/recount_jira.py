"""The elements of a backup of Jira for the recount (:mod:`syna.atlassian_import.recount`): what
a reader saw of each issue, and who could read it, worked out here and not by the import.

Who reads an issue is said in two places, and both have to let somebody in: who browses the
project, and the level of the issue when it has one. Before both comes who could log in, which
``recount.Directory`` asks of everybody.
"""

from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping
from datetime import UTC, date, datetime
from typing import Any

from syna.atlassian_import.model import (
    Attachment,
    Field,
    Holder,
    HolderKind,
    Issue,
    JiraBackup,
    Project,
    Text,
)
from syna.atlassian_import.recount import (
    NOBODY,
    WORKSPACE,
    At,
    Directory,
    Element,
    Who,
    _blob,
    _moment,
    _title,
    own_name,
)
from syna.atlassian_import.recount_traits import addresses_of, shows_others
from syna.atlassian_import.recount_words import words, words_of

_BROWSE = "BROWSE_PROJECTS"


class _Rights:
    """Who reads the issues of one project."""

    def __init__(
        self, project: Project, directory: Directory, fields: Mapping[str, Field], opened: bool
    ) -> None:
        self.project, self.directory, self.fields = project, directory, fields
        self.roles: dict[str, list[Holder]] = defaultdict(list)
        for actor in project.roles:
            self.roles[actor.role_id].append(actor.holder)
        self.levels = {level.id: level.holders for level in project.security_levels}
        self.browsing = [one.holder for one in project.grants if one.permission == _BROWSE]
        # An admin may say that everybody browsed it only where the backup does not say who did.
        named = [one for holder in self.browsing for one in self.plain(holder, None)]
        unsaid = any(
            not directory.entrance_told
            or (
                one.kind is HolderKind.GROUP
                and one.value not in directory.groups
                and one.value not in directory.matched
            )
            for one in named
        )
        always = directory.holds(named)
        self.always = always
        self.opened = opened and unsaid and not directory.anybody(always)

    def plain(self, holder: Holder, issue: Issue | None) -> Iterator[Holder]:
        """The people and the groups a holder stands for: of the project, or of one issue."""

        def people(keys: Any) -> Iterator[Holder]:
            for key in keys if isinstance(keys, list | tuple) else [keys]:
                if isinstance(key, str) and key:
                    yield Holder(HolderKind.USER, key)

        match holder.kind:
            case HolderKind.PROJECT_ROLE:
                for actor in self.roles.get(holder.value or "", ()):
                    yield from self.plain(actor, issue)
            case HolderKind.PROJECT_LEAD:
                yield from people(self.project.lead)
            case HolderKind.REPORTER if issue is not None:
                yield from people(issue.reporter)
            case HolderKind.ASSIGNEE if issue is not None:
                yield from people(issue.assignee)
            case HolderKind.USER_FIELD if issue is not None:
                yield from people(issue.fields.get(holder.value or ""))
            case HolderKind.GROUP_FIELD if issue is not None:
                field = self.fields.get(holder.value or "")
                names = {one["id"]: one["name"] for one in (field.options if field else ())}
                for one in people(issue.fields.get(holder.value or "")):
                    yield Holder(HolderKind.GROUP, names.get(one.value, one.value))
            case HolderKind.USER | HolderKind.GROUP | HolderKind.ANONYMOUS | HolderKind.LOGGED_IN:
                yield holder

    def holds(self, holders: Iterable[Holder], issue: Issue) -> Who:
        return self.directory.holds(one for holder in holders for one in self.plain(holder, issue))

    def of(self, issue: Issue) -> tuple[Who, Who]:
        """Who could read it in the source, and who may here."""
        could = self.holds(self.browsing, issue)
        may = WORKSPACE if self.opened else could
        if issue.archived and issue.security_level_id is None:
            # The archive is for who may browse it, and the reader says who in a level: without
            # one it was forgotten.
            return NOBODY, NOBODY
        if issue.security_level_id is not None:
            # A level the project does not know keeps it from everybody.
            only = self.holds(self.levels.get(issue.security_level_id, ()), issue)
            could, may = could.narrowed(only), may.narrowed(only)
        return could, may


def _either(one: Who, other: Who) -> Who:
    everyone = one.everyone or other.everyone
    return Who(everyone=everyone) if everyone else Who(one.keys | other.keys)


def opened(backup: JiraBackup, directory: Directory, places: Mapping[str, bool]) -> set[str]:
    """The projects an admin opened to the workspace."""
    fields = {one.id: one for one in backup.fields()}
    return {
        project.id
        for project in backup.projects()
        if _Rights(project, directory, fields, places.get(project.id, False)).opened
    }


def jira(
    backup: JiraBackup,
    directory: Directory,
    places: Mapping[str, bool],
    people: Mapping[str, Any],
    *,
    files: bool = True,
) -> Iterator[Element]:
    """The projects, their issues with the values, and what is on each: comments, work, files and
    history. ``places``: as for :func:`recount.confluence`. ``people``: the account of each person
    of the source, for the values that name somebody."""
    fields = {one.id: one for one in backup.fields()}
    values = _Values(backup, fields, people)
    for project in backup.projects():
        if project.id not in places:
            yield Element("project", project.id, project.id)
            continue
        rights = _Rights(project, directory, fields, places[project.id])
        # Whoever reads one of its issues knows that the project is there.
        could, may = rights.always, WORKSPACE if rights.opened else rights.always
        for issue in backup.issues(project.id):
            one, other = rights.of(issue)
            could, may = _either(could, one), _either(may, other)
        yield Element("project", project.id, project.id, who=could, allowed=may)
        for issue in backup.issues(project.id):
            yield from _issue(backup, issue, rights, values.of(project, issue), files)


def _issue(
    backup: JiraBackup, issue: Issue, rights: _Rights, values: dict[str, Any], files: bool
) -> Iterator[Element]:
    could, may = rights.of(issue)

    def element(
        kind: str, id: str, by: str | None, said: list[str] | None = None, **facts: Any
    ) -> Element:
        return Element(
            kind, id, issue.project_id, said, facts,
            who=could, allowed=may, page=issue, by={"author": by},
        )  # fmt: skip

    of, texts = At("issue", issue.id), (issue.description, issue.environment)
    found = element(
        "issue",
        issue.id,
        issue.creator or issue.reporter,
        [word for text in texts for word in words_of(text)],
        title=_title(issue.summary) or issue.key,
        at=_moment(issue.at),
        number=issue.number,
        parent=At("database", issue.project_id),
    )
    found.values = values
    found.addresses = [one for text in texts for one in addresses_of(text, backup.base_url)]
    # The addresses it is linked to are in its text here, and are not of when it was changed.
    if any(map(shows_others, texts)) or any(backup.remote_links(issue.id)):
        found.among_others = found.words
    yield found
    for kind, rows in (
        ("issue_comment", backup.comments(issue.id)),
        ("worklog", backup.worklogs(issue.id)),
    ):
        for one in rows:
            text: Text | None = one.body if kind == "issue_comment" else one.note
            said = element(kind, one.id, one.by, words_of(text), at=_moment(one.at))
            said.addresses = addresses_of(text, backup.base_url)
            said.among_others = said.words if shows_others(text) else None
            if one.visible_to is None:
                said.facts["of"] = of
            else:
                only = rights.holds((one.visible_to,), issue)
                said.who, said.allowed = could.narrowed(only), may.narrowed(only)
            yield said
    groups: dict[str, list[Any]] = {}
    for change in backup.changes(issue.id):
        groups.setdefault(change.group_id, []).append(change)
    for id, changes in groups.items():
        said_of = [
            word
            for change in changes
            for part in (change.field, change.old, change.new)
            for word in words(part or "")
        ]
        first = changes[0]
        yield element("change", id, first.by, said_of, at=_moment(first.at), of=of)
    for file in backup.attachments(issue.id):
        found = element(
            "attachment",
            file.id,
            file.by,
            at=_moment(file.at),
            name=words(own_name(file.name)),
            of=of,
        )
        if files:
            found.blob = _file(backup, file)
        yield found


def _file(backup: JiraBackup, file: Attachment) -> str | None:
    return _blob(lambda: backup.open_attachment(file.id), file)


# --- Values -----------------------------------------------------------------

_PEOPLE = ("userpicker", "multiuserpicker", "sd-request-participants")
_PLAIN = ("textfield", "readonlyfield", "textarea", "url", "gh-epic-label", "gh-epic-color")
_THEMSELVES = ("labels", "grouppicker", "multigrouppicker")
_DATES = ("datepicker", "datetime")
_LISTS = (
    "select", "radiobuttons", "multiselect", "multicheckboxes", "gh-epic-status",
)  # fmt: skip


class _Values:
    """What each field of an issue said, as words or numbers that can be put beside those of a
    property. A field we do not know is not here: the report says what became of it."""

    def __init__(
        self, backup: JiraBackup, fields: Mapping[str, Field], people: Mapping[str, Any]
    ) -> None:
        self.fields, self.people = fields, people
        self.statuses = {one.id: one.name for one in backup.statuses()}
        self.priorities = {one.id: one.name for one in backup.priorities()}
        self.resolutions = {one.id: one.name for one in backup.resolutions()}
        projects = list(backup.projects())
        self.projects = {one.id: one.name for one in projects}
        self.versions = {one.id: one.name for project in projects for one in project.versions}

    def of(self, project: Project, issue: Issue) -> dict[str, frozenset[str]]:
        types = {one.id: one.name for one in project.issue_types}
        components = {one.id: one.name for one in project.components}
        hours = {
            "timeoriginalestimate": issue.original_estimate,
            "timeestimate": issue.remaining_estimate,
            "timespent": issue.time_spent,
        }
        said = {
            "type": _names(issue.type_id, types),
            "status": _names(issue.status_id, self.statuses),
            "priority": _names(issue.priority_id, self.priorities),
            "resolution": _names(issue.resolution_id, self.resolutions),
            "assignee": self._accounts(issue.assignee),
            "reporter": self._accounts(issue.reporter),
            "watchers": self._accounts(issue.watchers),
            "duedate": shown(issue.due),
            "resolutiondate": shown(issue.resolved_at),
            "labels": shown(issue.labels),
            "components": _names(issue.component_ids, components),
            "fixVersions": _names(issue.fix_version_ids, self.versions),
            "versions": _names(issue.affects_version_ids, self.versions),
            "archived": shown(issue.archived or None),
            "security": _names(
                issue.security_level_id, {one.id: one.name for one in project.security_levels}
            ),
            **{
                key: shown(None if seconds is None else round(seconds / 3600, 4))
                for key, seconds in hours.items()
            },
            **{key: self._custom(key, value) for key, value in issue.fields.items()},
        }
        return {key: value for key, value in said.items() if value}

    def _custom(self, key: str, value: Any) -> frozenset[str] | None:
        field = self.fields.get(key)
        kind = field.type.rpartition(":")[2] if field is not None else ""
        if field is None or value in (None, "", False):
            return None
        if kind in _PEOPLE:
            return self._accounts(value)
        if kind in _LISTS:
            return _names(value, {one["id"]: one["name"] for one in field.options})
        if kind in ("version", "multiversion"):
            return _names(value, self.versions)
        if kind == "project":
            return _names(value, self.projects)
        if kind == "float" or kind in _PLAIN or kind in _THEMSELVES or kind in _DATES:
            return shown(value)
        return None

    def _accounts(self, keys: Any) -> frozenset[str] | None:
        found = [self.people.get(key) for key in _several(keys)]
        # Of somebody without an account there is a name, elsewhere: not told apart here.
        return None if None in found else shown(list(map(str, found)))


def _several(value: Any) -> list[Any]:
    if value is None:
        return []
    return list(value) if isinstance(value, list | tuple) else [value]


def _names(ids: Any, names: Mapping[str, str]) -> frozenset[str] | None:
    found = [names.get(str(one)) for one in _several(ids)]
    # The name of something that is not described any more is not known here.
    return None if None in found else shown(found)


def shown(value: Any) -> frozenset[str]:
    """A value of the source or of a property as something that can be compared: the same words
    in any case, the same number however it is written, the same moment in any time zone."""
    return frozenset(filter(None, map(_one, _several(value))))


def _one(value: Any) -> str:
    if isinstance(value, Mapping):
        value = value.get("start")
    if isinstance(value, bool):
        return "yes" if value else ""
    if isinstance(value, int | float):
        return f"{float(value):.4f}"
    if isinstance(value, datetime):
        return f"@{_moment(value)}"
    if isinstance(value, date):
        return value.isoformat()
    text = str(value or "")
    if len(text) > 10 and text[:4].isdecimal() and text[4] == "-" and text[10] in "T ":
        try:
            at = datetime.fromisoformat(text)
        except ValueError:
            return " ".join(words(text)).casefold()
        return f"@{_moment(at if at.tzinfo else at.replace(tzinfo=UTC))}"
    return " ".join(words(text)).casefold()


__all__ = ["jira", "opened", "shown"]
