"""Imports run from the command line, one or many: ``syna atlassian import`` and ``batch``.

Here the work goes on in the process that was started, and not in a worker: whoever runs it sees
it end, and may stop it at any moment. What it had written stays, and the same command goes on
from there: an import that did not end is found again by its backup and its workspace, and the
engine knows how far it got (``run``).

A batch is a file of an integrator, a customer each::

    integrator = "Studio Uno"
    admin = "ops@example.com"
    output = "documents"

    [[customer]]
    name = "Alfa"
    workspace = "alfa"
    backups = ["alfa/confluence.zip", { path = "alfa/jira.zip", attachments = "alfa/data" }]
    people = "alfa/people.csv"

Each customer has a workspace of its own, made when it is not there. One that fails leaves the
others alone: it is told in the table at the end, and tried again the next time. What is done
is not done again.
"""

import asyncio
import csv
import json
import logging
import os
import re
import tomllib
import uuid
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import func, select

from syna import events, permissions
from syna import pages as _pages_first  # noqa: F401
from syna.atlassian_import import parity, run, service
from syna.atlassian_import.archive import ArchiveRejected, fingerprint
from syna.atlassian_import.models import AtlassianImport, AtlassianImportState
from syna.atlassian_import.people import address
from syna.auth import service as auth
from syna.auth.models import User
from syna.auth.principal import principal_of_user
from syna.db import SessionLocal
from syna.errors import ApiError
from syna.workspaces import access as memberships
from syna.workspaces import invites
from syna.workspaces import service as workspaces
from syna.workspaces.models import (
    Invite,
    Project,
    Role,
    Workspace,
    WorkspaceKind,
    WorkspaceMember,
)

log = logging.getLogger(__name__)

STATE_FILE = "batch-state.json"
RESULTS_FILE = "batch.json"
# Imports that can still go on, or be started again.
_OPEN = (
    AtlassianImportState.ANALYZING,
    AtlassianImportState.ANALYZED,
    AtlassianImportState.RUNNING,
    AtlassianImportState.FAILED,
)
_ROLES = (Role.ADMIN, Role.EDITOR, Role.VIEWER)


class Refused(Exception):
    """What was asked cannot be done, in words for who asked."""


# --- One import -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Job:
    """One backup into one workspace."""

    workspace_id: uuid.UUID
    # On whose behalf: an admin of the workspace.
    admin_id: uuid.UUID
    backup: Path
    # The folder of the attachments, when it is apart from the backup.
    attachments: Path | None = None
    # Spaces or projects by key; None: all but the archived and the personal ones.
    places: tuple[str, ...] | None = None
    everything: bool = False
    # Those for the whole workspace. A space everybody with an account read there, or whose
    # readers the backup does not tell, is otherwise only for those we can tell.
    open_places: tuple[str, ...] = ()
    # Who wrote as each user name of the source, where no address says it.
    authors: Mapping[str, uuid.UUID] = field(default_factory=dict)
    # What only who runs the source knows of how to read it: ``service.checked_reading``.
    reading: Mapping[str, Any] = field(default_factory=dict)
    # That some restrictions do not say which page they are for: ``service.MUST_ACCEPT``.
    accept_unknown: bool = False
    # That who a backup names without saying who had left could still log in.
    people_active: bool = False
    # Of the few words the import adds; None: that of the admin.
    language: str | None = None


@dataclass(frozen=True, slots=True)
class Ended:
    import_id: uuid.UUID
    # {kind: {"same", "changed", "missing"}}
    report: Mapping[str, Mapping[str, int]]

    def count(self, state: str) -> int:
        return sum(counts.get(state, 0) for counts in self.report.values())


type Say = Callable[[str], None]


def _quiet(_: str) -> None:
    pass


