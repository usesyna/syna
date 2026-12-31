"""Imports of Confluence and Jira: where a backup comes from, what is in it, the choices of
the admin, confirm, remove (as ``syna.slack_import.service``, whose rules these are).

Who started an import reads what is in its backup; another admin of the workspace sees that it
exists and may remove it. Matching a person to a member gives what they wrote an author; who
reads is told by the address of their account alone (``people``), the admin included.
Functions add and flush; the caller commits.
"""

import asyncio
import contextlib
import hashlib
import shutil
import tempfile
import uuid
from collections.abc import AsyncIterator, Callable, Collection, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any
from zoneinfo import available_timezones

from fastapi import UploadFile, status
from sqlalchemy import ColumnElement, and_, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, jobs, permissions

# Pages before the storage, which imports them: a process of a run starts from here.
from syna import pages as _pages_first  # noqa: F401
from syna.atlassian_import.archive import Index, fingerprint, open_archive
from syna.atlassian_import.ids import object_id
from syna.atlassian_import.model import Backup
from syna.atlassian_import.models import (
    AtlassianImport,
    AtlassianImportState,
    AtlassianObject,
    AtlassianReader,
    Product,
)
from syna.atlassian_import.people import (
    People,
    accounts_by_address,
    address,
    barred,
    entrance_of,
    status_assumed,
)
from syna.auth.principal import Principal
from syna.config import get_settings
from syna.errors import ApiError
from syna.imports.archive import Limits
from syna.permissions import Role, WorkspaceAccess
from syna.storage import service as storage
from syna.storage.backend import BlobNotFound, get_storage
from syna.storage.models import Attachment
from syna.workspaces import hold
from syna.workspaces.models import Group, GroupMember, Project
from syna.workspaces.service import ensure_level_exists

if TYPE_CHECKING:
    from syna.atlassian_import.run import Writer

State = AtlassianImportState

ANALYZE_TASK = "atlassian_import.analyze"
RUN_TASK = "atlassian_import.run"
REMOVE_TASK = "atlassian_import.remove"
PARITY_TASK = "atlassian_import.parity"
TASKS = {State.ANALYZING: ANALYZE_TASK, State.RUNNING: RUN_TASK, State.REMOVING: REMOVE_TASK}
# Work that made no progress for this long is started again.
STALE = timedelta(minutes=10)
# A backup nobody confirmed, or whose import failed and was not resumed, is dropped then.
ARCHIVE_RETENTION = timedelta(days=14)
# What the backup leaves out that may open something to more people than there: nothing is
# written until the admin says that they know.
MUST_ACCEPT = ("restriction.unknown_page",)
# Of the folder of the server, how many files are shown.
MAX_SERVER_FILES = 500


class Failed(Exception):
    """Stops the work with a reason, a code the client translates."""


def writer(product: Product | None) -> "Writer":
    if product is Product.CONFLUENCE:
        from syna.atlassian_import.confluence.write import ConfluenceWriter

        return ConfluenceWriter()
    from syna.atlassian_import.jira.write import JiraWriter

    return JiraWriter()


# --- The backup -------------------------------------------------------------


def _read_confluence(
    path: Path,
    index: Path,
    limits: Limits,
    files: Path | None,
    *,
    timezone: str | None = None,
    nested_groups: bool | None = None,
) -> Backup:
    from syna.atlassian_import.confluence.backup import open_backup

    return open_backup(path, index, limits, files, timezone=timezone, nested_groups=nested_groups)


def _read_jira(
    path: Path,
    index: Path,
    limits: Limits,
    files: Path | None,
    *,
    timezone: str | None = None,
    nested_groups: bool | None = None,
) -> Backup:
    from syna.atlassian_import.jira.backup import open_backup

    return open_backup(path, index, limits, files, timezone=timezone, nested_groups=nested_groups)


# What opens a backup of each product: its path, a folder of its own for the index, which is
# read again when it is already there, the limits, and the folder of the attachments. By name,
# what the admin said of how to read it (``AtlassianImport.reading``).
readers: dict[Product, Callable[..., Backup]] = {
    Product.CONFLUENCE: _read_confluence,
    Product.JIRA: _read_jira,
}


@dataclass(frozen=True, slots=True)
class Place:
    """Where a backup is on this machine, for another process to open it too."""

    product: Product
    path: Path
    index: Path
    limits: Limits
    files: Path | None
    reading: Mapping[str, Any]

    def open(self) -> Backup:
        reader = readers[self.product]
        return reader(self.path, self.index, self.limits, self.files, **self.reading)


def limits() -> Limits:
    settings = get_settings()
    return Limits(
        max_files=settings.atlassian_import_max_files,
        max_unpacked_bytes=settings.atlassian_import_max_unpacked_mb * 2**20,
    )


