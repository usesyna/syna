"""The parity document: what came across from a backup, counted again and signed.

It is made after an import, from two things that do not know of each other: the report the
import left (``AtlassianOutcome``) and a recount of the backup against the database as it is
now (``recount``). Where they do not agree the document says what the recount found. What the
import never spoke of is ``unreported``; what is not any more as the import left it, or was
never what the report says, is ``altered``.

Three files go together:

* ``parity.json``: the document and its signature, Ed25519 over its canonical JSON;
* ``parity.ledger.jsonl.gz``: a line for each element of the backup, whose digest is in the
  document. The totals are the sums of its lines;
* ``parity.html``: the document for people to read, and ``check_parity.py``, which checks
  it all without Syna.

The key is of the instance: made at random the first time and kept encrypted among its settings,
as every other secret (``crypto``). It is not derived from ``SYNA_SECRET_KEY``: its public half
is printed on every document, and would be a way to try secrets against.

No title, name or word of a page goes in the document: elements are named by their id in the
source. What stands for their words, and for an id that is a name or a word, is made with a secret
of the import (``Seal``), which stays here: a digest alone could be tried against, name by name
and phrase by phrase, by whoever was given the document.
"""

import base64
import contextlib
import gzip
import hashlib
import itertools
import json
import re
import secrets
import shutil
import tempfile
import uuid
from collections import Counter
from collections.abc import AsyncIterator, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from syna import crypto
from syna.atlassian_import import check_parity, recount_places, service
from syna.atlassian_import.as_written import FILES, AsWritten, around
from syna.atlassian_import.check_parity import FORMAT, canonical
from syna.atlassian_import.edition import EDITION
from syna.atlassian_import.ids import object_id
from syna.atlassian_import.jira.columns import property_id
from syna.atlassian_import.model import Backup, ConfluenceBackup, Issue
from syna.atlassian_import.models import (
    AtlassianImport,
    AtlassianImportState,
    AtlassianObject,
    AtlassianOutcome,
    OutcomeState,
    Product,
)
from syna.atlassian_import.recount import (
    TOP,
    WORKSPACE,
    At,
    Directory,
    Element,
    Found,
    Here,
    PageReaders,
    confluence,
    joined,
    told,
)
from syna.atlassian_import.recount_jira import jira
from syna.atlassian_import.recount_jira import opened as opened_projects
from syna.atlassian_import.recount_traits import lost_addresses, together, uuids
from syna.atlassian_import.recount_words import compare, words
from syna.atlassian_import.report_words import left_out, not_checked, other_edition, whose_rule
from syna.config import DEV_SECRET_KEY, get_settings
from syna.db import SessionLocal, matches_ids
from syna.instance import settings as instance_settings
from syna.storage.models import Attachment

KEY_SETTING = "parity_signing_key"
DOCUMENT, LEDGER, READABLE, CHECKER = (
    "parity.json",
    "parity.ledger.jsonl.gz",
    "parity.html",
    "check_parity.py",
)
COLUMNS = [
    "kind", "id", "place", "state", "code",
    # The words (or the bytes of a file) in the source and now, sealed: the same when they are.
    "source", "now",
    # Words of the source that are not there now; words that are there on top.
    "words_lost", "words_added",
    # People of the workspace who could read it in the source; who read it now; of these, who
    # could not in the source; of those, who reads it without an admin having said so.
    "could_read", "read", "wider", "unsaid",
]  # fmt: skip
_BATCH = 200
# How the folder begins that the backup is read again in.
_INDEX = "recount-"
# What is one kind of thing here, and more than one there.
_ONE = {"issue": "page", "issue_comment": "comment", "worklog": "comment"}


# --- The key ----------------------------------------------------------------


async def signing_key(session: AsyncSession) -> Ed25519PrivateKey:
    """The key of the instance, made the first time it is asked for. The caller commits."""
    stored = await instance_settings.get_value(session, KEY_SETTING)
    if stored is None:
        seed = Ed25519PrivateKey.generate().private_bytes_raw()
        kept = crypto.encrypt(base64.b64encode(seed).decode())
        await instance_settings.set_value(session, KEY_SETTING, kept, overwrite=False)
        # Another process may have been first.
        stored = await instance_settings.get_value(session, KEY_SETTING)
    return Ed25519PrivateKey.from_private_bytes(base64.b64decode(crypto.decrypt(stored)))


async def secret_of(session: AsyncSession, import_id: uuid.UUID) -> bytes | None:
    """What the documents of an import are sealed with, made for the first of them: two of the
    same import can be compared. None: there is no such import. The caller commits."""
    fresh = crypto.encrypt(base64.b64encode(secrets.token_bytes(32)).decode())
    this = AtlassianImport.id == import_id
    await session.execute(
        update(AtlassianImport)
        .where(this, AtlassianImport.parity_key.is_(None))
        .values(parity_key=fresh)
        .execution_options(synchronize_session=False)
    )
    stored = await session.scalar(select(AtlassianImport.parity_key).where(this))
    return base64.b64decode(crypto.decrypt(stored)) if stored is not None else None


def public_of(key: Ed25519PrivateKey) -> str:
    return base64.b64encode(key.public_key().public_bytes_raw()).decode()