async def bring_in(
    job: Job, say: Say = _quiet, *, started: Callable[[uuid.UUID], None] | None = None
) -> Ended:
    """Bring a backup in, or go on with an import of it that did not end. ``started`` is told
    the id of the import before anything is written."""
    import_id = await _find_or_create(job)
    if started is not None:
        started(import_id)
    for _ in range(4):
        state, error = await _state(import_id)
        match state:
            case AtlassianImportState.ANALYZING:
                say("Reading the backup")
                await run.analyze(import_id)
            case AtlassianImportState.ANALYZED:
                await _confirm(job, import_id, say)
            case AtlassianImportState.RUNNING:
                async with _telling(import_id, say):
                    await run.run(import_id)
            case AtlassianImportState.DONE:
                async with SessionLocal() as session:
                    row = await session.get_one(AtlassianImport, import_id)
                    return Ended(import_id, row.report)
        after, error = await _state(import_id)
        if after is AtlassianImportState.FAILED:
            raise Refused(_why(error))
        if after is state:
            raise Refused(
                "It did not go on: another process has it, or its workspace is in the trash"
            )
    raise Refused("The import does not end")


REASONS = {
    "not_a_backup": "This is not a backup of Confluence or Jira",
    "files_gone": "The folder of the attachments is not there any more",
    "archive_gone": "The backup is not there any more",
    "not_allowed": "Who runs the import is no longer an admin of the workspace, or has too low a "
    "level for what was chosen",
}


def _why(error: str | None) -> str:
    reason = REASONS.get(error or "")
    if reason is not None:
        return reason
    return f"The import stopped ({error or 'unknown'}). Run the same command to go on from there"


async def _state(import_id: uuid.UUID) -> tuple[AtlassianImportState, str | None]:
    async with SessionLocal() as session:
        row = await session.get_one(AtlassianImport, import_id)
        return row.state, row.error


async def _find_or_create(job: Job) -> uuid.UUID:
    path = await asyncio.to_thread(job.backup.resolve)
    if not await asyncio.to_thread(path.exists):
        raise Refused(f"There is no backup at {job.backup}")
    reading = service.checked_reading(**job.reading)
    async with SessionLocal() as session:
        principal = await principal_of_user(session, job.admin_id)
        access = await permissions.require_workspace_access(
            session, principal, job.workspace_id, Role.ADMIN
        )
        # One command at a time for a workspace: two would each start an import of their own.
        await session.execute(
            select(Workspace.id).where(Workspace.id == job.workspace_id).with_for_update()
        )
        row = await session.scalar(
            select(AtlassianImport)
            .where(
                AtlassianImport.workspace_id == job.workspace_id,
                AtlassianImport.by_operator,
                AtlassianImport.server_path == str(path),
                AtlassianImport.state.in_(_OPEN),
            )
            .order_by(AtlassianImport.created_at.desc())
            .limit(1)
            .with_for_update()
        )
        if row is not None and not row.targets:
            # It wrote nothing: begin again, from a backup that may be another by now.
            if row.state is AtlassianImportState.FAILED or row.reading != reading:
                await service.cancel(session, row)
                row = None
        elif row is not None and row.state is AtlassianImportState.FAILED:
            await service.confirm(session, principal, row)
        elif row is not None:
            # Somebody asks for it again: what stopped it before does not count.
            row.attempts = 0
        if row is None:
            row = await service.create_from_path(
                session, access, path, job.attachments, **job.reading
            )
        import_id = row.id
        await session.commit()
        return import_id