def product_of(path: Path, folder: Path | None = None) -> Product:
    """Of which product a backup is, by the names in it. ``folder``: where to keep the list of
    them, which takes a while to read."""
    if folder is None:
        with tempfile.TemporaryDirectory() as own:
            return product_of(path, Path(own))
    index = Index.of(folder, "names", "", fingerprint(path))
    try:
        archive = open_archive(path, index, limits())
        try:
            for name, product in _TELLING.items():
                if archive.find(name) is not None:
                    return product
        finally:
            archive.close()
    finally:
        index.close()
    raise Failed("not_a_backup")


# The file that only a backup of this product has.
_TELLING = {
    "exportDescriptor.properties": Product.CONFLUENCE,
    "activeobjects.xml": Product.JIRA,
    "entities.xml": Product.JIRA,
}


def work_folder(import_id: uuid.UUID) -> Path:
    return get_settings().atlassian_import_work_dir / str(import_id)


def recounting(import_id: uuid.UUID) -> ColumnElement[int]:
    """The lock of who makes a document of parity in that folder, for as long as its transaction
    lasts: it goes with who is killed, and the folder does not."""
    return func.hashtextextended(f"atlassian_recount:{import_id}", 0)


def server_folder(workspace_id: uuid.UUID) -> Path | None:
    """Where the operator leaves the backups of a workspace, when they named a folder. One for
    each workspace: its admins find in it nothing of the others."""
    root = get_settings().atlassian_import_dir
    return root / str(workspace_id) if root is not None else None


def server_file(workspace_id: uuid.UUID, name: str) -> Path | None:
    """A file or folder of it; None for what is not there or would leave it."""
    root = server_folder(workspace_id)
    if root is None or "\0" in name:
        return None
    root = root.resolve()
    found = (root / name).resolve()
    return found if found != root and found.is_relative_to(root) and found.exists() else None


@dataclass(frozen=True, slots=True)
class ServerFile:
    name: str
    # None for a folder.
    size_bytes: int | None
    modified_at: float


async def server_files(workspace_id: uuid.UUID) -> tuple[str | None, list[ServerFile]]:
    """The folder of the workspace on the server, and what may be a backup in it."""
    folder = server_folder(workspace_id)
    if folder is None:
        return None, []
    return str(folder), await asyncio.to_thread(_listed, folder)


def _listed(folder: Path) -> list[ServerFile]:
    found = []
    try:
        entries = sorted(folder.iterdir(), key=lambda path: path.name)
    except OSError:
        # The operator did not make it yet.
        return []
    for path in entries:
        if path.name.startswith(".") or not (path.is_dir() or path.is_file()):
            continue
        stat = path.stat()
        found.append(ServerFile(path.name, None if path.is_dir() else stat.st_size, stat.st_mtime))
    return found[:MAX_SERVER_FILES]


def _on_server(row: AtlassianImport, path: str) -> Path | None:
    if row.by_operator:
        return Path(path) if Path(path).exists() else None
    return server_file(row.workspace_id, path)


async def _local(session: AsyncSession, row: AtlassianImport, folder: Path) -> Path:
    """The backup as a file of this machine."""
    if row.server_path is not None:
        path = await asyncio.to_thread(_on_server, row, row.server_path)
        if path is None:
            raise Failed("archive_gone")
        return path
    attachment = await session.get(Attachment, row.archive_id) if row.archive_id else None
    if attachment is None:
        raise Failed("archive_gone")
    path = folder / "backup.zip"
    if path.exists() and path.stat().st_size == attachment.size_bytes:
        return path
    partial = path.with_suffix(".part")
    try:
        with partial.open("wb") as handle:
            async for chunk in await get_storage().open(attachment.storage_key):
                await asyncio.to_thread(handle.write, chunk)
    except BlobNotFound:
        raise Failed("archive_gone") from None
    partial.rename(path)
    return path


async def local_backup(session: AsyncSession, row: AtlassianImport) -> tuple[Path, Path | None]:
    """The backup on this machine, and the folder of its attachments when it is apart."""
    folder = work_folder(row.id)
    await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)
    path = await _local(session, row, folder)
    files = None
    if row.files_path is not None:
        files = await asyncio.to_thread(_on_server, row, row.files_path)
        if files is None:
            raise Failed("files_gone")
    return path, files


@asynccontextmanager
async def open_backup(
    session: AsyncSession, row: AtlassianImport
) -> AsyncIterator[tuple[Backup, Place]]:
    path, files = await local_backup(session, row)
    folder = work_folder(row.id)
    product = row.product or await asyncio.to_thread(product_of, path, folder)
    place = Place(product, path, folder / "index", limits(), files, row.reading)
    backup = await asyncio.to_thread(place.open)
    try:
        yield backup, place
    finally:
        await asyncio.to_thread(backup.close)


