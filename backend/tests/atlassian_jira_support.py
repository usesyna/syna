"""An invented Jira, and its backup as "Backup system" writes it.

:class:`Jira` is the general builder: people, groups, projects, roles, permission and security
schemes, workflows, fields, issues with all that hangs from them, sprints and boards. Every method
adds the rows Jira would, and gives back the id of what it made, as the backup has it. Moments are
given with their zone and written, as Jira does, without it. :func:`site` is a small Jira with a
bit of everything, for the tests of the import.

    jira = Jira()
    anna = jira.user("anna", "Anna Rossi", "anna@example.com")
    app = jira.project("APP", "App", lead=anna)
    jira.permit(app, "BROWSE_PROJECTS", "user", anna)
    issue = jira.issue(app, "It does not start", by=anna)
    jira.comment(issue, "Only for us", by=anna, group="developers")
    backup, files = jira.zip(), jira.attachments_zip()
"""

import itertools
import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape, quoteattr
from zoneinfo import ZoneInfo

from .documents import make_zip

T0 = datetime(2026, 1, 15, 9, 0, tzinfo=UTC)
TYPES = "com.atlassian.jira.plugin.system.customfieldtypes:"
AGILE = "com.pyxis.greenhopper.jira:"
CONDITION = "com.atlassian.jira.workflow.condition."
VALIDATOR = "com.atlassian.jira.workflow.validator."
FUNCTION = "com.atlassian.jira.workflow.function."

# Ids a new Jira starts with.
OPEN, IN_PROGRESS, REOPENED, RESOLVED, CLOSED = "1", "3", "4", "5", "6"
TO_DO, REVIEW, DONE = "10000", "10001", "10002"
TASK, BUG, SUBTASK, EPIC = "10100", "10101", "10102", "10103"
HIGH, MEDIUM, LOW = "2", "3", "4"
FIXED, WONT_DO = "10200", "10201"


def after(**delta: float) -> datetime:
    return T0 + timedelta(**delta)


@dataclass(frozen=True)
class Rule:
    """A condition, a validator or a post function of a workflow, or a group of conditions."""

    name: str = ""
    args: dict[str, str] = field(default_factory=dict)
    negate: bool = False
    # Of a group: "AND" or "OR", with the conditions in it.
    match: str | None = None
    children: tuple["Rule", ...] = ()


@dataclass(frozen=True)
class Move:
    """A transition. ``sources``: None for any status; several share one action."""

    id: str
    name: str
    sources: tuple[str, ...] | None
    # None: back to where it starts.
    target: str | None
    conditions: tuple[Rule, ...] = ()
    validators: tuple[Rule, ...] = ()
    functions: tuple[Rule, ...] = ()


def _rule_xml(kind: str, rule: Rule) -> str:
    if rule.match:
        inside = "".join(_rule_xml(kind, child) for child in rule.children)
        return f'<conditions type="{rule.match}">{inside}</conditions>'
    args = "".join(
        f"<arg name={quoteattr(name)}>{escape(value)}</arg>"
        for name, value in ({"class.name": rule.name} | rule.args).items()
    )
    negate = ' negate="true"' if rule.negate else ""
    return f'<{kind} type="class"{negate}>{args}</{kind}>'


def descriptor(
    statuses: list[tuple[str, str]],
    moves: list[Move],
    *,
    initial: str | None = None,
    properties: dict[str, dict[str, str]] | None = None,
) -> str:
    """A workflow as Jira keeps it. ``statuses``: id and name; ``properties``: of a status."""
    steps = {status: str(number) for number, (status, _) in enumerate(statuses, 1)}

    def action(move: Move) -> str:
        restrict = "".join(_rule_xml("condition", rule) for rule in move.conditions)
        if restrict:
            restrict = f'<restrict-to><conditions type="AND">{restrict}</conditions></restrict-to>'
        validators = "".join(_rule_xml("validator", rule) for rule in move.validators)
        if validators:
            validators = f"<validators>{validators}</validators>"
        functions = "".join(
            _rule_xml("function", rule)
            for rule in (Rule(f"{FUNCTION}issue.UpdateIssueStatusFunction"), *move.functions)
        )
        step = "-1" if move.target is None else steps[move.target]
        return (
            f'<action id="{move.id}" name={quoteattr(move.name)}>'
            f'<meta name="jira.description"></meta>{restrict}{validators}<results>'
            f'<unconditional-result old-status="Not Done" status="Done" step="{step}">'
            f"<post-functions>{functions}</post-functions></unconditional-result></results>"
            "</action>"
        )

    shared = [move for move in moves if move.sources is not None and len(move.sources) > 1]
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE workflow PUBLIC "-//OpenSymphony Group//DTD OSWorkflow 2.8//EN" '
        '"http://www.opensymphony.com/osworkflow/workflow_2_8.dtd">\n<workflow>'
        '<meta name="jira.description">Invented</meta><initial-actions>'
        '<action id="1" name="Create"><results><unconditional-result old-status="null" '
        f'status="open" step="{steps[initial or statuses[0][0]]}"/></results></action>'
        "</initial-actions>"
    ]
    if anywhere := [move for move in moves if move.sources is None]:
        parts.append(f"<global-actions>{''.join(map(action, anywhere))}</global-actions>")
    if shared:
        parts.append(f"<common-actions>{''.join(map(action, shared))}</common-actions>")
    parts.append("<steps>")
    for status, name in statuses:
        metas = {"jira.status.id": status} | (properties or {}).get(status, {})
        inside = "".join(
            f"<meta name={quoteattr(key)}>{escape(value)}</meta>" for key, value in metas.items()
        )
        its = "".join(
            f'<common-action id="{move.id}"/>' for move in shared if status in move.sources
        ) + "".join(action(move) for move in moves if move.sources == (status,))
        parts.append(f'<step id="{steps[status]}" name={quoteattr(name)}>{inside}')
        parts.append(f"<actions>{its}</actions></step>" if its else "</step>")
    parts.append("</steps></workflow>")
    return "\n".join(parts)


