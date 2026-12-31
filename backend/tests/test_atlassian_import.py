"""A wiki of Confluence brought in: what is written, for whom, twice, half way and undone."""

import contextlib
import inspect
import io
import json
import re
import uuid
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, func, select, text, update

from syna.atlassian_import import common, parity, places, run
from syna.atlassian_import.archive import KEPT_FREE
from syna.atlassian_import.common import say
from syna.atlassian_import.confluence import write
from syna.atlassian_import.models import AtlassianOutcome
from syna.atlassian_import.rows import Outcome
from syna.atlassian_import.run import Step
from syna.audiences.models import Audience
from syna.comments.models import Comment
from syna.config import get_settings
from syna.db import SessionLocal
from syna.imports.models import ImportAsset
from syna.main import BODY_LIMITS
from syna.pages import brought_in
from syna.pages.models import Page
from syna.storage import service as storage
from syna.storage.backend import DiskUsage, LocalStorage, get_storage
from syna.storage.models import Attachment
from syna.storage.tasks import purge_trash
from syna.workspaces import people as workspace_people
from syna.workspaces.models import GroupMember, Project

from .atlassian_api import (
    act,
    analyzed,
    at_work,
    bring_in,
    choose,
    everything,
    id_of,
    outcomes,
    pages_of,
    place,
    project_of,
    read,
    threads_of,
)
from .atlassian_support import FakeConfluence
from .conftest import Actor
from .search_support import run_jobs


@pytest.fixture(autouse=True)
def _at_work(monkeypatch, tmp_path):
    with at_work(monkeypatch, tmp_path):
        yield


def team() -> FakeConfluence:
    """Anna owns the workspace, Bruno edits in it, Vera has the lowest clearance; Dino has no
    account."""
    wiki = FakeConfluence()
    wiki.user("anna", name="Anna Rossi", email="owner@example.com")
    wiki.user("bruno", name="Bruno Blu", email="editor@example.com")
    wiki.user("vera", name="Vera Verdi", email="viewer@example.com")
    wiki.user("dino", name="Dino Away", email="dino@example.com")
    wiki.group("staff", "anna", "bruno", "vera", "dino")
    return wiki


async def got(actor: Actor, page_id) -> dict:
    response = await actor.client.get(f"/pages/{page_id}")
    assert response.status_code == 200, response.text
    return response.json()


async def words_of(db, page_id) -> str:
    return await db.scalar(select(Page.content_text).where(Page.id == uuid.UUID(str(page_id))))


async def test_a_space_comes_in_whole(world, db):
    wiki = team()
    space = wiki.space("DEV", "Development", view=["group:staff"], edit=["user:anna", "user:bruno"])
    home = wiki.page(space, "Home", "<p>welcome</p>", by="anna")
    wiki.home(space, home)
    page = wiki.page(
        space, "Plans", "<p>one <strong>bold</strong></p>", by="dino", parent=home, note="first"
    )
    wiki.edit(page, "<p>two</p>", by="bruno", note="better")
    wiki.label(page, "roadmap")
    talk = wiki.comment(page, "<p>Nice</p>", by="bruno")
    wiki.comment(page, "<p>Thanks</p>", by="dino", parent=talk)
    file = wiki.attach(page, "notes.txt", b"some words", by="anna")
    wiki.blog(space, "We are open", "<p>news</p>", by="anna")
    found = await bring_in(world.owner, world.acme, wiki.zip())
    tree = await pages_of(world.editor, world.acme)
    titles = {page["title"]: page for page in tree.values()}
    assert titles.keys() >= {"Home", "Plans", "Blog", "We are open"}
    assert titles["Plans"]["parent_id"] == titles["Home"]["id"]
    assert titles["We are open"]["parent_id"] == titles["Blog"]["id"]
    project = await db.get_one(Project, project_of(found, space))
    assert (project.name, str(project.home_page_id)) == ("Development", titles["Home"]["id"])

    plans = await got(world.editor, titles["Plans"]["id"])
    assert plans["created_by_id"] is None
    assert plans["updated_by_id"] == str(world.editor.id)
    assert plans["origin"] == {"author": "Dino Away", "editor": None}
    words = await words_of(db, plans["id"])
    assert "two" in words
    assert "roadmap" in words
    revisions = (await world.editor.client.get(f"/pages/{plans['id']}/revisions")).json()
    assert [(one["label"], one["origin"], one["created_by_id"]) for one in revisions] == [
        ("better", None, str(world.editor.id)),
        ("first", {"author": "Dino Away"}, None),
    ]
    (thread,) = await threads_of(world.editor, plans["id"])
    comments = thread["comments"]
    assert [(one["body"][0]["text"], one["origin"]) for one in comments] == [
        ("Nice", None),
        ("Thanks", {"author": "Dino Away"}),
    ]
    assert comments[0]["author"]["id"] == str(world.editor.id)
    said = await outcomes(world.owner, found)
    assert said["attachment", file]["state"] == "same"
    assert said["page", page]["state"] == "same"
    download = await world.editor.client.get(
        f"/attachments/{await id_of(db, found, 'attachment', file)}/content"
    )
    assert download.content == b"some words"

    # Whoever changes it here is who changed it last: the name of the source goes.
    renamed = await world.editor.client.patch(
        f"/pages/{titles['Home']['id']}", json={"title": "Start"}
    )
    assert renamed.json()["origin"] is None


async def test_everybody_there_is_not_everybody_here(api, world, db):
    """A space for any logged in user is for who had an account there and has one here: the
    workspace is open to it only when the admin says so of that space."""
    wiki = FakeConfluence()
    wiki.user("bruno", email="editor@example.com")
    wiki.user("vera", email="viewer@example.com", active=False)
    wiki.user("late", email="late@example.com")
    spaces = {
        key: wiki.space(key, view=["logged_in"], edit=["user:bruno"]) for key in ("SHUT", "OPEN")
    }
    named = wiki.space("NAMED", view=["user:bruno"])
    pages = {space: wiki.page(space, f"In {key}", by="bruno") for key, space in spaces.items()}
    pages[named] = wiki.page(named, "In NAMED", by="bruno")
    found = await analyzed(world.owner, world.acme, wiki.zip())
    choices = {
        space: {"name": space, "level_rank": 0, "open": space != spaces["SHUT"]} for space in pages
    }
    found = await choose(world.owner, found, places=choices, parity=False)
    for space in spaces.values():
        one = place(found, space)
        assert (one["everyone"], one["readers_if_open"], one["extra_if_open"]) == (True, 4, 3)
        assert one["readers"] == {
            "total": 2,
            "with_account": 1,
            "without_account": 1,
            "below_level": 0,
            "some": 0,
        }
    assert place(found, named)["readers_if_open"] is None
    await act(world.owner, found, "confirm")
    await run_jobs()
    found = await read(world.owner, found)
    ids = {await id_of(db, found, "page", page): space for space, page in pages.items()}

    async def reads(actor: Actor) -> set[str]:
        return {ids[id] for id in await pages_of(actor, world.acme) if id in ids}

    assert await reads(world.editor) == set(pages)
    for actor in (world.owner, world.admin, world.viewer):
        assert await reads(actor) == {spaces["OPEN"]}
    said = await outcomes(world.owner, found, kind="space")
    assert said["space", spaces["OPEN"]]["code"] == "space.opened_by_admin"
    assert said["space", spaces["OPEN"]]["detail"]["extra_readers"] == 3
    assert said["space", spaces["SHUT"]]["code"] is None
    # Whoever had an account there gets in the day they have one here.
    late = await api.join(world.owner, world.acme, "late@example.com", role="viewer")
    new = await api.join(world.owner, world.acme, "new@example.com", role="viewer")
    await run_jobs()
    assert await reads(late) == set(spaces.values())
    assert await reads(new) == {spaces["OPEN"]}
    # An address was enough for it: the log says to whom, and how much it opened.
    log = await world.owner.client.get(
        f"/workspaces/{world.acme}/audit", params={"action": "atlassian_import.admit"}
    )
    assert [(one["target_id"], one["metadata"]) for one in log.json()["items"]] == [
        (str(late.id), {"projects": 2, "kept_pages": 1})
    ]


