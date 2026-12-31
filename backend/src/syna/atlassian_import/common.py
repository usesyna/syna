"""What both products write and take out in the same way: files, and pages with what is on them.

A file is stored before the transaction that names it, under a key that comes from its id and
the import: a run that was killed in between writes it over again, and nothing is left behind.
"""

import asyncio
import hashlib
import logging
import unicodedata
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Collection, Iterable, Mapping
from itertools import batched
from typing import IO, Any, NamedTuple

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events
from syna.atlassian_import import places
from syna.atlassian_import.model import Group, Person
from syna.atlassian_import.models import AtlassianObject
from syna.atlassian_import.people import address
from syna.atlassian_import.room import require_room
from syna.atlassian_import.rows import FilePlan, Outcome
from syna.atlassian_import.run import Run, Step
from syna.audiences.models import Audience
from syna.comments.models import Comment, CommentThread
from syna.config import get_settings
from syna.databases.models import Database, DatabaseRow
from syna.db import SessionLocal, matches_ids
from syna.imports.models import ImportAsset
from syna.memory.models import MemoryItem
from syna.pages.models import Page, PageRevision
from syna.storage import service as storage
from syna.storage.backend import CHUNK_SIZE, BlobNotFound, get_storage
from syna.storage.models import Attachment, AttachmentPurpose
from syna.whiteboards.models import Whiteboard
from syna.workspaces.models import Project

log = logging.getLogger(__name__)

# Files stored at the same time.
FILES_AT_ONCE = 4

# Of each file, its size and digest; None when the backup could not give it.
type Stored = dict[uuid.UUID, tuple[int, str] | None]


def say(step: Step, outcomes: Iterable[Outcome]) -> None:
    for one in outcomes:
        if one.code is None:
            step.same(one.kind, one.source_id, one.target_id, one.detail)
        elif one.missing:
            step.missing(one.kind, one.source_id, one.code, one.detail)
        else:
            step.changed(one.kind, one.source_id, one.code, one.target_id, one.detail)


def person_outcome(run: Run, person: Person) -> Outcome:
    """Who they are here, for what they wrote."""
    author = run.people.author(person.key).user_id
    on = person.active or person.key in run.people.barred
    if on and person.key not in run.people.entering:
        code = "person.not_said_active" if run.people.unsaid else "person.without_access"
        return Outcome("person", person.key, code, False, author)
    if author is not None:
        # By hand: it signs what they wrote, and opens nothing.
        by_hand = run.people.account(person.key) != author
        return Outcome("person", person.key, "person.by_hand" if by_hand else None, False, author)
    if not person.active:
        code = "person.inactive"
    elif run.people.address(person.key) is not None:
        code = "person.no_account"
    else:
        code = "person.no_address" if address(person.email) is None else "person.shared_address"
    return Outcome("person", person.key, code)


def group_outcome(run: Run, group: Group) -> Outcome:
    """A group of the source is the people who were in it, and no group here."""
    if group.known:
        code, people = "group.as_people", len(group.members)
    elif group.name in run.groups:
        code, people = "group.matched_by_admin", len(run.groups[group.name])
    else:
        code, people = "group.unknown_people", 0
    missing = code == "group.unknown_people"
    return Outcome("group", group.name[:255], code, missing, detail={"people": people})


# --- Files ------------------------------------------------------------------


def _key(run: Run, file: FilePlan) -> str:
    """Of this import alone: the job that deletes the bytes of one that was taken out can come
    after the same file was stored again, and would delete these."""
    return f"{run.workspace_id}/{uuid.uuid5(run.id, file.id.hex).hex}"


