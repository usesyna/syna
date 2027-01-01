"""What is said of an import: before it (the analysis), after it (the parity document), and of
many at once (the batch). Each has to be true, so each is compared here with what happened."""

import ast
import asyncio
import base64
import gzip
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
import uuid
from collections import Counter
from collections.abc import Awaitable, Callable, Iterator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pycrdt import XmlFragment, XmlText
from sqlalchemy import delete, func, insert, null, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import undefer

from syna import cli
from syna.atlassian_import import (
    analysis,
    analysis_jira,
    batch,
    check_parity,
    edition,
    parity,
    report,
    report_words,
    run,
    service,
)
from syna.atlassian_import.as_written import AsWritten
from syna.atlassian_import.confluence import plan as confluence_plan
from syna.atlassian_import.ids import object_id
from syna.atlassian_import.jira import plan as jira_plan
from syna.atlassian_import.jira.columns import property_id
from syna.atlassian_import.model import Text
from syna.atlassian_import.models import (
    AtlassianImport,
    AtlassianImportState,
    AtlassianObject,
    AtlassianOutcome,
    AtlassianReader,
    OutcomeState,
    Product,
)
from syna.atlassian_import.people import accounts_by_address
from syna.atlassian_import.recount import comment_text
from syna.atlassian_import.recount_traits import addresses_of, shows_others
from syna.atlassian_import.recount_words import compare, words_of
from syna.atlassian_import.recount_words import words as split
from syna.atlassian_import.text import to_comment, to_page
from syna.atlassian_import.text.wiki import _FACES
from syna.audiences.models import AudienceMember
from syna.comments.models import Comment, CommentThread
from syna.config import get_settings
from syna.databases.models import Database, DatabaseRow, DatabaseRowChange, DatabaseView
from syna.db import SessionLocal
from syna.errors import ApiError
from syna.imports.models import ImportAsset
from syna.pages.document import FRAGMENT, derive, from_text, load, replace_content
from syna.pages.models import Page, PageRevision
from syna.storage.backend import get_storage
from syna.storage.models import Attachment
from syna.templates.models import PageTemplate
from syna.workspaces.models import Invite, Project, ProjectVisibility, Workspace, WorkspaceMember

from .atlassian_api import at_work
from .atlassian_jira_support import Jira, Site, after, site
from .atlassian_support import FakeConfluence
from .test_atlassian_reports import decisions

SECRET = "Redundancies of the spring"
ABOUT = parity.About("Studio Uno", "Alfa", "en")


@pytest.fixture(autouse=True)
def _at_work(monkeypatch, tmp_path):
    with at_work(monkeypatch, tmp_path):
        yield


def company() -> FakeConfluence:
    """A small wiki with a bit of everything. Dino has no account in Syna."""
    wiki = FakeConfluence()
    wiki.user("anna", name="Anna Rossi", email="owner@example.com")
    wiki.user("bruno", name="Bruno Blu", email="editor@example.com")
    wiki.user("vera", name="Vera Verdi", email="viewer@example.com")
    wiki.user("dino", name="Dino Away", email="dino@example.com")
    wiki.group("staff", "anna", "bruno", "vera", "dino")
    wiki.group("board", "anna", "dino")
    dev = wiki.space("DEV", "Development", view=["group:staff"], edit=["user:anna", "user:bruno"])
    welcome = '<p>welcome <a href="https://example.org/first">to all</a></p>'
    home = wiki.page(dev, "Home", welcome, by="anna")
    wiki.home(dev, home)
    plans = wiki.page(dev, "Plans", "<p>one <strong>bold</strong></p>", by="dino", parent=home)
    wiki.edit(plans, "<p>two words</p>", by="bruno", note="better")
    wiki.label(plans, "roadmap")
    talk = wiki.comment(plans, "<p>Nice</p>", by="bruno")
    wiki.comment(plans, "<p>Thanks</p>", by="dino", parent=talk)
    wiki.attach(plans, "notes.txt", b"some words", by="anna")
    wiki.attach(plans, "gone.txt", None)
    wiki.page(
        dev,
        "Macros",
        '<ac:structured-macro ac:name="info"><ac:rich-text-body><p>note</p>'
        '</ac:rich-text-body></ac:structured-macro><ac:structured-macro ac:name="zzz-app"/>',
        by="anna",
        parent=home,
    )
    closed = wiki.page(dev, SECRET, "<p>hush</p>", by="anna", parent=home)
    wiki.restrict(closed, "view", "group:board")
    alone = wiki.page(dev, "Only for who left", "<p>x</p>", by="dino")
    wiki.restrict(alone, "view", "user:dino")
    wiki.blog(dev, "We are open", "<p>news</p>", by="anna")
    wiki.template("Minutes", "<p>who was there</p>", space=dev)
    return wiki


def job(world, path: Path, **more) -> batch.Job:
    return batch.Job(uuid.UUID(world.acme), world.owner.id, path, **more)


async def happened(import_id: uuid.UUID) -> dict[tuple[str, str], tuple[str, str | None]]:
    async with SessionLocal() as session:
        rows = await session.scalars(
            select(AtlassianOutcome).where(AtlassianOutcome.import_id == import_id)
        )
        return {(one.kind, one.source_id): (str(one.state), one.code) for one in rows}


async def page_of(workspace_id: str, title: str) -> Page:
    async with SessionLocal() as session:
        found = await session.scalars(
            select(Page).where(Page.workspace_id == uuid.UUID(workspace_id), Page.title == title)
        )
        return found.one()


@pytest.fixture
async def brought(world, tmp_path):
    path = company().write(tmp_path / "wiki.zip")
    return path, await batch.bring_in(job(world, path))


# --- The analysis -----------------------------------------------------------


# Texts nobody writes but to have them take long to read: what opens and never ends, what could
# begin at each letter, what is nested as deep as it goes.
HOSTILE = [
    "<![CDATA[", "<!--", "<!", "<?", "<", "<a ", "<b", "<b>", "</i><b>", "<ac:link>", '<a href="',
    "<a href='", '<a b="', "<a b", "<a b=", "<b ", "{code:", "{code}", "{noformat}", "{", "{a:",
    "{color:", "[", "[a", "[[a]", "[a|", "!a", "^a ", "~a ", "^", "*", "#", "-", "\\", "|", " ",
    "\n", "a", "_", "ab\ue000", "\ue000", "&#9", "&amp;", "h1.", " \n", "title=", "(y", ":D",
]  # fmt: skip
# And what each time has another name, which is looked for in vain among all the others.
NAMED = [
    "<t{}>", "</t{}>", "<t{0}></u{0}>", "<a{0} b{0}='", "<!t{}", "{{t{}}}", "{{t{0}:a{0}",
    "[t{0}|u{0}", "&t{};", "^t{0}~", "!t{}",
]  # fmt: skip


