"""Reading an XML backup of Jira Server or Data Center, version 8 to 11.

"Backup system" of Jira writes a ZIP with ``entities.xml``, one element for each row of its
database (``<Issue id="10010" project="10000" ...>``, a value with line breaks as a child element),
and ``activeobjects.xml``, the tables of the plugins: sprints and boards are there. The files
people attached are not in it: they are copied apart, from ``data/attachments``, as
``PROJ/10000/PROJ-1/10010``.

:func:`open_backup` reads both files once, in one pass each and in any order of the rows, into an
index on disk; :class:`JiraReader` answers from it. Millions of issues take the memory of a few.

Who may read is what this module is most careful with. A holder it does not understand, a group
nobody describes, a level that does not exist grant nobody anything, and what the backup leaves
unsaid is read in the narrow way: an account, a group or a directory is in use only when it says
so, groups are in groups only where that is written. Each such reading is in ``lost``. Some
things Jira does and the model has no word for become a security level made here, narrower and
never wider: an archived issue, which only who may browse the archive reads; a level that is
gone; a status whose workflow says who browses; a workflow that cannot be read, which might.

Dates in ``entities.xml`` have no zone: they are in that of the server, which is found from the
values of custom fields, whose time is written both ways (:func:`_zone`).
"""

import functools
import json
import math
import os
import re
import zlib
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, tzinfo
from functools import cached_property
from typing import IO, Any
from zoneinfo import ZoneInfo, available_timezones

from syna.atlassian_import.archive import (
    LIMITS,
    Archive,
    ArchiveRejected,
    Damaged,
    Element,
    Index,
    Limits,
    Progress,
    Source,
    elements,
    fingerprint,
    open_archive,
)
from syna.atlassian_import.jira.workflow_xml import (
    BUILT_IN,
    Descriptor,
    Named,
    built_in,
    read_descriptor,
)
from syna.atlassian_import.model import (
    Attachment,
    Board,
    Change,
    Field,
    Grant,
    Group,
    Holder,
    HolderKind,
    Issue,
    IssueComment,
    IssueLink,
    Lost,
    NamedItem,
    Person,
    Project,
    RemoteLink,
    RoleActor,
    SavedFilter,
    SecurityLevel,
    Status,
    Text,
    Workflow,
    Worklog,
)

# Ids and keys are text in the model and mostly numbers in the file; numbers are kept as such.
_SCHEMA = """
-- version 4
CREATE TABLE item (kind TEXT, id TEXT, data TEXT, PRIMARY KEY (kind, id)) WITHOUT ROWID;
CREATE TABLE issue (
    id INTEGER PRIMARY KEY, project INTEGER, number INTEGER, type TEXT, status TEXT,
    level TEXT, archived INTEGER, entry INTEGER, created TEXT, updated TEXT, data BLOB
);
CREATE TABLE value (
    issue INTEGER, id INTEGER, field INTEGER, parent TEXT, text BLOB, number REAL, date TEXT,
    updated INTEGER
);
CREATE TABLE comment (
    id INTEGER PRIMARY KEY, issue INTEGER, author TEXT, created TEXT, updated TEXT,
    grp TEXT, role TEXT, body BLOB
);
CREATE TABLE internal (comment INTEGER PRIMARY KEY);
CREATE TABLE worklog (
    id INTEGER PRIMARY KEY, issue INTEGER, author TEXT, started TEXT, seconds INTEGER,
    grp TEXT, role TEXT, body BLOB
);
CREATE TABLE edit (id INTEGER PRIMARY KEY, issue INTEGER, author TEXT, created TEXT);
CREATE TABLE change (
    edit INTEGER, id INTEGER, field TEXT, old BLOB, new BLOB, old_id BLOB, new_id BLOB
);
CREATE TABLE label (issue INTEGER, id INTEGER, field INTEGER, label TEXT);
CREATE TABLE node (issue INTEGER, kind TEXT, target TEXT);
CREATE TABLE follower (issue INTEGER, kind TEXT, person TEXT);
CREATE TABLE link (
    id INTEGER PRIMARY KEY, type TEXT, source INTEGER, target INTEGER, position INTEGER
);
CREATE TABLE remote (
    id INTEGER PRIMARY KEY, issue INTEGER, url TEXT, title TEXT, relation TEXT, application TEXT
);
CREATE TABLE attachment (
    id INTEGER PRIMARY KEY, issue INTEGER, name TEXT, media TEXT, size INTEGER, created TEXT,
    author TEXT, note TEXT, apart INTEGER, path TEXT
);
CREATE TABLE stored (id INTEGER, folder TEXT, apart INTEGER, path TEXT, size INTEGER);
CREATE TABLE moved (issue INTEGER, id INTEGER, key TEXT);
CREATE TABLE ranked (issue INTEGER, field INTEGER, rank TEXT);
CREATE TABLE planned (issue INTEGER PRIMARY KEY, parent INTEGER);
CREATE TABLE entry (id INTEGER PRIMARY KEY, workflow TEXT);
CREATE TABLE account (
    directory INTEGER, name TEXT, username TEXT, shown TEXT, email TEXT, active INTEGER,
    PRIMARY KEY (directory, name)
) WITHOUT ROWID;
CREATE TABLE person (key TEXT PRIMARY KEY, name TEXT) WITHOUT ROWID;
CREATE TABLE chosen (name TEXT PRIMARY KEY, directory INTEGER, sure INTEGER) WITHOUT ROWID;
CREATE TABLE groups (
    directory INTEGER, name TEXT, shown TEXT, active INTEGER, PRIMARY KEY (directory, name)
) WITHOUT ROWID;
CREATE TABLE member (directory INTEGER, parent TEXT, child TEXT, nested INTEGER);
CREATE TABLE scheme (kind TEXT, project TEXT, target TEXT, PRIMARY KEY (kind, project, target))
    WITHOUT ROWID;
CREATE TABLE property (id INTEGER PRIMARY KEY, entity TEXT, entity_id TEXT, key TEXT);
CREATE TABLE property_value (id INTEGER PRIMARY KEY, value TEXT);
CREATE TABLE level (project INTEGER, id TEXT, name TEXT, holders TEXT, PRIMARY KEY (project, id))
    WITHOUT ROWID;
CREATE TABLE lost (code TEXT, subject TEXT, detail TEXT, severity TEXT);
"""

# Made once the rows are in, which is much faster.
_INDEXES = """
CREATE INDEX issue_number ON issue (project, number);
CREATE INDEX value_issue ON value (issue);
CREATE INDEX comment_issue ON comment (issue);
CREATE INDEX worklog_issue ON worklog (issue);
CREATE INDEX edit_issue ON edit (issue);
CREATE INDEX change_edit ON change (edit);
CREATE INDEX label_issue ON label (issue);
CREATE INDEX node_issue ON node (issue);
CREATE INDEX follower_issue ON follower (issue);
CREATE INDEX link_target ON link (target);
CREATE INDEX remote_issue ON remote (issue);
CREATE INDEX attachment_issue ON attachment (issue);
CREATE INDEX moved_issue ON moved (issue);
CREATE INDEX ranked_issue ON ranked (issue);
CREATE INDEX person_name ON person (name);
CREATE INDEX member_parent ON member (parent, directory)
"""

# Text longer than this is kept compressed: descriptions, and the changes that quote them.
_PACK = 400
# How many issues are put together at a time, and how many rows of theirs.
_ISSUES_AT_ONCE = 200
_ROWS_AT_ONCE = 100_000
_SHOWN = 50

# What no Jira comes near and a small file can declare. What is held in memory is counted, and
# so is what one row multiplies: past these the backup is refused, whole.
#
# How Jira is set up, which the reader holds: characters, and what a row takes besides them.
_MOST_SETTINGS, _SETTING_BYTES = 2**30, 500
# Names of tables, and of the kinds of a row.
_MOST_NAMES, _LONGEST_NAME = 20_000, 200
_MOST_PROPERTIES = 100_000
# Rows of each kind that one issue may have, and the text of all of those of one kind.
_MOST_ROWS = 1_000_000
_MOST_TEXT = 2**28
# Pairs of things of the site: a type and a project that has it, a permission and a group that an
# application stands for, a set of options and a project that has it.
_MOST_PAIRS = 10_000_000
_MOST_OLD_KEYS = 100
# Groups in groups may name who is in them this many times more than the backup does.
_NESTED_TIMES = 20
# Fields of the same kind that say the epic or the parent of an issue: Jira makes one.
_SAME_KIND = 10
_MOST_DIRECTORIES, _MOST_LINK_TYPES = 1_000, 10_000
# Days that tell the zone of the server: those with the most to say.
_DAYS = 3_000

_OF_AN_ISSUE = (
    *((table, "issue") for table in ("value", "comment", "worklog", "edit", "label", "node")),
    *((table, "issue") for table in ("follower", "remote", "attachment", "moved", "ranked")),
    ("link", "target"),
    ("change", "edit"),
)

_CUSTOM = "customfield_"
_TYPES = "com.atlassian.jira.plugin.system.customfieldtypes:"
_AGILE = "com.pyxis.greenhopper.jira:"
_SCRIPTRUNNER = ("com.onresolve.", "com.adaptavist.")
# Their value is always a list, also of one.
_LISTS = frozenset(
    {
        *(f"{_TYPES}{kind}" for kind in ("multiselect", "multicheckboxes", "multiuserpicker")),
        *(f"{_TYPES}{kind}" for kind in ("multigrouppicker", "multiversion", "labels")),
        f"{_TYPES}cascadingselect",
        f"{_AGILE}gh-sprint",
        "com.atlassian.servicedesk:sd-request-participants",
        "com.atlassian.servicedesk:sd-customer-organizations",
    }
)
# Kept as a number that is the id of something.
_IDS = frozenset(f"{_TYPES}{kind}" for kind in ("project", "version", "multiversion"))
_SELECTS = frozenset(
    f"{_TYPES}{kind}"
    for kind in ("select", "radiobuttons", "multiselect", "multicheckboxes", "cascadingselect")
)
# Nothing is stored for these: Jira works them out, or keeps them elsewhere.
_RANK, _EPIC_LINK = f"{_AGILE}gh-lexo-rank", f"{_AGILE}gh-epic-link"
_PARENT_LINK = "com.atlassian.jpo:jpo-custom-field-parent"
_EPIC_STYLE, _SUBTASK_STYLE = "jira_gh_epic_story", "jira_subtask"

# The ids Jira gives to the categories of a status.
_CATEGORIES = {"1": "undefined", "2": "new", "3": "done", "4": "indeterminate"}

# Before Jira 7 a permission is a number, and the number stays next to the name.
_PERMISSIONS = {
    "10": "BROWSE_PROJECTS",
    "11": "CREATE_ISSUES",
    "12": "EDIT_ISSUES",
    "13": "ASSIGN_ISSUES",
    "14": "RESOLVE_ISSUES",
    "15": "ADD_COMMENTS",
    "16": "DELETE_ISSUES",
    "17": "ASSIGNABLE_USER",
    "18": "CLOSE_ISSUES",
    "19": "CREATE_ATTACHMENTS",
    "20": "WORK_ON_ISSUES",
    "21": "LINK_ISSUES",
    "23": "ADMINISTER_PROJECTS",
    "25": "MOVE_ISSUES",
    "26": "SET_ISSUE_SECURITY",
    "28": "SCHEDULE_ISSUES",
    "29": "VIEW_DEV_TOOLS",
    "30": "MODIFY_REPORTER",
    "31": "VIEW_VOTERS_AND_WATCHERS",
    "32": "MANAGE_WATCHERS",
    "34": "EDIT_ALL_COMMENTS",
    "35": "EDIT_OWN_COMMENTS",
    "36": "DELETE_ALL_COMMENTS",
    "37": "DELETE_OWN_COMMENTS",
    "38": "DELETE_ALL_ATTACHMENTS",
    "39": "DELETE_OWN_ATTACHMENTS",
    "40": "EDIT_OWN_WORKLOGS",
    "41": "EDIT_ALL_WORKLOGS",
    "42": "DELETE_OWN_WORKLOGS",
    "43": "DELETE_ALL_WORKLOGS",
    "45": "VIEW_READONLY_WORKFLOW",
    "46": "TRANSITION_ISSUES",
}
_BROWSE_ARCHIVE = "BROWSE_ARCHIVE"

_NOBODY = (Holder(HolderKind.UNKNOWN),)
# The holders that are nobody when their value is empty.
_WITH_VALUE = ("group", "applicationRole", "user", "projectrole", "userCF", "groupCF")

# Kinds of rows whose attributes are kept as they are: how Jira is set up, never its content.
_ITEMS = {
    "Project": "id",
    "ProjectKey": "id",
    "IssueType": "id",
    "Priority": "id",
    "Status": "id",
    "Resolution": "id",
    "Component": "id",
    "Version": "id",
    "IssueLinkType": "id",
    "CustomField": "id",
    "CustomFieldOption": "id",
    "ConfigurationContext": "id",
    "FieldConfigSchemeIssueType": "id",
    "OptionConfiguration": "id",
    "FieldLayout": "id",
    "FieldLayoutItem": "id",
    "FieldLayoutSchemeEntity": "id",
    "ProjectRole": "id",
    "ProjectRoleActor": "id",
    "SchemePermissions": "id",
    "SchemeIssueSecurities": "id",
    "SchemeIssueSecurityLevels": "id",
    "GlobalPermissionEntry": "id",
    "LicenseRoleGroup": "id",
    "Workflow": "id",
    "WorkflowSchemeEntity": "id",
    "SearchRequest": "id",
    "SharePermissions": "id",
    "Directory": "id",
    "PluginVersion": "id",
}

# What a row of these says is taken from others, or says nothing a person wrote or chose: they
# are counted apart, for a reader of the report not to look for something that is not there.
_INTERNAL_NAMES = """
Application ApplicationAttribute Avatar CacheVersion ClusterLockStatus ClusterNode
ClusterNodeHeartbeat ClusteredJob ColumnLayout ColumnLayoutItem CommentReaction
CommentVersion Counter DeadLetter DirectoryOperation EntityPropertyIndexDocument
EntityTranslation EventType ExternalEntity ExternalGadget Feature FieldConfigScheme
FieldConfiguration GroupAttribute IssueSecurityScheme IssueVersion JQRTZCalendars
JQRTZCronTriggers JQRTZFiredTriggers JQRTZJobDetails JQRTZLocks JQRTZPausedTriggerGrps
JQRTZSchedulerState JQRTZSimpleTriggers JQRTZTriggerListeners JQRTZTriggers
LicenseRoleDefault MailServer ManagedConfigurationItem NodeIndexCounter OAuthConsumer
OAuthConsumerToken OAuthServiceProviderConsumer OAuthServiceProviderToken OSCurrentStep
OSCurrentStepPrev OSHistoryStep OSHistoryStepPrev OSPropertyData OSPropertyDate
OSPropertyDecimal OSPropertyNumber PermissionScheme PermissionSchemeAttribute PluginState
ProductLicense ReindexComponent ReindexRequest RememberMeToken ReplicatedIndexOperation
RunDetails SequenceValueItem ServiceConfig TempAttachmentsMonitor TrackbackPing TrustedApp
UpgradeHistory UpgradeTaskHistory UpgradeTaskHistoryAuditLog UpgradeVersionHistory
UserAttribute UserHistoryItem WorkflowScheme WorklogVersion
"""
_INTERNAL = frozenset(_INTERNAL_NAMES.split())

