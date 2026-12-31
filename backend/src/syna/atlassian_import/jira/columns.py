"""The fields of the issues of a project as the properties of a database, and their values.

A property is made for each field some issue of the project has something in. Its id and those of
its options come from the source, the same in every import. A list of options is seen by whoever
reads the database: what a person wrote in an issue (a label) becomes one only when everybody
there reads some issue that has it, and is text otherwise.
"""

import base64
import hashlib
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

# Before the databases, which need them loaded: this may be the first module of a process.
from syna import pages  # noqa: F401
from syna.atlassian_import.access import Readers
from syna.atlassian_import.model import Field, Issue, NamedItem, SecurityLevel, Status
from syna.atlassian_import.people import People
from syna.atlassian_import.rows import Outcome
from syna.databases.properties import (
    MAX_OPTIONS,
    MAX_TEXT,
    Property,
    PropertyType,
    clean_value,
)
from syna.errors import ApiError

T = PropertyType
TYPES = "com.atlassian.jira.plugin.system.customfieldtypes:"
AGILE = "com.pyxis.greenhopper.jira:"
SPRINT = f"{AGILE}gh-sprint"
EPIC_LINK = f"{AGILE}gh-epic-link"
RANK = f"{AGILE}gh-lexo-rank"
PARENT_LINK = "com.atlassian.jpo:jpo-custom-field-parent"
MAX_NAME = 100

_WORDS: dict[str, tuple[str, str]] = {
    "title": ("Summary", "Riepilogo"),
    "key": ("Key", "Chiave"),
    "type": ("Type", "Tipo"),
    "status": ("Status", "Stato"),
    "priority": ("Priority", "Priorità"),
    "resolution": ("Resolution", "Risoluzione"),
    "assignee": ("Assignee", "Assegnatario"),
    "reporter": ("Reporter", "Segnalante"),
    "duedate": ("Due date", "Scadenza"),
    "labels": ("Labels", "Etichette"),
    "components": ("Components", "Componenti"),
    "fixVersions": ("Fix versions", "Versioni di correzione"),
    "versions": ("Affects versions", "Versioni interessate"),
    "timeoriginalestimate": ("Original estimate (h)", "Stima originale (h)"),
    "timeestimate": ("Remaining estimate (h)", "Stima rimanente (h)"),
    "timespent": ("Time spent (h)", "Tempo impiegato (h)"),
    "votes": ("Votes", "Voti"),
    "watchers": ("Watchers", "Osservatori"),
    "attachments": ("Attachments", "Allegati"),
    "archived": ("Archived", "Archiviata"),
    "security": ("Security level in Jira", "Livello di sicurezza in Jira"),
    "resolutiondate": ("Resolved", "Risolta il"),
    "created": ("Created", "Creata il"),
    "updated": ("Updated", "Aggiornata il"),
    "creator": ("Created by", "Creata da"),
    "parent": ("Parent", "Elemento padre"),
    "subtasks": ("Sub-tasks", "Sottoattività"),
    "children": ("Issues in {}", "Issue in {}"),
    "names": ("{} (no account)", "{} (senza account)"),
    "kept": ("{} (not for everybody)", "{} (non per tutti)"),
    "elsewhere": ("{} (other projects)", "{} (altri progetti)"),
    "issues": ("Issues", "Issue"),
    "board": ("Board", "Bacheca"),
    "all": ("All issues", "Tutte le issue"),
    "sprints": ("Sprints", "Sprint"),
    "sprint": ("Sprint", "Sprint"),
    "state": ("State", "Stato"),
    "dates": ("Dates", "Date"),
    "completed": ("Completed", "Completato il"),
    "goal": ("Goal", "Obiettivo"),
    "future": ("Future", "Futuro"),
    "active": ("Active", "Attivo"),
    "closed": ("Closed", "Chiuso"),
    "environment": ("Environment", "Ambiente"),
    "links": ("Links", "Collegamenti"),
    "comments_for": ("Comments for {}", "Commenti per {}"),
    "worked": ("Worked", "Lavoro registrato"),
    "releases": ("Versions and components", "Versioni e componenti"),
    "version": ("Version", "Versione"),
    "component": ("Component", "Componente"),
    "start": ("Start", "Inizio"),
    "release": ("Release", "Rilascio"),
    "description": ("Description", "Descrizione"),
    "lead": ("Lead", "Responsabile"),
    "released": ("Released", "Rilasciata"),
    "unreleased": ("Unreleased", "Non rilasciata"),
    "put_away": ("Archived", "Archiviata"),
}


