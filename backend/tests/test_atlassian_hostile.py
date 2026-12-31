"""Backups made to hurt who reads them: small files that say very much. Each is refused, or read
in the time and the memory its size deserves. What is made up here no Confluence and no Jira
writes; that what they do write is still read is in the tests of the two readers."""

import io
import json
import struct
import time
import zipfile
import zlib
from collections.abc import Callable, Iterable
from pathlib import Path
from types import SimpleNamespace

import pytest

from syna.atlassian_import import archive as archive_module
from syna.atlassian_import import room
from syna.atlassian_import.archive import (
    LIMITS,
    Archive,
    ArchiveRejected,
    Element,
    Index,
    elements,
    fingerprint,
    open_archive,
)
from syna.atlassian_import.jira import backup as jira_module
from syna.atlassian_import.jira import workflow_xml
from syna.atlassian_import.jira.backup import JiraReader
from syna.atlassian_import.jira.backup import open_backup as open_jira
from syna.storage.backend import DiskUsage

# --- ZIPs -------------------------------------------------------------------


class Zip:
    """A ZIP written by hand, whose list of files may say what it likes."""

    def __init__(self) -> None:
        self.body = b""
        self.list = b""
        self.records = 0

    def data(self, content: bytes, extra: bytes = b"") -> tuple[int, int, int, int]:
        """Writes the bytes of a file: where they are, packed size, size and checksum."""
        pack = zlib.compressobj(9, zlib.DEFLATED, -15)
        packed = pack.compress(content) + pack.flush()
        at, crc = len(self.body), zlib.crc32(content)
        self.body += struct.pack(
            *("<4s5H3I2H", b"PK\3\4", 20, 0x800, 8, 0, 0x21, crc, len(packed), len(content)),
            *(1, len(extra)),
        )
        self.body += b"x" + extra + packed
        return at, len(packed), len(content), crc

    def name(self, name: str, at: int, packed: int, size: int, crc: int) -> None:
        """Adds a file to the list."""
        raw, extra = name.encode(), b""
        if at >= 2**32:
            extra, at = struct.pack("<HHQ", 1, 8, at), 0xFFFFFFFF
        self.list += struct.pack(
            *("<4s6H3I5H2I", b"PK\1\2", 20, 20, 0x800, 8, 0, 0x21, crc, packed, size),
            *(len(raw), len(extra), 0, 0, 0, 0, at),
        )
        self.list += raw + extra
        self.records += 1

    def file(self) -> io.BytesIO:
        end = struct.pack(
            *("<4s4H2IH", b"PK\5\6", 0, 0, self.records, self.records, len(self.list)),
            *(len(self.body), 0),
        )
        return io.BytesIO(self.body + self.list + end)


def opened(source: io.BytesIO, folder: Path) -> Archive:
    return open_archive(source, Index.of(folder, "test", "", fingerprint(source)), LIMITS)


def refused(code: str, work: Callable[[], object]) -> None:
    with pytest.raises(ArchiveRejected) as raised:
        work()
    assert raised.value.code == code


def test_files_that_share_their_bytes_are_refused(tmp_path: Path) -> None:
    one = Zip()
    where = one.data(b"\0" * 1_000_000)
    for number in range(50):
        one.name(f"attachments/{number}", *where)
    refused("import.archive_suspicious", lambda: opened(one.file(), tmp_path))


def test_a_file_that_holds_the_ones_after_it_is_refused(tmp_path: Path) -> None:
    # The first is not compressed, and what it holds is the second with its header.
    one = Zip()
    inner = one.data(b"\0" * 100_000)
    one.name("inner", *inner)
    one.name("outer", inner[0] + 1, inner[1], 100_000, inner[3])
    refused("import.archive_suspicious", lambda: opened(one.file(), tmp_path))


@pytest.mark.parametrize("beyond", [10, 2**40, 2**63 + 5])
def test_a_file_that_is_not_before_the_list_is_refused(tmp_path: Path, beyond: int) -> None:
    one = Zip()
    at, packed, size, crc = one.data(b"abc" * 100)
    one.name("a", at + beyond, packed, size, crc)
    refused("import.archive_suspicious", lambda: opened(one.file(), tmp_path))