async def test_links_go_where_they_went(world, db):
    """To a page that comes later, to another space, by an old address; and to a page not every
    reader may open, whose title is no word of the one that points to it."""
    wiki = team()
    one = wiki.space("ONE", view=["group:staff"])
    two = wiki.space("TWO", view=["user:bruno"])
    secret = wiki.page(two, "Payroll", "<p>figures</p>", by="bruno")

    def link(title: str, space: str = "", words: str = "") -> str:
        key = f' ri:space-key="{space}"' if space else ""
        body = f"<ac:link-body>{words}</ac:link-body>" if words else ""
        return f'<ac:link><ri:page{key} ri:content-title="{title}" />{body}</ac:link>'

    body = (
        f"<p>see {link('Later')} and {link('Payroll', 'TWO')}, "
        f"{link('Payroll', 'TWO', 'the figures')}, {link('Nowhere')}</p>"
    )
    first = wiki.page(one, "First", body, by="anna")
    later = wiki.page(one, "Later", '<p><a href="/display/ONE/First">back</a></p>', by="anna")
    remark = wiki.comment(
        first,
        f"<p>as in {link('Payroll', 'TWO')} it says, and {link('Later', words='more')}</p>",
        by="anna",
    )
    places = {space: {"name": space, "level_rank": 0} for space in (one, two)}
    found = await bring_in(world.owner, world.acme, wiki.zip(), places=places)
    ids = {
        name: await id_of(db, found, "page", id)
        for name, id in {"first": first, "later": later}.items()
    }
    content = await db.scalar(select(Page.content_json).where(Page.id == uuid.UUID(ids["first"])))
    text = json.dumps(content)
    assert ids["later"] in text
    assert "the figures" in text
    assert "Payroll" not in text
    assert f"/pages/{ids['first']}" in json.dumps(
        await db.scalar(select(Page.content_json).where(Page.id == uuid.UUID(ids["later"])))
    )
    said = await outcomes(world.owner, found)
    links = [said["link", f"{first}:{number}"]["code"] for number in range(4)]
    assert links == [None, "link.hidden_from_some", "link.hidden_from_some", "link.not_found"]
    assert said["link", f"{first}:0"]["detail"] == {"kind": "page"}
    assert said["page", first]["detail"]["lost"]["link.hidden_from_some"] == 1
    # Who may not open it has words that say that there is one; who may, its title too.
    (block, *_) = content["content"][0]["content"]
    line = block["content"][0]["content"]
    at = next(
        n
        for n, node in enumerate(line)
        if node.get("text", "").startswith(" (a page not everybody here can open)")
    )
    payroll = await id_of(db, found, "page", secret)
    assert line[at - 1] == {"type": "pageMention", "attrs": {"pageId": payroll}}
    (thread,) = await threads_of(world.viewer, ids["first"])
    words = "".join(node.get("text", "") for node in thread["comments"][0]["body"])
    assert words == "as in  (a page not everybody here can open) it says, and more"
    (link,) = [node for node in thread["comments"][0]["body"] if node.get("text") == "more"]
    here = get_settings().public_base_url
    assert link["marks"] == [{"type": "link", "attrs": {"href": f"{here}/pages/{ids['later']}"}}]
    (thread,) = await threads_of(world.editor, ids["first"])
    assert {"type": "pageMention", "attrs": {"pageId": payroll}} in thread["comments"][0]["body"]
    assert said["comment", remark]["detail"]["lost"] == {"link.hidden_from_some": 1}


async def test_a_passage_only_some_were_shown_is_no_quote(world, db):
    """A part a macro shows to some does not come. A comment on words of it comes, on the page:
    what those words were stays out, also when an earlier version had them there."""
    wiki = team()
    space = wiki.space("DEV", view=["group:staff"])
    marked = '<ac:inline-comment-marker ac:ref="{}">{}</ac:inline-comment-marker>'
    guarded = (
        '<ac:structured-macro ac:name="show-if"><ac:parameter ac:name="group">board'
        "</ac:parameter><ac:rich-text-body><p>"
        + marked.format("m1", "the bonus")
        + "</p></ac:rich-text-body></ac:structured-macro>"
    )
    now = wiki.page(space, "Now", "<p>open words</p>" + guarded, by="anna")
    then = wiki.page(space, "Then", "<p>open words</p>" + guarded, by="anna")
    wiki.edit(then, "<p>open words</p>", by="anna")
    plain = wiki.page(space, "Plain", "<p>" + marked.format("m1", "the plan") + "</p>", by="anna")
    wiki.edit(plain, "<p>open words</p>", by="anna")
    said = {
        page: wiki.comment(page, "<p>agreed</p>", by="anna", marker="m1", quote=quote)
        for page, quote in ((now, "the bonus"), (then, "the bonus"), (plain, "the plan"))
    }
    found = await bring_in(world.owner, world.acme, wiki.zip())
    rows = await outcomes(world.owner, found)
    for page, quote, code in (
        (now, "…", "comment.passage_hidden"),
        (then, "…", "comment.passage_hidden"),
        (plain, "the plan", "comment.passage_gone"),
    ):
        (thread,) = await threads_of(world.editor, await id_of(db, found, "page", page))
        assert thread["quote"] == quote
        assert rows["comment", said[page]]["code"] == code


