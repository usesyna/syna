"""Read the action items of a meeting and approve them into the rows of a database."""

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.ask.provenance import Place, Provenance, check_target, marked
from syna.auth.models import User, UserKind
from syna.databases import rows
from syna.databases import service as databases
from syna.databases.access import Reader, get_database
from syna.databases.models import Database, DatabaseRow
from syna.databases.properties import Property, Schema
from syna.databases.properties import PropertyType as T
from syna.errors import ApiError
from syna.meeting_actions.models import MeetingActionRow
from syna.meeting_actions.parsing import fold, written_actions
from syna.meeting_actions.schemas import (
    ActionOption,
    ActionProposal,
    ActionRow,
    ActionTarget,
    MeetingActions,
    MeetingActionsApprove,
    MeetingActionsApproved,
)
from syna.memory import access
from syna.memory.errors import ItemNotFound
from syna.memory.models import MemoryItem, MemoryKind
from syna.pages import dependencies, document
from syna.pages import service as pages
from syna.pages.models import Page
from syna.permissions import Principal, get_project_access
from syna.workspaces import people
from syna.workspaces.models import (
    Project,
    ProjectVisibility,
    Role,
    Workspace,
    WorkspaceMember,
)

TRANSCRIPT = "transcript"
# The name of the "type" property of a tracker, in the languages of the presets.
_TYPE_NAMES = frozenset({"type", "tipo"})
# The name of the "reporter" property of a tracker: the person who raised the issue.
_REPORTER_NAMES = frozenset({"reporter", "segnalata da"})


def _provenance(item: MemoryItem) -> Provenance:
    provenance = Provenance()
    provenance.add(item)
    return provenance


def _is_meeting(item: MemoryItem) -> bool:
    return item.kind is MemoryKind.SOURCE and item.item_type == TRANSCRIPT


async def _members(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID
) -> dict[str, list[uuid.UUID]]:
    """The people of a workspace the caller may know of, by folded name: a name shared by two
    people names both."""
    known = await people.seen(session, principal, workspace_id)
    found = await session.execute(
        select(User.id, User.name)
        .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
        .where(
            WorkspaceMember.workspace_id == workspace_id,
            permissions.HAS_ACCESS,
            User.kind == UserKind.PERSON,
            people.among(User.id, known),
        )
    )
    names: dict[str, list[uuid.UUID]] = {}
    for user_id, name in found:
        names.setdefault(fold(name), []).append(user_id)
    return names


async def _links(
    session: AsyncSession, item_id: uuid.UUID
) -> tuple[dict[str, uuid.UUID], dict[str, str | None]]:
    """The rows created from a meeting, by action item, and whom each one was given to.

    A row in the trash still holds its action item: restoring it must not leave a second row
    for the same action, so the action is created again only once its row is deleted for good.
    """
    found = await session.execute(
        select(MeetingActionRow.fingerprint, MeetingActionRow.row_id, MeetingActionRow.owner)
        .join(Page, Page.id == MeetingActionRow.row_id)
        .where(MeetingActionRow.item_id == item_id)
        .order_by(
            Page.trashed_at.is_(None), MeetingActionRow.created_at.desc(), MeetingActionRow.id
        )
    )
    # The one shown comes last: a row that is not in the trash, the oldest first.
    rows: dict[str, uuid.UUID] = {}
    owners: dict[str, str | None] = {}
    for fingerprint, row_id, owner in found:
        rows[fingerprint] = row_id
        owners[fingerprint] = owner
    return rows, owners


def _key(properties: list[dict[str, Any]], number: int | None) -> str | None:
    if number is None:
        return None
    for prop in Schema(properties).active:
        if prop.type is T.UNIQUE_ID:
            prefix = prop.config.get("prefix")
            return f"{prefix}-{number}" if prefix else str(number)
    return None