def test_an_archive_of_files_that_all_shrink_too_much_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def files(content: bytes) -> io.BytesIO:
        one = Zip()
        for number in range(8):
            one.name(f"attachments/{number}", *one.data(content))
        return one.file()

    monkeypatch.setattr(archive_module, "_WHOLE_RATIO", (2**20, 150))
    # None of them is suspicious by itself: a drawing of one colour is like that.
    refused("import.archive_suspicious", lambda: opened(files(b"\0" * 300_000), tmp_path))
    text = b"".join(b"%d, and then %d. " % (n, n * n) for n in range(20_000))
    assert len(list(opened(files(text), tmp_path).paths())) == 8


# --- XML --------------------------------------------------------------------


def read(xml: bytes, **options: object) -> list[Element]:
    return list(elements(io.BytesIO(xml), **options))  # type: ignore[arg-type]


def test_attributes_count_as_much_as_text(monkeypatch: pytest.MonkeyPatch) -> None:
    child = b"<c " + b" ".join(b'a%d="%d"' % (n, n) for n in range(100)) + b"/>"
    xml = b"<r><o>" + child * 300 + b"</o></r>"
    (one,) = read(xml)
    assert len(one.children) == 300
    monkeypatch.setattr(archive_module, "MAX_MEMORY", 1_000_000)
    refused("atlassian_import.xml_too_complex", lambda: read(xml))