async def test_who_added_a_file_is_named(world, db):
    """Also when they have no account here: by the name they had there."""
    wiki = team()
    space = wiki.space("DEV", view=["group:staff"])
    page = wiki.page(space, "Plans", by="anna")
    wiki.attach(page, "ours.txt", b"one", by="bruno")
    wiki.attach(page, "theirs.txt", b"two", by="dino")
    asked = wiki.attach(page, 'Why? "This": 3 < 4.txt', b"three", by="dino")
    marked = wiki.attach(page, "a\u202etxt.exe", b"four", by="dino")
    found = await bring_in(world.owner, world.acme, wiki.zip())
    project = await db.scalar(
        select(Page.project_id).where(Page.id == uuid.UUID(await id_of(db, found, "page", page)))
    )
    listed = await world.editor.client.get(f"/projects/{project}/files")
    assert listed.status_code == 200, listed.text
    added = {one["name"]: one["uploader"] for one in listed.json()["files"]}
    assert (added["ours.txt"]["name"], added["ours.txt"]["user_id"]) == (
        "Editor",
        str(world.editor.id),
    )
    assert added["theirs.txt"]["name"] == "Dino Away"
    assert added["theirs.txt"]["user_id"] is None
    # A name stays as it was there, but for what would show it as another.
    assert {'Why? "This": 3 < 4.txt', "a_txt.exe"} <= added.keys()
    said = await outcomes(world.owner, found, kind="attachment")
    assert said["attachment", asked]["code"] is None
    assert said["attachment", marked]["code"] == "attachment.renamed"


async def test_a_detail_may_have_any_name(world, db):
    """What is said of an element has the names of its own: those of the parameters too."""
    names = inspect.signature(Step.changed).parameters.keys() | {"state", "place", "id"}
    detail = dict.fromkeys(names, 1)
    step = Step(session=db, run=SimpleNamespace(id=uuid.uuid4()))
    say(
        step,
        [
            Outcome("link", "1", None, detail=detail),
            Outcome("link", "2", "link.not_found", missing=True, detail=detail),
            Outcome("link", "3", "link.hidden_from_some", detail=detail),
        ],
    )
    assert [one["detail"] for one in step._outcomes.values()] == [detail] * 3


async def test_a_deadlock_is_no_end(world, db, monkeypatch):
    """Postgres settles a deadlock by ending one of the two: the import goes on from what it
    had saved, and gives up only when it never gets further."""
    wiki = team()
    space = wiki.space("DEV", view=["group:staff"])
    pages = [wiki.page(space, f"Page {number}", by="anna") for number in range(3)]
    insert_pages, calls = brought_in.insert_pages, []

    async def ended(session, **rows):
        calls.append(len(rows["pages"]))
        await insert_pages(session, **rows)
        if ended.always or len(calls) == 1:
            await session.execute(text("DO $$ BEGIN RAISE SQLSTATE '40P01'; END $$"))

    ended.always = False
    monkeypatch.setattr(brought_in, "insert_pages", ended)
    found = await bring_in(world.owner, world.acme, wiki.zip())
    titles = [page["title"] for page in (await pages_of(world.owner, world.acme)).values()]
    assert titles.count("Page 1") == 1
    assert found["report"]["page"] == {"same": len(pages)}

    ended.always = True
    wiki.page(space, "Page 4", by="anna")
    found = await analyzed(world.owner, world.acme, wiki.zip())
    await act(world.owner, found, "confirm")
    await run_jobs()
    found = await read(world.owner, found)
    assert (found["state"], found["error"]) == ("failed", "gave_up")


def busy() -> tuple[FakeConfluence, dict[str, str]]:
    """Some of everything, in spaces and pages kept for some."""
    wiki = team()
    ids = {}
    ids["dev"] = dev = wiki.space("DEV", view=["group:staff"], edit=["user:bruno"])
    ids["hr"] = hr = wiki.space("HR", view=["user:anna", "user:dino"], edit=["user:anna"])
    ids["old"] = wiki.space("OLD", view=["logged_in"], archived=True)
    ids["home"] = home = wiki.page(dev, "Home", "<p>welcome</p>", by="anna")
    wiki.home(dev, home)
    parent = home
    for number in range(6):
        parent = ids[f"page {number}"] = page = wiki.page(
            dev, f"Page {number}", f"<p>text {number}</p>", by="dino", parent=parent
        )
        wiki.edit(page, f"<p>more {number}</p>", by="bruno", note="again")
        remark = wiki.comment(page, f"<p>said {number}</p>", by="vera", resolved=number == 2)
        wiki.comment(page, "<p>so it is</p>", by="dino", parent=remark)
        ids[f"file {number}"] = wiki.attach(page, f"{number}.txt", b"words", by="bruno")
    wiki.restrict(ids["page 3"], "view", "user:bruno", "user:dino")
    wiki.restrict(ids["page 1"], "edit", "user:anna")
    wiki.label(home, "start")
    ids["pay"] = wiki.page(hr, "Pay", "<p>figures</p>", by="anna")
    ids["news"] = wiki.blog(dev, "News", "<p>today</p>", by="anna")
    ids["form"] = wiki.template("Minutes", "<p>who was there</p>", space=dev)
    ids["gone"] = wiki.page(ids["old"], "Gone", "<p>before</p>", by="anna")
    listed = (
        '<ac:structured-macro ac:name="contentbylabel"><ac:parameter ac:name="cql">'
        "label = &quot;start&quot;</ac:parameter></ac:structured-macro>"
    )
    ids["list"] = wiki.page(dev, "Where to start", listed, by="anna")
    # Its links go to one that only some read, and to one that nobody reads and does not come.
    wiki.user("away", name="Away Now", email=None)
    ids["shut"] = shut = wiki.page(dev, "Shut", "<p>closed</p>", by="anna")
    wiki.restrict(shut, "view", "user:away")
    wiki.attach(shut, "shut.txt", b"closed", by="anna")
    links = "".join(
        f'<p>See <ac:link><ri:page ri:content-title="{title}" /></ac:link></p>'
        for title in ("Page 3", "Shut")
    )
    links += (
        '<p><ac:link><ri:attachment ri:filename="shut.txt"><ri:page ri:content-title="Shut" />'
        "</ri:attachment></ac:link></p>"
    )
    ids["links"] = page = wiki.page(dev, "Links", links, by="anna")
    wiki.edit(page, f"<h2>Now</h2>{links}", by="bruno")
    wiki.comment(page, links, by="anna")
    return wiki, ids


async def test_a_full_disk_stops_it_before_it_starts_and_while_it_stores(world, db, monkeypatch):
    """With the reason, and it goes on once there is room. What the other spaces of the backup
    hold does not count."""
    wiki = team()
    space, other = (wiki.space(key, view=["group:staff"]) for key in ("DEV", "HUGE"))
    page = wiki.page(space, "Plans", by="anna")
    file = wiki.attach(page, "plans.txt", b"p" * 3000, by="anna")
    wiki.attach(wiki.page(other, "Films", by="anna"), "film.txt", b"f" * 9000, by="anna")
    free = 0

    async def usage(_) -> DiskUsage:
        return DiskUsage(total_bytes=2**40, free_bytes=KEPT_FREE + free)

    found = await analyzed(world.owner, world.acme, wiki.zip())
    monkeypatch.setattr(LocalStorage, "disk_usage", usage)
    chosen = {space: {"name": "Dev", "level_rank": 0}, other: None}
    await choose(world.owner, found, places=chosen, parity=False)

    async def go() -> dict:
        await act(world.owner, found, "confirm")
        await run_jobs()
        return await read(world.owner, found)

    free = 2999
    stopped = await go()
    assert (stopped["state"], stopped["error"]) == ("failed", "no_room")
    assert not (await everything(db))["projects"]
    # Enough as it starts, and then something else takes it.
    free, store = 3000, common.store

    async def filled(*args):
        nonlocal free
        free = -1
        return await store(*args)

    with monkeypatch.context() as patch:
        patch.setattr(common, "store", filled)
        stopped = await go()
    assert (stopped["state"], stopped["error"]) == ("failed", "no_room")
    assert not (await everything(db))["pages"]
    free = 0
    done = await go()
    assert (done["state"], done["error"]) == ("done", None)
    id = await id_of(db, found, "attachment", file)
    response = await world.owner.client.get(f"/attachments/{id}/content")
    assert response.content == b"p" * 3000