def word(name: str, language: str, *of: str) -> str:
    return _WORDS[name][1 if language == "it" else 0].format(*of)


def _short(*parts: str) -> str:
    digest = hashlib.sha256("/".join(parts).encode()).digest()
    return base64.urlsafe_b64encode(digest[:6]).decode()


def property_id(key: str) -> str:
    """Of the property of a field: its name in Jira ("priority"), or "customfield_10100"."""
    return "title" if key == "title" else _short("property", key)


def option_id(key: str, source: str) -> str:
    """Of an option of the property of a field, from its id in Jira or from its words."""
    return _short("option", key, source)


@dataclass(slots=True)
class Column:
    """A property, and how a value of the source becomes one of it."""

    key: str
    name: str
    type: PropertyType
    # Which value of an issue: an attribute, or a custom field when it starts so.
    of: str = ""
    # What a value is: "text", "number", "hours", "option", "two", "options", "words", "people",
    # "names", "date", "tick", "link", or "" for what is not a value (a relation, a date of the
    # page).
    shape: str = ""
    config: dict[str, Any] = field(default_factory=dict)
    # Id or words in the source, to the id of the option.
    options: dict[str, str] = field(default_factory=dict)
    # Id in the source to words, for what is written as text.
    words: dict[str, str] = field(default_factory=dict)

    @property
    def id(self) -> str:
        return property_id(self.key)

    def property(self) -> Property:
        return Property(self.id, self.name, self.type, self.config)


@dataclass(slots=True)
class Choices:
    """The options of a property while they are put together: names are told apart by nothing
    but case and spaces in Jira, and are one here."""

    key: str
    options: list[dict[str, Any]] = field(default_factory=list)
    ids: dict[str, str] = field(default_factory=dict)
    renamed: bool = False
    _named: dict[str, str] = field(default_factory=dict)

    def add(self, source: str, name: str, **more: Any) -> None:
        if source in self.ids:
            return
        plain = " ".join(name.split())
        # A comma separates options where they are written as text.
        cut = plain.replace(",", ";")[:MAX_NAME].strip() or "-"
        self.renamed |= cut != plain
        known = self._named.get(cut.casefold())
        if known is None:
            known = self._named[cut.casefold()] = option_id(self.key, source)
            self.options.append({"id": known, "name": cut, "color": "default", **more})
        self.ids[source] = known


@dataclass(slots=True)
class Used:
    """What the issues of a project have in their fields, from one pass over them."""

    types: dict[str, None] = field(default_factory=dict)
    statuses: dict[str, None] = field(default_factory=dict)
    # Field to how many issues have it.
    fields: dict[str, int] = field(default_factory=dict)
    # Field to its values, for those with a list, each with who reads an issue that has it.
    values: dict[str, dict[str, set[int]]] = field(default_factory=dict)
    # Fields with a value their type does not take here, and those with a long text.
    unfit: set[str] = field(default_factory=set)
    long: set[str] = field(default_factory=set)
    # Fields of one value that have several.
    several: set[str] = field(default_factory=set)

    def has(self, key: str) -> bool:
        return key in self.fields


