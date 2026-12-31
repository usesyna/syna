"""Reading an XML backup of Jira: who may read first of all, then what is in it."""

import io
import threading
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from syna.atlassian_import.archive import ArchiveRejected
from syna.atlassian_import.jira.backup import JiraReader, open_backup
from syna.atlassian_import.jira.workflow_xml import built_in, read_descriptor
from syna.atlassian_import.model import Holder, HolderKind, Issue, Lost, Project, Text

from .atlassian_jira_support import (
    AGILE,
    BUG,
    CONDITION,
    DONE,
    IN_PROGRESS,
    SUBTASK,
    TASK,
    TO_DO,
    Jira,
    Move,
    Rule,
    Site,
    after,
    descriptor,
    site,
)
from .documents import make_zip

NOBODY = Holder(HolderKind.UNKNOWN)
Read = Callable[..., JiraReader]


@pytest.fixture
def read(tmp_path: Path) -> Iterator[Read]:
    """Opens the backup of an invented Jira, each time in an index of its own."""
    opened: list[JiraReader] = []

    def open_it(jira: Jira, *, files: bool = True, **options) -> JiraReader:
        attachments = io.BytesIO(jira.attachments_zip()) if files and jira.files else None
        folder = tmp_path / f"index-{len(opened)}"
        opened.append(
            open_backup(io.BytesIO(jira.zip()), folder, attachments=attachments, **options)
        )
        return opened[-1]

    yield open_it
    for backup in opened:
        backup.close()


@pytest.fixture
def small(read: Read) -> tuple[Site, JiraReader]:
    found = site()
    return found, read(found.jira)


def user(key: str) -> Holder:
    return Holder(HolderKind.USER, key)


def group(name: str) -> Holder:
    return Holder(HolderKind.GROUP, name)


def project_of(backup: JiraReader, key: str) -> Project:
    return next(project for project in backup.projects() if project.key == key)


def issues_of(backup: JiraReader) -> dict[str, Issue]:
    return {issue.id: issue for project in backup.projects() for issue in backup.issues(project.id)}


def readers(backup: JiraReader, issue: Issue) -> tuple[Holder, ...]:
    """Who the level of an issue lets read it."""
    project = next(one for one in backup.projects() if one.id == issue.project_id)
    level = next(one for one in project.security_levels if one.id == issue.security_level_id)
    return level.holders


def lost(backup: JiraReader, code: str) -> list[Lost]:
    return [one for one in backup.lost() if one.code == code]


def browsers(project: Project) -> list[Holder]:
    return [one.holder for one in project.grants if one.permission == "BROWSE_PROJECTS"]


def only_people() -> Jira:
    """A Jira whose only project is there because every Jira has one."""
    jira = Jira()
    jira.project("APP")
    return jira


def two_people(**options) -> tuple[Jira, str, str, str]:
    """A Jira with Anna, Bruno and a project everybody browses."""
    jira = Jira(**options)
    anna, bruno = jira.user("anna"), jira.user("bruno")
    app = jira.project("APP", lead=anna)
    jira.permit(app, "BROWSE_PROJECTS", "applicationRole")
    return jira, anna, bruno, app


# --- Who may read: projects and roles ---


def test_holders_of_a_permission(read: Read) -> None:
    jira, anna, _, _ = two_people()
    jira.group("Developers", [anna])
    jira.application("jira-software", "Developers")
    role = jira.role("Reviewers")
    field = jira.custom_field("Tester", "userpicker")
    app = jira.project("NEW")
    for type, parameter in (
        ("group", None),
        ("group", "developers"),
        ("user", anna),
        ("projectrole", role),
        ("applicationRole", None),
        ("applicationRole", "jira-software"),
        ("reporter", None),
        ("assignee", None),
        ("lead", None),
        ("userCF", field),
        ("groupCF", field),
    ):
        jira.permit(app, "BROWSE_PROJECTS", type, parameter)

    assert browsers(project_of(read(jira), "NEW")) == [
        Holder(HolderKind.ANONYMOUS),
        # Written as the directory writes it, and once.
        group("Developers"),
        user(anna),
        Holder(HolderKind.PROJECT_ROLE, role),
        Holder(HolderKind.LOGGED_IN),
        Holder(HolderKind.REPORTER),
        Holder(HolderKind.ASSIGNEE),
        Holder(HolderKind.PROJECT_LEAD),
        Holder(HolderKind.USER_FIELD, field),
        Holder(HolderKind.GROUP_FIELD, field),
    ]


@pytest.mark.parametrize(
    ("type", "parameter"),
    [
        ("sd.customer.portal.only", None),
        ("user", None),
        ("projectrole", None),
        ("userCF", None),
        ("userCF", "assignee"),
        ("applicationRole", "jira-that-nobody-has"),
        ("reportercreate", None),
        ("", None),
    ],
)
def test_who_is_not_understood_grants_nobody(read: Read, type: str, parameter: str | None) -> None:
    jira = Jira()
    app = jira.project("APP")
    jira.permit(app, "BROWSE_PROJECTS", type, parameter)
    level = jira.level(app, "Odd", (type, parameter))
    issue = jira.issue(app, "Odd", level=level)

    backup = read(jira)
    assert browsers(project_of(backup, "APP")) == [NOBODY]
    assert readers(backup, issues_of(backup)[issue]) == (NOBODY,)
    assert lost(backup, "permission.unknown_holder")[0].detail == {"type": type, "count": 1}
    assert lost(backup, "security.unknown_holder")[0].detail == {"type": type, "count": 1}


def test_a_project_without_a_permission_scheme_grants_nothing(read: Read) -> None:
    jira = Jira()
    jira.project("APP")
    assert project_of(read(jira), "APP").grants == ()


def test_a_person_is_named_by_key_only(read: Read) -> None:
    """Somebody new may have the username of who left."""
    jira = Jira()
    jira.user("gone", key="gone", directory=None)
    jira.user("mario", key="JIRAUSER1")
    app = jira.project("APP")
    jira.permit(app, "BROWSE_PROJECTS", "user", "mario")

    backup = read(jira)
    assert browsers(project_of(backup, "APP")) == [user("mario")]
    assert "mario" not in {person.key for person in backup.people()}


def test_the_actors_of_new_projects_are_in_no_project(small: tuple[Site, JiraReader]) -> None:
    found, backup = small
    actors = project_of(backup, "APP").roles
    assert {(one.role_name, one.holder) for one in actors} == {
        ("Reviewers", user(found.people["elsa"])),
        ("Administrators", user(found.people["anna"])),
    }


def test_an_actor_that_is_not_understood(read: Read) -> None:
    jira = Jira()
    app, role = jira.project("APP"), jira.role("Reviewers")
    jira.add(
        "ProjectRoleActor",
        pid=app,
        projectroleid=role,
        roletype="an-app-role-actor",
        roletypeparameter="somebody",
    )
    backup = read(jira)
    assert [actor.holder for actor in project_of(backup, "APP").roles] == [NOBODY]
    assert lost(backup, "role.unknown_actor")


# --- Who may read: groups and directories ---


def members(backup: JiraReader) -> dict[str, set[str]]:
    return {one.name: set(one.members) for one in backup.groups()}


def test_a_group_nobody_describes_is_empty_and_said(read: Read) -> None:
    jira, _, _, app = two_people()
    jira.permit(app, "BROWSE_PROJECTS", "group", "ghosts")
    issue = jira.issue(app, "One")
    jira.comment(issue, "Boo", group="phantoms")

    backup = read(jira)
    unknown = {one.name: one for one in backup.groups() if not one.known}
    assert set(unknown) == {"ghosts", "phantoms"}
    assert not any(one.members for one in unknown.values())
    assert {one.subject for one in lost(backup, "group.unknown")} == {
        "group:ghosts",
        "group:phantoms",
    }