async def _confirm(job: Job, import_id: uuid.UUID, say: Callable[[str], None]) -> None:
    async with SessionLocal() as session:
        principal = await principal_of_user(session, job.admin_id)
        row = await session.get_one(AtlassianImport, import_id)
        chosen = _chosen(job, row)
        people = {
            person["id"]: job.authors[person["username"].lower()]
            for person in row.analysis["people"]
            # An address says it better.
            if person["id"] not in row.choices["people"]
            and person["username"].lower() in job.authors
        }
        accepted = service.MUST_ACCEPT if job.accept_unknown else ()
        await service.change(
            session,
            principal,
            row,
            people=people,
            places=chosen,
            accept=accepted,
            people_active=job.people_active,
        )
        if job.language is not None:
            row.choices = {**row.choices, "language": job.language}
            # Confirming reads the row again.
            await session.flush()
        if service.unsaid(row) and not job.people_active:
            say(
                f"The backup names {len(row.analysis['people'])} people and does not say who of "
                "them had left: none of them comes in. If all of them could still log in, say so "
                "before it starts: --people-still-active, or people_still_active = true in the "
                "file of a batch"
            )
        if service.to_accept(row):
            raise Refused(
                "Some restrictions of the backup do not say which page they are for, so more "
                "people may read those pages here than there. Run syna atlassian analyse to see "
                "how many. To go on all the same, say so: --accept-unknown-restrictions, or "
                "accept_unknown_restrictions = true in the file of a batch"
            )
        await service.confirm(session, principal, row)
        await session.commit()


def _chosen(job: Job, row: AtlassianImport) -> dict[str, dict[str, Any] | None]:
    """The spaces or projects to bring in, each with where it goes; None for those that stay."""
    listed = {place["id"]: place for place in row.analysis["places"]}
    proposed = row.choices["places"]
    level = next((one["level_rank"] for one in proposed.values()), None)
    by_key = {place["key"].casefold(): id for id, place in listed.items()}
    named = [*(job.places or ()), *(key for key in job.open_places if key != "*")]
    if unknown := [key for key in named if key.casefold() not in by_key]:
        raise Refused(f"The backup has no {', '.join(unknown)}: it has {', '.join(sorted(by_key))}")
    if job.places is not None:
        wanted = {by_key[key.casefold()] for key in job.places}
    else:
        wanted = set(listed if job.everything else proposed)
    if not wanted:
        raise Refused("There is nothing to bring in: name the spaces or projects, or pass --all")
    opened = {by_key[key.casefold()] for key in job.open_places if key != "*"}
    if "*" in job.open_places:
        opened |= wanted
    return {
        id: {
            **(
                proposed.get(id)
                or {"name": place["name"][:120] or place["key"], "level_rank": level or 0}
            ),
            "open": id in opened,
        }
        if id in wanted
        else None
        for id, place in listed.items()
    }


class _telling:
    """Says how far an import is, every few seconds."""

    def __init__(self, import_id: uuid.UUID, say: Say, every: float = 5) -> None:
        self.import_id, self.say, self.every = import_id, say, every
        self._task: asyncio.Task[None] | None = None

    async def _tell(self) -> None:
        said = None
        while True:
            await asyncio.sleep(self.every)
            async with SessionLocal() as session:
                progress = await session.scalar(
                    select(AtlassianImport.progress).where(AtlassianImport.id == self.import_id)
                )
            if progress and progress != said:
                said = progress
                self.say(f"{progress['phase']}: {progress['done']} of {progress['total']}")

    async def __aenter__(self) -> None:
        self._task = asyncio.ensure_future(self._tell())

    async def __aexit__(self, *_: object) -> None:
        assert self._task is not None
        self._task.cancel()
        await asyncio.gather(self._task, return_exceptions=True)


# --- People -----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Row:
    """Somebody of a customer. ``username``: how the source calls them, to sign what they wrote
    when it has no address for them. It never opens anything: that is by address alone."""

    email: str
    role: Role = Role.EDITOR
    username: str | None = None


@dataclass(slots=True)
class Joined:
    joined: list[str] = field(default_factory=list)
    invited: list[str] = field(default_factory=list)
    # The links of the invitations nobody was sent, by address.
    links: dict[str, str] = field(default_factory=dict)
    authors: dict[str, uuid.UUID] = field(default_factory=dict)


