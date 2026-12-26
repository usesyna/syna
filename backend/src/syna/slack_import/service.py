"""Slack imports: upload, what is in the archive, the choices of the admin, confirm, remove.

Who uploaded an archive reads what is in it, names of private channels included; another
admin of the workspace sees that the import exists and may remove it, nothing of its
content. Functions add and flush; the caller commits.
"""

import uuid
from collections.abc import Collection
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import UploadFile, status
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, jobs, permissions
from syna.auth.models import User
from syna.auth.principal import Principal
from syna.config import get_settings
from syna.errors import ApiError
from syna.imports.archive import Limits
from syna.imports.service import archive_limit_bytes
from syna.messaging.access import get_access, member_ids, readable_conversations
from syna.messaging.models import Conversation, ConversationKind
from syna.permissions import Role, WorkspaceAccess
from syna.slack_import.models import SlackImport, SlackImportState
from syna.storage import service as storage
from syna.workspaces import hold
from syna.workspaces.models import Project, WorkspaceMember
from syna.workspaces.service import ensure_level_exists

State = SlackImportState

ANALYZE_TASK = "slack_import.analyze"
RUN_TASK = "slack_import.run"
REMOVE_TASK = "slack_import.remove"
_TASKS = {
    State.ANALYZING: ANALYZE_TASK,
    State.RUNNING: RUN_TASK,
    State.REMOVING: REMOVE_TASK,
}
# Work that made no progress for this long is started again.
STALE = timedelta(minutes=10)
# An archive nobody confirmed, or whose import failed and was not resumed, is dropped then.
ARCHIVE_RETENTION = timedelta(days=14)
# The conversations and messages of an import get ids of their own from here.
_IDS = uuid.UUID("6b0f6f0e-6f2d-4c0c-9a0e-3a5a2f0c1d57")


def limits() -> Limits:
    settings = get_settings()
    return Limits(
        max_files=settings.slack_import_max_files,
        max_unpacked_bytes=settings.import_max_unpacked_mb * 2**20,
    )


def message_id(conversation_id: uuid.UUID, at: int) -> uuid.UUID:
    """The id of the message written at this time: the same each time it is imported."""
    return uuid.uuid5(conversation_id, f"slack:{at}")


def _not_found() -> ApiError:
    return ApiError(status.HTTP_404_NOT_FOUND, "slack_import.not_found", "Import not found")


def _conflict(code: str, detail: str) -> ApiError:
    return ApiError(status.HTTP_409_CONFLICT, f"slack_import.{code}", detail)


async def log_step(session: AsyncSession, row: SlackImport, verb: str, **metadata: Any) -> None:
    await events.emit(
        session,
        f"slack_import.{verb}",
        workspace_id=row.workspace_id,
        target_type="slack_import",
        target_id=row.id,
        metadata=metadata,
        actor_user_id=row.created_by_id if verb in ("complete", "fail") else None,
    )


def set_state(row: SlackImport, state: SlackImportState) -> None:
    row.state = state
    row.state_changed_at = datetime.now(UTC)


async def enqueue(session: AsyncSession, row: SlackImport) -> None:
    task = _TASKS[row.state]
    await jobs.enqueue(session, task, import_id=row.id, idempotency_key=f"{task}:{row.id}")


async def lock(session: AsyncSession, row: SlackImport) -> None:
    await session.refresh(row, with_for_update=True)


async def create(session: AsyncSession, access: WorkspaceAccess, upload: UploadFile) -> SlackImport:
    limit = archive_limit_bytes()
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
    row = SlackImport(
        workspace_id=access.workspace_id,
        created_by_id=access.user_id,
        file_name=name,
        size_bytes=archive.size_bytes,
        archive_id=archive.id,
        state=State.ANALYZING,
        choices={"people": {}, "channels": {}},
        targets={},
        report={},
    )
    session.add(row)
    await session.flush()
    await enqueue(session, row)
    await log_step(session, row, "create", size_bytes=row.size_bytes)
    return row


