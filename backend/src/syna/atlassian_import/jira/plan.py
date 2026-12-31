"""What each project and each issue of a Jira becomes here, worked out from the backup alone.

Pure over a backup and a :class:`Context`, the little it needs to know of the workspace: no
database. A project is planned first, from one pass over its issues (:func:`plan_projects`): the
properties of its database, who reads what, the sprints, the views. Then each issue by itself
(:func:`plan`), in other processes. The writer writes what comes back; the analysis calls the same
functions with an invented context and says what would happen.

Every element gets its outcome here: with its project, with its issue, or, for what is of no
project that comes, from :func:`around`.
"""

import re
import uuid
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import cached_property
from html import escape
from typing import Any, NamedTuple

from syna.atlassian_import.access import NOBODY, Kept, PlaceAccess, Readers
from syna.atlassian_import.ids import object_id
from syna.atlassian_import.jira import columns as c
from syna.atlassian_import.jira.access import SEE_WATCHERS, Access
from syna.atlassian_import.jira.columns import Column, Columns, Used, property_id, word
from syna.atlassian_import.jira.moves import Moves
from syna.atlassian_import.jira.views import (
    Scope,
    Translation,
    Translator,
    Unsayable,
    View,
    board_view,
    projects_of,
    read,
)
from syna.atlassian_import.model import (
    Attachment,
    Change,
    Field,
    Holder,
    HolderKind,
    Issue,
    IssueComment,
    JiraBackup,
    NamedItem,
    Project,
    SavedFilter,
    Text,
    Transition,
    Workflow,
    Worklog,
)
from syna.atlassian_import.people import People, entrance_of
from syna.atlassian_import.rows import (
    MAX_NAME,
    MAX_TITLE,
    FilePlan,
    Outcome,
    attachment_url,
    counted,
    folded,
    mentioned,
    refused,
    stored,
    with_blocks,
)
from syna.atlassian_import.text import File, Json, Person, comment_parts, to_comment, to_page
from syna.atlassian_import.text.blocks import Ids, container, content_node, text_node
from syna.databases.properties import MAX_RELATIONS, PropertyType, Schema
from syna.databases.status_rules import MAX_RULES

T = PropertyType
# A text of the history longer than this is cut.
MAX_CHANGE = 10_000
_FIELD = re.compile(r"customfield_\d+")
# Of a relation to what is in another project, which is a list of pages.
_ELSEWHERE = ":elsewhere"
_BACK = ":back"
# Where the fields of a change of Jira are here, when they are not called as their columns.
_CHANGED = {
    "summary": "title",
    "issuetype": "type",
    "Fix Version": "fixVersions",
    "Version": "versions",
    "Component": "components",
    "Parent": "parent",
    "Parent Issue": "parent",
    "Attachment": "attachments",
}
_SHOWN = ("key", "type", "status", "priority", "assignee", "reporter", "duedate", "updated")


@dataclass(frozen=True, slots=True)
class Context:
    """What of the workspace decides how the backup is written. It can be pickled."""

    workspace_id: uuid.UUID
    site: str
    # The level of each project that is brought in, by its id.
    levels: Mapping[str, int]
    # The accounts by address, and who the admin said wrote as each person: :class:`People`.
    by_address: Mapping[str, uuid.UUID] = field(default_factory=dict)
    authors: Mapping[str, uuid.UUID] = field(default_factory=dict)
    max_file_bytes: int = 1024 * 2**20
    language: str = "en"
    # The projects whose readers the backup does not tell, and the admin said: everybody.
    opened: frozenset[str] = frozenset()
    # The groups the backup only names, with the members the admin said they are, by address.
    groups: Mapping[str, Mapping[str, uuid.UUID]] = field(default_factory=dict)
    # The projects an earlier import brought in: their issues have the ids they would have now.
    earlier: frozenset[str] = frozenset()
    # The pages of the Confluence of the same company that are here, by the address of its site
    # and their id there.
    pages: Mapping[tuple[str, str], uuid.UUID] = field(default_factory=dict)

    def id_of(self, kind: str, source_id: str) -> uuid.UUID:
        return object_id(self.workspace_id, self.site, kind, source_id)


class Spot(NamedTuple):
    """An issue among those of its project."""

    number: int
    # Which of the readers of the project; -1: nobody, and it does not come.
    readers: int
    # Its place among the rows.
    place: int


@dataclass(slots=True)
class SprintPlan:
    """A sprint as a row of the database of the sprints of one project."""

    source_id: str
    row_id: uuid.UUID
    readers: Readers
    page: dict[str, Any]
    values: dict[str, Any]
    number: int


@dataclass(slots=True)
class ProjectPlan:
    project_id: str
    access: PlaceAccess = field(default_factory=lambda: PlaceAccess(NOBODY, NOBODY, NOBODY))
    # Whether anybody could ever open it here.
    comes: bool = False
    readers: list[Readers] = field(default_factory=list)
    issues: dict[str, Spot] = field(default_factory=dict)
    columns: list[Column] = field(default_factory=list)
    # Of each issue, what it is tied to: (property, issue).
    ties: dict[str, tuple[tuple[str, str], ...]] = field(default_factory=dict)
    next_number: int = 1
    sprint_columns: list[Column] = field(default_factory=list)
    sprints: list[SprintPlan] = field(default_factory=list)
    # Sprint to its row, for those with an issue somebody reads.
    sprint_rows: dict[str, str] = field(default_factory=dict)
    views: list[View] = field(default_factory=list)
    # Keys its issues had before, to the issue.
    former: dict[str, str] = field(default_factory=dict)
    # The page with its versions and components; empty when it has none.
    releases: dict[str, Any] = field(default_factory=dict)
    used: Used = field(default_factory=Used)
    outcomes: list[Outcome] = field(default_factory=list)

    def of(self, issue_id: str) -> Readers:
        return self.readers[self.issues[issue_id].readers]


