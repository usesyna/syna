"""A Jira brought in: what is written, for whom, twice, half way and undone."""

import contextlib
import re
import uuid
from dataclasses import dataclass

import pytest
from sqlalchemy import delete, func, select

from syna.atlassian_import import common, run
from syna.atlassian_import.jira import write
from syna.atlassian_import.jira.backup import open_backup
from syna.atlassian_import.models import AtlassianObject, AtlassianOutcome, AtlassianReader
from syna.audiences.models import Audience, AudienceMember
from syna.comments.models import Comment
from syna.config import get_settings
from syna.databases.models import Database, DatabaseRow, DatabaseRowChange, DatabaseView
from syna.db import SessionLocal
from syna.pages.models import Page
from syna.storage.backend import get_storage
from syna.storage.models import Attachment, AttachmentPurpose

from .atlassian_api import (
    act,
    analyzed,
    at_work,
    bring_in,
    choose,
    everything,
    outcomes,
    pages_of,
    project_of,
    read,
)
from .atlassian_jira_support import (
    BUG,
    DONE,
    FIXED,
    HIGH,
    IN_PROGRESS,
    LOW,
    TO_DO,
    Jira,
    Site,
    after,
    site,
)
from .conftest import Actor, World
from .search_support import run_jobs


@pytest.fixture(autouse=True)
def _at_work(monkeypatch, tmp_path):
    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path / "blobs")
    with at_work(monkeypatch, tmp_path):
        yield


@dataclass
class Here:
    """A Jira that came in, as somebody finds it."""

    site: Site
    found: dict
    ids: dict[tuple[str, str], uuid.UUID]

    def row(self, name: str) -> uuid.UUID:
        return self.ids["issue", self.site.issues[name]]

    def database(self, key: str) -> uuid.UUID:
        return self.ids["database", self.site.projects[key]]


async def _ids(db) -> dict[tuple[str, str], uuid.UUID]:
    rows = await db.execute(
        select(AtlassianObject.kind, AtlassianObject.source_id, AtlassianObject.target_id)
    )
    return {(row.kind, row.source_id): row.target_id for row in rows}


def _places(there: Site) -> dict:
    """At the lowest level, so that only who read it there keeps anybody out."""
    return {id: {"name": key, "level_rank": 0} for key, id in there.projects.items()}


async def bring(world: World, db, there: Site) -> Here:
    data = there.jira.zip(with_attachments=True)
    found = await bring_in(world.owner, world.acme, data, places=_places(there))
    return Here(there, found, await _ids(db))


async def get(actor: Actor, path: str, status: int = 200, **params) -> dict:
    response = await actor.client.get(path, params=params)
    assert response.status_code == status, response.text
    return response.json()


async def change(actor: Actor, row_id: uuid.UUID, **what):
    version = (await get(actor, f"/database-rows/{row_id}"))["version"]
    return await actor.client.patch(
        f"/database-rows/{row_id}", json={"base_version": version, **what}
    )


async def read_row(actor: Actor, row_id: uuid.UUID) -> dict:
    """A row by the names of its properties, with the names of options, people and rows."""
    row = await get(actor, f"/database-rows/{row_id}")
    database = await get(actor, f"/databases/{row['database_id']}")
    people = {user["id"]: user["name"] for user in row["users"]}
    found = {"row": row}
    for prop in database["properties"]:
        value = row["values"].get(prop["id"])
        options = {one["id"]: one["name"] for one in prop["config"].get("options", [])}

        def said(one, options=options):
            if isinstance(one, dict):
                return one.get("title") or one.get("file_name") or one.get("start")
            return options.get(one) or people.get(one) or one

        found[prop["name"]] = (
            [said(one) for one in value] if isinstance(value, list) else said(value)
        )
    return found


async def threads(actor: Actor, page_id: uuid.UUID) -> list[dict]:
    return (await get(actor, "/comment-threads", target_type="page", target_id=page_id))["items"]


def said_in(thread: dict) -> str:
    return "\n".join(str(comment["body"]) for comment in thread["comments"])