@pytest.mark.parametrize("type", ["INTERNAL", "CONNECTOR", "DELEGATING"])
@pytest.mark.parametrize(
    ("attribute", "told", "inside", "code"),
    [
        (("useNestedGroups", "true"), None, True, None),
        (("useNestedGroups", "false"), None, False, "group.nested_off"),
        (("ldap.nestedgroups.disabled", "false"), None, True, None),
        (("ldap.nestedgroups.disabled", "true"), None, False, "group.nested_off"),
        (("ldap.nestedgroups.disabled", "perhaps"), None, False, "group.nested_off"),
        # The backup does not say: nobody more, unless who imports says so.
        (None, None, False, "group.nested_unknown"),
        (None, True, True, "group.nested_assumed"),
        (None, False, False, "group.nested_off"),
        # Who imports speaks only for what is not said.
        (("useNestedGroups", "false"), True, False, "group.nested_off"),
        (("useNestedGroups", "true"), False, True, None),
    ],
)
def test_groups_in_groups(
    read: Read,
    type: str,
    attribute: tuple[str, str] | None,
    told: bool | None,
    inside: bool,
    code: str | None,
) -> None:
    jira = only_people()
    jira.rows["Directory"][0]["type"] = type
    if attribute is not None:
        name, value = attribute
        jira.rows["DirectoryAttribute"].append({"directoryId": 1, "name": name, "value": value})
    anna, bruno = jira.user("anna"), jira.user("bruno")
    jira.group("backend", [bruno])
    jira.group("developers", [anna], groups=["backend"])
    # In a circle, as nothing forbids.
    jira.group("backend", groups=["developers"])

    backup = read(jira, nested_groups=told)
    assert members(backup)["developers"] == ({anna, bruno} if inside else {anna})
    said = [one for one in backup.lost() if one.code.startswith("group.nested")]
    assert [(one.code, one.subject, one.detail) for one in said] == (
        [(code, "directory:1", {"count": 2})] if code else []
    )


@pytest.mark.parametrize("described", [True, False])
def test_a_group_that_is_off_brings_nobody_into_another(read: Read, described: bool) -> None:
    jira = only_people()
    jira.rows["DirectoryAttribute"].append(
        {"directoryId": 1, "name": "useNestedGroups", "value": "true"}
    )
    anna, bruno = jira.user("anna"), jira.user("bruno")
    jira.group("old", [bruno])
    jira.group("developers", [anna], groups=["old"])
    old = next(row for row in jira.rows["Group"] if row["groupName"] == "old")
    if described:
        old["active"] = 0
    else:
        jira.rows["Group"].remove(old)
    assert members(read(jira)) == {"developers": {anna}}


# --- Who may read: what the backup leaves unsaid ---


@pytest.mark.parametrize("said", ["1", None, "perhaps"])
@pytest.mark.parametrize(
    ("entity", "code"),
    [
        ("Directory", "directory.active_unknown"),
        ("User", "person.active_unknown"),
        ("Group", "group.active_unknown"),
    ],
)
def test_only_what_says_it_is_active_is(
    read: Read, entity: str, code: str, said: str | None
) -> None:
    jira = only_people()
    anna = jira.user("anna")
    jira.group("developers", [anna])
    jira.rows[entity][0]["active"] = said

    backup = read(jira)
    (person,) = backup.people()
    active = said == "1"
    assert person.active is (active or entity == "Group")
    # An account that is off is still in its group, and enters nowhere.
    in_group = members(backup).get("developers", set())
    assert in_group == ({anna} if active or entity == "User" else set())
    assert bool(lost(backup, code)) is not active


def test_a_directory_that_does_not_say_it_is_on_keeps_its_people(read: Read) -> None:
    """If it is, they are not in the groups of the next one: so they are in none."""
    jira = only_people()
    jira.directory(2, "Next")
    anna, bruno = jira.user("anna"), jira.user("bruno", directory=2)
    jira.user("anna", directory=2)
    jira.group("developers", [anna, bruno], directory=2)
    jira.rows["Directory"][0]["active"] = None
    backup = read(jira)
    assert members(backup) == {"developers": {bruno}}
    assert {one.key: one.active for one in backup.people()} == {anna: False, bruno: True}


@pytest.mark.parametrize("position", ["0", None])
def test_directories_in_no_order(read: Read, position: str | None) -> None:
    jira = only_people()
    jira.directory(2, "Other")
    anna, bruno = jira.user("anna"), jira.user("bruno")
    jira.user("anna", directory=2)
    jira.group("admins", [anna, bruno])
    jira.group("staff", [anna], directory=2)
    in_order = read(jira)
    assert members(in_order) == {"admins": {anna, bruno}, "staff": set()}
    assert not lost(in_order, "directory.order_unknown")

    jira.rows["Directory"][1]["position"] = position
    backup = read(jira)
    assert members(backup) == {"admins": {bruno}, "staff": set()}
    assert {one.key: one.active for one in backup.people()} == {anna: False, bruno: True}
    assert lost(backup, "directory.order_unknown")[0].detail == {"count": 1}


def test_accounts_of_a_directory_nobody_describes(read: Read) -> None:
    jira = only_people()
    anna = jira.user("anna", directory=7)
    jira.group("developers", [anna], directory=7)
    backup = read(jira)
    assert [one.active for one in backup.people()] == [False]
    assert members(backup) == {}
    assert lost(backup, "directory.unknown")[0].detail == {"count": 1}


def test_an_account_without_a_key_is_not_who_had_that_name(read: Read) -> None:
    jira, _, _, app = two_people()
    jira.user("mario", key="mario")
    jira.rows["ApplicationUser"] = [
        row for row in jira.rows["ApplicationUser"] if row["userKey"] != "mario"
    ]
    jira.permit(app, "EDIT_ISSUES", "user", "mario")
    backup = read(jira)
    assert "mario" not in {one.key for one in backup.people()}
    assert "account:mario" in {one.key for one in backup.people()}
    assert lost(backup, "person.no_key")[0].detail == {"count": 1}
    assert lost(backup, "person.unknown")[0].detail == {"count": 1, "keys": ["mario"]}


@pytest.mark.parametrize("type", ["group", "applicationRole"])
def test_an_empty_value_is_not_anyone(read: Read, type: str) -> None:
    """Anyone is a row without a value. One with an empty value lost it."""
    jira = Jira()
    wide, narrow = jira.project("WIDE"), jira.project("NARROW")
    jira.permit(wide, "BROWSE_PROJECTS", type, None)
    jira.permit(narrow, "BROWSE_PROJECTS", type, "")
    backup = read(jira)
    kind = HolderKind.ANONYMOUS if type == "group" else HolderKind.LOGGED_IN
    assert browsers(project_of(backup, "WIDE")) == [Holder(kind)]
    assert browsers(project_of(backup, "NARROW")) == [NOBODY]
    assert lost(backup, "permission.unknown_holder")[0].detail == {"type": type, "count": 1}


def test_roles_and_fields_that_are_not_there(read: Read) -> None:
    jira, anna, _, app = two_people()
    other = jira.project("NEW")
    jira.actor(other, "777", user=anna)
    jira.permit(other, "BROWSE_PROJECTS", "projectrole", "777")
    jira.permit(other, "BROWSE_PROJECTS", "userCF", "customfield_777")
    issue = jira.issue(app, "One")
    jira.comment(issue, "Kept", role="777")
    jira.worklog(issue, 60, role="777")

    backup = read(jira)
    project = project_of(backup, "NEW")
    assert browsers(project) == [NOBODY]
    assert [one.holder for one in project.roles] == [NOBODY]
    assert [one.visible_to for one in backup.comments(issue)] == [NOBODY]
    assert [one.visible_to for one in backup.worklogs(issue)] == [NOBODY]
    for code in (
        "permission.unknown_holder",
        "role.unknown_actor",
        "comment.unknown_holder",
        "worklog.unknown_holder",
    ):
        assert lost(backup, code), code