def site_of(backup: Backup, analysis: Mapping[str, Any]) -> str:
    """Which site a backup is of: its address, or, when the backup does not say it, the oldest
    space or project it has, which a later backup has too."""
    if backup.base_url:
        site = backup.base_url.partition("://")[2].partition("?")[0].strip("/").lower()
        if site:
            return site if len(site) <= 255 else hashlib.sha256(site.encode()).hexdigest()
    places = analysis["places"]
    first = min(places, key=lambda one: (len(one["id"]), one["id"]), default=None)
    named = f"{first['id']}:{first['key']}" if first else "empty"
    return f"{backup.product}:{named}"[:255]


def survey(
    writer: "Writer", backup: Backup, place: Place, accounts: Mapping[str, uuid.UUID]
) -> dict[str, Any]:
    """What a backup holds, for the admin to choose from. ``accounts``: of the workspace, by
    their address, for what an import would lose of it."""
    from syna.atlassian_import import analysis

    entrance, shut = entrance_of(backup), barred(backup)
    return {
        "product_version": backup.product_version,
        "scope": backup.scope,
        "base_url": backup.base_url,
        "taken_at": backup.created_at.isoformat() if backup.created_at else None,
        "people": [
            {
                "id": person.key,
                "username": person.username,
                "name": person.name,
                "email": address(person.email),
                "active": person.active,
                "barred": person.key in shut,
            }
            for person in backup.people()
        ],
        "groups": [
            {"name": group.name, "people": sorted(group.members), "known": group.known}
            for group in backup.groups()
        ],
        "entrance": entrance.dump() if entrance else None,
        "status_assumed": status_assumed(backup),
        **analysis.losses(place, backup, accounts),
        **writer.survey(backup),
    }


async def matched_groups(
    session: AsyncSession, row: AtlassianImport
) -> dict[str, dict[str, uuid.UUID]]:
    """The groups of the source the admin said by hand, each with who was in the one of here
    when the import was confirmed, by address. Who left since is not among them."""
    emails = {id: email for email, id in (await _accounts(session, row)).items()}
    return {
        name: {emails[id]: id for id in map(uuid.UUID, members) if id in emails}
        for name, members in row.choices.get("members", {}).items()
    }


async def members_of_groups(
    session: AsyncSession, group_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, list[uuid.UUID]]:
    found: dict[uuid.UUID, list[uuid.UUID]] = {id: [] for id in group_ids}
    for group_id, user_id in await session.execute(
        select(GroupMember.group_id, GroupMember.user_id)
        .where(
            GroupMember.group_id.in_(group_ids),
            or_(GroupMember.ends_at.is_(None), GroupMember.ends_at > func.now()),
        )
        .order_by(GroupMember.user_id)
    ):
        found[group_id].append(user_id)
    return found


async def _accounts(session: AsyncSession, row: AtlassianImport) -> dict[str, uuid.UUID]:
    return await accounts_by_address(session, row.workspace_id)


async def people_of(
    session: AsyncSession,
    row: AtlassianImport,
    backup: Backup,
    matched: Mapping[str, Mapping[str, uuid.UUID]] = MappingProxyType({}),
) -> People:
    """``matched``: of :func:`matched_groups`."""
    chosen = {key: uuid.UUID(user_id) for key, user_id in row.choices["people"].items()}
    present = await permissions.members_with_access(session, row.workspace_id, set(chosen.values()))
    by_address = await _accounts(session, row)
    kept = {key: user_id for key, user_id in chosen.items() if user_id in present}
    said = row.choices.get("people_active", False)
    return await asyncio.to_thread(
        lambda: People(
            backup.people(),
            backup.groups(),
            by_address,
            kept,
            matched,
            entrance_of(backup),
            barred=barred(backup),
            unsaid=not said and status_assumed(backup),
        )
    )


# --- Its life ---------------------------------------------------------------


def not_found() -> ApiError:
    return ApiError(status.HTTP_404_NOT_FOUND, "atlassian_import.not_found", "Import not found")


def _file_not_found() -> ApiError:
    return ApiError(
        status.HTTP_404_NOT_FOUND,
        "atlassian_import.file_not_found",
        "This backup is not in the folder of the workspace on the server",
    )


def _conflict(code: str, detail: str) -> ApiError:
    return ApiError(status.HTTP_409_CONFLICT, f"atlassian_import.{code}", detail)


def not_waiting() -> ApiError:
    return _conflict("not_waiting", "Only an import that is not confirmed yet can change")