async def test_a_project_comes_in_whole(world, db):
    here = await bring(world, db, site())
    pages = await pages_of(world.editor, world.acme)
    assert {page["title"] for page in pages.values() if page["kind"] == "database"} == {
        "Issues APP",
        "Sprints APP",
        "Issues OPS",
    }
    bug = await read_row(world.editor, here.row("bug"))
    assert bug["row"]["title"] == "It does not start"
    assert bug["row"]["number"] == 2
    values = {key: value for key, value in bug.items() if key != "row" and value not in (None, [])}
    assert values == {
        "Summary": "It does not start",
        "Key": 2,
        "Type": "Bug",
        "Status": "In Review",
        "Priority": "High",
        "Assignee": ["Editor"],
        "Reporter": ["Viewer"],
        "Due date": "2026-02-01",
        "Labels": ["startup", "urgent"],
        "Components": ["Server", "Screens"],
        "Fix versions": ["1.1"],
        "Affects versions": ["1.0"],
        "Original estimate (h)": 2,
        "Remaining estimate (h)": 1,
        "Time spent (h)": 1,
        "Votes": 2,
        "Archived": False,
        "Story points": 5,
        "Area": "Server",
        "Tools": ["Editor", "Phone"],
        "Place": "Italy / Rome",
        # Who has no account here stays, by name.
        "Tester (no account)": "Elsa Bianchi",
        "Team": ["Olivia Owner", "Editor"],
        "Started": "2026-01-15T11:00:00Z",
        "Deadline": "2026-01-31",
        "Notes": "First line\nand *second*",
        "Link": "https://example.com/bug",
        "Attachments": ["screen shot.png"],
        "Created": "2026-01-15T10:00:00Z",
        "Updated": "2026-01-15T14:00:00Z",
        "Created by": "Viewer",
        "Epic link": ["The new editor"],
        "Sub-tasks": ["Write the test"],
        "is blocked by": ["What the customer said"],
        "Sprint": ["Sprint 1", "Sprint 2"],
    }
    database = await get(world.editor, f"/databases/{here.database('APP')}")
    [key] = [one for one in database["properties"] if one["type"] == "unique_id"]
    assert key["config"] == {"prefix": "APP"}

    content = await get(world.editor, f"/pages/{here.row('bug')}/content")
    # The words of a mention are not in the plain text of a page.
    assert content["text"].splitlines()[:4] == ["Steps", "open it", "wait", "See  and the page."]
    assert str(world.editor.id) in str(content["content"])
    assert "Linux" in content["text"]
    assert "How it starts" in content["text"]

    talk = await threads(world.editor, here.row("bug"))
    assert [one["comments"][0]["created_at"] for one in talk] == [
        "2026-01-15T11:00:00Z",
        "2026-01-15T11:00:00Z",
    ]
    assert "I see it too" in "".join(map(said_in, talk))
    assert "Looked for it" in "".join(map(said_in, talk))
    assert bug["row"]["has_changes"]
    assert not (await read_row(world.editor, here.row("epic")))["row"]["has_changes"]
    history = await get(world.editor, f"/database-rows/{here.row('bug')}/changes")
    assert [
        (
            one["changed_at"],
            one["author_id"],
            [(i["field"], i["old"], i["new"]) for i in one["items"]],
        )
        for one in history["changes"]
    ] == [
        ("2026-01-15T14:00:00Z", str(world.editor.id), [("status", "In Progress", "In Review")]),
        (
            "2026-01-15T11:00:00Z",
            str(world.editor.id),
            [("status", "To Do", "In Progress"), ("assignee", None, "Bruno Blu")],
        ),
    ]
    first = await get(world.editor, f"/database-rows/{here.row('bug')}/changes", limit=1)
    rest = await get(
        world.editor, f"/database-rows/{here.row('bug')}/changes", before=first["next_before"]
    )
    assert first["changes"] + rest["changes"] == history["changes"]
    assert rest["next_before"] is None


async def test_who_reads_what_of_the_small_jira(world, db):
    here = await bring(world, db, site())
    rows = {name: here.row(name) for name in here.site.issues}

    async def opened(actor: Actor) -> set[str]:
        statuses = {
            name: (await actor.client.get(f"/database-rows/{id}")).status_code
            for name, id in rows.items()
        }
        assert set(statuses.values()) <= {200, 404}
        return {name for name, status in statuses.items() if status == 200}

    ops = {"server_down", "check_0", "check_1", "check_2"}
    assert await opened(world.owner) == {"epic", "bug", "subtask", "hidden", "archived"} | ops
    assert await opened(world.editor) == {"epic", "bug", "subtask", "hidden"} | ops
    assert await opened(world.viewer) == {"bug"} | ops
    # Who runs the workspace and is nobody in that Jira finds the project, and nothing in it.
    assert await opened(world.admin) == set()

    vault = [key[1] for key in here.ids if key[0] == "kept_comments" and "developers" in key[1]]
    page_id = here.ids["kept_comments", vault[0]]
    assert "vault" in said_in((await threads(world.editor, page_id))[0])
    # The reporter reads the issue, and not what the developers said to each other.
    await get(world.viewer, f"/pages/{page_id}", 404)
    [other] = [
        id for (kind, key), id in here.ids.items() if kind == "kept_comments" and key not in vault
    ]
    # Of the reviewers, only Elsa: who has no account yet.
    for actor in (world.owner, world.editor, world.viewer):
        await get(actor, f"/pages/{other}", 404)