def is_trial() -> bool:
    """Whether the secret key that guards the signing one is the public one of development."""
    return get_settings().secret_key.get_secret_value() == DEV_SECRET_KEY


def sign(document: dict[str, Any], key: Ed25519PrivateKey) -> dict[str, Any]:
    signature = base64.b64encode(key.sign(canonical(document))).decode()
    return {"document": document, "public_key": public_of(key), "signature": signature}


# --- One element ------------------------------------------------------------


@dataclass(slots=True)
class Line:
    kind: str
    id: str
    place: str | None
    state: str
    code: str | None
    source: str | None = None
    now: str | None = None
    lost: int | None = None
    added: int | None = None
    could_read: int | None = None
    read: int | None = None
    wider: int | None = None
    unsaid: int | None = None
    detail: dict[str, Any] = field(default_factory=dict)
    # Counted here, or only as the report of the import says.
    recounted: bool = True
    # Of a space or a project: the admins who see that it exists and could not in the source.
    by_office: int = 0
    # An earlier import wrote it, and it shows something that changed in the source since: what
    # that import wrote cannot be worked out again.
    elsewhere: bool = False
    # How many things of here it was found as, in a project this import made: a long comment is
    # several.
    found: int = 0

    def row(self) -> list[Any]:
        return [
            self.kind, self.id, self.place, self.state, self.code, self.source, self.now,
            self.lost, self.added, self.could_read, self.read, self.wider, self.unsaid,
        ]  # fmt: skip


# The ids that say a name or a word of the source: what is hidden of them, between the numbers
# before and after it.
_SAYING = {
    "person": re.compile(r"()(.*)()", re.S),
    "group": re.compile(r"()(.*)()", re.S),
    "label": re.compile(r"(\d+:)(.*)()", re.S),
    # The name of the workflow, and that of a kind of link.
    "transition": re.compile(r"(\d+/)(.*?)((?:/\d+)?)", re.S),
    "issue_link": re.compile(r"()(.*)(:\d+:\d+)", re.S),
}
# All the others: numbers, and the few words that are of the products and not of who used them.
_PART = r"(?:\d+|customfield_\d+|current|view|edit|archived|remote|workflow|settings|field)"
_NUMBERS = re.compile(rf"{_PART}(?:[:@/]{_PART})*")
# A field of Jira itself, by the key it has there.
_FIELD = re.compile(r"\d+:[A-Za-z_]{1,40}")
_NAME = re.compile(r"[a-z_]+(?:\.[a-z_]+)*")


@dataclass(frozen=True, slots=True)
class Seal:
    """Puts something else in the place of what a document must not say."""

    secret: bytes

    def words(self, element: Element, words: Iterable[str]) -> str:
        return self._of(element, check_parity.of_words(words))

    def file(self, element: Element, sha256: str) -> str:
        return self._of(element, check_parity.of_file(sha256))

    def _of(self, element: Element, content: str) -> str:
        id = self.id(element.kind, element.id)
        return check_parity.seal(self.secret, element.kind, id, content)

    def id(self, kind: str, id: str) -> str:
        """The id of an element for anybody to read: the same each time, by which who has the
        report of the import finds it."""
        saying = _SAYING.get(kind)
        if saying is None and (
            _NUMBERS.fullmatch(id) or (kind == "field" and _FIELD.fullmatch(id))
        ):
            return id
        found = saying.fullmatch(id) if saying is not None else None
        before, after = (found[1], found[3]) if found is not None else ("", "")
        return before + check_parity.seal_id(self.secret, kind, id) + after


def _facts_that_differ(source: Mapping[str, Any], now: Mapping[str, Any]) -> list[str]:
    return [
        name
        for name, value in source.items()
        # What the source does not say cannot be wrong here.
        if value is not None and name in now and now[name] != value
    ]