def read_people(path: Path) -> list[Row]:
    """A CSV with a line of titles: ``email``, and if wanted ``role`` (admin, editor or viewer)
    and ``username``. Anything else in it is left alone."""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise Refused(f"{path} cannot be read as UTF-8 text") from exc
    first = text.partition("\n")[0]
    reader = csv.DictReader(text.splitlines(), delimiter=";" if ";" in first else ",")
    titles = {title.strip().lower(): title for title in reader.fieldnames or () if title}
    if "email" not in titles:
        raise Refused(f"{path} has no column named email")
    found: dict[str, Row] = {}
    for number, line in enumerate(reader, 2):
        values = {name: (line.get(title) or "").strip() for name, title in titles.items()}
        email = address(values["email"])
        if email is None:
            raise Refused(f"{path}, line {number}: this is not an address")
        role = values.get("role", "").lower() or Role.EDITOR
        if role not in _ROLES:
            raise Refused(f"{path}, line {number}: the role is admin, editor or viewer")
        if email in found:
            raise Refused(f"{path}, line {number}: this address is there twice")
        found[email] = Row(email, Role(role), values.get("username", "").lower() or None)
    return list(found.values())


async def bring_people(workspace_id: uuid.UUID, admin_id: uuid.UUID, rows: Sequence[Row]) -> Joined:
    """Who has an account here joins the workspace; who has none is invited, by mail when the
    instance sends any. Who is in already, or was invited, is left as they are."""
    result = Joined()
    async with SessionLocal() as session:
        principal = await principal_of_user(session, admin_id)
        actor = await permissions.require_workspace_access(
            session, principal, workspace_id, Role.ADMIN
        )
        await session.execute(
            select(Workspace.id).where(Workspace.id == workspace_id).with_for_update(key_share=True)
        )
        level = await session.scalar(
            select(Project.default_level_rank).where(
                Project.workspace_id == workspace_id, Project.is_default
            )
        )
        accounts = {
            row.email: row.id
            for row in await session.execute(
                select(User.email, User.id).where(User.email.in_([row.email for row in rows]))
            )
        }
        members = set(
            await session.scalars(
                select(WorkspaceMember.user_id).where(WorkspaceMember.workspace_id == workspace_id)
            )
        )
        waiting = set(
            await session.scalars(
                select(Invite.email).where(
                    Invite.workspace_id == workspace_id,
                    Invite.accepted_at.is_(None),
                    Invite.expires_at > func.now(),
                )
            )
        )
        new = []
        with events.acting_as(admin_id, None):
            for row in rows:
                user_id = accounts.get(row.email)
                if user_id is not None:
                    if row.username:
                        result.authors[row.username] = user_id
                    if user_id not in members:
                        permissions.ensure_can_grant(
                            actor, role=row.role, clearance_rank=level or 0
                        )
                        await memberships.join(
                            session, workspace_id, user_id, role=row.role, clearance_rank=level or 0
                        )
                        new.append(user_id)
                        result.joined.append(row.email)
                elif row.email not in waiting:
                    made = await invites.create_invites(
                        session,
                        actor,
                        emails=[row.email],
                        role=row.role,
                        clearance_rank=level or 0,
                        projects=[],
                    )
                    for one in made.invites:
                        result.invited.append(one.email)
                        if not one.emailed:
                            result.links[one.email] = one.link
            if new:
                await memberships.announce_many(
                    session, workspace_id, new, reason="atlassian_import"
                )
        await session.commit()
    return result


# --- A batch ----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Source:
    backup: Path
    attachments: Path | None = None


@dataclass(frozen=True, slots=True)
class Customer:
    name: str
    workspace: str
    backups: tuple[Source, ...]
    people: Path | None = None
    places: tuple[str, ...] | None = None
    everything: bool = False
    open_places: tuple[str, ...] = ()
    # Of the document, and of the few words the import adds.
    language: str | None = None
    reading: Mapping[str, Any] = field(default_factory=dict)
    accept_unknown: bool = False
    people_active: bool = False