async def log_step(session: AsyncSession, row: AtlassianImport, verb: str, **metadata: Any) -> None:
    await events.emit(
        session,
        f"atlassian_import.{verb}",
        workspace_id=row.workspace_id,
        target_type="atlassian_import",
        target_id=row.id,
        metadata=metadata,
        actor_user_id=row.created_by_id if verb in ("complete", "fail", "parity") else None,
    )


def set_state(row: AtlassianImport, state: AtlassianImportState) -> None:
    row.state = state
    row.attempts = 0
    row.state_changed_at = datetime.now(UTC)


async def enqueue(session: AsyncSession, row: AtlassianImport) -> None:
    if row.by_operator:
        return
    task = TASKS[row.state]
    await jobs.enqueue(session, task, import_id=row.id, idempotency_key=f"{task}:{row.id}")


async def lock(session: AsyncSession, row: AtlassianImport) -> None:
    await session.refresh(row, with_for_update=True)


async def advance(
    session: AsyncSession, import_id: uuid.UUID, state: AtlassianImportState, **values: Any
) -> bool:
    """Lock the import for a step of its work and record that it goes on; False once it is
    no longer in this state: the step then does nothing."""
    result = await session.execute(
        update(AtlassianImport)
        .where(AtlassianImport.id == import_id, AtlassianImport.state == state)
        .values(state_changed_at=func.now(), **values)
        .execution_options(synchronize_session=False)
    )
    return result.rowcount > 0


def upload_limit_bytes() -> int:
    return get_settings().atlassian_import_max_mb * 2**20


async def create(
    session: AsyncSession, access: WorkspaceAccess, upload: UploadFile, **reading: Any
) -> AtlassianImport:
    """``reading``: as :func:`checked_reading` takes it, here and below."""
    limit = upload_limit_bytes()
    if upload.size is not None and upload.size > limit:
        raise storage.too_large_error(limit)
    name = storage.safe_file_name(upload.filename)
    archive = await storage.create_owned_attachment(
        session,
        upload,
        workspace_id=access.workspace_id,
        user_id=access.user_id,
        file_name=name,
        content_type="application/zip",
        limit_bytes=limit,
    )
    return await _create(
        session,
        access,
        reading=reading,
        file_name=name,
        size_bytes=archive.size_bytes,
        archive_id=archive.id,
    )


async def create_from_server(
    session: AsyncSession,
    access: WorkspaceAccess,
    name: str,
    files: str | None = None,
    **reading: Any,
) -> AtlassianImport:
    """From a file, or a folder it was unpacked in, that the operator left for the workspace."""
    path = await asyncio.to_thread(server_file, access.workspace_id, name)
    if path is None:
        raise _file_not_found()
    if files is not None:
        folder = await asyncio.to_thread(server_file, access.workspace_id, files)
        if folder is None:
            raise _file_not_found()
    return await _create(
        session,
        access,
        file_name=path.name[:255],
        size_bytes=await asyncio.to_thread(_size, path),
        server_path=name,
        files_path=files,
        reading=reading,
    )


async def create_from_path(
    session: AsyncSession,
    access: WorkspaceAccess,
    path: Path,
    files: Path | None = None,
    **reading: Any,
) -> AtlassianImport:
    """From any file of this machine, for who is at its command line and for nobody else: no
    worker takes it, the caller runs it (``run.analyze``, ``run.run``)."""
    path = await asyncio.to_thread(path.resolve, True)
    if files is not None:
        files = await asyncio.to_thread(files.resolve, True)
    return await _create(
        session,
        access,
        file_name=path.name[:255],
        size_bytes=await asyncio.to_thread(_size, path),
        server_path=str(path),
        files_path=str(files) if files else None,
        by_operator=True,
        reading=reading,
    )


def _size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    return sum(one.stat().st_size for one in path.rglob("*") if one.is_file())


def checked_reading(
    timezone: str | None = None, nested_groups: bool | None = None
) -> dict[str, Any]:
    """What only the admin knows of how to read a backup (``AtlassianImport.reading``)."""
    if timezone and timezone not in available_timezones():
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "atlassian_import.timezone_unknown",
            "This is not the name of a time zone, such as Europe/Rome",
        )
    said = {"timezone": timezone or None, "nested_groups": nested_groups}
    return {name: value for name, value in said.items() if value is not None}


async def _create(
    session: AsyncSession, access: WorkspaceAccess, *, reading: dict[str, Any], **values: Any
) -> AtlassianImport:
    row = AtlassianImport(
        reading=checked_reading(**reading),
        workspace_id=access.workspace_id,
        created_by_id=access.user_id,
        state=State.ANALYZING,
        choices={"people": {}, "places": {}},
        targets={},
        cursor={},
        report={},
        **values,
    )
    session.add(row)
    await session.flush()
    await enqueue(session, row)
    await log_step(session, row, "create", size_bytes=row.size_bytes)
    return row