async def list_imports(session: AsyncSession, workspace_id: uuid.UUID) -> list[SlackImport]:
    rows = await session.scalars(
        select(SlackImport)
        .where(SlackImport.workspace_id == workspace_id, SlackImport.state != State.CANCELLED)
        .order_by(SlackImport.created_at.desc(), SlackImport.id)
        .limit(50)
    )
    return list(rows)


async def get(
    session: AsyncSession, principal: Principal, import_id: uuid.UUID, *, own: bool = True
) -> SlackImport:
    """An import of a workspace the caller administers; with ``own``, only the caller's."""
    row = await session.get(SlackImport, import_id)
    access = (
        await permissions.get_workspace_access(session, principal, row.workspace_id)
        if row is not None
        else None
    )
    if row is None or access is None or not access.role.at_least(Role.ADMIN):
        raise _not_found()
    if own and row.created_by_id != principal.user_id:
        raise _not_found()
    return row


# --- Choices ----------------------------------------------------------------


async def propose(session: AsyncSession, row: SlackImport) -> dict[str, Any]:
    """The choices an analyzed import starts from: people by e-mail, the public channels in
    the default project at its default level, nothing private."""
    emails = await session.execute(
        select(User.id, func.lower(User.email)).where(
            User.id.in_(
                permissions.workspace_members_with_access(row.workspace_id).with_only_columns(
                    WorkspaceMember.user_id
                )
            )
        )
    )
    members = {email: str(user_id) for user_id, email in emails}
    project = (
        await session.execute(
            select(Project.id, Project.default_level_rank).where(
                Project.workspace_id == row.workspace_id, Project.is_default
            )
        )
    ).one_or_none()
    place = (
        {"project_id": str(project.id), "level_rank": project.default_level_rank}
        if project
        else None
    )
    return {
        "people": {
            person["id"]: members[person["email"]]
            for person in row.analysis["people"]
            if person["email"] in members
        },
        "channels": {
            channel["id"]: place
            for channel in row.analysis["channels"]
            if place and channel["kind"] == "public" and channel["messages"]
        },
    }


async def change(
    session: AsyncSession,
    principal: Principal,
    row: SlackImport,
    *,
    people: dict[str, uuid.UUID | None],
    channels: dict[str, dict[str, Any] | None],
) -> None:
    await lock(session, row)
    if row.state is not State.ANALYZED:
        raise _conflict("not_waiting", "Only an import that is not confirmed yet can change")
    known = {person["id"] for person in row.analysis["people"]}
    offered = {channel["id"] for channel in row.analysis["channels"]}
    if not people.keys() <= known or not channels.keys() <= offered:
        raise _not_found()
    chosen = {user_id for user_id in people.values() if user_id is not None}
    if await permissions.members_with_access(session, row.workspace_id, chosen) != chosen:
        raise ApiError(
            status.HTTP_404_NOT_FOUND, "slack_import.member_not_found", "Member not found"
        )
    choices = {kind: dict(values) for kind, values in row.choices.items()}
    for kind, changes in (("people", people), ("channels", channels)):
        for key, value in changes.items():
            if value is None:
                choices[kind].pop(key, None)
            else:
                choices[kind][key] = str(value) if kind == "people" else value
    await _check_places(session, principal, row, choices["channels"])
    row.choices = choices
    await session.flush()


async def _check_places(
    session: AsyncSession, principal: Principal, row: SlackImport, channels: dict[str, Any]
) -> None:
    """The caller may create content in every chosen project, at the chosen level."""
    places = {(place["project_id"], place["level_rank"]) for place in channels.values()}
    for project_id, level_rank in sorted(places):
        access = await permissions.require_project_access(
            session, principal, uuid.UUID(project_id), Role.EDITOR
        )
        if access.workspace_id != row.workspace_id:
            raise ApiError(status.HTTP_404_NOT_FOUND, "project.not_found", "Project not found")
        await ensure_level_exists(session, row.workspace_id, level_rank)
        permissions.ensure_can_assign_level(access, level_rank)