@dataclass(frozen=True, slots=True)
class Batch:
    integrator: str
    admin: str
    output: Path
    customers: tuple[Customer, ...]
    # The same file for two of them: right for a trial, a disaster by mistake.
    warnings: tuple[str, ...] = ()


_SLUG = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")


def read_batch(path: Path) -> Batch:
    """The file of a batch, checked whole before anything starts. Its paths are from where it
    is."""
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except OSError as exc:
        raise Refused(f"{path} cannot be read") from exc
    except tomllib.TOMLDecodeError as exc:
        raise Refused(f"{path}: {exc}") from exc
    root = path.resolve().parent
    _only(data, {"integrator", "admin", "output", "language", "customer"}, str(path))
    listed = data.get("customer")
    if not isinstance(listed, list) or not listed:
        raise Refused(f"{path} has no [[customer]]")
    language = data.get("language")
    customers = tuple(_customer(one, root, language) for one in listed)
    for what in ("name", "workspace"):
        counts = Counter(getattr(customer, what).lower() for customer in customers)
        if twice := [name for name, count in counts.items() if count > 1]:
            raise Refused(f"Two customers have the same {what}: {', '.join(twice)}")
    used = Counter(source.backup.resolve() for c in customers for source in c.backups)
    return Batch(
        integrator=_text(data, "integrator", str(path)),
        admin=_text(data, "admin", str(path)),
        output=root / _text(data, "output", str(path)),
        customers=customers,
        warnings=tuple(
            f"{backup.name} is given to {count} customers"
            for backup, count in used.items()
            if count > 1
        ),
    )


def _only(data: Mapping[str, Any], known: set[str], where: str) -> None:
    if unknown := data.keys() - known:
        raise Refused(f"{where}: {', '.join(sorted(unknown))} is not something it can say")


def _text(data: Mapping[str, Any], name: str, where: str) -> str:
    value = data.get(name)
    if not isinstance(value, str) or not value.strip():
        raise Refused(f"{where}: {name} is missing")
    return value.strip()


def _keys(data: Mapping[str, Any], name: str, where: str) -> tuple[str, ...] | None:
    value = data.get(name)
    if value is None:
        return None
    if not isinstance(value, list) or not all(isinstance(key, str) for key in value):
        raise Refused(f"{where}: {name} is a list of keys")
    return tuple(value)


def _customer(data: Any, root: Path, language: str | None) -> Customer:
    if not isinstance(data, dict):
        raise Refused("A [[customer]] is a table")
    name = _text(data, "name", "A [[customer]]")
    _only(
        data,
        {
            "name",
            "workspace",
            "backups",
            "people",
            "places",
            "all",
            "open",
            "language",
            "timezone",
            "nested_groups",
            "accept_unknown_restrictions",
            "people_still_active",
        },
        name,
    )
    workspace = _text(data, "workspace", name)
    if not _SLUG.fullmatch(workspace) or len(workspace) > 60:
        raise Refused(f"{name}: workspace is an address, as alfa-spa: a-z, 0-9 and dashes")
    backups = data.get("backups")
    if not isinstance(backups, list) or not backups:
        raise Refused(f"{name}: backups is a list, with at least one")
    sources = []
    for one in backups:
        if isinstance(one, str):
            one = {"path": one}
        if not isinstance(one, dict):
            raise Refused(f"{name}: a backup is a path, or a table with path and attachments")
        _only(one, {"path", "attachments"}, name)
        apart = one.get("attachments")
        sources.append(
            Source(root / _text(one, "path", name), root / apart if apart is not None else None)
        )
    stems = Counter(source.backup.stem for source in sources)
    if twice := [stem for stem, count in stems.items() if count > 1]:
        raise Refused(f"{name}: two backups are called {twice[0]}, as their documents would be")
    language = data.get("language", language)
    if language not in (None, "en", "it"):
        raise Refused(f"{name}: language is en or it")
    people = data.get("people")
    try:
        reading = service.checked_reading(data.get("timezone"), data.get("nested_groups"))
    except ApiError as exc:
        raise Refused(f"{name}: {exc.detail}") from exc
    return Customer(
        name=name,
        workspace=workspace,
        backups=tuple(sources),
        people=root / people if people is not None else None,
        places=_keys(data, "places", name),
        everything=data.get("all") is True,
        open_places=_keys(data, "open", name) or (),
        language=language,
        reading=reading,
        accept_unknown=data.get("accept_unknown_restrictions") is True,
        people_active=data.get("people_still_active") is True,
    )