def test_projects_with_no_permission_scheme_or_with_two(read: Read) -> None:
    jira, _, _, app = two_people()
    none = jira.project("NONE")
    empty = jira.project("EMPTY")
    jira.scheme(empty, "PermissionScheme")
    twice = jira.project("TWICE")
    jira.permit(twice, "BROWSE_PROJECTS", "group")
    jira.add(
        "NodeAssociation",
        sourceNodeId=twice,
        sourceNodeEntity="Project",
        sinkNodeId=jira.scheme(app, "PermissionScheme"),
        sinkNodeEntity="PermissionScheme",
        associationType="ProjectScheme",
    )
    backup = read(jira)
    for key in ("NONE", "EMPTY", "TWICE"):
        assert project_of(backup, key).grants == ()
    assert browsers(project_of(backup, "APP")) == [Holder(HolderKind.LOGGED_IN)]
    assert {one.subject: one.detail for one in lost(backup, "permission.no_scheme")} == {
        f"project:{none}": {"two_schemes": False},
        f"project:{twice}": {"two_schemes": True},
    }
    assert [one.subject for one in lost(backup, "permission.scheme_empty")] == [f"project:{empty}"]


def test_a_person_is_in_the_groups_of_their_first_directory(read: Read) -> None:
    jira = only_people()
    jira.directory(2, "Company", position=-1)
    jira.directory(3, "Old", position=5, active=False)
    anna = jira.user("anna", "Anna of Jira", directory=1)
    jira.user("anna", "Anna of the company", directory=2)
    bruno = jira.user("bruno", directory=1)
    dino = jira.user("dino", directory=3)
    jira.group("admins", [anna, bruno], directory=1)
    jira.group("staff", [anna], directory=2)
    jira.group("leftovers", [dino], directory=3)

    backup = read(jira)
    # Anna is of the company: that she is an administrator in the other directory is no use.
    assert members(backup) == {"admins": {bruno}, "staff": {anna}}
    people = {person.key: person for person in backup.people()}
    assert people[anna].name == "Anna of the company"
    assert people[dino].active is False


def test_a_disabled_account_and_one_that_is_gone(read: Read) -> None:
    jira = only_people()
    off = jira.user("off", "Off", active=False)
    gone = jira.user("gone", directory=None)
    people = {person.key: person for person in read(jira).people()}
    assert (people[off].name, people[off].active) == ("Off", False)
    assert (people[gone].name, people[gone].active, people[gone].email) == ("gone", False, None)


def test_the_groups_that_let_people_in(read: Read) -> None:
    jira = only_people()
    anna, bruno = jira.user("anna"), jira.user("bruno")
    jira.group("Everyone", [anna])
    jira.group("agents", [anna])
    jira.group("others", [bruno])
    jira.application("jira-software", "everyone", "ghosts")
    jira.application("jira-servicedesk", "agents", "Everyone")
    # Rows that do not say of what, or whom.
    jira.add("LicenseRoleGroup", licenseRoleName="jira-core")
    jira.add("LicenseRoleGroup", groupId="others")

    backup = read(jira)
    assert backup.entrance() == ("Everyone", "ghosts", "agents")
    groups = {one.name: one for one in backup.groups()}
    assert set(backup.entrance()) <= set(groups)
    assert (groups["ghosts"].known, groups["ghosts"].members) == (False, frozenset())
    assert [one.subject for one in lost(backup, "group.unknown")] == ["group:ghosts"]
    assert not lost(backup, "application.access_unknown")
    # Who has no access is still active: they did not leave.
    assert all(one.active for one in backup.people())


def test_a_backup_that_does_not_say_who_may_log_in(read: Read) -> None:
    jira, anna, _, _ = two_people()
    jira.group("developers", [anna])
    backup = read(jira)
    assert backup.entrance() == ()
    assert lost(backup, "application.access_unknown")


# --- Who may read: levels, those of Jira and those made here ---


def test_the_level_of_an_issue(small: tuple[Site, JiraReader]) -> None:
    found, backup = small
    issues = issues_of(backup)
    hidden = issues[found.issues["hidden"]]
    assert hidden.security_level_id == found.levels["secret"]
    assert readers(backup, hidden) == (
        Holder(HolderKind.PROJECT_LEAD),
        user(found.people["bruno"]),
    )
    assert issues[found.issues["bug"]].security_level_id is None


def test_a_level_that_is_gone_keeps_everybody_out(read: Read) -> None:
    jira, _, _, app = two_people()
    issue = jira.issue(app, "Was a secret", level="99999")
    backup = read(jira)
    assert readers(backup, issues_of(backup)[issue]) == (NOBODY,)
    assert lost(backup, "security.level_missing")[0].detail == {"count": 1, "level": "99999"}


def test_a_level_without_holders_keeps_everybody_out(read: Read) -> None:
    jira, _, _, app = two_people()
    issue = jira.issue(app, "Nobody", level=jira.level(app, "Empty"))
    backup = read(jira)
    assert not set(readers(backup, issues_of(backup)[issue])) - {NOBODY}


def test_a_level_of_the_scheme_of_another_project_still_holds(read: Read) -> None:
    jira, anna, _, app = two_people()
    other = jira.project("OLD")
    issue = jira.issue(app, "Moved here", level=jira.level(other, "Before", ("user", anna)))
    backup = read(jira)
    assert readers(backup, issues_of(backup)[issue]) == (user(anna),)


def test_an_archived_issue_is_for_who_browses_the_archive(read: Read) -> None:
    jira, anna, bruno, app = two_people()
    jira.group("archivists", [bruno])
    jira.permit(app, "BROWSE_ARCHIVE", "user", anna)
    jira.add("GlobalPermissionEntry", permission="BROWSE_ARCHIVE", group_id="archivists")
    jira.add("GlobalPermissionEntry", permission="ADMINISTER", group_id="administrators")
    away, here = jira.issue(app, "Away", archived=True), jira.issue(app, "Here")

    backup = read(jira)
    issues = issues_of(backup)
    assert issues[away].archived
    assert set(readers(backup, issues[away])) == {user(anna), group("archivists")}
    assert (issues[here].archived, issues[here].security_level_id) == (False, None)
    assert lost(backup, "issue.archived")[0].detail == {"count": 1}


def test_an_archived_issue_when_nobody_browses_the_archive(read: Read) -> None:
    jira, _, _, app = two_people()
    issue = jira.issue(app, "Away", archived=True)
    backup = read(jira)
    assert readers(backup, issues_of(backup)[issue]) == (NOBODY,)


def test_an_archived_project(read: Read) -> None:
    jira = Jira()
    old = jira.project("OLD", archived=True)
    jira.permit(old, "BROWSE_PROJECTS", "group")
    issue = jira.issue(old, "In it")
    backup = read(jira)
    assert project_of(backup, "OLD").archived
    assert issues_of(backup)[issue].archived
    assert readers(backup, issues_of(backup)[issue]) == (NOBODY,)