async def test_the_report_says_which_issue_and_which_field(world, db):
    there = site()
    jira, issue = there.jira, there.issues["bug"]
    # Two files with a name some disks refuse, or no disk takes, and one the backup does not have.
    names = ('What "now"?.txt', "bill\u202efdp.exe", "gone.txt")
    files = [jira.attach(issue, name, b"x", present=name != "gone.txt") for name in names]
    here = await bring(world, db, there)
    told = await outcomes(world.owner, here.found)
    bug = {"id": str(here.row("bug")), "title": "It does not start"}
    on_bug = {kind for (kind, _), one in told.items() if one["on_page"] == bug}
    assert {"issue_comment", "worklog", "attachment", "change"} <= on_bug
    assert [told["attachment", id]["code"] for id in files] == [
        None,
        "attachment.renamed",
        "attachment.not_in_backup",
    ]
    assert {str(told["attachment", id]["on_page"]) for id in files} == {str(bug)}
    shown = (await read_row(world.editor, here.row("bug")))["Attachments"]
    assert shown == ["screen shot.png", names[0], "bill_fdp.exe"]
    app = here.site.projects["APP"]
    reporter = told["field", f"{app}:reporter"]
    assert reporter["on_page"] == {"id": str(here.database("APP")), "title": "Issues APP"}
    assert reporter["name"] == "Reporter"
    # What only the reviewers read is on a page of its own, which who runs the import may not
    # open: nothing says that it is there.
    closed = {
        str(id)
        for (kind, _), id in here.ids.items()
        if kind == "kept_comments"
        and (await world.owner.client.get(f"/pages/{id}")).status_code == 404
    }
    assert closed
    named = {one["on_page"]["id"] for one in told.values() if one["on_page"]}
    assert not closed & named
    assert not any("on" in one["detail"] for one in told.values())


def _roles(jira: Jira) -> dict[str, str]:
    return {row["name"]: row["id"] for row in jira.rows["ProjectRole"]}


async def test_who_could_not_log_in_is_let_in_by_nothing(api, world, db):
    """Ida and Tito are active in the directory, everything names them, and no group of theirs
    gives access to Jira."""
    there, ida = site(), await api.join(world.owner, world.acme, "ida@example.com", role="admin")
    jira, app, ops = there.jira, there.projects["APP"], there.projects["OPS"]
    keys = [jira.user("ida", "Ida", "ida@example.com"), jira.user("tito", "Tito", "tito@x.example")]
    jira.group("developers", keys)
    asked = []
    for key in keys:
        for role in _roles(jira).values():
            jira.actor(app, role, user=key)
        for project in (app, ops):
            for permission in ("BROWSE_PROJECTS", "EDIT_ISSUES", "ADMINISTER_PROJECTS"):
                jira.permit(project, permission, "user", key)
        asked.append(jira.issue(app, "Asked by them", by=key, assignee=key, watchers=[key]))
        jira.comment(asked[-1], "For us", by=key, role=_roles(jira)["Reviewers"])
    here = await bring(world, db, there)

    told = await outcomes(world.owner, here.found)
    assert {told["person", key]["code"] for key in keys} == {"person.without_access"}
    assert "tito@x.example" not in set(await db.scalars(select(AtlassianReader.email)))
    tito = await api.join(world.owner, world.acme, "tito@x.example", clearance_rank=30)
    await run_jobs()
    for actor in (ida, tito):
        for (kind, _), id in here.ids.items():
            if kind in ("issue", "database", "kept_comments", "sprint", "extra_page"):
                await get(actor, f"/pages/{id}", 404)
    accounts = {ida.id, tito.id}
    assert not accounts & set(await db.scalars(select(AudienceMember.user_id)))
    assert not accounts & set(await db.scalars(select(Audience.page_owner_id)))
    # Nor may they move an issue; what they asked for is there for who read it.
    database = await get(world.editor, f"/databases/{here.database('APP')}")
    [status] = [prop for prop in database["properties"] if prop["type"] == "status"]
    assert "rules" in str(status["config"])
    assert not [id for id in accounts if str(id) in str(status)]
    for id in asked:
        assert (await read_row(world.editor, here.ids["issue", id]))["row"]["title"]