def matched_members(channel: dict[str, Any], people: dict[str, str]) -> set[uuid.UUID]:
    """The members who were in a channel of Slack."""
    return {uuid.UUID(people[person]) for person in channel["members"] if person in people}


async def _target(
    session: AsyncSession,
    principal: Principal,
    row: SlackImport,
    channel: dict[str, Any],
    place: dict[str, Any],
) -> dict[str, Any]:
    """Where a channel goes: a conversation of its own, or the one an earlier import made
    for it. That one is left alone (``skipped``) when it is not what it was: a public
    channel the admin does not read any more, or a private one with somebody in it who was
    not in the one of Slack. A private one of which nobody is matched is left out too."""
    private = channel["kind"] != "public"
    if private and not matched_members(channel, row.choices["people"]):
        # Nobody would read it.
        return {**place, "conversation_id": str(uuid.uuid4()), "skipped": "nobody"}
    # Of a private one, only the imports of the same person are known: another's say nothing.
    name = f"slack:{channel['id']}" + (f":{principal.user_id}" if private else "")
    conversation_id = uuid.uuid5(_IDS, f"{row.workspace_id}:{name}")
    target = {**place, "conversation_id": str(conversation_id), "created": True, "done": False}
    existing = await session.get(Conversation, conversation_id)
    if existing is None:
        return target
    usable = (
        existing.workspace_id == row.workspace_id
        and existing.kind is ConversationKind.CHANNEL
        and existing.is_private == private
    )
    people = await member_ids(session, existing.id)
    if usable and private:
        usable = people <= matched_members(channel, row.choices["people"])
    elif usable:
        usable = await get_access(session, principal, existing.id) is not None
    # One that an import left half way is still to be opened to its people.
    unfinished = existing.archived_at is not None and not people
    return {**target, "created": unfinished, **({} if usable else {"skipped": "changed"})}


async def confirm(session: AsyncSession, principal: Principal, row: SlackImport) -> None:
    """Start writing, or resume an import that failed."""
    await lock(session, row)
    if row.state not in (State.ANALYZED, State.FAILED) or row.analysis is None:
        raise _conflict("not_waiting", "This import was already started")
    if row.archive_id is None:
        raise _conflict("archive_gone", "The uploaded archive is gone: upload it again")
    chosen = row.choices["channels"]
    if not chosen:
        raise _conflict("nothing_chosen", "Choose at least one channel")
    await _check_places(session, principal, row, chosen)
    if not row.targets:
        channels = {channel["id"]: channel for channel in row.analysis["channels"]}
        row.targets = {
            key: await _target(session, principal, row, channels[key], place)
            for key, place in chosen.items()
        }
    row.error = None
    row.progress = row.progress or {"done": 0, "total": 0}
    set_state(row, State.RUNNING)
    await session.flush()
    await enqueue(session, row)
    kinds = [c["kind"] for c in row.analysis["channels"] if c["id"] in chosen]
    await log_step(
        session, row, "confirm", channels=len(kinds), private=sum(k != "public" for k in kinds)
    )


async def drop_archive(session: AsyncSession, row: SlackImport) -> None:
    if row.archive_id is not None:
        await storage.purge_attachments(session, [row.archive_id])
        row.archive_id = None


async def cancel(session: AsyncSession, row: SlackImport) -> None:
    """Drop an import that wrote nothing, with its archive."""
    await lock(session, row)
    if row.targets or row.state not in (State.ANALYZING, State.ANALYZED, State.FAILED):
        raise _conflict("cannot_cancel", "This import already started: remove it instead")
    await drop_archive(session, row)
    row.analysis = None
    row.choices = {"people": {}, "channels": {}}
    row.progress = None
    set_state(row, State.CANCELLED)
    await session.flush()
    await log_step(session, row, "cancel")