@pytest.mark.parametrize(
    ("of_level", "of_archive", "expected"),
    [
        # The same on both sides.
        ([("lead", None), ("reporter", None)], [("lead", None)], ["lead"]),
        # Bruno is a developer, by another name: only he is on both sides.
        ([("group", "developers")], [("user", "bruno")], ["bruno"]),
        ([("projectrole", "role")], [("group", "developers")], ["bruno"]),
        # Who is logged in, on one side, leaves the other as it is.
        ([("applicationRole", None)], [("group", "developers")], ["developers"]),
        ([("group", None)], [("user", "anna")], ["anna"]),
        # Nobody can say who a reporter is before the issue is there.
        ([("reporter", None)], [("group", "developers")], ["nobody"]),
        ([("user", "anna")], [("user", "bruno")], ["nobody"]),
        ([("odd", None)], [("applicationRole", None)], ["nobody"]),
        ([("odd", None)], [("odd", None)], ["nobody"]),
    ],
)
def test_a_level_and_the_archive_together(
    read: Read, of_level: list, of_archive: list, expected: list[str]
) -> None:
    """An archived issue with a level is for who is on both lists, never for who is on one."""
    jira, anna, bruno, app = two_people()
    jira.group("developers", [bruno])
    role = jira.role("Reviewers")
    jira.actor(app, role, user=bruno)
    ids = {"anna": anna, "bruno": bruno, "role": role}
    level = jira.level(app, "Secret", *[(kind, ids.get(who, who)) for kind, who in of_level])
    for kind, who in of_archive:
        jira.permit(app, "BROWSE_ARCHIVE", kind, ids.get(who, who))
    issue = jira.issue(app, "Both", level=level, archived=True, by=anna)

    names = {
        "lead": Holder(HolderKind.PROJECT_LEAD),
        "developers": group("developers"),
        "anna": user(anna),
        "bruno": user(bruno),
        "nobody": NOBODY,
    }
    backup = read(jira)
    found = issues_of(backup)[issue]
    assert found.security_level_id == f"archived:{level}"
    assert readers(backup, found) == tuple(names[name] for name in expected)


def test_a_status_that_says_who_browses(read: Read) -> None:
    """``jira.permission.browse.*`` of a step: only they read an issue while it is there."""
    jira, anna, _, app = two_people()
    jira.group("developers", [anna])
    jira.workflow(
        "Closed doors",
        [TO_DO, IN_PROGRESS],
        [Move("11", "Start", (TO_DO,), IN_PROGRESS)],
        projects=[app],
        properties={
            IN_PROGRESS: {
                "jira.permission.browse.group": "developers",
                "jira.permission.subtasks.browse.user": anna,
            }
        },
    )
    free = jira.issue(app, "Free")
    kept = jira.issue(app, "Kept", status=IN_PROGRESS)
    child = jira.issue(app, "Below", type=SUBTASK, parent=kept)
    # It follows another workflow, whatever its project has now.
    apart = jira.issue(app, "Apart", status=IN_PROGRESS, workflow="jira")

    backup = read(jira)
    issues = issues_of(backup)
    assert issues[free].security_level_id is None
    assert issues[apart].security_level_id is None
    assert readers(backup, issues[kept]) == (group("developers"),)
    assert readers(backup, issues[child]) == (user(anna),)
    assert [one.detail for one in lost(backup, "workflow.browse_by_status")] == [
        {
            "count": 1,
            "workflow": "Closed doors",
            "status": "In Progress",
            "subtasks": subtasks,
            "fixed_list": True,
        }
        for subtasks in (False, True)
    ]


def test_a_status_that_says_who_browses_in_many_projects(read: Read) -> None:
    jira = Jira()
    projects = [jira.project(f"P{number}") for number in range(1200)]
    jira.workflow(
        "Everywhere",
        [TO_DO],
        [],
        projects=projects,
        properties={TO_DO: {"jira.permission.browse.projectrole": "10"}},
    )
    parent = jira.issue(projects[0], "Above")
    child = jira.issue(projects[0], "Below", type=SUBTASK, parent=parent)
    jira.link(parent, child, "jira_subtask_link")
    for project in projects[1:]:
        jira.issue(project, "One")
    backup = read(jira)
    kept = [issue for project in projects for issue in backup.issues(project)]
    assert len(kept) == 1201
    assert {issue.security_level_id for issue in kept} == {f"status-{TO_DO}-Everywhere"}


@pytest.mark.parametrize(
    "rule",
    [
        {"jira.permission.browse.denied": ""},
        {"jira.permission.browse.odd": "x"},
        {"jira.permission.browse.group": ""},
        # Not as it is usually written: it is about who browses, and nobody can say who.
        {"jira.permission.browse": "developers"},
        {"jira.permission.browse_projects.group": "developers"},
    ],
)
def test_a_status_that_lets_nobody_browse(read: Read, rule: dict[str, str]) -> None:
    jira, _, _, app = two_people()
    jira.workflow("Shut", [TO_DO], [], projects=[app], properties={TO_DO: rule})
    issue = jira.issue(app, "Shut")
    backup = read(jira)
    assert readers(backup, issues_of(backup)[issue]) == (NOBODY,)


@pytest.mark.parametrize(
    ("xml", "kept"),
    [
        # Not in the backup.
        (None, True),
        # Broken, and it says something of who browses, or could.
        ("<workflow><meta name='jira.permission.browse.group'>x</meta>", True),
        ("<workflow><meta name='jira.permission.&#98;rowse.group'>x</meta>", True),
        # A step with a rule and without a status: which issues is it for?
        (
            "<workflow><steps><step id='1' name='x'>"
            "<meta name='jira.permission.browse.group'>x</meta></step></steps></workflow>",
            True,
        ),
        # Broken, and it has not the word.
        ("<workflow><meta name='jira.description'>x</meta>", False),
    ],
)
def test_a_workflow_that_might_say_who_browses(read: Read, xml: str | None, kept: bool) -> None:
    jira, _, _, app = two_people()
    fine = jira.project("FINE")
    jira.workflow("Lost", [TO_DO], [], projects=[app], xml=xml)
    if xml is None:
        jira.rows["Workflow"].clear()
    issue, other = jira.issue(app, "One"), jira.issue(fine, "Other")
    child = jira.issue(app, "Below", type=SUBTASK, parent=issue, workflow="jira")

    backup = read(jira)
    issues = issues_of(backup)
    assert issues[other].security_level_id is None
    for one in (issue, child):
        assert (issues[one].security_level_id is not None) is kept
        if kept:
            assert readers(backup, issues[one]) == (NOBODY,)
    assert {one.detail["subtasks"] for one in lost(backup, "workflow.browse_unknown")} == (
        {False, True} if kept else set()
    )


@pytest.mark.parametrize("restricted", [True, False])
def test_an_issue_that_does_not_say_which_workflow_it_follows(read: Read, restricted: bool) -> None:
    """It matters only where a workflow says who browses: it could be that one."""
    jira, anna, _, app = two_people()
    rule = {"jira.permission.browse.user": anna} if restricted else {}
    jira.workflow("Some", [DONE], [], properties={DONE: rule})
    gone = jira.issue(app, "Its entry is gone")
    jira.rows["Issue"][-1]["workflowId"] = "777"
    said = jira.issue(app, "It says it", workflow="jira")
    issues = issues_of(read(jira))
    assert (issues[gone].security_level_id is not None) is restricted
    assert issues[said].security_level_id is None


@pytest.mark.parametrize(
    ("said", "archived"), [("Y", True), ("N", False), (None, False), ("perhaps", True)]
)
def test_what_says_that_an_issue_is_archived(read: Read, said: str | None, archived: bool) -> None:
    jira, _, _, app = two_people()
    issue = jira.issue(app, "One")
    jira.rows["Issue"][-1]["archived"] = said
    backup = read(jira)
    assert issues_of(backup)[issue].archived is archived
    assert bool(lost(backup, "issue.archived_unclear")) is (said == "perhaps")


# --- Who may read: comments and work logs ---


def test_who_reads_a_comment(small: tuple[Site, JiraReader]) -> None:
    found, backup = small
    comments = {one.id: one for one in backup.comments(found.issues["bug"])}
    assert [
        comments[found.ids[name]].visible_to
        for name in ("comment", "comment_for_developers", "comment_for_reviewers")
    ] == [None, group("developers"), Holder(HolderKind.PROJECT_ROLE, found.roles["reviewers"])]