async def read_again(session: AsyncSession, row: AtlassianImport, **reading: Any) -> None:
    """Read the backup again in another way. What was chosen stays."""
    await lock(session, row)
    if row.targets or row.state not in (State.ANALYZED, State.FAILED):
        raise not_waiting()
    if row.archive_id is None and row.server_path is None:
        raise _conflict("archive_gone", "The uploaded backup is gone: upload it again")
    row.reading = checked_reading(**reading)
    # Accepted of what the last reading found.
    row.choices = {**row.choices, "accepted": []}
    row.error = None
    set_state(row, State.ANALYZING)
    await session.flush()
    await enqueue(session, row)
    await log_step(
        session,
        row,
        "read_again",
        timezone=row.reading.get("timezone"),
        nested_groups=row.reading.get("nested_groups"),
    )


async def list_imports(session: AsyncSession, workspace_id: uuid.UUID) -> list[AtlassianImport]:
    rows = await session.scalars(
        select(AtlassianImport)
        .where(
            AtlassianImport.workspace_id == workspace_id, AtlassianImport.state != State.CANCELLED
        )
        .order_by(AtlassianImport.created_at.desc(), AtlassianImport.id)
        .limit(50)
    )
    return list(rows)


async def get(
    session: AsyncSession, principal: Principal, import_id: uuid.UUID, *, own: bool = True
) -> AtlassianImport:
    """An import of a workspace the caller administers; with ``own``, only the caller's."""
    row = await session.get(AtlassianImport, import_id)
    access = (
        await permissions.get_workspace_access(session, principal, row.workspace_id)
        if row is not None
        else None
    )
    if row is None or access is None or not access.role.at_least(Role.ADMIN):
        raise not_found()
    if own and row.created_by_id != principal.user_id:
        raise not_found()
    return row


# --- Choices ----------------------------------------------------------------


def _place(place: Mapping[str, Any], level_rank: int) -> dict[str, Any]:
    return {"name": place["name"][:120].strip() or place["key"][:120], "level_rank": level_rank}


async def _default_level(session: AsyncSession, workspace_id: uuid.UUID) -> int:
    level = await session.scalar(
        select(Project.default_level_rank).where(
            Project.workspace_id == workspace_id, Project.is_default
        )
    )
    return level or 0


async def propose(session: AsyncSession, row: AtlassianImport) -> dict[str, Any]:
    """The choices an analyzed import starts from: people by address, and every space or
    project that is neither archived nor somebody's own, at the default level."""
    by_address = await _accounts(session, row)
    level = await _default_level(session, row.workspace_id)
    return {
        "people": {
            person["id"]: str(by_address[person["email"]])
            for person in row.analysis["people"]
            if person["email"] in by_address
        },
        "places": {
            place["id"]: _place(place, level)
            for place in row.analysis["places"]
            if not place.get("archived") and not place.get("personal")
        },
    }


async def change(
    session: AsyncSession,
    principal: Principal,
    row: AtlassianImport,
    *,
    people: Mapping[str, uuid.UUID | None] = MappingProxyType({}),
    places: Mapping[str, dict[str, Any] | None] = MappingProxyType({}),
    groups: Mapping[str, uuid.UUID | None] = MappingProxyType({}),
    accept: Collection[str] = (),
    people_active: bool | None = None,
    parity: bool | None = None,
) -> None:
    """Of a place: ``name``, ``level_rank``, and ``open``, whether it is for the whole
    workspace (``places.is_open``): never unless it is said here. ``groups``: which group of
    here one is that the backup names without saying who is in it. ``accept``: of
    :func:`to_accept`. ``people_active``: that the people of a backup which does not say who had
    left (``people.status_assumed``) could all still log in: until then none of them comes in.
    ``parity``: whether to make the document of parity after it."""
    await lock(session, row)
    if row.state is not State.ANALYZED:
        raise not_waiting()
    known = {person["id"] for person in row.analysis["people"]}
    offered = {place["id"] for place in row.analysis["places"]}
    unknown = {group["name"] for group in row.analysis["groups"] if not group["known"]}
    if not (people.keys() <= known and places.keys() <= offered and groups.keys() <= unknown):
        raise not_found()
    here = {group_id for group_id in groups.values() if group_id is not None}
    found = await session.scalars(
        select(Group.id).where(Group.workspace_id == row.workspace_id, Group.id.in_(here))
    )
    if set(found) != here:
        raise ApiError(
            status.HTTP_404_NOT_FOUND, "atlassian_import.group_not_found", "Group not found"
        )
    chosen = {user_id for user_id in people.values() if user_id is not None}
    if await permissions.members_with_access(session, row.workspace_id, chosen) != chosen:
        raise ApiError(
            status.HTTP_404_NOT_FOUND, "atlassian_import.member_not_found", "Member not found"
        )
    choices = {**row.choices}
    for kind, changes in (("people", people), ("places", places), ("groups", groups)):
        choices[kind] = {**row.choices.get(kind, {})}
        for key, value in changes.items():
            if value is None:
                choices[kind].pop(key, None)
            else:
                choices[kind][key] = value if kind == "places" else str(value)
    if parity is not None:
        choices["parity"] = parity
    if people_active is not None:
        choices["people_active"] = people_active
    if accept:
        accepted = {*row.choices.get("accepted", ()), *accept}
        choices["accepted"] = [code for code in MUST_ACCEPT if code in accepted]
    await _check_levels(session, principal, row, choices["places"])
    row.choices = choices
    await session.flush()


