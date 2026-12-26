"""Slack imports: upload, what is in the archive, the choices of the admin, confirm, remove.

Who uploaded an archive reads what is in it, but of a private conversation they were not in
only how much and who; another admin of the workspace sees that the import exists and may
remove it, nothing of its content. Matching a person of Slack to a member gives messages an
author. Who gets into a conversation is told by the address of their account alone.
Functions add and flush; the caller commits.
"""

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import UploadFile, status
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, jobs, permissions
from syna.auth.models import User
from syna.auth.principal import Principal, principal_of_user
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
    row.attempts = 0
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


async def accounts_of(
    session: AsyncSession, workspace_id: uuid.UUID, emails: Mapping[str, str | None]
) -> dict[str, uuid.UUID]:
    """The members whose own account has the address Slack knows for a person, by the id of
    that person in Slack. Both are kept in lower case."""
    members = permissions.workspace_members_with_access(workspace_id).with_only_columns(
        WorkspaceMember.user_id
    )
    rows = await session.execute(select(User.email, User.id).where(User.id.in_(members)))
    by_email = {row.email: row.id for row in rows}
    return {person: by_email[email] for person, email in emails.items() if email in by_email}


async def _accounts(session: AsyncSession, row: SlackImport) -> dict[str, uuid.UUID]:
    people = (row.analysis or {}).get("people", ())
    emails = {person["id"]: person["email"] for person in people}
    return await accounts_of(session, row.workspace_id, emails)


def _conversation_id(row: SlackImport, user_id: uuid.UUID, channel: dict[str, Any]) -> uuid.UUID:
    """The conversation of a channel, the same for every import of it. Of a private one, only
    the imports of the same person are known: another's say nothing."""
    private = channel["kind"] != "public"
    name = f"slack:{channel['id']}" + (f":{user_id}" if private else "")
    return uuid.uuid5(_IDS, f"{row.workspace_id}:{name}")


def _place_of(conversation: Conversation) -> dict[str, Any]:
    return {
        "project_id": str(conversation.project_id),
        "level_rank": conversation.level_rank,
    }


async def _existing(
    session: AsyncSession, principal: Principal, row: SlackImport
) -> dict[str, dict[str, Any]]:
    """Where an earlier import put the channels of this one, of those the caller reads: what
    comes in goes on there, so nobody else gets to read it."""
    ids = {
        _conversation_id(row, principal.user_id, channel): channel["id"]
        for channel in (row.analysis or {}).get("channels", ())
    }
    readable = readable_conversations(principal, workspace_id=row.workspace_id).subquery()
    found = await session.scalars(
        select(Conversation).where(
            Conversation.id.in_(ids), Conversation.id.in_(select(readable.c.id))
        )
    )
    return {ids[conversation.id]: _place_of(conversation) for conversation in found}