def test_an_internal_comment_is_for_the_team_of_the_service(read: Read) -> None:
    jira, _, _, app = two_people()
    team = jira.role("Service Desk Team")
    issue = jira.issue(app, "Request")
    public = jira.comment(issue, "Hello", internal=False)
    inside = jira.comment(issue, "Between us", internal=True)
    both = jira.comment(issue, "Between us", internal=True, group="developers")
    odd = jira.comment(issue, "Between us", internal=True)
    jira.rows["EntityProperty"][-1]["value"] = "not json"

    backup = read(jira)
    seen = {one.id: one.visible_to for one in backup.comments(issue)}
    assert seen == {
        public: None,
        inside: Holder(HolderKind.PROJECT_ROLE, team),
        both: NOBODY,
        odd: Holder(HolderKind.PROJECT_ROLE, team),
    }
    assert lost(backup, "comment.internal")[0].detail == {"count": 3, "kept_for_team": True}


def test_an_internal_comment_without_a_team(read: Read) -> None:
    jira, _, _, app = two_people()
    issue = jira.issue(app, "Request")
    jira.comment(issue, "Between us", internal=True)
    assert [one.visible_to for one in read(jira).comments(issue)] == [NOBODY]


def test_who_reads_a_work_log(read: Read) -> None:
    jira, anna, _, app = two_people()
    jira.group("Developers", [anna])
    issue = jira.issue(app, "Work")
    open_, kept = jira.worklog(issue, 60), jira.worklog(issue, 60, group="developers", note="Shh")
    reviewers = jira.role("Reviewers")
    role = jira.worklog(issue, 60, role=reviewers)
    seen = {one.id: one.visible_to for one in read(jira).worklogs(issue)}
    assert seen == {
        open_: None,
        kept: group("Developers"),
        role: Holder(HolderKind.PROJECT_ROLE, reviewers),
    }


def test_who_a_filter_is_shared_with(read: Read) -> None:
    jira, anna, bruno, app = two_people()
    jira.group("developers", [anna])
    role = jira.role("Reviewers")
    shares = [
        {"type": "group", "param1": "developers"},
        {"type": "loggedin"},
        {"type": "user", "param1": bruno},
        {"type": "project", "param1": app},
        {"type": "project", "param1": app, "param2": role},
        {"type": "project", "param1": app, "param2": ""},
        {"type": "project", "param1": "424242"},
    ]
    shared = jira.filter("Ours", "project = APP", owner=anna, shares=shares)
    alone = jira.filter("Mine", "assignee = currentUser()", owner=anna)

    backup = read(jira)
    filters = {one.id: one for one in backup.filters()}
    assert filters[shared].shared_with == (
        group("developers"),
        Holder(HolderKind.LOGGED_IN),
        user(bruno),
        NOBODY,
    )
    assert (filters[alone].shared_with, filters[alone].owner) == ((), anna)
    assert lost(backup, "filter.share_not_carried")[0].detail == {"type": "project"}
    # Which project is asked apart; one that is not there counts for nothing.
    assert backup.filter_projects() == {shared: ((app, None), (app, role))}


def test_what_is_lost_does_not_tell_what_is_kept_from_people(
    small: tuple[Site, JiraReader],
) -> None:
    """The report is read by the operator, who may not read these issues in Jira."""
    found, backup = small
    said = repr(list(backup.lost()))
    for secret in ("gone.log", "What the customer said", "vault", "Put away"):
        assert secret not in said
    assert lost(backup, "attachment.missing") == [
        Lost(
            "attachment.missing",
            f"attachment:{found.ids['attachment_gone']}",
            {"issue": "APP-2"},
            "missing",
        )
    ]


# --- Issues ---


def test_an_issue_with_everything(small: tuple[Site, JiraReader]) -> None:
    found, backup = small
    people, fields, ids = found.people, found.fields, found.ids
    bug = issues_of(backup)[found.issues["bug"]]
    assert (bug.key, bug.number, bug.type_id, bug.summary) == ("APP-2", 2, BUG, "It does not start")
    assert bug.description is not None
    assert bug.description.format == "wiki"
    assert bug.description.text.startswith("h2. Steps\n* open it\n")
    assert (bug.reporter, bug.creator, bug.assignee) == (
        people["carla"],
        people["carla"],
        people["bruno"],
    )
    assert (bug.at, bug.changed_at, bug.due) == (after(hours=1), after(hours=5), "2026-02-01")
    assert (bug.labels, bug.component_ids) == (
        ("startup", "urgent"),
        (ids["server"], ids["screens"]),
    )
    assert (bug.affects_version_ids, bug.fix_version_ids) == (
        (ids["version"],),
        (ids["next_version"],),
    )
    assert (bug.original_estimate, bug.remaining_estimate, bug.time_spent) == (7200, 3600, 3600)
    assert (bug.votes, set(bug.watchers)) == (2, {people["anna"], people["carla"]})
    assert bug.fields == {
        fields["sprint"]: [ids["sprint_1"], ids["sprint_2"]],
        fields["points"]: 5.0,
        fields["area"]: found.jira.option(fields["area"], "Server"),
        fields["tools"]: [found.jira.option(fields["tools"], one) for one in ("Editor", "Phone")],
        fields["place"]: [found.jira.option(fields["place"], one) for one in ("Italy", "Rome")],
        fields["tester"]: people["elsa"],
        fields["team"]: [people["anna"], people["bruno"]],
        fields["started"]: after(hours=2).isoformat(),
        fields["deadline"]: "2026-01-31",
        fields["notes"]: "First line\nand *second*",
        fields["link"]: "https://example.com/bug",
        # The epic is a link in the backup, and the value of its field here.
        fields["epic"]: "APP-1",
    }


def test_the_parent_of_a_subtask(small: tuple[Site, JiraReader]) -> None:
    found, backup = small
    issues = issues_of(backup)
    assert issues[found.issues["subtask"]].parent_id == found.issues["bug"]
    assert issues[found.issues["bug"]].parent_id is None


def test_the_links_people_made(small: tuple[Site, JiraReader]) -> None:
    """Sub-tasks and epics are links too, and are said elsewhere."""
    found, backup = small
    assert [(one.source_id, one.target_id, one.outward, one.inward) for one in backup.links()] == [
        (found.issues["hidden"], found.issues["bug"], "blocks", "is blocked by")
    ]


def test_an_epic_without_its_field_stays_a_link(read: Read) -> None:
    jira, _, _, app = two_people()
    epic = jira.issue(app, "Epic")
    issue = jira.issue(app, "Story", epic=epic)
    assert [(one.source_id, one.target_id) for one in read(jira).links()] == [(epic, issue)]


def test_the_keys_an_issue_had(small: tuple[Site, JiraReader]) -> None:
    """Its own from before it was moved, and those of the project from before it was renamed."""
    found, backup = small
    issue = issues_of(backup)[found.issues["server_down"]]
    assert (issue.key, issue.former_keys) == ("OPS-12", ("APP-99", "SYS-12"))


def test_the_changes_of_an_issue(small: tuple[Site, JiraReader]) -> None:
    found, backup = small
    bruno = found.people["bruno"]
    changes = list(backup.changes(found.issues["bug"]))
    assert [(one.field, one.old, one.new, one.by, one.at) for one in changes] == [
        ("status", "To Do", "In Progress", bruno, after(hours=2)),
        ("assignee", None, "Bruno Blu", bruno, after(hours=2)),
        ("status", "In Progress", "In Review", bruno, after(hours=5)),
    ]
    assert changes[0].group_id == changes[1].group_id != changes[2].group_id
    assert (changes[0].old_id, changes[0].new_id) == (TO_DO, IN_PROGRESS)