@dataclass(slots=True)
class Result:
    customer: str
    workspace: str
    backup: str
    # "done", "failed" or "waiting" when it was not reached.
    state: str = "waiting"
    counts: dict[str, int] = field(default_factory=dict)
    document: str | None = None
    error: str | None = None


class _Memory:
    """What of a batch is done, in a file beside its documents. It is written over whole, so
    that who stops it in the middle finds the last one."""

    def __init__(self, path: Path) -> None:
        self.path = path
        try:
            self.done: dict[str, dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            self.done = {}
        except ValueError as exc:
            raise Refused(f"{path} is damaged: move it away to start the batch again") from exc

    def note(self, key: str, **values: Any) -> None:
        self.done[key] = {**self.done.get(key, {}), **values}
        _write_private(self.path, json.dumps(self.done, indent=1))


def _write_private(path: Path, text: str) -> None:
    partial = path.with_name(f".{path.name}.part")
    with os.fdopen(os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as handle:
        handle.write(text)
    partial.replace(path)


async def run_batch(batch: Batch, say: Say = _quiet) -> list[Result]:
    """Every customer of a batch, one after the other. What fails is in the result of its
    customer and stops nobody else."""
    async with SessionLocal() as session:
        admin = await auth.get_user_by_email(session, batch.admin.lower())
        if admin is None:
            raise Refused(f"No account has the email {batch.admin}")
        admin_id = admin.id
    await asyncio.to_thread(batch.output.mkdir, parents=True, exist_ok=True)
    memory = _Memory(batch.output / STATE_FILE)
    results = []
    for customer in batch.customers:
        for source in customer.backups:
            result = Result(customer.name, customer.workspace, source.backup.name)
            results.append(result)
            try:
                await _bring(batch, customer, source, admin_id, memory, result, say)
            except (Refused, ArchiveRejected) as exc:
                result.state, result.error = "failed", str(exc)
            except ApiError as exc:
                result.state, result.error = "failed", str(exc.detail)
            except Exception as exc:
                # Its words may quote what is in the backup: the log of this machine has where.
                log.error("%s failed: %s", customer.workspace, type(exc).__name__, exc_info=exc)
                result.state, result.error = "failed", f"unexpected: {type(exc).__name__}"
            say(f"{customer.name}, {source.backup.name}: {result.error or result.state}")
    text = json.dumps([asdict(one) for one in results], ensure_ascii=False, indent=1)
    _write_private(batch.output / RESULTS_FILE, text)
    return results


async def _bring(
    batch: Batch,
    customer: Customer,
    source: Source,
    admin_id: uuid.UUID,
    memory: _Memory,
    result: Result,
    say: Say,
) -> None:
    if not await asyncio.to_thread(source.backup.exists):
        raise Refused(f"There is no backup at {source.backup}")
    # The same file, and not another that took its place.
    print_ = await asyncio.to_thread(fingerprint, source.backup)
    key = f"{customer.workspace}/{print_}"
    noted = memory.done.get(key, {})
    folder = batch.output / customer.workspace / source.backup.stem
    if not (noted.get("document") and await asyncio.to_thread(folder.exists)):
        workspace_id = await _workspace(customer, admin_id)
        authors = await _people(batch, customer, workspace_id, admin_id)
        ended = await _ended(noted.get("import_id"))
        if ended is None:
            job = Job(
                workspace_id=workspace_id,
                admin_id=admin_id,
                backup=source.backup,
                attachments=source.attachments,
                places=customer.places,
                everything=customer.everything,
                open_places=customer.open_places,
                authors=authors,
                reading=customer.reading,
                accept_unknown=customer.accept_unknown,
                people_active=customer.people_active,
                language=customer.language,
            )
            ended = await bring_in(
                job,
                lambda text: say(f"{customer.name}: {text}"),
                started=lambda id: memory.note(key, import_id=str(id)),
            )
        say(f"{customer.name}: counting again, for the parity document")
        about = parity.About(batch.integrator, customer.name, customer.language or "en")
        path = await parity.make(
            ended.import_id, source.backup, folder, about, apart=source.attachments
        )
        memory.note(key, document=str(path.relative_to(batch.output)))
    result.document = memory.done[key]["document"]
    result.counts = await asyncio.to_thread(parity.states_of, batch.output / result.document)
    result.state = "done"


async def _ended(import_id: str | None) -> Ended | None:
    """An import that ended before, when only its document is missing."""
    if import_id is None:
        return None
    async with SessionLocal() as session:
        row = await session.get(AtlassianImport, uuid.UUID(import_id))
        if row is None or row.state is not AtlassianImportState.DONE:
            return None
        return Ended(row.id, row.report)


async def _workspace(customer: Customer, admin_id: uuid.UUID) -> uuid.UUID:
    """The workspace of a customer, made for the admin when it is not there."""
    async with SessionLocal() as session:
        found = await session.scalar(
            select(Workspace).where(Workspace.slug == customer.workspace).with_for_update()
        )
        if found is not None:
            principal = await principal_of_user(session, admin_id)
            await permissions.require_workspace_access(session, principal, found.id, Role.ADMIN)
            if found.kind is WorkspaceKind.PERSONAL:
                raise Refused("A personal workspace cannot be that of a customer")
            return found.id
        made = await workspaces.create_workspace(
            session,
            name=customer.name[:120],
            kind=WorkspaceKind.COMPANY,
            owner_id=admin_id,
            slug=customer.workspace,
        )
        workspace_id = made.id
        await session.commit()
        return workspace_id


async def _people(
    batch: Batch, customer: Customer, workspace_id: uuid.UUID, admin_id: uuid.UUID
) -> dict[str, uuid.UUID]:
    if customer.people is None:
        return {}
    rows = await asyncio.to_thread(read_people, customer.people)
    result = await bring_people(workspace_id, admin_id, rows)
    if result.links:
        folder = batch.output / customer.workspace
        await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread(keep_links, folder / "invitations.csv", result.links)
    return result.authors


def keep_links(path: Path, links: Mapping[str, str]) -> None:
    """The invitations nobody was sent, for the operator alone: a link lets in who has it."""
    before = path.read_text(encoding="utf-8") if path.exists() else "email,link\n"
    _write_private(path, before + "".join(f"{email},{link}\n" for email, link in links.items()))


def table(results: Iterable[Result]) -> str:
    """How it went, for a terminal."""
    states = ("same", "changed", "missing", "altered", "unreported")
    rows = [["customer", "backup", "state", *states, "document or reason"]]
    for one in results:
        counts = [str(one.counts.get(state, 0)) if one.counts else "-" for state in states]
        rows.append([one.customer, one.backup, one.state, *counts, one.document or one.error or ""])
    widths = [max(len(row[at]) for row in rows) for at in range(len(rows[0]) - 1)]
    lines = []
    for row in rows:
        cells = [
            cell.rjust(width) if at > 2 else cell.ljust(width)
            for at, (cell, width) in enumerate(zip(row, widths, strict=False))
        ]
        lines.append("  ".join([*cells, row[-1]]).rstrip())
    return "\n".join(lines)


__all__ = ["Batch", "Ended", "Job", "Refused", "bring_in", "read_batch", "run_batch", "table"]