# The fields of Jira itself: (key, attribute of the issue, type, shape).
_SYSTEM: tuple[tuple[str, str, PropertyType, str], ...] = (
    ("resolution", "resolution_id", T.SELECT, "option"),
    ("assignee", "assignee", T.PERSON, "people"),
    ("reporter", "reporter", T.PERSON, "people"),
    ("duedate", "due", T.DATE, "date"),
    ("labels", "labels", T.MULTI_SELECT, "words"),
    ("components", "component_ids", T.MULTI_SELECT, "options"),
    ("fixVersions", "fix_version_ids", T.MULTI_SELECT, "options"),
    ("versions", "affects_version_ids", T.MULTI_SELECT, "options"),
    ("timeoriginalestimate", "original_estimate", T.NUMBER, "hours"),
    ("timeestimate", "remaining_estimate", T.NUMBER, "hours"),
    ("timespent", "time_spent", T.NUMBER, "hours"),
    ("votes", "votes", T.NUMBER, "number"),
    ("watchers", "watchers", T.PERSON, "people"),
    ("archived", "archived", T.CHECKBOX, "tick"),
    ("resolutiondate", "resolved_at", T.DATE, "date"),
)
# The types of the custom fields: type and shape.
_CUSTOM: dict[str, tuple[PropertyType, str]] = {
    f"{TYPES}textfield": (T.TEXT, "text"),
    f"{TYPES}readonlyfield": (T.TEXT, "text"),
    f"{TYPES}textarea": (T.TEXT, "text"),
    f"{TYPES}url": (T.URL, "link"),
    f"{TYPES}float": (T.NUMBER, "number"),
    f"{TYPES}importid": (T.NUMBER, "number"),
    f"{TYPES}select": (T.SELECT, "option"),
    f"{TYPES}radiobuttons": (T.SELECT, "option"),
    f"{TYPES}multiselect": (T.MULTI_SELECT, "options"),
    f"{TYPES}multicheckboxes": (T.MULTI_SELECT, "options"),
    f"{TYPES}cascadingselect": (T.SELECT, "two"),
    f"{TYPES}datepicker": (T.DATE, "date"),
    f"{TYPES}datetime": (T.DATE, "date"),
    f"{TYPES}userpicker": (T.PERSON, "people"),
    f"{TYPES}multiuserpicker": (T.PERSON, "people"),
    f"{TYPES}grouppicker": (T.MULTI_SELECT, "words"),
    f"{TYPES}multigrouppicker": (T.MULTI_SELECT, "words"),
    f"{TYPES}labels": (T.MULTI_SELECT, "words"),
    f"{TYPES}version": (T.MULTI_SELECT, "options"),
    f"{TYPES}multiversion": (T.MULTI_SELECT, "options"),
    f"{TYPES}project": (T.MULTI_SELECT, "words"),
    f"{AGILE}gh-epic-label": (T.TEXT, "text"),
    f"{AGILE}gh-epic-color": (T.TEXT, "text"),
    f"{AGILE}gh-epic-status": (T.SELECT, "option"),
    "com.atlassian.servicedesk:sd-request-participants": (T.PERSON, "people"),
}
_VERSIONS = (f"{TYPES}version", f"{TYPES}multiversion")
# Not a value of a row: the sprints and the issues above are rows it leads to, and the rank is
# the order of the rows.
ELSEWHERE = frozenset({SPRINT, EPIC_LINK, PARENT_LINK, RANK})
_ALWAYS = ("resolution", "assignee", "reporter", "duedate", "labels")
_GROUPS = {"new": "to_do", "undefined": "to_do", "indeterminate": "in_progress", "done": "complete"}
_COLORS = {"to_do": "gray", "in_progress": "blue", "complete": "green"}
_PRIORITY_COLORS = ("red", "orange", "yellow", "green", "gray")
_URL = Property("", "", T.URL)
_DATE = Property("", "", T.DATE)


def custom_type(kind: Field, used: Used) -> tuple[PropertyType, str, str | None]:
    """Type, shape and what is not the same, of the property of a custom field."""
    known = _CUSTOM.get(kind.type)
    if known is None:
        # Of an app: what it keeps, as words, unless it is a list Jira knows the options of.
        ids = {option["id"] for option in kind.options}
        if ids and used.values.get(kind.id) and used.values[kind.id].keys() <= ids:
            several = kind.id in used.several
            return (T.MULTI_SELECT, "options", None) if several else (T.SELECT, "option", None)
        return T.TEXT, "text", "field.as_text"
    type, shape = known
    if kind.id in used.unfit:
        return T.TEXT, "text", "field.as_text"
    if shape == "option" and kind.id in used.several:
        return T.MULTI_SELECT, "options", None
    if shape == "two":
        return type, shape, "field.two_levels_as_one"
    return type, shape, None


def raw(issue: Issue, of: str) -> Any:
    return issue.fields.get(of) if of.startswith("customfield_") else getattr(issue, of)


def look(used: Used, issue: Issue, seen_by: int, fields: Mapping[str, Field]) -> None:
    """Take note of what one issue has. ``seen_by``: which readers it has."""
    used.types.setdefault(issue.type_id)
    used.statuses.setdefault(issue.status_id)
    _note(used, "priority", "option", issue.priority_id, seen_by)
    for key, of, _, shape in _SYSTEM:
        _note(used, key, shape, getattr(issue, of), seen_by)
    for key, value in issue.fields.items():
        kind = fields.get(key)
        if kind is None:
            continue
        shape = _CUSTOM.get(kind.type, (None, "option" if kind.options else "text"))[1]
        _note(used, key, shape, value, seen_by)