async def test_what_was_brought_in_goes_away(world, db):
    """And another import brings it in again as the first one did."""
    data = busy()[0].zip()
    before = {
        table.name: await db.scalar(select(func.count()).select_from(table))
        for table in (Page.__table__, Attachment.__table__, Audience.__table__, Comment.__table__)
    }
    first = await bring_in(world.owner, world.acme, data)
    there = await everything(db)
    assert all(there.values())
    assert await world.owner.client.get(f"/atlassian-imports/{first['id']}/changed-here")
    await act(world.owner, first, "remove")
    await run_jobs()
    assert (await read(world.owner, first))["kept"] == {}
    after = {
        table.name: await db.scalar(select(func.count()).select_from(table))
        for table in (Page.__table__, Attachment.__table__, Audience.__table__, Comment.__table__)
    }
    assert after == before
    left = await everything(db)
    # The report says what had come in; nothing of it is there.
    left.pop("report")
    assert not any(left.values()), {name: len(rows) for name, rows in left.items()}
    await db.execute(delete(AtlassianOutcome))
    await db.commit()
    await bring_in(world.owner, world.acme, data)
    again = await everything(db)
    for name, rows in there.items():
        assert again[name] == rows, name


async def test_what_somebody_changed_stays(world, db):
    """With what it is in; and only that."""
    wiki, ids = busy()
    found = await bring_in(world.owner, world.acme, wiki.zip())
    client = world.editor.client
    ids = {name: await id_of(db, found, "page", id) for name, id in ids.items()}
    renamed = await client.patch(f"/pages/{ids['page 2']}", json={"title": "Ours now"})
    assert renamed.status_code == 200, renamed.text
    said = await client.post(
        "/comment-threads",
        json={
            "target_type": "page",
            "target_id": ids["news"],
            "body": [{"type": "text", "text": "Read this"}],
        },
    )
    assert said.status_code == 201, said.text
    changed = await world.owner.client.get(f"/atlassian-imports/{found['id']}/changed-here")
    assert changed.json() == {"page": 2}
    await act(world.owner, found, "remove")
    await run_jobs()
    left = {page["title"] for page in (await pages_of(world.editor, world.acme)).values()}
    assert left == {"Home", "Page 0", "Page 1", "Ours now", "Blog", "News"}
    found = await read(world.owner, found)
    assert (found["state"], found["kept"]["page"]) == ("removed", 5)
    # What is still there is of the workspace: nobody gets in who was not in it.
    assert not (await everything(db))["awaited"]


class Killed(BaseException):
    """The process is gone: nothing is caught, nothing is said."""


async def test_a_run_killed_anywhere_ends_the_same(world, db, monkeypatch):
    """Killed as it is about to save each of its steps, one after the other: what is there in
    the end is what one that was never stopped leaves."""
    data = busy()[0].zip()
    monkeypatch.setattr(write, "PAGE_BATCH", 3)
    whole = await bring_in(world.owner, world.acme, data)
    there = await everything(db)
    await act(world.owner, whole, "remove")
    await run_jobs()
    await db.execute(delete(AtlassianOutcome))
    await db.commit()

    found = await analyzed(world.owner, world.acme, data)
    await choose(world.owner, found, parity=False)
    await act(world.owner, found, "confirm")
    flush, steps = Step.flush, 0

    async def killed(self) -> None:
        nonlocal steps
        steps += 1
        await flush(self)
        if steps % 2 == 0:
            raise Killed

    monkeypatch.setattr(Step, "flush", killed)
    kills = 0
    while (await read(world.owner, found))["state"] == "running":
        try:
            await run.run(uuid.UUID(found["id"]))
        except Killed:
            kills += 1
        assert kills < 100
    assert kills > 10
    monkeypatch.setattr(Step, "flush", flush)
    again = await everything(db)
    for name, rows in there.items():
        assert again[name] == rows, name

    # And so its removal.
    undo, turns = write.ConfluenceWriter.undo, 0

    async def cut(*args) -> set[uuid.UUID]:
        nonlocal turns
        turns += 1
        left = await undo(*args)
        if turns % 2 == 0:
            raise Killed
        return left

    monkeypatch.setattr(write.ConfluenceWriter, "undo", cut)
    monkeypatch.setattr(run, "REMOVE_BATCH", 5)
    await act(world.owner, found, "remove")
    while (await read(world.owner, found))["state"] == "removing":
        with contextlib.suppress(Killed):
            await run.remove(uuid.UUID(found["id"]))
    assert (await read(world.owner, found))["kept"] == {}
    await run_jobs()
    left = await everything(db)
    left.pop("report")
    assert {name: list(rows)[:3] for name, rows in left.items() if rows} == {}


@pytest.mark.parametrize("when", ["before", "between", "after"])
async def test_files_on_their_way_out_leave_those_that_come_in(world, db, monkeypatch, when):
    """The bytes of what was taken out are deleted by a job that may be late, or killed half
    way: it runs once the same files were stored again, or once their pages are there."""
    wiki = team()
    space = wiki.space("DEV", view=["group:staff"])
    page = wiki.page(space, "Plans", by="anna")
    file = wiki.attach(page, "notes.txt", b"some words", by="anna")
    first = await bring_in(world.owner, world.acme, wiki.zip())
    purge = storage.purge_trashed

    async def late(*_, **__) -> storage.PurgeBatch:
        return storage.PurgeBatch(scanned=0, deleted=0, cursor=None)

    monkeypatch.setattr(storage, "purge_trashed", late)
    await act(world.owner, first, "remove")
    await run_jobs()
    found = await analyzed(world.owner, world.acme, wiki.zip())
    await choose(world.owner, found, places=chosen_places(found), parity=False)
    await act(world.owner, found, "confirm")
    store = common.store

    async def stored(*args) -> common.Stored:
        done = await store(*args)
        async with SessionLocal() as session:
            await purge(session)
            await session.commit()
        return done

    if when == "before":
        async with SessionLocal() as session:
            await purge(session)
            await session.commit()
    if when == "between":
        monkeypatch.setattr(common, "store", stored)
    await run_jobs()
    assert (await read(world.owner, found))["state"] == "done"
    monkeypatch.setattr(storage, "purge_trashed", purge)
    await purge_trash.func()
    id = await id_of(db, found, "attachment", file)
    for actor in (world.editor, world.viewer):
        download = await actor.client.get(f"/attachments/{id}/content")
        assert (download.status_code, download.content) == (200, b"some words"), download.text
    # Nothing of the first is left behind.
    rows = (await db.scalars(select(Attachment.storage_key))).all()
    kept = [key async for key in get_storage().list_keys() if key.startswith(f"{world.acme}/")]
    assert sorted(kept) == sorted(rows)