def _element(name: str, row: dict[str, Any]) -> str:
    """A row as the entity engine writes it: a value with line breaks is an element."""
    attributes, inside = [], []
    for key, value in row.items():
        if value is None:
            continue
        value = str(value)
        if "\n" in value:
            body = value.replace("]]>", "]]]]><![CDATA[>")
            inside.append(f"    <{key}><![CDATA[{body}]]></{key}>\n")
        else:
            attributes.append(f" {key}={quoteattr(value)}")
    start = f"  <{name}{''.join(attributes)}"
    return f"{start}>\n{''.join(inside)}  </{name}>\n" if inside else f"{start}/>\n"


def _cell(value: Any) -> str:
    if value is None:
        return '<string xsi:nil="true"/>'
    if isinstance(value, bool):
        return f"<boolean>{str(value).lower()}</boolean>"
    kind = "integer" if isinstance(value, int) else "string"
    return f"<{kind}>{escape(str(value))}</{kind}>"


def _millis(at: datetime | None) -> int | None:
    return round(at.timestamp() * 1000) if at else None


class Jira:
    """A Jira, empty but for what every Jira has: statuses, priorities, types, one directory."""

    def __init__(
        self,
        *,
        zone: str = "Europe/Rome",
        base_url: str = "https://jira.example.com",
        version: str = "9.12.5",
    ) -> None:
        self.zone = ZoneInfo(zone)
        # Rows by name of the entity, and of the tables of the plugins. Tests may add their own.
        self.rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
        self.tables: dict[str, list[dict[str, Any]]] = defaultdict(list)
        # What people attached, by its path in ``data/attachments``.
        self.files: dict[str, bytes] = {}
        self._ids = itertools.count(20000)
        self._numbers: dict[str, itertools.count] = {}
        # The projects whose counter was given, and stays as it is.
        self._counted: set[str] = set()
        self._projects: dict[str, dict[str, Any]] = {}
        self._issues: dict[str, dict[str, Any]] = {}
        self._users: dict[str, str] = {}
        self._schemes: dict[tuple[str, str], str] = {}
        self._link_types: dict[str, str] = {}
        self._field_types: dict[str, str] = {}
        self.directory(1, "Jira Internal Directory")
        self.setting("jira.baseurl", base_url)
        self.setting("jira.version", version)
        for status, name, category in (
            (OPEN, "Open", 2),
            (IN_PROGRESS, "In Progress", 4),
            (REOPENED, "Reopened", 2),
            (RESOLVED, "Resolved", 3),
            (CLOSED, "Closed", 3),
            (TO_DO, "To Do", 2),
            (REVIEW, "In Review", 4),
            (DONE, "Done", 3),
        ):
            self.status(name, category, id=status)
        priorities = ((HIGH, "High", "#ff0000"), (MEDIUM, "Medium", "#ffaa00"), (LOW, "Low", None))
        for number, (key, name, color) in enumerate(priorities, 1):
            self.add("Priority", id=key, sequence=number, name=name, statusColor=color)
        for number, (key, name) in enumerate(((FIXED, "Fixed"), (WONT_DO, "Won't do")), 1):
            self.add("Resolution", id=key, sequence=number, name=name)
        for key, name, style in (
            (TASK, "Task", None),
            (BUG, "Bug", None),
            (SUBTASK, "Sub-task", "jira_subtask"),
            (EPIC, "Epic", None),
        ):
            self.add("IssueType", id=key, name=name, style=style)
        # The scheme every project follows that has none of its own.
        self._type_scheme(None, [TASK, BUG, SUBTASK, EPIC])

    # --- Rows ---

    def add(self, entity: str, **row: Any) -> str:
        """A row as it is, with an id when it has none."""
        if "id" not in row and entity not in ("NodeAssociation", "UserAssociation"):
            row = {"id": str(next(self._ids))} | row
        self.rows[entity].append(row)
        return str(row.get("id", ""))

    def table(self, name: str, **row: Any) -> str:
        """A row of the table of a plugin (``activeobjects.xml``)."""
        row = {"ID": next(self._ids)} | row
        self.tables[name].append(row)
        return str(row["ID"])

    def wall(self, at: datetime | None) -> str | None:
        """A moment as the server writes it: on its own clock, and without saying whose."""
        if at is None:
            return None
        local = at.astimezone(self.zone).replace(tzinfo=None)
        return f"{local:%Y-%m-%d %H:%M:%S}.{local.microsecond // 1000}"

    def setting(
        self, key: str, value: str, *, entity: str = "jira.properties", of: str = "1"
    ) -> None:
        """A property of the site, or of another entity."""
        entry = self.add(
            "OSPropertyEntry", entityName=entity, entityId=of, propertyKey=key, type="5"
        )
        self.add(
            "OSPropertyText" if len(value) > 250 else "OSPropertyString", id=entry, value=value
        )

    # --- People ---

    def directory(
        self,
        id: int,
        name: str,
        *,
        position: int | None = None,
        active: bool = True,
        nested: bool | None = None,
        type: str = "INTERNAL",
    ) -> int:
        """Jira asks them by ``position``: after the others, if not given. ``nested``: whether
        its groups may be in each other; None leaves it unsaid."""
        if position is None:
            position = len(self.rows["Directory"])
        self.add(
            "Directory",
            id=str(id),
            directoryName=name,
            type=type,
            position=position,
            active=int(active),
        )
        if nested is not None:
            self.rows["DirectoryAttribute"].append(
                {"directoryId": id, "name": "useNestedGroups", "value": str(nested).lower()}
            )
        return id

    def user(
        self,
        username: str,
        name: str | None = None,
        email: str | None = None,
        *,
        key: str | None = None,
        active: bool = True,
        directory: int | None = 1,
    ) -> str:
        """The key of a person: JIRAUSER10000 as since Jira 8.4, unless ``key`` says another.
        ``directory`` None: somebody who was removed, and wrote things before. Called again with
        another directory, the same person is there too."""
        key = key or self._users.get(username) or f"JIRAUSER{next(self._ids)}"
        if username not in self._users:
            self.add("ApplicationUser", userKey=key, lowerUserName=username.lower())
        self._users[username] = key
        if directory is not None:
            self.add(
                "User",
                directoryId=directory,
                userName=username,
                lowerUserName=username.lower(),
                active=int(active),
                displayName=name or username,
                emailAddress=email or f"{username}@example.com",
                credential="{PKCS5S2}invented",
            )
        return key

    def group(
        self,
        name: str,
        members: list[str] | tuple[str, ...] = (),
        *,
        groups: list[str] | tuple[str, ...] = (),
        directory: int = 1,
    ) -> str:
        """A group with people, given by key, and with other groups in it."""
        described = {(row["groupName"], row["directoryId"]) for row in self.rows["Group"]}
        if (name, directory) not in described:
            self.add(
                "Group",
                groupName=name,
                lowerGroupName=name.lower(),
                active=1,
                type="GROUP",
                directoryId=directory,
            )
        usernames = {key: username for username, key in self._users.items()}
        people = [usernames[key] for key in members]
        for kind, children in (("GROUP_USER", people), ("GROUP_GROUP", groups)):
            for child in children:
                self.add(
                    "Membership",
                    membershipType=kind,
                    parentName=name,
                    lowerParentName=name.lower(),
                    childName=child,
                    lowerChildName=child.lower(),
                    directoryId=directory,
                )
        return name

    def application(self, name: str, *groups: str) -> str:
        """Who has access to an application of Jira ("jira-software")."""
        for group in groups:
            self.add("LicenseRoleGroup", licenseRoleName=name, groupId=group, primaryGroup="Y")
        return name

    # --- Projects and schemes ---

    def project(
        self,
        key: str,
        name: str | None = None,
        *,
        lead: str | None = None,
        description: str | None = None,
        original_key: str | None = None,
        archived: bool = False,
        types: list[str] | None = None,
        counter: int | None = None,
    ) -> str:
        """A project; ``original_key`` when it had another before. ``counter``: the last number
        it gave, when it is not that of its issues here: some were deleted, or moved away."""
        project = self.add(
            "Project",
            name=name or key,
            key=key,
            lead=lead,
            description=description,
            originalkey=original_key or key,
            projecttype="software",
            counter=counter or 0,
        )
        if counter is not None:
            self._counted.add(project)
        self._projects[project] = self.rows["Project"][-1]
        self._numbers[project] = itertools.count(1)
        for its in dict.fromkeys((original_key or key, key)):
            self.add("ProjectKey", projectId=project, projectKey=its)
        if archived:
            self.setting("jira.archiving.projects", "archived", entity="Project", of=project)
        if types is not None:
            self._type_scheme(project, types)
        return project

    def _type_scheme(self, project: str | None, types: list[str]) -> None:
        scheme = self.add("FieldConfigScheme", name="Types", fieldid="issuetype")
        config = self.add("FieldConfiguration", name="Types", fieldid="issuetype")
        self.add("FieldConfigSchemeIssueType", fieldconfigscheme=scheme, fieldconfiguration=config)
        self.add("ConfigurationContext", key="issuetype", project=project, fieldconfigscheme=scheme)
        for number, kind in enumerate(types):
            self.add(
                "OptionConfiguration",
                fieldid="issuetype",
                optionid=kind,
                fieldconfig=config,
                sequence=number,
            )

    def scheme(self, project: str, kind: str, *, shared: str | None = None) -> str:
        """The scheme of a kind of a project ("PermissionScheme", "IssueSecurityScheme",
        "WorkflowScheme", "FieldLayoutScheme"), made the first time. ``shared``: that of
        another project."""
        if (project, kind) not in self._schemes:
            if shared:
                scheme = self.scheme(shared, kind)
            else:
                scheme = self.add(kind, name=f"{kind} of {project}")
            self._schemes[project, kind] = scheme
            self.add(
                "NodeAssociation",
                sourceNodeId=project,
                sourceNodeEntity="Project",
                sinkNodeId=scheme,
                sinkNodeEntity=kind,
                associationType="ProjectScheme",
            )
        return self._schemes[project, kind]

    def permit(
        self, project: str, permission: str, type: str, parameter: str | None = None
    ) -> None:
        """``type`` as Jira writes it: "group" (without a parameter: anyone), "user",
        "projectrole", "applicationRole" (without: who is logged in), "reporter", "assignee",
        "lead", "userCF", "groupCF"."""
        self.add(
            "SchemePermissions",
            scheme=self.scheme(project, "PermissionScheme"),
            permission=10 if permission == "BROWSE_PROJECTS" else None,
            permissionKey=permission,
            type=type,
            parameter=parameter,
        )

    def level(self, project: str, name: str, *holders: tuple[str, str | None]) -> str:
        """A security level of the scheme of a project, for these (type, parameter)."""
        scheme = self.scheme(project, "IssueSecurityScheme")
        level = self.add("SchemeIssueSecurityLevels", name=name, scheme=scheme)
        for type, parameter in holders:
            self.add(
                "SchemeIssueSecurities",
                scheme=scheme,
                security=level,
                type=type,
                parameter=parameter,
            )
        return level

    def role(self, name: str) -> str:
        return self.add("ProjectRole", name=name)

    def actor(
        self, project: str | None, role: str, *, user: str | None = None, group: str | None = None
    ) -> None:
        """Puts a person or a group in a role of a project. Without a project: of the new ones."""
        self.add(
            "ProjectRoleActor",
            pid=project,
            projectroleid=role,
            roletype="atlassian-user-role-actor" if user else "atlassian-group-role-actor",
            roletypeparameter=user or group,
        )

    def component(self, project: str, name: str, *, lead: str | None = None) -> str:
        return self.add(
            "Component", project=project, name=name, lead=lead, assigneetype=0, archived="N"
        )

    def version(
        self, project: str, name: str, *, released: bool = False, release: str | None = None
    ) -> str:
        """``release``: a day, "2026-03-01"."""
        return self.add(
            "Version",
            project=project,
            name=name,
            sequence=len(self.rows["Version"]) + 1,
            released="true" if released else None,
            releasedate=f"{release} 00:00:00.0" if release else None,
        )

    # --- Workflows ---

    def status(self, name: str, category: int = 2, *, id: str | None = None) -> str:
        """``category``: 1 none, 2 to do, 3 done, 4 in progress."""
        return self.add(
            "Status",
            id=id or str(next(self._ids)),
            sequence=len(self.rows["Status"]) + 1,
            name=name,
            statuscategory=category,
        )

    def workflow(
        self,
        name: str,
        statuses: list[str],
        moves: list[Move],
        *,
        projects: list[str] | tuple[str, ...] = (),
        types: list[str] | None = None,
        properties: dict[str, dict[str, str]] | None = None,
        xml: str | None = None,
    ) -> str:
        """A workflow, for all the issues of these projects or for some types of them. ``xml``:
        a descriptor written by hand."""
        names = {row["id"]: row["name"] for row in self.rows["Status"]}
        pairs = [(status, names[status]) for status in statuses]
        xml = xml or descriptor(pairs, moves, properties=properties)
        self.add("Workflow", name=name, descriptor=xml)
        for project in projects:
            for kind in types or ["0"]:
                self.add(
                    "WorkflowSchemeEntity",
                    scheme=self.scheme(project, "WorkflowScheme"),
                    workflow=name,
                    issuetype=kind,
                )
        return name

    # --- Fields ---

    def custom_field(
        self,
        name: str,
        type: str,
        options: list[str] | dict[str, list[str]] | None = None,
        *,
        description: str | None = None,
        projects: list[str] | None = None,
    ) -> str:
        """``type``: "select", "float"... or a whole key. ``options``: names, or for two levels
        names with those below. Gives ``customfield_20001``; :meth:`option` gives the options.
        ``projects``: those that have the field, when it is not all; :meth:`context` gives
        others options of their own."""
        kind = type if ":" in type else f"{TYPES}{type}"
        number = self.add(
            "CustomField", name=name, customfieldtypekey=kind, description=description
        )
        self._field_types[number] = kind
        self.context(f"customfield_{number}", options, projects=projects)
        return f"customfield_{number}"

    def context(
        self,
        field: str,
        options: list[str] | dict[str, list[str]] | None = None,
        *,
        projects: list[str] | None = None,
    ) -> str:
        """Options of a field for these projects, or for all that have none of their own. Gives
        the id the options have as ``context``."""
        number = field.removeprefix("customfield_")
        config = self.add("FieldConfiguration", name="Context", fieldid=field)
        # With ids that follow from it: the others stay what they are without these rows.
        self.add("FieldConfigScheme", id=config, name="Context", fieldid=field)
        self.add(
            "FieldConfigSchemeIssueType",
            id=f"9{config}",
            fieldconfigscheme=config,
            fieldconfiguration=config,
        )
        for place, project in enumerate([None] if projects is None else projects):
            self.add(
                "ConfigurationContext",
                id=f"9{config}{place:03}",
                key=field,
                project=project,
                fieldconfigscheme=config,
            )
        for place, option in enumerate(options or ()):
            top = self._option(number, config, option, place)
            for below, child in enumerate(options[option] if isinstance(options, dict) else ()):
                self._option(number, config, child, below, parent=top)
        return config

    def _option(
        self, field: str, config: str, name: str, place: int, *, parent: str | None = None
    ) -> str:
        return self.add(
            "CustomFieldOption",
            customfield=field,
            customfieldconfig=config,
            parentoptionid=parent,
            sequence=place,
            value=name,
            disabled="N",
        )

    def option(self, field: str, name: str) -> str:
        number = field.removeprefix("customfield_")
        return next(
            row["id"]
            for row in self.rows["CustomFieldOption"]
            if row["customfield"] == number and row["value"] == name
        )

    def set_value(self, issue: str, field: str, value: Any, *, at: datetime | None = None) -> None:
        """The value of a field, as the model gives it back: a list is several rows, the two
        choices of a cascading select come as [first, second]."""
        number = field.removeprefix("customfield_")
        kind = self._field_types.get(number, "")
        values = value if isinstance(value, list) else [value]
        if kind == f"{TYPES}labels":
            for label in values:
                self.add("Label", fieldid=number, issue=issue, label=label)
            return
        updated = _millis(at or self._issues[issue]["at"])
        for place, one in enumerate(values):
            row: dict[str, Any] = {}
            if kind == f"{TYPES}cascadingselect" and place:
                row["parentkey"] = values[0]
            if isinstance(one, datetime):
                row["datevalue"] = self.wall(one)
            elif kind == f"{TYPES}datepicker":
                row["datevalue"] = f"{one} 00:00:00.0"
            elif isinstance(one, int | float) or kind.endswith(("version", ":project")):
                row["numbervalue"] = float(one)
            elif kind == f"{TYPES}textarea":
                row["textvalue"] = one
            else:
                row["stringvalue"] = one
            self.add("CustomFieldValue", issue=issue, customfield=number, updated=updated, **row)

    # --- Issues ---

    def issue(
        self,
        project: str,
        summary: str,
        *,
        by: str | None = None,
        type: str = TASK,
        status: str = TO_DO,
        at: datetime | None = None,
        changed_at: datetime | None = None,
        description: str | None = None,
        environment: str | None = None,
        assignee: str | None = None,
        reporter: str | None = None,
        priority: str | None = MEDIUM,
        resolution: str | None = None,
        resolved_at: datetime | None = None,
        due: str | None = None,
        level: str | None = None,
        archived: bool = False,
        parent: str | None = None,
        epic: str | None = None,
        labels: list[str] | tuple[str, ...] = (),
        components: list[str] | tuple[str, ...] = (),
        fix_versions: list[str] | tuple[str, ...] = (),
        affects_versions: list[str] | tuple[str, ...] = (),
        watchers: list[str] | tuple[str, ...] = (),
        voters: list[str] | tuple[str, ...] = (),
        estimate: int | None = None,
        remaining: int | None = None,
        spent: int | None = None,
        fields: dict[str, Any] | None = None,
        former_keys: list[str] | tuple[str, ...] = (),
        workflow: str | None = None,
        number: int | None = None,
    ) -> str:
        """An issue, with the next number of its project. ``by`` creates and reports it.
        ``workflow``: the one it follows, when it is not to be told from its project."""
        at = at or T0
        number = number or next(self._numbers[project])
        if project not in self._counted:
            row = self._projects[project]
            row["counter"] = max(row["counter"], number)
        entry = self.add("OSWorkflowEntry", name=workflow, state=1) if workflow else None
        issue = self.add(
            "Issue",
            key=f"{self._projects[project]['key']}-{number}",
            number=number,
            project=project,
            reporter=reporter or by,
            assignee=assignee,
            creator=by,
            type=type,
            summary=summary,
            description=description,
            environment=environment,
            priority=priority,
            resolution=resolution,
            status=status,
            created=self.wall(at),
            updated=self.wall(changed_at or at),
            resolutiondate=self.wall(resolved_at),
            duedate=f"{due} 00:00:00.0" if due else None,
            votes=len(voters),
            watches=len(watchers),
            timeoriginalestimate=estimate,
            timeestimate=remaining,
            timespent=spent,
            workflowId=entry,
            security=level,
            archived="Y" if archived else "N",
        )
        self._issues[issue] = {"at": at, "project": project, "number": number}
        for label in labels:
            self.add("Label", issue=issue, label=label)
        for kind, entity, targets in (
            ("IssueComponent", "Component", components),
            ("IssueFixVersion", "Version", fix_versions),
            ("IssueVersion", "Version", affects_versions),
        ):
            for target in targets:
                self.add(
                    "NodeAssociation",
                    sourceNodeId=issue,
                    sourceNodeEntity="Issue",
                    sinkNodeId=target,
                    sinkNodeEntity=entity,
                    associationType=kind,
                )
        for kind, people in (("WatchIssue", watchers), ("VoteIssue", voters)):
            for person in people:
                self.add(
                    "UserAssociation",
                    sourceName=person,
                    sinkNodeId=issue,
                    sinkNodeEntity="Issue",
                    associationType=kind,
                )
        for name, value in (fields or {}).items():
            self.set_value(issue, name, value)
        for key in former_keys:
            self.add("MovedIssueKey", oldIssueKey=key, issueId=issue)
        if parent:
            self.link(parent, issue, "jira_subtask_link", style="jira_subtask")
        if epic:
            self.link(epic, issue, "Epic-Story Link", style="jira_gh_epic_story")
        return issue

    def key(self, issue: str) -> str:
        found = self._issues[issue]
        return f"{self._projects[found['project']]['key']}-{found['number']}"

    def link(
        self,
        source: str,
        target: str,
        name: str = "Blocks",
        *,
        outward: str = "blocks",
        inward: str = "is blocked by",
        style: str | None = None,
    ) -> str:
        if name not in self._link_types:
            self._link_types[name] = self.add(
                "IssueLinkType", linkname=name, outward=outward, inward=inward, style=style
            )
        return self.add(
            "IssueLink", linktype=self._link_types[name], source=source, destination=target
        )

    def remote_link(self, issue: str, url: str, title: str, **row: Any) -> str:
        return self.add("RemoteIssueLink", issueid=issue, url=url, title=title, **row)

    def comment(
        self,
        issue: str,
        body: str,
        *,
        by: str | None = None,
        at: datetime | None = None,
        changed_at: datetime | None = None,
        group: str | None = None,
        role: str | None = None,
        internal: bool | None = None,
    ) -> str:
        """``group`` or ``role``: only they read it. ``internal``: of a service project."""
        at = at or T0
        comment = self.add(
            "Action",
            issue=issue,
            author=by,
            type="comment",
            level=group,
            rolelevel=role,
            body=body,
            created=self.wall(at),
            updateauthor=by,
            updated=self.wall(changed_at or at),
        )
        if internal is not None:
            self.add(
                "EntityProperty",
                entityName="sd.comment.property",
                entityId=comment,
                propertyKey="sd.public.comment",
                value=json.dumps({"internal": internal}),
            )
        return comment

    def worklog(
        self,
        issue: str,
        seconds: int,
        *,
        by: str | None = None,
        at: datetime | None = None,
        note: str | None = None,
        group: str | None = None,
        role: str | None = None,
    ) -> str:
        return self.add(
            "Worklog",
            issue=issue,
            author=by,
            grouplevel=group,
            rolelevel=role,
            body=note,
            created=self.wall(at or T0),
            startdate=self.wall(at or T0),
            timeworked=seconds,
        )

    def change(
        self,
        issue: str,
        *items: tuple[str | None, ...],
        by: str | None = None,
        at: datetime | None = None,
    ) -> str:
        """One edit, of one or more fields: (field, old, new) or (field, old, new, their ids)."""
        group = self.add("ChangeGroup", issue=issue, author=by, created=self.wall(at or T0))
        for name, old, new, *ids in items:
            self.add(
                "ChangeItem",
                group=group,
                fieldtype="jira",
                field=name,
                oldstring=old,
                newstring=new,
                oldvalue=ids[0] if ids else None,
                newvalue=ids[1] if ids else None,
            )
        return group

    def attach(
        self,
        issue: str,
        name: str,
        content: bytes,
        *,
        by: str | None = None,
        at: datetime | None = None,
        media_type: str = "application/octet-stream",
        present: bool = True,
    ) -> str:
        """A file, which goes with those of :meth:`attachments_zip`."""
        attachment = self.add(
            "FileAttachment",
            issue=issue,
            mimetype=media_type,
            filename=name,
            created=self.wall(at or T0),
            filesize=len(content),
            author=by,
        )
        if present:
            found = self._issues[issue]
            # Under the key the project had at first, also when it has another now.
            first = self._projects[found["project"]]["originalkey"]
            bucket = ((found["number"] - 1) // 10000 + 1) * 10000
            self.files[f"{first}/{bucket}/{first}-{found['number']}/{attachment}"] = content
        return attachment

    # --- Boards ---

    def filter(self, name: str, query: str, *, owner: str, shares: list[dict] | None = None) -> str:
        """``shares``: {"type": "group", "param1": "developers"}, {"type": "global"}..."""
        found = self.add("SearchRequest", name=name, author=owner, user=owner, request=query)
        for share in shares or ():
            self.add("SharePermissions", entityId=found, entityType="SearchRequest", **share)
        return found

    def board(
        self, name: str, columns: dict[str, list[str]], *, filter: str, scrum: bool = True
    ) -> str:
        board = self.table(
            "AO_60DB71_RAPIDVIEW", NAME=name, SAVED_FILTER_ID=int(filter), SPRINTS_ENABLED=scrum
        )
        for place, (column, statuses) in enumerate(columns.items()):
            its = self.table(
                "AO_60DB71_COLUMN", NAME=column, POS=place, RAPID_VIEW_ID=int(board), MAXIM=None
            )
            for number, status in enumerate(statuses):
                self.table(
                    "AO_60DB71_COLUMNSTATUS", COLUMN_ID=int(its), POS=number, STATUS_ID=status
                )
        return board

    def sprint(
        self,
        name: str,
        *,
        board: str | None = None,
        state: str = "active",
        start: datetime | None = None,
        end: datetime | None = None,
        goal: str | None = None,
    ) -> str:
        """An issue is in a sprint by the value of a field of type ``AGILE + "gh-sprint"``."""
        return self.table(
            "AO_60DB71_SPRINT",
            NAME=name,
            RAPID_VIEW_ID=int(board) if board else None,
            STARTED=state != "future",
            CLOSED=state == "closed",
            START_DATE=_millis(start),
            END_DATE=_millis(end),
            COMPLETE_DATE=_millis(end) if state == "closed" else None,
            GOAL=goal,
        )

    # --- The backup ---

    def entities_xml(self) -> str:
        parts = ['<?xml version="1.0" encoding="UTF-8"?>\n<entity-engine-xml>\n']
        for name in sorted(self.rows):
            parts.extend(_element(name, row) for row in self.rows[name])
        parts.append("</entity-engine-xml>\n")
        return "".join(parts)

    def active_objects_xml(self) -> str:
        parts = [
            "<?xml version='1.0' encoding='UTF-8'?>\n"
            '<backup xmlns="http://www.atlassian.com/ao" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">\n'
            '<database><meta key="database.name" value="PostgreSQL"/></database>\n'
        ]
        tables = {
            name: list(dict.fromkeys(key for row in rows for key in row))
            for name, rows in sorted(self.tables.items())
        }
        for name, columns in tables.items():
            described = "".join(
                f'<column name="{key}" primaryKey="false" sqlType="12"/>' for key in columns
            )
            parts.append(f'<table name="{name}">{described}</table>\n')
        for name, columns in tables.items():
            parts.append(f'<data tableName="{name}">\n')
            parts.extend(f'<column name="{key}"/>' for key in columns)
            for row in self.tables[name]:
                parts.append(f"<row>{''.join(_cell(row.get(key)) for key in columns)}</row>\n")
            parts.append("</data>\n")
        parts.append("</backup>\n")
        return "".join(parts)

    def zip(self, *, with_attachments: bool = False) -> bytes:
        """What "Backup system" makes. Jira leaves the attachments out; somebody may add them."""
        files: dict[str, bytes | str] = {
            "entities.xml": self.entities_xml(),
            "activeobjects.xml": self.active_objects_xml(),
        }
        if with_attachments:
            files |= {f"data/attachments/{path}": data for path, data in self.files.items()}
        return make_zip(files)

    def attachments_zip(self) -> bytes:
        return make_zip(dict(self.files))

    def write(self, folder: Path) -> tuple[Path, Path]:
        """The backup and the folder of the attachments, on disk: what an operator has."""
        backup, attachments = folder / "backup.zip", folder / "attachments"
        attachments.mkdir(parents=True, exist_ok=True)
        backup.write_bytes(self.zip())
        for path, data in self.files.items():
            target = attachments / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        return backup, attachments


# --- A small Jira with a bit of everything -----------------------------------


@dataclass
class Site:
    """The ids of what is in :func:`site`, by a name a test can read."""

    jira: Jira
    people: dict[str, str]
    projects: dict[str, str]
    issues: dict[str, str]
    fields: dict[str, str]
    roles: dict[str, str]
    levels: dict[str, str]
    ids: dict[str, str]


def _app_moves(reviewers: str) -> list[Move]:
    either = Rule(
        match="OR",
        children=(
            Rule(f"{CONDITION}InProjectRoleCondition", {"jira.projectrole.id": reviewers}),
            Rule(f"{CONDITION}UserInGroupCondition", {"group": "developers"}),
        ),
    )
    assignee = Rule(
        "com.googlecode.jsu.workflow.validator.FieldsRequiredValidator",
        {"hidFieldsList": "assignee@@"},
    )
    resolve = Rule(
        f"{FUNCTION}issue.UpdateIssueFieldFunction",
        {"field.name": "resolution", "field.value": FIXED},
    )
    return [
        Move("11", "Start", (TO_DO,), IN_PROGRESS),
        Move(
            "21",
            "Ask for a review",
            (IN_PROGRESS,),
            REVIEW,
            conditions=(Rule(f"{CONDITION}AllowOnlyAssignee"),),
            validators=(assignee,),
        ),
        Move("31", "Approve", (REVIEW,), DONE, conditions=(either,), functions=(resolve,)),
        Move("41", "Back to the start", None, TO_DO),
    ]


def site() -> Site:
    """Two projects. APP is a team's, with a workflow, fields, sprints and a board; only its
    developers, the people of its role "Reviewers" and who reported an issue browse it. OPS, which
    was SYS before, is open to who has Jira Software, and follows the workflow of Jira itself.

    Anna, Bruno and Carla have the addresses of the owner, the editor and the viewer of the tests;
    Dino left; Elsa has no account in Syna. Of the issues of APP Carla reads only the bug, which
    she reported; Elsa reads all but "hidden" (Anna and Bruno) and "archived" (Anna)."""
    jira = Jira()
    anna = jira.user("anna", "Anna Rossi", "owner@example.com")
    bruno = jira.user("bruno", "Bruno Blu", "editor@example.com")
    carla = jira.user("carla", "Carla Neri", "viewer@example.com")
    dino = jira.user("dino", "Dino Away", "dino@elsewhere.example", active=False)
    elsa = jira.user("elsa", "Elsa Bianchi", "elsa@elsewhere.example", key="elsa")
    jira.group("developers", [anna, bruno, dino])
    jira.group("everyone", [anna, bruno, carla, elsa])
    jira.application("jira-software", "everyone")
    reviewers, admins = jira.role("Reviewers"), jira.role("Administrators")

    app = jira.project("APP", "The app", lead=anna, description="What we sell")
    ops = jira.project("OPS", "Operations", lead=bruno, original_key="SYS")
    jira.actor(app, reviewers, user=elsa)
    jira.actor(app, admins, user=anna)
    jira.actor(ops, admins, group="developers")
    jira.actor(None, reviewers, group="everyone")
    jira.permit(app, "BROWSE_PROJECTS", "group", "developers")
    jira.permit(app, "BROWSE_PROJECTS", "projectrole", reviewers)
    jira.permit(app, "BROWSE_PROJECTS", "reporter")
    jira.permit(app, "EDIT_ISSUES", "group", "developers")
    jira.permit(app, "BROWSE_ARCHIVE", "projectrole", admins)
    jira.permit(ops, "BROWSE_PROJECTS", "applicationRole", "jira-software")
    secret = jira.level(app, "Only the lead", ("lead", None), ("user", bruno))
    flow = jira.workflow(
        "App workflow",
        [TO_DO, IN_PROGRESS, REVIEW, DONE],
        _app_moves(reviewers),
        projects=[app],
    )

    fields = {
        "sprint": jira.custom_field("Sprint", f"{AGILE}gh-sprint"),
        "points": jira.custom_field("Story points", "float"),
        "area": jira.custom_field("Area", "select", ["Screens", "Server"]),
        "tools": jira.custom_field("Tools", "multicheckboxes", ["Editor", "Browser", "Phone"]),
        "place": jira.custom_field(
            "Place", "cascadingselect", {"Italy": ["Rome", "Milan"], "France": ["Paris"]}
        ),
        "tester": jira.custom_field("Tester", "userpicker"),
        "team": jira.custom_field("Team", "multiuserpicker"),
        "started": jira.custom_field("Started", "datetime"),
        "deadline": jira.custom_field("Deadline", "datepicker"),
        "notes": jira.custom_field("Notes", "textarea"),
        "link": jira.custom_field("Link", "url"),
        "epic": jira.custom_field("Epic link", f"{AGILE}gh-epic-link"),
    }
    query = jira.filter(
        "App board",
        "project = APP ORDER BY Rank",
        owner=anna,
        shares=[{"type": "group", "param1": "developers"}],
    )
    columns = {
        "gh.workflow.preset.todo": [TO_DO],
        "In the works": [IN_PROGRESS, REVIEW],
        "gh.workflow.preset.done": [DONE],
    }
    board = jira.board("App board", columns, filter=query)
    first = jira.sprint(
        "Sprint 1", board=board, state="closed", start=after(days=-14), end=after(days=-1)
    )
    second = jira.sprint("Sprint 2", board=board, start=T0, end=after(days=14), goal="Ship it")
    server, screens = jira.component(app, "Server"), jira.component(app, "Screens", lead=bruno)
    version = jira.version(app, "1.0", released=True, release="2026-01-10")
    following = jira.version(app, "1.1", release="2026-02-10")

    epic = jira.issue(app, "The new editor", by=anna, type=EPIC, workflow=flow)
    bug = jira.issue(
        app,
        "It does not start",
        by=carla,
        type=BUG,
        status=REVIEW,
        at=after(hours=1),
        changed_at=after(hours=5),
        description=(
            "h2. Steps\n* open it\n* *wait*\n\nSee [~bruno] and [the page|https://example.com]."
        ),
        environment="Linux",
        assignee=bruno,
        priority=HIGH,
        due="2026-02-01",
        labels=["urgent", "startup"],
        components=[server, screens],
        affects_versions=[version],
        fix_versions=[following],
        watchers=[anna, carla],
        voters=[anna, elsa],
        estimate=7200,
        remaining=3600,
        spent=3600,
        epic=epic,
        fields={
            fields["sprint"]: [first, second],
            fields["points"]: 5.0,
            fields["area"]: jira.option(fields["area"], "Server"),
            fields["tools"]: [jira.option(fields["tools"], name) for name in ("Editor", "Phone")],
            fields["place"]: [jira.option(fields["place"], name) for name in ("Italy", "Rome")],
            fields["tester"]: elsa,
            fields["team"]: [anna, bruno],
            fields["started"]: after(hours=2),
            fields["deadline"]: "2026-01-31",
            fields["notes"]: "First line\nand *second*",
            fields["link"]: "https://example.com/bug",
        },
        workflow=flow,
    )
    subtask = jira.issue(
        app,
        "Write the test",
        by=bruno,
        type=SUBTASK,
        parent=bug,
        at=after(hours=2),
        workflow=flow,
    )
    hidden = jira.issue(
        app, "What the customer said", by=anna, level=secret, at=after(hours=3), workflow=flow
    )
    old = jira.issue(
        app,
        "Put away",
        by=anna,
        status=DONE,
        archived=True,
        resolution=FIXED,
        at=after(days=-30),
        resolved_at=after(days=-20),
        workflow=flow,
    )
    server_down = jira.issue(
        ops,
        "The server is down",
        by=bruno,
        status=RESOLVED,
        type=BUG,
        resolution=FIXED,
        resolved_at=after(days=1),
        former_keys=["APP-99"],
        number=12,
    )
    # Other issues with a value each: enough for the reader to tell the zone of the server.
    fine = [
        jira.issue(
            ops,
            f"Check {number}",
            by=bruno,
            status=OPEN,
            at=after(days=-200 + number * 60),
            fields={fields["points"]: float(number)},
        )
        for number in range(3)
    ]

    said = jira.comment(bug, "I see it too", by=bruno, at=after(hours=2))
    for_developers = jira.comment(
        bug, "The key is in the *vault*", by=bruno, at=after(hours=3), group="developers"
    )
    for_reviewers = jira.comment(bug, "Please look", by=anna, at=after(hours=4), role=reviewers)
    worked = jira.worklog(bug, 3600, by=bruno, at=after(hours=2), note="Looked for it")
    jira.change(
        bug,
        ("status", "To Do", "In Progress", TO_DO, IN_PROGRESS),
        ("assignee", None, "Bruno Blu", None, bruno),
        by=bruno,
        at=after(hours=2),
    )
    jira.change(
        bug,
        ("status", "In Progress", "In Review", IN_PROGRESS, REVIEW),
        by=bruno,
        at=after(hours=5),
    )
    blocks = jira.link(hidden, bug)
    jira.remote_link(
        bug,
        "https://wiki.example.com/pages/viewpage.action?pageId=42",
        "How it starts",
        relationship="mentioned in",
        applicationtype="com.atlassian.confluence",
    )
    shot = jira.attach(
        bug, "screen shot.png", b"\x89PNG invented", by=carla, media_type="image/png"
    )
    gone = jira.attach(bug, "gone.log", b"nobody has it", by=carla, present=False)
    log = jira.attach(
        server_down, "server.log", b"it was the disk", by=bruno, media_type="text/plain"
    )
    return Site(
        jira=jira,
        people={"anna": anna, "bruno": bruno, "carla": carla, "dino": dino, "elsa": elsa},
        projects={"APP": app, "OPS": ops},
        issues={
            "epic": epic,
            "bug": bug,
            "subtask": subtask,
            "hidden": hidden,
            "archived": old,
            "server_down": server_down,
            **{f"check_{number}": issue for number, issue in enumerate(fine)},
        },
        fields=fields,
        roles={"reviewers": reviewers, "administrators": admins},
        levels={"secret": secret},
        ids={
            "filter": query,
            "board": board,
            "sprint_1": first,
            "sprint_2": second,
            "server": server,
            "screens": screens,
            "version": version,
            "next_version": following,
            "comment": said,
            "comment_for_developers": for_developers,
            "comment_for_reviewers": for_reviewers,
            "worklog": worked,
            "link": blocks,
            "attachment": shot,
            "attachment_gone": gone,
            "attachment_ops": log,
        },
    )
