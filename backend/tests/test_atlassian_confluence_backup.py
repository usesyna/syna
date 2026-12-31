"""Reading a backup of Confluence: the archive it is in, and what the reader makes of it."""

import io
import os
import random
import threading
import warnings
import zipfile
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from syna.atlassian_import import archive as archive_module
from syna.atlassian_import.archive import (
    LIMITS,
    ArchiveRejected,
    Damaged,
    Element,
    Index,
    Limits,
    elements,
    fingerprint,
    open_archive,
)
from syna.atlassian_import.confluence import backup as backup_module
from syna.atlassian_import.confluence.backup import ConfluenceBackup, open_backup
from syna.atlassian_import.model import Content, Holder, HolderKind, Lost, Restriction, Text
from tests.atlassian_support import START, FakeConfluence, Raw, Ref

STYLES = ["hibernate", "stream", "names"]


# --- The archive ------------------------------------------------------------


def zipped(*files: tuple[str | zipfile.ZipInfo, bytes]) -> io.BytesIO:
    buffer = io.BytesIO()
    with warnings.catch_warnings():
        # Two entries with the same name are what is wanted here.
        warnings.simplefilter("ignore")
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as made:
            for name, data in files:
                made.writestr(name, data)
    return buffer


def parsed(xml: bytes, **options: object) -> list[Element]:
    return list(elements(io.BytesIO(xml), **options))  # type: ignore[arg-type]


def test_unsafe_entries_of_a_zip_are_left_out_and_told(tmp_path: Path) -> None:
    link = zipfile.ZipInfo("link")
    link.create_system, link.external_attr = 3, 0o120777 << 16
    source = zipped(
        ("wiki/entities.xml", b"<r/>"),
        ("../up", b"x"),
        ("/etc/shadow", b"x"),
        ("a/b", b"one"),
        ("a/b", b"two"),
        (link, b"/etc/passwd"),
        ("empty", b""),
        ("caffè.txt", b"c"),
    )
    index = Index.of(tmp_path, "test", "", fingerprint(source))
    archive = open_archive(source, index)
    assert [path for path, _ in archive.paths()] == [
        "a/b",
        "caffè.txt",
        "empty",
        "wiki/entities.xml",
    ]
    assert len(list(archive.skipped())) == 4
    # Also a level down: people put the folder in the ZIP, and not what is in it.
    assert archive.find("entities.xml") == "wiki/entities.xml"
    assert archive.open("a/b").read() == b"one"
    assert archive.open("empty").read() == b""
    index.close()


def test_a_folder_never_leads_outside(tmp_path: Path) -> None:
    folder = tmp_path / "backup"
    (folder / "attachments").mkdir(parents=True)
    (folder / "attachments" / "1").write_bytes(b"mine")
    secret = tmp_path / "secret"
    secret.write_text("secret")
    (folder / "link").symlink_to(secret)
    (folder / "all").symlink_to(tmp_path)
    index = Index.of(tmp_path / "index", "test", "", fingerprint(folder))
    archive = open_archive(folder, index)
    assert [path for path, _ in archive.paths()] == ["attachments/1"]
    assert {issue.path for issue in archive.skipped()} == {"link", "all"}
    # Swapped for a link after the list was made.
    os.unlink(folder / "attachments" / "1")
    (folder / "attachments" / "1").symlink_to(secret)
    with pytest.raises(Damaged):
        archive.open("attachments/1")
    index.close()


def test_a_zip_that_is_cut_or_damaged(tmp_path: Path) -> None:
    data = random.Random(1).randbytes(300_000)
    whole = zipped(("file", data)).getvalue()
    for broken in (whole[:-30], b"hello" * 100, b""):
        with pytest.raises(ArchiveRejected) as refused:
            open_backup(io.BytesIO(broken), tmp_path)
        assert refused.value.code == "import.archive_not_zip"
    source = io.BytesIO(whole[:100_000] + b"\0" * 50 + whole[100_050:])
    index = Index.of(tmp_path, "test", "", fingerprint(source))
    with pytest.raises(Damaged):
        open_archive(source, index).open("file").read()
    index.close()


@pytest.mark.parametrize(
    ("files", "limits", "code"),
    [
        ([("entities.xml", b" " * 30_000_000)], LIMITS, "import.archive_suspicious"),
        ([("a", b"1"), ("b", b"2"), ("c", b"3")], Limits(2, 100), "import.archive_too_many_files"),
        ([("a", b"1" * 200)], Limits(2, 100), "import.archive_too_large"),
    ],
)
def test_what_is_too_much_is_refused(
    tmp_path: Path, files: list[tuple[str, bytes]], limits: Limits, code: str
) -> None:
    source = zipped(*files)
    index = Index.of(tmp_path, "test", "", fingerprint(source))
    with pytest.raises(ArchiveRejected) as refused:
        open_archive(source, index, limits)
    index.close()
    assert refused.value.code == code


@pytest.mark.parametrize(
    "xml",
    [
        b'<!DOCTYPE r [<!ENTITY a "b">]><r><o>&a;</o></r>',
        b'<!DOCTYPE r [<!ENTITY % a SYSTEM "file:///etc/passwd">]><r/>',
    ],
)
def test_xml_that_declares_entities_is_refused(xml: bytes) -> None:
    with pytest.raises(ArchiveRejected) as refused:
        parsed(xml)
    assert refused.value.code == "atlassian_import.xml_entities"


def test_xml_that_is_cut_is_refused() -> None:
    with pytest.raises(ArchiveRejected) as refused:
        parsed(b"<r><o>one</o><o>tw")
    assert refused.value.code == "atlassian_import.xml_broken"