def judge(
    element: Element,
    outcome: AtlassianOutcome | None,
    found: Found | None,
    *,
    as_written: bool | None = None,
    facts: Mapping[str, Any] | None = None,
    readers: tuple[int, int, int, int] | None = None,
    values: tuple[int, int] = (0, 0),
    differs: Sequence[str] = (),
    seal: Seal,
) -> Line:
    """What an element is, from what the source says of it, what the report says and what is in
    the workspace. ``as_written``: whether its text is still the one the import made of it, when
    that is known. ``facts``: those of the source in the terms of Syna. ``readers``: could
    read, read, wider, unsaid. ``values``: of how many fields the value is not that of the
    source, and of how many it is not the one the import gave. ``differs``: what else is not
    that of the source or not as the import wrote it, by the name of its code."""
    line = Line(element.kind, element.id, element.place, "same", None)
    if element.words is not None:
        line.source = seal.words(element, element.words)
    elif element.blob is not None:
        line.source = seal.file(element, element.blob)
    if readers is not None:
        line.could_read, line.read, line.wider, line.unsaid = readers
    if outcome is None:
        line.state, line.code = "unreported", "report.absent" if found is None else "report.silent"
        return line
    line.state, line.code = outcome.state.value, outcome.code
    line.detail = _plain(outcome.detail)
    if found is None:
        if line.state != "missing":
            line.state, line.code = "altered", "now.gone"
        return line

    problems = ["now.readers"] if line.unsaid else []
    if line.state == "missing":
        # There after all, and nobody said so.
        problems.append("now.there")
    if element.words is not None:
        line.now = seal.words(element, found.words)
        line.lost, line.added, reordered = compare(element.words, found.words)
        if as_written is not False and line.state == "same" and (line.lost or reordered):
            problems.append("recount.words")
    elif element.blob is not None or found.blob is not None:
        line.now = seal.file(element, found.blob) if found.blob else None
        if element.blob is not None and found.blob != element.blob:
            problems.append("now.file")
    if as_written is False or found.facts.get("one_text") is False:
        problems.append("now.text")
    of_source, since = values
    if since:
        problems.append("now.values")
    elif of_source and line.code != "issue.value_left_out":
        problems.append("recount.values")
    if since or of_source:
        line.detail = {**line.detail, "values": since or of_source}
    for name in _facts_that_differ(element.facts if facts is None else facts, found.facts):
        if not (name == "parent" and line.code == "page.parent_changed"):
            problems.append(f"now.{name}")
    problems += [f"now.{name}" for name in differs]
    if "now.text" in problems and "now.content" in problems:
        # The words are part of it.
        problems.remove("now.content")
    changed = as_written is False or "now.content" in problems
    if not changed and line.state == "same":
        lost = lost_addresses(element.addresses, found.addresses)
        if lost:
            problems.append("recount.links")
            line.detail = {**line.detail, "links": lost}
    if found.trashed:
        problems.append("now.trashed")
    problems = list(dict.fromkeys(problems))
    if problems:
        line.state, line.code = "altered", problems[0]
        if len(problems) > 1:
            line.detail = {**line.detail, "also": problems[1:]}
    return line


def _plain(detail: Mapping[str, Any] | None) -> dict[str, Any]:
    """Of the detail of an outcome, what can go in a document for anybody: numbers, and the
    codes they are counts of. A name or a title stays in the report of the workspace."""
    plain: dict[str, Any] = {}
    for name, value in (detail or {}).items():
        if not _NAME.fullmatch(name):
            continue
        if isinstance(value, bool | int):
            plain[name] = int(value)
        elif isinstance(value, dict) and all(isinstance(n, int) for n in value.values()):
            plain[name] = {
                code: int(number) for code, number in value.items() if _NAME.fullmatch(code)
            }
    return plain


# --- All of them ------------------------------------------------------------


async def recount(
    session: AsyncSession, row: AtlassianImport, backup: Backup, seal: Seal, *, files: bool = True
) -> AsyncIterator[Line]:
    """A line for each element of the backup the import was asked for, and for each element of
    its report the recount does not count by itself (links, macros, people)."""
    here = Here(session, row.workspace_id)
    await here.load()
    accounts = await here.accounts()
    matched = row.choices.get("members", {})
    active = bool(row.choices.get("people_active"))
    directory = await run_in_threadpool(
        lambda: Directory(backup, accounts, matched, people_active=active)
    )
    then = await around(session, row)
    counting = _Counting(
        session,
        row,
        here,
        directory,
        set(accounts.values()),
        await run_in_threadpool(AsWritten, backup, row, then),
        files,
        then.signed,
        seal,
        {},
    )
    elements = _elements(backup, directory, row, then.authors, files)
    seen: dict[str, set[str]] = {}
    while batch := await run_in_threadpool(_take, elements):
        for kind in dict.fromkeys(one.kind for one in batch):
            these = [one for one in batch if one.kind == kind]
            seen.setdefault(kind, set()).update(one.id for one in these)
            async for line in counting.lines(these):
                line.id = seal.id(line.kind, line.id)
                yield line
    others = await session.stream_scalars(
        select(AtlassianOutcome)
        .where(AtlassianOutcome.import_id == row.id)
        .order_by(AtlassianOutcome.kind, AtlassianOutcome.source_id)
        .execution_options(yield_per=1000)
    )
    async for outcome in others:
        if outcome.source_id not in seen.get(outcome.kind, ()):
            yield Line(
                outcome.kind,
                seal.id(outcome.kind, outcome.source_id),
                outcome.place,
                outcome.state.value,
                outcome.code,
                detail=_plain(outcome.detail),
                recounted=False,
            )


async def _fields_changed(session: AsyncSession, row: AtlassianImport) -> set[str]:
    """The fields of Jira the report says are not the same here, as "<project>:<field>"."""
    found = await session.scalars(
        select(AtlassianOutcome.source_id).where(
            AtlassianOutcome.import_id == row.id,
            AtlassianOutcome.kind == "field",
            AtlassianOutcome.code.is_not(None),
        )
    )
    return set(found)


def _elements(
    backup: Backup,
    directory: Directory,
    row: AtlassianImport,
    people: Mapping[str, uuid.UUID],
    files: bool,
) -> Iterator[Element]:
    places = {
        place: bool(target.get("open"))
        for place, target in row.targets.items()
        if not target.get("skipped")
    }
    if backup.product == Product.CONFLUENCE:
        return confluence(backup, directory, places, files=files)
    return jira(backup, directory, places, people, files=files)