async def _readable_rows(
    session: AsyncSession, principal: Principal, row_ids: list[uuid.UUID]
) -> dict[uuid.UUID, ActionRow]:
    if not row_ids:
        return {}
    found = await session.execute(
        select(Page.id, Page.parent_id, Page.project_id, Page.title, DatabaseRow.number, Database)
        .join(DatabaseRow, DatabaseRow.id == Page.id)
        .join(Database, Database.id == Page.parent_id)
        .where(
            Page.id.in_(row_ids),
            Page.trashed_at.is_(None),
            Reader(principal).can_read(Page.project_id, Page.level_rank, Page.audience_id),
        )
    )
    return {
        row_id: ActionRow(
            id=row_id,
            database_id=database_id,
            project_id=project_id,
            title=title,
            key=_key(database.properties, number),
        )
        for row_id, database_id, project_id, title, number, database in found
    }


async def _may_receive(
    session: AsyncSession, principal: Principal, item: MemoryItem, page: Page, level: int
) -> bool:
    """Whether the text of the meeting may be written into a database page at ``level``:
    its readers must already read the meeting (derived content never widens the audience)."""
    refusal = await check_target(
        session,
        principal,
        _provenance(item),
        Place(item.workspace_id, page.project_id, level),
    )
    return refusal is None


async def _targets(
    session: AsyncSession, principal: Principal, item: MemoryItem
) -> list[ActionTarget]:
    """The databases the caller can add rows to, that look like a tracker (they have a person
    property to assign and a status) and that may hold the text of this meeting."""
    if item.audience_id is not None:
        return []
    candidates = await databases.list_databases(session, principal, item.workspace_id)
    schemas = {
        database_id: (properties, settings)
        for database_id, properties, settings in (
            await session.execute(
                select(Database.id, Database.properties, Database.task_settings).where(
                    Database.id.in_([page.id for page in candidates])
                )
            )
        ).all()
    }
    editable: dict[uuid.UUID, bool] = {}
    placed: dict[tuple[uuid.UUID, int], bool] = {}
    targets = []
    for page in candidates:
        properties, settings = schemas.get(page.id, ([], {}))
        active = Schema(properties).active
        assignee = _tracker_assignee(active, settings)
        if assignee is None:
            continue
        if page.project_id not in editable:
            project = await get_project_access(session, principal, page.project_id)
            editable[page.project_id] = project is not None and project.role.at_least(Role.EDITOR)
        if not editable[page.project_id]:
            continue
        level = max(page.level_rank, item.level_rank)
        if (page.project_id, level) not in placed:
            placed[page.project_id, level] = await _may_receive(
                session, principal, item, page, level
            )
        if not placed[page.project_id, level]:
            continue
        found = await pages.find_page(session, principal, page.id)
        if found is None or not found.access.role.at_least(Role.EDITOR):
            continue
        kind = next(
            (
                prop
                for prop in active
                if prop.type is T.SELECT and prop.name.strip().casefold() in _TYPE_NAMES
            ),
            None,
        )
        due = _first(active, T.DATE)
        targets.append(
            ActionTarget(
                id=page.id,
                project_id=page.project_id,
                title=page.title,
                icon=page.icon,
                level_rank=page.level_rank,
                assignee_property_id=assignee.id,
                due_property_id=due.id if due else None,
                type_property_id=kind.id if kind else None,
                type_options=[
                    ActionOption(id=option["id"], name=option["name"])
                    for option in (kind.options if kind else [])
                ],
            )
        )
    return targets


def _first(properties: list[Property], kind: T) -> Property | None:
    return next((prop for prop in properties if prop.type is kind), None)


def _tracker_assignee(properties: list[Property], settings: dict[str, Any]) -> Property | None:
    """The property an action item is assigned by, when the database looks like a tracker:
    it has a person property to assign and a status. Listing and approving share this."""
    if _first(properties, T.STATUS) is None:
        return None
    return _assignee(properties, settings)


def _assignee(properties: list[Property], settings: dict[str, Any]) -> Property | None:
    """The person property the database assigns by (the one its tasks are listed from), or
    else the first one."""
    people = [prop for prop in properties if prop.type is T.PERSON]
    configured = settings.get("assigned_property")
    return next((prop for prop in people if prop.id == configured), None) or (
        people[0] if people else None
    )