def _nothing(value: Any) -> bool:
    return value is None or value is False or value == "" or value == () or value == []


def _note(used: Used, key: str, shape: str, value: Any, seen_by: int) -> None:
    if _nothing(value) or (key == "votes" and not value):
        return
    used.fields[key] = used.fields.get(key, 0) + 1
    items = value if isinstance(value, list | tuple) else (value,)
    if len(items) > 1 and shape != "two":
        used.several.add(key)
    if shape in ("option", "options", "words", "people"):
        found = used.values.setdefault(key, {})
        for item in items:
            found.setdefault(str(item), set()).add(seen_by)
    elif shape == "two":
        used.values.setdefault(key, {}).setdefault("\n".join(map(str, items)), set()).add(seen_by)
    elif shape == "text":
        if sum(len(str(item)) + 2 for item in items) > MAX_TEXT:
            used.long.add(key)
    elif shape == "number":
        if not isinstance(value, int | float):
            used.unfit.add(key)
    elif shape == "link":
        try:
            clean_value(_URL, value)
        except ApiError:
            used.unfit.add(key)


@dataclass(slots=True)
class Site:
    """The lists of the source the columns are made from."""

    statuses: Sequence[Status]
    types: Mapping[str, NamedItem]
    priorities: Sequence[NamedItem]
    resolutions: Sequence[NamedItem]
    fields: Mapping[str, Field]
    # Of all projects: a field may name a version of another.
    versions: Mapping[str, str]
    projects: Mapping[str, str]
    # Projects that somebody who reads this one may not open: they are there by their key.
    closed: Collection[str] = ()