def _take(elements: Iterator[Element]) -> list[Element]:
    return list(itertools.islice(elements, _BATCH))


# An earlier import brought it in, and the source has had something new since.
_BEHIND = frozenset({"page.already_here", "issue.already_here"})


@dataclass(frozen=True, slots=True)
class _Writer:
    """An import that wrote something of what is here."""

    # None: by a Syna of another edition, whose plan made now would be another.
    written: AsWritten | None
    fields_changed: set[str]


@dataclass(slots=True)
class _Counting:
    session: AsyncSession
    row: AtlassianImport
    here: Here
    directory: Directory
    members: set[uuid.UUID]
    written: AsWritten
    files: bool
    signed: Mapping[str, Collection[uuid.UUID]]
    seal: Seal
    # This import, and those before it whose pages it found here.
    _writers: dict[uuid.UUID, _Writer]
    # Asked for once a page has a list of others.
    _pages: tuple[PageReaders, dict[uuid.UUID, str]] | None = None

    def _id(self, kind: str, source_id: str) -> uuid.UUID:
        """Where an element is here: worked out, and not read from what the import noted."""
        row = self.row
        if kind in ("space", "project"):
            target = row.targets.get(source_id)
            if target is not None:
                return uuid.UUID(target["project_id"])
            kind = "project"
        return object_id(row.workspace_id, row.site or "", kind, source_id)

    async def _outcomes(
        self, kind: str, ids: Mapping[str, uuid.UUID], earlier: Mapping[uuid.UUID, uuid.UUID]
    ) -> dict[str, AtlassianOutcome]:
        """What the report says of each. Of what an earlier import brought in, this one says
        that it is still here: how it came across was for that one to say."""
        rows = await self.session.scalars(
            select(AtlassianOutcome).where(
                AtlassianOutcome.import_id.in_({self.row.id, *earlier.values()}),
                AtlassianOutcome.kind == kind,
                AtlassianOutcome.source_id.in_(ids),
            )
        )
        said = {(one.import_id, one.source_id): one for one in rows}
        found = {}
        for source_id, id in ids.items():
            one = said.get((self.row.id, source_id))
            if id in earlier and (one is None or one.state is OutcomeState.SAME):
                one = said.get((earlier[id], source_id), one)
            if one is not None:
                found[source_id] = one
        return found

    async def _gone_on(
        self,
        elements: list[Element],
        ids: Mapping[str, uuid.UUID],
        earlier: Mapping[uuid.UUID, uuid.UUID],
    ) -> dict[uuid.UUID, AtlassianOutcome]:
        """The pages and issues an earlier import brought in and the source went on with since,
        with what the report says of them: their words and their values are of two moments, and
        only who reads them is compared."""
        them = {
            ids[one.id]: one.page.id
            for one in elements
            if one.page is not None
            and ids[one.id] in earlier
            and (one.kind in ("page", "issue") or one.id == f"{one.page.id}@current")
        }
        if not them:
            return {}
        rows = await self.session.scalars(
            select(AtlassianOutcome).where(
                AtlassianOutcome.import_id == self.row.id,
                AtlassianOutcome.kind.in_(("page", "issue")),
                AtlassianOutcome.source_id.in_(them.values()),
                AtlassianOutcome.code.in_(_BEHIND),
            )
        )
        said = {one.source_id: one for one in rows}
        return {id: said[page_id] for id, page_id in them.items() if page_id in said}

    async def _writer(self, import_id: uuid.UUID) -> _Writer:
        if import_id not in self._writers:
            mine = import_id == self.row.id
            row = self.row if mine else await self.session.get_one(AtlassianImport, import_id)
            written = self.written if mine else None
            if not mine and row.edition == EDITION:
                then = await around(self.session, row)
                written = await run_in_threadpool(AsWritten, self.written.backup, row, then)
            self._writers[import_id] = _Writer(
                written if row.edition == EDITION else None,
                await _fields_changed(self.session, row),
            )
        return self._writers[import_id]

    async def lines(self, elements: list[Element]) -> AsyncIterator[Line]:
        """Those of some elements of one kind."""
        kind = elements[0].kind
        ids = {one.id: self._id(kind, one.id) for one in elements}
        earlier, marks = await self._earlier(elements, ids)
        outcomes = await self._outcomes(kind, ids, earlier)
        gone_on = await self._gone_on(elements, ids, earlier)
        parts = await run_in_threadpool(
            lambda: {one.id: self.written.parts(one, ids[one.id]) for one in elements}
        )
        everything = [*ids.values(), *itertools.chain.from_iterable(parts.values())]
        found = await self.here.find(kind, everything, files=self.files)
        if kind in ("space", "project"):
            for id in await self._of_others(elements, ids):
                found.pop(id, None)
        if kind == "attachment":
            await self._look_for(elements, ids, found)
        for one in elements:
            id = ids[one.id]
            now = found.get(id)
            outcome = gone_on.get(id) or outcomes.get(one.id)
            # Where it is, and since when, is of who kept it: its bytes and its readers count.
            kept = outcome is not None and outcome.code == "attachment.already_here"
            writer = await self._writer(earlier.get(id, self.row.id))
            behind = id in gone_on
            if now is not None and parts[one.id]:
                now = _whole([now, *(found.get(part) for part in parts[one.id])])
            as_written, differs, elsewhere = None, [], False
            if now is not None and not kept:
                if (
                    writer.written is not None
                    and not behind
                    and kind not in ("attachment", "space", "project")
                ):
                    as_written = await run_in_threadpool(writer.written.same, one, id, now.text)
                    if as_written is False and id in earlier:
                        elsewhere = await run_in_threadpool(
                            self._elsewhere, one, id, now, writer.written, marks[id]
                        )
                        as_written = None if elsewhere else False
                differs = await run_in_threadpool(self._differs, one, id, now, id in earlier)
            facts = {
                name: self._id(*value) if isinstance(value, At) and value != TOP else value
                for name, value in one.facts.items()
                # Where a page is among the others was for the import that brought it to say.
                if name != "position" or id not in earlier
            }
            if kept:
                facts = {"name": facts["name"]}
            if behind:
                facts = {}
                differs = [name for name in differs if name in ("awaited", "level")]
            if kind == "attachment":
                facts = {"away": False, **facts}
            around: dict[str, int] = {}
            if (
                self.planned
                and now is not None
                and kind in ("space", "project")
                and self._ours(one)
            ):
                made = await run_in_threadpool(self.written.around, one.id)
                around = await recount_places.differs(self.session, self.row, one.id, made)
                differs = [*dict.fromkeys([*differs, *around])]
            listed = await self._listed(one, now) if now is not None and now.listed else 0
            if listed:
                differs = [*differs, "listed"]
            readers, by_office = await self._readers(one, now)
            absent = await self._absent(one, now, writer)
            of_source, since = await run_in_threadpool(
                self._values, one, now, writer, behind, absent
            )
            if since and id in earlier and now is not None and _as_left(now, marks[id]):
                elsewhere, since = True, 0
            line = judge(
                one,
                outcome,
                now,
                as_written=as_written,
                facts=facts,
                readers=readers,
                values=(of_source, since),
                differs=differs,
                seal=self.seal,
            )
            line.by_office = by_office
            if elsewhere:
                line.elsewhere = True
                if line.code is None:
                    line.code = "now.elsewhere"
                else:
                    also = [*line.detail.get("also", ()), "now.elsewhere"]
                    line.detail = {**line.detail, "also": also}
            if around:
                line.detail = {**line.detail, "around": around}
            if listed:
                line.detail = {**line.detail, "listed": listed}
            if self._ours(one):
                these = (ids[one.id], *parts[one.id])
                line.found = sum(id in found and not found[id].trashed for id in these)
            yield line

    @property
    def planned(self) -> bool:
        """Whether the plan made now is the one the import followed."""
        return self.row.edition == EDITION

    def _ours(self, element: Element) -> bool:
        """Whether it is in a project this import made, and nobody had anything in before."""
        return bool(self.row.targets.get(element.place, {}).get("created"))

    async def _of_others(
        self, elements: list[Element], ids: Mapping[str, uuid.UUID]
    ) -> set[uuid.UUID]:
        """The spaces or projects nobody chose for this import, which another one brought in:
        that they are here is for the document of that one."""
        left = {ids[one.id] for one in elements if one.id not in self.row.targets}
        return set(
            await self.session.scalars(
                select(AtlassianObject.target_id).where(
                    matches_ids(AtlassianObject.target_id, left),
                    AtlassianObject.kind.in_(("space", "project")),
                    AtlassianObject.import_id != self.row.id,
                )
            )
        )

    async def _earlier(
        self, elements: list[Element], ids: Mapping[str, uuid.UUID]
    ) -> tuple[dict[uuid.UUID, uuid.UUID], dict[uuid.UUID, dict[str, Any]]]:
        """Those on a page or an issue another import brought in, by their ids here, and that
        import: this one left them as they were, and what it would have written says nothing
        of them. With what that one noted of the page when it left it."""
        on = {
            one.id: self._id("issue" if isinstance(one.page, Issue) else "page", one.page.id)
            for one in elements
            if one.page is not None
        }
        found = await self.session.execute(
            select(AtlassianObject.id, AtlassianObject.import_id, AtlassianObject.mark).where(
                matches_ids(AtlassianObject.id, set(on.values())),
                AtlassianObject.import_id != self.row.id,
            )
        )
        others = {row.id: row for row in found}
        theirs = {ids[id]: others[page_id] for id, page_id in on.items() if page_id in others}
        return (
            {id: row.import_id for id, row in theirs.items()},
            {id: row.mark or {} for id, row in theirs.items()},
        )

    def _elsewhere(
        self,
        element: Element,
        id: uuid.UUID,
        now: Found,
        written: AsWritten,
        mark: Mapping[str, Any],
    ) -> bool:
        """Of what an earlier import wrote, and the plan made now would write otherwise: whether
        it may be the source that went on, in another page whose title or text this one shows.
        Nobody edited it here then, and no word of its own is missing."""
        if element.among_others is None or not _as_left(now, mark):
            return False
        if "changed" in written.differs(element, id, now):
            # It says that it was edited at another time.
            return False
        own = element.among_others
        lost, _, moved = compare(own, now.words)
        then = (compare(own, words(text)) for text in written.texts(element, id))
        return any(lost <= was_lost and moved <= was_moved for was_lost, _, was_moved in then)

    def _differs(self, element: Element, id: uuid.UUID, now: Found, earlier: bool) -> list[str]:
        """What is not as it should be, besides the words, the values and the readers."""
        found = []
        if not all(self._is(key, now.by.get(role)) for role, key in element.by.items()):
            found.append("author")
        who = element.allowed or element.who
        if who is not None and now.door is not None:
            awaited = set(self.here.awaited(now.door))
            # In a project of an earlier import others may be awaited since then.
            if (
                awaited != self.directory.awaited(who)
                if self._ours(element) and not earlier
                else any(not self.directory.may_come(who, email) for email in awaited)
            ):
                found.append("awaited")
        if element.page is not None and now.door is not None:
            target = self.row.targets[element.place]
            level = now.door.level_rank
            if level < target["level_rank"] or (
                target["created"] and level != target["level_rank"]
            ):
                found.append("level")
            if not earlier and now.door.project_id != uuid.UUID(target["project_id"]):
                found.append("parent")
        if element.kind == "issue_comment" and "of" not in element.facts:
            # Not for all who read the issue: it may be on a page of its own, right below it.
            assert element.page is not None
            issue = self._id("issue", element.page.id)
            if issue not in (now.facts["of"], now.facts["above"]):
                found.append("of")
        if earlier or not self.planned:
            return found
        return [*found, *self.written.differs(element, id, now)]

    def _is(self, key: str | None, by: tuple[uuid.UUID | None, str | None] | None) -> bool:
        """Whether something is signed by this person of the source: with the account they have
        here, or with their name when they have none."""
        account, name = by or (None, None)
        if account is None:
            return (name or "") == (self.directory.name_of(key) if key is not None else "")
        if key is None:
            return False
        return account in self.signed.get(key, ()) or self.directory.key_of.get(account) == key

    async def _look_for(
        self,
        elements: list[Element],
        ids: Mapping[str, uuid.UUID],
        found: Mapping[uuid.UUID, Found],
    ) -> None:
        """Whether each file is where the source had it, for who opens that page or issue."""
        on = {ids[one.id]: self._id(*one.facts["of"]) for one in elements if ids[one.id] in found}
        away, in_trash = await self.here.look_for(on)
        for id in on:
            found[id].facts["away"] = id in away
            found[id].trashed |= id in in_trash

    async def _absent(self, element: Element, now: Found | None, writer: _Writer) -> set[str]:
        """Of the files that the row of an issue was to hold and does not, those that are nowhere:
        the backup did not have them, or they are gone."""
        if element.kind != "issue" or now is None or writer.written is None:
            return set()
        planned = await run_in_threadpool(writer.written.files_of, element)
        left = set(planned).difference(now.stored.get(FILES) or ())
        if not left:
            return set()
        there = await self.session.scalars(
            select(Attachment.id).where(matches_ids(Attachment.id, uuids(left)))
        )
        return left.difference(map(str, there))

    def _values(
        self,
        element: Element,
        now: Found | None,
        writer: _Writer,
        behind: bool,
        absent: Collection[str],
    ) -> tuple[int, int]:
        """Of an issue, how many of its fields say something else here: than the source, for
        those the report says are the same, and than what the import wrote."""
        if element.kind != "issue" or now is None:
            return 0, 0
        other = sum(
            now.values.get(property_id(key)) != value
            for key, value in element.values.items()
            if f"{element.place}:{key}" not in writer.fields_changed
        )
        if behind:
            return 0, 0
        written = writer.written
        if written is None:
            return other, 0
        return other, written.values_changed(element, now.stored, absent)

    async def _listed(self, element: Element, now: Found) -> int:
        """How many pages the lists in a page name to somebody who could not read them there."""
        assert now.door is not None
        if self._pages is None:
            self._pages = await run_in_threadpool(self._readers_of_pages)
        of, source = self._pages
        read = [id for id in await self.here.readers(now.door) if id]
        come = self.here.awaited(now.door)
        # Whoever joins the workspace later reads a space the admin opened, and not another.
        opened = element.allowed is not None and element.allowed.everyone == "workspace"

        def wrong(id: uuid.UUID) -> bool:
            readers = of.of(source[id]) if id in source else None
            if readers is None:
                return True
            _, allowed = readers
            if opened and allowed.everyone not in ("anyone", "workspace"):
                return True
            return not all(self.directory.may(allowed, user) for user in read) or not all(
                self.directory.may_come(allowed, email) for email in come
            )

        return await run_in_threadpool(lambda: sum(wrong(id) for id in dict.fromkeys(now.listed)))

    def _readers_of_pages(self) -> tuple[PageReaders, dict[uuid.UUID, str]]:
        backup: ConfluenceBackup = self.written.backup  # type: ignore[assignment]
        opened = {id: bool(target.get("open")) for id, target in self.row.targets.items()}
        ids = (one.id for space in backup.spaces() for one in backup.contents(space.id))
        return (
            PageReaders(backup, self.directory, opened),
            {self._id("page", id): id for id in ids},
        )

    async def _readers(
        self, element: Element, now: Found | None
    ) -> tuple[tuple[int, int, int, int] | None, int]:
        if now is None or now.door is None or element.who is None:
            return None, 0
        read = await self.here.readers(now.door)
        may = {user for user in self.members if self.directory.may(element.who, user)}
        allowed = element.allowed or element.who
        opened = {user for user in read if user and self.directory.may(allowed, user)}
        by_office: frozenset[uuid.UUID] = frozenset()
        if element.kind in ("space", "project"):
            by_office = (read & self.here.by_office(now.door.project_id)) - may
            read -= by_office
        wider = read - may
        return (len(may), len(read), len(wider), len(wider - opened)), len(by_office)