def test_a_comment_that_was_changed(read: Read) -> None:
    jira, anna, _, app = two_people()
    issue = jira.issue(app, "One")
    jira.comment(issue, "First", by=anna, at=after(hours=1), changed_at=after(hours=2))
    jira.comment(issue, "Second", at=after(hours=1, minutes=30))
    first, second = read(jira, timezone="Europe/Rome").comments(issue)
    assert (first.by, first.at, first.changed_at) == (anna, after(hours=1), after(hours=2))
    assert (second.by, second.changed_at, second.body) == (None, None, Text("wiki", "Second"))


def test_remote_links(small: tuple[Site, JiraReader]) -> None:
    found, backup = small
    (link,) = backup.remote_links(found.issues["bug"])
    assert (link.title, link.relationship, link.application) == (
        "How it starts",
        "mentioned in",
        "com.atlassian.confluence",
    )


def test_a_field_with_the_plain_renderer_is_not_markup(read: Read) -> None:
    jira, _, _, app = two_people()
    layout = jira.add("FieldLayout", name="Default", type="default")
    for field, renderer in (
        ("description", "jira-text-renderer"),
        ("comment", "atlassian-wiki-renderer"),
    ):
        jira.add(
            "FieldLayoutItem", fieldlayout=layout, fieldidentifier=field, renderertype=renderer
        )
    issue = jira.issue(app, "One", description="*not bold*")
    jira.comment(issue, "*bold*")
    backup = read(jira)
    assert issues_of(backup)[issue].description == Text("plain", "*not bold*")
    assert [one.body.format for one in backup.comments(issue)] == ["wiki"]


def test_text_survives_as_it_is(read: Read) -> None:
    jira, _, _, app = two_people()
    text = 'Quotes " and <b>tags</b> & ]]> ends\n\n\ttabs, à è 漢字 🎉\n' + "long line " * 200
    issue = jira.issue(app, 'A "title" & <more>', description=text, environment="a\nb")
    found = issues_of(read(jira))[issue]
    assert found.summary == 'A "title" & <more>'
    assert found.description == Text("wiki", text)
    assert found.environment == Text("wiki", "a\nb")


def test_issues_come_by_number_and_all_of_them(read: Read) -> None:
    jira, _, _, app = two_people()
    for number in range(450, 0, -1):
        jira.issue(app, str(number), number=number)
    numbers = [issue.number for issue in read(jira).issues(app)]
    assert numbers == list(range(1, 451))


# --- The zone of the server ---


@pytest.mark.parametrize("zone", ["Europe/Rome", "America/New_York", "Asia/Kolkata", "UTC"])
def test_the_zone_is_found_from_the_values_of_fields(read: Read, zone: str) -> None:
    jira, _, _, app = two_people(zone=zone)
    field = jira.custom_field("Points", "float")
    moments = [after(days=60 * number) for number in range(-3, 4)]
    for at in moments:
        jira.issue(app, "One", at=at, fields={field: 1.0})
    backup = read(jira)
    assert [issue.at for issue in backup.issues(app)] == moments
    assert not lost(backup, "time.zone_assumed")


def test_a_zone_that_cannot_be_found_is_said(read: Read) -> None:
    jira, _, _, app = two_people()
    jira.issue(app, "One")
    backup = read(jira)
    assert backup.timezone == "UTC"
    assert lost(backup, "time.zone_assumed")[0].detail == {"zone": "UTC"}
    given = read(jira, timezone="Europe/Rome")
    assert [issue.at for issue in given.issues(app)] == [after()]
    assert not lost(given, "time.zone_assumed")
    with pytest.raises(ValueError, match="time zone"):
        read(jira, timezone="Rome/Italy")


# --- The site ---


def test_the_site(small: tuple[Site, JiraReader]) -> None:
    _, backup = small
    assert (backup.base_url, backup.product_version) == ("https://jira.example.com", "9.12.5")
    assert backup.created_at == after(hours=5)
    assert {one.name: one.category for one in backup.statuses()}["In Review"] == "indeterminate"
    assert [one.name for one in backup.priorities()] == ["High", "Medium", "Low"]
    assert [one.name for one in backup.resolutions()] == ["Fixed", "Won't do"]


def test_a_project(small: tuple[Site, JiraReader]) -> None:
    found, backup = small
    app = project_of(backup, "APP")
    assert (app.name, app.description, app.lead) == (
        "The app",
        "What we sell",
        found.people["anna"],
    )
    assert [one.name for one in app.issue_types] == ["Task", "Bug", "Sub-task", "Epic"]
    assert [one.detail["subtask"] for one in app.issue_types] == [False, False, True, False]
    assert {one.name for one in app.components} == {"Server", "Screens"}
    released = {one.name: (one.detail["released"], one.detail["release"]) for one in app.versions}
    assert released == {"1.0": (True, "2026-01-10"), "1.1": (False, "2026-02-10")}
    assert set(app.workflows.values()) == {"App workflow"}
    assert set(project_of(backup, "OPS").workflows.values()) == {"jira"}


def test_the_last_number_a_project_gave(read: Read) -> None:
    jira = Jira()
    # The last ones were deleted.
    deleted = jira.project("DEL", counter=90)
    jira.issue(deleted, "One")
    # The counter is behind the issues, as on a real site.
    behind = jira.project("BEHIND", counter=41)
    jira.issue(behind, "One", number=63)
    # The last ones were moved, one before the project had its key of now; one is gone since.
    moved = jira.project("NOW", original_key="OLD-ONE", counter=2)
    jira.issue(deleted, "Two", former_keys=["NOW-7", "OLD-ONE-9", "ELSEWHERE-500", "NOW-x"])
    jira.add("MovedIssueKey", oldIssueKey="NOW-12", issueId="777")
    usual = jira.project("USUAL")
    jira.issue(usual, "One", number=5)
    unsaid = jira.project("UNSAID")
    jira.issue(unsaid, "One", number=8)
    jira.rows["Project"][-1].pop("counter")
    jira.project("EMPTY")

    assert read(jira).last_numbers() == {
        deleted: 90,
        behind: 63,
        moved: 12,
        usual: 5,
        unsaid: 8,
    }


def test_the_types_and_the_workflows_of_a_project(read: Read) -> None:
    jira = Jira()
    app = jira.project("APP", types=[BUG, TASK])
    jira.workflow("For all", [TO_DO], [], projects=[app])
    jira.workflow("For bugs", [TO_DO], [], projects=[app], types=[BUG])
    project = project_of(read(jira), "APP")
    assert [one.id for one in project.issue_types] == [BUG, TASK]
    assert project.workflows == {BUG: "For bugs", TASK: "For all"}


def test_the_workflows_a_project_names_are_there(read: Read) -> None:
    """Also when only an issue has the type, and the issue does not say what it follows."""
    jira, _, _, app = two_people()
    jira.rows["ConfigurationContext"].clear()
    jira.issue(app, "One")
    jira.rows["Issue"][-1]["workflowId"] = "777"
    backup = read(jira)
    assert project_of(backup, "APP").workflows == {TASK: "jira"}
    assert [one.name for one in backup.workflows()] == ["jira"]


def test_fields_and_their_options(small: tuple[Site, JiraReader]) -> None:
    found, backup = small
    fields = {one.id: one for one in backup.fields()}
    place = fields[found.fields["place"]]
    names = {one["id"]: one["name"] for one in place.options}
    assert {(names.get(one["parent"]), one["name"]) for one in place.options} == {
        (None, "Italy"),
        (None, "France"),
        ("Italy", "Rome"),
        ("Italy", "Milan"),
        ("France", "Paris"),
    }
    assert fields[found.fields["points"]].type.endswith(":float")


def projects_of_options(backup: JiraReader, field: str) -> dict[str, object]:
    """By the name of each option; "unsaid" when it has not the key."""
    found = next(one for one in backup.fields() if one.id == field)
    return {one["name"]: one.get("projects", "unsaid") for one in found.options}