async def test_what_belongs_to_another_project_has_no_name_for_who_may_not_open_it(world, db):
    """Everybody reads the fields of a database with what can be chosen in them. Carla reads
    "Operations" and may not open "The app", where what they are about to do has a name."""
    there = site()
    jira, app, ops = there.jira, there.projects["APP"], there.projects["OPS"]
    fields = {
        "field.project_by_key": jira.custom_field("Comes from", "project"),
        "field.version_by_id": jira.custom_field("Broken in", "multiversion"),
        "field.option_by_id": jira.custom_field("Reason", "select", ["Usual"], projects=[ops]),
    }
    of, broken, reason = fields.values()
    jira.context(reason, ["Takeover", "Lay-offs", "Known to all"], projects=[app])
    versions = {name: jira.version(app, f"{name} edition") for name in ("Takeover", "Known to all")}
    jira.version(app, "Lay-offs edition")
    # Carla reads one of the two issues that came from there, and what it says.
    closed = jira.level(ops, "Few", ("user", there.people["bruno"]))
    issues = {
        name: jira.issue(ops, "Moved here", level=level)
        for name, level in (("Takeover", closed), ("Known to all", None))
    }
    for name, issue in issues.items():
        jira.set_value(issue, of, app)
        jira.set_value(issue, broken, [versions[name]])
        jira.set_value(issue, reason, jira.option(reason, name))
    here = await bring(world, db, there)

    database = await world.viewer.client.get(f"/databases/{here.database('OPS')}")
    assert database.status_code == 200, database.text
    for name in ("Usual", "Known to all", "Known to all edition"):
        assert f'"{name}"' in database.text
    for name in ("Takeover", "Lay-offs", "The app"):
        assert name not in database.text
    rows = [await read_row(world.editor, here.ids["issue", issue]) for issue in issues.values()]
    assert [one["Comes from"] for one in rows] == [["APP"], ["APP"]]
    assert [one["Broken in"] for one in rows] == [[versions["Takeover"]], ["Known to all edition"]]
    assert [one["Reason"] for one in rows] == [jira.option(reason, "Takeover"), "Known to all"]
    told = await outcomes(world.owner, here.found)
    for code, field in fields.items():
        assert told["field", f"{ops}:{field}"]["code"] == code
    # Jira tells nobody who lets them read an issue or a project.
    for id in (here.row("bug"), here.database("APP"), here.database("OPS")):
        privacy = await world.viewer.client.get(f"/pages/{id}/privacy")
        assert not {"developers", "Reviewers", "Elsa"} & set(re.findall(r"\w+", privacy.text))


async def test_a_file_that_lost_its_bytes_has_them_when_a_project_is_opened(
    world, db, monkeypatch, caplog
):
    """Whatever took them: they are in the backup still, and are stored again."""
    there, look, counted = site(), common.without_bytes, {}
    app, ops = there.projects["APP"], there.projects["OPS"]

    async def gone(run, place) -> dict:
        # The projects open together: only that of the file takes it away.
        if place == app:
            async with SessionLocal() as session:
                key = await session.scalar(
                    select(Attachment.storage_key).where(Attachment.file_name == "screen shot.png")
                )
            await get_storage().delete(key)
        found = await look(run, place)
        counted[place] = len(found)
        return found

    monkeypatch.setattr(common, "without_bytes", gone)
    here = await bring(world, db, there)
    assert counted == {app: 1, ops: 0}
    assert "1 files without their bytes" in caplog.text
    id = here.ids["attachment", there.ids["attachment"]]
    response = await world.owner.client.get(f"/attachments/{id}/content")
    assert response.content == b"\x89PNG invented"


async def test_nobody_comes_in_when_the_backup_does_not_say_who_could_log_in(world, db):
    there = site()
    there.jira.rows["LicenseRoleGroup"].clear()
    here = await bring(world, db, there)
    told = await outcomes(world.owner, here.found)
    for id in there.projects.values():
        outcome = told["project", id]
        assert (outcome["state"], outcome["code"]) == ("missing", "access.untold")
    assert await db.scalar(select(func.count()).select_from(DatabaseRow)) == 0
    assert list(await db.scalars(select(AtlassianReader.email))) == []

    # The admin says it of one, and no other opens with it.
    places = _places(there)
    places[there.projects["OPS"]]["open"] = True
    data = there.jira.zip(with_attachments=True)
    found = await bring_in(world.owner, world.acme, data, places=places)
    ids = await _ids(db)
    told = await outcomes(world.owner, found)
    assert told["project", there.projects["OPS"]]["code"] == "project.opened_by_admin"
    assert told["project", there.projects["APP"]]["code"] == "access.untold"
    await get(world.viewer, f"/database-rows/{ids['issue', there.issues['server_down']]}")
    assert ("issue", there.issues["bug"]) not in ids