@pytest.mark.parametrize("read", ["storage", "wiki", "html", "addresses"])
def test_a_hostile_text_takes_no_longer_than_its_size(read):
    """It would hold the worker, and all that runs in it."""

    def seconds(unit: str, size: int) -> float:
        if unit in NAMED:
            names = [unit.format(number) for number in range(size // len(unit.format(10_000)))]
            # Each once more: the last that was opened is the last that is looked for.
            text = "".join([*names, *names])[:size]
        else:
            text = unit * (size // len(unit))
        before = time.process_time()
        if read == "addresses":
            addresses_of(Text("html", text), None)
            shows_others(Text("html", text))
            shows_others(Text("wiki", text))
        else:
            words_of(Text(read, text))
        return time.process_time() - before

    for unit in [*HOSTILE, *NAMED]:
        # Four times the text, about four times the time: what is measured of little is noise.
        few, many = seconds(unit, 50_000), seconds(unit, 200_000)
        assert many < max(10 * few, 0.5), (unit, few, many)
        assert many < 3, (unit, many)


def test_nor_do_two_that_say_the_same_word_many_times():
    long = ["a"] * 100_000
    before = time.process_time()
    assert compare(["x", *long, "y"], ["z", *long]) == (2, 1, False)
    assert time.process_time() - before < 3


def test_what_is_left_out_is_said_before(tmp_path):
    """What does not come across is told to who decides, and not found out after."""
    there = site()
    path, files = there.jira.write(tmp_path)
    said = analysis.analyse(path, tmp_path / "a", files).found
    codes = {one["code"]: one["count"] for one in said["attention"]}
    assert codes.items() >= {"watchers": 1, "filters_private": 1, "files_absent": 1}.items()
    # Who had left is not among those who only have to be invited.
    assert (said["people"]["active"], said["people"]["inactive"]) == (4, 1)

    wiki = FakeConfluence()
    wiki.user("anna", email="owner@example.com")
    wiki.group("staff", "anna")
    body = '<p><ac:link><ri:page ri:content-title="Nowhere"/></ac:link></p>'
    page = wiki.page(
        wiki.space("DEV", view=["group:staff"]),
        "Links",
        body + '<ac:structured-macro ac:name="zzz-app"/>',
        by="anna",
    )
    wiki.attach(page, "gone.txt", None)
    path = wiki.write(tmp_path / "wiki.zip")
    said = analysis.analyse(path, tmp_path / "b").found
    codes = {one["code"]: one["count"] for one in said["attention"]}
    assert codes.items() >= {"macros_missing": 1, "links_missing": 1, "files_absent": 1}.items()
    for language in ("en", "it"):
        assert "{count}" not in report.analysis(said, language)


async def test_the_forecast_of_a_workspace_is_that_of_the_analysis(world, tmp_path):
    """The same figures for who is about to start an import, with the accounts there are."""
    path = company().write(tmp_path / "wiki.zip")
    place = service.Place(Product.CONFLUENCE, path, tmp_path / "x", service.limits(), None, {})
    backup = place.open()
    try:
        async with SessionLocal() as session:
            accounts = await accounts_by_address(session, uuid.UUID(world.acme))
        said = analysis.forecast(place, backup, accounts)
        everybody = analysis.analyse(path, tmp_path / "y").found
    finally:
        backup.close()
    assert said["texts"] == said["converted"] == 6
    codes = {one["code"] for one in said["attention"]}
    assert codes == {one["code"] for one in everybody["attention"]}
    assert {one["code"] for one in said["reasons"]} >= {"macro.missing"}


async def test_the_review_shows_what_the_analysis_says(world, tmp_path):
    """Who starts an import from the screen is told the same as who ran the analysis: what the
    backup does not carry, and what the import then loses."""
    path = company().write(tmp_path / "wiki.zip")
    ended = await batch.bring_in(job(world, path))
    said = analysis.analyse(path, tmp_path / "index").found
    async with SessionLocal() as session:
        row = await session.get_one(AtlassianImport, ended.import_id)
        shown = {one["code"]: (one["state"], one["count"]) for one in row.analysis["losses"]}
        assert len(shown) == len(row.analysis["losses"])
        outcomes = await session.execute(
            select(AtlassianOutcome.code, func.count())
            .where(
                AtlassianOutcome.import_id == ended.import_id,
                AtlassianOutcome.state != OutcomeState.SAME,
            )
            .group_by(AtlassianOutcome.code)
        )
        then = dict(outcomes.tuples().all())
    expected = {one["code"]: (one["state"], one["count"]) for one in said["left_out"]}
    for one in said["reasons"]:
        if one["code"] not in ("access.nobody", "access.untold"):
            state, count = expected.get(one["code"], (one["state"], 0))
            expected[one["code"]] = (state, count + one["count"])
    assert shown == expected
    assert shown["macro.missing"] == ("missing", then["macro.missing"])
    assert all(report_words.has_words(code) for code in shown)


async def test_a_page_with_no_plan_does_not_hide_the_review(world, tmp_path, monkeypatch, caplog):
    """The admin can leave its space out, which a failed analysis would not let them."""
    path = company().write(tmp_path / "wiki.zip")
    place = service.Place(Product.CONFLUENCE, path, tmp_path / "x", service.limits(), None, {})
    backup = place.open()
    real = confluence_plan.plan
    seen = []

    def once(wiki, id):
        seen.append(id)
        if len(seen) == 1:
            raise ValueError(wiki.backup.body(id).text)
        return real(wiki, id)

    try:
        monkeypatch.setattr(confluence_plan, "plan", once)
        said = {one["code"]: one["count"] for one in analysis.losses(place, backup, {})["losses"]}
        assert said["plan.failed"] == 1
        assert "macro.missing" in said or "page.text_changed" in said
        # Never what is in it: the log is for who runs the server.
        assert f"page {seen[0]} has no plan: ValueError" in caplog.text
        assert backup.body(seen[0]).text not in caplog.text
        monkeypatch.setattr(analysis, "forecast", lambda *_: 1 / 0)
        said = {one["code"]: one["count"] for one in analysis.losses(place, backup, {})["losses"]}
        assert said["forecast.failed"] == 1
        assert "settings" in said
    finally:
        backup.close()


def test_a_part_of_a_backup_is_from_everywhere():
    """When time runs out, what was converted is the same share of each space, and not the first
    ones alone; and in a large one it is not only what comes first."""
    sizes = {"small": 10, "large": 4000, "none": 0, "some": 990}
    order = list(
        analysis.spread(
            (size, lambda name=name, size=size: iter([(name, n) for n in range(size)]))
            for name, size in sizes.items()
        )
    )
    assert Counter(name for name, _ in order) == Counter({k: n for k, n in sizes.items() if n})
    assert len(set(order)) == 5000
    first = Counter(name for name, _ in order[:1000])
    assert {name: round(first[name] / sizes[name], 1) for name in first} == dict.fromkeys(
        ("small", "large", "some"), 0.2
    )
    assert max(n for name, n in order[:1000] if name == "large") > 3900


async def test_the_review_says_of_how_many_its_losses_are(world, tmp_path, monkeypatch):
    wiki = FakeConfluence()
    wiki.user("anna", email="owner@example.com")
    wiki.group("staff", "anna")
    for key in ("DEV", "OPS"):
        space = wiki.space(key, view=["group:staff"])
        for n in range(20):
            wiki.page(space, f"{key} {n}", '<ac:structured-macro ac:name="zzz-app"/>', by="anna")
    path = wiki.write(tmp_path / "wiki.zip")
    ended = await batch.bring_in(job(world, path))
    async with SessionLocal() as session:
        row = await session.get_one(AtlassianImport, ended.import_id)
        assert row.analysis["looked_at"] is None
    monkeypatch.setattr(analysis, "_TASK", 10)
    monkeypatch.setitem(analysis.forecast.__kwdefaults__, "minutes", 0)
    place = service.Place(Product.CONFLUENCE, path, tmp_path / "x", service.limits(), None, {})
    backup = place.open()
    try:
        said = analysis.losses(place, backup, {})
    finally:
        backup.close()
    assert said["looked_at"] == {"converted": 10, "texts": 40}


# --- After an update of Syna ------------------------------------------------


async def test_a_document_after_an_update_does_not_blame_anybody(
    world, tmp_path, brought, monkeypatch
):
    """The plan made again is then not the one the import followed: what it says is left out, and
    the document says so. What is compared with the source still tells."""
    path, ended = brought
    said, lines = await document(ended, path, tmp_path / "before")
    assert said["import"]["edition"] == edition.EDITION
    assert said["other_edition"] is None
    assert altered(lines) == []
    # As if the converter wrote every page in another way since.
    real = AsWritten.same
    monkeypatch.setattr(AsWritten, "same", lambda self, one, id, text: real(self, one, id, "?"))
    _, lines = await document(ended, path, tmp_path / "blamed")
    assert ("page", "now.text") in altered(lines)
    monkeypatch.setattr(parity, "EDITION", edition.EDITION + 1)
    said, lines = await document(ended, path, tmp_path / "after")
    assert altered(lines) == []
    assert said["other_edition"] == report_words.other_edition("en")
    assert said["other_edition"] in (tmp_path / "after" / parity.READABLE).read_text("utf-8")
    page = await page_of(world.acme, SECRET)
    async with SessionLocal() as session:
        row = await session.get_one(Page, page.id)
        row.created_at -= timedelta(days=1)
        await session.commit()
    _, lines = await document(ended, path, tmp_path / "changed")
    assert ("page", "now.at") in altered(lines)


# --- The lists of pages -----------------------------------------------------


async def listed(world, tmp_path) -> tuple[Path, batch.Ended, uuid.UUID]:
    """An import with a page that lists others, and the id of the list."""
    wiki, _ = decisions()
    path = wiki.write(tmp_path / "wiki.zip")
    ended = await batch.bring_in(job(world, path))
    async with SessionLocal() as session:
        holder = await session.scalar(
            select(AtlassianObject.target_id).where(AtlassianObject.kind == "report")
        )
    assert holder is not None
    return path, ended, holder


async def test_the_document_reads_the_lists_of_pages(world, tmp_path):
    """They came in with their page: nobody wrote them here, and who changed one is told on."""
    path, ended, holder = await listed(world, tmp_path)
    said, lines = await document(ended, path, tmp_path / "before")
    assert altered(lines) == []
    assert "page" not in said["only_here"]
    async with SessionLocal() as session:
        row = (await session.scalars(select(Page).where(Page.parent_id == holder).limit(1))).one()
        row.title = "Another"
        await session.commit()
    _, lines = await document(ended, path, tmp_path / "after")
    assert altered(lines) == [("page", "now.lists")]
    async with SessionLocal() as session:
        row = await session.get_one(Page, holder)
        row.trashed_at = func.now()
        await session.commit()
    _, lines = await document(ended, path, tmp_path / "gone")
    assert altered(lines) == [("page", "now.lists")]


async def test_a_list_that_names_what_its_readers_could_not_read_is_told_on(
    world, tmp_path, monkeypatch
):
    """The plan itself is wrong here: what tells is who could read each page in the source."""
    monkeypatch.setattr(confluence_plan.Links, "_read_by_all", lambda self, other: True)
    path, ended, _ = await listed(world, tmp_path)
    said, lines = await document(ended, path, tmp_path / "doc")
    assert ("page", "now.listed") in altered(lines)
    row = next(row for row in said["exceptions"] if row["code"] == "now.listed")
    # The page for one of them, and the one in a space that is closed to the others.
    assert row["detail"]["listed"] == 2
    assert "Pay rises" not in json.dumps(said)


@pytest.mark.parametrize("wrong", [False, True])
async def test_a_list_in_an_opened_space_is_told_on_for_who_is_still_to_come(
    world, tmp_path, monkeypatch, wrong
):
    """Everybody there read both spaces and the admin opened one: who joins later reads its list,
    and in it the name of a page of the other. Nobody of that kind is here yet."""
    wiki = FakeConfluence()
    wiki.user("anna", email="owner@example.com")
    hall, house = wiki.space("HALL", view=["logged_in"]), wiki.space("HOUSE", view=["logged_in"])
    for space in (hall, house):
        wiki.label(wiki.page(space, f"Kept {space}", "<p>In it</p>", by="anna"), "decision")
    wiki.page(
        hall,
        "The list",
        '<ac:structured-macro ac:name="contentbylabel"><ac:parameter ac:name="cql">'
        "label = &quot;decision&quot;</ac:parameter></ac:structured-macro>",
        by="anna",
    )
    path = wiki.write(tmp_path / "wiki.zip")
    if wrong:
        monkeypatch.setattr(confluence_plan.Links, "_read_by_all", lambda self, other: True)
    async with SessionLocal() as session:
        await session.execute(
            delete(WorkspaceMember).where(
                WorkspaceMember.workspace_id == uuid.UUID(world.acme),
                WorkspaceMember.user_id != world.owner.id,
            )
        )
        await session.commit()
    more = {"open_places": ("HALL",), "people_active": True}
    ended = await batch.bring_in(job(world, path, **more))
    _, lines = await document(ended, path, tmp_path / "doc")
    assert altered(lines) == ([("page", "now.listed")] if wrong else [])


# What the texts below become, in each product. When this is not so any more, a backup is carried
# in another way: once a version of Syna is out with an edition, raise ``edition.EDITION`` and
# write here what they become now.
BECOMES = {"confluence": "3980220e76111591", "jira": "ce1ba12a9f648b00"}


def test_what_a_backup_becomes_has_a_number(tmp_path):
    """Without a new edition, the documents of the imports made before would say that somebody
    changed every page."""
    wiki = FakeConfluence()
    wiki.user("anna", email="owner@example.com")
    wiki.group("staff", "anna")
    space = wiki.space("DEV", view=["group:staff"])
    note = (
        '<ac:structured-macro ac:name="{}"><ac:rich-text-body><p>In it</p></ac:rich-text-body>'
        "</ac:structured-macro>"
    )
    body = "".join(
        (
            "<h1>Title</h1><p>H<sub>2</sub>O, <strong>bo</strong>ld <em>and <u>more</u></em></p>",
            "<ul><li><p>One</p><ol><li>Two</li></ol></li></ul><hr/><blockquote>Said</blockquote>",
            '<table><tbody><tr><th>A</th><td colspan="2">B</td></tr></tbody></table>',
            '<p><a href="https://example.com/x?y=1">there</a><br/><code>c()</code></p><pre>pre</pre>',
            "<ac:task-list><ac:task><ac:task-id>1</ac:task-id><ac:task-status>complete"
            "</ac:task-status><ac:task-body>Do</ac:task-body></ac:task></ac:task-list>",
            *(note.format(name) for name in ("info", "warning", "expand", "panel", "zzz-app")),
        )
    )
    page = wiki.page(space, "All of it", body, by="anna")
    wiki.comment(page, "<p>A <em>word</em></p>", by="anna")
    tracker = Jira()
    anna = tracker.user("anna", "Anna Rossi", "owner@example.com")
    tracker.group("staff", [anna])
    tracker.application("jira-software", "staff")
    project = tracker.project("APP", "App", lead=anna)
    tracker.permit(project, "BROWSE_PROJECTS", "group", "staff")
    text = (
        "h1. Title\n*bold* _it_ H~2~O {{c()}}\n* one\n** two\n||A||B||\n|1|2|\n"
        "{quote}Said{quote}\n{code:java}x{code}"
    )
    issue = tracker.issue(project, "It does not start", by=anna, description=text)
    tracker.comment(issue, "A _word_ [there|https://example.com]", by=anna)
    now = {}
    for path, files in ((wiki.write(tmp_path / "w.zip"), None), tracker.write(tmp_path)):
        product = service.product_of(path, tmp_path / "of")
        place = service.Place(product, path, tmp_path / product, service.limits(), files, {})
        backup = place.open()
        try:
            now[product.value] = hashlib.sha256(
                json.dumps(list(made_of(backup)), sort_keys=True, default=str).encode()
            ).hexdigest()[:16]
        finally:
            backup.close()
    assert now == BECOMES, "Read what is said above BECOMES"


def made_of(backup) -> Iterator[Any]:
    if backup.product == "confluence":
        spaces = [one.id for one in backup.spaces()]
        site_ = analysis._wiki(backup, tuple(spaces), analysis.imagined(backup))
        plans = [
            confluence_plan.plan(site_, one.id) for id in spaces for one in backup.contents(id)
        ]
    else:
        places = [one.id for one in backup.projects()]
        context = analysis_jira._context(backup, places, analysis.Options())
        site_ = jira_plan.Jira(backup, context, jira_plan.plan_projects(backup, context))
        plans = [jira_plan.plan(site_, one) for id in places for one in backup.issues(id)]
    for one in plans:
        yield one.page["content_text"], one.page["content_json"]
        yield [comment["body"] for comment in one.comments]


async def test_a_file_somebody_had_kept_is_not_said_to_have_moved(world, tmp_path, brought):
    """An earlier import brought it in, and it stayed where they wanted it when that was undone:
    this one says so. Its bytes are looked at all the same, and who reads it."""
    path, ended = brought
    _, lines = await document(ended, path, tmp_path / "before")
    files = [id for (kind, id), row in lines.items() if kind == "attachment" and row["now"]]
    async with SessionLocal() as session:
        said = (
            await session.scalars(
                select(AtlassianOutcome).where(
                    AtlassianOutcome.import_id == ended.import_id,
                    AtlassianOutcome.kind == "attachment",
                    AtlassianOutcome.source_id == files[0],
                )
            )
        ).one()
        said.state, said.code = OutcomeState.CHANGED, "attachment.already_here"
        assets = select(ImportAsset).where(ImportAsset.attachment_id == said.target_id)
        (await session.scalars(assets)).one().page_id = None
        file = await session.get_one(Attachment, said.target_id)
        file.created_at -= timedelta(days=1)
        await session.commit()
    _, lines = await document(ended, path, tmp_path / "kept")
    assert altered(lines) == []
    assert lines["attachment", files[0]]["code"] == "attachment.already_here"


def test_an_import_that_goes_on_after_an_update_is_of_neither():
    assert edition.going_on(None) == edition.EDITION == edition.going_on(edition.EDITION)
    assert edition.going_on(edition.EDITION + 1) == edition.MIXED != edition.EDITION
    assert edition.going_on(edition.MIXED) == edition.MIXED


async def test_the_prediction_is_what_then_happens(world, tmp_path, brought):
    path, ended = brought
    found = await asyncio.to_thread(
        analysis.analyse, path, tmp_path / "index", None, analysis.Options(each=True, processes=1)
    )
    real = {
        key: value
        for key, value in (await happened(ended.import_id)).items()
        if key[0] not in ("person", "group")
    }
    compared = analysis.against(found.each, real)
    # The clearance of the people here is the one thing a backup does not know.
    assert compared["differences"] == [
        {
            "kind": "space",
            "announced": "same None",
            "happened": "changed space.level_hides_it",
            "count": 1,
        }
    ]
    assert sum(one.get("right", 0) for one in compared["kinds"].values()) == len(real) - 1 > 15


def test_the_analysis_needs_no_database_and_no_network(tmp_path, monkeypatch, capsys):
    path = company().write(tmp_path / "wiki.zip")

    def refused(*_, **__):
        raise AssertionError("it reached for the network")

    monkeypatch.setattr(socket.socket, "connect", refused)
    monkeypatch.setattr(socket, "getaddrinfo", refused)
    monkeypatch.setattr(socket.socket, "sendto", refused)
    out = tmp_path / "out"
    out.mkdir()
    asked = ["atlassian", "analyse", str(path), "--processes", "1", "--users", "500"]
    asked += ["--json", str(out / "a.json"), "--html", str(out / "a.html"), "--language", "it"]
    assert cli.main(asked) == 0
    found = json.loads((out / "a.json").read_text("utf-8"))
    assert found["cost"]["today"]["yearly"] == 37_000
    kinds = {one["kind"]: one for one in found["elements"]}
    assert kinds["attachment"]["missing"] == 1
    assert found["nobody"]["count"] == 0
    page = (out / "a.html").read_text("utf-8")
    # Nothing is loaded from elsewhere, and nothing runs.
    assert not re.search(r"<(script|link|iframe|img)\b|url\(|@import", page)
    said = page + (out / "a.json").read_text("utf-8") + capsys.readouterr().out
    # Neither what a page is called nor who the people are.
    for private in (SECRET, "Only for who left", "Anna Rossi", "editor@example.com", "hush"):
        assert private not in said


def test_what_nobody_could_read_is_counted_apart(tmp_path):
    wiki = company()
    wiki.user("gone", email="gone@example.com", active=False)
    space = wiki.space("OPS", "Operations", view=["group:staff"])
    lost = wiki.page(space, "Kept by who left", "<p>x</p>", by="anna")
    wiki.restrict(lost, "view", "user:gone")
    path = wiki.write(tmp_path / "wiki.zip")
    found = analysis.analyse(path, tmp_path / "index", None, analysis.Options(processes=1)).found
    assert found["nobody"] == {"count": 1, "ids": [lost]}
    assert "nobody" in [one["code"] for one in found["attention"]]
    assert "Kept by who left" not in report.analysis(found, "en")


def test_what_a_product_keeps_for_itself_is_one_line():
    lost = [
        {"code": code, "state": "missing", "count": count}
        for code, count in (("settings", 40), ("object.unreadable", 3), ("table.internal", 2))
    ]
    said = report._left_out(lost, "en")
    # What somebody wrote and is not here has a line of its own.
    assert "Data the backup describes only in part" in said
    assert "of 2 kinds" in said and ">42<" in said  # noqa: PT018
    assert said.count("<tr>") == 3


def test_a_file_that_is_no_backup_is_refused(tmp_path, capsys):
    path = tmp_path / "wiki.zip"
    path.write_bytes(b"not a zip")
    assert cli.main(["atlassian", "analyse", str(path)]) == 1
    assert cli.main(["atlassian", "analyse", str(tmp_path / "none.zip")]) == 1
    assert capsys.readouterr().err.count("error:") == 2


# --- The parity document ----------------------------------------------------


async def document(ended: batch.Ended, path: Path, folder: Path, **more) -> tuple[dict, dict]:
    """The document made now, and its lines by kind and id."""
    made = await parity.make(ended.import_id, path, folder, ABOUT, **more)
    lines = {}
    with gzip.open(folder / "parity.ledger.jsonl.gz", "rt", encoding="utf-8") as handle:
        for line in handle:
            row = dict(zip(parity.COLUMNS, json.loads(line), strict=True))
            lines[row["kind"], row["id"]] = row
    return json.loads(made.read_text("utf-8"))["document"], lines


def altered(lines: dict) -> list[tuple[str, str]]:
    """What is not as the import left it: the kinds and the reasons."""
    return [(row["kind"], row["code"]) for row in lines.values() if row["state"] == "altered"]


async def verified(folder: Path, *more: str) -> subprocess.CompletedProcess:
    """The checker as a stranger runs it: the file beside the document, with nothing of Syna."""
    command = [sys.executable, "-I", str(folder / "check_parity.py"), str(folder / "parity.json")]
    return await asyncio.to_thread(
        subprocess.run, [*command, *more], capture_output=True, text=True, cwd="/", check=False
    )


async def test_the_document_of_an_untouched_import(world, tmp_path, brought):
    path, ended = brought
    said, lines = await document(ended, path, tmp_path / "doc")
    assert altered(lines) == []
    assert said["readers"]["wider"] == 0
    assert said["readers"]["items"] == said["readers"]["same"] + said["readers"]["fewer"] > 10
    assert (said["integrator"], said["customer"]) == ("Studio Uno", "Alfa")
    # The other admin of the workspace sees that the space exists, and the document says it.
    assert [place["admins_see_name"] for place in said["source"]["places"]] == [1]
    listed = {(one["kind"], one["code"]) for one in said["exceptions"]}
    assert ("attachment", "attachment.not_in_backup") in listed
    assert ("label", "label.as_text") in listed
    assert ("macro", "macro.missing") in listed
    for file in ("parity.html", "parity.json"):
        text = (tmp_path / "doc" / file).read_text("utf-8")
        assert "Studio Uno" in text
        for private in (SECRET, "Only for who left", "Anna Rossi", "editor@example.com"):
            assert private not in text
    # Not even in the ids: a label is a word of its page, a key or a group may be a name.
    every = json.dumps([list(row.values()) for row in lines.values()])
    for private in ("roadmap", "dino", "board"):
        assert private not in every
    result = await verified(tmp_path / "doc", "--backup", str(path))
    assert result.returncode == 0, result.stdout
    assert "WRONG" not in result.stdout


async def set_text(page_id: uuid.UUID, text: str) -> None:
    """What somebody would do with a hand on the database."""
    async with SessionLocal() as session:
        page = await session.get_one(Page, page_id, options=[undefer(Page.state)])
        doc = load(page.state)
        assert change_first(doc.get(FRAGMENT, type=XmlFragment), text)
        page.content_text, _ = derive(doc)
        page.state = doc.get_update()
        await session.commit()


def change_first(node, text: str) -> bool:
    for child in node.children:
        if isinstance(child, XmlText):
            if str(child):
                child.clear()
                child.insert(0, text)
                return True
        elif change_first(child, text):
            return True
    return False


async def test_a_changed_word_is_told(world, tmp_path, brought):
    path, ended = brought
    page = await page_of(world.acme, "Plans")
    await set_text(page.id, "two swords")
    said, lines = await document(ended, path, tmp_path / "doc")
    assert altered(lines) == [("page", "now.text")]
    assert said["totals"]["page"]["altered"] == 1
    assert said["words"]["lost"] == 1
    assert "altered" in (await verified(tmp_path / "doc")).stdout


async def test_a_deleted_comment_is_told(world, tmp_path, brought):
    path, ended = brought
    async with SessionLocal() as session:
        gone = (await session.scalars(select(Comment).order_by(Comment.created_at.desc()))).first()
        await session.delete(gone)
        await session.commit()
    said, lines = await document(ended, path, tmp_path / "doc")
    assert altered(lines) == [("comment", "now.gone")]
    assert said["totals"]["comment"] == {"source": 2, "same": 1, "altered": 1}


async def test_a_reader_added_is_told(world, tmp_path, brought):
    path, ended = brought
    page = await page_of(world.acme, SECRET)
    async with SessionLocal() as session:
        added = AudienceMember(
            workspace_id=page.workspace_id, audience_id=page.audience_id, user_id=world.admin.id
        )
        session.add(added)
        await session.commit()
    said, lines = await document(ended, path, tmp_path / "doc")
    # The page and all that is read with it.
    assert altered(lines) == [("page", "now.readers"), ("version", "now.readers")]
    assert said["readers"]["wider"] == 2


# --- As a forger ------------------------------------------------------------
#
# Each change is made by hand in the database, with everything else left as it was, the dates
# too; then the document is made, and the change is taken back.

type Forged = tuple[Any, Any, dict[str, Any]]


async def one_of(model: Any, *where: Any) -> dict[str, Any]:
    """A row by its columns."""
    async with SessionLocal() as session:
        rows = (await session.execute(select(model.__table__).where(*where))).mappings().all()
        assert len(rows) == 1
        return dict(rows[0])


async def put(changes: list[Forged]) -> list[Forged]:
    """Write these columns, and give back what undoes it."""
    before: list[Forged] = []
    async with SessionLocal() as session:
        for model, id, values in changes:
            table = model.__table__
            row = (await session.execute(select(table).where(table.c.id == id))).mappings().one()
            before.insert(0, (model, id, {name: row[name] for name in values}))
            if "updated_at" in table.c:
                values = {"updated_at": row["updated_at"], **values}
            values = {
                name: null() if value is None and isinstance(table.c[name].type, JSONB) else value
                for name, value in values.items()
            }
            await session.execute(update(table).where(table.c.id == id).values(values))
        await session.commit()
    return before


async def forged(
    make: Callable[[Path], Awaitable[tuple[dict, dict]]],
    folder: Path,
    cases: dict[str, tuple[list[Forged], set[tuple[str, str, str]]]],
) -> None:
    """``cases``: what is changed, and what the document has to say: kind, id and reason."""
    wrong = {}
    for number, (name, (changes, expected)) in enumerate(cases.items()):
        before = await put(changes)
        try:
            _, lines = await make(folder / str(number))
        finally:
            await put(before)
        told = {
            (kind, id, line["code"])
            for (kind, id), line in lines.items()
            if line["state"] == "altered"
        }
        if told != expected:
            wrong[name] = {"told": told - expected, "not told": expected - told}
    assert wrong == {}


def rewritten(state: bytes, change: Callable[[Any], Any]) -> dict[str, Any]:
    """The columns of a page whose content somebody changed, all in step with each other."""
    _, content = derive(load(state))
    doc = load(None)
    replace_content(doc, change(content))
    text, content = derive(doc)
    return {"state": doc.get_update(), "content_text": text, "content_json": content}


def swapped(content: Any, old: str, new: str) -> Any:
    assert old in json.dumps(content)
    return json.loads(json.dumps(content).replace(old, new))


async def test_a_forger_is_told_on(world, tmp_path, brought):
    path, ended = brought
    acme = uuid.UUID(world.acme)
    admin = world.admin.id

    async def of(kind: str, model: Any, id: uuid.UUID) -> str:
        """The id in the source of something here."""
        row = await one_of(
            AtlassianObject, AtlassianObject.target_id == id, AtlassianObject.kind == kind
        )
        return row["source_id"]

    async def page(title: str) -> tuple[dict[str, Any], str]:
        row = await one_of(Page, Page.workspace_id == acme, Page.title == title)
        return row, await of("page", Page, row["id"])

    (plans, plans_), (home, home_) = await page("Plans"), await page("Home")
    macros, macros_ = await page("Macros")
    blog, blog_ = await page("We are open")
    alone, alone_ = await page("Only for who left")
    by_name = Comment.origin["author"].astext == "Dino Away"
    nice = await one_of(Comment, Comment.author_id == world.editor.id)
    thanks = await one_of(Comment, by_name)
    nice_, thanks_ = [await of("comment", Comment, one["id"]) for one in (nice, thanks)]
    thread = nice["thread_id"]
    first = await one_of(
        PageRevision, PageRevision.page_id == plans["id"], PageRevision.page_version == 1
    )
    first_ = await of("version", PageRevision, first["id"])
    notes = await one_of(Attachment, Attachment.file_name == "notes.txt")
    notes_ = await of("attachment", Attachment, notes["id"])
    asset = await one_of(ImportAsset, ImportAsset.attachment_id == notes["id"])
    project = await one_of(Project, Project.id == plans["project_id"])
    minutes = await one_of(Page, Page.workspace_id == acme, Page.title == "Minutes")
    saved = await one_of(PageTemplate, PageTemplate.source_id == minutes["id"])
    space_ = (await one_of(AtlassianObject, AtlassianObject.kind == "project"))["source_id"]
    second, hour = timedelta(seconds=1), timedelta(hours=1)
    somebody = {"author": "Somebody Else"}

    def told(*said: tuple[str, str, str]) -> set[tuple[str, str, str]]:
        return set(said)

    cases = {
        "nothing": ([], set()),
        # Who signs.
        "the last author of a page": (
            [(Page, plans["id"], {"content_author_id": admin})],
            told(("page", plans_, "now.author")),
        ),
        "who made a page, without an account": (
            [(Page, plans["id"], {"origin": {**plans["origin"], **somebody}})],
            told(("page", plans_, "now.author")),
        ),
        "who changed a page": (
            [(Page, plans["id"], {"updated_by_id": admin})],
            told(("page", plans_, "now.author")),
        ),
        "the author of a comment": (
            [(Comment, nice["id"], {"author_id": admin})],
            told(("comment", nice_, "now.author")),
        ),
        "nobody signs a comment": (
            [(Comment, nice["id"], {"author_id": None})],
            told(("comment", nice_, "now.author")),
        ),
        "the name on a comment": (
            [(Comment, thanks["id"], {"origin": somebody})],
            told(("comment", thanks_, "now.author")),
        ),
        "the author of a version": (
            [(PageRevision, first["id"], {"origin": None, "content_author_id": admin})],
            told(("version", first_, "now.author")),
        ),
        "who added a file": (
            [(Attachment, notes["id"], {"created_by_id": admin})],
            told(("attachment", notes_, "now.author")),
        ),
        # What it says.
        "the address of a link": (
            [
                (
                    Page,
                    home["id"],
                    rewritten(home["state"], lambda one: swapped(one, "org/first", "org/other")),
                )
            ],
            told(("page", home_, "now.content")),
        ),
        "the address of a link, only where it is exported from": (
            [
                (
                    Page,
                    home["id"],
                    {"content_json": swapped(home["content_json"], "org/first", "org/other")},
                )
            ],
            told(("page", home_, "now.text")),
        ),
        "two words exchanged": (
            [
                (
                    Page,
                    plans["id"],
                    rewritten(plans["state"], lambda one: swapped(one, "two words", "words two")),
                )
            ],
            told(("page", plans_, "now.text")),
        ),
        "two words exchanged where something was lost": (
            [
                (
                    Page,
                    macros["id"],
                    rewritten(macros["state"], lambda one: swapped(one, "note", "eton")),
                )
            ],
            told(("page", macros_, "now.text")),
        ),
        "two words exchanged in an old version": (
            [
                (
                    PageRevision,
                    first["id"],
                    {
                        "state": rewritten(
                            first["state"],
                            lambda one: swapped(
                                swapped(one, "one ", "bold "), '"bold", "m', '"one", "m'
                            ),
                        )["state"]
                    },
                )
            ],
            told(("version", first_, "now.text")),
        ),
        "a passage of a comment in bold": (
            [(Comment, nice["id"], {"body": [{**nice["body"][0], "marks": [{"type": "bold"}]}]})],
            told(("comment", nice_, "now.content")),
        ),
        "the note of a version": (
            [(PageRevision, first["id"], {"label": "approved by all"})],
            told(("version", first_, "now.note")),
        ),
        "the number of a version": (
            [(PageRevision, first["id"], {"page_version": 7})],
            told(("version", first_, "now.number")),
        ),
        "the name of a file": (
            [(Attachment, notes["id"], {"file_name": "notes-signed.txt"})],
            told(("attachment", notes_, "now.name")),
        ),
        "only the ending of a file": (
            [(Attachment, notes["id"], {"file_name": "notes_txt"})],
            told(("attachment", notes_, "now.name")),
        ),
        "the type of a file": (
            [(Attachment, notes["id"], {"content_type": "text/html"})],
            told(("attachment", notes_, "now.type")),
        ),
        # When.
        "when a page was made": (
            [(Page, plans["id"], {"created_at": plans["created_at"] - hour})],
            told(("page", plans_, "now.at")),
        ),
        "when a page was changed": (
            [(Page, plans["id"], {"updated_at": plans["updated_at"] - second})],
            told(("page", plans_, "now.changed")),
        ),
        "when a comment was written": (
            [(Comment, nice["id"], {"created_at": nice["created_at"] - second})],
            told(("comment", nice_, "now.at")),
        ),
        "a comment said to be edited": (
            [(Comment, nice["id"], {"edited_at": nice["created_at"] + hour})],
            told(("comment", nice_, "now.changed")),
        ),
        "when a file was added": (
            [(Attachment, notes["id"], {"created_at": notes["created_at"] - hour})],
            told(("attachment", notes_, "now.at")),
        ),
        # Where.
        "two pages in each other's place": (
            [
                (Page, plans["id"], {"position": macros["position"]}),
                (Page, macros["id"], {"position": plans["position"]}),
            ],
            told(("page", plans_, "now.position"), ("page", macros_, "now.position")),
        ),
        "a page of the top inside another": (
            [(Page, alone["id"], {"parent_id": home["id"]})],
            told(("page", alone_, "now.parent")),
        ),
        "a post out of the posts": (
            [(Page, blog["id"], {"parent_id": home["id"]})],
            told(("page", blog_, "now.parent")),
        ),
        "a discussion on another page": (
            [(CommentThread, thread, {"target_id": home["id"]})],
            told(("comment", nice_, "now.of"), ("comment", thanks_, "now.of")),
        ),
        "a version of another page": (
            [(PageRevision, first["id"], {"page_id": home["id"]})],
            told(("version", first_, "now.of")),
        ),
        "a file of another page": (
            [(ImportAsset, asset["id"], {"page_id": home["id"]})],
            told(("attachment", notes_, "now.of")),
        ),
        # How it is kept.
        "a discussion that is over": (
            [(CommentThread, thread, {"resolved_at": nice["created_at"]})],
            told(("comment", nice_, "now.over"), ("comment", thanks_, "now.resolved")),
        ),
        "a page that is locked": (
            [(Page, plans["id"], {"locked_at": plans["updated_at"]})],
            told(("page", plans_, "now.locked")),
        ),
        "a page of another level": (
            [(Page, macros["id"], {"level_rank": macros["level_rank"] + 10})],
            told(
                ("page", macros_, "now.level"),
                ("version", f"{macros_}@current", "now.level"),
            ),
        ),
        # Around.
        "the name of the project": (
            [(Project, project["id"], {"name": "Something else"})],
            told(("space", space_, "now.title")),
        ),
        "the first page of the project": (
            [(Project, project["id"], {"home_page_id": macros["id"]})],
            told(("space", space_, "now.home")),
        ),
        "a project put away": (
            [(Project, project["id"], {"archived_at": home["created_at"]})],
            told(("space", space_, "now.archived")),
        ),
        "the words of a template": (
            [
                (
                    PageTemplate,
                    saved["id"],
                    {"content": swapped(saved["content"], "who was there", "who was not")},
                )
            ],
            told(("space", space_, "now.templates")),
        ),
    }
    await forged(lambda folder: document(ended, path, folder, files=False), tmp_path, cases)


# --- Marks ------------------------------------------------------------------


class Nowhere:
    """The links of a text that lead to nothing."""

    base_url = "https://jira.example.com"

    def files(self, **_: Any) -> list[Any]:
        return []

    def __getattr__(self, name: str) -> Callable[..., None]:
        return lambda *_, **__: None


MARKS = [(sign, sign) for sign in ("*", "_", "??", "-", "+", "^", "~", "{*}", "{_}")]
MARKS += [("{{", "}}"), ("_*", "*_"), ("*_", "_*"), ("{color:red}", "{color}")]
IN_WIKI = [
    "{}", "say {} end", "({})", "{}.", "{}, and", "\"{}\"", "a\n{}\nb", "* {}", "|{}|b|", "h2. {}",
    "{} {}", "{}{}", "a{}b", "a {}b", "{}^2^", "[{}|http://example.com]", "[x {}|[http://e.org/y]]",
    "{{quote}}{}{{quote}}", "bq. {}", "{} :D", "_a {} b_", "*{}*", "{{panel:title=T}}{}{{panel}}",
    "[~anna] {}", "!p.png! {}", "[of map[] {}|http://example.com]", "\\{}",
]  # fmt: skip
TAGS = ["b", "em", "u", "del", "sub", "sup", "code", "span", 'a href="http://e.org/x"']
IN_STORAGE = [
    "<p>{}</p>", "<p>a{}b</p>", "<p>a {} b</p>", "<p>({}).</p>", "<p>{}{}</p>", "<p>{} {}</p>",
    "<ul><li>{}</li><li>x{}</li></ul>", "<h2>{}</h2>", "<p>a<br/>{}<br/>b</p>", "{} loose",
    "<table><tbody><tr><th>{}</th><td>{}</td></tr></tbody></table>",
]  # fmt: skip
# What the source draws or reads from the address: no word of it is between the marks.
ALONE = list(_FACES) + [
    f"[{before}{target}{after}]"
    for before in ("", "|", " |")
    for target in (
        "https://example.com/a-b", "mailto:anna@example.com", "anna@example.com", "~anna",
        "^plan.pdf", "#there", "Another page",
    )
    for after in ("", "|a tip")
    if before or not after
]  # fmt: skip
NEXT_TO = ["{}", "say {} end", "a {}", "{}, and", "{}end", "a{}", "* {}", "|{}|b|", "{} {}"]
SAID = ["one", "two words", "a b c d", "2", "x_y z", "perché no", "1.5 and 2"]


def test_no_mark_makes_the_recount_see_a_word_that_is_not_lost():
    """An import nobody touched has nothing to be told on, whatever marks its texts have."""
    texts = [
        ("wiki", around.format(*[start + words + end] * 2))
        for start, end in MARKS
        for around in IN_WIKI
        for words in SAID
    ]
    texts += [("wiki", around.format(*[sign] * 2)) for sign in ALONE for around in NEXT_TO]
    texts += [
        ("storage", around.format(*[f"<{tag}>{words}</{tag.split()[0]}>"] * 2))
        for tag in TAGS
        for around in IN_STORAGE
        for words in SAID
    ]
    wrong = []
    for format, source in texts:
        text = Text(format, source)
        doc = load(None)
        replace_content(doc, to_page(text, Nowhere(), seed="x").content)
        comment = comment_text(to_comment(text, Nowhere()).content)
        for now in (derive(doc)[0], comment):
            lost, _, reordered = compare(words_of(text), split(now))
            if lost or reordered:
                wrong.append((source, now))
    assert wrong == []
    # And a word that is lost still is.
    for source, now in (("*one* two", "one"), ("x^2^ of it", "x3 of it"), ("a b", "b a")):
        lost, _, reordered = compare(words_of(Text("wiki", source)), split(now))
        assert lost or reordered


async def test_the_words_an_import_adds_are_in_the_language_asked_for(world, tmp_path):
    """The admin here has no language of their own: without this they would be in English."""
    wiki = FakeConfluence()
    wiki.user("anna", email="owner@example.com")
    wiki.group("staff", "anna")
    for key in ("ONE", "TWO"):
        page = wiki.page(wiki.space(key, view=["group:staff"]), f"Files {key}", by="anna")
        wiki.attach(page, "a.txt", b"words")
    path = wiki.write(tmp_path / "wiki.zip")
    for key, language, word in (("ONE", None, "Attachments"), ("TWO", "it", "Allegati")):
        ended = await batch.bring_in(job(world, path, places=(key,), language=language))
        async with SessionLocal() as session:
            text = await session.scalar(
                select(Page.content_text).where(Page.title == f"Files {key}")
            )
        assert word in text
        _, lines = await document(ended, path, tmp_path / key)
        # Of the second: that the space of the first is here is no surprise.
        assert altered(lines) == []


# --- A wrong plan -----------------------------------------------------------
# The plan of the import is made again for the document, so nothing it says would show a mistake
# of its own. Each of these lets in somebody it should not, then and when the document is made.


def everybody_enters(self, active, *_):
    return active.union(self._added)


def closed_wiki(folder: Path) -> tuple[Path, None]:
    """Vera reads all but what is for Anna; Bruno has an account and may not use Confluence."""
    wiki = FakeConfluence()
    wiki.user("anna", name="Anna Rossi", email="owner@example.com")
    wiki.user("bruno", name="Bruno Blu", email="editor@example.com")
    wiki.user("vera", name="Vera Verdi", email="admin@example.com")
    wiki.group("staff", "anna", "vera")
    wiki.permit(None, "USECONFLUENCE", "group:staff")
    dev = wiki.space("DEV", "Development", view=["group:staff", "user:bruno"])
    wiki.page(dev, "Home", "<p>welcome</p>", by="anna")
    closed = wiki.page(dev, "Closed", "<p>hush</p>", by="anna")
    wiki.restrict(closed, "view", "user:anna")
    below = wiki.page(dev, "Below", "<p>hush too</p>", by="anna", parent=closed)
    wiki.comment(below, "<p>not here</p>", by="anna")
    return wiki.write(folder / "wiki.zip"), None


def closed_tracker(folder: Path) -> tuple[Path, Path | None]:
    """Carla browses the project and not the secret issue; Bruno is in its team, and in no group
    with access to Jira."""
    jira = Jira()
    anna = jira.user("anna", "Anna Rossi", "owner@example.com")
    bruno = jira.user("bruno", "Bruno Blu", "editor@example.com")
    carla = jira.user("carla", "Carla Neri", "admin@example.com")
    jira.group("team", [anna, bruno, carla])
    jira.group("everyone", [anna, carla])
    jira.application("jira-software", "everyone")
    app = jira.project("APP", lead=anna)
    jira.permit(app, "BROWSE_PROJECTS", "group", "team")
    secret = jira.level(app, "Only the lead", ("lead", None))
    jira.comment(jira.issue(app, "Open", by=anna), "Seen", by=anna)
    jira.comment(jira.issue(app, "Closed", by=anna, level=secret), "Hush", by=anna)
    jira.issue(app, "Of Bruno", by=bruno, assignee=bruno)
    return jira.write(folder)


WRONG_PLANS: dict[str, tuple[Callable[[Path], Any], dict[str, Any], int]] = {
    # How many elements somebody reads who should not.
    "right, confluence": (closed_wiki, {}, 0),
    "who may use confluence": (
        closed_wiki,
        {
            "confluence.backup._Settler._shut_out": lambda self, not_said: None,
            "people.People._entering": everybody_enters,
        },
        3,
    ),
    "restrictions": (
        closed_wiki,
        {
            "confluence.plan.Wiki.readers": lambda self, page: self.access(page.space_id).viewers,
        },
        5,
    ),
    "right, jira": (closed_tracker, {}, 0),
    "who may log in to jira": (closed_tracker, {"people.People._entering": everybody_enters}, 4),
    "levels": (
        closed_tracker,
        {"jira.access.Access.readers": lambda self, issue: self.browse.of(issue, self)},
        2,
    ),
}


@pytest.mark.parametrize("name", WRONG_PLANS)
async def test_a_plan_that_lets_in_somebody_is_told_on(world, tmp_path, monkeypatch, name):
    make, wrong, count = WRONG_PLANS[name]
    for where, instead in wrong.items():
        monkeypatch.setattr(f"syna.atlassian_import.{where}", instead)
    path, files = make(tmp_path)
    ended = await batch.bring_in(job(world, path, attachments=files))
    said, lines = await document(ended, path, tmp_path / "doc", apart=files)
    told = [key for key, row in lines.items() if row["code"] == "now.readers"]
    assert len(told) == count, {key: list(row.values())[3:] for key, row in lines.items()}
    assert said["readers"]["wider"] == said["readers"]["unsaid"] == count
    assert "documentation of Atlassian" in said["whose_rule"]
    page = (tmp_path / "doc" / "parity.html").read_text("utf-8")
    assert "documentation of Atlassian" in page


def test_the_recount_takes_no_rule_from_the_import():
    """Else the two would agree also where both are wrong."""
    folder = Path(parity.__file__).parent
    recounts = ("recount", "recount_jira", "recount_traits", "recount_words")
    for name in recounts:
        tree = ast.parse((folder / f"{name}.py").read_text("utf-8"))
        taken = {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        ours = {one.partition("atlassian_import")[2].lstrip(".") for one in taken}
        assert ours <= {"", "model", "models", name, *recounts}


async def test_who_is_awaited_is_counted_among_the_readers(world, tmp_path, brought):
    """Those with no account yet, who will read something the day they have one: no more and no
    fewer than the source let in, and with what they could do there."""
    path, ended = brought
    page = await page_of(world.acme, SECRET)

    async def told(name: str) -> list[tuple[str, str]]:
        _, lines = await document(ended, path, tmp_path / name)
        return altered(lines)

    async def change(statement: Any) -> None:
        async with SessionLocal() as session:
            await session.execute(statement)
            await session.commit()

    of_space = (
        AtlassianReader.project_id == page.project_id,
        AtlassianReader.audience_id.is_(None),
    )
    dino = await one_of(AtlassianReader, *of_space)
    assert (dino["email"], dino["role"]) == ("dino@example.com", "viewer")
    stranger = {**dino, "id": uuid.uuid4(), "email": "stranger@example.com"}
    # To the project: whoever has that address enters it. Its pages have readers of their own.
    await change(insert(AtlassianReader).values(**stranger))
    assert await told("project") == [("space", "now.awaited")]
    await change(delete(AtlassianReader).where(AtlassianReader.id == stranger["id"]))
    # Only to a page that is for some.
    of_page = {**stranger, "role": None, "audience_id": page.audience_id}
    await change(insert(AtlassianReader).values(**of_page))
    assert await told("page") == [("page", "now.awaited"), ("version", "now.awaited")]
    await change(delete(AtlassianReader).where(AtlassianReader.id == stranger["id"]))
    # The same person, with more to do than there.
    here = AtlassianReader.id == dino["id"]
    await change(update(AtlassianReader).where(here).values(role="admin"))
    assert await told("role") == [("space", "now.awaited")]
    # Nobody waits for who could read.
    await change(delete(AtlassianReader).where(here))
    assert await told("gone") == [("space", "now.awaited")]


async def test_what_was_added_here_is_counted(world, tmp_path, brought):
    path, ended = brought
    said, _ = await document(ended, path, tmp_path / "before")
    assert said["only_here"] == {}
    page = await page_of(world.acme, "Plans")
    async with SessionLocal() as session:
        nice = (await session.scalars(select(Comment).where(Comment.author_id.is_not(None)))).one()
        # As if it had been there from the start.
        session.add(
            Comment(
                thread_id=nice.thread_id,
                author_id=nice.author_id,
                body=[{"type": "text", "text": "I agree to everything", "marks": []}],
                mentioned_user_ids=[],
                created_at=nice.created_at,
            )
        )
        session.add(
            Page(
                workspace_id=page.workspace_id,
                project_id=page.project_id,
                kind=page.kind,
                title="Never was there",
                level_rank=page.level_rank,
            )
        )
        await session.commit()
    said, lines = await document(ended, path, tmp_path / "doc")
    assert altered(lines) == []
    assert said["only_here"] == {"comment": 1, "page": 1}
    assert "what the backup does not have" in (tmp_path / "doc/parity.html").read_text("utf-8")
    checked = (await verified(tmp_path / "doc")).stdout
    assert "comment: 1 more in Syna" in checked
    assert "Not checked:" in checked


def for_everybody() -> FakeConfluence:
    """A space every account reads, on a site where Vera has none."""
    wiki = FakeConfluence()
    wiki.user("anna", email="owner@example.com")
    wiki.user("bruno", email="editor@example.com")
    space = wiki.space("ALL", "For everybody", view=["logged_in"])
    wiki.page(space, "Canteen", "<p>soup</p>", by="anna")
    closed = wiki.page(space, SECRET, "<p>hush</p>", by="anna")
    wiki.restrict(closed, "view", "user:anna")
    return wiki


async def test_a_space_opened_to_who_had_no_account_is_told(world, tmp_path):
    """Everybody there is not everybody here, and the document notices by itself."""
    path = for_everybody().write(tmp_path / "wiki.zip")
    ended = await batch.bring_in(job(world, path))
    said, lines = await document(ended, path, tmp_path / "doc")
    assert altered(lines) == []
    assert said["readers"]["wider"] == 0
    # The project opened to the workspace afterwards, by hand or by a mistake of ours.
    async with SessionLocal() as session:
        page = await page_of(world.acme, "Canteen")
        await session.execute(
            update(Project)
            .where(Project.id == page.project_id)
            .values(visibility=ProjectVisibility.WORKSPACE)
        )
        await session.execute(
            update(Page)
            .where(Page.project_id == page.project_id, Page.title == "Canteen")
            .values(audience_id=None, level_rank=0)
        )
        await session.commit()
    said, lines = await document(ended, path, tmp_path / "doc")
    assert ("page", "now.readers") in altered(lines)
    assert ("space", "now.readers") in altered(lines)
    assert said["readers"]["wider"] == said["readers"]["unsaid"] >= 2


async def test_a_space_an_admin_opened_says_who_reads_more(world, tmp_path):
    path = for_everybody().write(tmp_path / "wiki.zip")
    ended = await batch.bring_in(job(world, path, open_places=("ALL",)))
    said, lines = await document(ended, path, tmp_path / "doc")
    assert altered(lines) == []
    # Counted, though it was asked for: they could not read it there.
    assert said["readers"]["wider"] >= 2
    assert said["readers"]["unsaid"] == 0
    assert [place["opened"] for place in said["source"]["places"]] == [True]
    closed = next(row for row in lines.values() if row["kind"] == "page" and row["read"] == 1)
    assert closed["wider"] == 0
    assert (await verified(tmp_path / "doc")).returncode == 0


async def test_a_changed_document_is_refused(world, tmp_path, brought):
    path, ended = brought
    folder = tmp_path / "doc"
    await document(ended, path, folder)
    whole = (folder / "parity.json").read_text("utf-8")
    key = json.loads(whole)["public_key"]
    assert (await verified(folder, "--public-key", key)).returncode == 0
    other = parity.public_of(Ed25519PrivateKey.generate())
    assert (await verified(folder, "--public-key", other)).returncode == 1
    assert (await verified(folder, "--backup", str(folder / "parity.html"))).returncode == 1

    (folder / "parity.json").write_text(whole.replace("Studio Uno", "Studio Due"), "utf-8")
    changed = await verified(folder)
    assert changed.returncode == 1
    assert "WRONG" in changed.stdout
    assert "signature" in changed.stdout
    (folder / "parity.json").write_text(whole, "utf-8")

    # A ledger that says better things than the one that was signed.
    ledger = gzip.decompress((folder / "parity.ledger.jsonl.gz").read_bytes())
    better = ledger.replace(b'"missing","attachment.not_in_backup"', b'"same",null')
    assert better != ledger
    (folder / "parity.ledger.jsonl.gz").write_bytes(gzip.compress(better))
    changed = await verified(folder)
    assert changed.returncode == 1
    assert changed.stdout.count("WRONG") >= 3
    # The command of Syna says the same as the script.
    assert cli.main(["atlassian", "verify", str(folder / "parity.json")]) == 1


def all_of(folder: Path) -> str:
    """What stands in the files of a document."""
    said = [one.read_text("utf-8") for one in (folder / "parity.json", folder / "parity.html")]
    return "\n".join([*said, gzip.decompress((folder / parity.LEDGER).read_bytes()).decode()])


async def test_nobody_can_look_in_it_for_a_name_or_a_phrase(world, tmp_path, brought, tracker):
    """Whoever is given the document may know the people and guess a short comment: to have a
    digest of what they guess, made as anybody can, must not tell them that it is there."""
    path, ended = brought
    _, dump, files, there = tracker
    phrases = ["Nice", "Thanks", "hush", "news", "two words", "x", SECRET, "roadmap"]
    phrases += ["staff", "board", "anna", "Anna Rossi", "Dino Away", "dino@example.com"]
    phrases += ["App workflow", "Blocks", "some words"]
    for one, backup, apart in ((ended, path, None), (there, dump, files)):
        folder = tmp_path / str(one.import_id)
        await document(one, backup, folder, apart=apart)
        said = all_of(folder)
        async with SessionLocal() as session:
            row = await session.get(AtlassianImport, one.import_id)
            secret = await parity.secret_of(session, one.import_id)
        assert base64.b64encode(secret).decode() not in said
        assert row.parity_key not in said
        assert row.parity_key != base64.b64encode(secret).decode()
        named = [
            id.partition("/")[2].partition("/")[0] if kind == "transition" else id
            for kind, id in await happened(one.import_id)
            if kind in ("person", "group", "label", "transition", "issue_link")
        ]
        assert len(named) > 3
        lines = list(check_parity.lines_of(folder / parity.LEDGER, hashlib.sha256()))
        ids = "\n".join(line[check_parity.SOURCE_ID] for line in lines)
        for name in named:
            assert name not in ids
        for phrase in [*phrases, *named]:
            digests = [hashlib.sha256(phrase.encode()).hexdigest()]
            digests += [
                object_id(row.workspace_id, row.site or "", kind, phrase).hex
                for kind in ("person", "group", "label")
            ]
            for digest in digests:
                assert digest[:16] not in said
            if len(phrase) > 6 and phrase not in ("some words", "roadmap"):
                assert phrase not in said
        sealed = [line[check_parity.SOURCE] for line in lines if line[check_parity.SOURCE]]
        # Nor that two things say the same.
        assert len(sealed) == len(set(sealed)) > 5
        for phrase in phrases:
            other = base64.b64encode(b"another one").decode()
            assert not check_parity.having(folder / parity.LEDGER, other, phrase.encode())
    answer = await world.owner.client.get(f"/workspaces/{world.acme}/atlassian-imports")
    assert answer.status_code == 200
    assert str(ended.import_id) in answer.text
    assert "parity_key" not in answer.text


async def test_who_is_given_the_secret_can_look(world, tmp_path, brought, capsys):
    path, ended = brought
    folder = tmp_path / "doc"
    await document(ended, path, folder)
    given = await command(tmp_path, "key", "--import", str(ended.import_id))
    assert given.returncode == 0, given.stderr
    secret = given.stdout.strip()

    async def found(content: str, with_: str = secret) -> str:
        (tmp_path / "asked").write_text(content, "utf-8")
        asked = ("--secret", with_, "--content", str(tmp_path / "asked"))
        script = await verified(folder, *asked)
        # The command of Syna says the same.
        capsys.readouterr()
        typed = cli.main(["atlassian", "verify", str(folder / "parity.json"), *asked])
        assert (typed, capsys.readouterr().out) == (script.returncode, script.stdout)
        return script.stdout

    by_bruno = await one_of(Comment, Comment.author_id == world.editor.id)
    this = AtlassianObject.target_id == by_bruno["id"]
    nice = (await one_of(AtlassianObject, AtlassianObject.kind == "comment", this))["source_id"]
    assert f"comment {nice} has exactly the content of asked in the source and Syna" in await found(
        " Nice! "
    )
    # A file, by its bytes, and a group by its name.
    assert "attachment" in await found("some words")
    assert "has exactly the content of asked in its name" in await found("staff")
    assert "No element has exactly" in await found("Not nice")
    assert "No element has exactly" in await found("Nice", base64.b64encode(b"other").decode())
    assert "not a secret" in await found("Nice", "x")
    nobody = await command(tmp_path, "key", "--import", str(uuid.uuid4()))
    assert nobody.returncode == 1
    assert "There is no import" in nobody.stderr


async def test_two_documents_of_an_import_can_be_compared(world, tmp_path, brought):
    path, ended = brought
    _, first = await document(ended, path, tmp_path / "one")
    page = await page_of(world.acme, "Plans")
    await set_text(page.id, "two swords")
    _, second = await document(ended, path, tmp_path / "two")
    differ = {key for key in first.keys() | second.keys() if first.get(key) != second.get(key)}
    assert [kind for kind, _ in differ] == ["page"]
    (key,) = differ
    assert first[key]["source"] == second[key]["source"]
    assert first[key]["now"] != second[key]["now"]


KILLED = """
import asyncio, os, signal, sys, uuid
from pathlib import Path
from syna import pages
from syna.atlassian_import import parity

def killed(*_):
    os.kill(os.getpid(), signal.SIGKILL)

parity._make = killed
id, path, folder = sys.argv[1:]
asyncio.run(parity.make(uuid.UUID(id), Path(path), Path(folder), parity.About()))
"""


async def test_what_a_killed_one_leaves_goes_away(world, tmp_path, brought):
    """The index is the whole backup, closed pages too."""
    path, ended = brought
    work = service.work_folder(ended.import_id)

    async def killed() -> None:
        env = {**os.environ, "SYNA_ATLASSIAN_IMPORT_WORK_DIR": str(work.parent)}
        asked = [sys.executable, "-c", KILLED, str(ended.import_id), str(path), str(tmp_path / "k")]
        done = await asyncio.to_thread(subprocess.run, asked, env=env, check=False)
        assert done.returncode == -signal.SIGKILL
        assert [one for one in work.rglob("*") if one.is_file()]
        assert [one.name for one in work.parent.iterdir()] == [str(ended.import_id)]

    async def swept() -> bool:
        async with SessionLocal() as session:
            await service.sweep(session)
            await session.commit()
        return not work.exists()

    await killed()
    await document(ended, path, tmp_path / "again")
    assert not work.exists()

    await killed()
    # It has just ended: whoever read it may still be there.
    assert not await swept()
    long_ago = AtlassianImport.state_changed_at - timedelta(hours=1)
    async with SessionLocal() as session:
        this = AtlassianImport.id == ended.import_id
        await session.execute(update(AtlassianImport).where(this).values(state_changed_at=long_ago))
        await session.commit()
        # Somebody makes another.
        lock = service.recounting(ended.import_id)
        await session.execute(select(func.pg_advisory_xact_lock_shared(lock)))
        assert not await swept()
        await session.rollback()
    assert await swept()


# --- From the command line --------------------------------------------------


async def command(tmp_path: Path, *asked: str) -> subprocess.CompletedProcess:
    """``syna atlassian`` as it is typed, in a process of its own on the database of the test."""
    settings = {
        "SYNA_ATLASSIAN_IMPORT_WORK_DIR": str(tmp_path / "work"),
        "SYNA_STORAGE_DIR": str(get_settings().storage_dir),
    }
    return await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-m", "syna.cli", "atlassian", *asked],
        capture_output=True, text=True, env={**os.environ, **settings}, check=False,
    )  # fmt: skip


async def test_a_backup_comes_in_from_the_command_line(world, tmp_path):
    path = company().write(tmp_path / "wiki.zip")
    folder = tmp_path / "doc"
    asked = ["import", str(path), "--workspace", world.acme, "--as", world.owner.email]
    asked += ["--places", "dev", "--parity", str(folder), "--integrator", "Studio Uno"]
    asked += ["--report", str(tmp_path / "report.json")]
    done = await command(tmp_path, *asked)
    assert done.returncode == 0, done.stderr
    assert "Pages and posts" in done.stdout
    assert json.loads((tmp_path / "report.json").read_text())["report"]["page"]["same"] == 5
    checked = await command(tmp_path, "verify", str(folder / "parity.json"), "--backup", str(path))
    assert checked.returncode == 0, checked.stdout
    key = await command(tmp_path, "key")
    assert key.stdout.split()[0] == json.loads((folder / "parity.json").read_text())["public_key"]
    nobody = await command(tmp_path, *asked[:3], "nobody", "--as", world.owner.email)
    assert nobody.returncode == 1
    assert nobody.stderr.strip() == "error: There is no workspace nobody"


async def test_the_same_backup_twice_makes_nothing_twice(world, tmp_path, brought):
    path, ended = brought
    before = await count_pages(world.acme)
    again = await batch.bring_in(job(world, path))
    assert again.import_id != ended.import_id
    assert await count_pages(world.acme) == before
    said, lines = await document(again, path, tmp_path / "doc")
    assert altered(lines) == []
    assert said["readers"]["wider"] == 0


async def test_what_an_earlier_import_changed_is_not_laid_at_anybodys_door(world, tmp_path):
    """The second brings in another space. Of the pages of the first it says that they are here:
    what is not the same on them is what the first said, and what somebody changed since."""
    wiki = FakeConfluence()
    wiki.user("anna", email="owner@example.com")
    wiki.user("bruno", email="editor@example.com")
    wiki.group("staff", "anna", "bruno")
    dev, ops = wiki.space("DEV", view=["group:staff"]), wiki.space("OPS", view=["user:anna"])
    wiki.page(ops, "Sale plan", "<p>Not for all</p>", by="anna")
    link = '<ac:link><ri:page ri:space-key="OPS" ri:content-title="Sale plan" />{}</ac:link>'
    label = "<ac:plain-text-link-body><![CDATA[Sale plan]]></ac:plain-text-link-body>"
    lost = '<ac:structured-macro ac:name="roadmap"/>'
    for name, body in {
        "Bare": f"<p>See {link.format('')} now</p>",
        "Named": f"<p>See {link.format(label)} now</p>",
        "Macro": f"<p>Before</p>{lost}<p>after</p>",
        "Plain": "<p>As it was</p>",
    }.items():
        wiki.comment(wiki.page(dev, name, body, by="anna"), body, by="bruno")
    path = wiki.write(tmp_path / "wiki.zip")
    first = await batch.bring_in(job(world, path, places=("DEV",)))
    _, before = await document(first, path, tmp_path / "first")
    ended = await batch.bring_in(job(world, path, places=("DEV", "OPS")))
    said, lines = await document(ended, path, tmp_path / "second")
    assert altered(lines) == []
    assert said["totals"]["page"].get("unreported") is None
    of_dev = {key: row for key, row in before.items() if key[0] in ("page", "comment", "version")}
    assert {(key, row["state"], row["code"]) for key, row in of_dev.items()} == {
        (key, lines[key]["state"], lines[key]["code"]) for key in of_dev
    }
    assert {row["state"] for row in of_dev.values()} == {"same", "changed"}

    page = await page_of(world.acme, "Macro")
    async with SessionLocal() as session:
        await session.execute(
            update(Page).where(Page.id == page.id).values(content_text="Before and after")
        )
        await session.commit()
    _, lines = await document(ended, path, tmp_path / "third")
    assert altered(lines) == [("page", "now.text")]


async def test_a_newer_backup_says_what_the_source_has_since(world, tmp_path):
    """The page is left as it was brought in: that the source went on is not somebody here."""
    wiki = FakeConfluence()
    wiki.user("anna", email="owner@example.com")
    wiki.user("bruno", email="editor@example.com")
    wiki.group("staff", "anna", "bruno")
    space = wiki.space("DEV", view=["group:staff"])
    old, kept = (wiki.page(space, name, "<p>One two</p>", by="anna") for name in ("Old", "Kept"))
    wiki.restrict(old, "view", "user:anna")
    first = wiki.write(tmp_path / "first.zip")
    await batch.bring_in(job(world, first))
    wiki.edit(old, "<p>Three four five</p>", by="anna", title="New name")
    wiki.comment(old, "<p>Said since</p>", by="anna")
    second = wiki.write(tmp_path / "second.zip")
    ended = await batch.bring_in(job(world, second))
    _, lines = await document(ended, second, tmp_path / "doc")
    assert altered(lines) == []
    assert lines["page", str(old)]["code"] == "page.already_here"
    assert lines["page", str(old)]["state"] == "changed"
    assert lines["page", str(kept)]["state"] == "same"
    # Who reads it is another matter: here it was opened to one more.
    async with SessionLocal() as session:
        await session.execute(update(Page).where(Page.title == "Old").values(audience_id=None))
        await session.commit()
    _, lines = await document(ended, second, tmp_path / "opened")
    assert ("page", "now.readers") in altered(lines)


def taking_in(title: str) -> str:
    """A page inside another, as Confluence writes it."""
    return (
        '<ac:structured-macro ac:name="include"><ac:parameter ac:name=""><ac:link>'
        f'<ri:page ri:content-title="{title}"/></ac:link></ac:parameter></ac:structured-macro>'
    )


async def test_what_does_not_fit_of_another_page_is_no_lost_word(world, tmp_path, monkeypatch):
    """A page takes in so much of others: past it, there is a link, and it is told as one."""
    monkeypatch.setattr(confluence_plan, "INCLUDED_ANYWAY", 1000)
    monkeypatch.setattr(confluence_plan, "INCLUDED_BY_ALL", 2 * 16_000)
    monkeypatch.setattr(confluence_plan, "INCLUDED_TIMES", 1)
    wiki = FakeConfluence()
    wiki.user("anna", email="owner@example.com")
    space = wiki.space("DEV", view=["user:anna"])
    wiki.page(space, "Long", "<p>" + "long " * 1000 + "</p>", by="anna")
    page = wiki.page(space, "Short", "<p>before</p>" + taking_in("Long") * 5, by="anna")
    path = wiki.write(tmp_path / "wiki.zip")
    ended = await batch.bring_in(job(world, path))
    said, lines = await document(ended, path, tmp_path / "doc")
    assert altered(lines) == []
    assert said["words"]["lost"] == 0
    assert said["totals"]["macro"] == {"source": 5, "changed": 3, "missing": 2}
    (told,) = [one for one in said["exceptions"] if one["kind"] == "page"]
    assert (told["id"], told["detail"]["lost"]["macro.missing"]) == (str(page), 1)


async def test_what_changed_elsewhere_in_the_source_is_not_laid_at_anybodys_door(world, tmp_path):
    """A page shows the title and the words of others. When these change after it came here, what
    the import wrote cannot be worked out again: it is told, and nobody is said to have done it."""
    wiki = FakeConfluence()
    wiki.user("anna", email="owner@example.com")
    space = wiki.space("DEV", view=["user:anna"])
    link = '<ac:link><ri:page ri:content-title="Other"/></ac:link>'
    other = wiki.page(space, "Other", "<p>said there</p>", by="anna")
    takes = wiki.page(space, "Takes", "<p>before</p>" + taking_in("Other"), by="anna")
    names = wiki.page(space, "Names", f"<p>see {link} there</p>", by="anna")
    alone = wiki.page(space, "Alone", "<p>one two</p>", by="anna")
    note = wiki.comment(alone, f"<p>as in {link}</p>", by="anna")
    first = wiki.write(tmp_path / "first.zip")
    await batch.bring_in(job(world, first))
    wiki.edit(other, "<p>said otherwise</p>", by="anna", title="New name")
    second = wiki.write(tmp_path / "second.zip")
    ended = await batch.bring_in(job(world, second))

    async def made(name: str) -> tuple[dict, dict]:
        return await document(ended, second, tmp_path / name)

    said, lines = await made("doc")
    assert altered(lines) == []
    assert said["elsewhere"] == {"comment": 1, "page": 2, "version": 2}
    assert lines["page", str(names)]["code"] == "now.elsewhere"
    assert lines["comment", str(note)]["code"] == "now.elsewhere"
    (told,) = [
        one for one in said["exceptions"] if (one["kind"], one["id"]) == ("page", str(takes))
    ]
    assert told["detail"]["also"] == ["now.elsewhere"]
    assert lines["page", str(alone)]["code"] is None
    assert "cannot be worked out any more" in (tmp_path / "doc" / "parity.html").read_text("utf-8")
    assert "could not be compared" in (await verified(tmp_path / "doc")).stdout

    # Nobody hides behind it: who edits such a page leaves a trace, and who writes in the
    # database without one is found by the words of the page itself.
    async def forge(title: str, old: str, new: str, **more: Any) -> list[Forged]:
        """All that a page keeps its text in, and nothing else but what is said."""
        row = await one_of(Page, Page.workspace_id == uuid.UUID(world.acme), Page.title == title)
        text = rewritten(row["state"], lambda content: swapped(content, old, new))
        return await put([(Page, row["id"], {**text, **more})])

    now = datetime.now(UTC)
    for name, more, found in (
        ("no trace", {}, []),
        ("its number", {"version": 7}, [("page", "now.text")]),
        ("its date", {"updated_at": now}, [("page", "now.text")]),
    ):
        undo = await forge("Names", "see ", "see more ", **more)
        _, lines = await made(name)
        assert altered(lines) == found, name
        assert found or lines["page", str(names)]["code"] == "now.elsewhere"
        await put(undo)
    undo = await forge("Names", "see ", "look ")
    assert altered((await made("a word"))[1]) == [("page", "now.text")]
    await put(undo)
    assert altered((await made("back"))[1]) == []
    # One that shows nothing of others is compared as before.
    await forge("Alone", "one two", "one two three")
    assert altered((await made("alone"))[1]) == [("page", "now.text")]


async def test_and_so_in_jira(world, tmp_path):
    there = Jira()
    anna = there.user("anna", "Anna", "owner@example.com")
    dino = there.user("dino", "Dino Away", "dino@example.org")
    there.group("staff", [anna, dino])
    there.application("jira-software", "staff")
    project = there.project("APP", "App", lead=anna)
    there.permit(project, "BROWSE_PROJECTS", "group", "staff")
    says = there.issue(project, "Says", by=anna, description="Ask [~dino] first")
    one, two = (there.issue(project, name, by=anna, description="One") for name in ("A", "B"))
    path, files = there.write(tmp_path / "first")
    await batch.bring_in(job(world, path, attachments=files))
    row = next(row for row in there.rows["User"] if row.get("userName") == "dino")
    row.update(displayName="Dino Else")
    there.link(one, two)
    path, files = there.write(tmp_path / "second")
    ended = await batch.bring_in(job(world, path, attachments=files))
    said, lines = await document(ended, path, tmp_path / "doc", apart=files)
    assert altered(lines) == []
    assert said["elsewhere"] == {"issue": 3}
    told = {one["id"]: one["detail"] for one in said["exceptions"] if one["kind"] == "issue"}
    assert told[str(says)]["also"] == ["now.elsewhere"]
    assert {lines["issue", str(id)]["code"] for id in (one, two)} == {"now.elsewhere"}
    # Who gives one of them another value leaves a trace.
    page = await page_of(world.acme, "A")
    await put([(DatabaseRow, page.id, {"version": 7})])
    _, lines = await document(ended, path, tmp_path / "edited", apart=files)
    assert altered(lines) == [("issue", "now.values")]


async def test_a_newer_backup_of_jira_says_the_same(world, tmp_path):
    there = Jira()
    anna = there.user("anna", "Anna", "owner@example.com")
    there.group("staff", [anna])
    there.application("jira-software", "staff")
    project = there.project("APP", "App", lead=anna)
    there.permit(project, "BROWSE_PROJECTS", "group", "staff")
    old, kept = (
        there.issue(project, name, by=anna, description="One two") for name in ("Old", "Kept")
    )
    path, files = there.write(tmp_path / "first")
    await batch.bring_in(job(world, path, attachments=files))
    there.comment(old, "Said since", by=anna, at=after(days=3))
    row = next(row for row in there.rows["Issue"] if row["id"] == old)
    row.update(summary="New name", description="Three four five")
    path, files = there.write(tmp_path / "second")
    ended = await batch.bring_in(job(world, path, attachments=files))
    _, lines = await document(ended, path, tmp_path / "doc", apart=files)
    assert altered(lines) == []
    assert lines["issue", str(old)]["code"] == "issue.already_here"
    assert lines["issue", str(kept)]["state"] == "same"


async def count_pages(workspace_id: str) -> int:
    async with SessionLocal() as session:
        pages = select(func.count()).where(Page.workspace_id == uuid.UUID(workspace_id))
        return await session.scalar(pages)


async def test_who_may_not_import_does_not(world, tmp_path):
    path = company().write(tmp_path / "wiki.zip")
    asked = job(world, path)
    with pytest.raises(ApiError):
        await batch.bring_in(replace(asked, admin_id=world.editor.id))
    with pytest.raises(batch.Refused, match="no NOPE: it has dev"):
        await batch.bring_in(replace(asked, places=("NOPE",)))
    assert await imports() == ["analyzed"]


# --- Jira -------------------------------------------------------------------


@pytest.fixture
async def tracker(world, tmp_path) -> tuple[Site, Path, Path, batch.Ended]:
    there = site()
    path, files = there.jira.write(tmp_path)
    return there, path, files, await batch.bring_in(job(world, path, attachments=files))


async def test_another_edition_says_nothing_of_the_values_of_an_issue(
    world, tmp_path, tracker, monkeypatch
):
    """Its plan made now gives them other values: that is not somebody who changed them."""
    _, path, files, ended = tracker
    monkeypatch.setattr(AsWritten, "values_changed", lambda self, *_: 1)
    _, lines = await document(ended, path, tmp_path / "same", apart=files)
    assert ("issue", "now.values") in altered(lines)
    async with SessionLocal() as session:
        await session.execute(update(AtlassianImport).values(edition=edition.MIXED))
        await session.commit()
    _, lines = await document(ended, path, tmp_path / "other", apart=files)
    assert altered(lines) == []


async def test_the_prediction_for_jira_is_what_then_happens(world, tmp_path, tracker):
    _, path, files, ended = tracker
    options = analysis.Options(each=True, processes=1)
    found = await asyncio.to_thread(analysis.analyse, path, tmp_path / "index", files, options)
    real = {
        key: value
        for key, value in (await happened(ended.import_id)).items()
        if key[0] not in ("person", "group")
    }
    compared = analysis.against(found.each, real)
    # What depends on who has an account here, and with which clearance.
    known = {
        "project.level_hides_it", "field.people_as_names", "transition.people_away",
        "transition.for_admins",
    }  # fmt: skip
    assert {one["happened"].partition(" ")[2] for one in compared["differences"]} <= known, (
        compared["differences"]
    )
    right = sum(one.get("right", 0) for one in compared["kinds"].values())
    assert right > 0.9 * len(real) > 60


def test_the_rules_and_scripts_of_apps_are_listed_and_none_is_promised(tmp_path):
    jira = Jira()
    app = jira.project("APP")
    parts = {
        "Close old ones": ("jira.issue.field.changed", "jira.issue.transition"),
        "Tell the other site": ("jira.issue.event.trigger:created", "jira.remote.something"),
    }
    for name, kinds in parts.items():
        rule = int(jira.table("AO_589059_RULE_CONFIG", NAME=name, STATE="ENABLED"))
        jira.table("AO_589059_RULE_CFG_PROJ_ASSOC", RULE_CONFIG_ID=rule, PROJECT_ID=app)
        for kind in kinds:
            jira.table(
                "AO_589059_RULE_CFG_COMPONENT", RULE_CONFIG_ID=rule, COMPONENT="X", TYPE=kind
            )
    settings = '[{"id": "1", "FIELD_NOTES": "Every night"}]'
    jira.table("AO_4B00E6_STASH_SETTINGS", KEY="scheduled_jobs", SETTING=settings)
    jira.add("PluginVersion", key="com.example.app", name="An app", version="1.2")
    jira.add("PluginVersion", key="com.atlassian.auiplugin", name="Its own", version="9")
    path, _ = jira.write(tmp_path)
    found = analysis.analyse(path, tmp_path / "index").found
    said = found["automation"]
    assert (said["rules"], said["ready"], said["scripts"]) == (2, 1, 1)
    assert said["list"][1]["stopped_by"] == ["jira.remote.something"]
    assert [one["name"] for one in found["apps"]] == ["An app"]
    codes = {one["code"]: one["count"] for one in found["attention"]}
    assert codes.items() >= {"automation_again": 1, "automation_by_hand": 1, "scripts": 1}.items()
    page = report.analysis(found, "en")
    for words in ("Tell the other site", "Every night", "The import creates none"):
        assert words in page


async def test_rules_and_scripts_are_told_alike_before_and_after(world, tmp_path):
    """The review, the report of the import and the document: each says how many there are, also
    of those turned off, and the document never by name."""
    jira = Jira()
    anna = jira.user("anna", "Anna Rossi", "owner@example.com")
    jira.group("staff", [anna])
    jira.application("jira-software", "staff")
    app = jira.project("APP", lead=anna)
    jira.permit(app, "BROWSE_PROJECTS", "group", "staff")
    jira.issue(app, "One", by=anna)
    for name, state in (("Close old ones", "ENABLED"), ("Tell the board", "DISABLED")):
        jira.table("AO_589059_RULE_CONFIG", NAME=name, STATE=state)
    settings = '[{"id": "1", "FIELD_NOTES": "Every night"}]'
    jira.table("AO_4B00E6_STASH_SETTINGS", KEY="scheduled_jobs", SETTING=settings)
    path, files = jira.write(tmp_path)
    ended = await batch.bring_in(job(world, path, attachments=files))
    expected = {"automation.rules": 2, "automation.scripts": 1}
    async with SessionLocal() as session:
        row = await session.get_one(AtlassianImport, ended.import_id)
        before = {one["code"]: one["count"] for one in row.analysis["losses"]}
        assert row.report["automation_rule"]["missing"] == 2
        assert row.report["script"]["missing"] == 1
        rows = await session.scalars(
            select(AtlassianOutcome).where(
                AtlassianOutcome.import_id == ended.import_id,
                AtlassianOutcome.kind.in_(("automation_rule", "script")),
            )
        )
        details = sorted(json.dumps(row.detail) for row in rows)
        # Which one is by its id: a name is for who administers it there.
        assert details == ["null", '{"enabled": false}', '{"enabled": true}']
    assert before.items() >= expected.items()
    # Told once, and not also by the reader of the backup.
    assert not before.keys() & {"automation.rule", "script.settings", "script.workflow"}
    said, lines = await document(ended, path, tmp_path / "doc", apart=files)
    after = Counter(row["code"] for row in lines.values() if row["state"] == "missing")
    assert {code: after[code] for code in expected} == expected
    assert not {one["code"] for one in said["left_out"]} & {"automation.rule", "script.settings"}
    text = json.dumps(said) + (tmp_path / "doc" / parity.READABLE).read_text("utf-8")
    for name in ("Close old ones", "Tell the board", "Every night"):
        assert name not in text


async def jira_document(tracker, folder: Path) -> tuple[dict, dict]:
    _, path, files, ended = tracker
    return await document(ended, path, folder, apart=files)


async def test_the_document_of_an_untouched_jira(tmp_path, tracker):
    said, lines = await jira_document(tracker, tmp_path / "doc")
    assert altered(lines) == []
    assert not [row for row in lines.values() if row["state"] == "unreported"]
    assert said["readers"]["wider"] == 0
    assert {"project", "issue", "issue_comment", "worklog", "change", "attachment"} == set(
        said["recounted"]
    )
    for file in ("parity.html", "parity.json"):
        text = (tmp_path / "doc" / file).read_text("utf-8")
        for private in ("What the customer said", "Anna Rossi", "Only the lead", "owner@"):
            assert private not in text
    assert (await verified(tmp_path / "doc", "--backup", str(tracker[1]))).returncode == 0


async def test_what_changed_in_an_issue_is_told(world, tmp_path, tracker):
    site_, *_ = tracker
    async with SessionLocal() as session:
        bug = (await session.scalars(select(Page).where(Page.title == "It does not start"))).one()
        row = await session.get_one(DatabaseRow, bug.id)
        key = property_id("duedate")
        assert row.values[key]
        row.values = {**row.values, key: "2030-01-01"}
        change = (await session.scalars(select(DatabaseRowChange).limit(1))).one()
        change.items = [{**change.items[0], "new": "Nobody"}, *change.items[1:]]
        hidden = await session.scalars(select(Page).where(Page.title == "What the customer said"))
        audience = hidden.one().audience_id
        kept = await session.scalars(
            select(Comment)
            .join(CommentThread, CommentThread.id == Comment.thread_id)
            .join(Page, Page.id == CommentThread.target_id)
            .where(Page.audience_id == audience)
        )
        assert len(kept.all()) == 1
        session.add(
            AudienceMember(
                workspace_id=bug.workspace_id, audience_id=audience, user_id=world.admin.id
            )
        )
        await session.commit()
    _, lines = await jira_document(tracker, tmp_path / "doc")
    assert sorted(altered(lines)) == [
        ("change", "now.text"), ("issue", "now.readers"), ("issue", "now.values"),
        # A comment for the same people, which is kept with their audience.
        ("issue_comment", "now.readers"),
    ]  # fmt: skip
    assert lines["issue", site_.issues["hidden"]]["code"] == "now.readers"
    assert lines["issue", site_.issues["bug"]]["code"] == "now.values"


async def test_a_forger_is_told_on_in_jira(world, tmp_path, tracker):
    site_, *_ = tracker
    acme, admin = uuid.UUID(world.acme), world.admin.id
    app_, bug_ = site_.projects["APP"], site_.issues["bug"]

    async def titled(title: str) -> dict[str, Any]:
        return await one_of(Page, Page.workspace_id == acme, Page.title == title)

    bug, sprint = await titled("It does not start"), await titled("Sprint 2")
    row = await one_of(DatabaseRow, DatabaseRow.id == bug["id"])
    database = await one_of(Database, Database.id == row["database_id"])
    epic = await one_of(DatabaseRow, DatabaseRow.id == (await titled("The new editor"))["id"])
    goal = await one_of(DatabaseRow, DatabaseRow.id == sprint["id"])
    view = await one_of(
        DatabaseView, DatabaseView.database_id == database["id"], DatabaseView.position == 0
    )
    here = {
        comment_text(one.body): one.id
        for one in await rows_of(
            select(Comment.id, Comment.body)
            .join(CommentThread, CommentThread.id == Comment.thread_id)
            .where(CommentThread.target_id == bug["id"])
        )
    }
    seen = next(id for text, id in here.items() if text == "I see it too")
    worked = next(id for text, id in here.items() if "Looked for it" in text)
    change = (
        await rows_of(select(DatabaseRowChange).where(DatabaseRowChange.row_id == bug["id"]))
    )[0][0]
    outcomes = {
        one.target_id: one.source_id
        for (one,) in await rows_of(
            select(AtlassianOutcome).where(AtlassianOutcome.kind == "change")
        )
    }
    # The issues of the project that are here.
    here_ = {
        one.source_id
        for (one,) in await rows_of(
            select(AtlassianObject)
            .join(DatabaseRow, DatabaseRow.id == AtlassianObject.target_id)
            .where(AtlassianObject.kind == "issue", DatabaseRow.database_id == database["id"])
        )
    }
    file = (
        await rows_of(
            select(Attachment.id)
            .join(ImportAsset, ImportAsset.attachment_id == Attachment.id)
            .where(ImportAsset.page_id == bug["id"])
        )
    )[0].id
    # The comments that not all who read the issue may read are on a page below it.
    below = await rows_of(select(Page.id).where(Page.parent_id == bug["id"]).order_by(Page.title))
    apart = await one_of(Page, Page.id == below[0].id)
    on_apart = {
        one.source_id
        for one in await rows_of(
            select(AtlassianOutcome.source_id)
            .join(Comment, Comment.id == AtlassianOutcome.target_id)
            .join(CommentThread, CommentThread.id == Comment.thread_id)
            .where(CommentThread.target_id == apart["id"])
        )
    }
    assert on_apart
    seen_, worked_ = site_.ids["comment"], site_.ids["worklog"]
    file_, change_ = site_.ids["attachment"], outcomes[change.id]
    values = row["values"]
    status = property_id("status")
    options = {
        one["id"]: one["config"]["options"]
        for one in database["properties"]
        if one["config"].get("options")
    }

    def prop(id: str, **more: Any) -> dict[str, Any]:
        """The database with another configuration of one of its fields."""
        changed = [
            {**one, "config": {**one["config"], **more}} if one["id"] == id else one
            for one in database["properties"]
        ]
        return {"properties": changed}

    def value(key: str, new: Any) -> list[Forged]:
        assert values[property_id(key)] != new
        return [(DatabaseRow, row["id"], {"values": {**values, property_id(key): new}})]

    issue, of_project = ("issue", bug_), ("project", app_)
    other = next(one["id"] for one in options[status] if one["id"] != values[status])
    first, *rest = options[status]
    cases = {
        "nothing": ([], set()),
        "who reported it": (value("reporter", [str(admin)]), {(*issue, "now.values")}),
        "who it is given to": (value("assignee", [str(admin)]), {(*issue, "now.values")}),
        "its status": (value("status", other), {(*issue, "now.values")}),
        "its labels in another order": (
            value("labels", values[property_id("labels")][::-1]),
            {(*issue, "now.values")},
        ),
        "who made it": (
            [(Page, bug["id"], {"created_by_id": admin})],
            {(*issue, "now.author")},
        ),
        "who changed it last": (
            [(Page, bug["id"], {"updated_by_id": admin})],
            {(*issue, "now.author")},
        ),
        "the address of a link": (
            [
                (
                    Page,
                    bug["id"],
                    rewritten(
                        bug["state"],
                        lambda one: swapped(one, '"https://example.com', '"https://example.net'),
                    ),
                )
            ],
            {(*issue, "now.content")},
        ),
        "its number": ([(DatabaseRow, row["id"], {"number": 77})], {(*issue, "now.number")}),
        "its place among the others": (
            [
                (DatabaseRow, row["id"], {"position": epic["position"]}),
                (DatabaseRow, epic["id"], {"position": row["position"]}),
            ],
            {(*issue, "now.position"), ("issue", site_.issues["epic"], "now.position")},
        ),
        "who commented": (
            [(Comment, seen, {"author_id": admin})],
            {("issue_comment", seen_, "now.author")},
        ),
        "who worked": (
            [(Comment, worked, {"author_id": admin})],
            {("worklog", worked_, "now.author")},
        ),
        "who did a change": (
            [(DatabaseRowChange, change.id, {"author_id": admin})],
            {("change", change_, "now.author")},
        ),
        "when a change was done": (
            [(DatabaseRowChange, change.id, {"changed_at": change.changed_at - timedelta(1)})],
            {("change", change_, "now.at")},
        ),
        "from and to of a change": (
            [
                (
                    DatabaseRowChange,
                    change.id,
                    {
                        "items": [
                            {**one, "old": one["new"], "new": one["old"]} for one in change.items
                        ]
                    },
                )
            ],
            {("change", change_, "now.text")},
        ),
        "the name of a file": (
            [(Attachment, file, {"file_name": "another.txt"})],
            {("attachment", file_, "now.name")},
        ),
        "the name of a status": (
            [
                (
                    Database,
                    database["id"],
                    prop(status, options=[{**first, "name": "Approved"}, *rest]),
                )
            ],
            {
                (*of_project, "now.fields"),
                # Those that are in it say another word than in the source.
                *(
                    ("issue", site_.issues[name], "recount.values")
                    for name in ("epic", "subtask", "hidden")
                ),
            },
        ),
        "a field is deleted": (
            [
                (
                    Database,
                    database["id"],
                    {
                        "properties": [
                            {**one, "deleted_at": "2026-01-01T00:00:00+00:00"}
                            if one["id"] == status
                            else one
                            for one in database["properties"]
                        ]
                    },
                )
            ],
            {
                (*of_project, "now.fields"),
                # Its values are kept, and nobody sees them.
                *(("issue", id, "recount.values") for id in here_),
            },
        ),
        "a status that is done": (
            [
                (
                    Database,
                    database["id"],
                    prop(status, options=[{**first, "group": "complete"}, *rest]),
                )
            ],
            {(*of_project, "now.fields")},
        ),
        "the statuses in another order": (
            [(Database, database["id"], prop(status, options=[*rest, first]))],
            {(*of_project, "now.fields")},
        ),
        "the name of a board": (
            [(DatabaseView, view["id"], {"name": "Old board"})],
            {(*of_project, "now.views")},
        ),
        "what a board shows": (
            [(DatabaseView, view["id"], {"config": {**view["config"], "sorts": []}})],
            {(*of_project, "now.views")},
        ),
        "the name of a sprint": (
            [(Page, sprint["id"], {"title": "Sprint 3"})],
            {(*of_project, "now.sprints")},
        ),
        "the goal of a sprint": (
            [
                (
                    DatabaseRow,
                    goal["id"],
                    {"values": {**goal["values"], property_id("sprint:goal"): "Wait"}},
                )
            ],
            {(*of_project, "now.sprints")},
        ),
        "a comment for some, below another issue": (
            [(Page, apart["id"], {"parent_id": epic["id"]})],
            {("issue_comment", one, "now.of") for one in on_apart},
        ),
        "a project of another name": (
            [(Project, bug["project_id"], {"name": "Something else"})],
            {(*of_project, "now.title")},
        ),
    }
    if view["config"].get("sorts") == []:
        del cases["what a board shows"]
    await forged(lambda folder: jira_document(tracker, folder), tmp_path, cases)


# --- Where a file is found --------------------------------------------------


def address(id: uuid.UUID) -> str:
    return f"/api/v1/attachments/{id}/content"


def blocks_of(content: Any) -> list[Any]:
    """The blocks of a page, to be changed in place."""
    return content["content"][0]["content"]


def without(id: uuid.UUID) -> Callable[[Any], Any]:
    def change(content: Any) -> Any:
        blocks = blocks_of(content)
        blocks[:] = [one for one in blocks if address(id) not in json.dumps(one)]
        return content

    return change


def linking(id: uuid.UUID, words: str = "here it is") -> Callable[[Any], Any]:
    """With a line that opens a file."""

    def change(content: Any) -> Any:
        (line,) = blocks_of(from_text(words))
        line["content"][0]["content"][0]["marks"] = [
            {"type": "link", "attrs": {"href": address(id)}}
        ]
        content = content or {"type": "doc", "content": [{"type": "blockGroup", "content": []}]}
        blocks_of(content).append(line)
        return content

    return change


async def one_page(world, title: str) -> dict[str, Any]:
    return await one_of(Page, Page.workspace_id == uuid.UUID(world.acme), Page.title == title)


async def one_file(name: str) -> dict[str, Any]:
    return await one_of(Attachment, Attachment.file_name == name)


async def stored_as(data: bytes) -> dict[str, Any]:
    """The columns of a file with these bytes, once they are kept."""

    async def chunks():
        yield data

    key = f"files/{uuid.uuid4().hex}"
    await get_storage().write(key, chunks())
    return {
        "storage_key": key,
        "sha256": hashlib.sha256(data).hexdigest(),
        "size_bytes": len(data),
    }


async def uploaded(like: dict[str, Any], data: bytes) -> uuid.UUID:
    """A file somebody adds by hand, with the name of another and beside it."""
    id = uuid.uuid4()
    same = ("workspace_id", "project_id", "level_rank", "file_name", "content_type", "purpose")
    row = {"id": id, **{name: like[name] for name in same}, **await stored_as(data)}
    async with SessionLocal() as session:
        await session.execute(insert(Attachment.__table__), [row])
        await session.commit()
    return id


def saying(id: uuid.UUID) -> list[Any]:
    """The body of a comment with a link that opens a file."""
    href = get_settings().public_base_url + address(id)
    return [{"type": "text", "text": "I say", "marks": [{"type": "link", "attrs": {"href": href}}]}]


async def files_told(
    make: Callable[[Path], Awaitable[tuple[dict, dict]]],
    folder: Path,
    file: str,
    cases: dict[str, tuple[list[Forged], str | None, set[tuple[str, str]]]],
) -> None:
    """``cases``: what is changed, what is said of the file, and what else is not the same."""
    wrong = {}
    for number, (name, (changes, code, others)) in enumerate(cases.items()):
        before = await put(changes)
        try:
            _, lines = await make(folder / str(number))
        finally:
            await put(before)
        told = {key: line["code"] for key, line in lines.items() if line["state"] == "altered"}
        said = told.pop(("attachment", file), None)
        if (said, set(told)) != (code, others):
            wrong[name] = {"file": said, "others": told}
    assert wrong == {}


async def test_a_file_of_an_issue_is_there_where_people_find_it(world, tmp_path):
    """The import noted whose it was: who opens the issue does not see that, but its files."""
    there = Jira()
    anna = there.user("anna", "Anna", "owner@example.com")
    there.group("staff", [anna])
    there.application("jira-software", "staff")
    project = there.project("APP", "App", lead=anna)
    there.permit(project, "BROWSE_PROJECTS", "group", "staff")
    one, two = (there.issue(project, name, by=anna, description="Text") for name in ("A", "B"))
    said = there.comment(one, "I say", by=anna)
    plan_ = there.attach(one, "plan.txt", b"the plan", by=anna)
    other_ = there.attach(two, "other.txt", b"another", by=anna)
    # A browser of old gave the folder too, which is no part of the name here.
    list_ = there.attach(two, "C:\\papers\\list.txt", b"a list", by=anna)
    path, files = there.write(tmp_path / "jira")
    ended = await batch.bring_in(job(world, path, attachments=files))

    a, b = await one_page(world, "A"), await one_page(world, "B")
    row_a, row_b = [await one_of(DatabaseRow, DatabaseRow.id == page["id"]) for page in (a, b)]
    database = await one_of(Database, Database.id == row_a["database_id"])
    plan, other = await one_file("plan.txt"), await one_file("other.txt")
    comment = await one_of(Comment, Comment.author_id == world.owner.id)
    again = await uploaded(plan, b"the plan")
    changed = await uploaded(plan, b"another plan")
    other_bytes = await stored_as(b"another plan")
    key = property_id("attachments")

    def holds(row: dict[str, Any], *ids: uuid.UUID) -> Forged:
        values = {name: value for name, value in row["values"].items() if name != key}
        return (
            DatabaseRow,
            row["id"],
            {"values": {**values, **({key: [*map(str, ids)]} if ids else {})}},
        )

    def without_field() -> Forged:
        properties = [
            {**one, "deleted_at": "2026-01-01T00:00:00+00:00"} if one["id"] == key else one
            for one in database["properties"]
        ]
        return Database, database["id"], {"properties": properties}

    assert row_a["values"][key] == [str(plan["id"])]
    files_of_b = [uuid.UUID(id) for id in row_b["values"][key]]
    assert other["id"] in files_of_b
    issue, next_, comment_ = ("issue", str(one)), ("issue", str(two)), ("issue_comment", str(said))
    in_text = [(Page, a["id"], rewritten(a["state"], linking(plan["id"])))]
    spoken = saying(plan["id"])
    cases = {
        "nothing": ([], None, set()),
        "taken off": ([holds(row_a)], "now.away", {issue}),
        "moved to another issue": (
            [holds(row_a), holds(row_b, *files_of_b, plan["id"])],
            "now.away",
            {issue, next_},
        ),
        "moved to the text of another issue": (
            [holds(row_a), (Page, b["id"], rewritten(b["state"], linking(plan["id"])))],
            "now.away",
            {issue, next_},
        ),
        "moved to the text of its issue": ([holds(row_a), *in_text], None, {issue}),
        "in the text too": (in_text, None, {issue}),
        "moved to a comment of its issue": (
            [holds(row_a), (Comment, comment["id"], {"body": spoken})],
            None,
            {issue, comment_},
        ),
        # The same bytes, and another file: by somebody else, on another day.
        "uploaded again by hand": ([holds(row_a, again)], "now.away", {issue}),
        "another content under its name": ([holds(row_a, changed)], "now.away", {issue}),
        "its bytes changed": ([(Attachment, plan["id"], other_bytes)], "now.file", set()),
        "in the trash": (
            [(Attachment, plan["id"], {"trashed_at": a["created_at"]})],
            "now.trashed",
            set(),
        ),
        "its issue is in the trash": (
            [(Page, a["id"], {"trashed_at": a["created_at"]})],
            "now.trashed",
            {issue, comment_},
        ),
        "a link to a file of the same name elsewhere": (
            [
                holds(row_a),
                (
                    Page,
                    a["id"],
                    rewritten(
                        a["state"],
                        lambda one: swapped(
                            linking(plan["id"])(one), "/api/v1/", "https://example.net/api/v1/"
                        ),
                    ),
                ),
            ],
            "now.away",
            {issue},
        ),
        "the field of the files is deleted": (
            [without_field()],
            "now.away",
            {("project", str(project)), *(("attachment", str(id)) for id in (other_, list_))},
        ),
        "a file more": ([holds(row_a, plan["id"], changed)], None, {issue}),
        "the file of another issue too": ([holds(row_a, plan["id"], other["id"])], None, {issue}),
    }

    async def make(folder: Path) -> tuple[dict, dict]:
        return await document(ended, path, folder, apart=files)

    await files_told(make, tmp_path, str(plan_), cases)


async def test_the_rest_of_a_long_comment_is_looked_for_where_it_was(world, tmp_path):
    """It is in several here. Those of an earlier import are not put beside a plan: where each
    part is has to be seen all the same."""
    wiki = FakeConfluence()
    wiki.user("anna", email="owner@example.com")
    dev, ops = (wiki.space(key, view=["user:anna"]) for key in ("DEV", "OPS"))
    page, _ = (wiki.page(dev, name, "<p>text</p>", by="anna") for name in ("A", "B"))
    wiki.page(ops, "C", "<p>text</p>", by="anna")
    long = wiki.comment(page, "<p>" + "many words " * 1500 + "</p>", by="anna")
    path = wiki.write(tmp_path / "wiki.zip")
    first = await batch.bring_in(job(world, path, places=("DEV",)))
    last = await batch.bring_in(job(world, path, places=("OPS", "DEV")))
    parts = await rows_of(select(Comment.id, Comment.thread_id).order_by(Comment.created_at))
    assert len(parts) == 2
    b, thread = await one_page(world, "B"), uuid.uuid4()
    like = await one_of(CommentThread, CommentThread.id == parts[0].thread_id)
    async with SessionLocal() as session:
        row = {**like, "id": thread, "target_id": b["id"]}
        await session.execute(insert(CommentThread.__table__), [row])
        await session.commit()
    for ended in (first, last):
        _, lines = await document(ended, path, tmp_path / f"before-{ended.import_id}")
        assert altered(lines) == []
    source = object_id(uuid.UUID(world.acme), await site_of(last), "comment", str(long))
    (rest,) = {one.id for one in parts} - {source}
    await put([(Comment, rest, {"thread_id": thread})])
    for ended in (first, last):
        _, lines = await document(ended, path, tmp_path / f"after-{ended.import_id}")
        assert altered(lines) == [("comment", "now.of")]


async def site_of(ended: batch.Ended) -> str:
    row = await one_of(AtlassianImport, AtlassianImport.id == ended.import_id)
    return row["site"] or ""


async def test_a_file_of_a_page_is_there_where_people_find_it(world, tmp_path):
    wiki = FakeConfluence()
    wiki.user("anna", email="owner@example.com")
    space = wiki.space("DEV", view=["user:anna"])
    one, two = (wiki.page(space, name, "<p>text</p>", by="anna") for name in ("A", "B"))
    said = wiki.comment(one, "<p>I say</p>", by="anna")
    plan_ = wiki.attach(one, "plan.txt", b"the first plan", by="anna")
    wiki.attach(one, "plan.txt", b"the plan", by="anna")
    wiki.attach(two, "papers/list.txt", b"a list", by="anna")
    path = wiki.write(tmp_path / "wiki.zip")
    ended = await batch.bring_in(job(world, path))

    a, b = await one_page(world, "A"), await one_page(world, "B")
    now, before = [
        await one_of(Attachment, Attachment.sha256 == hashlib.sha256(data).hexdigest())
        for data in (b"the plan", b"the first plan")
    ]
    comment = await one_of(Comment, Comment.author_id == world.owner.id)
    again = await uploaded(now, b"the plan")
    changed = await uploaded(now, b"another plan")
    other_bytes = await stored_as(b"another plan")

    def rewrite(page: dict[str, Any], *changes: Callable[[Any], Any]) -> Forged:
        def every(content: Any) -> Any:
            for change in changes:
                content = change(content)
            return content

        return Page, page["id"], rewritten(page["state"], every)

    page, next_, comment_ = ("page", str(one)), ("page", str(two)), ("comment", str(said))
    old = ("attachment", f"{plan_}@1")
    off, back = without(now["id"]), linking(before["id"])
    spoken = saying(now["id"])
    cases = {
        "nothing": ([], None, set()),
        "both taken off": ([rewrite(a, off)], "now.away", {page, old}),
        "taken off": ([rewrite(a, off, back)], "now.away", {page}),
        "its earlier version taken off": (
            [rewrite(a, off, linking(now["id"]))],
            None,
            {page, old},
        ),
        "moved to another page": (
            [rewrite(a, off, back), rewrite(b, linking(now["id"]))],
            "now.away",
            {page, next_},
        ),
        "in another place of its page": ([rewrite(a, off, back, linking(now["id"]))], None, {page}),
        "moved to a comment of its page": (
            [rewrite(a, off, back), (Comment, comment["id"], {"body": spoken})],
            None,
            {page, comment_},
        ),
        "uploaded again by hand": (
            [rewrite(a, off, back, linking(again))],
            "now.away",
            {page},
        ),
        "another content under its name": (
            [rewrite(a, off, back, linking(changed))],
            "now.away",
            {page},
        ),
        "its bytes changed": ([(Attachment, now["id"], other_bytes)], "now.file", set()),
        "in the trash": (
            [(Attachment, now["id"], {"trashed_at": a["created_at"]})],
            "now.trashed",
            set(),
        ),
        "its page is in the trash": (
            [(Page, a["id"], {"trashed_at": a["created_at"]})],
            "now.trashed",
            {page, ("version", f"{one}@current"), comment_, old},
        ),
    }

    async def make(folder: Path) -> tuple[dict, dict]:
        return await document(ended, path, folder)

    await files_told(make, tmp_path, str(plan_), cases)


async def rows_of(query: Any) -> list[Any]:
    async with SessionLocal() as session:
        return list(await session.execute(query))


# --- Many customers ---------------------------------------------------------


def batch_file(folder: Path, *names: str) -> Path:
    """A customer for each name, with a wiki of its own where every page says whose it is."""
    lines = ['integrator = "Studio Uno"', 'admin = "owner@example.com"', 'output = "out"']
    for name in names:
        wiki = FakeConfluence()
        wiki.user("anna", email="owner@example.com")
        wiki.user("mara", email=f"mara@{name}.example")
        wiki.group("staff", "anna", "mara")
        space = wiki.space("DOC", f"Papers of {name}", view=["group:staff"])
        for number in range(3):
            wiki.page(space, f"{name} {number}", f"<p>only {name}</p>", by="mara")
        wiki.write(folder / f"{name}.zip")
        (folder / f"{name}.csv").write_text(f"email,role\nmara@{name}.example,editor\n")
        lines += ["", "[[customer]]", f'name = "{name.title()}"', f'workspace = "{name}"']
        lines += [f'backups = ["{name}.zip"]', f'people = "{name}.csv"']
    path = folder / "customers.toml"
    path.write_text("\n".join(lines))
    return path


async def pages_by_workspace() -> dict[str, list[str]]:
    async with SessionLocal() as session:
        rows = await session.execute(
            select(Workspace.slug, Page.title)
            .join(Page, Page.workspace_id == Workspace.id)
            .where(Page.title.like("% _"))
            .order_by(Page.title)
        )
        found: dict[str, list[str]] = {}
        for slug, title in rows:
            found.setdefault(slug, []).append(title)
        return found


def three(name: str) -> list[str]:
    return [f"{name} {number}" for number in range(3)]


async def test_a_customer_that_fails_leaves_the_others_alone(world, tmp_path):
    path = batch_file(tmp_path, "alfa", "beta", "gamma")
    (tmp_path / "kept").mkdir()
    for name in ("alfa", "gamma"):
        # With the same date: another file is another backup.
        shutil.copy2(tmp_path / f"{name}.zip", tmp_path / "kept")
    (tmp_path / "beta.zip").write_bytes(b"not a backup")
    results = await batch.run_batch(batch.read_batch(path))
    assert [one.state for one in results] == ["done", "failed", "done"]
    assert await pages_by_workspace() == {"alfa": three("alfa"), "gamma": three("gamma")}
    shown = batch.table(results)
    assert "is not a ZIP archive" in shown
    for name in ("alfa", "gamma"):
        folder = tmp_path / "out" / name / name
        said = json.loads((folder / "parity.json").read_text("utf-8"))["document"]
        assert (said["integrator"], said["customer"]) == ("Studio Uno", name.title())
        assert (await verified(folder, "--backup", str(tmp_path / f"{name}.zip"))).returncode == 0
        # The invitation of who has no account, for the operator alone.
        links = tmp_path / "out" / name / "invitations.csv"
        assert f"mara@{name}.example," in links.read_text()
        assert links.stat().st_mode & 0o077 == 0

    # Mended, only that one is brought in: the others are not made twice.
    batch_file(tmp_path, "alfa", "beta", "gamma")
    for name in ("alfa", "gamma"):
        shutil.copy2(tmp_path / "kept" / f"{name}.zip", tmp_path)
    results = await batch.run_batch(batch.read_batch(path))
    assert [one.state for one in results] == ["done", "done", "done"]
    assert await imports() == ["done", "done", "done"]
    assert await pages_by_workspace() == {name: three(name) for name in ("alfa", "beta", "gamma")}


async def imports() -> list[AtlassianImportState]:
    async with SessionLocal() as session:
        return list(await session.scalars(select(AtlassianImport.state)))


async def test_a_batch_stopped_at_every_moment_goes_on_without_doubles(
    world, tmp_path, monkeypatch
):
    path = batch_file(tmp_path, "alfa", "beta")
    step, now = run.Run.step, {"left": 0, "written": False}

    @asynccontextmanager
    async def stopping(self, *args, **kwargs):
        """One transaction a run: then it ends as with Ctrl-C, by turns before the next one
        and with it half written."""
        if now["left"] == 0 and not now["written"]:
            raise asyncio.CancelledError
        async with step(self, *args, **kwargs) as one:
            yield one
            if now["left"] == 0:
                raise asyncio.CancelledError
        now["left"] -= 1

    monkeypatch.setattr(run.Run, "step", stopping)
    stops = 0
    for turn in range(200):
        now.update(left=1, written=turn % 2 == 1)
        try:
            results = await batch.run_batch(batch.read_batch(path))
            break
        except asyncio.CancelledError:
            stops += 1
    assert stops > 5
    assert [one.state for one in results] == ["done", "done"]
    assert await imports() == ["done", "done"]
    assert await pages_by_workspace() == {"alfa": three("alfa"), "beta": three("beta")}
    for name in ("alfa", "beta"):
        said = json.loads((tmp_path / "out" / name / name / "parity.json").read_text("utf-8"))
        assert all("altered" not in kind for kind in said["document"]["totals"].values())
        assert said["document"]["totals"]["page"] == {"source": 3, "same": 3}
    async with SessionLocal() as session:
        made = select(func.count()).where(Workspace.slug.in_(("alfa", "beta")))
        assert await session.scalar(made) == 2
        sent = select(func.count()).where(Invite.email.like("mara@%"))
        assert await session.scalar(sent) == 2


def test_the_file_of_a_batch_is_checked_whole(tmp_path):
    path = batch_file(tmp_path, "alfa", "beta")
    good = path.read_text()
    for wrong, why in (
        (good.replace('workspace = "beta"', 'workspace = "alfa"'), "same workspace"),
        (good.replace('admin = "owner@example.com"', ""), "admin is missing"),
        (good.replace('workspace = "beta"', 'workspace = "../beta"'), "an address"),
        (good + '\nspaces = ["A"]', "spaces is not something"),
        (good + '\ntimezone = "Rome"', "time zone"),
        (good.replace("[[customer]]", "[[customers]]"), "customers"),
        ("integrator =", "customers.toml"),
    ):
        path.write_text(wrong)
        with pytest.raises(batch.Refused, match=why):
            batch.read_batch(path)
    path.write_text(good.replace('"beta.zip"', '"alfa.zip"'))
    assert batch.read_batch(path).warnings == ("alfa.zip is given to 2 customers",)


def test_the_people_of_a_customer_are_checked_whole(tmp_path):
    path = tmp_path / "people.csv"
    path.write_text("email,role,username\nA@example.com,viewer,Anna\nb@example.com,,\n")
    first, second = batch.read_people(path)
    assert (first.email, first.role, first.username) == ("a@example.com", "viewer", "anna")
    assert (second.role, second.username) == ("editor", None)
    for wrong in ("name\nx\n", "email,role\na@example.com,owner\n", "email\nnobody\n"):
        path.write_text(wrong)
        with pytest.raises(batch.Refused):
            batch.read_people(path)


# --- The words --------------------------------------------------------------


def codes() -> dict[str, str]:
    """Every code the readers, the converter and the writers may say, and where: read from the
    source, so that a new one cannot be forgotten."""
    root = Path(run.__file__).parent
    files = [*root.glob("confluence/*.py"), *root.glob("jira/*.py"), *root.glob("text/*.py")]
    files += [root / f"{name}.py" for name in _SAYING]
    found: dict[str, str] = {}
    for file in files:
        for node in ast.walk(ast.parse(file.read_text("utf-8"))):
            where = f"{file.name}:{getattr(node, 'lineno', 0)}"
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if CODE.fullmatch(node.value) and node.value not in NOT_CODES:
                    found.setdefault(node.value, where)
            elif isinstance(node, ast.JoinedStr):
                text = "".join(
                    str(part.value) if isinstance(part, ast.Constant) else "*"
                    for part in node.values
                )
                pieces = re.fullmatch(r"[a-z_]+\.[a-z_]*\*[a-z_]*|\*\.[a-z_]{5,}", text)
                if pieces and text not in NOT_CODES:
                    found.setdefault(text, where)
            elif isinstance(node, ast.Call) and getattr(node.func, "attr", "") in ("lose", "count"):
                said = node.args[0] if node.args else None
                if isinstance(said, ast.Constant) and re.fullmatch("[a-z_]+", str(said.value)):
                    found.setdefault(said.value, where)
    return found


_SAYING = ("access", "analysis_jira", "common", "parity", "people", "places", "run")
CODE = re.compile(r"[a-z_]+\.[a-z_]*[a-z]")
# Written like one, and something else: files, settings of the products, errors of the API.
NOT_CODES = {
    "parity.json", "parity.html", "check_parity.py", "activeobjects.xml",
    "entities.xml", "draw.io", "vb.net", "google.com", "class.name",
    "field.name", "field.value", "vars.permission", "jira.version", "jira.baseurl",
    "page.purge", "project.purge", "space.key", "label.name", "unknown.*",
}  # fmt: skip
# What the codes made of two pieces may be.
PIECES = {
    "dates.timezone_*": ("dates.timezone_guessed", "dates.timezone_unknown"),
    "attachment.*": ("attachment.draft", "attachment.trash", "attachment.unknown_status"),
    "comment.*": ("comment.draft", "comment.trash", "comment.unknown_status"),
    "script.*": ("script.workflow", "script.settings"),
    "workflow.*": (
        "workflow.no_action", "workflow.no_status", "workflow.no_target",
        "workflow.browse_unplaced", "workflow.browse_by_status", "workflow.browse_unknown",
    ),
    "transition.*_left_out": (
        "transition.condition_left_out", "transition.validator_left_out",
        "transition.function_left_out",
    ),
    "now.*": ("now.title", "now.at", "now.parent", "now.of", "now.number", "now.away"),
    "macro.*": ("macro.changed", "macro.missing", "macro.unknown"),
    "*.unknown_holder": ("comment.unknown_holder", "worklog.unknown_holder"),
}  # fmt: skip


def test_every_code_has_words_in_both_languages():
    said = codes()
    assert len(said) > 150
    unknown = {code for code in said if "*" in code} - PIECES.keys()
    assert unknown == set(), {code: said[code] for code in unknown}
    whole = {code: where for code, where in said.items() if "*" not in code}
    whole |= {code: said.get(pieces, "") for pieces, all_ in PIECES.items() for code in all_}
    silent = {
        code: where
        for code, where in whole.items()
        if not code.startswith("atlassian_import.") and not report_words.has_words(code)
    }
    assert silent == {}
    for texts in (report_words._TEXTS, report_words._KINDS, report_words._CODES):
        for name, (english, italian) in texts.items():
            assert all((english, italian)), name
            assert not re.search("[\u2013\u2014]", english + italian), name
            fields = [set(re.findall(r"{(\w+)}", text)) for text in (english, italian)]
            assert fields[0] == fields[1], name


@pytest.mark.parametrize("state", ["open", "closed", "draft", "deleted", "deleted, closed"])
async def test_a_title_kept_from_some_is_no_lost_word_and_is_not_told(world, tmp_path, state):
    """Of a page that a text names, be it there or not: neither format of Confluence has the
    title among the words of who wrote it."""
    wiki = FakeConfluence()
    wiki.user("anna", name="Anna Rossi", email="owner@example.com")
    wiki.user("bruno", name="Bruno Blu", email="editor@example.com")
    dev = wiki.space("DEV", "Development", view=["user:anna", "user:bruno"])
    status = state.partition(",")[0]
    status = status if status in ("draft", "deleted") else "current"
    named = wiki.page(dev, "Quiet Takeover", "<p>hush</p>", by="anna", status=status)
    if "closed" in state:
        wiki.restrict(named, "view", "user:anna")
    link = '<ac:link><ri:page ri:content-title="Quiet Takeover" /></ac:link>'
    said = f"<h2>{link}</h2><p>see {link} there</p>"
    said += '<ac:structured-macro ac:name="include"><ac:parameter ac:name="">Quiet Takeover'
    said += "</ac:parameter></ac:structured-macro>"
    for title, body in (("New", said), ("Typed", "<p>as we say</p>")):
        page = wiki.page(dev, title, body, by="anna")
        wiki.comment(page, f"<p>of {link}</p>", by="anna")
        wiki.edit(page, f"<p>again</p>{body}", by="anna")
    old = "see [Quiet Takeover] and [DEV:Quiet Takeover#part] or [TODO] and [us|Quiet Takeover]"
    wiki.page(dev, "Old", old, by="anna", wiki=True)
    path = wiki.write(tmp_path / "wiki.zip")
    ended = await batch.bring_in(job(world, path))
    said, lines = await document(ended, path, tmp_path / "doc")
    assert altered(lines) == []
    assert said["words"]["lost"] == 0
    assert "takeover" not in all_of(tmp_path / "doc").casefold()
    assert (await verified(tmp_path / "doc")).returncode == 0