class Jira:
    """The backup and what of it is asked again and again."""

    def __init__(
        self,
        backup: JiraBackup,
        context: Context,
        plans: Mapping[str, ProjectPlan] | None = None,
    ) -> None:
        self.backup = backup
        self.context = context
        self.plans: dict[str, ProjectPlan] = dict(plans or {})
        entrance = entrance_of(backup)
        self.people = People(
            backup.people(),
            backup.groups(),
            context.by_address,
            context.authors,
            context.groups,
            entrance,
        )
        # Whether of any of the groups that give access it is known who is in it.
        self.entrance_told = (
            entrance is None
            or entrance.groups is None
            or any(name in self.people.groups for name in entrance.groups)
        )
        self.projects: dict[str, Project] = {one.id: one for one in backup.projects()}
        self.fields: dict[str, Field] = {one.id: one for one in backup.fields()}
        self._access: dict[str, Access] = {}
        self._keys = {one.key.upper(): one.id for one in self.projects.values()}
        self._anybody: dict[Readers, bool] = {}
        # Of each project, the property of a field by its name in the history.
        self.changed: dict[str, dict[str, str]] = {}

    def word(self, name: str, *of: str) -> str:
        return word(name, self.context.language, *of)

    def access(self, project_id: str) -> Access:
        found = self._access.get(project_id)
        if found is None:
            found = self._access[project_id] = Access(
                self.projects[project_id],
                self.people.groups,
                self.fields.values(),
                entering=self.people.entering,
                entrance_told=self.entrance_told,
                opened=project_id in self.context.opened,
            )
        return found

    def anybody(self, readers: Readers) -> bool:
        """Whether somebody of them has an account here, or could be known by their address the
        day they have one. An issue of nobody would stay where nobody can open or delete it."""
        if readers.everyone:
            return True
        found = self._anybody.get(readers)
        if found is None:
            found = self._anybody[readers] = any(
                self.people.address(key) is not None for key in readers.keys
            )
        return found

    def of_type(self, type: str) -> list[Field]:
        return [one for one in self.fields.values() if one.type == type]

    # Where things are.

    @cached_property
    def places(self) -> dict[str, str]:
        """The project of each issue that is here, or comes now."""
        return {
            issue_id: project_id
            for project_id, plan in self.plans.items()
            for issue_id, spot in plan.issues.items()
            if spot.readers >= 0
        }

    @cached_property
    def _numbers(self) -> dict[str, dict[int, str]]:
        return {
            project_id: {spot.number: issue_id for issue_id, spot in plan.issues.items()}
            for project_id, plan in self.plans.items()
        }

    @cached_property
    def _former(self) -> dict[str, str]:
        return {key: id for plan in self.plans.values() for key, id in plan.former.items()}

    def issue_of(self, key: str) -> str | None:
        """The issue with this key now, or before it was moved."""
        key = key.strip().upper()
        prefix, _, number = key.rpartition("-")
        numbers = self._numbers.get(self._keys.get(prefix, ""), {})
        found = numbers.get(int(number)) if number.isdecimal() else None
        return found or self._former.get(key)

    def row_of(self, issue_id: str | None) -> uuid.UUID | None:
        return self.context.id_of("issue", issue_id) if issue_id in self.places else None

    # Who reads what is not an issue.

    def kept(self, project_id: str, issue: Issue, holder: Holder | None = None) -> Kept:
        """The readers of an issue, or those of them a comment is for. Jira tells whom a comment
        is for to who reads it, and to nobody who lets them read an issue: so it is not said."""
        readers = self.plans[project_id].of(issue.id)
        people: list[str] = []
        groups: list[str] = []
        if holder is not None:
            readers &= self.held(project_id, issue, holder)
            people, groups = self.access(project_id).names((holder,))
        return Kept(
            readers,
            tuple(self.people.author(key).name for key in people),
            tuple(groups),
            owners=(issue.reporter, issue.assignee, issue.creator),
        )

    def held(self, project_id: str, issue: Issue, holder: Holder) -> Readers:
        access = self.access(project_id)
        return access.holder(holder) | access.in_issue(holder, issue)

    def kept_place(self, project_id: str) -> Kept:
        """Whoever reads something of a project."""
        return Kept(self.plans[project_id].access.viewers)

    def viewers(self, project_id: str) -> dict[str, Any]:
        """Who the backup says that browses a project whatever is in it, for
        :func:`service.survey`: the people and the groups, those in its roles too."""
        access = self.access(project_id)
        people, groups = access.names(access.browsing())
        return {
            "everyone": access.browse.always.everyone,
            "untold": access.untold,
            "people": [key for key in people if key in self.people.entering],
            "groups": groups,
        }

    @cached_property
    def _shares(self) -> dict[str, tuple[tuple[str, str | None], ...]]:
        return self.backup.filter_projects()  # type: ignore[attr-defined]

    def readers_of_filter(self, one: SavedFilter) -> Readers:
        found = Readers(frozenset({one.owner} if one.owner else ()))
        for holder in one.shared_with:
            if holder.kind in (HolderKind.ANONYMOUS, HolderKind.LOGGED_IN):
                return Readers(everyone=True)
            if holder.kind is HolderKind.USER and holder.value:
                found |= Readers(frozenset({holder.value}))
            elif holder.kind is HolderKind.GROUP:
                found |= Readers(self.people.groups.get(holder.value or "", frozenset()))
        for project_id, role in self._shares.get(one.id, ()):
            access = self.access(project_id)
            if role is None:
                found |= access.browse.always
            else:
                found |= access.holder(Holder(HolderKind.PROJECT_ROLE, role))
        return found


# --- A project --------------------------------------------------------------


@dataclass(slots=True)
class _Seen:
    """What one pass over the issues of a project leaves, besides its plan."""

    # Issue to the one above it, by property: an id, or the key of an issue.
    above: dict[str, dict[str, str]] = field(default_factory=dict)
    sprints: dict[str, dict[str, None]] = field(default_factory=dict)
    ranks: dict[str, str] = field(default_factory=dict)
    levels: dict[str, int] = field(default_factory=dict)


def plan_projects(backup: JiraBackup, context: Context) -> dict[str, ProjectPlan]:
    """The projects that come, and those that are here already for what leads to them."""
    jira = Jira(backup, context)
    seen: dict[str, _Seen] = {}
    for project_id in jira.projects:
        if project_id in context.levels or project_id in context.earlier:
            jira.plans[project_id], seen[project_id] = _look(jira, project_id)
    # A number is given once: not again when its issue was deleted or went to another project.
    for project_id, last in backup.last_numbers().items():
        if project_id in jira.plans:
            jira.plans[project_id].next_number = last + 1
    chosen = [id for id in jira.plans if id in context.levels]
    ties = _tied(jira, seen)
    makers = {id: _Project(jira, jira.plans[id], seen[id], ties) for id in chosen}
    for maker in makers.values():
        maker.make()
    _views(jira, makers)
    return {id: plan for id, plan in jira.plans.items() if plan is not None}