def provider_assignees(item: MemoryItem) -> set[tuple[str, str]]:
    """The assignees the provider gave, as the folded text of the action and its owner. They
    are owners even when nobody at the meeting or in the workspace has that name."""
    given = item.meta.get("action_owners")
    if not isinstance(given, list):
        return set()
    return {
        (fold(entry["text"]), fold(entry["assignee"]))
        for entry in given
        if isinstance(entry, dict)
        and isinstance(entry.get("text"), str)
        and isinstance(entry.get("assignee"), str)
    }


async def _reporter(
    session: AsyncSession, principal: Principal, database: Database
) -> Property | None:
    """The property that names who raised an issue, when the approver is a person to name."""
    active = Schema(database.properties).active
    assignee = _tracker_assignee(active, database.task_settings)
    prop = next(
        (
            prop
            for prop in active
            if prop.type is T.PERSON
            and prop.name.strip().casefold() in _REPORTER_NAMES
            and (assignee is None or prop.id != assignee.id)
        ),
        None,
    )
    if prop is None:
        return None
    kind = await session.scalar(select(User.kind).where(User.id == principal.user_id))
    return prop if kind is UserKind.PERSON else None


async def _read(
    session: AsyncSession, principal: Principal, item: MemoryItem
) -> list[ActionProposal]:
    members = await _members(session, principal, item.workspace_id)
    participants = item.meta.get("participants")
    folded_names = set(members)
    if isinstance(participants, list):
        folded_names |= {fold(name) for name in participants if isinstance(name, str)}
    links, owners = await _links(session, item.id)
    shown = await _readable_rows(session, principal, list(links.values()))
    proposals = []
    for action in written_actions(item.body, folded_names, provider_assignees(item), owners):
        owner = action.owner
        ids = members.get(fold(owner), []) if owner else []
        linked = links.get(action.id)
        proposals.append(
            ActionProposal(
                id=action.id,
                text=action.text,
                owner_name=owner,
                user_id=ids[0] if len(ids) == 1 else None,
                owner_ambiguous=len(ids) > 1,
                done=action.done,
                row=shown.get(linked) if linked else None,
                created=linked is not None,
            )
        )
    return proposals


async def proposals(
    session: AsyncSession, principal: Principal, item_id: uuid.UUID
) -> MeetingActions:
    item = await access.get_readable(session, principal, item_id)
    if not _is_meeting(item):
        return MeetingActions(items=[], targets=[])
    items = await _read(session, principal, item)
    targets = await _targets(session, principal, item) if items else []
    return MeetingActions(items=items, targets=targets)


def _conflict(code: str, detail: str) -> ApiError:
    return ApiError(409, f"meeting_actions.{code}", detail)


async def _cite(
    session: AsyncSession, row_id: uuid.UUID, item_id: uuid.UUID, editor_id: uuid.UUID
) -> None:
    """Make the body of a row one line: a citation of the meeting it came from."""
    content = document.from_text(" ")
    paragraph = content["content"][0]["content"][0]["content"][0]
    paragraph["content"] = [{"type": "memoryCitation", "attrs": {"itemId": str(item_id)}}]
    doc = document.load(None)
    document.replace_content(doc, content)
    plain, snapshot = document.derive(doc)
    await pages.store_content(
        session, row_id, state=doc.get_update(), text=plain, snapshot=snapshot, editor_id=editor_id
    )