async def propose(session: AsyncSession, row: SlackImport) -> dict[str, Any]:
    """The choices an analyzed import starts from: people by e-mail, nothing private, the
    public channels where an earlier import put them, else in the default project at its
    default level."""
    existing = {}
    if row.created_by_id is not None:
        principal = await principal_of_user(session, row.created_by_id)
        existing = await _existing(session, principal, row)
    allowed: dict[tuple[str, int], bool] = {}
    for place in existing.values():
        where = (place["project_id"], place["level_rank"])
        if where not in allowed:
            allowed[where] = await _may_write(session, principal, row, place)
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
            person: str(user_id) for person, user_id in (await _accounts(session, row)).items()
        },
        "channels": {
            channel["id"]: chosen
            for channel in row.analysis["channels"]
            if channel["kind"] == "public"
            and channel["messages"]
            and (chosen := existing.get(channel["id"], place))
            and allowed.get((chosen["project_id"], chosen["level_rank"]), True)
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


async def _may_write(
    session: AsyncSession, principal: Principal, row: SlackImport, place: dict[str, Any]
) -> bool:
    try:
        await _check_places(session, principal, row, {"": place})
    except ApiError:
        return False
    return True


def insiders(members: Iterable[str], accounts: Mapping[str, uuid.UUID]) -> set[uuid.UUID]:
    """The accounts of who was in a channel of Slack."""
    return {accounts[person] for person in members if person in accounts}


async def _target(
    session: AsyncSession,
    principal: Principal,
    row: SlackImport,
    channel: dict[str, Any],
    place: dict[str, Any],
    inside: set[uuid.UUID],
) -> dict[str, Any]:
    """Where a channel goes: a conversation of its own, or the one an earlier import made
    for it. That one is left alone (``skipped``) when it is not what it was: a public
    channel the admin does not read any more, one in another project or at another level
    than chosen, or a private one with somebody in it who was not in the one of Slack. A
    private one nobody can enter is left out too."""
    private = channel["kind"] != "public"
    if private and not await permissions.readers_of(
        session,
        row.workspace_id,
        uuid.UUID(place["project_id"]),
        place["level_rank"],
        inside,
    ):
        return {**place, "conversation_id": str(uuid.uuid4()), "skipped": "nobody"}
    conversation_id = _conversation_id(row, principal.user_id, channel)
    target = {**place, "conversation_id": str(conversation_id), "created": True, "done": False}
    existing = await session.get(Conversation, conversation_id)
    if existing is None:
        return target
    usable = (
        existing.workspace_id == row.workspace_id
        and existing.kind is ConversationKind.CHANNEL
        and existing.is_private == private
        and _place_of(existing) == place
    )
    people = await member_ids(session, existing.id)
    if usable and private:
        usable = people <= inside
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
        accounts = await _accounts(session, row)
        row.targets = {
            key: await _target(
                session,
                principal,
                row,
                channels[key],
                place,
                insiders(channels[key]["members"], accounts),
            )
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


@dataclass(frozen=True, slots=True)
class Audience:
    """Who will read a channel of the archive, for the admin to choose."""

    # Of a public one that is chosen: how many people.
    readers: int | None = None
    # Of a private one: the people of Slack who were in it, by whether they get in.
    enters: tuple[str, ...] = ()
    stays_out: tuple[str, ...] = ()
    # Whether the caller was in it: only then is it called by its name.
    named: bool = True
    # Where an earlier import put it, and whether another place is chosen now.
    existing: dict[str, Any] | None = None
    moved: bool = False


async def audiences(
    session: AsyncSession, principal: Principal, row: SlackImport
) -> dict[str, Audience]:
    """Of each channel. A private one that is not chosen has no level yet: who has an
    account counts as getting in. Once confirmed, only what is called by name matters."""
    from syna.memory.access import audience_size

    analysis, waiting = row.analysis or {}, row.state is State.ANALYZED
    accounts = await _accounts(session, row)
    known = {person["id"] for person in analysis.get("people", ())}
    everyone = set(accounts.values())
    existing = await _existing(session, principal, row) if waiting else {}
    opened_to_caller = await opened(session, principal, row)
    sizes: dict[tuple[str, int], int] = {}
    allowed: dict[tuple[str, int], set[uuid.UUID]] = {}
    found = {}
    for channel in analysis.get("channels", ()):
        key = channel["id"]
        place = row.choices["channels"].get(key) if waiting else None
        there = existing.get(key)
        moved = bool(place and there and place != there)
        where = (place["project_id"], place["level_rank"]) if place and not moved else None
        if channel["kind"] == "public":
            if where is not None and where not in sizes:
                sizes[where] = await audience_size(
                    session, row.workspace_id, uuid.UUID(where[0]), where[1]
                )
            readers = sizes[where] if where else None
            found[key] = Audience(readers=readers, existing=there, moved=moved)
            continue
        if where is not None and where not in allowed:
            allowed[where] = await permissions.readers_of(
                session, row.workspace_id, uuid.UUID(where[0]), where[1], everyone
            )
        inside = allowed[where] if where else everyone
        members = [person for person in channel["members"] if person in known]
        found[key] = Audience(
            enters=tuple(m for m in members if accounts.get(m) in inside),
            stays_out=tuple(m for m in members if accounts.get(m) not in inside),
            named=principal.user_id in insiders(members, accounts) or key in opened_to_caller,
            existing=there,
            moved=moved,
        )
    return found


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
            SlackImport.state.in_((State.ANALYZED, State.FAILED, State.REMOVE_FAILED)),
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