def _look(jira: Jira, project_id: str) -> tuple[ProjectPlan, _Seen]:
    access, plan, seen = jira.access(project_id), ProjectPlan(project_id), _Seen()
    numbers: dict[Readers, int] = {}
    spots: list[tuple[str, int, int]] = []
    ranks = [one.id for one in jira.of_type(c.RANK)][:1]
    sprints = [one.id for one in jira.of_type(c.SPRINT)]
    parents = [*jira.of_type(c.EPIC_LINK), *jira.of_type(c.PARENT_LINK)]
    for issue in jira.backup.issues(project_id):
        for key in issue.former_keys:
            plan.former[key.upper()] = issue.id
        readers = access.readers(issue)
        index = numbers.get(readers)
        if index is None:
            index = -1
            if jira.anybody(readers):
                index = len(plan.readers)
                plan.readers.append(readers)
            numbers[readers] = index
        spots.append((issue.id, issue.number, index))
        if index < 0:
            continue
        look_at = {k: v for k, v in jira.fields.items() if k in issue.fields}
        c.look(plan.used, issue, index, look_at)
        if issue.security_level_id is not None:
            level = issue.security_level_id
            seen.levels[level] = seen.levels.get(level, 0) + 1
        if issue.parent_id is not None:
            seen.above.setdefault("parent", {})[issue.id] = issue.parent_id
        for one in parents:
            if isinstance(value := issue.fields.get(one.id), str) and value:
                seen.above.setdefault(one.id, {})[issue.id] = value
        for id in sprints:
            value = issue.fields.get(id)
            for sprint in value if isinstance(value, list) else [value] if value else ():
                seen.sprints.setdefault(str(sprint), {})[issue.id] = None
        if ranks and isinstance(rank := issue.fields.get(ranks[0]), str):
            seen.ranks[issue.id] = rank
    # In the order people gave them; those without one after, by number.
    order = sorted(
        spots, key=lambda one: (one[0] not in seen.ranks, seen.ranks.get(one[0], ""), one[1])
    )
    places = {id: place for place, (id, _, _) in enumerate(order, 1)}
    plan.issues = {id: Spot(number, index, places[id]) for id, number, index in spots}
    plan.access = access.place(plan.readers)
    plan.comes = jira.anybody(plan.access.viewers)
    return plan, seen


@dataclass(slots=True)
class _Tied:
    """What leads from an issue to another, of all the projects."""

    # Issue to (property without its place, the other issue), in order.
    of: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    # The words of a property, and that of the other side; None when both say the same.
    names: dict[str, tuple[str, str | None]] = field(default_factory=dict)
    outcomes: dict[str, list[Outcome]] = field(default_factory=dict)

    def add(self, issue_id: str, key: str, other: str) -> None:
        found = self.of.setdefault(issue_id, [])
        if (key, other) not in found:
            found.append((key, other))


def _tied(jira: Jira, seen: Mapping[str, _Seen]) -> _Tied:
    """The parents, the epics and the links between the issues that are here."""
    tied, places = _Tied(), jira.places
    names = {"parent": (jira.word("parent"), jira.word("subtasks"))}
    for kind in (c.EPIC_LINK, c.PARENT_LINK):
        for one in jira.of_type(kind):
            names[one.id] = (one.name, jira.word("children", one.name))
    for project_id, found in seen.items():
        plan = jira.plans[project_id]
        for key, above in found.above.items():
            tied.names[key] = names[key]
            for issue_id, value in sorted(above.items(), key=lambda one: plan.issues[one[0]].place):
                other = value if key == "parent" else jira.issue_of(value)
                if other in places:
                    tied.add(issue_id, key, other)
                    tied.add(other, f"{key}{_BACK}", issue_id)
                else:
                    tied.outcomes.setdefault(project_id, []).append(
                        Outcome("issue_link", f"{key}:{issue_id}", "issue_link.not_here", True)
                    )
    for link in jira.backup.links():
        source, target = places.get(link.source_id), places.get(link.target_id)
        project_id = source if source in jira.context.levels else target
        if project_id not in jira.context.levels:
            continue
        outcomes = tied.outcomes.setdefault(project_id, [])
        source_id = f"{link.name}:{link.source_id}:{link.target_id}"[:255]
        if source is None or target is None:
            outcomes.append(Outcome("issue_link", source_id, "issue_link.not_here", True))
            continue
        key = f"link:{link.name}"
        same = link.outward.strip().casefold() == link.inward.strip().casefold()
        tied.names[key] = (link.outward or link.name, None if same else link.inward or link.name)
        tied.add(link.source_id, key, link.target_id)
        tied.add(link.target_id, key if same else f"{key}{_BACK}", link.source_id)
        code = "issue_link.other_project" if source != target else None
        target_id = jira.context.id_of("issue", link.source_id)
        outcomes.append(Outcome("issue_link", source_id, code, target_id=target_id))
    return tied