async def test_no_file_is_away_from_its_page_when_a_place_is_opened(world, db, monkeypatch):
    """Whatever put it there: it goes back where its page is, for the same people, before
    anybody gets in."""
    wiki = team()
    space = wiki.space("DEV", view=["group:staff"])
    files = {}
    for title in ("Plans", "Pay"):
        page = wiki.page(space, title, by="anna")
        files[title] = wiki.attach(page, f"{title}.txt", title.encode(), by="anna")
        if title == "Pay":
            wiki.restrict(page, "view", "user:bruno")
    other = wiki.space("OTHER", view=["group:staff"])
    wiki.page(other, "Else", by="anna")
    settle, counted = places.settle_files, []

    async def astray(session, import_id, project_id) -> int:
        if not counted:
            pages = {
                page.title: page
                for page in await session.scalars(select(Page).where(Page.parent_id.is_(None)))
            }
            for title, wrong in (("Plans", "Pay"), ("Pay", "Plans")):
                await session.execute(
                    update(Attachment)
                    .where(Attachment.file_name == f"{title}.txt")
                    .values(
                        audience_id=pages[wrong].audience_id,
                        project_id=pages["Else"].project_id,
                    )
                )
        counted.append(await settle(session, import_id, project_id))
        return counted[-1]

    monkeypatch.setattr(places, "settle_files", astray)
    found = await analyzed(world.owner, world.acme, wiki.zip())
    await choose(world.owner, found, places=chosen_places(found), parity=False)
    await act(world.owner, found, "confirm")
    await run_jobs()
    assert (await read(world.owner, found))["state"] == "done"
    assert counted == [2, 0]
    readers = {"Plans": ("owner", "editor", "viewer"), "Pay": ("editor",)}
    for title, file in files.items():
        id = await id_of(db, found, "attachment", file)
        for name in ("owner", "admin", "editor", "viewer"):
            response = await getattr(world, name).client.get(f"/attachments/{id}/content")
            assert response.is_success == (name in readers[title]), (title, name)


async def test_a_file_that_lost_its_bytes_has_them_when_a_place_is_opened(
    world, db, monkeypatch, caplog
):
    """Whatever took them: they are in the backup still, and are stored again."""
    wiki = team()
    space = wiki.space("DEV", view=["group:staff"])
    files = {}
    for title in ("Plans", "Pay"):
        page = wiki.page(space, title, by="anna")
        files[title] = wiki.attach(page, f"{title}.txt", title.encode(), by="anna")
    look, counted = common.without_bytes, []

    async def gone(run, place) -> dict:
        if not counted:
            async with SessionLocal() as session:
                key = await session.scalar(
                    select(Attachment.storage_key).where(Attachment.file_name == "Pay.txt")
                )
            await get_storage().delete(key)
        found = await look(run, place)
        counted.append(len(found))
        return found

    monkeypatch.setattr(common, "without_bytes", gone)
    found = await bring_in(world.owner, world.acme, wiki.zip())
    assert found["state"] == "done"
    assert counted == [1]
    assert "1 files without their bytes" in caplog.text
    for title, file in files.items():
        id = await id_of(db, found, "attachment", file)
        response = await world.owner.client.get(f"/attachments/{id}/content")
        assert response.content == title.encode(), title


async def test_a_file_somebody_kept_stays_where_it_is(world, db):
    """Its page went for ever and it did not: another import has the page again, and says that
    its file is somewhere else."""
    wiki = team()
    space = wiki.space("DEV", view=["group:staff"])
    page = wiki.page(space, "Plans", by="bruno")
    file = wiki.attach(page, "notes.txt", b"some words", by="bruno")
    first = await bring_in(world.owner, world.acme, wiki.zip())
    ids = [await id_of(db, first, kind, id) for kind, id in (("page", page), ("attachment", file))]
    page_id, file_id = map(uuid.UUID, ids)
    # As a page that is moved leaves the files another one shows too (``pages.move_page``).
    await db.execute(delete(ImportAsset).where(ImportAsset.attachment_id == file_id))
    await db.execute(delete(Page).where(Page.id == page_id))
    await db.commit()
    second = await bring_in(world.owner, world.acme, wiki.zip())
    said = await outcomes(world.owner, second)
    assert said["page", page]["state"] == "same"
    assert said["attachment", file]["code"] == "attachment.already_here"
    await act(world.owner, second, "remove")
    await run_jobs()
    download = await world.editor.client.get(f"/attachments/{file_id}/content")
    assert download.content == b"some words"


async def test_a_second_import_adds_what_is_new(world, db):
    """And leaves alone what is here: also what somebody moved, changed or threw away."""
    wiki, ids = busy()
    first = await bring_in(world.owner, world.acme, wiki.zip())
    here = {name: await id_of(db, first, "page", id) for name, id in ids.items()}
    client = world.editor.client
    assert (await client.patch(f"/pages/{here['page 0']}", json={"title": "Mine"})).is_success
    assert (await client.delete(f"/pages/{here['news']}")).is_success
    before = (await everything(db))["pages"]
    wiki.edit(ids["page 2"], "<p>later</p>", by="anna")
    wiki.restrict(ids["page 4"], "view", "user:anna")
    fresh = wiki.page(ids["dev"], "Fresh", "<p>new</p>", by="anna", parent=ids["page 0"])
    secret = wiki.page(ids["hr"], "Bonus", "<p>new</p>", by="anna", parent=ids["pay"])
    second = await bring_in(world.owner, world.acme, wiki.zip())
    after = (await everything(db))["pages"]
    new = {uuid.UUID(await id_of(db, first, "page", one)) for one in (fresh, secret)}
    assert after.keys() - before.keys() == new
    assert {id: page for id, page in after.items() if id in before} == before
    said = await outcomes(world.owner, second)
    assert said["page", ids["page 2"]]["code"] == "page.already_here"
    assert said["page", ids["page 1"]]["state"] == "same"
    assert said["space", ids["dev"]]["code"] == "space.already_here"
    # What is new is for who read it there, in a space that was kept for some from the start.
    titles = {page["title"] for page in (await pages_of(world.admin, world.acme)).values()}
    assert "Bonus" not in titles
    assert "Pay" not in titles
    # Undoing the second takes out what it added, and nothing of the first.
    await act(world.owner, second, "remove")
    await run_jobs()
    assert (await everything(db))["pages"] == before


# --- Whose readers the backup does not say ----------------------------------


async def group_of(actor: Actor, workspace_id: str, name: str, *people: Actor) -> str:
    created = await actor.client.post(f"/workspaces/{workspace_id}/groups", json={"name": name})
    assert created.status_code == 201, created.text
    async with SessionLocal() as session:
        session.add_all(
            GroupMember(
                workspace_id=uuid.UUID(workspace_id),
                group_id=uuid.UUID(created.json()["id"]),
                user_id=person.id,
            )
            for person in people
        )
        await session.commit()
    return created.json()["id"]