async def test_a_project_open_to_anyone_is_for_who_could_log_in(api, world, db):
    there, ida = site(), await api.join(world.owner, world.acme, "ida@example.com")
    there.jira.user("ida", "Ida", "ida@example.com")
    ops = there.projects["OPS"]
    there.jira.permit(ops, "BROWSE_PROJECTS", "group", None)
    here = await bring(world, db, there)
    told = await outcomes(world.owner, here.found)
    assert told["project", ops]["code"] == "project.was_public"
    assert told["project", there.projects["APP"]]["code"] is None
    row = f"/database-rows/{here.row('server_down')}"
    await get(world.viewer, row)
    for actor in (ida, world.admin):
        await get(actor, row, 404)


async def test_the_review_counts_who_is_behind_a_role(world, tmp_path):
    def viewers(there: Site) -> dict:
        path, index = tmp_path / f"{uuid.uuid4()}.zip", tmp_path / str(uuid.uuid4())
        path.write_bytes(there.jira.zip())
        found = write.survey(open_backup(path, index))
        return next(one["viewers"] for one in found["places"] if one["key"] == "APP")

    there = site()
    found = viewers(there)
    # Elsa has the role; Carla reads only what she reported.
    assert (found["people"], found["groups"], found["some"]) == (["elsa"], ["developers"], 1)
    there.jira.actor(there.projects["APP"], _roles(there.jira)["Reviewers"], group="everyone")
    found = viewers(there)
    assert (sorted(found["groups"]), found["some"]) == (["developers", "everyone"], 0)


def test_the_review_says_what_the_files_take(tmp_path):
    path = tmp_path / "backup.zip"
    path.write_bytes(site().jira.zip(with_attachments=True))
    found = write.survey(open_backup(path, tmp_path / "index"))
    # One of the files of "The app" is not in the backup.
    taken = {one["key"]: one["file_bytes"] for one in found["places"]}
    assert taken == {"APP": len(b"\x89PNG invented"), "OPS": len(b"it was the disk")}
    assert found["counts"]["attachment"] == 3


async def test_no_copy_or_setting_opens_an_issue_kept_for_some(world, db):
    """Issues with the same readers share one list of people, which is not of the row alone."""
    here = await bring(world, db, site())
    hidden, app = here.row("hidden"), here.database("APP")
    title = (await get(world.owner, f"/database-rows/{hidden}"))["title"]
    copied = await world.owner.client.post(f"/database-rows/{hidden}/duplicate", json={})
    assert (copied.status_code, copied.json()["code"]) == (409, "page.private_copy"), copied.text
    # One that everybody of the project reads is copied as any other.
    copied = await world.owner.client.post(f"/database-rows/{here.row('bug')}/duplicate", json={})
    assert copied.status_code == 201, copied.text
    await world.owner.client.post(f"/pages/{app}/duplicate", json={})
    # The name of its level is only on it: who reads the database learns neither the name nor that
    # an issue has one.
    level = "Security level in Jira"
    assert (await read_row(world.editor, hidden))[level] == "Only the lead"
    assert (await read_row(world.viewer, here.row("bug")))[level] is None
    assert "Only the lead" not in str(await get(world.viewer, f"/databases/{app}"))
    # To limit the rows by a person, or to open them again after, would forget who read them.
    assignee = next(
        prop["id"]
        for prop in (await get(world.owner, f"/databases/{app}"))["properties"]
        if prop["name"] == "Assignee"
    )
    limited = await world.owner.client.patch(
        f"/databases/{app}", json={"restricted_by": [assignee]}
    )
    assert limited.status_code == 409, limited.text
    # The copy of the database, if there is one, is without it.
    named = select(Page.id).where(Page.title.startswith(title))
    assert list(await db.scalars(named)) == [hidden]
    for actor, status in (
        (world.owner, 200),
        (world.editor, 200),
        (world.viewer, 404),
        (world.admin, 404),
    ):
        await get(actor, f"/pages/{hidden}", status)