class _Project:
    """Puts together the plan of a project that comes."""

    def __init__(self, jira: Jira, plan: ProjectPlan, seen: _Seen, tied: _Tied) -> None:
        self.jira, self.plan, self.seen, self.tied = jira, plan, seen, tied
        self.project = jira.projects[plan.project_id]
        self.access = jira.access(plan.project_id)
        self.context = jira.context
        self.columns: Columns
        self.schema: Schema

    def make(self) -> None:
        plan, jira, backup = self.plan, self.jira, self.jira.backup
        if not plan.comes:
            return
        projects = jira.projects.values()
        closed = frozenset(one.id for one in projects if not self._open_to_all(one.id))
        workflows = {one.name: one for one in backup.workflows()}
        types = {
            id: self.project.workflows[id] for id in plan.used.types if id in self.project.workflows
        }
        watchers = plan.access.viewers <= self.access.granted(SEE_WATCHERS).always
        self.columns = Columns(
            c.Site(
                statuses=list(backup.statuses()),
                types={one.id: one for one in self._types()},
                priorities=list(backup.priorities()),
                resolutions=list(backup.resolutions()),
                fields=jira.fields,
                versions={one.id: one.name for project in projects for one in project.versions},
                projects={one.id: one.key if one.id in closed else one.name for one in projects},
                closed=closed,
            ),
            plan.used,
            jira.people,
            project_id=plan.project_id,
            prefix=self.project.key.upper(),
            language=self.context.language,
            whole=c.open_readers(plan.readers, plan.access.viewers),
            watchers=watchers,
            named=_FIELD.findall(
                repr([one.rules for name in types.values() for one in _moves(workflows, name)])
            ),
        )
        statuses = [
            status
            for name in dict.fromkeys(types.values())
            if name in workflows
            for status in workflows[name].statuses
        ]
        self.columns.made(
            types=[one.id for one in self.project.issue_types],
            statuses=statuses,
            components=self.project.components,
            versions=self.project.versions,
            levels=self.project.security_levels,
        )
        self._relations()
        self._sprints()
        moves = Moves(plan.project_id, self.access, plan.access, jira.people, self.columns.columns)
        rules = moves.rules(workflows, types)
        assert len(rules) <= MAX_RULES
        if rules:
            self.column("status").config["rules"] = rules
        plan.columns = self.columns.columns
        self.schema = Schema([one.property().dump() for one in plan.columns])
        plan.views.append(View(jira.word("all"), "table", {"visible_properties": self._shown()}))
        plan.releases = self._releases()
        plan.outcomes += [
            *self.columns.outcomes,
            *moves.outcomes,
            *self.tied.outcomes.get(plan.project_id, ()),
            *self._levels(),
        ]

    def _open_to_all(self, project_id: str) -> bool:
        """Whether everybody who reads something of this project may open that one."""
        if project_id == self.project.id:
            return True
        return self.plan.access.viewers <= self.jira.access(project_id).browse.always

    def column(self, key: str) -> Column:
        return next(one for one in self.columns.columns if one.key == key)

    def _types(self) -> Iterator[NamedItem]:
        every = getattr(self.jira.backup, "issue_types", None)
        if every is not None:
            yield from every()
        yield from self.project.issue_types

    def _shown(self) -> list[str]:
        """Not every field: a table with all of them says nothing."""
        there = {one.key: one.id for one in self.columns.columns}
        return [there[key] for key in ("title", *_SHOWN, "sprint") if key in there]

    # What leads to other rows.

    def _relations(self) -> None:
        plan, places, tied = self.plan, self.jira.places, self.tied
        mine: dict[str, tuple[tuple[str, str], ...]] = {}
        wanted: dict[str, None] = {}
        many: set[str] = set()
        for issue_id, spot in plan.issues.items():
            found = tied.of.get(issue_id) if spot.readers >= 0 else None
            if not found:
                continue
            here = []
            count: dict[str, int] = {}
            for key, other in found:
                key = key if places[other] == plan.project_id else f"{key}{_ELSEWHERE}"
                wanted[key] = None
                here.append((key, other))
                count[key] = count.get(key, 0) + 1
            many |= {key for key, number in count.items() if number > MAX_RELATIONS}
            mine[issue_id] = tuple(here)
        plan.ties = mine
        database_id = str(self.context.id_of("database", plan.project_id))
        for name, (one, other) in tied.names.items():
            single = not name.startswith("link:")
            here = name in wanted or f"{name}{_BACK}" in wanted
            for key, words in ((name, one), (f"{name}{_BACK}", other)):
                if words is None:
                    continue
                if here:
                    # Both sides, or the one there is when they say the same.
                    config: dict[str, Any] = {"database_id": database_id, "two_way": False}
                    config["related_property_id"] = None
                    if other is not None:
                        back = f"{name}{_BACK}" if key == name else name
                        config |= {"two_way": True, "related_property_id": property_id(back)}
                    if single and key == name:
                        config["single"] = True
                    self.columns.add(Column(key, words, T.RELATION, config=config))
                if f"{key}{_ELSEWHERE}" in wanted:
                    self.columns.add(
                        Column(f"{key}{_ELSEWHERE}", self.jira.word("elsewhere", words), T.MENTION)
                    )
            if name in self.jira.fields and self.plan.used.has(name):
                code = "field.other_projects_apart" if f"{name}{_ELSEWHERE}" in wanted else None
                if f"{name}{_BACK}" in many:
                    code = "field.first_relations_shown"
                self.columns.say(name, code, name=self.jira.fields[name].name[:MAX_NAME])

    # The sprints.

    def _sprints(self) -> None:
        plan, jira, context = self.plan, self.jira, self.context
        fields = [one for one in jira.of_type(c.SPRINT) if plan.used.has(one.id)]
        if not self.seen.sprints or not fields:
            return
        self.columns.add(
            Column(
                "sprint",
                fields[0].name,
                T.RELATION,
                config={
                    "database_id": str(context.id_of("database", f"{plan.project_id}:sprints")),
                    "two_way": True,
                    "related_property_id": property_id("sprint:issues"),
                },
            )
        )
        for one in fields:
            self.columns.say(one.id, None, name=one.name[:MAX_NAME])
        plan.sprint_columns = self._sprint_columns()
        known = {one.id: one for one in jira.backup.sprints()}
        for sprint_id in sorted(self.seen.sprints, key=_as_number):
            sprint = known.get(sprint_id)
            if sprint is None:
                plan.outcomes.append(Outcome("sprint", sprint_id, "sprint.gone", missing=True))
                continue
            source_id = f"{plan.project_id}:{sprint_id}"
            row_id = context.id_of("sprint", source_id)
            plan.sprint_rows[sprint_id] = str(row_id)
            issues = self.seen.sprints[sprint_id]
            readers = NOBODY
            for index in {plan.issues[id].readers for id in issues}:
                readers |= plan.readers[index]
            number = len(plan.sprints) + 1
            detail = sprint.detail
            at = _moment(detail.get("start")) or self._began()
            plan.sprints.append(
                SprintPlan(
                    source_id,
                    row_id,
                    readers,
                    bare(row_id, sprint.name, at),
                    self._sprint_values(detail, sorted(issues, key=lambda id: plan.issues[id][2])),
                    number,
                )
            )
            plan.outcomes.append(Outcome("sprint", sprint_id, None, target_id=row_id))

    def _began(self) -> datetime:
        return self.jira.backup.created_at or datetime.now(UTC)

    def _sprint_columns(self) -> list[Column]:
        said = self.jira.word
        state = c.Choices("sprint:state")
        for name, group, color in (
            ("future", "to_do", "gray"),
            ("active", "in_progress", "blue"),
            ("closed", "complete", "green"),
        ):
            state.add(name, said(name), group=group, color=color)
        dates = {"date_format": "full", "time_format": "24h"}
        database_id = str(self.context.id_of("database", self.plan.project_id))
        return [
            Column("title", said("sprint"), T.TITLE),
            Column(
                "sprint:state",
                said("state"),
                T.STATUS,
                config={
                    "options": state.options,
                    "default_option_id": state.options[0]["id"],
                },
                options=state.ids,
            ),
            Column("sprint:dates", said("dates"), T.DATE, config=dict(dates)),
            Column("sprint:completed", said("completed"), T.DATE, config=dict(dates)),
            Column("sprint:goal", said("goal"), T.TEXT),
            Column(
                "sprint:issues",
                said("issues"),
                T.RELATION,
                config={
                    "database_id": database_id,
                    "two_way": True,
                    "related_property_id": property_id("sprint"),
                },
            ),
        ]

    def _sprint_values(self, detail: Mapping[str, Any], issues: Sequence[str]) -> dict[str, Any]:
        state = self.plan.sprint_columns[1]
        values: dict[str, Any] = {state.id: state.options[detail.get("state") or "future"]}
        start, end = detail.get("start"), detail.get("end")
        if start or end:
            later = end if start and end and end > start else None
            values[property_id("sprint:dates")] = c.date_value(start or end, later)
        if detail.get("completed"):
            values[property_id("sprint:completed")] = c.date_value(detail["completed"])
        if goal := str(detail.get("goal") or "").replace("\x00", "").strip():
            values[property_id("sprint:goal")] = goal[:10_000]
        rows = [str(self.context.id_of("issue", id)) for id in issues]
        values[property_id("sprint:issues")] = rows
        return values

    # The versions and the components.

    def _releases(self) -> dict[str, Any]:
        project, said = self.project, self.jira.word
        parts = []
        if (project.description or "").strip():
            parts.append(_paragraphs(project.description or ""))
        if project.versions:
            heads = ("version", "state", "start", "release", "description")
            rows = [
                (
                    one.name,
                    said(
                        "put_away"
                        if one.detail.get("archived")
                        else "released"
                        if one.detail.get("released")
                        else "unreleased"
                    ),
                    str(one.detail.get("start") or "")[:10],
                    str(one.detail.get("release") or "")[:10],
                    str(one.detail.get("description") or ""),
                )
                for one in project.versions
            ]
            parts.append(_table([said(name) for name in heads], rows))
        if project.components:
            rows = [
                (
                    one.name,
                    self.jira.people.author(one.detail.get("lead")).name,
                    str(one.detail.get("description") or ""),
                )
                for one in project.components
            ]
            parts.append(
                _table([said(name) for name in ("component", "lead", "description")], rows)
            )
        if not parts:
            return {}
        source_id = f"{project.id}:releases"
        links = Links(self.jira, project.id, None)
        converted = to_page(
            Text("storage", "".join(parts)),
            links,
            seed=source_id,
            language=self.context.language,
        )
        page_id = self.context.id_of("extra_page", source_id)
        return bare(page_id, said("releases"), self._began(), converted.content)

    def _levels(self) -> Iterator[Outcome]:
        """What the levels of security are here: their people as they are now."""
        for level in self.project.security_levels:
            if level.id not in self.seen.levels:
                continue
            kinds = {holder.kind for holder in level.holders}
            code = None
            if HolderKind.UNKNOWN in kinds:
                code = "restriction.unknown_holder"
            elif kinds & {HolderKind.GROUP, HolderKind.PROJECT_ROLE, HolderKind.GROUP_FIELD}:
                code = "restriction.group_as_people"
            detail = {"issues": self.seen.levels[level.id]}
            yield Outcome("restriction", f"{self.project.id}:{level.id}"[:255], code, detail=detail)

    # The views.

    def scope(self) -> Scope:
        jira, plan = self.jira, self.plan
        fields: dict[str, str | None] = {}
        for one in jira.fields.values():
            name = one.name.casefold()
            fields[name] = None if name in fields else one.id
        sprints = dict(plan.sprint_rows)
        for one in plan.sprints:
            sprints[one.page["title"].casefold()] = str(one.row_id)

        def issue(key: str) -> str | None:
            found = jira.issue_of(key)
            here = found is not None and jira.places.get(found) == plan.project_id
            return str(self.context.id_of("issue", found)) if found and here else None

        def number(key: str) -> int | None:
            found = jira.issue_of(key)
            spot = plan.issues.get(found or "")
            return spot.number if spot is not None else None

        return Scope(
            project=self.project,
            columns={one.key: one for one in plan.columns},
            people=jira.people,
            issue=issue,
            sprints=sprints,
            number=number,
            fields=fields,
            priorities=tuple(one.id for one in jira.backup.priorities()),
        )