async def remove(session: AsyncSession, row: SlackImport) -> None:
    """Take out everything the import brought in, in the background. One that is running
    stops there."""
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


# --- What the admin is shown ------------------------------------------------


async def readers_by_channel(session: AsyncSession, row: SlackImport) -> dict[str, int]:
    """How many people will read each chosen channel."""
    from syna.memory.access import audience_size

    people, counts = row.choices["people"], {}
    sizes: dict[tuple[str, int], int] = {}
    channels = {channel["id"]: channel for channel in (row.analysis or {}).get("channels", ())}
    everyone: Collection[uuid.UUID] = {uuid.UUID(user_id) for user_id in people.values()}
    allowed: dict[tuple[str, int], set[uuid.UUID]] = {}
    for key, place in row.choices["channels"].items():
        where = (place["project_id"], place["level_rank"])
        project_id = uuid.UUID(where[0])
        if channels[key]["kind"] == "public":
            if where not in sizes:
                sizes[where] = await audience_size(session, row.workspace_id, project_id, where[1])
            counts[key] = sizes[where]
        else:
            if where not in allowed:
                allowed[where] = await permissions.readers_of(
                    session, row.workspace_id, project_id, where[1], everyone
                )
            counts[key] = len(matched_members(channels[key], people) & allowed[where])
    return counts


# --- Housekeeping -----------------------------------------------------------


async def opened(
    session: AsyncSession, principal: Principal, row: SlackImport
) -> dict[str, uuid.UUID]:
    """The conversations that are whole and the caller reads, by the id of their channel in
    Slack: who brings in a private one they were not in does not open it."""
    done = {
        key: uuid.UUID(target["conversation_id"])
        for key, target in row.targets.items()
        if target.get("done")
    }
    if not done:
        return {}
    readable = readable_conversations(principal, workspace_id=row.workspace_id).subquery()
    found = set(
        await session.scalars(select(readable.c.id).where(readable.c.id.in_(done.values())))
    )
    return {
        key: conversation_id for key, conversation_id in done.items() if conversation_id in found
    }


async def sweep(session: AsyncSession) -> int:
    """Start again the work that stalled; drop the archives nobody came back to."""
    now = datetime.now(UTC)
    stale = await session.scalars(
        select(SlackImport)
        .where(
            SlackImport.state.in_(_TASKS),
            SlackImport.state_changed_at < now - STALE,
            permissions.active_workspace(SlackImport.workspace_id),
        )
        .limit(100)
    )
    count = 0
    for row in stale:
        await enqueue(session, row)
        count += 1
    forgotten = await session.scalars(
        select(SlackImport)
        .where(
            SlackImport.state.in_((State.ANALYZED, State.FAILED)),
            SlackImport.archive_id.is_not(None),
            SlackImport.state_changed_at < now - ARCHIVE_RETENTION,
        )
        .limit(100)
        .with_for_update(skip_locked=True)
    )
    for row in list(forgotten):
        if row.targets:
            await drop_archive(session, row)
        else:
            await cancel(session, row)
        count += 1
    return count


async def _resume(session: AsyncSession, event: events.Event) -> None:
    for row in await session.scalars(
        select(SlackImport).where(
            SlackImport.workspace_id == event.workspace_id, SlackImport.state.in_(_TASKS)
        )
    ):
        await enqueue(session, row)


events.subscribe(_resume, actions=("workspace.restore", "project.restore"))


async def advance(
    session: AsyncSession, import_id: uuid.UUID, state: SlackImportState, **values: Any
) -> bool:
    """Lock the import for a step of its work and record that it goes on; False once it is
    no longer in this state (removed or cancelled meanwhile): the step then does nothing."""
    result = await session.execute(
        update(SlackImport)
        .where(SlackImport.id == import_id, SlackImport.state == state)
        .values(state_changed_at=func.now(), **values)
        .execution_options(synchronize_session=False)
    )
    return result.rowcount > 0