async def test_the_numbers_and_the_workflow_go_on(world, db):
    there = site()
    # The last issue of OPS was deleted: its number is not given again.
    [ops] = [row for row in there.jira.rows["Project"] if row["key"] == "OPS"]
    ops["counter"] = 40
    here = await bring(world, db, there)
    # An issue that went away was APP-99.
    for actor, key, number in ((world.owner, "OPS", 41), (world.editor, "APP", 100)):
        made = await actor.client.post(
            f"/databases/{here.database(key)}/rows", json={"title": "A new one"}
        )
        assert made.status_code == 201, made.text
        assert made.json()["number"] == number
    # Who only browsed there only reads here.
    response = await world.editor.client.post(
        f"/databases/{here.database('OPS')}/rows", json={"title": "Not mine to make"}
    )
    assert response.status_code == 403

    database = await get(world.editor, f"/databases/{here.database('APP')}")
    [status] = [one for one in database["properties"] if one["type"] == "status"]
    names = {one["name"]: one["id"] for one in status["config"]["options"]}

    async def move(name: str, to: str) -> tuple[int, str | None]:
        response = await change(world.editor, here.row(name), values={status["id"]: names[to]})
        return response.status_code, response.json().get("code")

    # Nothing goes from "To Do" to "Done" in one step.
    assert await move("epic", "Done") == (409, "database_row.move_not_allowed")
    assert (await move("epic", "In Progress"))[0] == 200
    # Only who it is assigned to asks for a review, and nobody is.
    assert await move("epic", "In Review") == (403, "database_row.move_not_yours")
    # Approving sets the resolution, as there.
    assert (await move("bug", "Done"))[0] == 200
    assert (await read_row(world.editor, here.row("bug")))["Resolution"] == "Fixed"


async def test_who_has_no_account_keeps_their_name(world, db):
    there = site()
    elsa, app = there.people["elsa"], there.projects["APP"]
    issue = there.jira.issue(app, "Seen by Elsa", by=elsa, assignee=there.people["dino"])
    there.jira.comment(issue, "Look at this", by=elsa)
    there.jira.worklog(issue, 600, by=elsa, note="Tried it")
    there.jira.change(issue, ("priority", "Low", "High"), by=elsa, at=after(hours=1))
    here = await bring(world, db, there)
    row_id = here.ids["issue", issue]
    page = await get(world.editor, f"/pages/{row_id}")
    assert page["origin"] == {"author": "Elsa Bianchi", "editor": "Elsa Bianchi"}
    row = await read_row(world.editor, row_id)
    assert row["Reporter (no account)"] == "Elsa Bianchi"
    assert row["Assignee (no account)"] == "Dino Away"
    talk = await threads(world.editor, row_id)
    assert {comment["origin"]["author"] for one in talk for comment in one["comments"]} == {
        "Elsa Bianchi"
    }
    [change] = (await get(world.editor, f"/database-rows/{row_id}/changes"))["changes"]
    assert (change["author_id"], change["author_name"]) == (None, "Elsa Bianchi")


async def test_a_second_time_only_what_is_new_comes(world, db):
    there = site()
    here = await bring(world, db, there)
    app = there.projects["APP"]
    renamed = await change(world.editor, here.row("epic"), title="Ours now")
    assert renamed.status_code == 200, renamed.text
    before = await _counts(db)
    more = there.jira.issue(app, "Came later", by=there.people["bruno"], labels=["fresh", "urgent"])
    late = there.jira.comment(there.issues["bug"], "One more thing", by=there.people["bruno"])
    again = await bring(world, db, there)
    after_it = await _counts(db)
    assert {kind: after_it[kind] - before[kind] for kind in before} == {
        "rows": 1,
        "comments": 0,
        "changes": 0,
        "files": 0,
    }
    row = await read_row(world.editor, again.ids["issue", more])
    assert (row["row"]["title"], row["Labels"]) == ("Came later", ["urgent"])
    # A word that only some of the readers of the project see is no option: they all see those.
    assert row["Labels (not for everybody)"] == "fresh"
    assert (await read_row(world.editor, here.row("epic")))["row"]["title"] == "Ours now"
    told = await outcomes(world.owner, again.found)
    assert told["issue_comment", late]["code"] == "issue.already_here"
    assert told["issue_comment", late]["state"] == "missing"
    assert told["issue", there.issues["bug"]]["code"] == "issue.already_here"
    assert told["issue", there.issues["subtask"]]["state"] == "same"
    assert told["project", app]["code"] == "project.already_here"


async def _counts(db) -> dict[str, int]:
    models = {
        "rows": DatabaseRow,
        "comments": Comment,
        "changes": DatabaseRowChange,
        "files": Attachment,
    }
    return {
        name: await db.scalar(
            select(func.count()).where(Attachment.purpose == AttachmentPurpose.IMPORT_ASSET)
            if model is Attachment
            else select(func.count()).select_from(model)
        )
        for name, model in models.items()
    }


class Killed(BaseException):
    """The process is gone: nothing is caught, nothing is said."""