async def _check_levels(
    session: AsyncSession, principal: Principal, row: AtlassianImport, places: dict[str, Any]
) -> None:
    access = await permissions.require_workspace_access(
        session, principal, row.workspace_id, Role.ADMIN
    )
    for level_rank in sorted({place["level_rank"] for place in places.values()}):
        await ensure_level_exists(session, row.workspace_id, level_rank)
        permissions.ensure_can_assign_level(access, level_rank)


def unsaid(row: AtlassianImport) -> bool:
    """Whether the backup does not say who could still log in: the admin is asked."""
    return bool((row.analysis or {}).get("status_assumed"))


def to_accept(row: AtlassianImport) -> list[str]:
    """What the admin has to accept before this import may write (``MUST_ACCEPT``)."""
    lost = {one["code"] for one in (row.analysis or {}).get("losses", ())}
    accepted = row.choices.get("accepted", ())
    return [code for code in MUST_ACCEPT if code in lost and code not in accepted]


async def confirm(session: AsyncSession, principal: Principal, row: AtlassianImport) -> None:
    """Start writing, or resume an import that failed."""
    await lock(session, row)
    if row.state not in (State.ANALYZED, State.FAILED) or row.analysis is None:
        raise _conflict("not_waiting", "This import was already started")
    if row.archive_id is None and row.server_path is None:
        raise _conflict("archive_gone", "The uploaded backup is gone: upload it again")
    chosen = row.choices["places"]
    if not chosen:
        raise _conflict("nothing_chosen", "Choose at least one space or project")
    if to_accept(row):
        raise _conflict(
            "not_accepted",
            "This backup does not say of which page some restrictions are: accept it first",
        )
    await _check_levels(session, principal, row, chosen)
    if not row.targets:
        row.targets = await _targets(session, row, chosen)
        groups = {name: uuid.UUID(id) for name, id in row.choices.get("groups", {}).items()}
        members = await members_of_groups(session, set(groups.values()))
        row.choices = {
            **row.choices,
            "members": {name: [str(one) for one in members[id]] for name, id in groups.items()},
        }
    row.error = None
    total = sum(p.get("elements", 0) for p in row.analysis["places"] if p["id"] in chosen)
    row.progress = row.progress or {"phase": None, "done": 0, "total": total}
    set_state(row, State.RUNNING)
    await session.flush()
    await enqueue(session, row)
    # What lets people in because the admin says so: it is written who did.
    await log_step(
        session,
        row,
        "confirm",
        places=len(chosen),
        groups_by_hand=len(row.choices.get("members", {})),
        people_active=unsaid(row) and row.choices.get("people_active", False),
    )


async def _targets(
    session: AsyncSession, row: AtlassianImport, chosen: dict[str, Any]
) -> dict[str, Any]:
    """The project of each space or project: a new one, or the one an earlier import of the
    same site made for it, where what is new goes on."""
    ids = {object_id(row.workspace_id, row.site, "project", place): place for place in chosen}
    known = {
        ids[id]: target
        for id, target in await session.execute(
            select(AtlassianObject.id, AtlassianObject.target_id).where(AtlassianObject.id.in_(ids))
        )
    }
    projects = {
        project.id: project
        for project in await session.scalars(
            select(Project).where(
                Project.id.in_(known.values()), Project.workspace_id == row.workspace_id
            )
        )
    }
    keys = {place["id"]: place["key"] for place in row.analysis["places"]}
    targets = {}
    for id, place in ids.items():
        earlier = projects.get(known.get(place))
        target = {
            **chosen[place],
            "key": keys[place],
            "project_id": str(earlier.id if earlier else id),
            "created": earlier is None,
        }
        if earlier is not None and earlier.trashed_at is not None:
            target["skipped"] = "trashed"
        targets[place] = target
    return targets