def test_the_options_of_all_projects_and_of_some(read: Read) -> None:
    jira = Jira()
    app, ops, closed = jira.project("APP"), jira.project("OPS"), jira.project("CLOSED")
    everywhere = jira.custom_field("Area", "select", ["Screens"])
    some = jira.custom_field("Customer", "select", ["Acme"], projects=[closed, app])
    # The options for all are not for a project that has its own.
    both = jira.custom_field("Kind", "select", ["Usual"])
    jira.context(both, {"Secret": ["Below"]}, projects=[closed])
    gone = jira.custom_field("Old", "select", ["Of nobody here"], projects=["777"])

    backup = read(jira)
    assert projects_of_options(backup, everywhere) == {"Screens": None}
    assert projects_of_options(backup, some) == {"Acme": [app, closed]}
    assert projects_of_options(backup, both) == {
        "Usual": [app, ops],
        "Secret": [closed],
        "Below": [closed],
    }
    assert projects_of_options(backup, gone) == {"Of nobody here": []}


@pytest.mark.parametrize("row", [None, {"project": ""}, {"projectcategory": "10000"}])
def test_options_the_backup_does_not_say_whose_they_are(read: Read, row: dict | None) -> None:
    jira = Jira()
    closed = jira.project("CLOSED")
    field = jira.custom_field("Customer", "select", ["Acme"])
    context = jira.rows["ConfigurationContext"][-1]
    assert context["key"] == field
    if row is None:
        jira.rows["ConfigurationContext"].remove(context)
    else:
        context |= row
    assert projects_of_options(read(jira), field) == {"Acme": "unsaid"}

    # And those for all, when somebody else has their own and it is not said who.
    jira.context(field, ["Usual"])
    jira.context(field, ["Secret"], projects=[closed])
    expected = {"Acme": "unsaid", "Usual": [] if row is None else "unsaid", "Secret": [closed]}
    assert projects_of_options(read(jira), field) == expected


def test_options_whose_context_is_not_joined_to_the_field(read: Read) -> None:
    jira = only_people()
    field = jira.custom_field("Customer", "select", ["Acme"])
    jira.rows["FieldConfigSchemeIssueType"].pop()
    assert projects_of_options(read(jira), field) == {"Acme": "unsaid"}


def test_sprints_and_boards(small: tuple[Site, JiraReader]) -> None:
    found, backup = small
    first, second = backup.sprints()
    assert (first.name, first.detail["state"]) == ("Sprint 1", "closed")
    assert (second.name, second.detail["state"], second.detail["goal"]) == (
        "Sprint 2",
        "active",
        "Ship it",
    )
    assert second.detail["start"] == after().isoformat()
    (board,) = backup.boards()
    assert (board.kind, board.filter_id) == ("scrum", found.ids["filter"])
    assert [(one["name"], one["status_ids"]) for one in board.columns] == [
        ("To Do", [TO_DO]),
        ("In the works", [IN_PROGRESS, "10001"]),
        ("Done", [DONE]),
    ]


# --- Workflows ---


def test_a_workflow(small: tuple[Site, JiraReader]) -> None:
    found, backup = small
    workflow = next(one for one in backup.workflows() if one.name == "App workflow")
    assert workflow.statuses == (TO_DO, IN_PROGRESS, "10001", DONE)
    assert workflow.initial == TO_DO
    moves = {one.name: one for one in workflow.transitions}
    assert (moves["Start"].sources, moves["Start"].target) == ((TO_DO,), IN_PROGRESS)
    assert (moves["Back to the start"].sources, moves["Back to the start"].target) == (None, TO_DO)
    either = moves["Approve"].rules[0]
    assert (either["kind"], either["match"]) == ("condition", "any")
    assert either["children"][0]["args"] == {"jira.projectrole.id": found.roles["reviewers"]}


def test_the_workflow_of_jira_itself(small: tuple[Site, JiraReader]) -> None:
    _, backup = small
    workflow = next(one for one in backup.workflows() if one.name == "jira")
    assert workflow == built_in()
    assert lost(backup, "workflow.built_in")


def test_rules_that_are_turned_round_and_shared_transitions() -> None:
    xml = descriptor(
        [(TO_DO, "To Do"), (IN_PROGRESS, "In Progress"), (DONE, "Done")],
        [
            Move(
                "5",
                "Finish",
                (TO_DO, IN_PROGRESS),
                DONE,
                conditions=(Rule(f"{CONDITION}UserInGroupCondition", {"group": "x"}, negate=True),),
            ),
            Move("6", "Say it again", (IN_PROGRESS,), None),
        ],
    )
    found = read_descriptor("Shared", xml)
    moves = {one.id: one for one in found.workflow.transitions}
    assert (set(moves["5"].sources or ()), moves["5"].target) == ({TO_DO, IN_PROGRESS}, DONE)
    assert moves["5"].rules[0]["negate"] is True
    # Back to where it starts from.
    again = next(one for one in found.workflow.transitions if one.name == "Say it again")
    assert (again.sources, again.target) == ((IN_PROGRESS,), IN_PROGRESS)
    assert found.problems == []


def test_a_workflow_that_cannot_be_read(read: Read) -> None:
    jira = Jira()
    app = jira.project("APP")
    jira.workflow("Broken", [], [], projects=[app], xml="<workflow><steps>")
    backup = read(jira)
    assert "Broken" not in {one.name for one in backup.workflows()}
    assert lost(backup, "workflow.broken")
    assert lost(backup, "workflow.missing")


def test_a_descriptor_does_not_reach_for_files(read: Read) -> None:
    jira = Jira()
    app = jira.project("APP")
    xml = (
        '<!DOCTYPE workflow [<!ENTITY x SYSTEM "file:///etc/hostname">]>'
        "<workflow><initial-actions/><steps><step id='1' name='&x;'/></steps></workflow>"
    )
    jira.workflow("Reaching", [], [], projects=[app], xml=xml)
    backup = read(jira)
    assert "Reaching" not in {one.name for one in backup.workflows()}


# --- Attachments ---


def content(backup: JiraReader, attachment: str) -> bytes:
    with backup.open_attachment(attachment) as stream:
        return stream.read()


def test_attachments(small: tuple[Site, JiraReader]) -> None:
    found, backup = small
    shot, gone = backup.attachments(found.issues["bug"])
    assert (shot.name, shot.media_type, shot.size, shot.present) == (
        "screen shot.png",
        "image/png",
        13,
        True,
    )
    assert (gone.name, gone.present) == ("gone.log", False)
    assert content(backup, shot.id) == b"\x89PNG invented"
    # Its project has another key now; the folder has the first.
    assert content(backup, found.ids["attachment_ops"]) == b"it was the disk"
    for missing in (gone.id, "424242"):
        with pytest.raises(FileNotFoundError):
            backup.open_attachment(missing)


def test_attachments_from_a_folder_and_from_the_same_zip(tmp_path: Path) -> None:
    found = site()
    path, folder = found.jira.write(tmp_path / "given")
    together = io.BytesIO(found.jira.zip(with_attachments=True))
    for number, (source, attachments) in enumerate(((path, folder), (together, None))):
        backup = open_backup(source, tmp_path / str(number), attachments=attachments)
        assert content(backup, found.ids["attachment"]) == b"\x89PNG invented"
        backup.close()


def test_a_file_in_the_folder_of_another_issue(read: Read) -> None:
    """The ids of another Jira are the same numbers: its files are not those of this one."""
    jira, _, _, app = two_people()
    issue = jira.issue(app, "One")
    mine = jira.attach(issue, "a.txt", b"12345", present=False)
    moved = jira.attach(issue, "b.txt", b"12345", present=False)
    small = jira.attach(issue, "c.png", b"12345", present=False)
    jira.files |= {
        f"APP/10000/APP-7/{mine}": b"another size",
        f"APP/10000/APP-8/{moved}": b"54321",
        f"APP/10000/APP-1/thumbs/_thumb_{small}.png": b"12345",
    }
    present = {one.id: one.present for one in read(jira).attachments(issue)}
    assert present == {mine: False, moved: True, small: False}


