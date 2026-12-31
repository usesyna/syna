"""The transitions of the workflows of a project as the rules of a status
(``syna.databases.status_rules``).

A transition says where it starts and where it leads, for the issues of the types that follow its
workflow. Its conditions become who may do it, the validators we know what has to be filled in,
and the functions we know what is written with it. One we do not know is left out and said, with
its class: whoever could move an issue still can, and the report tells what is not checked any
more. None of them ever decided who reads.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from syna.atlassian_import.access import PlaceAccess, Readers
from syna.atlassian_import.jira.access import Access
from syna.atlassian_import.jira.columns import Column, option_id, property_id
from syna.atlassian_import.model import Holder, HolderKind, Transition, Workflow
from syna.atlassian_import.people import People
from syna.atlassian_import.rows import Outcome
from syna.databases.properties import STORED, PropertyType
from syna.databases.status_rules import (
    MAX_REQUIRED,
    MAX_RULES,
    MAX_SET,
    MAX_WHO,
    NONE,
)

type Json = dict[str, Any]
T = PropertyType
_ADMINS: list[Json] = [{"kind": "admins"}]
# Alternatives of alternatives multiply: past this many it is not a rule a person could read.
_MAX_WAYS = 30

# What Jira does at each transition whatever the workflow is, and Syna does too.
_OWN = frozenset(
    {
        "UpdateIssueStatusFunction",
        "CreateCommentFunction",
        "GenerateChangeHistoryFunction",
        "IssueReindexFunction",
        "FireIssueEventFunction",
        "IssueCreateFunction",
        "IssueStoreFunction",
        "UpdateWorklogFunction",
    }
)
# The names of the fields in a rule, where they are not those of the columns.
_FIELDS = {"fixVersion": "fixVersions", "component": "components", "summary": "title"}
_OF_THE_ISSUE = {HolderKind.REPORTER: "reporter", HolderKind.ASSIGNEE: "assignee"}


@dataclass(frozen=True, slots=True)
class _Way:
    """Who may do something, all of it together: some people, or anybody, who are also in each
    of these person properties."""

    people: Readers | None = None
    named: frozenset[str] = frozenset()

    def __and__(self, other: "_Way") -> "_Way":
        people = self.people if other.people is None else other.people
        if self.people is not None and other.people is not None:
            people = self.people & other.people
        return _Way(people, self.named | other.named)


_ANYBODY = (_Way(),)


@dataclass(slots=True)
class _Rule:
    """What is known of a transition so far."""

    ways: tuple[_Way, ...] = _ANYBODY
    required: dict[str, None] = field(default_factory=dict)
    written: dict[str, Json] = field(default_factory=dict)
    # Of each condition, validator or function that is not carried: (kind, class).
    left: list[tuple[str, str]] = field(default_factory=list)


def _last(name: str) -> str:
    return name.rpartition(".")[2].rpartition("$")[2]


class Moves:
    def __init__(
        self,
        project_id: str,
        access: Access,
        place: PlaceAccess,
        people: People,
        columns: Iterable[Column],
    ) -> None:
        self.project_id, self.access, self.people = project_id, access, people
        self.columns = {column.key: column for column in columns}
        self._editors = people.accounts(place.editors)
        self.outcomes: list[Outcome] = []

    # The rules of all the workflows.

    def rules(self, workflows: Mapping[str, Workflow], types: Mapping[str, str]) -> list[Json]:
        """``types``: the workflow of each issue type the project has issues of."""
        following: dict[str, list[str]] = {}
        for kind, name in types.items():
            following.setdefault(name, []).append(kind)
        one = len(following) == 1
        rules: list[Json] = []
        starts: list[Json] = []
        for name, kinds in following.items():
            workflow = workflows.get(name)
            if workflow is None:
                self.outcomes.append(
                    Outcome("transition", f"{self.project_id}/{name}"[:255], "workflow.gone", True)
                )
                continue
            when = None if one else self._when(kinds)
            if (first := self._start(workflow, when, one=one)) is not None:
                starts.append(first)
            for transition in workflow.transitions:
                rule = self._rule(workflow, transition, when)
                if rule is not None:
                    rules.append(rule)
        if len(rules) + len(starts) > MAX_RULES:
            self.outcomes = [
                Outcome(one.kind, one.source_id, "transition.too_many", missing=True)
                for one in self.outcomes
            ]
            return []
        return [*starts, *rules] if rules else []

    def _when(self, kinds: Iterable[str]) -> Json:
        column = self.columns["type"]
        options = dict.fromkeys(column.options[kind] for kind in kinds)
        return {"property_id": column.id, "option_ids": list(options)}

    def _status(self, id: str) -> str | None:
        return self.columns["status"].options.get(id)

    def _start(self, workflow: Workflow, when: Json | None, *, one: bool) -> Json | None:
        """Where a new issue starts, when it is not where all of them do."""
        option = self._status(workflow.initial or "")
        if option is None:
            return None
        if one:
            self.columns["status"].config["default_option_id"] = option
            return None
        # The name of a workflow is for who runs Jira: here, the types that start there.
        names = {one["id"]: one["name"] for one in self.columns["type"].config["options"]}
        kinds = ", ".join(names[id] for id in when["option_ids"]) if when else ""
        return {
            "id": option_id("rule", f"{workflow.name}/new"),
            "name": kinds[:100].strip() or "-",
            "from": [NONE],
            "to": option,
            "when": when,
            "who": [],
            "required": [],
            "set": [],
        }

    # One transition.

    def _rule(self, workflow: Workflow, transition: Transition, when: Json | None) -> Json | None:
        source_id = f"{self.project_id}/{workflow.name}/{transition.id}"[:255]
        to = self._status(transition.target)
        sources = transition.sources
        starts = None
        if sources is not None:
            starts = list(dict.fromkeys(filter(None, map(self._status, sources))))
        if to is None or starts == []:
            self._say(source_id, "transition.status_gone", missing=True)
            return None
        found = _Rule()
        for rule in transition.rules:
            self._read(rule, found)
        who, code = self._who(found.ways)
        if starts == [to]:
            # Nothing of a row changes there: Jira uses them to show a form, or to run a script.
            self._say(source_id, "transition.stays", missing=True)
            return None
        for number, (kind, name) in enumerate(found.left):
            self.outcomes.append(
                Outcome(
                    "transition",
                    f"{source_id}/{number}"[:255],
                    f"transition.{kind}_left_out",
                    missing=True,
                    detail={"class": name[:200], "transition": transition.name[:100]},
                )
            )
        if code is None and found.left:
            code = "transition.without_rules"
        self._say(source_id, code)
        return {
            "id": option_id("rule", f"{workflow.name}/{transition.id}"),
            "name": " ".join(transition.name.split())[:100] or "-",
            "from": starts,
            "to": to,
            "when": when,
            "who": who,
            "required": list(found.required)[:MAX_REQUIRED],
            "set": list(found.written.values())[:MAX_SET],
        }

    def _say(self, source_id: str, code: str | None, *, missing: bool = False) -> None:
        self.outcomes.append(Outcome("transition", source_id, code, missing))

    def _read(self, rule: Json, found: _Rule) -> None:
        if rule["kind"] == "condition":
            found.ways = _all(found.ways, self._condition(rule, found))
        elif rule["kind"] == "validator":
            self._validator(rule, found)
        else:
            self._function(rule, found)

    # Conditions.

    def _condition(self, rule: Json, found: _Rule) -> tuple[_Way, ...]:
        """The ways to meet it. One that is not known is met by anybody; inside "any of" it is
        left out, which lets in fewer."""
        if "match" in rule:
            if rule.get("negate"):
                found.left.append(("condition", "not"))
                return _ANYBODY
            if rule["match"] == "all":
                ways = _ANYBODY
                for child in rule["children"]:
                    ways = _all(ways, self._condition(child, found))
                return ways
            several: list[_Way] = []
            for child in rule["children"]:
                before = len(found.left)
                ways = self._condition(child, found)
                if len(found.left) == before or ways != _ANYBODY:
                    several += ways
            return tuple(dict.fromkeys(several)) or _ANYBODY
        ways = None if rule.get("negate") else self._known(rule)
        if ways is None:
            found.left.append(("condition", rule["class"]))
            return _ANYBODY
        return ways

    def _known(self, rule: Json) -> tuple[_Way, ...] | None:
        name, args = _last(rule["class"]), rule.get("args") or {}
        if name == "AlwaysTrueCondition":
            return _ANYBODY
        if name in ("AllowOnlyAssignee", "AllowOnlyReporter"):
            key = "assignee" if name == "AllowOnlyAssignee" else "reporter"
            return (_Way(named=frozenset({key})),) if self._person(key) else None
        if name in ("UserInGroupCondition", "UserInAnyGroupCondition", "UserInGroupsCondition"):
            wanted = [
                one for key in ("group", "groups", "hidGroupsList") for one in _names(args, key)
            ]
            return self._holders(Holder(HolderKind.GROUP, one) for one in wanted)
        if name in ("InProjectRoleCondition", "UserInAnyProjectRoleCondition"):
            wanted = [
                one
                for key in ("jira.projectrole.id", "hidProjectRolesList", "roles")
                for one in _names(args, key)
            ]
            return self._holders(Holder(HolderKind.PROJECT_ROLE, one) for one in wanted)
        if name in ("PermissionCondition", "PermissionValidator", "UserPermissionValidator"):
            return self._permission(args)
        if name == "UserIsInCustomFieldCondition":
            key = next(iter(_names(args, "field")), "")
            return (_Way(named=frozenset({key})),) if self._person(key) else None
        return None

    def _person(self, key: str) -> bool:
        column = self.columns.get(key)
        return column is not None and column.type is T.PERSON

    def _permission(self, args: Json) -> tuple[_Way, ...] | None:
        names = [args.get(key) for key in ("permissionKey", "permission", "vars.permission")]
        name = next((one for one in names if one), None)
        if not name:
            return None
        key = _PERMISSION_NAMES.get(name.lower().replace(" ", ""), name.upper())
        holders = [g.holder for g in self.access.project.grants if g.permission == key]
        # Given to nobody, nobody does it.
        return self._holders(holders) or (_Way(Readers()),)

    def _holders(self, holders: Iterable[Holder]) -> tuple[_Way, ...] | None:
        ways: list[_Way] = []
        people = Readers()
        holders = list(holders)
        for holder in holders:
            key = _OF_THE_ISSUE.get(holder.kind)
            if holder.kind is HolderKind.USER_FIELD:
                key = holder.value
            if key is None:
                people |= self.access.holder(holder)
            elif self._person(key):
                ways.append(_Way(named=frozenset({key})))
        if people:
            ways.insert(0, _Way(people))
        # Somebody it names, and none of them is known: a rule for nobody.
        return tuple(ways) or ((_Way(Readers()),) if holders else None)

    def _who(self, ways: tuple[_Way, ...]) -> tuple[list[Json], str | None]:
        """The people of a rule. Those without an account are not in it: they do nothing here."""
        found: list[Json] = []
        some_away = False
        for way in ways:
            persons = [
                {"kind": "person", "property_id": property_id(key)} for key in sorted(way.named)
            ]
            accounts = None if way.people is None else self.people.accounts(way.people)
            if way.people is not None and not way.people.everyone:
                some_away |= bool(self.people.waiting(way.people))
            everybody = accounts is None or way.people.everyone
            if everybody or (self._editors and self._editors <= accounts):
                if not persons:
                    return [], None
                found.append(persons[0] if len(persons) == 1 else {"kind": "all", "of": persons})
                continue
            for account in sorted(accounts):
                user: Json = {"kind": "user", "id": str(account)}
                found.append({"kind": "all", "of": [user, *persons]} if persons else user)
        if not found:
            return _ADMINS, "transition.for_admins"
        if len(found) > MAX_WHO:
            return _ADMINS, "transition.for_admins"
        return found, "transition.people_away" if some_away else None

    # Validators.

    def _validator(self, rule: Json, found: _Rule) -> None:
        name, args = _last(rule["class"]), rule.get("args") or {}
        if name in ("PermissionValidator", "UserPermissionValidator"):
            ways = self._permission(args)
            if ways is not None:
                found.ways = _all(found.ways, ways)
                return
        if name in ("FieldsRequiredValidator", "FieldRequiredValidator"):
            keys = [
                _FIELDS.get(one, one)
                for key in ("hidFieldsList", "fieldsList", "field")
                for one in _names(args, key)
            ]
            known = [self.columns[key] for key in keys if key in self.columns]
            usable = [
                one for one in known if one.type in STORED | {T.TITLE} and one.key != "status"
            ]
            if keys and len(usable) == len(keys):
                found.required |= dict.fromkeys(one.id for one in usable)
                return
        found.left.append(("validator", rule["class"]))

    # What is done after.

    def _function(self, rule: Json, found: _Rule) -> None:
        name, args = _last(rule["class"]), rule.get("args") or {}
        if name in _OWN:
            return
        entry = self._written(name, args)
        if entry is None:
            found.left.append(("function", rule["class"]))
        else:
            found.written[entry["property_id"]] = entry

    def _written(self, name: str, args: Json) -> Json | None:
        assignee = property_id("assignee")
        if name.startswith("Assign") and not self._person("assignee"):
            return None
        if name in ("AssignToCurrentUserFunction", "AssignToCurrentUserIfFunction"):
            return {"property_id": assignee, "source": "mover"}
        if name == "AssignToReporterFunction" and self._person("reporter"):
            return {"property_id": assignee, "source": property_id("reporter")}
        if name == "AssignToLeadFunction":
            lead = self.people.author(self.access.project.lead).user_id
            return {"property_id": assignee, "value": [str(lead)]} if lead else None
        if name not in ("UpdateIssueFieldFunction", "ClearFieldValuePostFunction"):
            return None
        key = args.get("field.name") or args.get("field") or ""
        if key == "security":
            # There it changes who reads the issue; here it would only change words.
            return None
        column = self.columns.get(_FIELDS.get(key, key))
        value = (args.get("field.value") or "").strip()
        if column is None or column.type not in (T.SELECT, T.PERSON, T.TEXT, T.DATE):
            return None
        if not value or value.lower() == "null" or value == "-1":
            return {"property_id": column.id, "value": None}
        if column.type is T.SELECT and value in column.options:
            return {"property_id": column.id, "value": column.options[value]}
        if column.type is T.PERSON:
            person = self.people.person(value)
            account = self.people.author(person.key).user_id if person else None
            return {"property_id": column.id, "value": [str(account)]} if account else None
        return {"property_id": column.id, "value": value} if column.type is T.TEXT else None


# As a rule names a permission before Jira 7.
_PERMISSION_NAMES = {
    "browse": "BROWSE_PROJECTS",
    "create": "CREATE_ISSUES",
    "edit": "EDIT_ISSUES",
    "assign": "ASSIGN_ISSUES",
    "assignable": "ASSIGNABLE_USER",
    "resolve": "RESOLVE_ISSUES",
    "comment": "ADD_COMMENTS",
    "delete": "DELETE_ISSUES",
    "close": "CLOSE_ISSUES",
    "attach": "CREATE_ATTACHMENTS",
    "work": "WORK_ON_ISSUES",
    "link": "LINK_ISSUES",
    "project": "ADMINISTER_PROJECTS",
    "move": "MOVE_ISSUES",
    "scheduleissues": "SCHEDULE_ISSUES",
    "schedule": "SCHEDULE_ISSUES",
}


def _names(args: Json, key: str) -> list[str]:
    """A list as the apps write one: "assignee@@customfield_10100@@"."""
    text = str(args.get(key) or "")
    parts = text.split("@@") if "@@" in text else text.split(",") if key != "group" else [text]
    return [part.strip() for part in parts if part.strip()]


def _all(one: tuple[_Way, ...], other: tuple[_Way, ...]) -> tuple[_Way, ...]:
    if one == _ANYBODY:
        return other
    if other == _ANYBODY:
        return one
    found = tuple(dict.fromkeys(a & b for a in one for b in other))
    return found if len(found) <= _MAX_WAYS else (_Way(Readers()),)
