"""What a backup holds and what an import would make of it, said before importing anything.

It runs where the backup is, on the machine of who owns it: no database, no network, no account,
and nothing leaves it. The answer is not an opinion of this module. What becomes of each
element is asked to the same functions the import writes with (``confluence.plan``,
``jira.plan``), given an invented workspace, so that what is announced is what happens: every
page is really converted, unless there are too many for the time given, and then the macros of
the others are looked up in the table the converter reads (``text.macros``).

What this module adds is what nobody can plan from a text: who will read less, what needs a
person, how long it takes and how much it weighs, and what the source costs today. Titles of
pages and words of theirs never go in the answer; ids and counts do.
"""

import heapq
import logging
import multiprocessing
import os
import pickle
import time
import traceback
import uuid
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from importlib.metadata import version
from itertools import batched, islice
from pathlib import Path
from typing import Any

# The pages before the rest: another process starts from this module, and they import each other.
from syna import pages as _pages_first  # noqa: F401
from syna.atlassian_import import service
from syna.atlassian_import.confluence import plan as confluence_plan
from syna.atlassian_import.model import (
    Backup,
    ConfluenceBackup,
    Holder,
    HolderKind,
    Lost,
    Space,
)
from syna.atlassian_import.models import Product
from syna.atlassian_import.people import People, address, barred, entrance_of, status_assumed
from syna.atlassian_import.prices import cost
from syna.atlassian_import.report_words import left_out
from syna.atlassian_import.rows import FilePlan
from syna.atlassian_import.service import Place
from syna.atlassian_import.text import macros

log = logging.getLogger(__name__)

FORMAT = "syna-atlassian-analysis/1"
# The workspace a backup is imagined into: any one gives the same outcomes.
NOWHERE = uuid.UUID("5b1c2d9e-7a40-4a0e-9f0e-3f6a5f0f7c11")

# --- What an import takes ---------------------------------------------------

# Imports of 800 invented pages of 400 words and of 2,000 issues of 120, with versions, comments,
# files and changes, on a machine that had other work: each figure is a bit above what it took.
MEASURED_ON = "4 vCPU, PostgreSQL 17, 2026-12-31"
SECONDS_AT_LEAST = 10.0
SECONDS_EACH: Mapping[str, float] = {
    "page": 0.003, "version": 0.007, "comment": 0.002, "attachment": 0.003,
    "issue": 0.006, "issue_comment": 0.001, "change": 0.001, "worklog": 0.001,
}  # fmt: skip
BYTES_PER_SECOND = 60 * 2**20
# Beside its text, with its indexes.
DATABASE_EACH: Mapping[str, int] = {"issue": 6000, "change": 500}
DATABASE_PER_ELEMENT = 1500
# A page is in the database as what people write in, as what is searched and as what is read.
PAGE_WEIGHT = 3