async def _ids_taken(session: AsyncSession, ids: Collection[uuid.UUID]) -> set[uuid.UUID]:
    """Of the ids of files, those of a file that is still here without its page. One on its way
    out leaves its id to who comes in, and goes on with another: the job that deletes the bytes
    knows them by the row."""
    rows = (
        await session.scalars(
            select(Attachment)
            .where(matches_ids(Attachment.id, ids))
            .order_by(Attachment.id)
            .with_for_update()
        )
    ).all()
    if not rows:
        return set()
    now = await session.scalar(select(func.now()))
    going = [
        one for one in rows if one.trashed_at and one.trashed_at < now - storage.TRASH_RETENTION
    ]
    if going:
        values = [
            {
                **{column.key: getattr(one, column.key) for column in Attachment.__table__.columns},
                "id": uuid.uuid4(),
            }
            for one in going
        ]
        await session.execute(
            delete(Attachment)
            .where(matches_ids(Attachment.id, [one.id for one in going]))
            .execution_options(synchronize_session=False)
        )
        for one in going:
            session.expunge(one)
        await session.execute(insert(Attachment), values)
    return {one.id for one in rows} - {one.id for one in going}


async def store(
    run: Run, files: Iterable[FilePlan], open_file: Callable[[FilePlan], IO[bytes]]
) -> Stored:
    """Store the bytes of these files, in ``Phase.prepare``. ``open_file`` runs in a thread."""
    done: Stored = {}
    for some in batched(files, FILES_AT_ONCE):
        await require_room()
        results = await asyncio.gather(*(_store(run, file, open_file) for file in some))
        done |= {file.id: result for file, result in zip(some, results, strict=True)}
    return done


async def _store(
    run: Run, file: FilePlan, open_file: Callable[[FilePlan], IO[bytes]]
) -> tuple[int, str] | None:
    limit = get_settings().atlassian_import_max_attachment_mb * 2**20
    digest, size = hashlib.sha256(), 0
    broken = False
    try:
        handle = await asyncio.to_thread(open_file, file)
    except (OSError, ValueError, LookupError):
        return None

    async def chunks() -> AsyncIterator[bytes]:
        nonlocal size, broken
        while True:
            try:
                chunk = await asyncio.to_thread(handle.read, 16 * CHUNK_SIZE)
            except Exception:
                # Of the archive. An error of the storage is not of the file: the run stops.
                broken = True
                raise
            if not chunk:
                return
            size += len(chunk)
            if size > limit:
                # The archive said it was smaller.
                broken = True
                raise ValueError("too large")
            digest.update(chunk)
            yield chunk

    try:
        await get_storage().write(_key(run, file), chunks())
    except Exception:
        if broken:
            return None
        raise
    finally:
        await asyncio.to_thread(handle.close)
    return size, digest.hexdigest()


class Placed(NamedTuple):
    """A file with the page it is of, whose level and readers it has. ``on``: that page in the
    source."""

    file: FilePlan
    page_id: uuid.UUID
    level_rank: int
    audience_id: uuid.UUID | None
    on: str | None = None


async def without_bytes(run: Run, place: str) -> dict[uuid.UUID, uuid.UUID]:
    """The files of a place whose bytes are not in the storage, each with its page. They are
    stored before the rows that name them, so there is none: this looks before anybody gets in."""
    query = (
        select(Attachment.id, Attachment.storage_key, ImportAsset.page_id)
        .join(ImportAsset, ImportAsset.attachment_id == Attachment.id)
        .where(
            ImportAsset.atlassian_import_id == run.id,
            Attachment.project_id == run.project_id(place),
            Attachment.trashed_at.is_(None),
            ImportAsset.page_id.is_not(None),
        )
    )
    async with SessionLocal() as session:
        files = (await session.execute(query)).tuples().all()

    async def there(key: str) -> bool:
        try:
            chunks = await get_storage().open(key)
        except BlobNotFound:
            return False
        await chunks.aclose()
        return True

    lost = {}
    for some in batched(files, FILES_AT_ONCE):
        found = await asyncio.gather(*(there(key) for _, key, _ in some))
        lost |= {id: page for (id, _, page), here in zip(some, found, strict=True) if not here}
    if lost:
        log.warning(
            "Import %s had %s files without their bytes; it went on from %s",
            *(run.id, len(lost), run.resumed),
        )
    return lost