class Columns:
    """Puts together the columns of one project, and says what becomes of each field."""

    def __init__(
        self,
        site: Site,
        used: Used,
        people: People,
        *,
        project_id: str,
        prefix: str,
        language: str,
        whole: Callable[[Iterable[int]], bool],
        watchers: bool,
        named: Collection[str] = (),
    ) -> None:
        self.site, self.used, self.people = site, used, people
        self.project_id, self.language = project_id, language
        # Whether everybody who reads the database reads one of these issues.
        self._whole = whole
        self._watchers = watchers
        # Made whether or not an issue has something in them: those people fill in here, and
        # those the rules of a workflow name.
        self._always = {*_ALWAYS, *named}
        self.columns: list[Column] = []
        self.outcomes: list[Outcome] = []
        self._prefix = prefix
        self._names: set[str] = set()
        self._own: set[str] = set()

    def made(
        self,
        *,
        types: Iterable[str] = (),
        statuses: Iterable[str],
        components: Iterable[NamedItem],
        versions: Iterable[NamedItem] = (),
        levels: Iterable[SecurityLevel] = (),
    ) -> list[Column]:
        """All of them those of the project, whether an issue has them or not."""
        self._own = {one.id for one in versions}
        self.add(Column("title", self.word("title"), T.TITLE))
        self.add(Column("key", self.word("key"), T.UNIQUE_ID, config={"prefix": self._prefix}))
        self._types(types)
        self._status(statuses)
        self._priority()
        lists = {
            "resolution": [(one.id, one.name) for one in self.site.resolutions],
            "components": [(one.id, one.name) for one in components],
            "fixVersions": self.versions("fixVersions"),
            "versions": self.versions("versions"),
        }
        for key, of, type, shape in _SYSTEM:
            if not self._wanted(key):
                continue
            if key == "watchers" and not self._watchers:
                self.say("watchers", "field.watchers_left_out", missing=True)
                continue
            code = self._by_id(key) if key in ("fixVersions", "versions") else None
            self._column(key, self.word(key), of, type, shape, lists.get(key, ()), code)
        for kind in self.site.fields.values():
            if self._wanted(kind.id) and kind.type not in ELSEWHERE:
                type, shape, code = custom_type(kind, self.used)
                if kind.type == f"{TYPES}project" and not self.site.closed.isdisjoint(
                    self.used.values.get(kind.id, ())
                ):
                    code = "field.project_by_key"
                elif kind.type in _VERSIONS:
                    code = self._by_id(kind.id)
                elif shape in ("option", "options", "two") and self._option_by_id(kind):
                    code = "field.option_by_id"
                self._column(kind.id, kind.name, kind.id, type, shape, _listed(self, kind), code)
        if levels := {level.id: level.name for level in levels}:
            # Words and not a list, whose options everybody who reads the database reads. It is
            # there also when no issue has a level: that some have is not told either.
            of = "security_level_id"
            self.add(Column("security", self.word("security"), T.TEXT, of, "text", words=levels))
            self.say("security", None)
        self.add(Column("attachments", self.word("attachments"), T.FILES))
        for key, type in (
            ("created", T.CREATED_TIME),
            ("updated", T.LAST_EDITED_TIME),
            ("creator", T.CREATED_BY),
        ):
            self.add(Column(key, self.word(key), type))
        return self.columns

    def versions(self, key: str) -> list[tuple[str, str]]:
        """Those a field has somewhere. Who reads the database reads its options: one of another
        project has its name when everybody reads an issue that says it, or else its id."""
        used = self.used.values.get(key, {})
        return [
            (id, name)
            for id, name in self.site.versions.items()
            if id in used and (id in self._own or self._whole(used[id]))
        ]

    def _by_id(self, key: str) -> str | None:
        """Said of a field that has a version by its id."""
        named = {id for id, _ in self.versions(key)}
        return None if self.used.values.get(key, {}).keys() <= named else "field.version_by_id"

    def options(self, kind: Field) -> list[dict[str, Any]]:
        """Those a list has in this project. It may have others in another, which nobody reads
        here but on an issue that came from there: as with the versions."""
        seen: dict[str, set[int]] = {}
        for value, seen_by in self.used.values.get(kind.id, {}).items():
            for id in value.split("\n"):
                seen.setdefault(id, set()).update(seen_by)
        contexts = {one.get("context") for one in kind.options if one["id"] in seen}
        alone = len({one.get("context") for one in kind.options}) == 1

        def its(option: Mapping[str, Any]) -> bool:
            if "projects" not in option:
                # The backup does not say: those that go with one an issue has, or all there are.
                return alone or option.get("context") in contexts
            if option["projects"] is None or self.project_id in option["projects"]:
                return True
            return option["id"] in seen and self._whole(seen[option["id"]])

        return [one for one in kind.options if its(one)]

    def _option_by_id(self, kind: Field) -> bool:
        named = {one["id"] for one in self.options(kind)}
        used = {id for value in self.used.values.get(kind.id, ()) for id in value.split("\n")}
        return any(one["id"] in used and one["id"] not in named for one in kind.options)

    def word(self, name: str, *of: str) -> str:
        return word(name, self.language, *of)

    def _wanted(self, key: str) -> bool:
        return self.used.has(key) or key in self._always

    def say(self, key: str, code: str | None, *, missing: bool = False, **detail: Any) -> None:
        source_id = f"{self.project_id}:{key}"
        self.outcomes.append(Outcome("field", source_id, code, missing, detail=detail))

    def add(self, column: Column) -> Column:
        """With a name no other property has: nothing tells two of the same name apart."""
        name = plain = " ".join(column.name.split())[:MAX_NAME] or column.key
        number = 2
        while name.casefold() in self._names:
            name = f"{plain[: MAX_NAME - 5]} ({number})"
            number += 1
        self._names.add(name.casefold())
        column.name = name
        self.columns.append(column)
        return column

    # The lists of Jira itself.

    def _types(self, ids: Iterable[str]) -> None:
        choices = Choices("type")
        for id in dict.fromkeys([*ids, *self.used.types]):
            item = self.site.types.get(id)
            choices.add(id, item.name if item else id or "-")
        self._list("type", "type_id", T.SELECT, "option", choices)
        self.say("type", "field.option_renamed" if choices.renamed else None)

    def _status(self, ids: Iterable[str]) -> None:
        wanted = dict.fromkeys([*ids, *self.used.statuses])
        choices = Choices("status")
        ordered = [status for status in self.site.statuses if status.id in wanted]
        # By category, as Jira shows them, and in their order inside each.
        rank = {"to_do": 0, "in_progress": 1, "complete": 2}
        for status in sorted(ordered, key=lambda one: rank[_GROUPS.get(one.category, "to_do")]):
            group = _GROUPS.get(status.category, "to_do")
            choices.add(status.id, status.name, group=group, color=_COLORS[group])
        for id in wanted:
            # A status that is not described any more.
            choices.add(id, id or "-", group="to_do", color="gray")
        self._list("status", "status_id", T.STATUS, "option", choices)
        self.say("status", "field.option_renamed" if choices.renamed else None)

    def _priority(self) -> None:
        if not self.site.priorities and not self.used.has("priority"):
            return
        choices = Choices("priority")
        for place, item in enumerate(self.site.priorities):
            color = _PRIORITY_COLORS[min(place, len(_PRIORITY_COLORS) - 1)]
            choices.add(item.id, item.name, color=color)
        for id in self.used.values.get("priority", ()):
            choices.add(id, id)
        self._list("priority", "priority_id", T.SELECT, "option", choices)
        self.say("priority", "field.option_renamed" if choices.renamed else None)

    def _list(
        self, key: str, of: str, type: PropertyType, shape: str, choices: Choices, name: str = ""
    ) -> Column:
        config: dict[str, Any] = {"options": choices.options}
        if type is T.STATUS:
            config["default_option_id"] = choices.options[0]["id"] if choices.options else None
        return self.add(
            Column(key, name or self.word(key), type, of, shape, config, dict(choices.ids))
        )

    # The others.

    def _column(
        self,
        key: str,
        name: str,
        of: str,
        type: PropertyType,
        shape: str,
        listed: Iterable[tuple[str, str]] = (),
        code: str | None = None,
    ) -> None:
        if shape in ("option", "options", "two"):
            code = self._options(key, name, of, type, shape, listed, code)
        elif shape == "words":
            code = self._written(key, name, of, dict(listed)) or code
        elif shape == "people":
            self.add(Column(key, name, type, of, shape))
            if any(
                self.people.author(one).user_id is None for one in self.used.values.get(key, ())
            ):
                self.add(Column(f"{key}:names", self.word("names", name), T.TEXT, of, "names"))
                code = "field.people_as_names"
        else:
            config: dict[str, Any] = {}
            if type is T.DATE:
                config = {"date_format": "full", "time_format": "24h"}
            elif type is T.NUMBER:
                config = {"format": "number", "precision": None}
            self.add(Column(key, name, type, of, shape, config))
            if key in self.used.long:
                code = "field.long_in_page"
            elif key == "votes":
                # How many, not who.
                code = "field.votes_as_number"
        detail = {"name": name[:MAX_NAME]} if key.startswith("customfield_") else {}
        self.say(key, code, **detail)

    def _options(
        self,
        key: str,
        name: str,
        of: str,
        type: PropertyType,
        shape: str,
        listed: Iterable[tuple[str, str]],
        code: str | None,
    ) -> str | None:
        used = self.used.values.get(key, {})
        listed = list(listed)
        words = dict(listed)
        # Those of the field, in their order, or only those somebody chose when they are many.
        if len(listed) > MAX_OPTIONS or key in ("fixVersions", "versions") or shape == "two":
            listed = [(id, name) for id, name in listed if id in used]
        listed += [(id, id.split("\n")[-1]) for id in used if id not in words]
        choices = Choices(key)
        for id, label in listed:
            choices.add(id, label)
        if len(choices.options) > MAX_OPTIONS:
            self.add(Column(key, name, T.TEXT, of, "text", words=words))
            return "field.options_as_text"
        self._list(key, of, type, shape, choices, name)
        return "field.option_renamed" if choices.renamed else code

    def _written(self, key: str, name: str, of: str, names: Mapping[str, str]) -> str | None:
        """What people write in an issue: an option when everybody reads it somewhere, since
        who reads the database reads its options. The others are words of their issue."""
        choices = Choices(key)
        kept = False
        for value, seen_by in sorted(self.used.values.get(key, {}).items()):
            if self._whole(seen_by):
                choices.add(value, names.get(value, value))
            else:
                kept = True
        if len(choices.options) > MAX_OPTIONS:
            self.add(Column(key, name, T.TEXT, of, "text", words=dict(names)))
            return "field.options_as_text"
        self._list(key, of, T.MULTI_SELECT, "options", choices, name)
        if kept:
            others = self.word("kept", name)
            ids = dict(choices.ids)
            self.add(Column(f"{key}:kept", others, T.TEXT, of, "kept", {}, ids, dict(names)))
            return "field.words_kept"
        return "field.option_renamed" if choices.renamed else None