def test_what_no_xml_may_have_is_cleaned_wherever_it_is_cut(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    xml = (
        b'<?xml version="1.0" encoding="UTF-8"?>\n<r>' + b" " * 1100 + b'<o a="x&#0;y">'
        b"<p><![CDATA[a\x0bb\x01c&#0; ]] > \xed\xa0\xbd\xed\xb8\x80 \xed\xa0\xbd!]]>\n </p>"
        b"<q>&#55357;&#56832;|&#1;t&amp;&lt;</q><e/><c><![CDATA[]]></c>"
        b"<n>pre<![CDATA[x]]]]><![CDATA[>y]]>post</n></o></r>"
    )
    expected = None
    for piece in (1 << 20, 1, 2, 3, 5, 7, 64):
        monkeypatch.setattr(archive_module, "_READ", piece)
        (one,) = parsed(xml)
        found = (one.attributes, {child.name: child.text for child in one.children})
        expected = expected or found
        assert found == expected
    assert expected is not None
    texts = expected[1]
    assert "\x0b" not in (texts["p"] or "")
    assert "😀" in (texts["p"] or "")
    assert texts["q"] == "😀|t&<"
    assert (texts["e"], texts["c"]) == (None, "")
    assert texts["n"] == "prex]]>ypost"


def test_skim_is_told_what_is_around() -> None:
    xml = b'<b><d t="big"><row><i>1</i></row></d><d t="small"><row><i>2</i></row></d></b>'
    rows = parsed(xml, depth=2, skim=lambda _, __, inside: inside[-1].get("t") == "big")
    assert [len(row.children) for row in rows] == [0, 1]


def test_an_index_is_used_again_only_for_the_same_backup(tmp_path: Path) -> None:
    index = Index.of(tmp_path, "test", "CREATE TABLE t (a)", "one")
    index.add("t", (1,))
    index.finish()
    index.close()
    again = Index.of(tmp_path, "test", "CREATE TABLE t (a)", "one")
    assert again.complete
    assert list(again.rows("SELECT a FROM t")) == [(1,)]
    again.close()
    other = Index.of(tmp_path, "test", "CREATE TABLE t (a)", "two")
    assert not other.complete
    assert not list(other.rows("SELECT a FROM t"))
    other.close()
    # One that was not finished says nothing about the backup.
    assert not list(tmp_path.glob("test*"))


# --- The reader -------------------------------------------------------------


@pytest.fixture
def opened(tmp_path: Path):
    """Opens a backup, each in an index of its own."""
    backups: list[ConfluenceBackup] = []

    def open_(wiki: FakeConfluence, **options: object) -> ConfluenceBackup:
        shuffle = options.pop("shuffle", None)
        source = options.pop("source", None) or io.BytesIO(wiki.zip(shuffle=shuffle))  # type: ignore[arg-type]
        backup = open_backup(source, tmp_path / f"index{len(backups)}", **options)  # type: ignore[arg-type]
        backups.append(backup)
        return backup

    yield open_
    for backup in backups:
        backup.close()


def pages(backup: ConfluenceBackup, space: str) -> dict[str, Content]:
    found = list(backup.contents(space))
    assert len({page.id for page in found}) == len(found)
    seen: set[str] = set()
    for page in found:
        assert page.parent_id is None or page.parent_id in seen
        seen.add(page.id)
    return {page.title: page for page in found}


def told(backup: ConfluenceBackup) -> Counter[str]:
    """How many of each code are lost."""
    numbers: Counter[str] = Counter()
    for one in backup.lost():
        numbers[one.code] += one.detail.get("count", 1)
    return numbers


def entry(backup: ConfluenceBackup, code: str) -> Lost:
    (found,) = [one for one in backup.lost() if one.code == code]
    return found


def holders(page: Content, mode: str = "view") -> list[set[str]]:
    """Who each restriction of a page names, in a word each."""
    return [
        {f"{one.kind.value}:{one.value}" if one.value else one.kind.value for one in kept.holders}
        for kept in page.restrictions
        if kept.mode == mode
    ]


@pytest.mark.parametrize("style", STYLES)
def test_a_whole_wiki_is_read_whatever_the_order(opened, style: str) -> None:
    wiki = FakeConfluence(style=style)
    anna = wiki.user("Anna", name="Anna Verdi", email="anna@example.com")
    wiki.user("bruno")
    wiki.group("staff", "Anna", "bruno")
    space = wiki.space(
        "DEV", "Development", view=["group:staff"], description="Our work", by="Anna"
    )
    home = wiki.page(space, "Home", by="Anna", position=0)
    wiki.home(space, home)
    first = "<p>one</p><![CDATA[x]]>" + "long " * 100
    page = wiki.page(space, "Plans", first, parent=home, by="Anna", note="start")
    old = wiki.edit(page, "<p>two</p>", title="Better plans", by="bruno", note="better")
    wiki.label(page, "draft-ideas")
    wiki.label(page, "ours", prefix="team")
    wiki.label(page, "secret", prefix="my", by="bruno")
    wiki.restrict(page, "view", "user:Anna", "group:staff")
    wiki.restrict(page, "edit", "user:Anna")
    question = wiki.comment(page, "<p>Why?</p>", by="bruno", marker="m-1", quote="two")
    answer = wiki.comment(page, "<p>So</p>", by="Anna", parent=question)
    wiki.property(question, "status", "resolved")
    file = wiki.attach(page, "plan.txt", b"first", by="Anna", note="v1")
    wiki.attach(page, "plan.txt", b"second one", by="bruno", note="v2")
    post = wiki.blog(space, "We are open", by="Anna")
    template = wiki.template("Minutes", "<p>Who</p>", space=space, description="For meetings")

    seen = []
    for shuffle in (None, 1, 2, 3):
        backup = opened(wiki, shuffle=shuffle)
        assert (backup.product, backup.product_version, backup.scope) == (
            "confluence",
            "8.5.6",
            "site",
        )
        assert backup.base_url == "https://wiki.example.com"
        # The export says it to the second.
        assert backup.created_at == wiki.now
        (dev,) = backup.spaces()
        everything = list(backup.contents(space))
        seen.append(
            (
                dev,
                everything,
                list(backup.people()),
                list(backup.groups()),
                [list(backup.versions(one.id)) for one in everything],
                [list(backup.comments(one.id)) for one in everything],
                [list(backup.attachments(one.id)) for one in everything],
                list(backup.templates()),
                sorted(map(repr, backup.lost())),
            )
        )
    assert all(one == seen[0] for one in seen[1:])

    key = {"names": "anna"}.get(style, anna)
    assert dev.name == "Development"
    assert dev.home_page_id == home
    assert dev.by == key
    assert dev.description == Text("wiki", "Our work")
    assert [(one.permission, one.holder.value) for one in dev.grants] == [("VIEWSPACE", "staff")]
    people = {person.username: person for person in backup.people()}
    assert people["Anna"].key == key
    assert people["Anna"].name == "Anna Verdi"
    assert people["Anna"].email == "anna@example.com"
    assert people["Anna"].active
    (staff,) = backup.groups()
    assert staff.known
    assert staff.members == {key, people["bruno"].key}

    found = pages(backup, space)
    assert list(found) == ["Home", "Better plans", "We are open"]
    plans = found["Better plans"]
    assert plans == backup.content(page)
    assert (plans.kind, plans.parent_id, plans.version, plans.note) == ("page", home, 2, "better")
    assert (plans.by, plans.changed_by) == (key, people["bruno"].key)
    assert plans.labels == ("draft-ideas", "team:ours")
    assert holders(plans) == [{f"user:{key}", "group:staff"}]
    assert holders(plans, "edit") == [{f"user:{key}"}]
    assert found["We are open"].kind == "blog"
    assert found["We are open"].id == post
    assert backup.body(page) == Text("storage", "<p>two</p>")
    (version,) = backup.versions(page)
    assert (version.id, version.number, version.title, version.note) == (old, 1, "Plans", "start")
    assert version.by == key
    assert version.at == plans.at
    # The end of a CDATA in it is written apart in the XML, and is put back.
    assert backup.body(old) == Text("storage", first)

    asked, answered = backup.comments(page)
    assert (asked.id, asked.parent_id, asked.marker, asked.quote) == (question, None, "m-1", "two")
    assert asked.resolved
    assert not answered.resolved
    assert (answered.id, answered.parent_id, answered.body.text) == (answer, question, "<p>So</p>")
    (now,) = backup.attachments(page)
    (before,) = backup.attachment_versions(now.id)
    assert (now.id, now.name, now.version, now.size, now.note) == (file, "plan.txt", 2, 10, "v2")
    assert (before.version, before.size, before.media_type, before.present) == (
        1,
        5,
        "text/plain",
        True,
    )
    assert backup.open_attachment(now.id, 2).read() == b"second one"
    # By the file or by its version: whoever has one of the two finds it.
    assert backup.open_attachment(now.id, 1).read() == b"first"
    assert backup.open_attachment(before.id, 1).read() == b"first"
    (minutes,) = backup.templates()
    assert (minutes.id, minutes.space_id, minutes.name) == (template, space, "Minutes")
    lost = told(backup)
    assert lost["label.personal"] == 1
    assert not {"class.unknown", "attachment.missing", "body.missing", "person.unknown"} & set(lost)
    assert "secret" not in repr(list(backup.lost()))


def test_people_and_groups(opened) -> None:
    wiki = FakeConfluence()
    first = wiki.directory("Company")
    second = wiki.directory("Old")
    off = wiki.directory("Closed", active=False)
    wiki.user("anna", directory=first)
    wiki.user("gone", active=False, directory=first)
    wiki.user("closed", directory=off)
    wiki.user("left", account=False)
    wiki.group("inner", "anna", directory=first)
    wiki.group("staff", groups=["inner"], directory=first)
    # The same person in two directories: their groups are those of the first.
    wiki.group("admins", "anna", directory=second)
    wiki.group("shut", "closed", directory=off)
    backup = opened(wiki)
    active = {person.username: person.active for person in backup.people()}
    assert active == {"anna": True, "gone": False, "closed": False, "left": False}
    anna = wiki.key("anna")
    members = {group.name: group.members for group in backup.groups()}
    assert members == {
        "inner": {anna},
        "staff": {anna},
        "admins": frozenset(),
        "shut": frozenset(),
    }
    assert told(backup)["person.several_directories"] == 1


@pytest.mark.parametrize(
    ("nested", "answer", "inside"),
    [
        (True, None, True),
        (False, None, False),
        # The backup does not say it: only who knows the server can.
        (None, None, False),
        (None, True, True),
        (None, False, False),
        # What the backup says is not for anybody to change.
        (True, False, True),
        (False, True, False),
    ],
)
def test_groups_in_groups_count_only_where_somebody_says_so(
    opened, nested: bool | None, answer: bool | None, inside: bool
) -> None:
    wiki = FakeConfluence()
    wiki.directory(nested=nested)
    wiki.group("inner", "anna", "carla")
    wiki.group("outer", "bruno", "carla", groups=["inner"])
    # In a ring too.
    wiki.group("inner", groups=["outer"])
    backup = opened(wiki, nested_groups=answer)
    members = {group.name: group.members for group in backup.groups()}
    anna, bruno, carla = map(wiki.key, ("anna", "bruno", "carla"))
    everybody = {anna, bruno, carla}
    assert members["outer"] == (everybody if inside else {bruno, carla})
    assert members["inner"] == (everybody if inside else {anna, carla})
    if nested is None and answer is None:
        # Carla is in both by herself.
        assert entry(backup, "group.nested_unknown").detail == {"count": 2, "groups": 2}
    else:
        assert "group.nested_unknown" not in told(backup)
    assert ("group.nested_off" in told(backup)) is (False in (nested, answer) and not inside)


def test_a_directory_that_says_other_things_and_not_that(opened) -> None:
    wiki = FakeConfluence()
    wiki.find(wiki.directory()).fields["attributes"] = {"user_encryption_method": "atlassian"}
    wiki.group("inner", "anna")
    wiki.group("outer", groups=["inner"])
    backup = opened(wiki)
    assert {group.name: len(group.members) for group in backup.groups()} == {"inner": 1, "outer": 0}
    assert entry(backup, "group.nested_unknown").detail == {"count": 1, "groups": 1}


def test_another_answer_is_not_given_from_the_index_of_the_first(tmp_path: Path) -> None:
    wiki = FakeConfluence()
    wiki.directory(nested=None)
    wiki.group("inner", "anna")
    wiki.group("outer", groups=["inner"])
    path = wiki.write(tmp_path / "backup.zip")
    for answer, number in ((None, 0), (True, 1), (None, 0), (False, 0)):
        backup = open_backup(path, tmp_path / "index", nested_groups=answer)
        assert {group.name: len(group.members) for group in backup.groups()}["outer"] == number
        backup.close()


def active(backup: ConfluenceBackup) -> set[str]:
    return {person.username for person in backup.people() if person.active}


def test_an_account_that_is_not_said_to_work_does_not(opened) -> None:
    wiki = FakeConfluence()
    wiki.directory("Company")
    perhaps = wiki.directory("Perhaps", active=None)
    wiki.user("anna")
    wiki.user("silent", active=None)
    wiki.user("perhaps", directory=perhaps)
    wiki.user("nowhere", directory="4321")
    wiki.group("staff", "anna", "silent")
    wiki.group("silent staff", "anna")
    for obj in wiki.objects:
        if obj.cls == "InternalGroup" and obj.fields["name"] == "silent staff":
            obj.fields["active"] = None
    backup = opened(wiki)
    assert active(backup) == {"anna"}
    members = {group.name: group.members for group in backup.groups()}
    assert wiki.key("anna") in members["staff"]
    assert not members["silent staff"]
    reasons = {
        one.subject: one.detail for one in backup.lost() if one.code == "person.status_unknown"
    }
    assert reasons == {"reason:active": {"count": 1}, "reason:directory": {"count": 2}}
    assert told(backup)["group.status_unknown"] == 1


def test_who_is_in_two_directories_and_nobody_says_which_is_first(opened) -> None:
    # From 8.3 the order of the directories is not written.
    wiki = FakeConfluence(style="stream")
    first, second = wiki.directory("Company"), wiki.directory("Old")
    wiki.group("one", "anna", "carla", directory=first)
    wiki.group("two", "anna", directory=second)
    wiki.user("bruno", directory=first)
    wiki.user("bruno", active=False, directory=second)
    backup = opened(wiki)
    assert active(backup) == {"anna", "carla"}
    members = {group.name: group.members for group in backup.groups()}
    assert members == {"one": {wiki.key("carla")}, "two": frozenset()}
    (reason,) = [one for one in backup.lost() if one.code == "person.status_unknown"]
    assert (reason.subject, reason.detail) == ("reason:directory_order", {"count": 2})


@pytest.mark.parametrize("holder", [None, "anonymous"])
def test_a_site_that_does_not_say_who_may_use_it(opened, holder: str | None) -> None:
    wiki = FakeConfluence(open_site=False)
    wiki.user("anna")
    if holder is not None:
        wiki.permit(None, "USECONFLUENCE", holder)
    backup = opened(wiki)
    assert not active(backup)
    assert ("person.status_unknown" in told(backup)) is (holder is None)


def test_the_people_of_a_backup_without_accounts(opened) -> None:
    space = FakeConfluence(scope="space")
    space.user("anna")
    backup = opened(space)
    # A backup of a space never has them: it is told, or nobody would read anything.
    assert active(backup) == {"anna"}
    assert entry(backup, "person.status_assumed").detail == {"count": 1}
    site = FakeConfluence()
    site.user("anna", account=False)
    backup = opened(site)
    assert not active(backup)
    assert entry(backup, "person.status_unknown").subject == "reason:no_accounts"


def test_who_may_not_use_the_site_is_not_active(opened) -> None:
    wiki = FakeConfluence()
    wiki.group("users", "anna")
    wiki.user("bruno")
    wiki.user("carla")
    wiki.permit(None, "USECONFLUENCE", "group:users", "user:carla")
    backup = opened(wiki)
    active = {person.username for person in backup.people() if person.active}
    assert active == {"anna", "carla"}
    assert entry(backup, "person.without_access").detail == {"count": 1}
    assert [grant.permission for grant in backup.site_grants()] == ["USECONFLUENCE"] * 2
    wiki.permit(None, "USECONFLUENCE", "logged_in")
    assert all(person.active for person in opened(wiki).people())


def test_who_only_administers_the_site_may_not_use_it(opened) -> None:
    """Nothing says that the permission to administer lets anybody in: they are told apart from
    who has no permission, and from who had left."""
    wiki = FakeConfluence()
    wiki.group("admins", "anna", "bruno")
    wiki.group("users", "anna")
    wiki.user("carla")
    wiki.user("dino", active=False)
    wiki.permit(None, "ADMINISTRATECONFLUENCE", "group:admins")
    wiki.permit(None, "SYSTEMADMINISTRATOR", "user:bruno", "user:dino")
    nobody = opened(wiki)
    # Nobody is said to come in: the backup does not say it, which is another thing.
    assert not any(person.active for person in nobody.people())
    assert entry(nobody, "person.status_unknown").subject == "reason:site_permissions"
    wiki.permit(None, "USECONFLUENCE", "group:users")
    backup = opened(wiki)
    names = {person.key: person.username for person in backup.people()}
    assert {person.username for person in backup.people() if person.active} == {"anna"}
    assert entry(backup, "person.only_admin").detail == {"count": 1}
    assert entry(backup, "person.without_access").detail == {"count": 1}
    assert {names[key] for key in backup.barred()} == {"bruno", "carla"}


def test_a_name_that_is_the_key_of_somebody_else_is_not_them(opened) -> None:
    wiki = FakeConfluence()
    anna = wiki.user("anna")
    space = wiki.space("DEV", view=[])
    # Somebody whose user name is the key of Anna.
    wiki.add("SpacePermission", type="VIEWSPACE", userName=anna, space=Ref("Space", space))
    (dev,) = opened(wiki).spaces()
    assert dev.grants[0].holder == Holder(HolderKind.USER, f"name:{anna}")


def test_permissions_that_are_not_understood_are_of_nobody_known(opened) -> None:
    wiki = FakeConfluence()
    space = wiki.space("DEV", view=["anonymous", "logged_in", "group:Staff"])
    wiki.group("staff", "anna")
    for fields in (
        {"allUsersSubject": "all-licensed-users"},
        {"group": Raw("<![CDATA[]]>")},
        {"group": "staff", "userSubject": Ref("ConfluenceUserImpl", wiki.key("anna"))},
        {"roleSubject": "writers"},
        {"userSubject": Raw("<id name='key'></id>")},
    ):
        wiki.add("SpacePermission", type="EDITSPACE", space=Ref("Space", space), **fields)
    wiki.add("SpacePermission", type="REMOVEPAGE", active=False, space=Ref("Space", space))
    backup = opened(wiki)
    (dev,) = backup.spaces()
    kinds = [(grant.permission, grant.holder.kind.value) for grant in dev.grants]
    assert kinds[:3] == [
        ("VIEWSPACE", "anonymous"),
        ("VIEWSPACE", "logged_in"),
        ("VIEWSPACE", "group"),
    ]
    # The group is called as it is called, whatever the permission writes.
    assert dev.grants[2].holder.value == "staff"
    assert kinds[3:] == [("EDITSPACE", "unknown")] * 5
    told_of = entry(backup, "permission.unknown_holder")
    assert told_of.subject == "space:DEV"
    assert told_of.detail == {"count": 5, "permissions": ["EDITSPACE"]}
    assert told(backup)["permission.off"] == 1


def test_a_group_is_the_same_whatever_its_case(opened) -> None:
    wiki = FakeConfluence()
    wiki.group("Vertrieb Österreich", "anna")
    wiki.user("bruno")
    wiki.permit(None, "USECONFLUENCE", "group:vertrieb österreich")
    space = wiki.space("DEV", view=["group:VERTRIEB ÖSTERREICH"])
    page = wiki.page(space, "Plans")
    wiki.restrict(page, "view", "group:Vertrieb Österreich")
    backup = opened(wiki)
    (group,) = backup.groups()
    assert group.known
    assert group.members == {wiki.key("anna")}
    (dev,) = backup.spaces()
    assert dev.grants[0].holder == Holder(HolderKind.GROUP, group.name)
    assert holders(backup.content(page)) == [{f"group:{group.name}"}]
    assert {person.username for person in backup.people() if person.active} == {"anna"}


def test_a_group_nobody_describes(opened) -> None:
    wiki = FakeConfluence(scope="space")
    wiki.space("DEV", view=["group:staff"])
    backup = opened(wiki)
    (group,) = backup.groups()
    assert (group.name, group.known, group.members) == ("staff", False, frozenset())
    assert entry(backup, "group.unknown").detail == {"permissions": 1, "restrictions": 0}


def test_restrictions_that_are_not_complete_keep_the_page(opened) -> None:
    wiki = FakeConfluence()
    space = wiki.space("DEV")
    named = wiki.page(space, "Names a set that is not there")
    wiki.find(named).fields["contentPermissionSets"] = [Ref("ContentPermissionSet", "77")]
    empty = wiki.page(space, "For nobody")
    wiki.restrict(empty, "view")
    strange = wiki.page(space, "Of a new kind")
    wiki.restrict(strange, "share", "user:anna")
    odd = wiki.page(space, "For something new")
    wiki.add(
        "ContentPermission",
        type="View",
        roleName="writers",
        owningSet=Ref("ContentPermissionSet", wiki.restrict(odd, "view", "user:anna")),
    )
    two = wiki.page(space, "Twice")
    wiki.restrict(two, "view", "user:anna")
    wiki._sets.clear()
    wiki.restrict(two, "view", "user:bruno")
    backup = opened(wiki)
    found = pages(backup, space)
    anna, bruno = f"user:{wiki.key('anna')}", f"user:{wiki.key('bruno')}"
    assert holders(found["Names a set that is not there"]) == [{"unknown"}]
    assert found["For nobody"].restrictions == (Restriction("view", ()),)
    assert holders(found["Of a new kind"]) == [{"unknown"}]
    assert holders(found["For something new"]) == [{anna, "unknown"}]
    # Both apply: they are not put together in one that would let either in.
    assert holders(found["Twice"]) == [{anna}, {bruno}]
    codes = told(backup)
    assert codes["restriction.incomplete"] == codes["restriction.empty"] == 1
    assert codes["restriction.unknown_mode"] == 1
    assert codes["restriction.unknown_holder"] == 3


def test_a_restriction_of_no_page_is_told(opened) -> None:
    wiki = FakeConfluence()
    page = wiki.page(wiki.space("DEV"), "Plans")
    wiki.add("ContentPermission", type="View", groupName="staff", owningSet=None)
    wiki.add("ContentPermissionSet", type="View", owningContent=None)
    wiki.add("ContentPermissionSet", type="View", owningContent=Ref("Page", "555"))
    backup = opened(wiki)
    # Two of a page nobody names, and one of a page that is not here.
    assert told(backup)["restriction.unknown_page"] == 2
    assert told(backup)["restriction.unplaced"] == 1
    assert not backup.content(page).restrictions


def test_restrictions_that_are_written_in_an_odd_way_still_hold(opened) -> None:
    wiki = FakeConfluence()
    space = wiki.space("DEV")
    mixed = wiki.page(space, "Mixed")
    wiki.add(
        "ContentPermission",
        type="View",
        groupName="staff",
        owningSet=Ref("ContentPermissionSet", wiki.restrict(mixed, "edit", "user:anna")),
    )
    page = wiki.page(space, "Of a version")
    old = wiki.edit(page, "<p>two</p>")
    wiki.restrict(old, "view", "group:staff")
    nameless = wiki.page(space, "Without an id")
    wiki.xml.append(
        '<object class="ContentPermissionSet" package="x"><property name="type">View</property>'
        f'<property name="owningContent" class="Page"><id name="id">{nameless}</id></property>'
        "</object>"
    )
    backup = opened(wiki)
    found = pages(backup, space)
    # It may be of reading as well as of writing.
    assert holders(found["Mixed"]) == [{"unknown"}]
    assert holders(found["Of a version"]) == [{"group:staff"}]
    assert told(backup)["restriction.of_version"] == 1
    assert found["Without an id"].restrictions == (Restriction("view", ()),)


def test_naming_nobody_is_everybody_only_where_it_is_written(opened) -> None:
    wiki = FakeConfluence()
    space = Ref("Space", wiki.space("DEV", view=[]))
    empty = {"group": None, "userSubject": None, "allUsersSubject": None}
    wiki.add("SpacePermission", type="VIEWSPACE", space=space, **empty)
    # Written by the same server without the line of the group: something is missing.
    wiki.add("SpacePermission", type="EDITSPACE", space=space, userSubject=None)
    wiki.add("SpacePermission", type="COMMENT", space=space, active=None, **empty)
    wiki.add("SpacePermission", type="REMOVEPAGE", space=space, active="perhaps", **empty)
    (dev,) = opened(wiki).spaces()
    kinds = {grant.permission: grant.holder.kind for grant in dev.grants}
    assert kinds == {
        "VIEWSPACE": HolderKind.ANONYMOUS,
        "EDITSPACE": HolderKind.UNKNOWN,
        "COMMENT": HolderKind.ANONYMOUS,
    }


def test_a_new_kind_of_permission_is_told_apart(opened) -> None:
    wiki = FakeConfluence()
    wiki.add("SpaceRolePermission", role="writers")
    assert entry(opened(wiki), "permission.unknown_class").subject == "class:SpaceRolePermission"


def test_a_page_that_does_not_say_where_it_is(opened) -> None:
    wiki = FakeConfluence(scope="space")
    space = wiki.space("DEV")
    top = wiki.page(space, "Top")
    status = wiki.page(space, "Perhaps a draft")
    wiki.find(status).fields["contentStatus"] = None
    unclear = Raw('<id name="id"></id>')
    wiki.find(wiki.page(space, "Broken parent")).fields["parent"] = unclear
    above = wiki.page(space, "Below something")
    wiki.find(above).fields["ancestors"] = [Ref("Page", top)]
    child = wiki.page(space, "Child")
    wiki.find(top).fields["children"] = [Ref("Page", child)]
    wiki.find(wiki.page(space, "Old text")).fields["originalVersion"] = unclear
    abroad = wiki.page("777", "Of another space", parent=top)
    lost_space = wiki.page(space, "Of no space", parent=top)
    wiki.find(lost_space).fields["space"] = None
    backup = opened(wiki)
    found = pages(backup, space)
    assert set(found) == {
        "Top",
        "Perhaps a draft",
        "Broken parent",
        "Below something",
        "Child",
        "Of no space",
    }
    for title in ("Perhaps a draft", "Broken parent", "Below something"):
        assert holders(found[title]) == [{"unknown"}]
    assert found["Child"].parent_id == found["Of no space"].parent_id == top
    assert not found["Child"].restrictions
    assert entry(backup, "page.status_unknown").subject == f"page:{status}"
    assert entry(backup, "page.space_missing").subject == f"page:{abroad}"
    assert told(backup)["version.page_missing"] == 1


def test_the_restrictions_of_a_parent_that_is_not_there(opened) -> None:
    wiki = FakeConfluence()
    space = wiki.space("DEV")
    child = wiki.page(space, "Child", parent="555")
    kept = Ref("ContentPermissionSet", "556")
    wiki.add("ContentPermissionSet", "556", type="View", owningContent=Ref("Page", "555"))
    wiki.add("ContentPermission", type="View", groupName="staff", owningSet=kept)
    assert holders(opened(wiki).content(child)) == [{"group:staff"}]


def test_a_template_of_a_space_that_is_not_there_is_not_of_everybody(opened) -> None:
    wiki = FakeConfluence()
    wiki.space("DEV")
    everywhere = wiki.template("Minutes", "<p>Who</p>")
    wiki.template("Of another", "<p>x</p>", space="777")
    broken = wiki.template("Of who knows", "<p>x</p>")
    wiki.find(broken).fields["space"] = Raw('<id name="id"></id>')
    backup = opened(wiki)
    assert [one.id for one in backup.templates()] == [everywhere]
    assert told(backup)["template.space_missing"] == 2


@pytest.mark.parametrize("scope", ["site", "space"])
def test_a_page_whose_parent_is_not_in_the_backup(opened, scope: str) -> None:
    wiki = FakeConfluence(scope=scope)
    space = wiki.space("DEV")
    lonely = wiki.page(space, "Lonely", parent="999999")
    wiki.page(space, "Below", parent=lonely)
    wiki.page(space, "Free")
    backup = opened(wiki)
    found = pages(backup, space)
    assert found["Lonely"].parent_id is None
    assert found["Below"].parent_id == lonely
    # A space is exported without what its exporter could not read: this may hang from it.
    assert holders(found["Lonely"]) == ([{"unknown"}] if scope == "space" else [])
    assert not found["Free"].restrictions
    assert not found["Below"].restrictions
    assert entry(backup, "page.parent_missing").subject == f"page:{lonely}"
    summary = entry(backup, "space.parents_missing")
    assert summary.subject == "space:DEV"
    assert summary.detail == {
        "parents": 1,
        "pages": 1,
        "pages_with_those_below": 2,
        "readable": scope == "site",
        "remedy": "export_whole_space_or_site" if scope == "space" else None,
    }
    assert "restriction.unknown_holder" not in told(backup)


def test_a_page_under_one_in_the_trash_keeps_its_restrictions(opened) -> None:
    wiki = FakeConfluence()
    space, other = wiki.space("DEV"), wiki.space("HR")
    top = wiki.page(space, "Top")
    wiki.restrict(top, "view", "group:all")
    thrown = wiki.page(space, "Thrown away", parent=top, status="deleted")
    wiki.restrict(thrown, "view", "user:anna")
    wiki.restrict(thrown, "edit", "user:anna")
    wiki.comment(thrown)
    wiki.attach(thrown, "a.txt")
    child = wiki.page(space, "Child", parent=thrown)
    wiki.restrict(child, "view", "group:staff")
    abroad = wiki.page(other, "Salaries")
    wiki.restrict(abroad, "view", "group:hr")
    wiki.page(space, "Moved", parent=abroad)
    backup = opened(wiki)
    found = pages(backup, space)
    assert set(found) == {"Top", "Child", "Moved"}
    assert found["Child"].parent_id == top
    assert holders(found["Child"]) == [{"group:staff"}, {f"user:{wiki.key('anna')}"}]
    assert not holders(found["Child"], "edit")
    assert found["Moved"].parent_id is None
    assert holders(found["Moved"]) == [{"group:hr"}]
    assert told(backup)["page.parent_not_carried"] == 2
    trash = entry(backup, "page.trash")
    assert trash.subject == f"page:{thrown}"
    assert trash.detail == {"space": "DEV", "comments": 1, "files": 1}
    assert "Thrown away" not in repr(list(backup.lost()))


def test_pages_that_stand_under_each_other(opened) -> None:
    wiki = FakeConfluence()
    space = wiki.space("DEV")
    one, two = wiki.page(space, "One"), wiki.page(space, "Two")
    wiki.find(one).fields["parent"] = Ref("Page", two)
    wiki.find(two).fields["parent"] = Ref("Page", one)
    wiki.restrict(two, "view", "user:anna")
    wiki.page(space, "Leaf", parent=two)
    itself = wiki.page(space, "Itself")
    wiki.find(itself).fields["parent"] = Ref("Page", itself)
    backup = opened(wiki)
    found = pages(backup, space)
    assert len(found) == 4
    assert found["One"].parent_id is None
    assert found["Two"].parent_id == one
    # It was under the other one as much as the other was under it.
    assert holders(found["One"]) == [{f"user:{wiki.key('anna')}"}]
    assert found["Itself"].parent_id is None
    assert entry(backup, "page.cycle").detail == {"pages": 2}


def test_the_order_of_siblings(opened) -> None:
    wiki = FakeConfluence()
    space = wiki.space("DEV")
    for title in ("Step 10", "step 9", "Annex"):
        wiki.page(space, title)
    top = wiki.page(space, "Zed")
    for title, position in (("a", None), ("b", 7), ("c", 0), ("d", 3)):
        wiki.page(space, title, parent=top, position=position)
    wiki.blog(space, "Old news", at=START - timedelta(days=9))
    wiki.blog(space, "New news")
    titles = list(pages(opened(wiki), space))
    assert titles == [
        "Annex",
        "step 9",
        "Step 10",
        "Zed",
        "c",
        "d",
        "b",
        "a",
        "Old news",
        "New news",
    ]


def test_a_deep_tree_and_titles_that_are_the_same(opened) -> None:
    wiki = FakeConfluence()
    space = wiki.space("DEV")
    above = None
    for _ in range(1500):
        above = wiki.page(space, "Same", None, parent=above)
    backup = opened(wiki)
    assert len(list(backup.contents(space))) == 1500
    assert entry(backup, "page.same_title").detail == {"count": 1500, "space": "DEV"}


def test_drafts_are_told_and_not_carried(opened) -> None:
    wiki = FakeConfluence()
    space = wiki.space("DEV")
    page = wiki.page(space, "Plans")
    changes = wiki.page(space, "Plans to be", draft_of=page)
    draft = wiki.page(space, "Not yet", status="draft")
    wiki.blog(space, "News to be", status="draft")
    odd = wiki.page(space, "Odd", status="embargoed")
    backup = opened(wiki)
    assert list(pages(backup, space)) == ["Plans"]
    assert not list(backup.versions(page))
    unpublished = entry(backup, "page.unpublished_changes")
    assert (unpublished.subject, unpublished.detail["of"]) == (f"page:{changes}", page)
    assert entry(backup, "page.draft").subject == f"page:{draft}"
    assert told(backup)["blog.draft"] == 1
    assert entry(backup, "page.unknown_status").subject == f"page:{odd}"


def test_what_is_not_carried_can_still_be_asked_for(opened) -> None:
    """A text may name it: whoever writes that text here asks who may know what it is called."""
    wiki = FakeConfluence()
    space = wiki.space("DEV")
    page = wiki.page(space, "Plans")
    changes = wiki.page(space, "Plans to be", draft_of=page, by="anna")
    draft = wiki.page(space, "Not yet", status="draft", by="anna")
    post = wiki.blog(space, "News to be", status="draft")
    gone = wiki.page(space, "Was", parent=page)
    before = wiki.edit(gone, title="Gone", by="anna")
    wiki.find(gone).fields["contentStatus"] = "deleted"
    wiki.restrict(gone, "view", "user:anna")
    lost = wiki.page(space, "Lost")
    wiki.find(lost).fields["space"] = Ref("Space", "777")
    backup = opened(wiki)
    assert set(backup.asides()) == {
        (space, "Plans to be", changes),
        (space, "Not yet", draft),
        (space, "News to be", post),
        (space, "Gone", gone),
        (space, "Was", gone),
        ("", "Lost", lost),
    }
    asked = {id: backup.aside(id) for id in (changes, draft, post, gone, lost)}
    assert {id: one.draft for id, one in asked.items()} == {
        changes: True, draft: True, post: True, gone: False, lost: False,
    }  # fmt: skip
    assert asked[post].kind == "blog"
    assert asked[draft].by == wiki.key("anna")
    assert asked[gone].parent_id == page
    assert holders(asked[gone]) == [{f"user:{wiki.key('anna')}"}]
    assert [backup.content(id) for id in asked] == [None] * 5
    assert [backup.aside(id) for id in (page, before, "404")] == [None] * 3
    assert set(backup.titles()) == {
        "Plans", "Plans to be", "Not yet", "News to be", "Gone", "Was", "Lost",
    }  # fmt: skip
    # Of a page that is carried, also from a version that is not.
    assert not list(backup.former_titles(space))
    wiki.find(wiki.edit(page, title="Schemes", by="anna")).fields["contentStatus"] = "deleted"
    wiki.edit(page, title="Designs", by="anna")
    assert list(opened(wiki).former_titles(space)) == [("Plans", page), ("Schemes", page)]


def test_archived_pages_and_spaces_and_personal_ones(opened) -> None:
    wiki = FakeConfluence()
    old = wiki.space("OLD", archived=True)
    page = wiki.page(old, "Was", status="archived")
    own = wiki.space("~anna", "Anna", personal=True)
    backup = opened(wiki)
    spaces = {space.id: space for space in backup.spaces()}
    assert spaces[old].archived
    assert not spaces[old].personal
    assert spaces[own].personal
    assert not spaces[own].archived
    assert list(pages(backup, old)) == ["Was"]
    assert entry(backup, "page.archived").subject == f"page:{page}"


def test_versions_in_disorder(opened) -> None:
    wiki = FakeConfluence()
    space = wiki.space("DEV")
    page = wiki.page(space, "Plans", "<p>1</p>")
    first = wiki.edit(page, "<p>2</p>")
    second = wiki.edit(page, "<p>3</p>")
    third = wiki.edit(page, "<p>4</p>")
    # Two with the same number, one deleted, one named and not there, one of no page.
    wiki.find(third).fields["version"] = 2
    gone = wiki.edit(page, "<p>5</p>")
    wiki.find(gone).fields["contentStatus"] = "deleted"
    wiki.find(page).fields["historicalVersions"].append(Ref("Page", "777"))
    lonely = wiki.add("Page", title="?", version=1, originalVersion=Ref("Page", "888"))
    backup = opened(wiki, shuffle=5)
    found = list(backup.versions(page))
    assert [(one.id, one.number) for one in found] == [(first, 1), (second, 2), (third, 2)]
    assert entry(backup, "version.deleted").subject == f"version:{gone}"
    assert entry(backup, "version.missing").subject == f"page:{page}"
    assert entry(backup, "version.page_missing").subject == f"version:{lonely}"


def test_what_does_not_name_its_owner_is_found_from_the_other_side(opened) -> None:
    wiki = FakeConfluence()
    space = wiki.space("DEV")
    page = wiki.page(space, "Plans")
    old = wiki.edit(page, "<p>two</p>")
    comment = wiki.comment(page, marker="m-1", quote="two")
    wiki.restrict(page, "view", "user:anna")
    for obj in wiki.objects:
        if obj.cls in ("ContentProperty", "BodyContent"):
            obj.fields.pop("content")
        elif obj.cls == "ContentPermissionSet":
            obj.fields.pop("owningContent")
        elif obj.cls == "ContentPermission":
            obj.fields.pop("owningSet")
    wiki.find(old).fields["originalVersion"] = None
    backup = opened(wiki, shuffle=3)
    (one,) = pages(backup, space).values()
    assert holders(one) == [{f"user:{wiki.key('anna')}"}]
    assert [version.id for version in backup.versions(page)] == [old]
    assert backup.body(page) == Text("storage", "<p>two</p>")
    (asked,) = backup.comments(page)
    assert (asked.id, asked.marker) == (comment, "m-1")


def test_ids_that_an_attachment_and_a_page_share(opened) -> None:
    """Before 5.7 the attachments were numbered on their own."""
    wiki = FakeConfluence(style="names")
    space = wiki.space("DEV")
    page = wiki.page(space, "Plans")
    file = wiki.attach(page, "a.txt", b"a")
    wiki.add("Page", file, title="Same number", space=Ref("Space", space), contentStatus="current")
    comment = wiki.comment(page, "<p>on the other page</p>")
    wiki.find(comment).fields["owner"] = Ref("Page", file)
    backup = opened(wiki)
    assert [one.name for one in backup.attachments(page)] == ["a.txt"]
    assert not list(backup.attachments(file))
    assert not list(backup.comments(page))
    assert [one.id for one in backup.comments(file)] == [comment]


def test_comments(opened) -> None:
    wiki = FakeConfluence()
    space = wiki.space("DEV")
    page = wiki.page(space, "Plans")
    late = wiki.comment(page, "late", at=START + timedelta(days=2))
    first = wiki.comment(page, "first")
    answer = wiki.comment(page, "answer", parent=first, at=START + timedelta(days=3))
    lost_parent = wiki.comment(page, "whose", parent="555", at=START + timedelta(days=4))
    wiki.edit(first, "first, changed")
    wiki.comment(page, "thrown", status="deleted")
    file = wiki.attach(page, "plan.txt")
    on_file = wiki.comment(file, "on the file", at=START + timedelta(days=5))
    backup = opened(wiki)
    found = list(backup.comments(page))
    assert [one.id for one in found] == [first, answer, late, lost_parent, on_file]
    assert found[0].body.text == "first, changed"
    assert found[0].changed_at > found[0].at
    assert [one.parent_id for one in found] == [None, first, None, None, None]
    assert found[4].quote == "plan.txt"
    codes = told(backup)
    assert codes["comment.earlier_version"] == codes["comment.trash"] == 1
    assert codes["comment.parent_missing"] == codes["comment.on_attachment"] == 1


def test_files_that_are_not_there(opened, tmp_path: Path) -> None:
    wiki = FakeConfluence()
    space = wiki.space("DEV")
    page = wiki.page(space, "Plans")
    file = wiki.attach(page, "gone.txt", None)
    thrown = wiki.attach(page, "thrown.txt")
    wiki.find(thrown).fields["contentStatus"] = "deleted"
    wiki.attach(wiki.find(space).fields["description"].id, "logo.png")
    wiki.files["attachments/1/2/3"] = b"of nobody"
    wiki.files["plugin-data/x.bin"] = b"of an app"
    backup = opened(wiki)
    (one,) = backup.attachments(page)
    assert (one.id, one.present) == (file, False)
    with pytest.raises(FileNotFoundError):
        backup.open_attachment(file, 1)
    with pytest.raises(FileNotFoundError):
        backup.open_attachment("nothing", 1)
    codes = told(backup)
    assert codes["attachment.missing"] == codes["attachment.trash"] == codes["space.logo"] == 1
    assert codes["attachment.unlisted"] == codes["file.not_read"] == 1
    # The files are often kept apart, being the largest part.
    apart = tmp_path / "files" / "7" / file
    apart.mkdir(parents=True)
    (apart / "1").write_bytes(b"found")
    backup = opened(wiki, attachments=tmp_path / "files")
    (one,) = backup.attachments(page)
    assert (one.present, one.size) == (True, 5)
    assert backup.open_attachment(file, 1).read() == b"found"


@pytest.mark.parametrize("folder", ["", "wiki/"])
def test_a_file_that_is_kept_under_another_name(opened, folder: str) -> None:
    wiki = FakeConfluence()
    page = wiki.page(wiki.space("DEV"), "Page")
    for name in ("here.txt", "gone.txt"):
        wiki.property(wiki.attach(page, name, None), "FILESTORE_ID", f"id-of-{name}")
    files = {**wiki.contents(), "attachments/id-of-here.txt": b"kept"}
    source = zipped(*((f"{folder}{path}", data) for path, data in files.items()))
    backup = opened(wiki, source=source)
    gone, here = backup.attachments(page)
    assert (gone.present, here.present, here.size) == (False, True, 4)
    assert backup.open_attachment(here.id, here.version).read() == b"kept"


def test_dates_are_in_the_time_of_the_server(opened) -> None:
    summer = datetime(2024, 7, 1, 12, 30, tzinfo=UTC)
    wiki = FakeConfluence(timezone="Europe/Rome")
    space = wiki.space("DEV")
    page = wiki.page(space, "Plans", at=summer)
    winter = wiki.page(space, "Before", at=summer - timedelta(days=180))
    backup = opened(wiki)
    assert backup.content(page).at == summer
    assert backup.content(winter).at == summer - timedelta(days=180)
    # CET is of many places: it says which one was taken.
    assert entry(backup, "dates.timezone_guessed").detail == {"timezone": "Europe/Berlin"}
    backup = opened(wiki, timezone="Asia/Tokyo")
    assert backup.content(page).at == summer - timedelta(hours=7)
    assert "dates.timezone_guessed" not in told(backup)
    wiki.descriptor["timezoneId"] = "Europe/Rome"
    assert "dates.timezone_guessed" not in told(opened(wiki))
    with pytest.raises(ValueError, match="time zone"):
        opened(wiki, timezone="Nowhere/Else")


def test_nothing_is_skipped_without_a_word(opened) -> None:
    wiki = FakeConfluence()
    space = wiki.space("DEV", view=[])
    page = wiki.page(space, "Plans")
    for _ in range(3):
        wiki.add("BrandNewThing", content=Ref("Page", page))
    wiki.add("OutgoingLink", destinationPageTitle="x")
    wiki.add("Notification", content=Ref("Page", page))
    wiki.add("LikeEntity", content=Ref("Page", page))
    wiki.property(page, "editor", "v2")
    wiki.property(page, "status-of-app-1", "x")
    wiki.xml.append(
        '<object class="Page" package="x"><property name="title">No id</property></object>'
    )
    wiki.xml.append("<thing/>")
    lost = {(one.code, one.subject): one for one in opened(wiki).lost()}
    assert lost["class.unknown", "class:BrandNewThing"].detail == {"count": 3}
    assert lost["class.unknown", "class:thing"].detail == {"count": 1}
    assert lost["link.derived", "class:OutgoingLink"].severity == "changed"
    assert lost["watch", "class:Notification"].severity == "missing"
    assert ("like", "class:LikeEntity") in lost
    assert ("property", "property:editor") in lost
    assert lost["object.unreadable", "class:Page"].detail == {"count": 1}


def test_bodies(opened) -> None:
    wiki = FakeConfluence(style="names")
    space = wiki.space("DEV")
    old = wiki.page(space, "Old", "h1. *Hello*", wiki=True)
    none = wiki.page(space, "None", None)
    broken = wiki.page(space, "Broken", "half of an emoji \ud83d and a bell \x07 end")
    backup = opened(wiki)
    assert backup.body(old) == Text("wiki", "h1. *Hello*")
    assert backup.body(none) is None
    assert backup.body("nothing") is None
    assert entry(backup, "body.missing").subject == f"page:{none}"
    text = backup.body(broken).text
    assert text.startswith("half of an emoji")
    assert text.endswith("end")
    assert "\x07" not in text


def test_what_is_not_a_backup_of_confluence(opened) -> None:
    wiki = FakeConfluence()
    for source, code in (
        (zipped(("readme.txt", b"hello")), "atlassian_import.not_confluence"),
        (zipped(("a/pages.csv.gz", b"x")), "atlassian_import.csv_backup"),
        (
            zipped(("entities.xml", b"<entity-engine-xml><a/></entity-engine-xml>")),
            "atlassian_import.not_confluence",
        ),
        (zipped(("entities.xml", b"<hibernate-generic/>")), "atlassian_import.not_confluence"),
    ):
        with pytest.raises(ArchiveRejected) as refused:
            opened(wiki, source=source)
        assert refused.value.code == code


def test_a_folder_is_read_like_the_zip(opened, tmp_path: Path) -> None:
    wiki = FakeConfluence()
    space = wiki.space("DEV")
    page = wiki.page(space, "Plans")
    file = wiki.attach(page, "a.txt", b"abc")
    folder = tmp_path / "unpacked"
    wiki.folder(folder)
    backup = opened(wiki, source=folder)
    assert list(pages(backup, space)) == ["Plans"]
    assert backup.open_attachment(file, 1).read() == b"abc"


def test_it_is_read_once_and_asked_from_several_threads(tmp_path: Path) -> None:
    wiki = FakeConfluence()
    space = wiki.space("DEV")
    for number in range(300):
        wiki.label(wiki.page(space, f"Page {number}"), "all")
    path = wiki.write(tmp_path / "backup.zip")
    read: list[tuple[int, int]] = []

    def progress(done: int, size: int) -> None:
        read.append((done, size))

    backup = open_backup(path, tmp_path / "index", progress=progress)
    whole = list(backup.contents(space))
    backup.close()
    assert read[-1][0] == read[-1][1]
    read.clear()
    # As a run that was stopped and goes on.
    backup = open_backup(path, tmp_path / "index", progress=progress)
    assert not read
    results: list[bool] = []
    threads = [
        threading.Thread(target=lambda: results.append(list(backup.contents(space)) == whole))
        for _ in range(6)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    backup.close()
    assert results == [True] * 6


def test_stopping_it_leaves_nothing_behind(tmp_path: Path) -> None:
    wiki = FakeConfluence()
    wiki.page(wiki.space("DEV"), "Plans")

    def stop(_: int, __: int) -> None:
        raise InterruptedError

    with pytest.raises(InterruptedError):
        open_backup(io.BytesIO(wiki.zip()), tmp_path / "index", progress=stop)
    assert not list((tmp_path / "index").glob("*"))


# --- Small backups that ask for a lot ---------------------------------------


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> Counter[str]:
    """How many times each table is asked for one row: how long it takes says too little."""
    counted: Counter[str] = Counter()
    one = Index.one

    def count(self: Index, sql: str, params: object = ()) -> tuple | None:
        counted[sql.partition(" FROM ")[2].partition(" ")[0]] += 1
        return one(self, sql, params)  # type: ignore[arg-type]

    monkeypatch.setattr(Index, "one", count)
    return counted


def too_much(open_, wiki: FakeConfluence) -> None:
    with pytest.raises(ArchiveRejected) as refused:
        open_(wiki)
    assert refused.value.code == "atlassian_import.xml_too_complex"


def test_pages_without_a_space_are_in_that_of_the_first_above_that_names_one(opened, asked) -> None:
    wiki = FakeConfluence()
    space = wiki.space("DEV")
    tops = {
        "here": wiki.page(space, "Top"),
        "gone": wiki.page("777", "Of a space that is not there", parent=wiki.page(space, "Over")),
        "none": None,
    }
    chains: dict[str, list[str]] = {name: [] for name in tops}
    for name, above in tops.items():
        for number in range(100):
            above = wiki.page(space, f"{name} {number}", None, parent=above)
            wiki.find(above).fields["space"] = None
            chains[name].append(above)
    # Under each other, and in no space.
    first, *_, last = chains["none"]
    wiki.find(first).fields["parent"] = Ref("Page", last)
    asked.clear()
    backup = opened(wiki)
    assert asked["content"] < 1000
    assert set(pages(backup, space)) == {"Top", "Over", *(f"here {n}" for n in range(100))}
    # It had the readers of a space nobody knows, whatever is above that.
    assert backup.content(chains["gone"][-1]) is None
    assert told(backup)["page.space_missing"] == 201


def test_pages_under_many_in_the_trash_keep_the_restrictions_of_all(opened, asked) -> None:
    wiki = FakeConfluence()
    space = wiki.space("DEV")
    above = top = wiki.page(space, "Top")
    kept: list[set[str]] = []
    expected = {}
    for number in range(60):
        above = wiki.page(space, f"Thrown {number}", None, parent=above, status="deleted")
        if number % 3 == 0:
            wiki.restrict(above, "view", f"group:g{number}")
            kept = [{f"group:g{number}"}, *kept]
        for twin in "ab":
            wiki.page(space, f"Child {number}{twin}", None, parent=above)
            expected[f"Child {number}{twin}"] = kept
    asked.clear()
    backup = opened(wiki)
    assert asked["content"] < 300
    found = pages(backup, space)
    assert {title: holders(page) for title, page in found.items() if title != "Top"} == expected
    assert {page.parent_id for page in found.values()} == {None, top}


def test_restrictions_that_multiply_are_refused(opened, monkeypatch: pytest.MonkeyPatch) -> None:
    wiki = FakeConfluence()
    space = wiki.space("DEV")
    above = None
    for number in range(20):
        above = wiki.page(space, f"Thrown {number}", None, parent=above, status="deleted")
        wiki.restrict(above, "view", f"group:g{number}")
    for number in range(20):
        wiki.page(space, f"Child {number}", None, parent=above)
    assert all(len(page.restrictions) == 20 for page in opened(wiki).contents(space))
    monkeypatch.setattr(backup_module, "_MOST_ROWS", 300)
    # Refused, and never opened with some of them.
    too_much(opened, wiki)


def test_a_ring_that_goes_through_the_trash(opened) -> None:
    wiki = FakeConfluence()
    space = wiki.space("DEV")
    one, two = wiki.page(space, "One"), wiki.page(space, "Two")
    thrown = wiki.page(space, "Thrown", parent=two, status="deleted")
    wiki.find(one).fields["parent"] = Ref("Page", thrown)
    wiki.find(two).fields["parent"] = Ref("Page", one)
    wiki.restrict(thrown, "view", "group:staff")
    wiki.restrict(two, "view", "group:two")
    # And one that is all in the trash, with a page under each.
    first, second = (wiki.page(space, name, status="deleted") for name in ("First", "Second"))
    wiki.find(first).fields["parent"] = Ref("Page", second)
    wiki.find(second).fields["parent"] = Ref("Page", first)
    wiki.restrict(first, "view", "group:first")
    wiki.restrict(second, "view", "group:second")
    wiki.page(space, "Under first", parent=first)
    wiki.page(space, "Under second", parent=second)
    found = pages(opened(wiki), space)
    assert set(found) == {"One", "Two", "Under first", "Under second"}
    assert found["Two"].parent_id == one
    assert holders(found["One"]) == [{"group:staff"}, {"group:two"}]
    assert holders(found["Two"]) == [{"group:two"}]
    for title in ("Under first", "Under second"):
        assert found[title].parent_id is None
        assert sorted(map(sorted, holders(found[title]))) == [["group:first"], ["group:second"]]


def test_a_set_that_two_pages_name_and_nobody_has_keeps_both(opened) -> None:
    wiki = FakeConfluence()
    space = wiki.space("DEV")
    for title in ("One", "Two"):
        page = wiki.page(space, title)
        wiki.find(page).fields["contentPermissionSets"] = [Ref("ContentPermissionSet", "77")]
    backup = opened(wiki)
    assert [holders(page) for page in backup.contents(space)] == [[{"unknown"}], [{"unknown"}]]
    assert told(backup)["restriction.incomplete"] == 2


def test_the_holders_of_a_restriction_are_read_once_for_all_its_pages(opened) -> None:
    wiki = FakeConfluence()
    space = wiki.space("DEV")
    thrown = wiki.page(space, "Thrown", status="deleted")
    wiki.restrict(thrown, "view", *(f"group:g{number}" for number in range(30)))
    for number in range(5):
        wiki.page(space, f"Child {number}", parent=thrown)
    first, *others = opened(wiki).contents(space)
    (kept,) = first.restrictions
    assert len(kept.holders) == 30
    assert all(page.restrictions[0].holders is kept.holders for page in others)


@pytest.mark.parametrize("said", [True, None])
def test_groups_in_groups_that_multiply_are_refused(
    opened, monkeypatch: pytest.MonkeyPatch, said: bool | None
) -> None:
    def chain(people: int) -> FakeConfluence:
        wiki = FakeConfluence()
        wiki.directory(nested=said)
        wiki.group("g0", *(f"u{number}" for number in range(people)))
        for number in range(1, 30):
            wiki.group(f"g{number}", groups=[f"g{number - 1}"])
        return wiki

    groups = {group.name: group.members for group in opened(chain(2)).groups()}
    assert len(groups["g29"]) == (2 if said else 0)
    monkeypatch.setattr(backup_module, "_NESTED_TIMES", 1)
    monkeypatch.setattr(backup_module, "_MOST_ROWS", 1000)
    opened(chain(2))
    # Few pairs of groups, and many people in each.
    too_much(opened, chain(60))


def test_an_answer_far_from_the_comment_that_names_the_page(opened) -> None:
    wiki = FakeConfluence()
    page = wiki.page(wiki.space("DEV"), "Page")
    above = None
    for _ in range(150):
        above = wiki.comment(page, parent=above)
        if wiki.find(above).fields["parent"] is not None:
            wiki.find(above).fields["containerContent"] = None
    ring = [wiki.comment(page), wiki.comment(page)]
    for comment, other in (ring, ring[::-1]):
        wiki.find(comment).fields |= {"containerContent": None, "parent": Ref("Comment", other)}
    backup = opened(wiki)
    assert len(list(backup.comments(page))) == 150
    assert told(backup)["comment.page_missing"] == 2


@pytest.mark.parametrize(
    ("limit", "most"),
    [
        ("_MOST_DIRECTORIES", 2),
        ("_MOST_MAPPINGS", 2),
        ("_MOST_LABELS", 5),
        ("_MOST_ROWS", 25),
        ("_MOST_TEXT", 700),
        ("_LONGEST_TEXT", 200),
    ],
)
def test_more_than_any_confluence_holds_is_refused(
    opened, monkeypatch: pytest.MonkeyPatch, limit: str, most: int
) -> None:
    wiki = FakeConfluence()
    page = wiki.page(wiki.space("DEV"), "x" * 201)
    for number in range(3):
        wiki.directory(f"d{number}")
    for number in range(6):
        wiki.label(page, f"l{number}")
    file = wiki.attach(page, "notes.txt")
    for number in range(26):
        wiki.comment(page if number % 2 else file, by="anna")
    opened(wiki)
    monkeypatch.setattr(backup_module, limit, most)
    too_much(opened, wiki)


def test_more_pages_than_a_space_can_have_are_refused(
    opened, monkeypatch: pytest.MonkeyPatch
) -> None:
    wiki = FakeConfluence()
    space = wiki.space("DEV")
    for number in range(30):
        wiki.page(space, f"Page {number}", None)
    opened(wiki)
    monkeypatch.setattr(backup_module, "_MOST_ROWS", 29)
    too_much(opened, wiki)


def test_long_texts_that_somebody_may_have_written_are_cut_and_told(
    opened, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(backup_module, "_LONGEST_TEXT", 300)
    wiki = FakeConfluence()
    space = wiki.space("DEV")
    page = wiki.page(space, "Page", "<p>" + "b" * 900 + "</p>", note="n" * 900)
    wiki.template("Minutes", "t" * 900, space=space)
    wiki.add("ConfluenceBandanaRecord", context="x", key="y", value="v" * 900)
    wiki.add("Of an app " + "x" * 900)
    backup = opened(wiki)
    assert backup.content(page).note == "n" * 300
    assert len(backup.body(page).text) == 907
    (template,) = backup.templates()
    assert len(template.body.text) == 900
    assert entry(backup, "body.cut").subject == f"content:{page}"
    assert len(entry(backup, "class.unknown").subject) == 200


def test_numbers_in_a_title_count_up_to_a_point(opened) -> None:
    wiki = FakeConfluence()
    space = wiki.space("DEV")
    long = "1a" * 500
    for title in ("Part 1.10", "Part 1.9", f"{long}2", f"{long}1"):
        wiki.page(space, title, None)
    assert len(backup_module._by_title(long)) == 2 * backup_module._NUMBERS + 1
    assert [title[-4:] for title in pages(opened(wiki), space)][2:] == [" 1.9", "1.10"]