def _moves(workflows: Mapping[str, Workflow], name: str) -> tuple[Transition, ...]:
    return workflows[name].transitions if name in workflows else ()


def _views(jira: Jira, makers: Mapping[str, _Project]) -> None:
    """The boards and the filters, each in the databases of the projects it is about."""
    makers = {id: maker for id, maker in makers.items() if maker.plan.comes}
    if not makers:
        return
    translators: dict[str, Translator] = {}
    for id, maker in makers.items():
        translators[id] = Translator(maker.scope(), maker.schema)
    first = next(iter(makers.values())).plan.outcomes
    filters = {one.id: one for one in jira.backup.filters()}
    queries = {id: read(one.query) for id, one in filters.items()}

    def places(filter_id: str | None) -> tuple[str, ...]:
        query = queries.get(filter_id or "")
        found = projects_of(query, jira.projects.values()) if query is not None else ()
        return tuple(one.id for one in found)

    def hidden(filter_id: str, project_id: str) -> bool:
        """Whether some who would see the view did not see the filter."""
        readers = jira.readers_of_filter(filters[filter_id])
        return not makers[project_id].plan.access.viewers <= readers

    def translated(filter_id: str, project_id: str) -> tuple[Translation | None, str | None]:
        query = queries[filter_id]
        assert query is not None
        try:
            return translators[project_id].translate(query), None
        except Unsayable as exc:
            return None, str(exc)[:MAX_NAME]

    plain: set[str] = set()
    for board in jira.backup.boards():
        about = places(board.filter_id)
        coming = [id for id in about if id in makers]
        code: str | None = None if coming else "board.no_project"
        if about and not coming:
            code = "project.not_chosen"
        placed, stopped = 0, None
        for id in coming:
            assert board.filter_id is not None
            if hidden(board.filter_id, id):
                # Its name and what it shows were for fewer people than read the project: one
                # board of everything stands for all such boards.
                code = "board.private"
                if id not in plain:
                    plain.add(id)
                    status = {one.key: one.id for one in makers[id].plan.columns}["status"]
                    view = View(jira.word("board"), "board", {"group_by": status}, code)
                    makers[id].plan.views.append(view)
                    placed += 1
                continue
            found, stopped = translated(board.filter_id, id)
            maker = makers[id]
            columns = {one.key: one for one in maker.plan.columns}
            view = board_view(board, board.name[:MAX_NAME], columns, found)
            maker.plan.views.append(view)
            placed += 1
            code = view.code
        detail = {"stopped_by": stopped} if stopped else {}
        first.append(Outcome("board", board.id, code, missing=not placed, detail=detail))
    for id, one in filters.items():
        about = places(id)
        coming = [place for place in about if place in makers]
        code, stopped, placed = None, None, 0
        if queries[id] is None:
            code = "filter.unreadable"
        elif not coming:
            code = "project.not_chosen" if about else "filter.no_project"
        for place in coming:
            if hidden(id, place):
                # A board of it is a view already, with the same conditions.
                code = "filter.private"
                continue
            found, stopped = translated(id, place)
            if found is None:
                code = "filter.not_as_view"
                continue
            placed += 1
            code = found.code or code
            maker = makers[place]
            config: dict[str, Any] = {"visible_properties": maker._shown()}
            if found.filter is not None:
                config["filter"] = found.filter
            if found.sorts:
                config["sorts"] = found.sorts
            maker.plan.views.append(View(one.name[:MAX_NAME] or "-", "table", config, found.code))
        if placed and len(coming) > 1 and code is None:
            code = "filter.one_view_each"
        detail = {"stopped_by": stopped} if stopped else {}
        first.append(Outcome("filter", id, code, missing=not placed, detail=detail))