async def _all(db) -> dict[str, dict]:
    """:func:`everything`, with what only a database has."""
    found = await everything(db)
    tables = {
        "rows": (DatabaseRow, ("database_id", "values", "number", "position")),
        "changes": (
            DatabaseRowChange,
            ("row_id", "changed_at", "author_id", "author_name", "items"),
        ),
        "databases": (Database, ("properties", "next_number")),
        "views": (DatabaseView, ("database_id", "name", "layout", "config", "position")),
    }
    for name, (model, columns) in tables.items():
        rows = await db.execute(select(model.id, *(getattr(model, one) for one in columns)))
        found[name] = {row[0]: tuple(row[1:]) for row in rows}
    return found


async def test_a_run_killed_anywhere_ends_the_same(world, db, monkeypatch):
    """Killed as it is about to save each of its steps, and what is there in the end is what one
    that was never stopped leaves. Its removal too."""
    there = site()
    jira, app = there.jira, there.projects["APP"]
    # Of one project nobody may read anything, and one was not chosen: a run that starts again
    # has to say the same of what leads to them.
    there.projects["DARK"] = jira.project("DARK", "Nobody reads it")
    others = [
        jira.issue(project, "Elsewhere")
        for project in (there.projects["DARK"], jira.project("REST", "It stays there"))
    ]
    leads = jira.issue(app, "Leads away", description="As in DARK-1 and [REST-1], after APP-1.")
    for other in others:
        jira.link(leads, other)
    monkeypatch.setattr(write, "ISSUE_BATCH", 2)
    here = await bring(world, db, there)
    whole = await _all(db)
    assert len(whole["rows"]) == 12
    await act(world.owner, here.found, "remove")
    await run_jobs()
    await db.execute(delete(AtlassianOutcome))
    await db.commit()

    found = await analyzed(world.owner, world.acme, there.jira.zip(with_attachments=True))
    await choose(world.owner, found, places=_places(there), parity=False)
    await act(world.owner, found, "confirm")
    flush, steps, kills = run.Step.flush, 0, 0

    async def killed(self) -> None:
        nonlocal steps
        steps += 1
        await flush(self)
        if steps % 2 == 0:
            raise Killed

    monkeypatch.setattr(run.Step, "flush", killed)
    while (await read(world.owner, found))["state"] == "running":
        try:
            await run.run(uuid.UUID(found["id"]))
        except Killed:
            kills += 1
        assert kills < 100
    assert kills > 5
    monkeypatch.setattr(run.Step, "flush", flush)
    db.expire_all()
    again = await _all(db)
    for name, rows in whole.items():
        assert again[name] == rows, name

    undo, turns = write.JiraWriter.undo, 0

    async def cut(*args) -> set[uuid.UUID]:
        nonlocal turns
        turns += 1
        left = await undo(*args)
        if turns % 2 == 0:
            raise Killed
        return left

    monkeypatch.setattr(write.JiraWriter, "undo", cut)
    monkeypatch.setattr(run, "REMOVE_BATCH", 3)
    await act(world.owner, found, "remove")
    while (await read(world.owner, found))["state"] == "removing":
        with contextlib.suppress(Killed):
            await run.remove(uuid.UUID(found["id"]))
    assert (await read(world.owner, found))["kept"] == {}
    # The files go with a job of their own.
    await run_jobs()
    db.expire_all()
    left = await _all(db)
    left.pop("report")
    assert {name: list(rows)[:3] for name, rows in left.items() if rows} == {}


async def test_taking_it_out_leaves_what_people_changed(world, db):
    here = await bring(world, db, site())
    renamed = await change(world.editor, here.row("epic"), title="Ours now")
    assert renamed.status_code == 200, renamed.text
    await act(world.owner, here.found, "remove")
    await run_jobs()
    found = await read(world.owner, here.found)
    assert found["state"] == "removed", found
    assert found["kept"], found
    left = set(await db.scalars(select(Page.title).where(Page.project_id == _app(here))))
    # The row that was changed, and the database it is in.
    assert left == {"Ours now", "Issues APP"}
    ops = project_of(here.found, here.site.projects["OPS"])
    assert await db.scalar(select(func.count()).where(Page.project_id == ops)) == 0
    assert (await _counts(db))["changes"] == 0
    projects = await get(world.owner, f"/workspaces/{world.acme}/projects")
    assert str(ops) not in {project["id"] for project in projects}


def _app(here: Here) -> uuid.UUID:
    return project_of(here.found, here.site.projects["APP"])