# Whose tables these are, for the report. Of those not here only the name of the table is told.
_APPS = {
    "AO_60DB71": "Jira Software",
    "AO_54307E": "Jira Service Management",
    "AO_9B2E3B": "Jira Service Management",
    "AO_4B00E6": "ScriptRunner",
    "AO_589059": "Automation for Jira",
    "AO_8542F1": "Assets (Insight)",
    "AO_86ED1B": "Tempo Timesheets",
    "AO_4D28DD": "Zephyr Scale",
    "AO_A415DF": "Advanced Roadmaps",
    "AO_82B313": "Advanced Roadmaps",
    "AO_8BAD1B": "Structure",
    "AO_7C2234": "JSU",
    "AO_3F6C61": "Power Scripts",
}
_SPRINT, _BOARD = "AO_60DB71_SPRINT", "AO_60DB71_RAPIDVIEW"
_COLUMN, _COLUMN_STATUS = "AO_60DB71_COLUMN", "AO_60DB71_COLUMNSTATUS"
_LEXORANK = "AO_60DB71_LEXORANK"
_SCRIPT_SETTINGS = "AO_4B00E6_STASH_SETTINGS"
_RULE = "AO_589059_RULE_CONFIG"
_RULE_PART = "AO_589059_RULE_CFG_COMPONENT"
_RULE_PROJECT = "AO_589059_RULE_CFG_PROJ_ASSOC"
_TABLES = frozenset(
    {
        *(_SPRINT, _BOARD, _COLUMN, _COLUMN_STATUS, _LEXORANK),
        *(_SCRIPT_SETTINGS, _RULE, _RULE_PART, _RULE_PROJECT),
    }
)

# Names Jira Software writes as the key of a translation.
_COLUMN_NAMES = {
    "todo": "To Do",
    "inprogress": "In Progress",
    "done": "Done",
    "backlog": "Backlog",
    "selected": "Selected for Development",
    "selectedfordevelopment": "Selected for Development",
}

_PROPERTIES = frozenset(
    {
        "jira.baseurl",
        "jira.version",
        "jira.default.timezone",
        "jira.archiving.projects",
    }
)
_STORED = re.compile(r"(?:.*/)?([^/]+-\d+)/(\d+)(?:_[^/]*)?", re.DOTALL)
_WIKI, _PLAIN = "atlassian-wiki-renderer", "jira-text-renderer"

type Row = dict[str, str]


# --- Values -----------------------------------------------------------------


def _row(element: Element) -> Row:
    """What a row says: its attributes, and the values that have an element of their own."""
    if not element.children:
        return element.attributes
    return element.attributes | {child.name: child.text or "" for child in element.children}


def _int(value: str | None) -> int | None:
    # Not more than SQLite holds, and no other alphabet's digits.
    if value and len(value) < 19 and value.isascii() and value.lstrip("-").isdigit():
        return int(value)
    return None


def _number(value: str | None) -> float | None:
    """``ValueError`` for what is not a number, "infinity" included."""
    if not value:
        return None
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(value)
    return number


def _json(value: str | None) -> Any:
    """None for what is not JSON, and for what nests too deep to be read."""
    try:
        return json.loads(value or "null")
    except (ValueError, RecursionError):
        return None


def _too_much() -> ArchiveRejected:
    return ArchiveRejected(
        "atlassian_import.xml_too_complex", "The backup declares more than any Jira can hold"
    )


def _pack(value: str | None) -> str | bytes | None:
    if value is None or len(value) < _PACK:
        return value
    return zlib.compress(value.encode(), 1)


def _unpack(value: str | bytes | None) -> str | None:
    return zlib.decompress(value).decode() if isinstance(value, bytes) else value


class _Texts:
    """Unpacks the texts of one issue, as many as whoever asks for them can hold."""

    def __init__(self) -> None:
        self.length = 0

    def __call__(self, value: str | bytes | None) -> str | None:
        text = _unpack(value)
        if text is not None:
            self.length += len(text)
            if self.length > _MOST_TEXT:
                raise _too_much()
        return text


def _key(value: str | None) -> str | None:
    """The key of a person or the name of a group, or None for an empty one."""
    return value or None


def _naive(value: str | None) -> datetime | None:
    """``2024-12-26 02:06:15.589``, as the server had it on its wall."""
    if not value:
        return None
    try:
        return datetime.fromisoformat(value).replace(tzinfo=None)
    except ValueError:
        return None


def _day(value: str | None) -> str | None:
    """A date that has no time, whatever the zone: ``2024-12-28 00:00:00.0``."""
    at = _naive(value)
    return at.date().isoformat() if at else None