def test_elements_with_nothing_in_them_count_too(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(archive_module, "MAX_MEMORY", 1_000_000)
    refused("atlassian_import.xml_too_complex", lambda: read(b"<r><o>" + b"<a/>" * 9000 + b"</o>"))
    # Also when each is small, and all of them come out of one long read.
    refused("atlassian_import.xml_too_complex", lambda: read(b"<r>" + b"<a/>" * 9000 + b"</r>"))
    # And not when they are taken one after the other.
    monkeypatch.setattr(archive_module, "_READ", 4096)
    assert len(read(b"<r>" + b"<a/>" * 9000 + b"</r>")) == 9000


def test_what_stands_around_is_counted_and_let_go(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(archive_module, "_READ", 4096)
    monkeypatch.setattr(archive_module, "MAX_MEMORY", 300_000)
    # Thousands of empty tables are nothing to keep.
    assert read(b"<r>" + b'<t a="1"/>' * 9000 + b"</r>", depth=2) == []


def test_one_wide_character_makes_a_text_four_times_as_large(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(archive_module, "MAX_MEMORY", 2_500_000)
    plain = b"<o>" + b"x" * 1_000_000 + b"</o>"
    assert len(read(b"<r>" + plain + b"</r>")) == 1
    wide = plain.replace(b"</o>", "😀</o>".encode())
    refused("atlassian_import.xml_too_complex", lambda: read(b"<r>" + wide + b"</r>"))


def test_a_tag_of_nothing_but_attributes_stops_before_it_is_parsed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(archive_module, "_READ", 4096)
    monkeypatch.setattr(archive_module, "MAX_ATTRIBUTES", 5_000)
    xml = b"<r><o " + b" ".join(b'a%d=""' % n for n in range(6_000)) + b"/></r>"
    refused("atlassian_import.xml_too_complex", lambda: read(xml))
    # As many of them in many tags are a backup like any other.
    assert len(read(b"<r>" + b'<o a="1" b="2"/>' * 6_000 + b"</r>")) == 6_000


def test_names_are_not_endless(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(archive_module, "MAX_NAMES", 200_000)
    names = b"".join(b"<n%d/>" % n for n in range(3_000))
    for xml in (b"<r>" + names + b"</r>", b"<r><o>" + names + b"</o></r>"):
        # The parser remembers them whoever skips them.
        refused("atlassian_import.xml_too_complex", lambda xml=xml: read(xml))
        refused("atlassian_import.xml_too_complex", lambda xml=xml: read(xml, skim=lambda *_: True))


def test_what_is_skipped_is_not_endlessly_deep() -> None:
    xml = b"<r><o>" + b"<a>" * 5_000 + b"</a>" * 5_000 + b"</o></r>"
    refused("atlassian_import.xml_too_complex", lambda: read(xml, skim=lambda *_: True))


@pytest.mark.parametrize(
    "declared", [b'<!ATTLIST o a CDATA "%s">' % (b"x" * 1000), b"<!ELEMENT o ANY>"]
)
def test_an_xml_that_declares_anything_is_refused(declared: bytes) -> None:
    # A value given here is in every element, and none of them says it.
    xml = b"<!DOCTYPE r [" + declared + b"]><r><o/><o/></r>"
    refused("atlassian_import.xml_entities", lambda: read(xml))
    # Workflows name a DTD, which nobody fetches.
    assert len(read(b'<!DOCTYPE r PUBLIC "a" "http://example.com/a.dtd"><r><o/></r>')) == 1


@pytest.mark.parametrize("name", ["zlib_codec", "punycode", "idna", "unicode_escape", "utf-7"])
def test_an_encoding_that_is_not_one_is_not_used(name: str) -> None:
    declaration = f'<?xml version="1.0" encoding="{name}"?>'.encode()
    (one,) = read(declaration + rb"<r><o>caff\u00e8 xn--a-1- +AGE-</o></r>")
    assert one.text == r"caff\u00e8 xn--a-1- +AGE-"


def test_an_old_encoding_is_still_read() -> None:
    (one,) = read('<?xml version="1.0" encoding="ISO-8859-1"?><r><o>caffè</o></r>'.encode("latin1"))
    assert one.text == "caffè"


def test_a_long_tag_late_in_a_long_file_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """The parser does not say where it is while it waits for the end of a tag, and that is not
    the start of the file."""
    monkeypatch.setattr(archive_module, "_READ", 4096)
    monkeypatch.setattr(archive_module, "MAX_TAG", 200_000)
    rows = b'<o a="1"/>' * 50_000
    long = b'<o a="' + b"x" * 50_000 + b'"/>'
    assert len(read(b"<r>" + rows + long + rows + b"</r>")) == 100_001
    refused(
        "atlassian_import.xml_too_complex",
        lambda: read(b"<r>" + rows + long.replace(b"x", b"x" * 5) + rows + b"</r>"),
    )


# --- The disk ---------------------------------------------------------------


def test_rows_with_much_text_do_not_wait_for_each_other(tmp_path: Path) -> None:
    index = Index.of(tmp_path, "test", "CREATE TABLE t (a, b)", "one")
    before = index.path.stat().st_size
    for number in range(40):
        index.add("t", (number, "x" * 2_000_000))
    # More than what is kept in memory of a page is on the disk already.
    assert index.path.stat().st_size > before
    index.close()


def test_the_index_stops_before_the_disk_is_full(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    index = Index.of(tmp_path, "test", "CREATE TABLE t (a)", "one")
    nearly = SimpleNamespace(free=archive_module.KEPT_FREE - 1)
    monkeypatch.setattr(archive_module.shutil, "disk_usage", lambda _: nearly)

    def fill() -> None:
        for number in range(archive_module._ROWS_AT_ONCE):
            index.add("t", (number,))

    refused("atlassian_import.no_room", fill)
    index.close()


async def test_there_has_to_be_room_for_what_comes(monkeypatch: pytest.MonkeyPatch) -> None:
    class Disk:
        usage: DiskUsage | None = DiskUsage(10 * 2**40, archive_module.KEPT_FREE + 1000)

        async def disk_usage(self) -> DiskUsage | None:
            return self.usage

    disk = Disk()
    monkeypatch.setattr(room, "get_storage", lambda: disk)
    await room.require_room()
    await room.require_room(1000)
    with pytest.raises(ArchiveRejected) as raised:
        await room.require_room(1001)
    assert raised.value.code == "atlassian_import.no_room"
    # Somewhere else, as a bucket: nobody can say how much there is.
    disk.usage = None
    await room.require_room(2**60)


# --- Jira -------------------------------------------------------------------


def project(number: int = 1, **more: object) -> str:
    return row("Project", id=number, key=f"P{number}", name="P", counter=1, **more)


def issue(number: int, **more: object) -> str:
    said: dict[str, object] = {"project": 1, "type": "1", "status": "1", "summary": "s"}
    return row("Issue", id=number, number=number, **(said | more))


def row(kind: str, **values: object) -> str:
    return f"<{kind} " + " ".join(f'{name}="{value}"' for name, value in values.items()) + "/>"


def field(number: int, kind: str = "textfield") -> str:
    key = f"com.atlassian.jira.plugin.system.customfieldtypes:{kind}"
    return row("CustomField", id=number, name=f"f{number}", customfieldtypekey=key)


def scheme(kind: str, of: int, target: int) -> str:
    return row(
        "NodeAssociation",
        sourceNodeId=of,
        sourceNodeEntity="Project",
        sinkNodeId=target,
        sinkNodeEntity=kind,
        associationType="ProjectScheme",
    )


def workflow(name: str, body: str) -> str:
    text = f"<![CDATA[<workflow>{body}</workflow>]]>"
    return f'<Workflow id="1" name="{name}"><descriptor>{text}</descriptor></Workflow>'


def step(number: int, meta: str = "") -> str:
    status = f'<meta name="jira.status.id">{number}</meta>'
    return f'<step id="{number}" name="s">{status}{meta}</step>'


def jira(folder: Path, rows: Iterable[str], tables: str | None = None) -> JiraReader:
    source = io.BytesIO()
    with zipfile.ZipFile(source, "w") as made:
        text = "\n".join(rows)
        made.writestr("entities.xml", f"<entity-engine-xml>{text}</entity-engine-xml>")
        if tables is not None:
            made.writestr("activeobjects.xml", f"<backup>{tables}</backup>")
    return open_jira(source, folder)


def everything(backup: JiraReader) -> int:
    count = sum(1 for _ in (*backup.groups(), *backup.fields(), *backup.lost()))
    for one in backup.projects():
        for found in backup.issues(one.id):
            count += 1 + sum(1 for _ in backup.comments(found.id))
    return count


DEEP = "[" * 100_000


def test_json_that_nests_without_end_is_not_json(tmp_path: Path) -> None:
    backup = jira(
        tmp_path,
        [
            project(),
            issue(1),
            row("Action", id=5, issue=1, type="comment", body="for the team"),
            row("EntityProperty", id=1, entityId=5, propertyKey="sd.public.comment", value=DEEP),
            row("OSPropertyEntry", id=1, propertyKey="com.onresolve.jira.x"),
            row("OSPropertyText", id=1, value=DEEP),
        ],
    )
    # What cannot be read is not for everybody.
    (comment,) = backup.comments("1")
    assert comment.visible_to is not None
    assert [script["content"] for script in backup.scripts()] == [DEEP]


@pytest.mark.parametrize("number", ["1e999", "-inf", "nan"])
def test_a_number_that_is_none_is_told(tmp_path: Path, number: str) -> None:
    value = row("CustomFieldValue", id=1, issue=1, customfield=1, numbervalue=number)
    backup = jira(tmp_path, [project(), issue(1), field(1, "version"), value])
    (found,) = backup.issues("1")
    assert found.fields == {}
    assert [one.subject for one in backup.lost() if one.code == "row.broken"] == [
        "table:CustomFieldValue"
    ]


def test_a_file_weighs_what_the_archive_says(tmp_path: Path) -> None:
    source = io.BytesIO()
    with zipfile.ZipFile(source, "w") as made:
        rows = [project(), issue(1)]
        rows += [row("FileAttachment", id=n, issue=1, filename="a", filesize=1) for n in (7, 8)]
        made.writestr("entities.xml", f"<entity-engine-xml>{''.join(rows)}</entity-engine-xml>")
        made.writestr("data/attachments/P1/10000/P1-1/7", b"x" * 5000)
    sizes = {one.id: one.size for one in open_jira(source, tmp_path).attachments("1")}
    assert sizes == {"7": 5000, "8": 1}


def nested(depth: int) -> list[str]:
    """A group in a group in a group, each with somebody."""
    rows = [
        project(),
        row("Directory", id=1, active=1, position=0),
        row("DirectoryAttribute", directoryId=1, name="useNestedGroups", value="true"),
    ]
    for n in range(depth):
        rows += [
            row("Group", id=n, groupName=f"g{n}", active=1, directoryId=1),
            row("User", id=n, userName=f"u{n}", active=1, directoryId=1),
            row("ApplicationUser", id=n, userKey=f"u{n}", lowerUserName=f"u{n}"),
        ]
        for kind, child in (("GROUP_USER", f"u{n}"), ("GROUP_GROUP", f"g{n + 1}")):
            said = {"membershipType": kind, "lowerParentName": f"g{n}", "lowerChildName": child}
            rows.append(row("Membership", id=n, directoryId=1, **said))
    return rows


def ways(times: int) -> str:
    """An action that leads back to where it started in many ways, from many statuses."""
    steps = "".join(map(step, range(1, times)))
    back = '<unconditional-result step="-1"/>' * times
    action = f'<action id="1" name="a"><results>{back}</results></action>'
    return f"<steps>{steps}</steps><global-actions>{action}</global-actions>"


@pytest.mark.parametrize(
    ("limits", "rows"),
    [
        ({"_MOST_ROWS": 20, "_NESTED_TIMES": 3}, nested(40)),
        (
            {"_MOST_PAIRS": 300},
            [project(), issue(1)]
            + [row("LicenseRoleGroup", id=n, licenseRoleName="a", groupId=n) for n in range(20)]
            + [
                row("SchemePermissions", id=n, scheme=n, type="applicationRole", parameter="a")
                for n in range(20)
            ],
        ),
        ({"_MOST_PAIRS": 20}, [project(), *(issue(n, type=f"t{n}") for n in range(1, 40))]),
        (
            {},
            [project(), issue(1)]
            + [row("ProjectKey", id=n, projectId=1, projectKey=f"OLD{n}") for n in range(101)],
        ),
        (
            {"_MOST_ROWS": 30},
            [project(), issue(1)] + [row("Label", id=n, issue=1, label=f"l{n}") for n in range(31)],
        ),
        ({"_MOST_SETTINGS": 10_000}, [project(n) for n in range(1, 30)]),
        ({"_MOST_NAMES": 30}, [project(), *(row("Action", id=n, type=n) for n in range(40))]),
        (
            {"_MOST_PROPERTIES": 30},
            [project()]
            + [row("OSPropertyEntry", id=n, propertyKey="com.onresolve.x") for n in range(40)],
        ),
        ({}, [project(), *(row("Directory", id=n, active=1) for n in range(1001))]),
    ],
    ids=[
        *("groups in groups", "applications", "types", "old keys", "one issue"),
        *("settings", "kinds", "properties", "directories"),
    ],
)
def test_what_a_few_rows_multiply_is_refused(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    limits: dict[str, int],
    rows: list[str],
) -> None:
    everything(jira(tmp_path / "small", rows[:12]))
    for name, value in limits.items():
        monkeypatch.setattr(jira_module, name, value)
    refused("atlassian_import.xml_too_complex", lambda: everything(jira(tmp_path / "large", rows)))


def test_options_for_every_project_of_every_field_are_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = [*(project(n) for n in range(1, 21)), field(1, "select")]
    rows.append(row("CustomFieldOption", id=1, customfield=1, customfieldconfig=1, value="a"))
    for n in range(20):
        # For all, but one that has its own.
        for of, more in ((n, {}), (n + 100, {"project": 1})):
            said = {"key": f"customfield_{n}", "fieldconfigscheme": of}
            rows.append(row("ConfigurationContext", id=of, **said, **more))
            said = {"fieldconfigscheme": of, "fieldconfiguration": of}
            rows.append(row("FieldConfigSchemeIssueType", id=of, **said))
    (one,) = jira(tmp_path / "small", rows).fields()
    assert one.options[0]["projects"] == [str(n) for n in range(2, 21)]
    monkeypatch.setattr(jira_module, "_MOST_PAIRS", 100)
    backup = jira(tmp_path / "large", rows)
    refused("atlassian_import.xml_too_complex", lambda: list(backup.fields()))


def test_the_text_of_one_issue_has_an_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [project(), field(1), field(2)]
    for n in (1, 2, 3):
        rows += [
            issue(n),
            row("CustomFieldValue", id=n, issue=n, customfield=1, stringvalue="a" * 4000),
        ]
        rows += [
            row("Action", id=n * 10 + m, issue=n, type="comment", body="b" * 4000) for m in range(3)
        ]
    backup = jira(tmp_path, rows)
    monkeypatch.setattr(jira_module, "_MOST_TEXT", 10_000)
    # Of each, not of all of them.
    assert [len(one.fields["customfield_1"]) for one in backup.issues("1")] == [4000] * 3
    refused("atlassian_import.xml_too_complex", lambda: list(backup.comments("2")))
    monkeypatch.setattr(jira_module, "_MOST_TEXT", 3_000)
    refused("atlassian_import.xml_too_complex", lambda: list(backup.issues("1")))


def test_issues_with_many_rows_are_the_same_a_few_at_a_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = [project(), field(1, "multiselect"), field(2)]
    for n in range(1, 30):
        rows.append(issue(n))
        for m in range(n % 7):
            rows += [
                row("CustomFieldValue", id=n * 10 + m, issue=n, customfield=1, stringvalue=m % 3),
                row("Label", id=n * 10 + m, issue=n, label=f"l{m}"),
            ]
    backup = jira(tmp_path, rows)
    whole = list(backup.issues("1"))
    assert whole[3].fields == {"customfield_1": ["0", "1", "2"]}
    for most in (1, 5, 30):
        monkeypatch.setattr(jira_module, "_ROWS_AT_ONCE", most)
        assert list(backup.issues("1")) == whole


def test_a_workflow_that_multiplies_itself_is_broken(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = [project(), issue(1), workflow("W", ways(40))]
    whole = next(one for one in jira(tmp_path / "small", rows).workflows() if one.name == "W")
    assert len(whole.transitions) == 1560
    monkeypatch.setattr(workflow_xml, "MAX_WEIGHT", 1000)
    codes = [one.code for one in jira(tmp_path / "large", rows).lost()]
    assert "workflow.broken" in codes


def test_the_name_of_a_table_is_not_read_again_for_each_row(tmp_path: Path) -> None:
    rows = "<row><integer>1</integer></row>" * 5000
    table = f'<data tableName="{"a" * 500_000}"><column name="ID"/>{rows}</data>'
    began = time.process_time()
    (one,) = (one for one in jira(tmp_path, [project()], table).lost() if "AAA" in one.subject)
    assert one.detail["rows"] == 5000
    assert len(one.subject) < 300
    # It took four seconds.
    assert time.process_time() - began < 2


# What grows with the product of two things of the file, when it is not read with care.
def many_levels(n: int) -> list[str]:
    rows = [row("SchemeIssueSecurityLevels", id=i, name="l", scheme=2) for i in range(n)]
    return rows + [project(i) for i in range(1, n)]


def many_archived(n: int) -> list[str]:
    return [project(), *(issue(i, archived="Y", security=i) for i in range(1, n * 4))]


def many_statuses(n: int) -> list[str]:
    meta = '<meta name="jira.permission.browse.group">g</meta>'
    steps = "".join(step(i, meta) for i in range(1, n))
    return [
        project(),
        workflow("W", f"<steps>{steps}</steps>"),
        row("WorkflowSchemeEntity", id=1, scheme=1, workflow="W", issuetype=0),
        scheme("WorkflowScheme", 1, 1),
        *(issue(i, status=i % n) for i in range(1, n * 6)),
    ]


def many_selects(n: int) -> list[str]:
    return [
        *(project(), issue(1)),
        *(field(i, "select") for i in range(1, n)),
        *(
            row("CustomFieldValue", id=i, issue=i, customfield=i % n, stringvalue="v")
            for i in range(1, n * 20)
        ),
    ]


def many_values(n: int) -> list[str]:
    return [project(), issue(1), field(1)] + [
        row("CustomFieldValue", id=i, issue=1, customfield=1, stringvalue=f"v{i}")
        for i in range(n * 12)
    ]


def many_contexts(n: int) -> list[str]:
    rows = [project(), field(1, "select")]
    rows.append(row("CustomFieldOption", id=1, customfield=1, customfieldconfig=1, value="a"))
    for i in range(n):
        rows += [
            row("ConfigurationContext", id=i, key=f"customfield_{i}", fieldconfigscheme=i),
            row("FieldConfigSchemeIssueType", id=i, fieldconfigscheme=i, fieldconfiguration=i),
        ]
    return rows


@pytest.mark.parametrize(
    "rows",
    [many_levels, many_archived, many_statuses, many_selects, many_values, many_contexts],
)
def test_twice_the_rows_take_twice_the_time(
    tmp_path: Path, rows: Callable[[int], list[str]]
) -> None:
    def seconds(n: int) -> float:
        began = time.process_time()
        everything(jira(tmp_path / str(n), rows(n)))
        return time.process_time() - began

    seconds(10)
    # Four times as many: about four times as long, and sixteen for what is multiplied.
    few, many = seconds(400), seconds(1600)
    assert many < 8 * few or many < 0.5


def test_a_setting_is_kept_as_it_was_written(tmp_path: Path) -> None:
    """Of two schemes of the same kind nobody can say which one holds, whatever their order."""
    rows = [project(1), project(2), project(3)]
    rows += [scheme("PermissionScheme", 1, 5), scheme("PermissionScheme", 1, 5)]
    rows += [scheme("PermissionScheme", 2, 5), scheme("PermissionScheme", 2, 6)]
    rows += [
        row("SchemePermissions", id=n, scheme=n, permissionKey="BROWSE_PROJECTS", type="lead")
        for n in (5, 6)
    ]
    backup = jira(tmp_path, rows)
    assert [len(one.grants) for one in backup.projects()] == [1, 0, 0]
    told = {
        one.subject: json.loads(json.dumps(one.detail))
        for one in backup.lost()
        if one.code == "permission.no_scheme"
    }
    assert told == {"project:2": {"two_schemes": True}, "project:3": {"two_schemes": False}}