def around(jira: Jira) -> Iterator[Outcome]:
    """What is of no project that comes. ``jira`` has the plans of those that do."""
    levels = jira.context.levels
    coming = [plan for id, plan in jira.plans.items() if id in levels and plan.comes]
    for project in jira.projects.values():
        if project.id not in levels:
            yield Outcome("project", project.id, "project.not_chosen", missing=True)
    made = {column.key for plan in coming for column in plan.columns}
    for one in jira.fields.values():
        if one.id not in made and not any(plan.used.has(one.id) for plan in coming):
            yield Outcome(
                "field", one.id, "field.never_used", True, detail={"name": one.name[:120]}
            )
        elif one.type == c.RANK:
            yield Outcome("field", one.id, "field.rank_as_order", detail={"name": one.name[:120]})
    placed = {id for plan in coming for id in plan.sprint_rows}
    for sprint in jira.backup.sprints():
        if sprint.id not in placed:
            yield Outcome("sprint", sprint.id, "sprint.without_issues", missing=True)
    if not coming:
        for board in jira.backup.boards():
            yield Outcome("board", board.id, "project.not_chosen", missing=True)
        for one in jira.backup.filters():
            yield Outcome("filter", one.id, "project.not_chosen", missing=True)
    # What no import makes again, of the whole site whatever comes of it. By its id: a name can say
    # what only who runs a project read there.
    for rule in jira.backup.automation_rules():
        detail = {"enabled": rule["state"] == "ENABLED"}
        yield Outcome("automation_rule", str(rule["id"]), "automation.rules", True, detail=detail)
    # A script has no id: its place among those of a backup is always the same.
    for number, script in enumerate(jira.backup.scripts(), 1):
        source_id = f"{script['place']}:{number}"
        yield Outcome("script", source_id, "automation.scripts", missing=True)


# --- An issue ---------------------------------------------------------------


@dataclass(slots=True)
class KeptPlan:
    """What of an issue is for some of its readers: a page inside it, with the comments and
    the work written for them."""

    source_id: str
    holder: Holder
    page: dict[str, Any]


@dataclass(slots=True)
class IssuePlan:
    """The rows of an issue, without who reads it."""

    issue_id: str
    # Empty when the issue does not come: then there are only outcomes.
    page: dict[str, Any] = field(default_factory=dict)
    values: dict[str, Any] = field(default_factory=dict)
    number: int = 0
    position: float = 0
    kept: list[KeptPlan] = field(default_factory=list)
    threads: list[dict[str, Any]] = field(default_factory=list)
    comments: list[dict[str, Any]] = field(default_factory=list)
    changes: list[dict[str, Any]] = field(default_factory=list)
    files: list[FilePlan] = field(default_factory=list)
    # The keys that lead to it: the one it has, and those it had.
    keys: tuple[str, ...] = ()
    outcomes: list[Outcome] = field(default_factory=list)


def plan(jira: Jira, issue: Issue) -> IssuePlan:
    """Everything of an issue of a project that comes."""
    if issue.id not in jira.places:
        return _left_out(jira, issue)
    return _Issue(jira, issue).made()


def _left_out(jira: Jira, issue: Issue) -> IssuePlan:
    """An issue nobody could ever open here, with what is on it."""
    code, backup = "access.nobody", jira.backup
    outcomes = [Outcome("issue", issue.id, code, missing=True)]
    for kind, found in (
        ("issue_comment", backup.comments(issue.id)),
        ("worklog", backup.worklogs(issue.id)),
        ("attachment", backup.attachments(issue.id)),
        ("link", backup.remote_links(issue.id)),
    ):
        prefix = "remote:" if kind == "link" else ""
        outcomes += [Outcome(kind, f"{prefix}{one.id}", code, missing=True) for one in found]
    groups = dict.fromkeys(one.group_id for one in backup.changes(issue.id))
    outcomes += [Outcome("change", id, code, missing=True) for id in groups]
    return IssuePlan(issue.id, outcomes=outcomes)


class Links:
    """What the texts of an issue point to (``text.Links``)."""

    def __init__(self, jira: Jira, project_id: str, issue: Issue | None) -> None:
        self.base_url = jira.backup.base_url
        self._jira = jira
        self._issue = issue

    @cached_property
    def _files(self) -> dict[str, File]:
        if self._issue is None:
            return {}
        context = self._jira.context
        # Two files of an issue may have one name: a text means the last one.
        return {
            one.name.casefold(): File(
                attachment_url(context.id_of("attachment", one.id)), one.name, one.media_type
            )
            for one in self._jira.backup.attachments(self._issue.id)
            if refused(one, context.max_file_bytes) is None
        }

    def page(self, space_key: str | None, title: str) -> str | None:
        return None

    def content(self, content_id: str) -> str | None:
        return None

    def attachment(
        self,
        name: str,
        *,
        space_key: str | None = None,
        page_title: str | None = None,
        content_id: str | None = None,
    ) -> File | None:
        if page_title is not None or content_id is not None:
            return None
        return self._files.get(name.casefold())

    def files(
        self, *, space_key: str | None = None, page_title: str | None = None
    ) -> Sequence[File]:
        return tuple(self._files.values()) if page_title is None else ()

    def person(self, key_or_username: str) -> Person | None:
        person = self._jira.people.person(key_or_username)
        if person is None:
            return None
        account = self._jira.people.author(person.key).user_id
        return Person(str(account) if account else None, person.name)

    def issue(self, key: str) -> str | None:
        row_id = self._jira.row_of(self._jira.issue_of(key))
        return f"/pages/{row_id}" if row_id else None

    def include(self, space_key: str | None, title: str, excerpt: str | None) -> Text | None:
        return None

    def thread(self, marker: str) -> str | None:
        return None

    def database(self, kind: str, params: Mapping[str, str]) -> str | None:
        return None