def _epoch(value: Any) -> datetime | None:
    number = value if isinstance(value, int) else _int(value)
    if number is None or not 0 < number < 253_402_300_800_000:
        return None
    return datetime.fromtimestamp(number // 1000, UTC).replace(microsecond=number % 1000 * 1000)


def _iso(at: datetime | None) -> str | None:
    return at.isoformat() if at else None


# --- The zone ---------------------------------------------------------------

_QUARTER = 15 * 60
# How far apart the two times of one change may be: they are taken one after the other.
_SAME_CHANGE = 2.0
_MOST_OFFSET = 14 * 3600 + _SAME_CHANGE


def _zone(index: Index) -> tuple[str, bool]:
    """The name of the zone of the server, and whether the backup really says it.

    A value of a custom field has the time it was written since 1970; the issue it was written on
    has that same time on the wall of the server, when it was new or when it was its last change.
    The difference between the two is the offset of the server that day. The zone that explains
    most of them is the one; a wrong one would move every date by hours.
    """
    votes: Counter[tuple[str, int]] = Counter()
    query = (
        "SELECT value.updated, issue.created, issue.updated FROM value"
        " JOIN issue ON issue.id = value.issue WHERE value.updated > 0"
        " AND value.rowid % (SELECT 1 + max(rowid) / 200000 FROM value) = 0"
    )
    for updated, *walls in index.rows(query):
        for wall in walls:
            at = _naive(wall)
            if at is None:
                continue
            difference = at.replace(tzinfo=UTC).timestamp() - updated / 1000
            if abs(difference) > _MOST_OFFSET:
                continue
            offset = round(difference / _QUARTER) * _QUARTER
            if abs(difference - offset) <= _SAME_CHANGE:
                votes[at.date().isoformat(), offset] += 1
                break
    chosen = _zone_named(_property(index, "jira.default.timezone"))
    assumed = (chosen.key if chosen else "UTC", False)
    # Each zone is asked of each day.
    votes = Counter(dict(votes.most_common(_DAYS)))
    total = sum(votes.values())
    if total < 3:
        return assumed
    noons = {day: datetime.fromisoformat(f"{day}T12:00:00") for day, _ in votes}

    def explained(zone: ZoneInfo) -> int:
        offsets = {day: zone.utcoffset(noon).total_seconds() for day, noon in noons.items()}
        return sum(count for (day, offset), count in votes.items() if offsets[day] == offset)

    if chosen is not None and explained(chosen) >= total * 0.9:
        return chosen.key, True
    # Of zones that say the same, the first one: one a person knows.
    best, most = "", 0
    for name in sorted(available_timezones(), key=_familiar):
        zone = _zone_named(name)
        if zone is not None and (found := explained(zone)) > most:
            best, most = name, found
    return (best, True) if most >= total * 0.5 else assumed


def _familiar(name: str) -> tuple[int, str]:
    areas = ("UTC", "Europe", "America", "Asia", "Australia", "Pacific", "Africa", "Atlantic")
    area = name.partition("/")[0]
    return (areas.index(area) if area in areas else len(areas), name)


def _zone_named(name: str | None) -> ZoneInfo | None:
    try:
        return ZoneInfo(name.strip()) if name and name.strip() else None
    except (ValueError, OSError, KeyError):
        # KeyError and its kin: a name no zone has.
        return None


def _property(index: Index, key: str) -> str | None:
    row = index.one(
        "SELECT value FROM property JOIN property_value USING (id) WHERE key = ? ORDER BY id",
        (key,),
    )
    return row[0].strip() if row and row[0] else None


# --- Reading the file -------------------------------------------------------


class _Loader:
    """Puts the rows of ``entities.xml`` and ``activeobjects.xml`` in the index."""

    def __init__(self, index: Index) -> None:
        self.index = index
        self.rows: Counter[str] = Counter()
        self.broken: Counter[str] = Counter()
        self.cut: Counter[str] = Counter()
        # What was read in the narrow way because it is not said: rows by (code, table).
        self.unsaid: Counter[tuple[str, str]] = Counter()
        self.settings = 0
        # Of the properties, whose names come before their values: the ids of those to keep.
        self.wanted: set[int] = set()
        self.names_seen = False
        self.takes: dict[str, Callable[[Row], bool]] = {
            "Issue": self.issue,
            "Action": self.action,
            "Worklog": self.worklog,
            "ChangeGroup": self.change_group,
            "ChangeItem": self.change_item,
            "CustomFieldValue": self.value,
            "Label": self.label,
            "NodeAssociation": self.node,
            "UserAssociation": self.follower,
            "IssueLink": self.link,
            "RemoteIssueLink": self.remote,
            "FileAttachment": self.attachment,
            "MovedIssueKey": self.moved,
            "OSWorkflowEntry": self.workflow_entry,
            "User": self.user,
            "ApplicationUser": self.person,
            "Group": self.group,
            "Membership": self.member,
            "DirectoryAttribute": self.directory_attribute,
            "OSPropertyEntry": self.property_name,
            "OSPropertyString": self.property_value,
            "OSPropertyText": self.property_value,
            "EntityProperty": self.entity_property,
        }

    def skim(self, name: str, *_: Any) -> bool:
        """What is only counted."""
        return name not in self.takes and name not in _ITEMS

    def entity(self, element: Element) -> None:
        name = element.name
        self.rows[name] += 1
        if (id_name := _ITEMS.get(name)) is not None:
            row = _row(element)
            key = row.get(id_name)
            taken = bool(key)
            if taken:
                self.setting(name, key, row)
        elif (take := self.takes.get(name)) is not None:
            taken = take(_row(element))
        else:
            return
        if not taken:
            self.broken[name] += 1
        if element.children and any(child.cut for child in element.children):
            self.cut[name] += 1

    def setting(self, kind: str, key: str | None, row: Mapping[str, Any]) -> None:
        """Keeps a row of how Jira is set up."""
        data = json.dumps(row)
        self.settings += len(data) + _SETTING_BYTES
        if self.settings > _MOST_SETTINGS:
            raise _too_much()
        self.index.add("item", (kind, key, data))

    def count(self, name: str) -> None:
        """Counts a row under a name that is a value in the file."""
        self.rows[name] += 1
        if len(self.rows) > _MOST_NAMES:
            raise _too_much()

    def in_use(self, row: Row, code: str, table: str) -> bool:
        """Whether an account or a group is active. One that does not say it is not."""
        said = row.get("active", "").lower()
        if said not in ("1", "0", "true", "false"):
            self.unsaid[code, table] += 1
        return said in ("1", "true")

    # Each takes one row; False when the row has not what makes it one.

    def issue(self, row: Row) -> bool:
        issue_id, project = _int(row.get("id")), _int(row.get("project"))
        number = _int(row.get("number"))
        if number is None:
            # Of Jira 6 and before: the number is only in the key.
            number = _int((row.get("key") or "").rpartition("-")[2])
        if issue_id is None or project is None or number is None:
            return False
        # Nothing there is a "no": it is written when somebody archives, and a version that
        # cannot archive has no such column. A word that is not known is a "yes".
        said = row.get("archived", "").upper()
        archived = said not in ("", "N", "FALSE", "0")
        if archived and said not in ("Y", "TRUE", "1"):
            self.unsaid["issue.archived_unclear", "Issue"] += 1
        self.index.add(
            "issue",
            (
                issue_id,
                project,
                number,
                row.get("type"),
                row.get("status"),
                row.get("security") or None,
                int(archived),
                _int(row.get("workflowId")),
                row.get("created"),
                row.get("updated"),
                _pack(json.dumps(row, ensure_ascii=False)),
            ),
        )
        return True

    def action(self, row: Row) -> bool:
        if row.get("type", "comment") != "comment":
            self.rows["Action"] -= 1
            self.count(f"Action:{row['type'][:_LONGEST_NAME]}")
            return True
        comment, issue = _int(row.get("id")), _int(row.get("issue"))
        if comment is None or issue is None:
            return False
        group, role = _visibility(row)
        self.index.add(
            "comment",
            (
                comment,
                issue,
                _key(row.get("author")),
                row.get("created"),
                row.get("updated"),
                group,
                role,
                _pack(row.get("body", "")),
            ),
        )
        return True

    def worklog(self, row: Row) -> bool:
        worklog, issue = _int(row.get("id")), _int(row.get("issue"))
        if worklog is None or issue is None:
            return False
        group, role = _visibility(row)
        self.index.add(
            "worklog",
            (
                worklog,
                issue,
                _key(row.get("author")),
                row.get("startdate") or row.get("created"),
                _int(row.get("timeworked")) or 0,
                group,
                role,
                _pack(row.get("body")),
            ),
        )
        return True

    def change_group(self, row: Row) -> bool:
        group, issue = _int(row.get("id")), _int(row.get("issue"))
        if group is None or issue is None:
            return False
        self.index.add("edit", (group, issue, _key(row.get("author")), row.get("created")))
        return True

    def change_item(self, row: Row) -> bool:
        item, group = _int(row.get("id")), _int(row.get("group"))
        if item is None or group is None:
            return False
        self.index.add(
            "change",
            (
                group,
                item,
                row.get("field", ""),
                _pack(row.get("oldstring")),
                _pack(row.get("newstring")),
                _pack(row.get("oldvalue")),
                _pack(row.get("newvalue")),
            ),
        )
        return True

    def value(self, row: Row) -> bool:
        issue, field = _int(row.get("issue")), _int(row.get("customfield"))
        if issue is None or field is None:
            return False
        try:
            number = _number(row.get("numbervalue"))
        except ValueError:
            return False
        text = row.get("textvalue")
        self.index.add(
            "value",
            (
                issue,
                _int(row.get("id")),
                field,
                row.get("parentkey") or None,
                _pack(row.get("stringvalue") if text is None else text),
                number,
                row.get("datevalue"),
                _int(row.get("updated")),
            ),
        )
        return True

    def label(self, row: Row) -> bool:
        issue = _int(row.get("issue"))
        if issue is None or not row.get("label"):
            return False
        field = _int(row.get("fieldid"))
        self.index.add("label", (issue, _int(row.get("id")), field, row["label"]))
        return True

    def node(self, row: Row) -> bool:
        """An issue and one of its components or versions, or a project and one of its schemes."""
        source, target = row.get("sourceNodeId"), row.get("sinkNodeId")
        if source is None or target is None:
            return False
        entity = row.get("sourceNodeEntity")
        if entity == "Issue" and (issue := _int(source)) is not None:
            self.index.add("node", (issue, row.get("associationType"), target))
        elif entity == "Project":
            self.index.add("scheme", (f"scheme:{row.get('sinkNodeEntity')}", source, target))
        return True

    def follower(self, row: Row) -> bool:
        issue, person = _int(row.get("sinkNodeId")), row.get("sourceName")
        if row.get("sinkNodeEntity") != "Issue":
            return True
        if issue is None or not person:
            return False
        self.index.add("follower", (issue, row.get("associationType"), person))
        return True

    def link(self, row: Row) -> bool:
        ids = [_int(row.get(name)) for name in ("id", "source", "destination")]
        if None in ids:
            return False
        link, source, target = ids
        self.index.add(
            "link", (link, row.get("linktype"), source, target, _int(row.get("sequence")))
        )
        return True

    def remote(self, row: Row) -> bool:
        link, issue = _int(row.get("id")), _int(row.get("issueid"))
        if link is None or issue is None or not row.get("url"):
            return False
        self.index.add(
            "remote",
            (
                link,
                issue,
                row["url"],
                row.get("title") or row["url"],
                row.get("relationship") or None,
                row.get("applicationtype") or None,
            ),
        )
        return True

    def attachment(self, row: Row) -> bool:
        attachment, issue = _int(row.get("id")), _int(row.get("issue"))
        if attachment is None or issue is None:
            return False
        self.index.add(
            "attachment",
            (
                attachment,
                issue,
                row.get("filename") or str(attachment),
                row.get("mimetype") or None,
                _int(row.get("filesize")),
                row.get("created"),
                _key(row.get("author")),
                row.get("comment") or None,
                None,
                None,
            ),
        )
        return True

    def moved(self, row: Row) -> bool:
        issue = _int(row.get("issueId"))
        if issue is None or not row.get("oldIssueKey"):
            return False
        self.index.add("moved", (issue, _int(row.get("id")), row["oldIssueKey"]))
        return True

    def workflow_entry(self, row: Row) -> bool:
        entry = _int(row.get("id"))
        if entry is not None:
            self.index.add("entry", (entry, row.get("name")))
        return entry is not None

    def user(self, row: Row) -> bool:
        directory, name = _int(row.get("directoryId")), row.get("userName")
        lower = (row.get("lowerUserName") or name or "").lower()
        if directory is None or not lower:
            return False
        gone = row.get("deletedExternally", "") in ("1", "true")
        shown = row.get("displayName") or " ".join(
            filter(None, (row.get("firstName"), row.get("lastName")))
        )
        self.index.add(
            "account",
            (
                directory,
                lower,
                name or lower,
                shown.strip() or name or lower,
                row.get("emailAddress") or None,
                int(self.in_use(row, "person.active_unknown", "User") and not gone),
            ),
        )
        return True

    def person(self, row: Row) -> bool:
        key = row.get("userKey")
        if not key:
            return False
        self.index.add("person", (key, (row.get("lowerUserName") or key).lower()))
        return True

    def group(self, row: Row) -> bool:
        directory, name = _int(row.get("directoryId")), row.get("groupName")
        if directory is None or not name:
            return False
        active = self.in_use(row, "group.active_unknown", "Group")
        self.index.add("groups", (directory, name.lower(), name, int(active)))
        return True

    def member(self, row: Row) -> bool:
        directory = _int(row.get("directoryId"))
        parent = row.get("lowerParentName") or row.get("parentName")
        child = row.get("lowerChildName") or row.get("childName")
        kind = row.get("membershipType")
        if directory is None or not parent or not child:
            return False
        if kind not in ("GROUP_USER", "GROUP_GROUP"):
            return False
        self.index.add(
            "member", (directory, parent.lower(), child.lower(), int(kind == "GROUP_GROUP"))
        )
        return True

    def directory_attribute(self, row: Row) -> bool:
        name, directory = row.get("name"), row.get("directoryId")
        # Only these: others hold how to reach the directory, passwords too.
        if directory and name in ("useNestedGroups", "ldap.nestedgroups.disabled"):
            self.setting(f"directory:{name}", directory, {"value": row.get("value", "")})
        return True

    def property_name(self, row: Row) -> bool:
        self.names_seen = True
        entry, key = _int(row.get("id")), row.get("propertyKey", "")
        if entry is None:
            return False
        if key in _PROPERTIES or key.startswith(_SCRIPTRUNNER):
            self.wanted.add(entry)
            if len(self.wanted) > _MOST_PROPERTIES:
                raise _too_much()
            self.index.add("property", (entry, row.get("entityName"), row.get("entityId"), key))
        return True

    def property_value(self, row: Row) -> bool:
        entry = _int(row.get("id"))
        # Among them are the licenses: only what is asked for is kept.
        if entry in self.wanted or (entry is not None and not self.names_seen):
            self.index.add("property_value", (entry, row.get("value")))
        return entry is not None

    def entity_property(self, row: Row) -> bool:
        key, entity = row.get("propertyKey"), _int(row.get("entityId"))
        if key not in ("sd.public.comment", "jpo-issue-properties") or entity is None:
            return True
        self.rows["EntityProperty"] -= 1
        value = _json(row.get("value"))
        if key == "sd.public.comment":
            # What cannot be read is taken as internal.
            if not isinstance(value, dict) or value.get("internal") not in (False, "false"):
                self.index.add("internal", (entity,))
        elif isinstance(value, dict):
            parent = _int(str(value.get("parent_id", "")))
            if parent is not None:
                self.index.add("planned", (entity, parent))
        return True

    def finish(self) -> None:
        # Of two of the same kind, which Jira never has, nobody can say which one holds.
        count = self.index.run(
            "INSERT OR IGNORE INTO item SELECT kind, project, json_object('scheme',"
            " CASE WHEN count(*) = 1 THEN min(target) END) FROM scheme GROUP BY kind, project"
        )
        self.index.script("DROP TABLE scheme")
        if count > _MOST_ROWS:
            raise _too_much()

    # The tables of the plugins.

    def tables(self, rows: Iterable[Element]) -> None:
        columns: list[str] = []
        table: Element | None = None
        for element in rows:
            around = element.inside[-1]
            if around is not table:
                table, columns = around, []
            if element.name == "column":
                columns.append(element.get("name") or "")
            elif element.name == "row":
                name = _table_name(around)
                self.count(name)
                if name in _TABLES:
                    cells = [_cell(cell) for cell in element.children]
                    self.table(name, dict(zip(columns, cells, strict=False)))

    def table(self, name: str, row: dict[str, Any]) -> None:
        if name == _LEXORANK:
            issue, field = _int(row.get("ISSUE_ID")), _int(row.get("FIELD_ID"))
            # The other two kinds are the ends of the list, not issues.
            if row.get("TYPE") == "1" and issue is not None:
                self.index.add("ranked", (issue, field, row.get("RANK")))
            return
        key = row.get("ID") or str(self.rows[name])
        self.setting(name, key, row)


def _table_name(around: Element) -> str:
    # Asked for each row.
    return (around.get("tableName") or around.get("name") or "")[:_LONGEST_NAME].upper()


def _skim_table(name: str, _: Row, inside: tuple[Element, ...]) -> bool:
    """The rows of a table that is only counted: some have millions."""
    return name == "row" and _table_name(inside[-1]) not in _TABLES


def _cell(cell: Element) -> str | None:
    if cell.get("xsi:nil") == "true":
        return None
    return cell.text or ""


def _visibility(row: Row) -> tuple[str | None, str | None]:
    """The group and the role a comment or a worklog is kept for."""
    group = row.get("level") or row.get("actionlevel") or row.get("grouplevel")
    return group or None, row.get("rolelevel") or None


# --- What was read ----------------------------------------------------------


class JiraReader:
    """A ``JiraBackup`` (:mod:`syna.atlassian_import.model`)."""

    product = "jira"
    scope = "site"

    def __init__(self, index: Index, archive: Archive, apart: tuple[Index, Archive] | None) -> None:
        self._index = index
        self._archive = archive
        self._apart = apart
        self._schemes: dict[str, dict[str, str]] = {}
        self._wiki: dict[tuple[str, str, str], bool] = {}
        self._applications: dict[str, tuple[Holder, ...]] = {}

    def close(self) -> None:
        self._archive.close()
        self._index.close()
        if self._apart is not None:
            self._apart[1].close()
            self._apart[0].close()

    @cached_property
    def product_version(self) -> str | None:
        return self._index.get("version")

    @cached_property
    def base_url(self) -> str | None:
        return self._index.get("base_url")

    @cached_property
    def created_at(self) -> datetime | None:
        """The last thing that happened in it: the file does not say when it was written."""
        return self._at(self._index.get("last"))

    @cached_property
    def timezone(self) -> str:
        """The zone the dates of the file are in."""
        return self._index.get("zone", "UTC")

    @cached_property
    def _tz(self) -> tzinfo:
        return _zone_named(self.timezone) or UTC

    def _at(self, value: str | None) -> datetime | None:
        at = _naive(value)
        if at is None:
            return None
        try:
            return at.replace(tzinfo=self._tz).astimezone(UTC)
        except OverflowError:
            return None

    # How Jira is set up: small next to its issues, and read once.

    def _items(self, kind: str) -> Iterator[tuple[str, dict[str, Any]]]:
        """In the order of their numbers, not of their digits."""
        query = "SELECT id, data FROM item WHERE kind = ? ORDER BY length(id), id"
        for item_id, data in self._index.rows(query, (kind,)):
            yield item_id, json.loads(data)

    def _named(
        self, kind: str, detail: Callable[[dict[str, Any]], dict[str, Any]]
    ) -> list[NamedItem]:
        found = sorted(self._items(kind), key=lambda item: (_int(item[1].get("sequence")) or 0,))
        return [NamedItem(key, row.get("name") or key, detail(row)) for key, row in found]

    @cached_property
    def _projects(self) -> dict[str, dict[str, Any]]:
        return dict(self._items("Project"))

    @cached_property
    def _fields(self) -> dict[int, dict[str, Any]]:
        return {number: row for key, row in self._items("CustomField") if (number := _int(key))}

    @cached_property
    def _link_types(self) -> dict[str, dict[str, Any]]:
        return dict(self._items("IssueLinkType"))

    def _styled(self, style: str) -> frozenset[str]:
        return frozenset(key for key, row in self._link_types.items() if row.get("style") == style)

    @cached_property
    def _roles(self) -> dict[str, str]:
        return {key: row.get("name") or key for key, row in self._items("ProjectRole")}

    @cached_property
    def _epic_names(self) -> list[str]:
        return self._of_type(_EPIC_LINK)

    def _of_type(self, kind: str) -> list[str]:
        return [
            f"{_CUSTOM}{number}"
            for number, row in self._fields.items()
            if row.get("customfieldtypekey") == kind
        ][:_SAME_KIND]

    # --- People and groups ---

    @cached_property
    def _directories(self) -> list[tuple[int, dict[str, Any]]]:
        """Those not said to be off, in the order Jira asks them. One that does not say it is on
        still has its people, who are then in no other, and lets none of them in."""
        found = [
            (number, row)
            for key, row in self._items("Directory")
            if (number := _int(key)) is not None and row.get("active") not in ("0", "false")
        ]
        return sorted(found, key=lambda item: _int(item[1].get("position")) or 0)

    @cached_property
    def _nesting(self) -> dict[int, bool | None]:
        """Whether a group may be in a group, for each directory: it has a switch for it. None
        when the backup does not say, and then who imports has to."""
        said = {
            key: row["value"].strip().lower() == "true"
            for key, row in self._items("directory:useNestedGroups")
        }
        for key, row in self._items("directory:ldap.nestedgroups.disabled"):
            said.setdefault(key, row["value"].strip().lower() == "false")
        return {number: said.get(str(number)) for number, _ in self._directories}

    @cached_property
    def _nested(self) -> set[int]:
        """The directories whose groups in groups count."""
        told = self._index.get("nested_groups")
        return {
            number for number, said in self._nesting.items() if (told if said is None else said)
        }

    def people(self) -> Iterator[Person]:
        """Everybody Jira has a key for, who left included, by key."""
        query = (
            "SELECT person.key, person.name, account.username, account.shown, account.email,"
            " account.active AND chosen.sure FROM person"
            " LEFT JOIN chosen ON chosen.name = person.name"
            " LEFT JOIN account ON account.name = person.name AND account.directory ="
            " coalesce(chosen.directory, (SELECT min(directory) FROM account AS other"
            "  WHERE other.name = person.name))"
            " ORDER BY person.key"
        )
        for key, name, username, shown, email, active in self._index.rows(query):
            yield Person(
                key=key,
                username=username or name,
                name=shown or username or name,
                email=email,
                # Without a directory that is in use nobody enters.
                active=bool(active),
            )

    def groups(self) -> Iterator[Group]:
        """Each group once, whatever the directories it is in, and then those a permission
        names and no directory has."""
        for name in self._group_names.values():
            yield Group(name, self._members(name))
        for name in self._index.get("unknown_groups", []):
            yield Group(name, frozenset(), known=False)

    @cached_property
    def _group_names(self) -> dict[str, str]:
        """The groups of the directories in use, as each is written, by its name in lower case."""
        names: dict[str, str] = {}
        for directory, _ in self._directories:
            query = "SELECT name, shown FROM groups WHERE directory = ? AND active ORDER BY name"
            for name, shown in self._index.rows(query, (directory,)):
                names.setdefault(name, shown)
        return names

    def _members(self, name: str) -> frozenset[str]:
        """The keys of who is in a group. A person is in the groups of one directory only: the
        first in use that has them; the others are as if they did not have them."""
        members: set[str] = set()
        for directory, _ in self._directories:
            if not self._in_use(directory, name.lower()):
                continue
            inside = {name.lower()}
            waiting = [name.lower()] if directory in self._nested else []
            while waiting:
                query = "SELECT child FROM member WHERE parent = ? AND directory = ? AND nested"
                for (child,) in list(self._index.rows(query, (waiting.pop(), directory))):
                    if child not in inside and self._in_use(directory, child):
                        inside.add(child)
                        waiting.append(child)
            for group in inside:
                query = (
                    "SELECT person.key FROM member JOIN chosen ON chosen.name = member.child"
                    " AND chosen.directory = member.directory AND chosen.sure"
                    " JOIN person ON person.name = member.child"
                    " WHERE member.parent = ? AND member.directory = ? AND NOT nested"
                )
                members.update(key for (key,) in self._index.rows(query, (group, directory)))
        return frozenset(members)

    def _in_use(self, directory: int, group: str) -> bool:
        query = "SELECT active FROM groups WHERE directory = ? AND name = ?"
        found = self._index.one(query, (directory, group))
        return found is not None and bool(found[0])

    # --- Who may what ---

    @cached_property
    def _application_groups(self) -> dict[str, list[str]]:
        """Who has access to an application of Jira: anybody of these groups."""
        groups: dict[str, list[str]] = defaultdict(list)
        for _, row in self._items("LicenseRoleGroup"):
            if row.get("licenseRoleName") and row.get("groupId"):
                groups[row["licenseRoleName"]].append(row["groupId"])
        return groups

    def entrance(self) -> tuple[str, ...]:
        """The groups whose people may log in, by the name :meth:`groups` gives them: those with
        access to any application. Whoever is in none of them reads nothing in Jira, whatever
        else it says of them. Empty when the backup does not say who may, which is not "all"."""
        names = (name for groups in self._application_groups.values() for name in groups)
        return tuple(dict.fromkeys(self._group(name).value for name in names))

    def _group(self, name: str) -> Holder:
        """A group as it is written where it is described: names are the same in any case."""
        return Holder(HolderKind.GROUP, self._group_names.get(name.lower(), name))

    def _holders(self, kind: str | None, value: str | None) -> tuple[Holder, ...]:
        """Who a row of a scheme names. An application is several groups. A row without a value
        is how Jira writes "anyone" and "who is logged in"; one with an empty value is not."""
        if value is not None and not value.strip():
            return _NOBODY if kind in _WITH_VALUE else self._holders(kind, None)
        match kind:
            case "group":
                return (self._group(value),) if value else (Holder(HolderKind.ANONYMOUS),)
            case "applicationRole":
                if value is None:
                    return (Holder(HolderKind.LOGGED_IN),)
                if value not in self._applications:
                    groups = map(self._group, self._application_groups.get(value, ()))
                    self._applications[value] = tuple(dict.fromkeys(groups)) or _NOBODY
                return self._applications[value]
            case "user" if value:
                # A key and only a key: a new person may have the name of one who left.
                return (Holder(HolderKind.USER, value),)
            case "projectrole" if value in self._roles:
                return (Holder(HolderKind.PROJECT_ROLE, value),)
            case "reporter":
                return (Holder(HolderKind.REPORTER),)
            case "assignee":
                return (Holder(HolderKind.ASSIGNEE),)
            case "lead":
                return (Holder(HolderKind.PROJECT_LEAD),)
            case "userCF" | "groupCF" if value and self._is_field(value):
                user = kind == "userCF"
                return (Holder(HolderKind.USER_FIELD if user else HolderKind.GROUP_FIELD, value),)
        return _NOBODY

    def _is_field(self, field: str) -> bool:
        return field.startswith(_CUSTOM) and _int(field.removeprefix(_CUSTOM)) in self._fields

    def _grants(self, project_id: str) -> tuple[Grant, ...]:
        scheme = self._scheme("PermissionScheme", project_id)
        return self._scheme_grants.get(scheme, ()) if scheme is not None else ()

    @cached_property
    def _scheme_grants(self) -> dict[str, tuple[Grant, ...]]:
        found: dict[str, dict[Grant, None]] = defaultdict(dict)
        for _, row in self._items("SchemePermissions"):
            number = row.get("permission") or ""
            permission = row.get("permissionKey") or _PERMISSIONS.get(number, number)
            if row.get("scheme") is None or not permission:
                continue
            for holder in self._holders(row.get("type"), row.get("parameter")):
                found[row["scheme"]][Grant(permission, holder)] = None
        return {scheme: tuple(grants) for scheme, grants in found.items()}

    def _scheme(self, kind: str, project_id: str) -> str | None:
        """None when it has none, and when it has two."""
        return self._schemes_of(kind).get(project_id)

    def _has_scheme(self, kind: str, project_id: str) -> bool:
        return project_id in self._schemes_of(kind)

    def _schemes_of(self, kind: str) -> dict[str, str | None]:
        if kind not in self._schemes:
            self._schemes[kind] = {
                project: row["scheme"] for project, row in self._items(f"scheme:{kind}")
            }
        return self._schemes[kind]

    @cached_property
    def _levels(self) -> dict[str, SecurityLevel]:
        """The security levels of all schemes, by id."""
        holders: dict[str, dict[Holder, None]] = defaultdict(dict)
        for _, row in self._items("SchemeIssueSecurities"):
            for holder in self._holders(row.get("type"), row.get("parameter")):
                holders[row.get("security") or ""][holder] = None
        return {
            key: SecurityLevel(key, row.get("name") or key, tuple(holders.get(key, ())))
            for key, row in self._items("SchemeIssueSecurityLevels")
        }

    @cached_property
    def _scheme_levels(self) -> dict[str | None, list[str]]:
        found: dict[str | None, list[str]] = defaultdict(list)
        for key, row in self._items("SchemeIssueSecurityLevels"):
            if row.get("scheme") is not None:
                found[row["scheme"]].append(key)
        return found

    @cached_property
    def _actors(self) -> dict[str, tuple[RoleActor, ...]]:
        """Who is in the roles of each project. Those without a project are what a new project
        starts with, and count for none."""
        found: dict[str, list[RoleActor]] = defaultdict(list)
        for _, row in self._items("ProjectRoleActor"):
            role, project = row.get("projectroleid"), row.get("pid")
            if not role or not project:
                continue
            value = row.get("roletypeparameter")
            match row.get("roletype"):
                case _ if role not in self._roles:
                    holder = _NOBODY[0]
                case "atlassian-user-role-actor" if value:
                    holder = Holder(HolderKind.USER, value)
                case "atlassian-group-role-actor" if value:
                    holder = self._group(value)
                case _:
                    holder = _NOBODY[0]
            found[project].append(RoleActor(role, self._roles.get(role, role), holder))
        return {project: tuple(actors) for project, actors in found.items()}

    # --- Projects ---

    def projects(self) -> Iterator[Project]:
        used: dict[str, list[str]] = defaultdict(list)
        query = "SELECT project, type FROM issue GROUP BY project, type ORDER BY project, type"
        for project, kind in self._index.rows(query):
            if kind:
                used[str(project)].append(kind)
        archived = set(self._index.get("archived_projects", []))
        types = {item.id: item for item in self.issue_types()}
        parts: dict[str, dict[str, list[NamedItem]]] = {}
        for kind, detail in (("Component", _component), ("Version", self._version)):
            parts[kind] = defaultdict(list)
            for item in self._named(kind, detail):
                parts[kind][item.detail.pop("project") or ""].append(item)
        for key, row in self._projects.items():
            its_types = dict.fromkeys([*self._types_of(key), *used[key]])
            yield Project(
                id=key,
                key=row.get("key") or key,
                name=row.get("name") or row.get("key") or key,
                description=row.get("description") or None,
                lead=_key(row.get("lead")),
                archived=key in archived,
                grants=self._grants(key),
                roles=self._actors.get(key, ()),
                issue_types=tuple(types.get(kind) or NamedItem(kind, kind) for kind in its_types),
                components=tuple(parts["Component"][key]),
                versions=tuple(parts["Version"][key]),
                security_levels=self._project_levels(key),
                workflows={kind: self._workflow_of(key, kind) for kind in its_types},
            )

    def last_numbers(self) -> dict[str, int]:
        """The last number each project gave to an issue, by the id of the project: the next one
        is new, and those of issues that were deleted or moved are not given again. A project
        the backup says nothing of is not there.

        Jira keeps a counter, and it may be behind the issues: the highest of the two holds."""
        last: dict[str, int] = {}

        def seen(project: str | None, number: int | None) -> None:
            if project in self._projects and number is not None and number > 0:
                last[project] = max(number, last.get(project, 0))

        for project, row in self._projects.items():
            seen(project, _int(row.get("counter")))
        for project, number in self._index.rows(
            "SELECT project, max(number) FROM issue GROUP BY project"
        ):
            seen(str(project), number)
        # An issue that went elsewhere took its number with it, also if it is gone from there.
        owners = {old: project for project, keys in self._old_project_keys.items() for old in keys}
        owners |= {row["key"]: project for project, row in self._projects.items() if row.get("key")}
        for (key,) in self._index.rows("SELECT key FROM moved"):
            project_key, _, number = (key or "").rpartition("-")
            seen(owners.get(project_key), _int(number))
        return last

    def _project_levels(self, project_id: str) -> tuple[SecurityLevel, ...]:
        """Those of its scheme, and those its issues have: a level of a scheme it had before
        still holds, and so do the ones made here."""
        scheme = self._scheme("IssueSecurityScheme", project_id)
        found = {key: self._levels[key] for key in self._scheme_levels.get(scheme, ())}
        query = "SELECT id, name, holders FROM level WHERE project = ? ORDER BY id"
        for key, name, holders in self._index.rows(query, (_int(project_id),)):
            found[key] = SecurityLevel(
                key,
                name,
                tuple(Holder(HolderKind(kind), value) for kind, value in json.loads(holders)),
            )
        return tuple(found.values())

    def _types_of(self, project_id: str) -> list[str]:
        return self._type_schemes.get(project_id) or self._type_schemes.get("", [])

    @cached_property
    def _type_schemes(self) -> dict[str, list[str]]:
        """The issue types of each project that has its own, and of the others under ""."""
        configurations = {
            row.get("fieldconfigscheme"): row.get("fieldconfiguration")
            for _, row in self._items("FieldConfigSchemeIssueType")
        }
        options: dict[str, list[tuple[int, str]]] = defaultdict(list)
        for _, row in self._items("OptionConfiguration"):
            if row.get("fieldid") == "issuetype" and row.get("optionid"):
                place = _int(row.get("sequence")) or 0
                options[row.get("fieldconfig") or ""].append((place, row["optionid"]))
        return {
            row.get("project") or "": [
                kind
                for _, kind in sorted(
                    options[configurations.get(row.get("fieldconfigscheme")) or ""],
                    key=lambda option: option[0],
                )
            ]
            for _, row in self._items("ConfigurationContext")
            if row.get("key") == "issuetype"
        }

    @cached_property
    def _workflow_schemes(self) -> dict[str, dict[str, str]]:
        """Workflow by issue type, by scheme; "0" is for the types a scheme does not name."""
        found: dict[str, dict[str, str]] = defaultdict(dict)
        for _, row in self._items("WorkflowSchemeEntity"):
            if row.get("scheme") and row.get("workflow"):
                found[row["scheme"]][row.get("issuetype") or "0"] = row["workflow"]
        return found

    def _workflow_of(self, project_id: str, issue_type: str) -> str:
        return self._workflow_said(project_id, issue_type) or BUILT_IN

    def _workflow_said(self, project_id: str, issue_type: str) -> str | None:
        """None when it cannot be told: the project has two schemes, or one that is not there.
        Without a scheme, or for a type its scheme does not name, it is that of Jira."""
        if not self._has_scheme("WorkflowScheme", project_id):
            return BUILT_IN
        scheme = self._workflow_schemes.get(self._scheme("WorkflowScheme", project_id) or "")
        if not scheme:
            return None
        return scheme.get(issue_type) or scheme.get("0") or BUILT_IN

    def _version(self, row: dict[str, Any]) -> dict[str, Any]:
        return {
            "project": row.get("project"),
            "description": row.get("description") or None,
            "start": _day(row.get("startdate")),
            "release": _day(row.get("releasedate")),
            "released": row.get("released") == "true",
            "archived": row.get("archived") == "true",
        }

    # --- Lists of the site ---

    def issue_types(self) -> Iterator[NamedItem]:
        yield from self._named(
            "IssueType",
            lambda row: {
                "description": row.get("description") or None,
                "subtask": row.get("style") == _SUBTASK_STYLE,
            },
        )

    def statuses(self) -> Iterator[Status]:
        found = sorted(self._items("Status"), key=lambda item: _int(item[1].get("sequence")) or 0)
        for key, row in found:
            category = _CATEGORIES.get(row.get("statuscategory") or "", "undefined")
            yield Status(key, row.get("name") or key, category)

    def priorities(self) -> Iterator[NamedItem]:
        yield from self._named(
            "Priority",
            lambda row: {
                "description": row.get("description") or None,
                "color": row.get("statusColor") or None,
            },
        )

    def resolutions(self) -> Iterator[NamedItem]:
        yield from self._named(
            "Resolution", lambda row: {"description": row.get("description") or None}
        )

    def fields(self) -> Iterator[Field]:
        """The custom fields. Those of the system are attributes of ``Issue`` and not here.

        An option says in ``projects`` which projects have it: None is all of them, and without
        the key the backup does not say. The options of a project are for who reads it."""
        options: dict[str, list[tuple[tuple[int, ...], dict[str, Any]]]] = defaultdict(list)
        for key, row in self._items("CustomFieldOption"):
            place = (_int(row.get("customfieldconfig")) or 0, _int(row.get("sequence")) or 0)
            option = {
                "id": key,
                "name": row.get("value") or "",
                "parent": row.get("parentoptionid") or None,
                "disabled": row.get("disabled") in ("Y", "true"),
                # The same field may have other options in other projects.
                "context": row.get("customfieldconfig") or None,
            }
            context = (f"{_CUSTOM}{row.get('customfield')}", option["context"])
            if context in self._contexts:
                option["projects"] = self._contexts[context]
            options[row.get("customfield") or ""].append((place, option))
        for number, row in self._fields.items():
            found = sorted(options[str(number)], key=lambda item: item[0])
            yield Field(
                id=f"{_CUSTOM}{number}",
                name=row.get("name") or f"{_CUSTOM}{number}",
                type=row.get("customfieldtypekey") or "",
                description=row.get("description") or None,
                options=tuple(option for _, option in found),
            )

    @cached_property
    def _contexts(self) -> dict[tuple[str, str | None], list[str] | None]:
        """The projects each set of options is for, by field and set. A set for all of them is
        for those only that have none of their own; one nobody says it of is not here."""
        named: dict[tuple[str, str], set[str]] = defaultdict(set)
        everywhere: set[tuple[str, str]] = set()
        unclear: set[str] = set()
        for _, row in self._items("ConfigurationContext"):
            field, scheme = row.get("key") or "", row.get("fieldconfigscheme") or ""
            project = row.get("project")
            if project is None and row.get("projectcategory") is None:
                everywhere.add((field, scheme))
            elif project:
                named[field, scheme].add(project)
            else:
                # An empty project, or a category: not all, and nobody can say which.
                unclear.add(field)
        own: dict[str, set[str]] = defaultdict(set)
        for (field, _), projects in named.items():
            own[field] |= projects
        configurations: dict[str, set[str]] = defaultdict(set)
        for _, row in self._items("FieldConfigSchemeIssueType"):
            if row.get("fieldconfiguration") and row.get("fieldconfigscheme"):
                configurations[row["fieldconfigscheme"]].add(row["fieldconfiguration"])
        its_projects: dict[tuple[str, str], set[str]] = defaultdict(set)
        for (field, scheme), projects in named.items():
            for configuration in configurations.get(scheme, ()):
                its_projects[field, configuration] |= projects
        wide = {
            (field, configuration)
            for field, scheme in everywhere
            if field not in unclear
            for configuration in configurations.get(scheme, ())
        }
        found: dict[tuple[str, str | None], list[str] | None] = {}
        pairs = 0
        for field, configuration in {**its_projects, **dict.fromkeys(wide)}:
            projects = its_projects.get((field, configuration), set())
            if (field, configuration) in wide:
                if not own[field]:
                    found[field, configuration] = None
                    continue
                projects = projects | (self._projects.keys() - own[field])
            # In the order they have.
            found[field, configuration] = sorted(
                projects & self._projects.keys(), key=self._places.__getitem__
            )
            pairs += len(projects)
            if pairs > _MOST_PAIRS:
                raise _too_much()
        return found

    @cached_property
    def _places(self) -> dict[str, int]:
        """The projects, each with its place among them."""
        return {project: place for place, project in enumerate(self._projects)}

    @cached_property
    def _broken_descriptors(self) -> dict[str, str]:
        """The text of those that cannot be read."""
        return {
            row["name"]: row.get("descriptor") or ""
            for _, row in self._items("Workflow")
            if row.get("name") and row["name"] not in self._descriptors
        }

    @cached_property
    def _descriptors(self) -> dict[str, Descriptor]:
        found: dict[str, Descriptor] = {}
        length = 0
        for _, row in self._items("Workflow"):
            name = row.get("name") or ""
            length += len(row.get("descriptor") or "")
            if length > _MOST_TEXT:
                raise _too_much()
            try:
                found[name] = read_descriptor(name, row.get("descriptor") or "")
            except ArchiveRejected:
                continue
        return found

    def workflows(self) -> Iterator[Workflow]:
        yield from (descriptor.workflow for descriptor in self._descriptors.values())
        if self._index.get("built_in"):
            yield built_in()

    def sprints(self) -> Iterator[NamedItem]:
        for key, row in self._items(_SPRINT):
            closed, started = row.get("CLOSED") == "true", row.get("STARTED") == "true"
            yield NamedItem(
                key,
                row.get("NAME") or key,
                {
                    "state": "closed" if closed else "active" if started else "future",
                    "start": _iso(_epoch(row.get("START_DATE"))),
                    "end": _iso(_epoch(row.get("END_DATE"))),
                    "completed": _iso(_epoch(row.get("COMPLETE_DATE"))),
                    "goal": row.get("GOAL") or None,
                    "board_id": row.get("RAPID_VIEW_ID") or None,
                },
            )

    def boards(self) -> Iterator[Board]:
        def place(item: tuple[str, dict[str, Any]]) -> int:
            return _int(item[1].get("POS")) or 0

        statuses: dict[str, list[str]] = defaultdict(list)
        for _, row in sorted(self._items(_COLUMN_STATUS), key=place):
            statuses[row.get("COLUMN_ID") or ""].append(row.get("STATUS_ID") or "")
        columns: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for key, row in sorted(self._items(_COLUMN), key=place):
            columns[row.get("RAPID_VIEW_ID") or ""].append(
                {"name": _column_name(row.get("NAME") or ""), "status_ids": statuses[key]}
            )
        kinds = {"true": "scrum", "false": "kanban"}
        for key, row in self._items(_BOARD):
            yield Board(
                id=key,
                name=row.get("NAME") or key,
                kind=kinds.get(row.get("SPRINTS_ENABLED") or "", "unknown"),
                filter_id=row.get("SAVED_FILTER_ID") or None,
                columns=tuple(columns[key]),
            )

    def filters(self) -> Iterator[SavedFilter]:
        shares: dict[str, dict[Holder, None]] = defaultdict(dict)
        for _, row in self._items("SharePermissions"):
            if row.get("entityType") == "SearchRequest":
                for holder in self._shared_with(row):
                    shares[row.get("entityId") or ""][holder] = None
        for key, row in self._items("SearchRequest"):
            yield SavedFilter(
                id=key,
                name=row.get("name") or key,
                owner=_key(row.get("user") or row.get("author")),
                query=row.get("request") or "",
                shared_with=tuple(shares.get(key, ())),
            )

    def _shared_with(self, row: dict[str, Any]) -> tuple[Holder, ...]:
        value = row.get("param1") or None
        match row.get("type"):
            case "global":
                return (Holder(HolderKind.ANONYMOUS),)
            case "loggedin" | "authenticated":
                return (Holder(HolderKind.LOGGED_IN),)
            case "group" if value:
                return (self._group(value),)
            case "user" if value:
                return (Holder(HolderKind.USER, value),)
        # A project, or a role of one: a holder does not say of which project.
        return _NOBODY

    def filter_projects(self) -> dict[str, tuple[tuple[str, str | None], ...]]:
        """The projects each filter is shared with, which a holder cannot say: for whoever
        browses the project, or with a role (the second id) only for who has that role in it."""
        found: dict[str, dict[tuple[str, str | None], None]] = defaultdict(dict)
        for _, row in self._items("SharePermissions"):
            project = row.get("param1")
            if (row.get("entityType"), row.get("type")) != ("SearchRequest", "project"):
                continue
            role = row.get("param2")
            # An empty role is not "the whole project", which has none.
            if project in self._projects and row.get("entityId") and (role is None or role):
                found[row["entityId"]][project, role] = None
        return {key: tuple(projects) for key, projects in found.items()}

    # --- Issues ---

    def issues(self, project_id: str) -> Iterator[Issue]:
        project = self._projects.get(project_id)
        if project is None:
            return
        query = (
            "SELECT id, number, level, archived, data FROM issue WHERE project = ?"
            " AND (number, id) > (?, ?) ORDER BY number, id LIMIT ?"
        )
        last = (-1, -1)
        while True:
            batch = list(self._index.rows(query, (_int(project_id), *last, _ISSUES_AT_ONCE)))
            if not batch:
                return
            last = (batch[-1][1], batch[-1][0])
            for some in self._light(batch):
                yield from self._put_together(project_id, project, some)

    def _light(self, batch: list[tuple]) -> Iterator[list[tuple]]:
        """The issues of a batch in groups that together have no more rows than fit in memory."""
        ids = [row[0] for row in batch]
        several = f"({','.join('?' * len(ids))})"
        rows: Counter[int] = Counter()
        for table in ("value", "label", "node", "follower", "moved"):
            query = f"SELECT issue, count(*) FROM {table} WHERE issue IN {several} GROUP BY issue"
            for issue, count in self._index.rows(query, ids):
                rows[issue] += count
        some: list[tuple] = []
        total = 0
        for row in batch:
            total += rows[row[0]]
            if some and total > _ROWS_AT_ONCE:
                yield some
                some, total = [], rows[row[0]]
            some.append(row)
        yield some

    def _put_together(
        self, project_id: str, project: dict[str, Any], batch: list[tuple]
    ) -> Iterator[Issue]:
        ids = [row[0] for row in batch]
        several = f"({','.join('?' * len(ids))})"
        nodes: dict[tuple[int, str], list[str]] = defaultdict(list)
        for issue, kind, target in self._index.rows(
            f"SELECT issue, kind, target FROM node WHERE issue IN {several} ORDER BY rowid", ids
        ):
            nodes[issue, kind].append(target)
        followers: dict[tuple[int, str], list[str]] = defaultdict(list)
        for issue, kind, person in self._index.rows(
            f"SELECT issue, kind, person FROM follower WHERE issue IN {several} ORDER BY person",
            ids,
        ):
            followers[issue, kind].append(person)
        former: dict[int, list[str]] = defaultdict(list)
        for issue, key in self._index.rows(
            f"SELECT issue, key FROM moved WHERE issue IN {several} ORDER BY id", ids
        ):
            former[issue].append(key)
        labels: dict[int, list[str]] = defaultdict(list)
        fields: dict[int, dict[str, Any]] = defaultdict(dict)
        for issue, field, label in self._index.rows(
            f"SELECT issue, field, label FROM label WHERE issue IN {several} ORDER BY label", ids
        ):
            if field is None:
                labels[issue].append(label)
            else:
                fields[issue].setdefault(f"{_CUSTOM}{field}", []).append(label)
        values = self._values(ids, several)
        parents, told = self._parents(ids, several)
        old_keys = self._old_project_keys.get(project_id, ())
        for issue, number, level, archived, data in batch:
            texts = _Texts()
            row = json.loads(texts(data) or "")
            its_fields = fields.pop(issue, {})
            # Unpacked now, and not those of all the others with them.
            for name, made in values.pop(issue, {}).items():
                value = made(texts)
                if value is not None and value != []:
                    its_fields[name] = value
            for name, key in told.get(issue, ()):
                its_fields.setdefault(name, key)
            kind = row.get("type") or ""
            its_nodes = {
                name: tuple(dict.fromkeys(nodes.get((issue, name), ())))
                for name in ("IssueComponent", "IssueFixVersion", "IssueVersion")
            }
            votes = followers.get((issue, "VoteIssue"), ())
            key = f"{project.get('key')}-{number}"
            former_keys = [*former.get(issue, ()), *(f"{old}-{number}" for old in old_keys)]
            yield Issue(
                id=str(issue),
                key=key,
                number=number,
                project_id=project_id,
                type_id=kind,
                summary=row.get("summary") or "",
                description=self._text(row.get("description"), project_id, kind, "description"),
                status_id=row.get("status") or "",
                priority_id=row.get("priority") or None,
                resolution_id=row.get("resolution") or None,
                resolved_at=self._at(row.get("resolutiondate")),
                reporter=_key(row.get("reporter")),
                assignee=_key(row.get("assignee")),
                creator=_key(row.get("creator")),
                at=self._at(row.get("created")),
                changed_at=self._at(row.get("updated")),
                due=_day(row.get("duedate")),
                environment=self._text(row.get("environment"), project_id, kind, "environment"),
                security_level_id=level,
                parent_id=parents.get(issue),
                labels=tuple(dict.fromkeys(labels.get(issue, ()))),
                component_ids=its_nodes["IssueComponent"],
                fix_version_ids=its_nodes["IssueFixVersion"],
                affects_version_ids=its_nodes["IssueVersion"],
                original_estimate=_int(row.get("timeoriginalestimate")),
                remaining_estimate=_int(row.get("timeestimate")),
                time_spent=_int(row.get("timespent")),
                votes=max(_int(row.get("votes")) or 0, len(votes)),
                watchers=tuple(dict.fromkeys(followers.get((issue, "WatchIssue"), ()))),
                fields=its_fields,
                former_keys=tuple(old for old in dict.fromkeys(former_keys) if old != key),
                archived=bool(archived),
            )

    @cached_property
    def _old_project_keys(self) -> dict[str, tuple[str, ...]]:
        """A project that was renamed answers to its old keys too, with the same numbers."""
        found: dict[str, dict[str, None]] = defaultdict(dict)
        for project, row in self._projects.items():
            if row.get("originalkey"):
                found[project][row["originalkey"]] = None
        for _, row in self._items("ProjectKey"):
            if row.get("projectId") and row.get("projectKey"):
                found[row["projectId"]][row["projectKey"]] = None
        return {
            project: tuple(key for key in keys if key != self._projects.get(project, {}).get("key"))
            for project, keys in found.items()
        }

    def _values(
        self, ids: list[int], several: str
    ) -> dict[int, dict[str, Callable[[_Texts], Any]]]:
        """The values of the custom fields of each issue, each to be put in the form its type
        has."""
        found: dict[int, dict[str, Callable[[_Texts], Any]]] = defaultdict(dict)
        rows: dict[tuple[int, int], list[tuple]] = defaultdict(list)
        for issue, field, *value in self._index.rows(
            "SELECT issue, field, parent, text, number, date FROM value"
            f" WHERE issue IN {several} ORDER BY id",
            ids,
        ):
            rows[issue, field].append(tuple(value))
        for (issue, field), values in rows.items():
            definition = self._fields.get(field)
            if definition is None:
                continue
            kind = definition.get("customfieldtypekey") or ""
            found[issue][f"{_CUSTOM}{field}"] = functools.partial(self._value, kind, values)
        ranks = f"SELECT issue, field, rank FROM ranked WHERE issue IN {several}"
        for issue, field, rank in self._index.rows(ranks, ids):
            if field in self._fields and rank:
                found[issue][f"{_CUSTOM}{field}"] = functools.partial(_same, rank)
        return found

    def _value(self, kind: str, rows: list[tuple], texts: _Texts) -> Any:
        if kind == f"{_TYPES}cascadingselect":
            # The first choice has no parent, the second has the first as its own.
            chosen = [
                texts(text)
                for _, text, _, _ in sorted(rows, key=lambda row: row[0] is not None)
                if text
            ]
            return chosen[:2]
        found: dict[Any, None] = {}
        for _, text, number, date in rows:
            if date:
                value = _day(date) if kind == f"{_TYPES}datepicker" else _iso(self._at(date))
            elif number is not None:
                value = str(int(number)) if kind in _IDS else number
            else:
                value = texts(text)
            if value is not None and value != "":
                found[value] = None
        values = list(found)
        if kind in _LISTS or len(values) > 1:
            return values
        return values[0] if values else None

    def _parents(
        self, ids: list[int], several: str
    ) -> tuple[dict[int, str], dict[int, list[tuple[str, str]]]]:
        """The issue each is a sub-task of, and what the other issues above it, an epic and the
        parent of a plan, are in: a field has no value of its own when it says it so."""
        parents: dict[int, str] = {}
        told: dict[int, list[tuple[str, str]]] = defaultdict(list)
        subtask, epic = self._styled(_SUBTASK_STYLE), self._styled(_EPIC_STYLE)
        query = (
            "SELECT link.target, link.source, link.type, issue.project, issue.number FROM link"
            f" JOIN issue ON issue.id = link.source WHERE link.target IN {several} ORDER BY link.id"
        )
        for issue, parent, kind, project, number in self._index.rows(query, ids):
            if kind in subtask:
                parents.setdefault(issue, str(parent))
            elif kind in epic:
                for name in self._epic_names:
                    told[issue].append((name, self._key_of(project, number)))
        plans = self._of_type(_PARENT_LINK)
        if plans:
            query = (
                "SELECT planned.issue, issue.project, issue.number FROM planned"
                f" JOIN issue ON issue.id = planned.parent WHERE planned.issue IN {several}"
            )
            for issue, project, number in self._index.rows(query, ids):
                for name in plans:
                    told[issue].append((name, self._key_of(project, number)))
        return parents, told

    def _key_of(self, project: int, number: int) -> str:
        return f"{self._projects.get(str(project), {}).get('key') or project}-{number}"

    # --- What is written in them ---

    def _text(self, value: str | None, project_id: str, issue_type: str, field: str) -> Text | None:
        if not value:
            return None
        return Text("wiki" if self._is_wiki(project_id, issue_type, field) else "plain", value)

    def _is_wiki(self, project_id: str, issue_type: str, field: str) -> bool:
        key = (project_id, issue_type, field)
        if key not in self._wiki:
            scheme = self._scheme("FieldLayoutScheme", project_id)
            layouts = self._layout_schemes.get(scheme or "", {})
            layout = layouts.get(issue_type) or layouts.get("0") or self._default_layout
            self._wiki[key] = self._renderers.get((layout, field), _WIKI) != _PLAIN
        return self._wiki[key]

    @cached_property
    def _layout_schemes(self) -> dict[str, dict[str, str]]:
        found: dict[str, dict[str, str]] = defaultdict(dict)
        for _, row in self._items("FieldLayoutSchemeEntity"):
            if row.get("fieldlayout"):
                found[row.get("scheme") or ""][row.get("issuetype") or "0"] = row["fieldlayout"]
        return found

    @cached_property
    def _default_layout(self) -> str | None:
        for key, row in self._items("FieldLayout"):
            if row.get("type") == "default":
                return key
        return None

    @cached_property
    def _renderers(self) -> dict[tuple[str | None, str], str]:
        return {
            (row.get("fieldlayout"), row["fieldidentifier"]): row["renderertype"]
            for _, row in self._items("FieldLayoutItem")
            if row.get("fieldidentifier") and row.get("renderertype")
        }

    def _where(self, issue_id: str) -> tuple[str, str]:
        found = self._index.one("SELECT project, type FROM issue WHERE id = ?", (_int(issue_id),))
        return (str(found[0]), found[1] or "") if found else ("", "")

    def _visible(self, group: str | None, role: str | None) -> Holder | None:
        if group is not None and role is not None:
            # Jira writes one of the two.
            return _NOBODY[0]
        if group is not None:
            return self._group(group)
        if role is None:
            return None
        return Holder(HolderKind.PROJECT_ROLE, role) if role in self._roles else _NOBODY[0]

    @cached_property
    def _agents(self) -> Holder:
        """Who reads an internal comment of a service project: its team."""
        for key, name in self._roles.items():
            if name.lower() == "service desk team":
                return Holder(HolderKind.PROJECT_ROLE, key)
        return _NOBODY[0]

    def comments(self, issue_id: str) -> Iterator[IssueComment]:
        where = self._where(issue_id)
        query = (
            "SELECT id, author, created, updated, grp, role, body,"
            " id IN (SELECT comment FROM internal) FROM comment WHERE issue = ?"
            " ORDER BY created, id"
        )
        texts = _Texts()
        for key, author, created, updated, group, role, body, internal in self._index.rows(
            query, (_int(issue_id),)
        ):
            visible = self._visible(group, role)
            if internal:
                visible = self._agents if visible in (None, self._agents) else _NOBODY[0]
            text = texts(body) or ""
            yield IssueComment(
                id=str(key),
                at=self._at(created),
                by=author,
                changed_at=self._at(updated) if updated != created else None,
                body=self._text(text, *where, "comment") or Text("plain", text),
                visible_to=visible,
            )

    def worklogs(self, issue_id: str) -> Iterator[Worklog]:
        where = self._where(issue_id)
        query = (
            "SELECT id, author, started, seconds, grp, role, body FROM worklog WHERE issue = ?"
            " ORDER BY started, id"
        )
        texts = _Texts()
        for key, author, started, seconds, group, role, body in self._index.rows(
            query, (_int(issue_id),)
        ):
            yield Worklog(
                id=str(key),
                at=self._at(started),
                by=author,
                seconds=seconds,
                note=self._text(texts(body), *where, "worklog"),
                visible_to=self._visible(group, role),
            )

    def changes(self, issue_id: str) -> Iterator[Change]:
        query = (
            "SELECT edit.id, edit.author, edit.created, field, old, new, old_id, new_id"
            " FROM edit JOIN change ON change.edit = edit.id WHERE edit.issue = ?"
            " ORDER BY edit.created, edit.id, change.id"
        )
        texts = _Texts()
        for group, author, created, field, *values in self._index.rows(query, (_int(issue_id),)):
            old, new, old_id, new_id = map(texts, values)
            yield Change(str(group), self._at(created), author, field, old, new, old_id, new_id)

    def links(self) -> Iterator[IssueLink]:
        """Between issues that are both there. A sub-task has a parent instead, and an issue of
        an epic has it as the value of the field for it, when Jira has that field."""
        elsewhere = set(self._styled(_SUBTASK_STYLE))
        if self._epic_names:
            elsewhere.update(self._styled(_EPIC_STYLE))
        query = (
            "SELECT source, target, type FROM link WHERE source IN (SELECT id FROM issue)"
            " AND target IN (SELECT id FROM issue) ORDER BY link.id"
        )
        for source, target, kind in self._index.rows(query):
            if kind in elsewhere:
                continue
            row = self._link_types.get(kind or "", {})
            name = row.get("linkname") or kind or ""
            yield IssueLink(
                str(source),
                str(target),
                name,
                outward=row.get("outward") or name,
                inward=row.get("inward") or name,
            )

    def remote_links(self, issue_id: str) -> Iterator[RemoteLink]:
        query = (
            "SELECT id, url, title, relation, application FROM remote WHERE issue = ? ORDER BY id"
        )
        for key, *rest in self._index.rows(query, (_int(issue_id),)):
            yield RemoteLink(str(key), *rest)

    def attachments(self, issue_id: str) -> Iterator[Attachment]:
        query = (
            "SELECT id, name, media, size, created, author, note, path FROM attachment"
            " WHERE issue = ? ORDER BY created, id"
        )
        for key, name, media, size, created, author, note, path in self._index.rows(
            query, (_int(issue_id),)
        ):
            yield Attachment(
                id=str(key),
                name=name,
                version=1,
                media_type=media,
                size=size,
                at=self._at(created),
                by=author,
                note=note,
                present=path is not None,
            )

    def open_attachment(self, attachment_id: str) -> IO[bytes]:
        """``FileNotFoundError`` when the backup does not have it, ``Damaged`` when it cannot
        be read."""
        query = "SELECT apart, path FROM attachment WHERE id = ?"
        found = self._index.one(query, (_int(attachment_id),))
        if found is None or found[1] is None:
            raise FileNotFoundError(attachment_id)
        apart, path = found
        if not apart:
            return self._archive.open(path)
        if self._apart is None:
            raise Damaged("The attachments are not there")
        return self._apart[1].open(path)

    # --- What the apps left, for the analyser: names and rules, nothing of an issue ---

    def apps(self) -> Iterator[tuple[str, str, str | None]]:
        """Key, name and version of what is installed, that of Jira itself included."""
        for _, row in self._items("PluginVersion"):
            if row.get("key"):
                yield row["key"], row.get("name") or row["key"], row.get("version") or None

    def automation_rules(self) -> Iterator[dict[str, Any]]:
        """The rules of Automation for Jira, with their parts as the app writes them (``value``
        is JSON whose shape is its own)."""
        parts: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for key, row in self._items(_RULE_PART):
            parts[row.get("RULE_CONFIG_ID") or ""].append(
                {
                    "id": key,
                    "parent": row.get("PARENT_ID") or row.get("PARENT_CB_ID") or None,
                    "component": row.get("COMPONENT"),
                    "type": row.get("TYPE"),
                    "value": row.get("VALUE"),
                }
            )
        projects: dict[str, list[str]] = defaultdict(list)
        for _, row in self._items(_RULE_PROJECT):
            if row.get("PROJECT_ID"):
                projects[row.get("RULE_CONFIG_ID") or ""].append(row["PROJECT_ID"])
        for key, row in self._items(_RULE):
            yield {
                "id": key,
                "name": row.get("NAME") or key,
                "description": row.get("DESCRIPTION") or None,
                "state": row.get("STATE"),
                "project_ids": projects[key],
                "components": parts[key],
            }

    def scripts(self) -> Iterator[dict[str, Any]]:
        """The scripts of ScriptRunner: ``place`` ("workflow", "settings", "field"), ``name``, and
        ``content`` as it is written there."""
        for name, descriptor in self._descriptors.items():
            for transition, rule in descriptor.scripts:
                yield {
                    "place": "workflow",
                    "name": name,
                    "transition_id": transition,
                    "kind": rule["kind"],
                    "class": rule["class"],
                    "content": rule["args"],
                }
        for key, row in self._items(_SCRIPT_SETTINGS):
            yield from _script_settings(row.get("KEY") or key, row.get("SETTING"))
        query = "SELECT key, value FROM property JOIN property_value USING (id) ORDER BY id"
        for key, value in self._index.rows(query):
            if key.startswith(_SCRIPTRUNNER):
                yield from _script_settings(key, value)
        for number, row in self._fields.items():
            if (row.get("customfieldtypekey") or "").startswith(_SCRIPTRUNNER):
                yield {
                    "place": "field",
                    "name": row.get("name") or str(number),
                    "field_id": f"{_CUSTOM}{number}",
                    "class": row["customfieldtypekey"],
                    "content": None,
                }

    # --- What is not carried ---

    def lost(self) -> Iterator[Lost]:
        query = "SELECT code, subject, detail, severity FROM lost ORDER BY rowid"
        for code, subject, detail, severity in self._index.rows(query):
            yield Lost(code, subject, json.loads(detail), severity)


def _same(value: Any, _: _Texts) -> Any:
    return value


def _component(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "project": row.get("project"),
        "description": row.get("description") or None,
        "lead": _key(row.get("lead")),
        "archived": row.get("archived") in ("Y", "true"),
        "deleted": row.get("deleted") in ("Y", "true"),
    }


def _column_name(name: str) -> str:
    """``gh.kanplan.column@name=gh.workflow.preset.backlog`` is "Backlog"."""
    if not name.startswith("gh."):
        return name
    last = name.rpartition("=")[2].rpartition(".")[2]
    return _COLUMN_NAMES.get(last, last)


def _script_settings(key: str, value: str | None) -> Iterator[dict[str, Any]]:
    """What ScriptRunner keeps under one key: often a list, one item for each script."""
    found = _json(value)
    entries = found if isinstance(found, list) else [found]
    named = [entry for entry in entries if isinstance(entry, dict)]
    if not named:
        if value:
            yield {"place": "settings", "name": key, "key": key, "class": None, "content": value}
        return
    for entry in named:
        name = entry.get("FIELD_NOTES") or entry.get("name") or entry.get("id") or key
        yield {
            "place": "settings",
            "name": str(name),
            "key": key,
            "class": entry.get("@class"),
            "content": entry,
        }


# --- After the rows are in --------------------------------------------------


@dataclass(frozen=True, slots=True)
class _StatusRule:
    """Who reads the issues in a status, or their sub-tasks, as a workflow says it. Without a
    status it is for all that follow a workflow nobody can read: it might say it."""

    # None: nobody can tell which one.
    workflow: str | None
    status: str | None
    subtasks: bool
    holders: tuple[Holder, ...]

    @property
    def id(self) -> str:
        parent = "parent-" if self.subtasks else ""
        if self.status is None:
            return f"{parent}workflow-{self.workflow or 'unknown'}"
        return f"{parent}status-{self.status}-{self.workflow}"


# The name of the workflow an issue follows: what it says of itself, or the scheme of its
# project. NULL when neither can be told.
_FOLLOWED = (
    "CASE WHEN issue.entry IS NOT NULL"
    " THEN (SELECT workflow FROM entry WHERE entry.id = issue.entry)"
    " ELSE (SELECT workflow FROM follows WHERE follows.project = issue.project"
    "  AND follows.type = coalesce(issue.type, '')) END"
)


class _Settling:
    """What can be said only once everything is read: whose zone, whose levels, what is lost."""

    def __init__(self, index: Index, reader: JiraReader, loader: _Loader) -> None:
        self.index = index
        self.reader = reader
        self.loader = loader
        # The workflows that might say who browses, for all that can be read of them.
        self.unread: set[str] = set()
        # The same few groups are asked for each level.
        self._members = functools.lru_cache(maxsize=32)(reader._members)

    def lose(self, code: str, subject: str, severity: str = "changed", **detail: Any) -> None:
        self.index.add("lost", (code, subject, json.dumps(detail), severity))

    def run(self, timezone: str | None) -> None:
        index = self.index
        index.set("base_url", (_property(index, "jira.baseurl") or "").rstrip("/") or None)
        index.set("version", _property(index, "jira.version"))
        self.zone(timezone)
        self.loader.finish()
        self.measure()
        last = index.one(
            "SELECT max(at) FROM (SELECT max(updated) AS at FROM issue UNION ALL"
            " SELECT max(updated) FROM comment UNION ALL SELECT max(created) FROM edit)"
        )
        index.set("last", last[0] if last else None)
        self.people()
        self.archived()
        self.workflows()
        self.levels()
        self.holders()
        self.files()
        self.orphans()
        self.fields()
        self.extensions()
        self.rest()

    def measure(self) -> None:
        """Refuses what is small in the file and has no end once one thing meets another."""
        reader, one = self.reader, self.index.one
        counted = " UNION ALL ".join(
            f"SELECT max(n) AS n FROM (SELECT count(*) AS n FROM {table} GROUP BY {column})"
            for table, column in _OF_AN_ISSUE
        )
        most = one(f"SELECT max(n) FROM ({counted})")[0] or 0
        pairs = one("SELECT count(*) FROM (SELECT DISTINCT project, type FROM issue)")[0]
        types = pairs + sum(len(reader._types_of(project)) for project in reader._projects)
        groups = sum(map(len, reader._application_groups.values()))
        named = one(
            "SELECT count(*) FROM item WHERE kind IN ('SchemePermissions', 'SchemeIssueSecurities')"
            " AND json_extract(data, '$.type') = 'applicationRole'"
        )[0]
        keys = max(map(len, reader._old_project_keys.values()), default=0)
        if (
            most > _MOST_ROWS
            or max(types, groups * named) > _MOST_PAIRS
            or keys > _MOST_OLD_KEYS
            or len(reader._directories) > _MOST_DIRECTORIES
            or len(reader._link_types) > _MOST_LINK_TYPES
            or self._nested_too_much()
        ):
            raise _too_much()

    def _nested_too_much(self) -> bool:
        """Whether groups in groups name many more people than the backup does: one inside the
        other, each has those of all the ones below."""
        nested = list(self.reader._nested)
        if not nested:
            return False
        marks = ",".join("?" * len(nested))
        most = _MOST_ROWS + _NESTED_TIMES * self.index.one("SELECT count(*) FROM member")[0]
        query = (
            "WITH RECURSIVE inside (directory, root, name) AS ("
            f" SELECT DISTINCT directory, parent, parent FROM member WHERE directory IN ({marks})"
            " UNION SELECT inside.directory, root, child FROM inside CROSS JOIN member"
            "  ON parent = inside.name AND member.directory = inside.directory AND nested)"
            " SELECT count(*) FROM (SELECT 1 FROM inside CROSS JOIN member"
            "  ON parent = inside.name AND member.directory = inside.directory LIMIT ?)"
        )
        return self.index.one(query, (*nested, most + 1))[0] > most

    def zone(self, wanted: str | None) -> None:
        name, known = (wanted, True) if wanted else _zone(self.index)
        self.index.set("zone", name)
        if not known:
            self.lose("time.zone_assumed", "site", zone=name)

    def people(self) -> None:
        """Whose account counts: that of the first directory that has them."""
        reader, index = self.reader, self.index
        for directory, row in reader._directories:
            sure = row.get("active") in ("1", "true")
            index.run(
                "INSERT OR IGNORE INTO chosen SELECT name, directory, ? FROM account"
                " WHERE directory = ?",
                (int(sure), directory),
            )
            if not sure:
                self.lose("directory.active_unknown", f"directory:{directory}")
        count = index.one(
            "SELECT count(*) FROM account WHERE CAST(directory AS TEXT) NOT IN"
            " (SELECT id FROM item WHERE kind = 'Directory')"
        )[0]
        if count:
            self.lose("directory.unknown", "site", count=count)
        places = [_int(row.get("position")) for _, row in reader._directories]
        if None in places or len(set(places)) < len(places):
            # Which comes first is not said: who is in more than one is in none.
            marks = ",".join("?" * len(places))
            count = index.run(
                "UPDATE chosen SET sure = 0 WHERE name IN (SELECT name FROM account"
                f" WHERE directory IN ({marks}) GROUP BY name HAVING count(*) > 1)",
                [directory for directory, _ in reader._directories],
            )
            if count:
                self.lose("directory.order_unknown", "site", count=count)
        # An account without a key: its name could be the key of somebody else, who left.
        count = index.run(
            "INSERT OR IGNORE INTO person SELECT DISTINCT 'account:' || name, name FROM account"
            " WHERE name NOT IN (SELECT name FROM person)"
        )
        if count:
            self.lose("person.no_key", "site", count=count)
        count = index.one(
            "SELECT count(*) FROM member JOIN chosen ON chosen.name = member.child"
            " WHERE NOT nested AND chosen.directory != member.directory"
        )[0]
        if count:
            self.lose("group.member_not_used", "site", count=count)
        query = "SELECT directory, count(*) FROM member WHERE nested GROUP BY directory"
        for directory, count in list(index.rows(query)):
            said = reader._nesting.get(directory, False)
            if directory not in reader._nested:
                unknown = said is None and index.get("nested_groups") is None
                code = "group.nested_unknown" if unknown else "group.nested_off"
            elif said is None:
                code = "group.nested_assumed"
            else:
                continue
            self.lose(code, f"directory:{directory}", count=count)

    def archived(self) -> None:
        """An archived project is archived issue by issue in the newer versions, and has only a
        mark of its own in the older ones."""
        query = "SELECT DISTINCT entity_id FROM property WHERE key = 'jira.archiving.projects'"
        projects = [row[0] for row in self.index.rows(query) if row[0]]
        self.index.set("archived_projects", projects)
        for project in projects:
            self.index.run("UPDATE issue SET archived = 1 WHERE project = ?", (_int(project),))

    def workflows(self) -> None:
        reader = self.reader
        parsed = reader._descriptors
        for key, row in reader._items("Workflow"):
            if row.get("name") not in parsed:
                self.lose("workflow.broken", f"workflow:{key}", "missing", name=row.get("name"))
        for name, descriptor in parsed.items():
            subject = f"workflow:{name}"
            for reason, count in Counter(reason for reason, _ in descriptor.problems).items():
                self.lose(f"workflow.{reason}", subject, "missing", count=count)
            if descriptor.permissions:
                self.lose("workflow.status_permissions", subject, statuses=descriptor.permissions)
        self._follow()
        # What the issues say they follow, and what their projects would have them follow.
        used = {
            workflow
            for (workflow,) in self.index.rows(f"SELECT DISTINCT {_FOLLOWED} FROM issue")
            if workflow is not None
        }
        used |= {
            reader._workflow_of(project, kind)
            for project in reader._projects
            for kind in reader._types_of(project)
        }
        used |= {
            reader._workflow_of(str(project), kind or "")
            for project, kind in self.index.rows("SELECT DISTINCT project, type FROM issue")
        }
        for name in sorted(used - set(parsed)):
            if name == BUILT_IN:
                self.index.set("built_in", True)
                self.lose("workflow.built_in", f"workflow:{name}")
            else:
                self.lose("workflow.missing", f"workflow:{name}", "missing")
        known = {BUILT_IN} - set(parsed) - set(reader._broken_descriptors)
        self.unread = {name for name in used - known if self._may_restrict(name, parsed.get(name))}

    def _may_restrict(self, name: str, descriptor: Descriptor | None) -> bool:
        """Whether a workflow might say who browses in a way that was not read."""
        if descriptor is not None:
            return any(reason == "browse_unplaced" for reason, _ in descriptor.problems)
        text = self.reader._broken_descriptors.get(name)
        if text is None or self.loader.cut["Workflow"]:
            return True
        # Broken as it is, it has not the word, nor a way to write it that hides it.
        return "browse" in text.lower() or "&#" in text

    # --- Levels made here ---

    def levels(self) -> None:
        """Gives each issue the level that says who reads it, when that of Jira does not say
        all of it, and lists the levels of each project that its issues have."""
        rules = self._status_rules()
        self._mark(rules)
        self.index.script("DROP TABLE follows")
        query = (
            "SELECT project, level, archived, rules, count(*) FROM issue"
            " LEFT JOIN restricted ON restricted.issue = issue.id"
            " WHERE level IS NOT NULL OR archived OR rules IS NOT NULL GROUP BY 1, 2, 3, 4"
        )
        self.index.script(
            "CREATE TABLE given (project INTEGER, level TEXT, archived INTEGER, rules TEXT,"
            " made TEXT)"
        )
        counts: Counter[tuple[str, int, str]] = Counter()
        for project, level, archived, numbers, count in list(self.index.rows(query)):
            these = [rules[number] for number in map(int, numbers.split(","))] if numbers else []
            made, name, holders = self._level(str(project), level, bool(archived), these)
            self.index.add("level", (project, made, name, holders))
            if made != level:
                self.index.add("given", (project, level, archived, numbers, made))
            if archived:
                counts["issue.archived", project, ""] += count
            if level is not None and level not in self.reader._levels:
                counts["security.level_missing", project, level] += count
            for rule in these:
                code = "browse_by_status" if rule.status is not None else "browse_unknown"
                counts[f"workflow.{code}", project, rule.id] += count
        # All at once: one by one, each would look at all the issues of its project.
        self.index.script("CREATE INDEX given_all ON given (project, level, archived, rules)")
        self.index.run(
            "UPDATE issue SET level = coalesce((SELECT made FROM given WHERE"
            " given.project = issue.project AND given.level IS issue.level"
            " AND given.archived = issue.archived AND given.rules IS"
            " (SELECT rules FROM restricted WHERE issue = issue.id)), level)"
            " WHERE archived OR id IN (SELECT issue FROM restricted)"
        )
        self.index.script("DROP TABLE given; DROP TABLE restricted")
        by_id = {rule.id: rule for rule in rules}
        for (code, project, what), count in counts.items():
            detail: dict[str, Any] = {"count": count}
            if code == "security.level_missing":
                detail["level"] = what
            elif rule := by_id.get(what):
                # Jira asks again at each change of status; here it stays what it is today.
                detail |= {"workflow": rule.workflow, "subtasks": rule.subtasks}
                if rule.status is not None:
                    detail |= {"status": self._status_names.get(rule.status), "fixed_list": True}
            self.lose(code, f"project:{project}", **detail)

    def _mark(self, rules: list[_StatusRule]) -> None:
        """Notes which rules are for each issue, in one pass whatever their number."""
        self.index.script(
            "CREATE TABLE rule (number INTEGER PRIMARY KEY, workflow TEXT, status TEXT,"
            " subtasks INTEGER);"
            "CREATE TABLE marked (issue INTEGER, number INTEGER, PRIMARY KEY (issue, number))"
            " WITHOUT ROWID;"
            "CREATE TABLE restricted (issue INTEGER PRIMARY KEY, rules TEXT) WITHOUT ROWID"
        )
        for number, rule in enumerate(rules):
            self.index.add("rule", (number, rule.workflow, rule.status, int(rule.subtasks)))
        self.index.script("CREATE INDEX rule_of ON rule (workflow, status, subtasks)")
        if rules:
            types = list(self.reader._styled(_SUBTASK_STYLE))
            parents = f"link.type IN ({','.join('?' * len(types))})"
            followed = f"SELECT id, status, {_FOLLOWED} AS workflow FROM issue"
            self.index.script(f"CREATE TABLE followed AS {followed}")
            self.index.script("CREATE UNIQUE INDEX followed_id ON followed (id)")
            for status in ("rule.status = followed.status", "rule.status IS NULL"):
                of_it = f"JOIN rule ON rule.workflow IS followed.workflow AND {status}"
                self.index.run(
                    f"INSERT INTO marked SELECT followed.id, number FROM followed {of_it}"
                    " AND NOT subtasks"
                )
                self.index.run(
                    "INSERT OR IGNORE INTO marked SELECT link.target, number FROM link"
                    f" JOIN followed ON followed.id = link.source {of_it} AND subtasks"
                    f" WHERE {parents}",
                    types,
                )
            self.index.script("DROP TABLE followed")
            self.index.run(
                "INSERT INTO restricted SELECT issue, group_concat(number) FROM"
                " (SELECT issue, number FROM marked ORDER BY issue, number) GROUP BY issue"
            )
        self.index.script("DROP TABLE marked; DROP TABLE rule")

    def _status_rules(self) -> list[_StatusRule]:
        """The statuses whose workflow says who browses, for the issue and for its sub-tasks,
        and the workflows that might."""
        rules = [
            _StatusRule(name, status, subtasks, self._said(named))
            for name, descriptor in self.reader._descriptors.items()
            for subtasks, said in (
                (False, descriptor.browse),
                (True, descriptor.browse_subtasks),
            )
            for status, named in said.items()
        ]
        unread: list[str | None] = sorted(self.unread)
        if rules or unread:
            # One of those is what an issue follows that does not say which.
            unread.append(None)
        return rules + [
            _StatusRule(name, None, subtasks, _NOBODY)
            for name in unread
            for subtasks in (False, True)
        ]

    def _said(self, named: Named) -> tuple[Holder, ...]:
        found: dict[Holder, None] = {}
        for kind, value in named:
            if kind == "group" and not value:
                # In a scheme it is anyone; here it is a mistake of who wrote it.
                continue
            for holder in self.reader._holders(kind, value):
                found[holder] = None
        return tuple(holder for holder in found if holder != _NOBODY[0]) or _NOBODY

    def _follow(self) -> None:
        """Which workflow the issues of a project follow, by type, when they do not say it."""
        self.index.script(
            "CREATE TABLE follows (project INTEGER, type TEXT, workflow TEXT,"
            " PRIMARY KEY (project, type)) WITHOUT ROWID"
        )
        pairs = "SELECT DISTINCT project, coalesce(type, '') FROM issue"
        for project, kind in list(self.index.rows(pairs)):
            workflow = self.reader._workflow_said(str(project), kind)
            self.index.add("follows", (project, kind, workflow))

    def _level(
        self, project: str, level: str | None, archived: bool, rules: list[_StatusRule]
    ) -> tuple[str, str, str]:
        """The id, the name and the holders of the level that says all that keeps an issue."""
        parts: list[tuple[str, str, tuple[Holder, ...]]] = []
        if archived:
            parts.append(("archived", "Archived", self._archive_readers(project)))
        for rule in rules:
            if rule.status is None:
                name = "Parent of unknown workflow" if rule.subtasks else "Unknown workflow"
            else:
                status = self._status_names.get(rule.status, rule.status)
                name = f"{'Parent in' if rule.subtasks else 'In'} {status}"
            parts.append((rule.id, name, rule.holders))
        if level is not None:
            known = self.reader._levels.get(level) or SecurityLevel(level, level, ())
            parts.append((level, known.name, known.holders))
        ids, names, sets = zip(*parts, strict=True)
        holders = functools.reduce(functools.partial(self._both, project), sets) or _NOBODY
        kept = json.dumps([(holder.kind.value, holder.value) for holder in holders])
        return ":".join(ids), " + ".join(names), kept

    @cached_property
    def _status_names(self) -> dict[str, str]:
        return {status.id: status.name for status in self.reader.statuses()}

    def _archive_readers(self, project: str) -> tuple[Holder, ...]:
        """Who browses the archive: those the project lets, and those the site does. An
        administrator does too, and is left out: whoever has the permission has it by name."""
        found = {
            grant.holder: None
            for grant in self.reader._grants(project)
            if grant.permission == _BROWSE_ARCHIVE
        }
        return tuple(found | self._site_archive_readers) or _NOBODY

    @cached_property
    def _site_archive_readers(self) -> dict[Holder, None]:
        return {
            self.reader._group(row["group_id"]): None
            for _, row in self.reader._items("GlobalPermissionEntry")
            if row.get("permission") == _BROWSE_ARCHIVE and row.get("group_id")
        }

    def _both(
        self, project: str, one: tuple[Holder, ...], other: tuple[Holder, ...]
    ) -> tuple[Holder, ...]:
        """Who is among both. Said again as one list, it may have to leave somebody out: never
        does it let somebody in who is not in the two."""
        for first, second in ((one, other), (other, one)):
            if Holder(HolderKind.ANONYMOUS) in first:
                return second
        anyone = Holder(HolderKind.LOGGED_IN)
        for first, second in ((one, other), (other, one)):
            if anyone in first:
                return second
        there = frozenset(other)
        both = {holder: None for holder in one if holder in there and holder != _NOBODY[0]}
        # Who is on both sides by a different name: only people and groups are known now.
        mine, theirs = self._keys(project, one), self._keys(project, other)
        already = self._keys(project, tuple(both))
        for key in sorted((mine & theirs) - already):
            both[Holder(HolderKind.USER, key)] = None
        return tuple(both) or _NOBODY

    def _keys(self, project: str, holders: Iterable[Holder]) -> set[str]:
        keys: set[str] = set()
        for holder in holders:
            match holder.kind:
                case HolderKind.USER:
                    keys.add(holder.value)
                case HolderKind.GROUP:
                    keys |= self._members(holder.value)
                case HolderKind.PROJECT_LEAD:
                    keys.update(filter(None, [self.reader._projects.get(project, {}).get("lead")]))
                case HolderKind.PROJECT_ROLE:
                    actors = self.reader._actors.get(project, ())
                    keys |= self._keys(
                        project, [actor.holder for actor in actors if actor.role_id == holder.value]
                    )
        return keys

    # --- Who is named and not known ---

    def holders(self) -> None:
        reader = self.reader
        unknown: Counter[tuple[str, str, str]] = Counter()
        named: set[str] = set(reader.entrance())
        people: set[str] = set()
        if not named:
            self.lose("application.access_unknown", "site")
        for project in reader._projects:
            if self.reader._scheme("PermissionScheme", project) is None:
                two = reader._has_scheme("PermissionScheme", project)
                self.lose("permission.no_scheme", f"project:{project}", two_schemes=two)
            elif not reader._grants(project):
                self.lose("permission.scheme_empty", f"project:{project}")
        for level in reader._levels.values():
            if not level.holders:
                self.lose("security.level_empty", f"security_level:{level.id}", name=level.name)
        for _, row in reader._items("GlobalPermissionEntry"):
            if row.get("permission") == _BROWSE_ARCHIVE and not row.get("group_id"):
                unknown["permission.unknown_holder", "global_permissions", "group"] += 1
        for kind, subject, code in (
            ("SchemePermissions", "permission_scheme", "permission.unknown_holder"),
            ("SchemeIssueSecurities", "security_scheme", "security.unknown_holder"),
        ):
            for _, row in reader._items(kind):
                found = reader._holders(row.get("type"), row.get("parameter"))
                named |= {holder.value for holder in found if holder.kind is HolderKind.GROUP}
                people |= {holder.value for holder in found if holder.kind is HolderKind.USER}
                if found == _NOBODY:
                    scheme = f"{subject}:{row.get('scheme')}"
                    unknown[code, scheme, row.get("type") or ""] += 1
        for project, actors in reader._actors.items():
            for actor in actors:
                if actor.holder.kind is HolderKind.GROUP:
                    named.add(actor.holder.value)
                elif actor.holder.kind is HolderKind.USER:
                    people.add(actor.holder.value)
                elif actor.holder.kind is HolderKind.UNKNOWN:
                    unknown["role.unknown_actor", f"project:{project}", actor.role_name] += 1
        for table in ("comment", "worklog"):
            for (group,) in self.index.rows(f"SELECT DISTINCT grp FROM {table} WHERE grp NOT NULL"):
                named.add(reader._group(group).value)
            query = f"SELECT grp, role, count(*) FROM {table} WHERE role NOT NULL GROUP BY 1, 2"
            for group, role, count in self.index.rows(query):
                if reader._visible(group, role) == _NOBODY[0]:
                    unknown[f"{table}.unknown_holder", "site", "projectrole"] += count
        for (code, subject, kind), count in unknown.items():
            self.lose(code, subject, type=kind, count=count)
        for _, row in reader._items("SharePermissions"):
            if row.get("entityType") == "SearchRequest" and reader._shared_with(row) == _NOBODY:
                self.lose(
                    "filter.share_not_carried",
                    f"filter:{row.get('entityId')}",
                    type=row.get("type"),
                )
        gone = [
            key
            for key in sorted(people)
            if self.index.one("SELECT 1 FROM person WHERE key = ?", (key,)) is None
        ]
        if gone:
            self.lose("person.unknown", "site", count=len(gone), keys=gone[:_SHOWN])
        missing = sorted(name for name in named if name.lower() not in reader._group_names)
        self.index.set("unknown_groups", missing)
        for name in missing:
            self.lose("group.unknown", f"group:{name}")
        internal = self.index.one(
            "SELECT count(*) FROM internal WHERE comment IN (SELECT id FROM comment)"
        )
        if internal[0]:
            team = reader._agents.kind is HolderKind.PROJECT_ROLE
            self.lose("comment.internal", "site", count=internal[0], kept_for_team=team)

    # --- Files ---

    def files(self) -> None:
        """Finds the file of each attachment. It is in the folder of its issue, under the key
        the project had at first; one left in another folder is taken only when its size is
        right, as it could be of another Jira."""
        reader = self.reader
        self.index.flush()
        for apart, archive in enumerate((reader._archive, reader._apart and reader._apart[1])):
            if archive is None:
                continue
            for path, size in archive.paths():
                match = _STORED.fullmatch(path)
                if match is not None and (attachment := _int(match[2])) is not None:
                    self.index.add("stored", (attachment, match[1], apart, path, size))
        self.index.script(
            "CREATE INDEX stored_id ON stored (id);"
            "CREATE TABLE folder (project INTEGER PRIMARY KEY, first TEXT, now TEXT);"
            "CREATE TABLE expected (id INTEGER PRIMARY KEY, folder TEXT)"
        )
        for project, row in reader._projects.items():
            now = row.get("key") or project
            self.index.add("folder", (_int(project), row.get("originalkey") or now, now))
        self.index.run(
            "INSERT INTO expected SELECT attachment.id, first || '-' || number FROM attachment"
            " JOIN issue ON issue.id = attachment.issue JOIN folder USING (project)"
        )
        self.index.run(
            "UPDATE attachment SET (apart, path) = (SELECT stored.apart, stored.path"
            " FROM stored LEFT JOIN expected ON expected.id = stored.id"
            " WHERE stored.id = attachment.id"
            " AND (stored.folder = expected.folder OR stored.size = attachment.size)"
            " ORDER BY stored.folder IS NOT expected.folder, stored.apart, stored.path LIMIT 1)"
        )
        # What is there is as large as the archive says, whatever is written of it.
        self.index.run(
            "UPDATE attachment SET size = (SELECT size FROM stored WHERE stored.id = attachment.id"
            " AND stored.apart = attachment.apart AND stored.path = attachment.path)"
            " WHERE path IS NOT NULL"
        )
        missing = (
            "FROM attachment JOIN issue ON issue.id = attachment.issue JOIN folder USING (project)"
        )
        count = self.index.one(f"SELECT count(*) {missing} WHERE path IS NULL")[0]
        if count and self.index.one("SELECT 1 FROM stored LIMIT 1") is None:
            # Nobody gave the folder: said once, not for each.
            self.lose("attachment.none_given", "site", "missing", count=count)
        elif count:
            self.index.run(
                "INSERT INTO lost SELECT 'attachment.missing', 'attachment:' || attachment.id,"
                f" json_object('issue', now || '-' || number), 'missing' {missing}"
                " WHERE path IS NULL ORDER BY attachment.id"
            )
        self.index.script("DROP TABLE folder; DROP TABLE expected; DROP TABLE stored")

    # --- The rest ---

    def orphans(self) -> None:
        """Rows of an issue that is not in the file."""
        for table in ("comment", "worklog", "edit", "value", "label", "attachment", "remote"):
            query = f"SELECT count(*) FROM {table} WHERE issue NOT IN (SELECT id FROM issue)"
            count = self.index.one(query)[0]
            if count:
                self.lose("row.no_issue", f"table:{table}", "missing", count=count)
        count = self.index.one(
            "SELECT count(*) FROM change WHERE edit NOT IN (SELECT id FROM edit)"
        )[0]
        if count:
            self.lose("row.no_issue", "table:change", "missing", count=count)
        count = self.index.one(
            "SELECT count(*) FROM link WHERE source NOT IN (SELECT id FROM issue)"
            " OR target NOT IN (SELECT id FROM issue)"
        )[0]
        if count:
            self.lose("row.no_issue", "table:link", "missing", count=count)
        query = (
            "SELECT project, count(*) FROM issue WHERE CAST(project AS TEXT) NOT IN"
            " (SELECT id FROM item WHERE kind = 'Project') GROUP BY project"
        )
        for project, count in self.index.rows(query):
            self.lose("issue.no_project", f"project:{project}", "missing", count=count)

    def fields(self) -> None:
        reader = self.reader
        query = (
            "SELECT field, count(*) FROM value WHERE issue IN (SELECT id FROM issue) GROUP BY field"
        )
        counts = dict(self.index.rows(query))
        for number, count in counts.items():
            if number not in reader._fields:
                self.lose("field.missing", f"field:{_CUSTOM}{number}", "missing", values=count)
        known = {_RANK, _EPIC_LINK, _PARENT_LINK}
        for number, row in reader._fields.items():
            kind = row.get("customfieldtypekey") or ""
            subject = f"field:{_CUSTOM}{number}"
            if kind.startswith(_SCRIPTRUNNER):
                self.lose("field.computed", subject, "missing", name=row.get("name"), type=kind)
            elif not kind.startswith((_TYPES, _AGILE)) and kind not in known and number in counts:
                # Its values are there as they are stored, which may not be as they are shown.
                self.lose(
                    "field.of_app", subject, name=row.get("name"), type=kind, values=counts[number]
                )
        options = {key for key, _ in reader._items("CustomFieldOption")}
        selects = [
            n for n, row in reader._fields.items() if row.get("customfieldtypekey") in _SELECTS
        ]
        self.index.script("CREATE TABLE chosen_from (field INTEGER PRIMARY KEY)")
        for number in selects:
            self.index.add("chosen_from", (number,))
        # One pass for all of them: the values are many.
        query = (
            "SELECT field, text, count(*) FROM value"
            " WHERE field IN (SELECT field FROM chosen_from) GROUP BY field, text"
        )
        gone: Counter[int] = Counter()
        for number, option, count in self.index.rows(query):
            if _unpack(option) not in options:
                gone[number] += count
        self.index.script("DROP TABLE chosen_from")
        for number in selects:
            if gone[number]:
                self.lose("field.option_missing", f"field:{_CUSTOM}{number}", values=gone[number])

    def extensions(self) -> None:
        """What the apps add: names, and where they are, for somebody to look at them."""
        reader = self.reader
        for rule in reader.automation_rules():
            self.lose(
                "automation.rule",
                f"automation:{rule['id']}",
                "missing",
                name=rule["name"],
                state=rule["state"],
                project_ids=rule["project_ids"],
                components=sorted({part["type"] for part in rule["components"] if part["type"]}),
            )
        places: dict[tuple[str, str], list[str]] = defaultdict(list)
        for script in reader.scripts():
            if script["place"] == "workflow":
                places["workflow", script["name"]].append(script["transition_id"])
            elif script["place"] == "settings":
                places["settings", script["key"]].append(script["name"])
        for (place, name), found in places.items():
            subject = f"workflow:{name}" if place == "workflow" else f"scriptrunner:{name}"
            shown = "transitions" if place == "workflow" else "names"
            self.lose(
                f"script.{place}", subject, "missing", count=len(found), **{shown: found[:_SHOWN]}
            )

    def rest(self) -> None:
        loader = self.loader
        for name, count in sorted(loader.rows.items()):
            read = name in _TABLES or name in _ITEMS or name in loader.takes
            # Of the properties of an issue only two are read: the others are left in the count.
            if count <= 0 or (read and name != "EntityProperty"):
                continue
            if name in ("DraftWorkflow", "DraftWorkflowScheme", "DraftWorkflowSchemeEntity"):
                self.lose("workflow.draft", f"table:{name}", "missing", rows=count)
                continue
            app = _APPS.get(name[:9]) if name.startswith("AO_") else None
            code = "table.internal" if name in _INTERNAL else "table.not_read"
            detail = {"rows": count} | ({"app": app} if app else {})
            self.lose(code, f"table:{name}", "missing", **detail)
        for (code, table), count in sorted(loader.unsaid.items()):
            self.lose(code, f"table:{table}", count=count)
        for name, count in sorted(loader.broken.items()):
            self.lose("row.broken", f"table:{name}", "missing", rows=count)
        for name, count in sorted(loader.cut.items()):
            self.lose("text.cut", f"table:{name}", rows=count)
        skipped = Counter(issue.reason for issue in self.reader._archive.skipped())
        for reason, count in skipped.items():
            self.lose("file.skipped", "archive", "missing", reason=reason, count=count)


# --- Opening ----------------------------------------------------------------


def open_backup(
    source: Source,
    index_dir: str | os.PathLike[str],
    limits: Limits = LIMITS,
    attachments: Source | None = None,
    *,
    progress: Progress | None = None,
    timezone: str | None = None,
    nested_groups: bool | None = None,
) -> JiraReader:
    """The backup of a Jira. ``ArchiveRejected`` when it is not one.

    ``attachments`` is the folder ``data/attachments`` of the server, or a ZIP of it, when it is
    not in ``source``. ``timezone`` is that of the server, for when the backup does not say it.
    ``nested_groups``: whether who is in a group of a group is in the outer one too, for the
    directories of which the backup does not say it. None: nobody knows, and they are not. Only
    somebody who knows that server can say True: it lets people in.
    An index of the same files that is complete in ``index_dir`` is used again. Blocking.
    """
    if timezone is not None and _zone_named(timezone) is None:
        raise ValueError(f"Not a time zone: {timezone}")
    identity = fingerprint(source)
    if attachments is not None:
        identity += fingerprint(attachments)
    apart: tuple[Index, Archive] | None = None
    archive: Archive | None = None
    index = Index.of(index_dir, "jira", _SCHEMA, f"{identity}\0{timezone or ''}\0{nested_groups}")
    try:
        archive = open_archive(source, index, limits)
        if attachments is not None:
            files = Index.of(index_dir, "jira-attachments", "", identity)
            try:
                apart = (files, open_archive(attachments, files, limits))
                if not files.complete:
                    files.finish()
            except BaseException:
                files.close()
                raise
        reader = JiraReader(index, archive, apart)
        if not index.complete:
            index.set("nested_groups", nested_groups)
            _load(index, archive, reader, progress, timezone)
            # What was asked while the index was filled may have changed since.
            reader = JiraReader(index, archive, apart)
        return reader
    except BaseException:
        if apart is not None:
            apart[1].close()
            apart[0].close()
        if archive is not None:
            archive.close()
        index.close()
        raise


def _load(
    index: Index,
    archive: Archive,
    reader: JiraReader,
    progress: Progress | None,
    timezone: str | None,
) -> None:
    entities = archive.find("entities.xml")
    if entities is None:
        raise ArchiveRejected(
            "atlassian_import.not_jira", "There is no entities.xml: this is not a backup of Jira"
        )
    tables = archive.find("activeobjects.xml")
    sizes = [archive.size(entities) or 0, archive.size(tables) or 0 if tables else 0]
    total = sum(sizes)
    loader = _Loader(index)

    def told(before: int) -> Progress | None:
        return (lambda read, _: progress(before + read, total)) if progress is not None else None

    with archive.open(entities) as stream:
        for element in elements(stream, skim=loader.skim, size=sizes[0], progress=told(0)):
            loader.entity(element)
    if not loader.rows["Project"] and not loader.rows["Issue"]:
        # An entities.xml of Confluence, or of another product with the same engine.
        raise ArchiveRejected(
            "atlassian_import.not_jira", "There is no project in it: this is not a backup of Jira"
        )
    if tables is not None:
        with archive.open(tables) as stream:
            rows = elements(
                stream, depth=2, skim=_skim_table, size=sizes[1], progress=told(sizes[0])
            )
            loader.tables(rows)
    index.script(_INDEXES)
    _Settling(index, reader, loader).run(timezone)
    index.finish()