def test_no_attachments_given_is_said_once(read: Read) -> None:
    found = site()
    backup = read(found.jira, files=False)
    assert lost(backup, "attachment.none_given")[0].detail == {"count": 3}
    assert not lost(backup, "attachment.missing")


# --- Opening ---


def test_a_finished_index_is_used_again(tmp_path: Path) -> None:
    found = site()
    path, folder = found.jira.write(tmp_path / "given")
    seen: list[tuple[int, int]] = []

    def opened(**options) -> JiraReader:
        return open_backup(
            path,
            tmp_path / "index",
            attachments=folder,
            progress=lambda *at: seen.append(at),
            **options,
        )

    with_all = opened()
    first = [list(with_all.lost()), issues_of(with_all), list(with_all.projects())]
    with_all.close()
    assert seen
    assert seen[-1][0] <= seen[-1][1]
    seen.clear()
    again = opened()
    assert [list(again.lost()), issues_of(again), list(again.projects())] == first
    assert content(again, found.ids["attachment"]) == b"\x89PNG invented"
    assert not seen
    again.close()
    # Dates would be others, and people in groups: what was read before does not do.
    for otherwise in ({"timezone": "Asia/Tokyo"}, {"nested_groups": True}):
        seen.clear()
        opened(**otherwise).close()
        assert seen


def test_several_threads_ask_at_once(small: tuple[Site, JiraReader]) -> None:
    found, backup = small
    expected = issues_of(backup)
    failures: list[BaseException] = []

    def ask() -> None:
        try:
            for _ in range(10):
                assert issues_of(backup) == expected
                assert len(list(backup.comments(found.issues["bug"]))) == 3
                assert content(backup, found.ids["attachment"]) == b"\x89PNG invented"
        except BaseException as error:
            failures.append(error)

    threads = [threading.Thread(target=ask) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not failures


@pytest.mark.parametrize(
    "files",
    [
        {"exportDescriptor.properties": "x"},
        {"entities.xml": "<hibernate-generic></hibernate-generic>"},
        {"entities.xml": "<entity-engine-xml></entity-engine-xml>"},
    ],
)
def test_what_is_not_a_backup_of_jira(tmp_path: Path, files: dict[str, str]) -> None:
    with pytest.raises(ArchiveRejected) as refused:
        open_backup(io.BytesIO(make_zip(files)), tmp_path)
    assert refused.value.code == "atlassian_import.not_jira"


def test_a_backup_cut_short_leaves_no_index(tmp_path: Path) -> None:
    jira, _, _, app = two_people()
    jira.issue(app, "One")
    whole = jira.entities_xml()
    with pytest.raises((ArchiveRejected, OSError)):
        open_backup(io.BytesIO(make_zip({"entities.xml": whole[: len(whole) // 2]})), tmp_path)
    fine = open_backup(io.BytesIO(make_zip({"entities.xml": whole})), tmp_path)
    assert len(issues_of(fine)) == 1
    fine.close()


# --- What is not carried ---


def test_rows_that_lead_nowhere_are_counted(read: Read) -> None:
    jira, _, _, app = two_people()
    issue = jira.issue(app, "One")
    jira.add("Action", issue="999", type="comment", body="Of nobody", created=jira.wall(after()))
    jira.add("Action", issue="odd", type="comment", body="Broken")
    jira.add("CustomFieldValue", issue=issue, customfield="777", stringvalue="x")
    backup = read(jira)
    assert [one.subject for one in lost(backup, "row.no_issue")] == ["table:comment"]
    assert [one.subject for one in lost(backup, "row.broken")] == ["table:Action"]
    assert [one.subject for one in lost(backup, "field.missing")] == ["field:customfield_777"]
    assert issues_of(backup)[issue].fields == {}


def test_tables_nobody_reads_are_counted_by_name(read: Read) -> None:
    jira = Jira()
    jira.project("APP")
    jira.table("AO_54307E_QUEUE", NAME="Requests")
    jira.table("AO_54307E_QUEUE", NAME="Incidents")
    jira.add("SomethingNew", name="x")
    jira.add("DraftWorkflow", name="Draft", descriptor="<workflow/>")
    backup = read(jira)
    unread = {one.subject: one.detail["rows"] for one in lost(backup, "table.not_read")}
    assert unread == {"table:AO_54307E_QUEUE": 2, "table:SomethingNew": 1}
    assert lost(backup, "workflow.draft")[0].detail == {"rows": 1}


def test_rules_and_scripts_are_named(read: Read) -> None:
    jira = Jira()
    app = jira.project("APP")
    rule = jira.table(
        "AO_589059_RULE_CONFIG", NAME="Close old ones", STATE="ENABLED", DESCRIPTION=None
    )
    jira.table("AO_589059_RULE_CFG_PROJ_ASSOC", RULE_CONFIG_ID=int(rule), PROJECT_ID=app)
    jira.table(
        "AO_589059_RULE_CFG_COMPONENT",
        RULE_CONFIG_ID=int(rule),
        COMPONENT="ACTION",
        TYPE="jira.issue.transition",
        VALUE='{"destination": "done"}',
    )
    jira.table(
        "AO_4B00E6_STASH_SETTINGS",
        KEY="scheduled_jobs",
        SETTING='[{"id": "1", "FIELD_NOTES": "Every night"}]',
    )
    script = Rule("com.onresolve.jira.groovy.GroovyFunctionPlugin", {"FIELD_SCRIPT": "log.warn 1"})
    jira.workflow(
        "Scripted",
        [TO_DO, DONE],
        [Move("11", "Finish", (TO_DO,), DONE, functions=(script,))],
        projects=[app],
    )
    computed = jira.custom_field("Computed", "com.onresolve.jira.groovy.groovyrunner:scripted")
    jira.add("PluginVersion", key="com.example.app", name="An app", version="1.2")

    backup = read(jira)
    (found,) = backup.automation_rules()
    assert (found["name"], found["state"], found["project_ids"]) == (
        "Close old ones",
        "ENABLED",
        [app],
    )
    assert found["components"][0]["value"] == '{"destination": "done"}'
    assert lost(backup, "automation.rule")[0].detail["components"] == ["jira.issue.transition"]
    assert [(one["place"], one["name"]) for one in backup.scripts()] == [
        ("workflow", "Scripted"),
        ("settings", "Every night"),
        ("field", "Computed"),
    ]
    assert lost(backup, "script.workflow")[0].detail["transitions"] == ["11"]
    assert lost(backup, "script.settings")[0].detail["names"] == ["Every night"]
    assert lost(backup, "field.computed")[0].subject == f"field:{computed}"
    assert list(backup.apps()) == [("com.example.app", "An app", "1.2")]


def test_the_values_of_a_field_of_an_app_and_options_that_are_gone(read: Read) -> None:
    jira, _, _, app = two_people()
    odd = jira.custom_field("Odd", "com.example.app:thing")
    area = jira.custom_field("Area", "select", ["One"])
    rank = jira.custom_field("Rank", f"{AGILE}gh-lexo-rank")
    issue = jira.issue(app, "One", fields={odd: "as it is", area: "424242"})
    jira.table(
        "AO_60DB71_LEXORANK",
        FIELD_ID=int(rank.removeprefix("customfield_")),
        ISSUE_ID=int(issue),
        TYPE=1,
        RANK="0|i0001:",
    )
    backup = read(jira)
    assert issues_of(backup)[issue].fields == {odd: "as it is", area: "424242", rank: "0|i0001:"}
    assert lost(backup, "field.of_app")[0].detail["values"] == 1
    assert lost(backup, "field.option_missing")[0].detail == {"values": 1}