def of_one_space(*view: str) -> tuple[FakeConfluence, str, str]:
    """The export of one space: no account, no group, and nothing of who may use the site."""
    wiki = FakeConfluence(scope="space")
    wiki.user("anna", email="owner@example.com")
    space = wiki.space("DEV", view=list(view), edit=["group:crew"])
    return wiki, space, wiki.page(space, "Plans", "<p>words</p>", by="anna")


def chosen_places(found: dict, **choice) -> dict[str, dict]:
    return {
        one["id"]: {"name": one["name"], "level_rank": 0, **choice}
        for one in found["analysis"]["places"]
    }


async def titles_of(actor: Actor, workspace_id: str) -> set[str]:
    return {page["title"] for page in (await pages_of(actor, workspace_id)).values()}


@pytest.mark.parametrize("view", ["group:staff", "anonymous"])
async def test_nobody_reads_what_the_backup_does_not_say(world, view):
    """It stays out, unless the admin says that everybody read it, told how many that is."""
    wiki, space, page = of_one_space(view)
    found = await analyzed(world.owner, world.acme, wiki.zip())
    one = place(found, space)
    assert (one["untold"], one["everyone"]) == (True, False)
    found = await choose(world.owner, found, places=chosen_places(found), parity=False)
    assert place(found, space)["readers_if_open"] == place(found, space)["extra_if_open"] == 4
    await act(world.owner, found, "confirm")
    await run_jobs()
    assert "Plans" not in await titles_of(world.owner, world.acme)
    said = await outcomes(world.owner, found)
    assert said["space", space]["code"] == "access.untold"
    assert said["page", page]["state"] == "missing"

    found = await analyzed(world.owner, world.acme, wiki.zip())
    opened = chosen_places(found, open=True)
    await choose(world.owner, found, places=opened, parity=False)
    await act(world.owner, found, "confirm")
    await run_jobs()
    assert "Plans" in await titles_of(world.viewer, world.acme)
    said = (await outcomes(world.owner, found))["space", space]
    assert (said["code"], said["detail"]["extra_readers"]) == ("space.opened_by_admin", 4)


async def test_a_group_is_said_by_hand(api, world, db):
    """Which group of here one of the backup is: one with the same name is only a suggestion,
    and lets nobody in until somebody says so. Then who is in it here reads, and nobody else."""
    wiki, space, _ = of_one_space("group:staff")
    other = wiki.page(space, "For a few", by="anna")
    wiki.restrict(other, "view", "group:board")
    staff = await group_of(world.owner, world.acme, "Staff", world.editor, world.viewer)
    board = await group_of(world.owner, world.acme, "Leaders", world.viewer, world.admin)
    found = await analyzed(world.owner, world.acme, wiki.zip())
    groups = {one["name"]: one for one in found["analysis"]["groups"]}
    assert groups["staff"]["group_id"] is None
    assert groups["staff"]["suggested"] == {"id": staff, "name": "Staff"}
    assert groups["board"]["suggested"] is None
    assert place(found, space)["readers"]["total"] == 0
    await choose(world.owner, found, 404, groups={"staff": str(uuid.uuid4())})
    await choose(world.owner, found, 404, groups={"nobody": staff})
    found = await choose(
        world.owner,
        found,
        places=chosen_places(found),
        groups={"staff": staff, "board": board},
        parity=False,
    )
    assert not place(found, space)["untold"]
    assert place(found, space)["readers"]["with_account"] == 2
    readers = await world.owner.client.get(
        f"/atlassian-imports/{found['id']}/places/{space}/readers"
    )
    assert {one["user_id"] for one in readers.json()["items"]} == {
        str(world.editor.id),
        str(world.viewer.id),
    }
    await act(world.owner, found, "confirm")
    # Who is in it is taken now: who comes in later was not said to have read it.
    late = await api.join(world.owner, world.acme, "late@example.com", role="viewer")
    async with SessionLocal() as session:
        session.add(
            GroupMember(
                workspace_id=uuid.UUID(world.acme), group_id=uuid.UUID(staff), user_id=late.id
            )
        )
        await session.commit()
    await run_jobs()
    assert {"Plans"} == await titles_of(world.editor, world.acme) & {"Plans", "For a few"}
    # Nobody of the board who is not of the staff: the page is inside the space.
    assert {"Plans", "For a few"} <= await titles_of(world.viewer, world.acme)
    for actor in (world.owner, world.admin, late):
        assert not await titles_of(actor, world.acme) & {"Plans", "For a few"}
    said = await outcomes(world.owner, found, kind="group")
    assert said["group", "staff"]["code"] == "group.matched_by_admin"


async def test_who_may_have_left_comes_in_only_when_somebody_says_so(api, world, db):
    """The backup of one space names people and does not say who of them had left: neither one
    with an account here nor one who comes later reads anything until the admin says that they
    could all still log in."""
    wiki = FakeConfluence(scope="space")
    # In such a backup only who wrote has an address, on the user itself.
    for name, role in (("anna", "editor"), ("gone", "viewer"), ("late", "late")):
        wiki.user(name, email=f"{role}@example.com")
    space = wiki.space("DEV", view=["user:anna", "user:gone", "user:late"], edit=["user:anna"])
    page = wiki.page(space, "Plans", "<p>words</p>", by="anna")
    data = wiki.zip()
    found = await analyzed(world.owner, world.acme, data)
    assert found["analysis"]["unsaid_people"] == {"total": 3, "with_account": 2, "active": False}
    assert place(found, space)["readers"]["total"] == 0
    assert (place(found, space)["nobody"], place(found, space)["untold"]) == (1, True)
    found = await choose(world.owner, found, places=chosen_places(found), parity=False)
    await act(world.owner, found, "confirm")
    await run_jobs()
    said = await outcomes(world.owner, found)
    assert said["space", space]["state"] == "missing"
    assert {said["person", key]["code"] for kind, key in said if kind == "person"} == {
        "person.not_said_active"
    }
    late = await api.join(world.owner, world.acme, "late@example.com", role="viewer")
    everybody = (world.owner, world.admin, world.editor, world.viewer, late)
    for actor in everybody:
        assert "Plans" not in await titles_of(actor, world.acme)

    found = await analyzed(world.owner, world.acme, data)
    found = await choose(
        world.owner, found, places=chosen_places(found), parity=False, people_active=True
    )
    assert found["analysis"]["unsaid_people"]["active"]
    assert place(found, space)["readers"]["with_account"] == 3
    assert (place(found, space)["nobody"], place(found, space)["untold"]) == (0, False)
    await act(world.owner, found, "confirm")
    await run_jobs()
    assert await id_of(db, found, "page", page)
    assert [("Plans" in await titles_of(actor, world.acme)) for actor in everybody] == [
        *(False, False),
        *(True, True, True),
    ]