# Saved filters: which of the issues below each means, or in brackets the word of it that a view
# cannot say. None: of another project, or not to be read.
FILTERS = {
    "status = Done": "c",
    'status != "To Do" AND priority >= Medium': "bc",
    "priority > Medium or priority = Low": "ad",
    "assignee is EMPTY": "d",
    "assignee = bruno and resolution = Unresolved": "ab",
    "assignee != bruno": "c",
    "assignee = dino": ("assignee",),
    "labels in (red, blue)": "ab",
    "labels not in (red)": "b",
    "labels not in (red) or labels is empty": "bcd",
    'statusCategory = "In Progress"': "b",
    "not (type = Bug or type = Epic)": "bd",
    '"Story points" > 2': "bc",
    "cf[{points}] = 1": "a",
    "key in (NEW-1, NEW-4)": "ad",
    "key > NEW-2": "cd",
    "created >= 2026-01-16": "cd",
    'created < "2026-01-16"': "ab",
    "due <= 2026-02-01": "a",
    "sprint = Alpha": "ab",
    "project in (NEW, OLD) and status = Done": "c",
    "project = OLD": None,
    'text ~ "word"': ("text",),
    "status was Done": ("status",),
    "status changed after 2026-01-01": ("status",),
    "issueFunction in linkedIssuesOf('x')": ("issuefunction",),
    "sprint in openSprints()": ("opensprints",),
    "votes > ": None,
}


async def test_a_filter_becomes_a_view_when_it_says_the_same(world, db):
    jira = Jira()
    anna = jira.user("anna", "Anna", "owner@example.com")
    bruno = jira.user("bruno", "Bruno", "editor@example.com")
    dino = jira.user("dino", "Dino", "dino@example.com")
    jira.group("everyone", [anna, bruno, dino])
    jira.application("jira-software", "everyone")
    project = jira.project("NEW", "New", lead=anna)
    old = jira.project("OLD", "Old", lead=anna)
    for one in (project, old):
        jira.permit(one, "BROWSE_PROJECTS", "applicationRole")
    points = jira.custom_field("Story points", "float")
    sprints = jira.custom_field("Sprint", "com.pyxis.greenhopper.jira:gh-sprint")
    query = jira.filter("Board", "project = NEW", owner=anna, shares=[{"type": "loggedin"}])
    alpha = jira.sprint("Alpha", board=jira.board("Board", {"All": [TO_DO, DONE]}, filter=query))
    for name, more in {
        "a": {"assignee": bruno, "labels": ["red", "blue"], "priority": HIGH, "type": BUG},
        "b": {"assignee": bruno, "labels": ["blue"], "status": IN_PROGRESS},
        "c": {"assignee": dino, "status": DONE, "resolution": FIXED, "type": BUG},
        "d": {"priority": LOW},
    }.items():
        at = after(hours=1 if name in "ab" else 24)
        fields = {points: {"a": 1.0, "b": 3.0, "c": 5.0, "d": 2.0}[name]}
        if name in "ab":
            fields[sprints] = [alpha]
        due = "2026-02-01" if name == "a" else None
        jira.issue(project, name, by=anna, at=at, fields=fields, due=due, **more)
    ids = {}
    for text in FILTERS:
        said = text.replace("{points}", points.removeprefix("customfield_"))
        if "project" not in text:
            said = f"project = NEW AND ({said})"
        shares = [{"type": "loggedin"}]
        ids[text] = jira.filter(text[:200], said, owner=anna, shares=shares)
    alone = jira.filter("Only mine", "project = NEW and status = Done", owner=anna)
    places = {id: {"name": id, "level_rank": 0} for id in (project, old)}
    found = await bring_in(world.owner, world.acme, jira.zip(), places=places)
    told = await outcomes(world.owner, found)
    database_id = (await _ids(db))["database", project]
    views = {
        view["name"]: view["id"]
        for view in await get(world.editor, f"/databases/{database_id}/views")
    }
    for text, wanted in FILTERS.items():
        outcome = told["filter", ids[text]]
        if not isinstance(wanted, str):
            assert text not in views
            if wanted is not None:
                assert outcome["code"] == "filter.not_as_view", (text, outcome)
                assert (outcome["detail"]["stopped_by"],) == wanted, (text, outcome)
            continue
        assert outcome["state"] != "missing", (text, outcome["code"], outcome["detail"])
        response = await world.editor.client.post(
            f"/databases/{database_id}/query", json={"view_id": views[text]}
        )
        assert response.status_code == 200, response.text
        rows = sorted(row["title"] for row in response.json()["rows"])
        assert rows == sorted(wanted), text
    # Its name says something to those it was not shared with.
    assert "Only mine" not in views
    assert told["filter", alone]["code"] == "filter.private"