def _listed(columns: Columns, kind: Field) -> list[tuple[str, str]]:
    """The options of a custom field, by id: of two levels, each choice with those above."""
    if kind.type in _VERSIONS:
        return columns.versions(kind.id)
    if kind.type == f"{TYPES}project":
        return list(columns.site.projects.items())
    options = columns.options(kind)
    if kind.type != f"{TYPES}cascadingselect":
        return [(option["id"], option["name"]) for option in options]
    below: dict[str | None, list[dict[str, Any]]] = {}
    for option in options:
        below.setdefault(option.get("parent"), []).append(option)
    found = []
    for option in below.get(None, ()):
        found.append((option["id"], option["name"]))
        found += [
            (f"{option['id']}\n{one['id']}", f"{option['name']} / {one['name']}")
            for one in below.get(option["id"], ())
        ]
    return found


def open_readers(readers: Sequence[Readers], viewers: Readers) -> Callable[[Iterable[int]], bool]:
    """Whether everybody who reads the database reads one of the issues with these readers."""
    whole = {number for number, one in enumerate(readers) if viewers <= one}
    return lambda seen_by: any(number in whole for number in seen_by)


# --- Values -----------------------------------------------------------------


@dataclass(slots=True)
class Values:
    values: dict[str, Any] = field(default_factory=dict)
    # Texts too long for a property: (name of the field, text).
    long: list[tuple[str, str]] = field(default_factory=list)
    # Fields with something that did not fit.
    lost: list[str] = field(default_factory=list)