# --- What is announced ------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Foreseen:
    """What an import would say of one element, in the words of its report."""

    kind: str
    source_id: str
    # "same" | "changed" | "missing"
    state: str
    code: str | None = None
    place: str | None = None
    detail: Mapping[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class Tally:
    """The counts of some elements. It crosses processes and is added to others."""

    kinds: Counter = field(default_factory=Counter)
    reasons: Counter = field(default_factory=Counter)
    macros: Counter = field(default_factory=Counter)
    # The pages and issues that would open for nobody, by id: who runs the source can still give
    # them a reader before the import.
    nobody: list[str] = field(default_factory=list)
    # What the texts take in the database.
    text_bytes: int = 0
    converted: int = 0
    # Every element with its state, only when asked: to compare with what an import did.
    each: list[Foreseen] | None = None

    def add(self, one: Foreseen) -> None:
        self.kinds[one.kind, one.state] += 1
        if one.code is not None:
            self.reasons[one.kind, one.state, one.code] += 1
        if one.code == "access.nobody" and one.kind in ("page", "issue"):
            self.nobody.append(one.source_id)
        if one.kind == "macro" and "name" in one.detail:
            self.macros[str(one.detail["name"]).lower(), one.state] += 1
        if self.each is not None:
            self.each.append(one)

    def merge(self, other: "Tally") -> None:
        self.kinds.update(other.kinds)
        self.reasons.update(other.reasons)
        self.macros.update(other.macros)
        self.nobody += other.nobody
        self.text_bytes += other.text_bytes
        self.converted += other.converted
        if self.each is not None:
            self.each += other.each or []


def state_of(outcome: Any) -> str:
    """Of an outcome of a plan, whose code says why it is not the same."""
    if outcome.missing:
        return "missing"
    return "same" if outcome.code is None else "changed"


# --- Some processes, each with the backup open ------------------------------


@dataclass(frozen=True, slots=True)
class Work:
    """What is done with each item of a backup: ``start`` once in a process, with the backup,
    ``do`` for each batch with what it gave. Both are functions of a module."""

    start: Callable[..., Any]
    arguments: tuple[Any, ...]
    do: Callable[[Any, list[Any], bool], Tally]


_ready: tuple[Work, Any] | None = None


def _start(where: Place, given: Path) -> None:
    from syna.atlassian_import.run import end_with_parent

    global _ready
    end_with_parent()
    # Written a moment ago by the process that started this one, in a folder of its own.
    work: Work = pickle.loads(given.read_bytes())
    _ready = work, work.start(where.open(), *work.arguments)


def _do(batch: list[Any], each: bool) -> Tally:
    assert _ready is not None
    work, state = _ready
    return work.do(state, batch, each)


# Of a place with many texts, how many times it is gone through: time may run out.
_PASSES = 8
_MANY = 2000


def spread[T](places: Iterable[tuple[int, Callable[[], Iterator[T]]]]) -> Iterator[T]:
    """The items of all the places, in an order that has some of everywhere wherever it stops:
    the same share of each place, and in a place not only what comes first. ``places``: how many
    items each has, and how to go through them again."""

    def passes(size: int, again: Callable[[], Iterator[T]]) -> Iterator[T]:
        times = _PASSES if size > _MANY else 1
        for first in range(times):
            yield from islice(again(), first, None, times)

    waiting = [
        (0.0, n, 0, size, passes(size, again)) for n, (size, again) in enumerate(places) if size
    ]
    heapq.heapify(waiting)
    while waiting:
        _, n, taken, size, items = waiting[0]
        for item in islice(items, 1):
            yield item
            heapq.heapreplace(waiting, ((taken + 1) / size, n, taken + 1, size, items))
            break
        else:
            heapq.heappop(waiting)


# Items of one task: enough that starting it costs nothing beside it.
_TASK = 50


def convert(
    where: Place,
    backup: Backup,
    work: Work,
    items: Iterator[Any],
    count: int,
    tally: Tally,
    options: "Options",
    notify: Callable[[str], None],
) -> list[Any]:
    """Do the work on every item, for as long as the options give. Returns those left."""
    until = time.monotonic() + options.minutes * 60
    tasks = batched(items, _TASK)
    processes = options.processes or max(1, min(8, (os.cpu_count() or 2) - 1))
    if count <= _TASK * 4 or processes == 1:
        state = work.start(backup, *work.arguments)
        for batch in tasks:
            tally.merge(work.do(state, list(batch), options.each))
            if time.monotonic() > until:
                break
        return [item for batch in tasks for item in batch]
    # Through a file: what is given to a process by hand is waited for until it has started, and
    # the plans of a large Jira are not small.
    given = where.index.with_name(f"{where.index.name}.work")
    given.write_bytes(pickle.dumps(work))
    # Not a copy of this process: the index of the backup is opened again by each.
    pool = ProcessPoolExecutor(
        processes,
        mp_context=multiprocessing.get_context("spawn"),
        initializer=_start,
        initargs=(where, given),
    )
    with pool:
        ahead = [
            pool.submit(_do, list(batch), options.each)
            for _, batch in zip(range(processes * 2), tasks, strict=False)
        ]
        said = 0
        while ahead:
            tally.merge(ahead.pop(0).result())
            if tally.converted - said >= 2000:
                said = tally.converted
                notify(f"{said} of {count} converted")
            if time.monotonic() < until and (batch := next(tasks, None)) is not None:
                ahead.append(pool.submit(_do, list(batch), options.each))
    return [item for batch in tasks for item in batch]


# --- The analysis -----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Options:
    # People who pay for a licence, when somebody says it.
    users: int | None = None
    # What is really paid in a year, when it is not the list price.
    yearly: float | None = None
    currency: str = "USD"
    # What Syna would cost in a year (a server, a support contract), when somebody knows.
    syna_yearly: float | None = None
    # Minutes given to converting pages: past them the others are only read.
    minutes: float = 10
    processes: int | None = None
    # Keep what is foreseen of each element, to compare it with an import.
    each: bool = False
    # What only who runs the source knows of how to read it: ``service.checked_reading``.
    reading: Mapping[str, Any] = field(default_factory=dict)
    # The accounts of a workspace by their address, where there is one to look at; None: as if
    # everybody with an address had one.
    accounts: Mapping[str, uuid.UUID] | None = None


@dataclass(slots=True)
class Analysis:
    found: dict[str, Any]
    each: list[Foreseen] = field(default_factory=list)


def analyse(
    path: Path,
    index: Path,
    files: Path | None = None,
    options: Options | None = None,
    *,
    notify: Callable[[str], None] = lambda _: None,
) -> Analysis:
    """Read a backup and say what is in it. ``index``: a folder for the index of the backup,
    about as large as its XML, which the caller removes."""
    options = options or Options()
    begun = time.monotonic()
    index.mkdir(parents=True, exist_ok=True)
    product = service.product_of(path, index)
    where = service.Place(product, path, index / "index", service.limits(), files, options.reading)
    notify("Reading the backup")
    backup = where.open()
    try:
        tally = Tally(each=[] if options.each else None)
        found = _become(backup, where, tally, options, notify)
        lost = list(backup.lost())
        found = {
            "format": FORMAT,
            "made_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "version": version("syna"),
            "source": {
                "product": product.value,
                "product_version": backup.product_version,
                "scope": backup.scope,
                "site": backup.base_url,
                "taken_at": backup.created_at.isoformat() if backup.created_at else None,
                "file": path.name,
                "size": _size(path),
            },
            "left_out": left_out(lost),
            **found,
        }
        found["attention"] = [*_of_the_backup(lost), *_attention(found)]
        found["time"] = _time(found)
        found["cost"] = cost(
            product.value,
            users=options.users,
            counted=found["people"]["active"] - found["people"]["without_access"],
            yearly=options.yearly,
            currency=options.currency,
            syna_yearly=options.syna_yearly,
        )
        found["read"]["seconds"] = round(time.monotonic() - begun, 1)
        return Analysis(found, tally.each or [])
    finally:
        backup.close()


def forecast(
    where: Place,
    backup: Backup,
    accounts: Mapping[str, uuid.UUID],
    *,
    minutes: float = 5,
    processes: int | None = 1,
) -> dict[str, Any]:
    """What an import of all of it would change and leave out, for who is about to start one: the
    same figures as :func:`analyse`, with the accounts of the workspace as they are
    (:func:`people.accounts_by_address`). ``converted`` of ``texts``: how many were really
    converted in the time given; of the others only what is on them is counted."""
    options = Options(accounts=accounts, minutes=minutes, processes=processes)
    found = _become(backup, where, Tally(), options, lambda _: None)
    return {
        "reasons": found["reasons"],
        "attention": [*_of_the_backup(list(backup.lost())), *_attention(found)],
        **found["read"],
    }


# What the review of an import says of each space and project, with its own words.
_OF_PLACES = frozenset({"access.nobody", "access.untold"})


def losses(where: Place, backup: Backup, accounts: Mapping[str, uuid.UUID]) -> dict[str, Any]:
    """What does not come across as it was, for the review of an import. ``losses``: what the
    reader of the backup did not carry and what the import would then lose, once for each reason.
    ``looked_at``: None when that is of every page or issue; else of how many (``converted``) of
    how many (``texts``), taken from all the spaces or projects, since time ran out."""
    looked_at = None
    found = {one["code"]: one for one in left_out(backup.lost())}
    try:
        whole = forecast(where, backup, accounts)
        said = whole["reasons"]
        if whole["converted"] < whole["texts"]:
            looked_at = {"converted": whole["converted"], "texts": whole["texts"]}
    except Exception as exc:
        # The review is still there to choose what to bring in.
        frames = "".join(traceback.format_tb(exc.__traceback__))
        log.error("No forecast of a backup: %s\n%s", type(exc).__name__, frames)
        said = [{"code": "forecast.failed", "state": "missing", "count": 1}]
    ahead: dict[str, dict[str, Any]] = {}
    for one in said:
        code = one["code"]
        if code is None or code in found or code in _OF_PLACES:
            continue
        # Missing comes before changed: that is what a reason with both is.
        mine = ahead.setdefault(code, {"code": code, "state": one["state"], "count": 0})
        mine["count"] += one["count"]
    listed = sorted([*found.values(), *ahead.values()], key=lambda one: -one["count"])
    return {"losses": listed, "looked_at": looked_at}


def _become(
    backup: Backup,
    where: Place,
    tally: Tally,
    options: Options,
    notify: Callable[[str], None],
) -> dict[str, Any]:
    """What becomes of everything in a backup."""
    if where.product is Product.CONFLUENCE:
        found = _confluence(backup, where, tally, options, notify)  # type: ignore[arg-type]
    else:
        from syna.atlassian_import.analysis_jira import jira

        found = jira(backup, where, tally, options, notify)  # type: ignore[arg-type]
    return {
        "people": _people(backup),
        # Whether the backup does not say who had left.
        "unsaid": status_assumed(backup),
        "elements": _elements(tally),
        "reasons": _reasons(tally),
        # Never by title: what nobody reads is not named to who runs this.
        "nobody": {"count": len(tally.nobody), "ids": tally.nobody[:_LISTED]},
        **found,
    }


def _size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    return sum(one.stat().st_size for one in path.rglob("*") if one.is_file())


def _people(backup: Backup) -> dict[str, int]:
    active = inactive = without = 0
    addresses: Counter = Counter()
    for person in backup.people():
        if not person.active:
            inactive += 1
            continue
        active += 1
        email = (person.email or "").strip().lower()
        if "@" in email:
            addresses[email] += 1
        else:
            without += 1
    people = People(
        backup.people(),
        backup.groups(),
        {},
        {},
        entrance=entrance_of(backup),
        barred=barred(backup),
    )
    groups = Counter(group.known for group in backup.groups())
    return {
        "active": active,
        "inactive": inactive,
        "without_address": without,
        # Active, and not let in by the product: they read nothing there, and pay no licence.
        "without_access": active - sum(one.active for one in map(people.person, people.entering)),
        "same_address": sum(count for count in addresses.values() if count > 1),
        "groups": groups.total(),
        "groups_unknown": groups[False],
    }


# fmt: off
_KINDS = [
    "space", "page", "version", "comment", "attachment", "label", "link", "macro", "restriction",
    "template", "project", "issue", "field", "issue_comment", "worklog", "change", "issue_link",
    "transition", "sprint", "board", "filter", "automation_rule", "script", "person", "group",
]
# fmt: on


def _rank(kind: str) -> tuple[int, str]:
    return (_KINDS.index(kind) if kind in _KINDS else len(_KINDS), kind)


def _elements(tally: Tally) -> list[dict[str, Any]]:
    kinds: dict[str, dict[str, Any]] = defaultdict(lambda: {"same": 0, "changed": 0, "missing": 0})
    for (kind, state), count in tally.kinds.items():
        kinds[kind][state] += count
    return [{"kind": kind, **kinds[kind]} for kind in sorted(kinds, key=_rank)]


def _reasons(tally: Tally) -> list[dict[str, Any]]:
    # What is missing before what is in another form, the most first.
    found = sorted(
        tally.reasons.items(), key=lambda item: (item[0][1] != "missing", -item[1], item[0])
    )
    return [
        {"kind": kind, "state": state, "code": code, "count": count}
        for (kind, state, code), count in found
    ]


# Ids listed one by one: past them, what is wrong is not one page.
_LISTED = 1000


@dataclass(slots=True)
class Weight:
    """What the files of a backup weigh, and what all of it takes once it is here."""

    files: int = 0

    def add(self, size: int | None, present: bool) -> None:
        if present:
            self.files += size or 0

    def disk(self, where: Place, tally: Tally) -> dict[str, int]:
        database = tally.text_bytes + sum(
            count * DATABASE_EACH.get(kind, DATABASE_PER_ELEMENT)
            for (kind, state), count in tally.kinds.items()
            if state != "missing"
        )
        work = sum(one.stat().st_size for one in where.index.rglob("*") if one.is_file())
        return {
            "files": self.files,
            "database": database,
            # What the import needs besides, while it works.
            "work": work,
            "total": self.files + database,
        }


# --- Confluence -------------------------------------------------------------


def imagined(backup: Backup, there: Mapping[str, uuid.UUID] | None = None) -> dict[str, Any]:
    """An account for each person whose address tells who they are, for the context of a plan:
    who is in the workspace is not in a backup, and an import is prepared by inviting them.
    ``there``: the accounts of a workspace, when there is one to ask."""
    active = [person for person in backup.people() if person.active]
    shared = Counter(address(person.email) for person in active)
    accounts = {
        email: uuid.uuid5(NOWHERE, email) if there is None else there[email]
        for email, people in shared.items()
        if email is not None and people == 1 and (there is None or email in there)
    }
    authors = {
        person.key: accounts[email]
        for person in active
        if (email := address(person.email)) in accounts
    }
    return {"by_address": accounts, "authors": authors}


def _wiki(
    backup: ConfluenceBackup,
    places: tuple[str, ...],
    accounts: Mapping[str, uuid.UUID] | None,
) -> confluence_plan.Wiki:
    from syna.config import get_settings

    context = confluence_plan.Context(
        workspace_id=NOWHERE,
        site=backup.base_url or "nowhere",
        levels=dict.fromkeys(places, 0),
        **imagined(backup, accounts),
        # As if everybody were invited: who had left is for an admin to say (``unsaid`` below).
        people_active=True,
        max_file_bytes=get_settings().atlassian_import_max_attachment_mb * 2**20,
    )
    return confluence_plan.Wiki(backup, context)


def file_foreseen(file: FilePlan, place: str) -> Foreseen:
    """As ``common.write_files`` says of a file it wrote."""
    return Foreseen("attachment", file.source_id, "same", None, place)


def not_planned(kind: str, id: str, place: str, exc: Exception) -> Foreseen:
    """Of what stops its own plan: the rest is told all the same, so that who decides can leave
    out the space or the project it is in."""
    where = "".join(traceback.format_tb(exc.__traceback__))
    log.error("The %s %s has no plan: %s\n%s", kind, id, type(exc).__name__, where)
    return Foreseen(kind, id, "missing", "plan.failed", place)


def _pages(wiki: confluence_plan.Wiki, pages: list[tuple[str, str]], each: bool) -> Tally:
    """What becomes of these pages, each with the id of its space, and of all that is on them."""
    tally = Tally(each=[] if each else None)
    for place, content_id in pages:
        try:
            plan = confluence_plan.plan(wiki, content_id)
        except Exception as exc:
            tally.add(not_planned("page", content_id, place, exc))
            tally.converted += 1
            continue
        # As in a report: of an element, the last thing said.
        said = {
            (one.kind, one.source_id): Foreseen(
                one.kind, one.source_id, state_of(one), one.code, place, one.detail
            )
            for one in plan.outcomes
        }
        # What the writer adds once it wrote.
        for file in plan.files:
            one = file_foreseen(file, place)
            said[one.kind, one.source_id] = one
        content = wiki.backup.content(content_id)
        above = content.parent_id if content is not None and plan.page else None
        if above is not None and not wiki.comes(wiki.backup.content(above)):
            one = Foreseen("page", content_id, "changed", "page.parent_changed", place)
            said[one.kind, one.source_id] = one
        for one in said.values():
            tally.add(one)
        tally.converted += 1
        tally.text_bytes += sum(len(one["state"]) for one in plan.revisions)
        if plan.page:
            # What it is now is one of those already.
            tally.text_bytes += (PAGE_WEIGHT - 1) * len(plan.page.get("state") or b"")
    return tally


def _confluence(
    backup: ConfluenceBackup,
    where: Place,
    tally: Tally,
    options: Options,
    notify: Callable[[str], None],
) -> dict[str, Any]:
    # As if every space were chosen.
    spaces = list(backup.spaces())
    places = tuple(space.id for space in spaces)
    wiki = _wiki(backup, places, options.accounts)
    weight, listed, restricted = Weight(), [], 0
    for space in spaces:
        tally.add(_space(wiki, space))
        pages = 0
        for content in backup.contents(space.id):
            pages += 1
            restricted += any(one.mode == "view" for one in content.restrictions)
            for current in backup.attachments(content.id):
                for one in (current, *backup.attachment_versions(current.id)):
                    weight.add(one.size, one.present)
        listed.append(
            {
                "id": space.id,
                # A personal space has the name of a person: it is counted and not named.
                "key": None if space.personal else space.key,
                "name": None if space.personal else space.name,
                "personal": space.personal,
                "archived": space.archived,
                "elements": pages,
            }
        )
    texts = sum(one["elements"] for one in listed)

    def pages_of(place: str) -> Iterator[tuple[str, str]]:
        return ((place, content.id) for content in backup.contents(place))

    left = convert(
        where,
        backup,
        Work(_wiki, (places, options.accounts), _pages),
        spread((one["elements"], partial(pages_of, one["id"])) for one in listed),
        texts,
        tally,
        options,
        notify,
    )
    for place, content_id in left:
        _only_read(backup, place, content_id, tally)
    for one in _templates(wiki):
        tally.add(one)
    return {
        "places": {
            "count": len(listed),
            "personal": sum(one["personal"] for one in listed),
            "archived": sum(one["archived"] for one in listed),
            "list": listed,
        },
        "macros": _macros(tally),
        "readers": {
            "restricted": restricted,
            "everybody": sum(wiki.access(space.id).viewers.everyone for space in spaces),
            "fewer": _fewer(wiki, spaces, tally),
        },
        "disk": weight.disk(where, tally),
        "read": {"texts": texts, "converted": tally.converted},
    }


def _space(wiki: confluence_plan.Wiki, space: Space) -> Foreseen:
    if not wiki.anybody(wiki.access(space.id).viewers, space.id):
        code = "access.untold" if wiki.untold(space.id) else "access.nobody"
        return Foreseen("space", space.id, "missing", code, space.id)
    if space.description is not None and space.description.text.strip():
        return Foreseen("space", space.id, "changed", "space.description_left_out", space.id)
    return Foreseen("space", space.id, "same", None, space.id)


def _templates(wiki: confluence_plan.Wiki) -> Iterator[Foreseen]:
    """Each goes in its space; one of the whole site, in a space everybody reads."""
    open_ = [id for id in wiki.spaces if wiki.anybody(wiki.access(id).viewers, id)]
    shared = [id for id in open_ if wiki.access(id).viewers.everyone]
    for template in wiki.backup.templates():
        place, code = template.space_id, "template.no_space"
        if place is None:
            place = min(shared, key=lambda id: (len(id), id), default=None)
            code = "template.global"
        if place not in open_:
            yield Foreseen("template", template.id, "missing", code, place)
        elif confluence_plan.plan_template(wiki, place, template)[1]:
            yield Foreseen("template", template.id, "changed", "template.text_changed", place)
        else:
            yield Foreseen("template", template.id, "same", None, place)


def _only_read(backup: ConfluenceBackup, place: str, content_id: str, tally: Tally) -> None:
    """A page there was no time to convert: its macros by the table, the rest as if it all went
    well. The page of the analysis says how many these are."""

    def say(kind: str, id: str, state: str = "same", **detail: Any) -> None:
        tally.add(Foreseen(kind, id, state, None, place, detail))

    body = backup.body(content_id)
    states = [
        (use.name, macros.outcome(use.name, body=use.body))
        for use in (macros.macros_in(body) if body else ())
    ]
    say("page", content_id, "same" if all(s == "same" for _, s in states) else "changed")
    for number, (name, state) in enumerate(states):
        say("macro", f"{content_id}:{number}", state, name=name)
    for one in backup.versions(content_id):
        say("version", one.id)
    for one in backup.comments(content_id):
        say("comment", one.id)
    for one in backup.attachments(content_id):
        say("attachment", one.id, "same" if one.present else "missing")
    # A stored text weighs more than its source.
    tally.text_bytes += 2 * PAGE_WEIGHT * len(body.text) if body else 0


def _macros(tally: Tally) -> list[dict[str, Any]]:
    names: dict[str, dict[str, int]] = defaultdict(dict)
    for (name, state), count in tally.macros.items():
        names[name][state] = count
    found = []
    for name, states in names.items():
        macro = macros.known(name)
        found.append(
            {
                "name": macros.title(name),
                "macro": name,
                "app": macro.app if macro else None,
                "known": macro is not None,
                **{state: states.get(state, 0) for state in ("same", "changed", "missing")},
            }
        )
    return sorted(
        found, key=lambda one: (-one["missing"], -one["changed"], -one["same"], one["macro"])
    )


def _fewer(wiki: confluence_plan.Wiki, spaces: Iterable[Any], tally: Tally) -> list[dict[str, Any]]:
    """Who will read less than today, and why. Nobody ever reads more."""
    active = [person for person in wiki.backup.people() if person.active]
    nobody = tally.reasons["page", "missing", "access.nobody"]
    counts = [
        ("readers.no_address", sum(wiki.people.address(p.key) is None for p in active), None),
        ("readers.anonymous", None, sum(_open_to_anyone(space.grants) for space in spaces)),
        ("readers.group_unknown", None, sum(not group.known for group in wiki.backup.groups())),
        ("readers.nobody", None, nobody),
        (
            "readers.group_later",
            None,
            tally.reasons["restriction", "changed", "restriction.group_as_people"],
        ),
    ]
    return [
        {"code": code, "people": people, "items": items}
        for code, people, items in counts
        if people or items
    ]


def _open_to_anyone(grants: Iterable[Any]) -> bool:
    anyone = Holder(HolderKind.ANONYMOUS)
    return any(grant.permission == "VIEWSPACE" and grant.holder == anyone for grant in grants)


# --- What needs a person, and how long it takes -----------------------------


def _of_the_backup(lost: Iterable[Lost]) -> Iterator[dict[str, Any]]:
    """What another backup, or another way to read this one, would settle."""
    cut_off = nested = unplaced = unread = 0
    zone = None
    for one in lost:
        if one.code == "space.parents_missing" and not one.detail.get("readable", True):
            cut_off += one.detail["pages_with_those_below"]
        elif one.code == "group.nested_unknown":
            nested += one.detail.get("count", 1)
        elif one.code == "restriction.unknown_page":
            unplaced += one.detail.get("count", 1)
        elif one.code == "table.not_read" and one.detail.get("app") == "Automation for Jira":
            unread += 1
        elif one.code in _ZONES:
            zone = one.detail.get("timezone") or one.detail.get("zone") or "?"
    # First: it is the one thing by which somebody may read more than they did.
    if unplaced:
        yield {"code": "restriction_unknown", "count": unplaced}
    if cut_off:
        yield {"code": "parents_missing", "count": cut_off}
    if zone is not None:
        yield {"code": "timezone", "count": 1, "with": {"timezone": zone}}
    if nested:
        yield {"code": "nested_groups", "count": nested}
    if unread:
        yield {"code": "automation_unread", "count": unread}


_ZONES = ("dates.timezone_guessed", "dates.timezone_unknown", "time.zone_assumed")


def _attention(found: Mapping[str, Any]) -> list[dict[str, Any]]:
    people, automation = found["people"], found.get("automation") or {}
    gone = [one for one in found.get("macros") or [] if one["missing"]]
    rules = [one for one in found.get("rules") or [] if one["state"] == "missing"]
    absent = sum(
        one["count"]
        for one in found["reasons"]
        if one["kind"] == "attachment"
        and one["state"] == "missing"
        and one["code"] != "access.nobody"
    )
    counts: list[tuple[str, int, dict[str, Any]]] = [
        ("nobody", found["nobody"]["count"], {"ids": ", ".join(found["nobody"]["ids"][:12])}),
        (
            "untold",
            _count(found, "space", "access.untold") + _count(found, "project", "access.untold"),
            {},
        ),
        ("status_assumed", people["active"] if found["unsaid"] else 0, {}),
        ("without_access", people["without_access"], {}),
        ("no_address", people["without_address"], {}),
        ("same_address", people["same_address"], {}),
        ("groups_unknown", people["groups_unknown"], {}),
        (
            "macros_missing",
            sum(one["missing"] for one in gone),
            {"names": ", ".join(one["name"] for one in gone[:5])},
        ),
        ("links_missing", _count(found, "link", "link.not_found"), {}),
        ("files_absent", absent, {}),
        ("filters_private", _count(found, "filter", "filter.private"), {}),
        ("watchers", _count(found, "field", "field.watchers_left_out"), {}),
        ("rules_missing", sum(one["count"] for one in rules), {}),
        ("automation_again", automation.get("ready", 0), {}),
        ("automation_by_hand", automation.get("rules", 0) - automation.get("ready", 0), {}),
        ("scripts", automation.get("scripts", 0), {}),
    ]
    return [
        {"code": code, "count": count, **({"with": more} if more else {})}
        for code, count, more in counts
        if count
    ]


def _count(found: Mapping[str, Any], kind: str, code: str) -> int:
    these = (one for one in found["reasons"] if (one["kind"], one["code"]) == (kind, code))
    return sum(one["count"] for one in these)


def _time(found: Mapping[str, Any]) -> dict[str, Any]:
    seconds = SECONDS_AT_LEAST
    for one in found["elements"]:
        seconds += (one["same"] + one["changed"]) * SECONDS_EACH.get(one["kind"], 0)
    seconds += found["disk"]["files"] / BYTES_PER_SECOND
    return {"seconds": round(seconds), "measured_on": MEASURED_ON}


# --- Against what happened --------------------------------------------------


def against(
    foreseen: Iterable[Foreseen], happened: Mapping[tuple[str, str], tuple[str, str | None]]
) -> dict[str, Any]:
    """How much of what was announced happened. ``happened``: the state and the code of each
    element in the report of an import, by its kind and its id in the source."""
    kinds: dict[str, Counter] = defaultdict(Counter)
    wrong: Counter = Counter()
    announced = set()
    for one in foreseen:
        key = (one.kind, one.source_id)
        announced.add(key)
        real, counts = happened.get(key), kinds[one.kind]
        counts["announced"] += 1
        if real == (one.state, one.code):
            counts["right"] += 1
            continue
        if real is None:
            counts["not_happened"] += 1
        else:
            counts["other_reason" if real[0] == one.state else "wrong"] += 1
        wrong[
            one.kind, f"{one.state} {one.code}", "-" if real is None else f"{real[0]} {real[1]}"
        ] += 1
    for kind, source_id in happened:
        if (kind, source_id) not in announced:
            state, code = happened[kind, source_id]
            kinds[kind]["not_announced"] += 1
            wrong[kind, "-", f"{state} {code}"] += 1
    return {
        "kinds": {kind: dict(counts) for kind, counts in kinds.items()},
        "differences": [
            {"kind": kind, "announced": said, "happened": real, "count": count}
            for (kind, said, real), count in wrong.most_common(100)
        ],
    }


__all__ = ["Analysis", "Foreseen", "Options", "against", "analyse"]