def _as_left(now: Found, mark: Mapping[str, Any]) -> bool:
    """Whether nobody edited a page or a row since the import that wrote it."""
    return now.version is None or now.version == (mark.get("version"), mark.get("row"))


def _whole(parts: list[Found | None]) -> Found:
    """A comment that is in several here. One of them may be gone: its words are then missing."""
    first = parts[0]
    assert first is not None
    text = joined(part.text for part in parts if part is not None)
    there = [part for part in parts if part is not None]
    facts = first.facts
    if any(part.facts["of"] != facts["of"] for part in there):
        facts = {**facts, "of": None}
    return replace(
        first,
        facts=facts,
        text=text,
        words=words(text),
        trashed=any(part.trashed for part in there),
        addresses=[one for part in there for one in part.addresses],
        traits=together(part.traits for part in there),
    )


# --- The document -----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class About:
    """What the document says of itself besides what was counted."""

    integrator: str | None = None
    customer: str | None = None
    language: str = "en"


class NotDone(Exception):
    """An import that has not ended has no parity to speak of."""


async def make(
    import_id: uuid.UUID,
    path: Path,
    folder: Path,
    about: About,
    *,
    apart: Path | None = None,
    files: bool = True,
) -> Path:
    """Write the document of an import that ended in ``folder``. ``path``: its backup, read
    again from the start; ``apart``: the folder of the attachments, when they are not in it.
    The workspace is seen as it is at one moment. Commits by itself."""
    async with SessionLocal() as session:
        key = await signing_key(session)
        secret = await secret_of(session, import_id)
        if secret is None:
            raise NotDone
        work_dir = service.work_folder(import_id)
        lock = service.recounting(import_id)
        if await session.scalar(select(func.pg_try_advisory_xact_lock(lock))):
            # Nobody is at work: what is there is of one that was killed.
            for left in await run_in_threadpool(lambda: list(work_dir.glob(f"{_INDEX}*"))):
                await run_in_threadpool(shutil.rmtree, left, ignore_errors=True)
        await session.commit()
    async with SessionLocal() as session:
        await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        # Whoever sweeps the folder waits for the end of this, or finds that nobody is in it.
        await session.execute(select(func.pg_advisory_xact_lock_shared(lock)))
        row = await session.get(AtlassianImport, import_id)
        if row is None or row.state is not AtlassianImportState.DONE or row.product is None:
            raise NotDone
        await run_in_threadpool(work_dir.mkdir, parents=True, exist_ok=True)
        try:
            with tempfile.TemporaryDirectory(prefix=_INDEX, dir=work_dir) as work:
                place = service.Place(
                    row.product, path, Path(work) / "index", service.limits(), apart, row.reading
                )
                backup = await run_in_threadpool(place.open)
                try:
                    return await _make(
                        session, key, Seal(secret), row, backup, path, folder, about, files
                    )
                finally:
                    await run_in_threadpool(backup.close)
        finally:
            # The job that makes one has other things in it.
            with contextlib.suppress(OSError):
                work_dir.rmdir()