async def write_files(step: Step, files: Iterable[Placed], stored: Stored) -> None:
    """The rows of stored files, once their pages are written, with the outcome of each."""
    run, place = step.run, step.place
    assert place is not None
    files = list(files)
    taken = await _ids_taken(step.session, {one.file.id for one in files})
    attachments, assets = [], []
    for file, page_id, level_rank, audience_id, on in files:
        found = stored.get(file.id)
        if found is None:
            detail = {"on": on} if on else None
            step.missing("attachment", file.source_id, "attachment.damaged", detail)
            continue
        if file.id in taken:
            # Its page went and somebody kept it, with other readers.
            detail = {"on": on} if on else None
            step.changed("attachment", file.source_id, "attachment.already_here", file.id, detail)
            continue
        name = storage.shown_file_name(file.name)
        attachments.append(
            {
                "id": file.id,
                "workspace_id": run.workspace_id,
                "project_id": run.project_id(place),
                "level_rank": level_rank,
                "audience_id": audience_id,
                "file_name": name,
                "content_type": storage.safe_content_type(file.media_type),
                "size_bytes": found[0],
                "sha256": found[1],
                "storage_key": _key(run, file),
                "purpose": AttachmentPurpose.IMPORT_ASSET,
                "created_by_id": file.author_id,
                "created_at": file.at,
            }
        )
        assets.append(
            {
                "id": uuid.uuid5(file.id, "asset"),
                "atlassian_import_id": run.id,
                "workspace_id": run.workspace_id,
                "page_id": page_id,
                "attachment_id": file.id,
                "origin": file.origin,
            }
        )
        if name == unicodedata.normalize("NFC", file.name):
            step.same("attachment", file.source_id, file.id)
        else:
            step.changed("attachment", file.source_id, "attachment.renamed", file.id)
        step.made("attachment", file.source_id)
    if attachments:
        await step.session.execute(insert(Attachment), attachments)
        await step.session.execute(insert(ImportAsset), assets)


# --- Taking it out ----------------------------------------------------------


def mark(row: Mapping[str, Any]) -> dict[str, Any]:
    """What tells whether somebody changed a page since, for :func:`undo_pages`."""
    return {"version": row["version"], "at": row["updated_at"].timestamp()}


async def undo_pages(session: AsyncSession, objects: list[AtlassianObject]) -> set[uuid.UUID]:
    """Delete the pages nobody touched, those inside others first. One that was changed stays,
    and so does each one above it: it would lose its place."""
    if not objects:
        return set()
    ids = {one.target_id: one for one in objects}
    pages = {
        row.id: row
        for row in await session.execute(
            select(Page.id, Page.version, Page.updated_at, Page.cover_attachment_id)
            # One whose project went to another workspace is of that one.
            .where(matches_ids(Page.id, ids), Page.workspace_id == objects[0].workspace_id)
            .order_by(Page.id)
            .with_for_update()
        )
    }
    inside: dict[uuid.UUID, set[uuid.UUID]] = {id: set() for id in pages}
    for parent_id, child_id in await session.execute(
        select(Page.parent_id, Page.id)
        .where(matches_ids(Page.parent_id, pages))
        .union_all(
            select(Whiteboard.parent_page_id, Whiteboard.id).where(
                matches_ids(Whiteboard.parent_page_id, pages)
            )
        )
    ):
        inside[parent_id].add(child_id)
    # Somebody wrote about it here: that is not of the import.
    talked = set(
        await session.scalars(
            select(CommentThread.target_id)
            .join(Comment, Comment.thread_id == CommentThread.id)
            .join(AtlassianObject, AtlassianObject.target_id == CommentThread.target_id)
            .where(
                CommentThread.target_type == "page",
                matches_ids(CommentThread.target_id, pages),
                Comment.created_at > AtlassianObject.created_at,
            )
        )
    )
    going: set[uuid.UUID] = set()
    waiting = [
        id
        for id, page in pages.items()
        if page.version == (ids[id].mark or {}).get("version")
        and page.updated_at.timestamp() == (ids[id].mark or {}).get("at")
        and page.cover_attachment_id is None
        and id not in talked
    ]
    while found := [id for id in waiting if inside[id] <= going]:
        going.update(found)
        waiting = [id for id in waiting if id not in going]
    if going:
        await session.execute(delete(Page).where(matches_ids(Page.id, going)))
        await events.emit(
            session,
            "page.purge",
            workspace_id=objects[0].workspace_id,
            target_type="page",
            target_id=min(going),
            metadata={"reason": "import_removed"},
            payload={"page_ids": sorted(going)},
        )
    return {ids[id].id for id in pages if id not in going}