async def approve(
    session: AsyncSession,
    principal: Principal,
    item_id: uuid.UUID,
    payload: MeetingActionsApprove,
) -> MeetingActionsApproved:
    item = await access.get_readable(session, principal, item_id)
    if not _is_meeting(item):
        raise ItemNotFound()
    database_page = await get_database(session, principal, payload.database_id, Role.EDITOR)
    if database_page.page.workspace_id != item.workspace_id:
        raise ItemNotFound()
    # Locked in the order a change of access takes its locks, so that one waits for the other:
    # the workspace, the projects of the meeting and of the database (by id), the approver's
    # grants, then the meeting. Everything that decides whether the approval may commit is
    # read again once they are held: a project made private or an editor downgraded in the
    # meantime stops it.
    meeting_project = item.project_id
    database_project = database_page.page.project_id
    await session.execute(
        select(Workspace.id).where(Workspace.id == item.workspace_id).with_for_update(read=True)
    )
    await pages.lock_tree(session, meeting_project, database_project)
    await permissions.lock_membership(session, principal, item.workspace_id)
    # One approval at a time per meeting: two people never create the same row. The whole row
    # is read again under the lock, so that a move made meanwhile is seen, not a cached project.
    await session.execute(
        select(MemoryItem)
        .where(MemoryItem.id == item_id)
        .with_for_update(of=MemoryItem)
        .execution_options(populate_existing=True)
    )
    item = await access.get_readable(session, principal, item_id)
    if not _is_meeting(item):
        raise ItemNotFound()
    found = await get_database(session, principal, payload.database_id, Role.EDITOR)
    if found.page.workspace_id != item.workspace_id:
        raise ItemNotFound()
    if item.project_id != meeting_project or found.page.project_id != database_project:
        raise _conflict("moved", "The meeting or the database moved: try again")
    if item.audience_id is not None:
        raise _conflict("private", "The action items of a private meeting cannot be shared")
    database = await rows.lock_with_partners(session, found.id, exclusive=True)
    if _tracker_assignee(Schema(database.properties).active, database.task_settings) is None:
        raise _conflict("not_a_tracker", "This database has no person and status property")
    level = max(found.page.level_rank, item.level_rank)
    if not await _may_receive(session, principal, item, found.page, level):
        raise ApiError(409, "content.source_audience", "This audience cannot read the meeting")
    wanted = {proposal.id: proposal for proposal in await _read(session, principal, item)}
    chosen = [approval.id for approval in payload.items]
    if len(set(chosen)) != len(chosen) or any(key not in wanted for key in chosen):
        raise ApiError(422, "meeting_actions.unknown", "Not an action item of this meeting")
    if any(wanted[key].created for key in chosen):
        raise _conflict("already_created", "An action item was already created in a database")
    private = list(
        await session.scalars(
            select(Project.id).where(
                Project.id == item.project_id, permissions.readership() == ProjectVisibility.PRIVATE
            )
        )
    )
    reporter = await _reporter(session, principal, database)
    created: list[uuid.UUID] = []
    for approval in payload.items:
        values = dict(approval.values)
        if reporter is not None:
            # Who approves raises the issue, whoever the meeting gave it to: the property is
            # taken out of the input however it is keyed (by id or by exact name).
            schema = Schema(database.properties)
            values = {
                key: value
                for key, value in values.items()
                if (prop := schema.get(key) or schema.by_name(key)) is None
                or prop.id != reporter.id
            }
            values[reporter.id] = [str(principal.user_id)]
        row_id = await rows.create_row(
            session,
            principal,
            found,
            title=approval.title,
            values=values,
            level_rank=level,
        )
        await _cite(session, row_id, item.id, principal.user_id)
        # The row keeps the meeting as an input: it cannot be moved where the meeting is not read.
        await dependencies.record(
            session,
            item.workspace_id,
            "page",
            row_id,
            [item.id],
            provenance=marked(_provenance(item), private).dump(),
        )
        session.add(
            MeetingActionRow(
                item_id=item.id,
                fingerprint=approval.id,
                owner=fold(owner) if (owner := wanted[approval.id].owner_name) else None,
                row_id=row_id,
                created_by_id=principal.user_id,
            )
        )
        created.append(row_id)
    await session.flush()
    shown = await _readable_rows(session, principal, created)
    return MeetingActionsApproved(rows=[shown[row_id] for row_id in created if row_id in shown])