async def test_nobody_comes_in_when_the_site_does_not_say_who_may(world):
    """A backup of the whole site always says who may log in: one that does not is not whole,
    and lets nobody in."""
    wiki = FakeConfluence(open_site=False)
    wiki.user("bruno", email="editor@example.com")
    wiki.group("staff", "bruno")
    wiki.permit(None, "SYSTEMADMINISTRATOR", "user:bruno")
    space = wiki.space("DEV", view=["group:staff", "user:bruno"])
    wiki.page(space, "Plans", by="bruno")
    found = await analyzed(world.owner, world.acme, wiki.zip())
    assert found["analysis"]["unsaid_people"] is None
    assert place(found, space)["readers"]["total"] == 0
    # Whatever is said: that question is of the backup of a space.
    found = await choose(
        world.owner, found, places=chosen_places(found), parity=False, people_active=True
    )
    assert place(found, space)["readers"]["total"] == 0
    await act(world.owner, found, "confirm")
    await run_jobs()
    for actor in (world.owner, world.admin, world.editor, world.viewer):
        assert "Plans" not in await titles_of(actor, world.acme)


async def test_who_only_administers_the_site_reads_nothing(world):
    """Named by the right of a space to be seen, with an account here: to administer Confluence
    is not said to let anybody use it. The admin is told how many they are, and may say by hand
    that they are of a group that did."""
    wiki = FakeConfluence()
    wiki.user("anna", email="viewer@example.com")
    wiki.user("bruno", email="editor@example.com")
    wiki.group("staff", "anna", "bruno")
    wiki.permit(None, "SYSTEMADMINISTRATOR", "group:staff")
    wiki.permit(None, "USECONFLUENCE", "user:anna", "group:users")
    space = wiki.space("DEV", view=["group:staff"])
    wiki.page(space, "Plans", by="anna")
    found = await analyzed(world.owner, world.acme, wiki.zip())
    losses = {one["code"]: one["count"] for one in found["analysis"]["losses"]}
    assert losses["person.only_admin"] == 1
    assert "person.without_access" not in losses
    found = await choose(world.owner, found, places=chosen_places(found), parity=False)
    assert place(found, space)["readers"]["with_account"] == 1
    users = await group_of(world.owner, world.acme, "Users", world.editor)
    said = await choose(world.owner, found, groups={"users": users})
    assert place(said, space)["readers"]["with_account"] == 2
    await choose(world.owner, found, groups={"users": None})
    await act(world.owner, found, "confirm")
    await run_jobs()
    assert "Plans" in await titles_of(world.viewer, world.acme)
    for actor in (world.owner, world.admin, world.editor):
        assert "Plans" not in await titles_of(actor, world.acme)
    [person] = [
        one
        for (_, key), one in (await outcomes(world.owner, found, kind="person")).items()
        if key == wiki.key("bruno")
    ]
    assert person["code"] == "person.without_access"


async def test_who_was_shut_out_is_not_brought_back_by_a_group(world):
    """A group matched by hand is of who could log in: not of who the source had shut out, and
    not of who is there only here, unless they are said to be of a group that could."""
    wiki = FakeConfluence()
    wiki.user("bruno", email="editor@example.com", active=False)
    wiki.user("anna", email="admin@example.com")
    wiki.permit(None, "USECONFLUENCE", "group:users", "user:anna")
    space = wiki.space("DEV", view=["group:crew"])
    wiki.page(space, "Plans", by="anna")
    everybody = (world.admin, world.editor, world.viewer)
    crew = await group_of(world.owner, world.acme, "Crew", *everybody)
    users = await group_of(world.owner, world.acme, "Users", world.editor, world.viewer)
    found = await analyzed(world.owner, world.acme, wiki.zip())
    found = await choose(world.owner, found, places=chosen_places(found), groups={"crew": crew})
    assert place(found, space)["readers"]["with_account"] == 1
    found = await choose(world.owner, found, groups={"users": users}, parity=False)
    assert place(found, space)["readers"]["with_account"] == 2
    await act(world.owner, found, "confirm")
    await run_jobs()
    assert [("Plans" in await titles_of(actor, world.acme)) for actor in everybody] == [
        True,
        False,
        True,
    ]


def test_a_large_backup_passes_the_ceilings_of_the_api_and_of_the_proxy():
    path = f"/api/v1/workspaces/{uuid.uuid4()}/atlassian-imports"
    allowed = get_settings().atlassian_import_max_mb * 2**20
    limits = [limit() for route, limit in BODY_LIMITS if re.fullmatch(route, path)]
    assert [limit > allowed for limit in limits] == [True]
    proxy = (Path(__file__).parents[2] / "docker/Caddyfile").read_text()
    assert re.fullmatch(re.search(r"@backup path_regexp (\S+)", proxy)[1], path)
    # What is let through there is not stopped by the limit of the rest.
    assert len(re.findall(r"not path_regexp (\S*atlassian-imports\S*)", proxy)) == 1


async def test_what_may_open_more_is_accepted_first(world):
    """Restrictions of a page the backup does not name: one of these pages would open to more
    people than there, and nobody can say which. The admin has to say that it is fine."""
    wiki = team()
    wiki.page(wiki.space("DEV", view=["group:staff"]), "Plans", by="anna")
    wiki.add("ContentPermissionSet", type="View", owningContent=None)
    found = await analyzed(world.owner, world.acme, wiki.zip())
    assert found["analysis"]["to_accept"] == ["restriction.unknown_page"]
    await choose(world.owner, found, parity=False)
    refused = await act(world.owner, found, "confirm", 409)
    assert refused["code"] == "atlassian_import.not_accepted"
    found = await choose(world.owner, found, accept=["restriction.unknown_page"])
    assert found["analysis"]["to_accept"] == []
    await act(world.owner, found, "confirm")
    await run_jobs()
    assert (await read(world.owner, found))["state"] == "done"


async def test_the_backup_is_read_again_another_way(world):
    """The time zone and the groups in groups are of the reading: changing them reads again,
    and what was chosen before stays."""
    wiki = FakeConfluence(timezone="Europe/Rome")
    # The backup does not say it: only who knows that server can.
    wiki.directory(nested=None)
    wiki.user("bruno", email="editor@example.com")
    wiki.group("inner", "bruno")
    wiki.group("staff", groups=["inner"])
    space = wiki.space("DEV", view=["group:staff"])
    wiki.page(space, "Plans", by="bruno")
    found = await analyzed(world.owner, world.acme, wiki.zip(), nested_groups="false")
    assert place(found, space)["readers"]["total"] == 0
    await choose(world.owner, found, places=chosen_places(found, name="Ours"))
    again = await world.owner.client.post(
        f"/atlassian-imports/{found['id']}/read-again",
        json={"timezone": "Europe/Rome", "nested_groups": True},
    )
    assert again.status_code == 200, again.text
    await run_jobs()
    found = await read(world.owner, found)
    assert found["state"] == "analyzed"
    assert place(found, space)["readers"]["total"] == 1
    assert place(found, space)["choice"]["name"] == "Ours"


# --- Who sees the import itself ---------------------------------------------