async def _undo_reports(session: AsyncSession, objects: list[AtlassianObject]) -> set[uuid.UUID]:
    """As :func:`undo_pages`, of databases and their rows: a row whose values somebody changed
    stays too, as a database whose properties were."""
    model, version = (
        (DatabaseRow, DatabaseRow.version)
        if objects[0].kind == "report_row"
        else (Database, Database.schema_version)
    )
    ids = {one.target_id: one for one in objects}
    found = await session.execute(
        select(model.id, version)
        .where(matches_ids(model.id, ids))
        .order_by(model.id)
        .with_for_update()
    )
    changed = {id for id, now in found if now != (ids[id].mark or {}).get("row")}
    kept = await undo_pages(session, [one for one in objects if one.target_id not in changed])
    return kept | {ids[id].id for id in changed}


def _undo_rows(
    model: Any,
) -> Callable[[AsyncSession, list[AtlassianObject]], Awaitable[set[uuid.UUID]]]:
    """What was on a page went with it; what is still there is on a page that stays."""

    async def undo(session: AsyncSession, objects: list[AtlassianObject]) -> set[uuid.UUID]:
        ids = {one.target_id: one.id for one in objects}
        left = await session.scalars(select(model.id).where(matches_ids(model.id, ids)))
        return {ids[id] for id in left}

    return undo


async def _undo_files(session: AsyncSession, objects: list[AtlassianObject]) -> set[uuid.UUID]:
    """The files of the pages that went are on their way out, and a job deletes each with its
    bytes (``storage.purge_attachments``): until then they keep nothing of here in place."""
    ids = {one.target_id: one.id for one in objects}
    await session.execute(
        update(Attachment)
        .where(
            matches_ids(Attachment.id, ids),
            Attachment.trashed_at < func.now() - storage.TRASH_RETENTION,
        )
        .values(project_id=None, level_rank=None, audience_id=None)
        .execution_options(synchronize_session=False)
    )
    left = await session.scalars(
        select(Attachment.id).where(
            matches_ids(Attachment.id, ids), Attachment.project_id.is_not(None)
        )
    )
    return {ids[id] for id in left}


async def _undo_audiences(session: AsyncSession, objects: list[AtlassianObject]) -> set[uuid.UUID]:
    ids = {one.target_id: one.id for one in objects}
    used: set[uuid.UUID] = set()
    for model in (Page, Attachment, MemoryItem):
        used |= set(
            await session.scalars(
                select(model.audience_id).where(matches_ids(model.audience_id, ids)).distinct()
            )
        )
    await session.execute(delete(Audience).where(matches_ids(Audience.id, set(ids) - used)))
    return {ids[id] for id in used}


async def _undo_projects(session: AsyncSession, objects: list[AtlassianObject]) -> set[uuid.UUID]:
    """An empty project goes; one with something of somebody in it stays, with its people."""
    kept = set()
    for one in objects:
        project = await session.get(Project, one.target_id, with_for_update=True)
        if project is not None and not await places.remove_project(session, project):
            kept.add(one.id)
    return kept


# How each kind of object is taken out. A writer adds its own.
UNDO: dict[str, Callable[[AsyncSession, list[AtlassianObject]], Awaitable[set[uuid.UUID]]]] = {
    "template": undo_pages,
    "report_row": _undo_reports,
    "report": _undo_reports,
    "page": undo_pages,
    "extra_page": undo_pages,
    "version": _undo_rows(PageRevision),
    "comment": _undo_rows(Comment),
    "attachment": _undo_files,
    "audience": _undo_audiences,
    "project": _undo_projects,
}