async def drop_backup(session: AsyncSession, row: AtlassianImport) -> None:
    """The upload and what was worked out of it. A file of the operator is left where it is, and
    the folder of one that is being read to who reads it (``run._tidy``)."""
    if row.archive_id is not None:
        await storage.purge_attachments(session, [row.archive_id])
        row.archive_id = None
    row.server_path = row.files_path = None
    if row.state is not State.ANALYZING:
        await asyncio.to_thread(shutil.rmtree, work_folder(row.id), ignore_errors=True)


async def drop_parity(session: AsyncSession, row: AtlassianImport) -> None:
    if row.parity_file_id is not None:
        await storage.purge_attachments(session, [row.parity_file_id])
    row.parity_file_id = row.parity = None


async def ask_parity(session: AsyncSession, row: AtlassianImport) -> None:
    """Have the document of parity made, in the background: when the import ends, and again
    after it failed, while the backup is there."""
    row.parity = {"state": "making", "attempts": 0}
    row.state_changed_at = datetime.now(UTC)
    await session.flush()
    await jobs.enqueue(
        session, PARITY_TASK, import_id=row.id, idempotency_key=f"{PARITY_TASK}:{row.id}"
    )


async def make_parity(session: AsyncSession, row: AtlassianImport) -> None:
    await lock(session, row)
    if row.state is not State.DONE or (row.parity or {}).get("state") != "failed":
        raise _conflict("not_waiting", "There is no document of parity to make again")
    if row.archive_id is None and row.server_path is None:
        raise _conflict("archive_gone", "The uploaded backup is gone")
    await ask_parity(session, row)


class _File:
    """A file of this machine, as what stores an upload reads one."""

    def __init__(self, path: Path) -> None:
        self._file = path.open("rb")

    async def read(self, size: int = -1) -> bytes:
        return await asyncio.to_thread(self._file.read, size)

    def close(self) -> None:
        self._file.close()


async def keep_parity(session: AsyncSession, row: AtlassianImport, path: Path) -> None:
    """The document is there: it is of who started the import, and the backup goes."""
    if row.created_by_id is None:
        await drop_backup(session, row)
        row.parity = None
        return
    file = await asyncio.to_thread(_File, path)
    try:
        attachment = await storage.create_owned_attachment(
            session,
            file,
            workspace_id=row.workspace_id,
            user_id=row.created_by_id,
            file_name=f"parity-{row.id}.zip",
            content_type="application/zip",
            limit_bytes=upload_limit_bytes(),
        )
    finally:
        file.close()
    row.parity_file_id = attachment.id
    row.parity = {"state": "ready"}
    await drop_backup(session, row)
    await session.flush()
    await log_step(session, row, "parity")


async def finish(session: AsyncSession, row: AtlassianImport) -> None:
    set_state(row, State.DONE)
    # Who is who, and their addresses, served to choose: only what came in is kept.
    row.analysis = {**row.analysis, "people": [], "groups": []}
    row.choices = {**row.choices, "people": {}}
    row.progress = None
    row.finished_at = datetime.now(UTC)
    if row.by_operator or not row.choices.get("parity", True):
        # Who runs it from the command line makes the document there.
        await drop_backup(session, row)
    else:
        await ask_parity(session, row)
    await session.flush()
    await log_step(session, row, "complete", outcomes=row.report)


async def cancel(session: AsyncSession, row: AtlassianImport) -> None:
    """Drop an import that wrote nothing, with its backup."""
    await lock(session, row)
    if row.targets or row.state not in (State.ANALYZING, State.ANALYZED, State.FAILED):
        raise _conflict("cannot_cancel", "This import already started: remove it instead")
    await drop_backup(session, row)
    row.analysis = None
    row.choices = {"people": {}, "places": {}}
    row.progress = None
    set_state(row, State.CANCELLED)
    await session.flush()
    await log_step(session, row, "cancel")


async def remove(session: AsyncSession, row: AtlassianImport) -> None:
    """Take out everything the import brought in and nobody changed since, in the background.
    One that is running stops there."""
    await lock(session, row)
    if not row.targets or row.state in (State.REMOVING, State.REMOVED):
        raise _conflict("cannot_remove", "There is nothing of this import to remove")
    await hold.ensure_not_held(session, row.workspace_id)
    row.progress = None
    row.error = None
    set_state(row, State.REMOVING)
    await session.flush()
    await enqueue(session, row)
    await log_step(session, row, "remove")


async def removed(session: AsyncSession, row: AtlassianImport, kept: dict[str, int]) -> None:
    await session.execute(delete(AtlassianReader).where(AtlassianReader.import_id == row.id))
    await drop_backup(session, row)
    await drop_parity(session, row)
    row.analysis = None
    row.choices = {"people": {}, "places": {}}
    row.report = {"kept": kept}
    set_state(row, State.REMOVED)
    await session.flush()
    await log_step(session, row, "removed", kept=kept)