async def test_the_import_is_of_who_started_it(world):
    """Another admin sees that there is one, and nothing of what is in the backup: running it
    opened nothing to them. Nobody else sees it at all."""
    wiki = team()
    space = wiki.space("DEV", "Layoffs", view=["user:anna"])
    wiki.page(space, "Names", by="anna")
    found = await analyzed(world.owner, world.acme, wiki.zip())
    path = f"/atlassian-imports/{found['id']}"
    for actor in (world.admin, world.editor, world.outsider):
        for tail in ("", "/people", "/report", "/report/totals", f"/places/{space}/readers"):
            assert (await actor.client.get(path + tail)).status_code == 404
        assert (await actor.client.post(f"{path}/confirm")).status_code == 404
    listed = await world.admin.client.get(f"/workspaces/{world.acme}/atlassian-imports")
    assert [one["id"] for one in listed.json()] == [found["id"]]
    assert "Layoffs" not in listed.text
    refused = await world.editor.client.get(f"/workspaces/{world.acme}/atlassian-imports")
    assert refused.status_code == 403


async def test_the_report_says_what_things_are_on(world, db):
    """A comment, a file or a version is told by its page, to who may read that page. Who runs
    the import and may not learns nothing of it: no title, no id, not even in the source."""
    wiki = team()
    space = wiki.space("DEV", view=["group:staff"], edit=["user:bruno"])
    parts: dict[str, dict[tuple[str, str], str | None]] = {}
    pages = {"Plans": wiki.page(space, "Plans", by="bruno")}
    pages["Layoffs"] = wiki.page(space, "Layoffs", by="bruno")
    wiki.restrict(pages["Layoffs"], "view", "user:bruno")
    for title, page in pages.items():
        parts[title] = {
            ("comment", wiki.comment(page, "<p>Well</p>", by="bruno")): None,
            ("attachment", wiki.attach(page, f"{title}.txt", b"words", by="bruno")): f"{title}.txt",
            ("attachment", wiki.attach(page, "gone.txt", None, by="bruno")): None,
            ("version", wiki.edit(page, "<p>More</p>", by="bruno")): None,
        }
    found = await bring_in(world.owner, world.acme, wiki.zip())
    plans, layoffs = [await id_of(db, found, "page", id) for id in pages.values()]
    assert (await world.owner.client.get(f"/pages/{layoffs}")).status_code == 404

    told = await outcomes(world.owner, found)
    for key, name in parts["Plans"].items():
        assert told[key]["on_page"] == {"id": plans, "title": "Plans"}, key
        assert told[key]["name"] == name
    for key in parts["Layoffs"]:
        assert (told[key]["on_page"], told[key]["name"], told[key]["title"]) == (None, None, None)
    path = f"/atlassian-imports/{found['id']}/report"
    whole = await world.owner.client.get(path, params={"limit": 200})
    assert "Layoffs" not in whole.text
    assert layoffs not in whole.text
    assert not any("on" in one["detail"] for one in told.values())

    # The page itself is told by what it is, and a search by title finds what is on it.
    assert told["page", pages["Plans"]]["on_page"] is None
    assert parts["Plans"].keys() < (await outcomes(world.owner, found, q="plan")).keys()
    assert (await outcomes(world.owner, found, q="plan", kind="comment")).keys() == {
        key for key in parts["Plans"] if key[0] == "comment"
    }
    assert await outcomes(world.owner, found, q="layoff") == {}
    # In the trash it is not read any more, and neither is what was on it told.
    assert (await world.editor.client.delete(f"/pages/{plans}")).is_success
    told = await outcomes(world.owner, found)
    assert all(told[key]["on_page"] is None for key in parts["Plans"])


async def test_the_report_calls_people_and_spaces_by_name(world, monkeypatch):
    """By the name they have here, if who runs the import may know of them. A space that stays
    out has the name the review showed; who has no account is an id: names are not kept."""
    wiki = team()
    there = {
        "DEV": wiki.space("DEV", "Development", view=["group:staff"]),
        "OLD": wiki.space("OLD", "Old plans", view=["group:staff"]),
    }
    wiki.page(there["DEV"], "Plans", by="dino")
    found = await analyzed(world.owner, world.acme, wiki.zip())
    places = chosen_places(found, name="Engineering")
    places[there["OLD"]] = None
    await choose(world.owner, found, places=places, parity=False)
    await act(world.owner, found, "confirm")
    await run_jobs()

    async def names(**asked) -> dict[tuple[str, str], str | None]:
        told = await outcomes(world.owner, found, **asked)
        return {key: one["name"] for key, one in told.items() if key[0] in ("person", "space")}

    bruno, dino = ("person", wiki.key("bruno")), ("person", wiki.key("dino"))
    here, away = ("space", there["DEV"]), ("space", there["OLD"])
    told = await names()
    assert (told[here], told[away]) == ("Engineering", "Old plans")
    assert (told[bruno], told[dino]) == ("Editor", None)
    assert await names(q="engin") == {here: "Engineering"}
    assert await names(q="old pl") == {away: "Old plans"}
    assert await names(q="edito") == {bruno: "Editor"}
    assert await names(q="dino") == {}

    # What a rule of Jira is called is for who administers that Jira.
    async with SessionLocal() as session:
        session.add(
            AtlassianOutcome(
                import_id=uuid.UUID(found["id"]),
                kind="automation_rule",
                source_id="7",
                state="missing",
                code="automation.rules",
                detail={"name": "Tell HR about the layoffs", "enabled": False},
            )
        )
        await session.commit()
    rule = (await outcomes(world.owner, found))["automation_rule", "7"]
    assert (rule["name"], rule["detail"]) == (None, {"enabled": False})

    async def only_themselves(session, principal, workspace_id=None):
        return {uuid.UUID(world.acme): {world.owner.id}}

    monkeypatch.setattr(workspace_people, "limits", only_themselves)
    told = await names()
    assert (told[bruno], told[here]) == (None, "Engineering")
    assert await names(q="edito") == {}


async def test_the_document_of_parity(world, monkeypatch):
    """It is made after the import, for who started it alone. What goes wrong there leaves the
    import as it is, and it can be asked again while the backup is there."""
    wiki = team()
    wiki.page(wiki.space("DEV", view=["group:staff"]), "Plans", by="anna")
    make = parity.make

    async def broken(*args, **more):
        raise RuntimeError("no")

    monkeypatch.setattr(parity, "make", broken)
    found = await bring_in(world.owner, world.acme, wiki.zip(), parity=True)
    assert (found["state"], found["parity"]) == ("done", "failed")
    path = f"/atlassian-imports/{found['id']}/parity"
    assert (await world.owner.client.get(path)).status_code == 404
    monkeypatch.setattr(parity, "make", make)
    asked = await world.owner.client.post(path)
    assert asked.status_code == 200, asked.text
    await run_jobs()
    assert (await read(world.owner, found))["parity"] == "ready"
    file = await world.owner.client.get(path)
    assert zipfile.ZipFile(io.BytesIO(file.content)).testzip() is None
    for actor in (world.admin, world.editor, world.outsider):
        assert (await actor.client.get(path)).status_code == 404
    # The backup went once it was made.
    assert (await world.owner.client.post(path)).status_code == 409