def values_of(issue: Issue, columns: Iterable[Column], people: People) -> Values:
    out = Values()
    for column in columns:
        if not column.shape:
            continue
        value = raw(issue, column.of)
        if not _nothing(value):
            for written in _value(column, value, people, out):
                out.values[column.id] = written
    return out


def _value(column: Column, value: Any, people: People, out: Values) -> Iterator[Any]:
    items = list(value) if isinstance(value, list | tuple) else [value]
    match column.shape:
        case "option":
            yield from [column.options[str(one)] for one in items if str(one) in column.options][:1]
        case "options":
            yield from _some(column.options.get(str(one)) for one in items)
        case "two":
            chosen = column.options.get("\n".join(map(str, items)))
            if chosen is not None:
                yield chosen
        case "people":
            accounts = [people.author(str(one)).user_id for one in items]
            yield from _some(str(one) if one else None for one in accounts)
        case "names":
            authors = [people.author(str(one)) for one in items]
            names = [one.name for one in authors if one.user_id is None and one.name]
            if names:
                yield ", ".join(dict.fromkeys(names))[:MAX_TEXT]
        case "kept":
            words = [column.words.get(str(one), _said(one)) for one in items]
            others = [
                word
                for one, word in zip(items, words, strict=True)
                if str(one) not in column.options
            ]
            if text := ", ".join(others).replace("\x00", "").strip():
                if len(text) > MAX_TEXT:
                    out.long.append((column.name, text))
                else:
                    yield text
        case "hours":
            hours = round(int(value) / 3600, 4)
            yield int(hours) if hours == int(hours) else hours
        case "number":
            if value or column.key != "votes":
                yield int(value) if value == int(value) else value
        case "tick":
            yield True
        case "date":
            try:
                yield clean_value(
                    column.property(), value if isinstance(value, str) else value.isoformat()
                )
            except ApiError:
                out.lost.append(column.key)
        case _:
            text = ", ".join(column.words.get(str(one), _said(one)) for one in items)
            text = text.replace("\x00", "")
            if len(text) > MAX_TEXT:
                out.long.append((column.name, text))
            elif text.strip():
                yield text


def _some(found: Iterable[str | None]) -> Iterator[list[str]]:
    kept = list(dict.fromkeys(one for one in found if one is not None))
    if kept:
        yield kept


def date_value(start: str, end: str | None = None) -> Any:
    """A date of the source as a property has it; None when it is not one."""
    try:
        return clean_value(_DATE, {"start": start, "end": end} if end else start)
    except ApiError:
        return None


def _said(value: Any) -> str:
    if isinstance(value, float) and value == int(value):
        return str(int(value))
    return value if isinstance(value, str) else str(value)