class _Issue:
    def __init__(self, jira: Jira, issue: Issue) -> None:
        self.jira, self.issue, self.context = jira, issue, jira.context
        self.project = jira.plans[issue.project_id]
        self.id = self.context.id_of("issue", issue.id)
        self.readers = self.project.of(issue.id)
        self.links = Links(jira, issue.project_id, issue)
        self.plan = IssuePlan(issue.id)
        # A backup may not say when: never later than it was taken.
        self.began: datetime = issue.at or jira.backup.created_at or datetime.now(UTC)
        self.lost: list[str] = []
        self._kept: dict[Readers, KeptPlan] = {}

    def made(self) -> IssuePlan:
        issue, plan, context = self.issue, self.plan, self.context
        spot = self.project.issues[issue.id]
        plan.number, plan.position = spot.number, float(spot.place)
        plan.keys = tuple(dict.fromkeys(key.upper() for key in (issue.key, *issue.former_keys)))
        found = c.values_of(issue, self.project.columns, self.jira.people)
        values = found.values
        if files := self._files():
            values[property_id("attachments")] = files
        for key, other in self.project.ties.get(issue.id, ()):
            values.setdefault(property_id(key), []).append(str(context.id_of("issue", other)))
        self._in_sprints(values)
        plan.values = values
        last = self._history()
        self._body(found.long, last)
        self._comments()
        self._work()
        code: str | None = None
        detail: dict[str, Any] = {}
        if self.lost:
            code, detail = "issue.text_changed", {"lost": counted(self.lost)}
        elif found.lost:
            code, detail = "issue.value_left_out", {"fields": found.lost[:20]}
        self.say("issue", issue.id, code, target_id=self.id, detail=detail)
        return plan

    def say(self, kind: str, source_id: str, code: str | None = None, **more: Any) -> None:
        self.plan.outcomes.append(Outcome(kind, source_id[:255], code, **more))

    @property
    def on(self) -> dict[str, str]:
        """Of what is missing: what it was on, told to who reads that."""
        return {"on": self.issue.id}

    def who(self, key: str | None) -> tuple[uuid.UUID | None, dict[str, str] | None]:
        """The account of who wrote something, and their name when they have none."""
        author = self.jira.people.author(key)
        if author.user_id is not None or not author.name:
            return author.user_id, None
        return None, {"author": author.name[:MAX_NAME]}

    def _in_sprints(self, values: dict[str, Any]) -> None:
        rows: dict[str, None] = {}
        for one in self.jira.of_type(c.SPRINT):
            value = self.issue.fields.get(one.id)
            for sprint in value if isinstance(value, list) else [value] if value else ():
                if (row := self.project.sprint_rows.get(str(sprint))) is not None:
                    rows[row] = None
        if rows:
            values[property_id("sprint")] = list(rows)

    # The text.

    def _blocks(self, text: Text, part: str) -> list[Json]:
        converted = to_page(
            text, self.links, seed=f"{self.issue.id}/{part}", language=self.context.language
        )
        self.lost += [loss.code for loss in converted.lost]
        return converted.content["content"][0]["content"]

    def _body(self, long: Iterable[tuple[str, str]], last: tuple[datetime, str | None]) -> None:
        """The description, and after it what is no value of a row: the environment, the texts
        too long for one, the addresses."""
        issue, ids = self.issue, Ids(f"{self.issue.id}/more")
        blocks: list[Json] = []
        if issue.description is not None and issue.description.text.strip():
            blocks += self._blocks(issue.description, "description")
        if issue.environment is not None and issue.environment.text.strip():
            inside = self._blocks(issue.environment, "environment")
            blocks.append(folded(ids, self.jira.word("environment"), inside))
        for number, (name, text) in enumerate(long):
            inside = self._blocks(Text("plain", text), f"long/{number}")
            blocks.append(folded(ids, name, inside))
        if addresses := self._addresses(ids):
            blocks.append(folded(ids, self.jira.word("links"), addresses))
        content = with_blocks({"type": "doc", "content": []}, blocks) if blocks else None
        creator_id, created = self.who(issue.creator or issue.reporter)
        at, by = last
        editor_id, edited = self.who(by)
        names = {**(created or {}), **({"editor": edited["author"]} if edited else {})}
        self.plan.page = {
            **bare(self.id, issue.summary.replace("\x00", "") or issue.key, self.began, content),
            "content_author_id": creator_id,
            "created_by_id": creator_id,
            "updated_by_id": editor_id,
            "updated_at": max(issue.changed_at or at, self.began),
            "origin": names or None,
        }

    def _addresses(self, ids: Ids) -> list[Json]:
        blocks = []
        for one in self.jira.backup.remote_links(self.issue.id):
            title = (one.title or one.url).strip()[:500] or "-"
            href = self._page_of(one.url)
            if href is None and one.url.startswith(("http://", "https://")):
                href = one.url
            source_id = f"remote:{one.id}"
            if href is None:
                self.say("link", source_id, "link.not_found", missing=True, detail=self.on)
                continue
            marks = {"link": {"href": href}}
            words = [text_node(title, marks)]
            if one.relationship:
                words.insert(0, text_node(f"{one.relationship[:MAX_NAME]}: ", {}))
            blocks.append(container(ids, content_node("bulletListItem", words)))
            self.say("link", source_id, target_id=self.id)
        return blocks

    def _page_of(self, url: str) -> str | None:
        """The page here of an address of Confluence."""
        if not self.context.pages:
            return None
        rest = url.partition("://")[2]
        site, _, number = rest.partition("/pages/viewpage.action?pageId=")
        if not number:
            return None
        id = number.partition("&")[0]
        page_id = self.context.pages.get((site.strip("/").lower(), id))
        return f"/pages/{page_id}" if page_id else None

    # The files.

    def _files(self) -> list[str]:
        ids = []
        for one in self.jira.backup.attachments(self.issue.id):
            code = refused(one, self.context.max_file_bytes)
            if code is not None:
                self.say("attachment", one.id, code, missing=True, detail=self.on)
                continue
            self.plan.files.append(self._file(one))
            ids.append(str(self.plan.files[-1].id))
        return ids

    def _file(self, one: Attachment) -> FilePlan:
        author_id, origin = self.who(one.by)
        return FilePlan(
            id=self.context.id_of("attachment", one.id),
            attachment_id=one.id,
            version=one.version,
            source_id=one.id,
            name=one.name,
            media_type=one.media_type,
            at=one.at or self.began,
            author_id=author_id,
            origin=origin or {},
        )

    # What was changed.

    def _history(self) -> tuple[datetime, str | None]:
        """The changes, one row for each time somebody saved. Returns the last one: when, who."""
        groups: dict[str, list[Change]] = {}
        for one in self.jira.backup.changes(self.issue.id):
            groups.setdefault(one.group_id, []).append(one)
        last = (self.began, self.issue.creator or self.issue.reporter)
        for group_id, items in groups.items():
            first = items[0]
            author_id, origin = self.who(first.by)
            at = first.at or self.began
            if at >= last[0]:
                last = (at, first.by)
            long = any(len(text or "") > MAX_CHANGE for one in items for text in (one.old, one.new))
            id = self.context.id_of("change", group_id)
            self.plan.changes.append(
                {
                    "id": id,
                    "row_id": self.id,
                    "changed_at": at,
                    "author_id": author_id,
                    "author_name": origin["author"] if origin else None,
                    "items": [self._item(one) for one in items],
                }
            )
            self.say("change", group_id, "change.long_text_cut" if long else None, target_id=id)
        return last

    def _item(self, one: Change) -> dict[str, Any]:
        def cut(text: str | None) -> str | None:
            return text.replace("\x00", "")[:MAX_CHANGE] if text else None

        item: dict[str, Any] = {"field": one.field[:MAX_NAME], "old": cut(one.old)}
        item["new"] = cut(one.new)
        if (found := self._columns_changed.get(one.field)) is not None:
            item["property_id"] = found
        return item

    @property
    def _columns_changed(self) -> dict[str, str]:
        """The property of each field, by the name the history has for it."""
        found = self.jira.changed.get(self.issue.project_id)
        if found is None:
            keys = {one.key: one.id for one in self.project.columns}
            found = keys | {
                one.name: keys[one.id] for one in self.jira.fields.values() if one.id in keys
            }
            found |= {name: keys[key] for name, key in _CHANGED.items() if key in keys}
            if "sprint" in keys:
                found |= {one.name: keys["sprint"] for one in self.jira.of_type(c.SPRINT)}
            self.jira.changed[self.issue.project_id] = found
        return found

    # What was said.

    def _comments(self) -> None:
        """Each comment is a discussion of its own: in Jira nothing is an answer."""
        for one in self.jira.backup.comments(self.issue.id):
            page_id = self._where(one.visible_to)
            if page_id is None:
                self.say("issue_comment", one.id, "access.nobody", missing=True)
                continue
            self._comment(one, page_id)

    def _where(self, holder: Holder | None) -> uuid.UUID | None:
        """The page a comment is on: that of the issue, or one only those it is for read."""
        if holder is None:
            return self.id
        readers = self.readers & self.jira.held(self.issue.project_id, self.issue, holder)
        if readers == self.readers:
            return self.id
        if not self.jira.anybody(readers):
            return None
        found = self._kept.get(readers)
        if found is None:
            source_id = f"{self.issue.id}:{holder.kind.value}:{holder.value}"[:255]
            _, groups = self.jira.access(self.issue.project_id).names((holder,))
            page_id = self.context.id_of("kept_comments", source_id)
            title = self.jira.word("comments_for", groups[0] if groups else "-")
            found = self._kept[readers] = KeptPlan(
                source_id, holder, bare(page_id, title, self.began)
            )
            self.plan.kept.append(found)
        return found.page["id"]

    def _comment(self, one: IssueComment, page_id: uuid.UUID) -> None:
        converted = to_comment(one.body, self.links, language=self.context.language)
        bodies = comment_parts(converted.content)
        if not bodies:
            # On which issue is not said of one for some people: nothing tells that it was there.
            detail = self.on if page_id == self.id else {}
            self.say("issue_comment", one.id, "comment.empty", missing=True, detail=detail)
            return
        at = one.at or self.began
        edited = one.changed_at if one.changed_at and one.changed_at != one.at else None
        thread_id = self.context.id_of("thread", one.id)
        rows = self._said(one.id, "issue_comment", thread_id, one.by, at, edited, bodies)
        self._thread(thread_id, page_id, rows)
        code, detail = None, {}
        if converted.lost:
            code = "comment.text_changed"
            detail = {"lost": counted(loss.code for loss in converted.lost)}
        elif len(bodies) > 1:
            code = "comment.in_parts"
        self.say("issue_comment", one.id, code, target_id=rows[0]["id"], detail=detail)

    def _said(
        self,
        source_id: str,
        kind: str,
        thread_id: uuid.UUID,
        by: str | None,
        at: datetime,
        edited: datetime | None,
        bodies: list[list[Json]],
    ) -> list[dict[str, Any]]:
        author_id, origin = self.who(by)
        return [
            {
                "id": self.context.id_of(kind, source_id if not part else f"{source_id}@{part}"),
                "thread_id": thread_id,
                "author_id": author_id,
                "body": body,
                "mentioned_user_ids": mentioned(body),
                "edited_at": edited,
                "origin": origin,
                "created_at": at + timedelta(microseconds=part),
            }
            for part, body in enumerate(bodies)
        ]

    def _thread(self, thread_id: uuid.UUID, page_id: uuid.UUID, rows: list[dict[str, Any]]) -> None:
        self.plan.threads.append(
            {
                "id": thread_id,
                "target_type": "page",
                "target_id": page_id,
                "anchored": False,
                "quote": None,
                "anchor_version": None,
                "created_by_id": rows[0]["author_id"],
                "resolved_at": None,
                "last_activity_at": rows[-1]["created_at"],
                "created_at": rows[0]["created_at"],
            }
        )
        self.plan.comments += rows

    def _work(self) -> None:
        """The hours people logged, in one discussion of the issue."""
        found: dict[uuid.UUID, list[Worklog]] = {}
        for one in self.jira.backup.worklogs(self.issue.id):
            page_id = self._where(one.visible_to)
            if page_id is None:
                self.say("worklog", one.id, "access.nobody", missing=True)
            else:
                found.setdefault(page_id, []).append(one)
        for page_id, logs in found.items():
            logs.sort(key=lambda one: (one.at or self.began, one.id))
            where = self.issue.id if page_id == self.id else str(page_id)
            thread_id = self.context.id_of("worklogs", where)
            rows = []
            for one in logs:
                rows += self._worked(one, thread_id)
            self._thread(thread_id, page_id, rows)

    def _worked(self, one: Worklog, thread_id: uuid.UUID) -> list[dict[str, Any]]:
        nodes: list[Json] = [
            {
                "type": "text",
                "text": f"{self.jira.word('worked')}: {_span(one.seconds)}",
                "marks": [{"type": "bold"}],
            }
        ]
        if one.note is not None and one.note.text.strip():
            converted = to_comment(one.note, self.links, language=self.context.language)
            if converted.content:
                nodes += [{"type": "hardBreak"}, *converted.content]
        bodies = comment_parts(nodes)
        rows = self._said(one.id, "worklog", thread_id, one.by, one.at or self.began, None, bodies)
        self.say("worklog", one.id, "worklog.as_comment", target_id=rows[0]["id"])
        return rows