# --- Who arrives later ------------------------------------------------------


async def _admit(session: AsyncSession, event: events.Event) -> None:
    """Who is a member now gets what the source let them read."""
    from syna.atlassian_import import places

    people = event.payload.get("access_user_ids")
    if event.workspace_id is not None and people:
        await places.admit(session, event.workspace_id, [uuid.UUID(str(one)) for one in people])


async def _forget_waiting(session: AsyncSession, event: events.Event) -> None:
    from syna.atlassian_import import places

    await places.forget_waiting(session, uuid.UUID(str(event.target_id)))


events.subscribe(_admit, actions=("access.settled",))
events.subscribe(_forget_waiting, actions=("audience.change_members",))


# --- Housekeeping -----------------------------------------------------------


async def sweep(session: AsyncSession) -> int:
    """Start again the work that stalled; drop the backups nobody came back to."""
    now = datetime.now(UTC)
    stale = await session.scalars(
        select(AtlassianImport)
        .where(
            AtlassianImport.state.in_(TASKS),
            ~AtlassianImport.by_operator,
            AtlassianImport.state_changed_at < now - STALE,
            permissions.active_workspace(AtlassianImport.workspace_id),
        )
        .limit(100)
    )
    count = 0
    for row in stale:
        await enqueue(session, row)
        count += 1
    stopped = await session.scalars(
        select(AtlassianImport)
        .where(
            AtlassianImport.state == State.DONE,
            AtlassianImport.parity["state"].as_string() == "making",
            AtlassianImport.state_changed_at < now - STALE,
            permissions.active_workspace(AtlassianImport.workspace_id),
        )
        .limit(100)
    )
    for row in stopped:
        await jobs.enqueue(
            session, PARITY_TASK, import_id=row.id, idempotency_key=f"{PARITY_TASK}:{row.id}"
        )
        count += 1
    forgotten = await session.scalars(
        select(AtlassianImport)
        .where(
            AtlassianImport.state.in_(
                # Done, when its document of parity could not be made.
                (State.ANALYZED, State.FAILED, State.REMOVE_FAILED, State.DONE)
            ),
            AtlassianImport.archive_id.is_not(None) | AtlassianImport.server_path.is_not(None),
            AtlassianImport.state_changed_at < now - ARCHIVE_RETENTION,
        )
        .limit(100)
        .with_for_update(skip_locked=True)
    )
    for row in list(forgotten):
        if row.targets:
            await drop_backup(session, row)
        else:
            await cancel(session, row)
        count += 1
    await _sweep_folders(session)
    return count


async def _sweep_folders(session: AsyncSession) -> None:
    """The folders of this machine whose import is over, or gone with its workspace: whoever
    worked in them was killed, or was on another machine than who ended it. An import that is
    done may still have a document of parity made in its own, by a job or from the command line."""
    root = get_settings().atlassian_import_work_dir
    folders = await asyncio.to_thread(_work_folders, root)
    if not folders:
        return
    rows = await session.execute(
        select(
            AtlassianImport.id,
            AtlassianImport.state,
            AtlassianImport.parity["state"].as_string().label("parity"),
            # Its last processes may still be on their way out when it is done.
            and_(
                AtlassianImport.state == State.DONE,
                AtlassianImport.state_changed_at < datetime.now(UTC) - STALE,
            ).label("ended"),
        ).where(AtlassianImport.id.in_(folders))
    )
    found = {row.id: row for row in rows}
    for id, folder in folders.items():
        row = found.get(id)
        over = row is None or row.state in (State.CANCELLED, State.REMOVED)
        if not over and row.ended and row.parity not in ("making", "failed"):
            over = await session.scalar(select(func.pg_try_advisory_xact_lock(recounting(id))))
        if over:
            await asyncio.to_thread(shutil.rmtree, folder, ignore_errors=True)


def _work_folders(root: Path) -> dict[uuid.UUID, Path]:
    found = {}
    with contextlib.suppress(OSError):
        for path in root.iterdir():
            with contextlib.suppress(ValueError):
                found[uuid.UUID(path.name)] = path
            if len(found) >= 500:
                break
    return found


async def _resume(session: AsyncSession, event: events.Event) -> None:
    for row in await session.scalars(
        select(AtlassianImport).where(
            AtlassianImport.workspace_id == event.workspace_id, AtlassianImport.state.in_(TASKS)
        )
    ):
        await enqueue(session, row)


events.subscribe(_resume, actions=("workspace.restore", "project.restore"))