async def _make(
    session: AsyncSession,
    key: Ed25519PrivateKey,
    seal: Seal,
    row: AtlassianImport,
    backup: Backup,
    path: Path,
    folder: Path,
    about: About,
    files: bool,
) -> Path:
    from syna.atlassian_import import report

    await run_in_threadpool(folder.mkdir, parents=True, exist_ok=True)
    exceptions: list[dict[str, Any]] = []
    totals: dict[str, dict[str, int]] = {}
    readers = dict.fromkeys(("items", "same", "fewer", "wider", "unsaid"), 0)
    word_count = {"lost": 0, "added": 0}
    recounted: set[str] = set()
    by_office: dict[str, int] = {}
    here: Counter[str] = Counter()
    elsewhere: Counter[str] = Counter()
    digest, count = hashlib.sha256(), 0
    partial = folder / f".{LEDGER}.part"
    # No name and no date in the header: the same ledger is the same file.
    with partial.open("wb") as raw, gzip.GzipFile("", "wb", fileobj=raw, mtime=0) as ledger:
        async for line in recount(session, row, backup, seal, files=files):
            written = canonical(line.row()) + b"\n"
            ledger.write(written)
            digest.update(written)
            count += 1
            if line.recounted:
                recounted.add(line.kind)
            if line.by_office:
                by_office[line.id] = line.by_office
            here[_ONE.get(line.kind, line.kind)] += line.found
            elsewhere[line.kind] += line.elsewhere
            _add(line, totals, readers, exceptions)
            word_count["lost"] += line.lost or 0
            word_count["added"] += line.added or 0
    partial.replace(folder / LEDGER)
    everything = await recount_places.there_now(session, row)
    more = {kind: number - here[kind] for kind, number in everything.items()}

    document = {
        "format": FORMAT,
        "made_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "language": about.language,
        "integrator": about.integrator,
        "customer": about.customer,
        "signer": {
            "product": "Syna",
            "version": version("syna"),
            "address": get_settings().public_base_url,
            "trial": is_trial(),
        },
        "source": {
            "product": backup.product,
            "product_version": backup.product_version,
            "site": backup.base_url,
            "taken_at": backup.created_at.isoformat() if backup.created_at else None,
            "file": path.name,
            "size": row.size_bytes,
            "sha256": await run_in_threadpool(check_parity.file_digest, path),
            # Groups the backup only names, whose people the admin said.
            "groups_matched": len(row.choices.get("members", {})),
            "places": await run_in_threadpool(_places, row, backup, by_office),
        },
        "import": {
            "id": str(row.id),
            "workspace_id": str(row.workspace_id),
            "finished_at": row.finished_at.isoformat(timespec="seconds")
            if row.finished_at
            else None,
            "edition": row.edition,
        },
        # None, or that the import was made by a Syna that carries a backup in another way.
        "other_edition": None if row.edition == EDITION else other_edition(about.language),
        "totals": totals,
        # The kinds counted again here; of the others there is what the import reported.
        "recounted": sorted(recounted),
        # What the reader of the backup did not carry, beside the elements above.
        "left_out": await run_in_threadpool(left_out, backup.lost()),
        # What is in the projects the import made and in no backup: somebody wrote it here.
        "only_here": {kind: number for kind, number in more.items() if number > 0},
        # What could not be compared with what an earlier import wrote, and why it could not.
        "elsewhere": {kind: number for kind, number in elsewhere.items() if number},
        "not_checked": not_checked(about.language),
        "words": word_count,
        "readers": readers,
        "whose_rule": whose_rule(about.language),
        "exceptions": exceptions,
        "files_read": files,
        "ledger": {
            "file": LEDGER, "sha256": digest.hexdigest(), "lines": count, "columns": COLUMNS,
        },
    }  # fmt: skip
    envelope = sign(document, key)
    _write(folder / DOCUMENT, json.dumps(envelope, ensure_ascii=False, indent=1))
    _write(folder / READABLE, report.parity(envelope))
    shutil.copyfile(check_parity.__file__, folder / CHECKER)
    return folder / DOCUMENT