# --- Pieces -----------------------------------------------------------------


_NOTHING: Json = {"type": "doc", "content": []}
_empty: tuple[bytes, str, Json | None] | None = None


def bare(
    page_id: uuid.UUID, title: str, at: datetime, content: Json | None = None
) -> dict[str, Any]:
    """The columns of a page nobody is known to have written."""
    global _empty
    if content is not None:
        saved, text, snapshot = stored(content)
    else:
        # Most of the rows have no text: the same nothing for all of them.
        _empty = _empty or stored(_NOTHING)
        saved, text, snapshot = _empty
    return {
        "id": page_id,
        "title": title[:MAX_TITLE],
        "state": saved,
        "content_text": text,
        "content_json": snapshot,
        "version": 1,
        "content_author_id": None,
        "created_by_id": None,
        "updated_by_id": None,
        "created_at": at,
        "updated_at": at,
        "origin": None,
    }


def _span(seconds: int) -> str:
    hours, minutes = divmod(max(seconds, 0) // 60, 60)
    parts = [f"{hours}h"] if hours else []
    if minutes or not hours:
        parts.append(f"{minutes}m")
    return " ".join(parts)


def _moment(text: str | None) -> datetime | None:
    return datetime.fromisoformat(text) if text else None


def _as_number(id: str) -> tuple[int, str]:
    return len(id), id


def _paragraphs(text: str) -> str:
    lines = [line.strip() for line in text.splitlines()]
    return "".join(f"<p>{escape(line)}</p>" for line in lines if line)


def _table(heads: Iterable[str], rows: Iterable[Iterable[str]]) -> str:
    def line(cells: Iterable[str], tag: str) -> str:
        return "<tr>" + "".join(f"<{tag}>{escape(one)}</{tag}>" for one in cells) + "</tr>"

    body = "".join(line(row, "td") for row in rows)
    return f"<table><tbody>{line(heads, 'th')}{body}</tbody></table>"