def _add(
    line: Line,
    totals: dict[str, dict[str, int]],
    readers: dict[str, int],
    exceptions: list[dict[str, Any]],
) -> None:
    of_kind = totals.setdefault(line.kind, {"source": 0})
    of_kind["source"] += 1
    of_kind[line.state] = of_kind.get(line.state, 0) + 1
    if line.wider is not None:
        readers["items"] += 1
        readers["unsaid"] += line.unsaid > 0
        fewer = line.read < line.could_read
        readers["wider" if line.wider else "fewer" if fewer else "same"] += 1
    if line.state != "same":
        exceptions.append(
            {
                "kind": line.kind,
                "id": line.id,
                "place": line.place,
                "state": line.state,
                "code": line.code,
                **({"detail": line.detail} if line.detail else {}),
            }
        )


def _places(
    row: AtlassianImport, backup: Backup, by_office: Mapping[str, int]
) -> list[dict[str, Any]]:
    """The spaces or projects of the backup, with those the admin opened to everybody, and how
    many admins see the name of each without being its readers. The key of a personal space is
    the name of a person: it is left out."""
    opened: set[str] = set()
    directory = Directory(
        backup,
        {},
        row.choices.get("members", {}),
        people_active=bool(row.choices.get("people_active")),
    )
    if backup.product == Product.CONFLUENCE:
        for space in backup.spaces():
            target = row.targets.get(space.id)
            if target is not None and WORKSPACE in told(directory, space, bool(target.get("open"))):
                opened.add(space.id)
    else:
        said = {id: bool(target.get("open")) for id, target in row.targets.items()}
        opened = opened_projects(backup, directory, said)
    return [
        {
            "id": place["id"],
            "key": None if place["key"].startswith("~") else place["key"],
            "imported": place["id"] in row.targets and not row.targets[place["id"]].get("skipped"),
            "opened": place["id"] in opened,
            "admins_see_name": by_office.get(place["id"], 0),
        }
        for place in (row.analysis or {}).get("places", [])
    ]


def states_of(path: Path) -> dict[str, int]:
    """How many elements of a document are in each state."""
    totals = json.loads(path.read_text(encoding="utf-8"))["document"]["totals"]
    counts: dict[str, int] = {}
    for of_kind in totals.values():
        for state, count in of_kind.items():
            if state != "source":
                counts[state] = counts.get(state, 0) + count
    return counts


def _write(path: Path, text: str) -> None:
    partial = path.with_name(f".{path.name}.part")
    partial.write_text(text, encoding="utf-8")
    partial.replace(path)


__all__ = ["About", "NotDone", "make", "public_of", "recount", "sign", "signing_key", "states_of"]
