"""Putting an account where rows named the invitation it accepted (``syna.databases.invited``).

:func:`accepted` runs in the transaction that adds the member, for every way to join, and
:func:`hold_writers` keeps every write of the workspace out until then, so none is missed. It
is not an edit: no rule or agent starts, and the rows keep their version.
"""

import asyncio
import json
import random
import time
import uuid
from collections.abc import Collection, Iterable, Mapping
from typing import Any

from fastapi import status
from sqlalchemy import (
    ARRAY,
    ColumnElement,
    Select,
    Text,
    Uuid,
    any_,
    cast,
    exists,
    func,
    literal,
    null,
    or_,
    select,
    text,
    true,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from sqlalchemy.orm.attributes import flag_modified

from syna import permissions, realtime, weblinks
from syna.auth.models import User
from syna.automations.models import AutomationRowChange, AutomationRule
from syna.databases import row_access, service
from syna.databases.access import Reader
from syna.databases.assigned import assigned_query
from syna.databases.invited import swapped
from syna.databases.models import Database, DatabaseRow, DatabaseTemplate, DatabaseView
from syna.databases.properties import PropertyType
from syna.databases.rows import to_rows
from syna.db import matches_ids
from syna.errors import ApiError
from syna.notifications import registry
from syna.notifications.models import Notification
from syna.pages import mirror
from syna.pages.models import Page, PageKind
from syna.permissions import Principal
from syna.workspaces import access as access_changes
from syna.workspaces import invited_mentions
from syna.workspaces.models import GroupProject, Invite, Project, Role, Workspace

# How many of the places that mentioned a person their notification names.
SHOWN_PLACES = 20
# How long an acceptance steps aside for writes under way before it waits in line.
_PATIENCE = 5.0

ASSIGNED = "invited_assignments"
MENTIONED = "invited_mentions"
INVITE = "invite"


# --- Locks -------------------------------------------------------------------------------


async def hold_writers(session: AsyncSession, *workspace_ids: uuid.UUID) -> None:
    """Wait for the writes under way in these workspaces and keep the next ones out until the
    transaction ends. Reading goes on. Call it before taking any other lock.

    A write holds the workspace, or its project, or its database, in different orders. So
    none is waited for while holding another: when one is taken, everything is let go and
    asked for again. After a while it waits in line, as any other change does.
    """
    ids = sorted(workspace_ids)
    if not ids:
        return
    databases = select(Page.id).where(Page.workspace_id.in_(ids), Page.kind == PageKind.DATABASE)
    deadline = time.monotonic() + _PATIENCE
    while True:
        nowait = time.monotonic() < deadline
        try:
            async with session.begin_nested():
                for column, matches in (
                    (Workspace.id, Workspace.id.in_(ids)),
                    (Project.id, Project.workspace_id.in_(ids)),
                    (Database.id, Database.id.in_(databases)),
                ):
                    await session.execute(
                        select(column)
                        .where(matches)
                        .order_by(column)
                        .with_for_update(
                            key_share=True, nowait=nowait and column is not Workspace.id
                        )
                    )
            return
        except DBAPIError as error:
            if not nowait or getattr(error.orig, "sqlstate", None) != "55P03":
                raise
        await asyncio.sleep(random.uniform(0.02, 0.08))


# --- Putting someone in their place ------------------------------------------------------


def _without_empty(values: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in values.items() if value != []}


# Every list of the row that names them, so that a row met through two properties is
# written once. An emptied value is dropped, as an update of the row does.
_SWAP_ROWS = text(
    """
    WITH people AS (
        SELECT d.id AS database_id, prop ->> 'id' AS property_id
        FROM databases d
        JOIN pages p ON p.id = d.id
        CROSS JOIN LATERAL jsonb_array_elements(d.properties) prop
        WHERE p.workspace_id = :workspace_id
        AND (CAST(:project_id AS uuid) IS NULL OR p.project_id = :project_id)
        AND prop ->> 'type' = 'person'
    ), held AS (
        SELECT DISTINCT r.id
        FROM people
        CROSS JOIN unnest(CAST(:old AS text[])) old(id)
        JOIN database_rows r ON r.database_id = people.database_id
        AND r.values @> jsonb_build_object(people.property_id, jsonb_build_array(old.id))
    ), followed AS (
        -- What a rule did to the row can still be undone, as before.
        UPDATE automation_row_changes c SET row_version = c.row_version + 1
        FROM held JOIN database_rows r ON r.id = held.id
        WHERE c.row_id = r.id AND c.row_version = r.version
    )
    UPDATE database_rows r SET version = r.version + 1, values = (
        SELECT coalesce(jsonb_object_agg(cell.key, cell.value)
            FILTER (WHERE cell.value IS NOT NULL), '{}'::jsonb)
        FROM (
            SELECT c.key, CASE
                WHEN jsonb_typeof(c.value) = 'array' AND c.value ?| CAST(:old AS text[]) THEN (
                    SELECT jsonb_agg(to_jsonb(one.id) ORDER BY one.place) FROM (
                        SELECT named.id, min(named.place) AS place FROM (
                            SELECT CASE WHEN item.id = ANY(CAST(:old AS text[]))
                                THEN CAST(:new AS text) ELSE item.id END AS id, item.place
                            FROM jsonb_array_elements_text(c.value)
                                WITH ORDINALITY item(id, place)
                        ) named WHERE named.id IS NOT NULL GROUP BY named.id
                    ) one
                ) ELSE c.value END AS value
            FROM jsonb_each(r.values) c
        ) cell
    )
    FROM held WHERE held.id = r.id
    RETURNING r.id, r.database_id
    """
)


async def replace(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    old: Collection[uuid.UUID],
    new: uuid.UUID | None,
    *,
    project_id: uuid.UUID | None = None,
    withdrawn: bool = False,
) -> dict[uuid.UUID, list[uuid.UUID]]:
    """Put ``new`` in the place of the invitations ``old`` in every database of the workspace,
    or of one project, trash included; returns the rows changed, by database.

    The caller holds the workspace (:func:`hold_writers`) and settles who reads the rows.
    Without ``new`` the rows and the templates lose the person; what selects by them (filters)
    stays and finds nobody, as after a member left. When the invitation is ``withdrawn``,
    ``new`` takes the rows there are and not the work to come: templates and rules lose the
    person, and a rule that has nobody left is paused.
    """
    if not old:
        return {}
    ids = sorted(str(item) for item in old)
    person = None if new is None else str(new)
    changed: dict[uuid.UUID, list[uuid.UUID]] = {}
    for row_id, database_id in await session.execute(
        _SWAP_ROWS,
        {"workspace_id": workspace_id, "project_id": project_id, "old": ids, "new": person},
    ):
        changed.setdefault(database_id, []).append(row_id)
    touched = set(changed)
    databases = select(Page.id).where(
        Page.workspace_id == workspace_id, Page.kind == PageKind.DATABASE
    )
    if project_id is not None:
        databases = databases.where(Page.project_id == project_id)

    def naming(*columns: Any) -> Any:
        return or_(
            *(
                cast(column, Text).like(any_(literal([f'%"{item}"%' for item in ids], ARRAY(Text))))
                for column in columns
            )
        )

    later = None if withdrawn else person
    locked = {"populate_existing": True}
    templates = select(DatabaseTemplate).where(
        DatabaseTemplate.database_id.in_(databases), naming(DatabaseTemplate.values)
    )
    for template in await session.scalars(templates.with_for_update().execution_options(**locked)):
        template.values = _without_empty(swapped(template.values, ids, later))
        touched.add(template.database_id)

    undoable = select(Database.id, Database.conversion_undo).where(
        Database.id.in_(databases), naming(Database.conversion_undo)
    )
    for database_id, undo in (await session.execute(undoable)).all():
        undo = swapped(undo, ids, person) | {"templates": swapped(undo["templates"], ids, later)}
        for kept in ("rows", "templates"):
            # What it wrote, as the row says it: an emptied value is no value.
            undo[kept] = {
                key: [None if value == [] else value for value in values]
                for key, values in undo[kept].items()
            }
        await session.execute(
            update(Database).where(Database.id == database_id).values(conversion_undo=undo)
        )

    if person is not None:
        touched |= await _replace_in_settings(session, databases, naming, ids, person)
    if withdrawn:
        await _drop_from_rules(session, workspace_id, naming, ids)
    elif person is not None:
        await _replace_in_rules(session, workspace_id, naming, ids, person)
    await _replace_in_history(session, workspace_id, project_id, naming, ids, person)
    await session.flush()
    await mirror.mark_for_sync(session, [row_id for rows in changed.values() for row_id in rows])
    for database_id in sorted(touched):
        await realtime.publish(
            session,
            "database_rows.changed",
            {"database_id": database_id},
            to_rows(workspace_id, database_id, []),
        )
    return changed


async def _replace_in_settings(
    session: AsyncSession, databases: Any, naming: Any, ids: list[str], person: str
) -> set[uuid.UUID]:
    """The filters of rollups, and the filters, colours and groups of views, removed ones and
    those of pages included. Nobody edited them: what a conversion kept to undo them still
    recognises them."""
    touched = set()
    digests = {}
    for database in await session.scalars(
        select(Database)
        .where(Database.id.in_(databases), naming(Database.properties))
        .execution_options(populate_existing=True)
    ):
        before, database.properties = (
            database.properties,
            swapped(database.properties, ids, person),
        )
        for old, new in zip(before, database.properties, strict=True):
            if old["type"] == PropertyType.ROLLUP and old != new and old["config"].get("filter"):
                digests[f"{database.id}/{old['id']}"] = [
                    service.conversion_digest(prop["config"]["filter"]).hexdigest()
                    for prop in (old, new)
                ]
        await session.execute(
            update(AutomationRowChange)
            .where(
                AutomationRowChange.row_id.in_(
                    select(DatabaseRow.id).where(DatabaseRow.database_id == database.id)
                ),
                AutomationRowChange.schema_version == database.schema_version,
            )
            .values(schema_version=database.schema_version + 1)
            .execution_options(synchronize_session=False)
        )
        database.schema_version += 1
        touched.add(database.id)
    for view in await session.scalars(
        select(DatabaseView)
        .where(DatabaseView.database_id.in_(databases), naming(DatabaseView.config))
        .with_for_update()
        .execution_options(populate_existing=True)
    ):
        config = swapped(view.config, ids, person)
        if config.get("filter") != view.config.get("filter"):
            # A filter being edited on the old one is read again before it is saved.
            view.filter_revision += 1
        view.config = config
        flag_modified(view, "updated_at")
        touched.add(view.database_id)
    if digests:
        kept = Database.conversion_undo["rollups"]
        undoable = select(Database.id, Database.conversion_undo).where(
            Database.id.in_(databases), kept.has_any(literal(list(digests), ARRAY(Text)))
        )
        for database_id, undo in (await session.execute(undoable)).all():
            for key, (old, new) in digests.items():
                saved = undo["rollups"].get(key)
                if saved and saved["digest"] == old:
                    saved["digest"] = new
            await session.execute(
                update(Database).where(Database.id == database_id).values(conversion_undo=undo)
            )
    return touched


async def _replace_in_rules(
    session: AsyncSession, workspace_id: uuid.UUID, naming: Any, ids: list[str], person: str
) -> None:
    """What rules wait for, look for and write."""
    for rule in await _rules_naming(session, workspace_id, naming):
        rule.trigger = swapped(rule.trigger, ids, person)
        rule.conditions = swapped(rule.conditions, ids, person)
        rule.action = swapped(rule.action, ids, person)


async def _rules_naming(
    session: AsyncSession, workspace_id: uuid.UUID, naming: Any
) -> Iterable[AutomationRule]:
    return await session.scalars(
        select(AutomationRule)
        .where(
            AutomationRule.workspace_id == workspace_id,
            naming(AutomationRule.trigger, AutomationRule.conditions, AutomationRule.action),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def _names(value: Any, ids: Collection[str]) -> bool:
    return any(invite_id in json.dumps(value) for invite_id in ids)


def _only_names(value: Any, ids: Collection[str]) -> bool:
    """Whether some list in ``value`` names nobody else than ``ids``."""
    if isinstance(value, Mapping):
        return any(_only_names(item, ids) for item in value.values())
    if not isinstance(value, list) or not value:
        return False
    if all(isinstance(item, str) for item in value):
        return all(item in ids for item in value)
    return any(_only_names(item, ids) for item in value)


async def _drop_from_rules(
    session: AsyncSession, workspace_id: uuid.UUID, naming: Any, ids: list[str]
) -> None:
    """Rules stop giving rows to a person whose invitation is withdrawn. One that gives them to
    nobody else, or waits for that person, is paused as it is, and its owner is told."""
    from syna.automations import engine

    for rule in list(await _rules_naming(session, workspace_id, naming)):
        action = swapped(rule.action, ids, None)
        if _names(rule.trigger, ids) or _names(action, ids) or _only_names(rule.action, ids):
            if rule.enabled and rule.paused_at is None:
                await engine.pause(
                    session,
                    rule,
                    engine.PAUSE_INVITE_WITHDRAWN,
                    "The invitation of a person this rule names was withdrawn",
                )
        else:
            rule.action = action


async def _replace_in_history(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | None,
    naming: Any,
    ids: list[str],
    person: str | None,
) -> None:
    """What rules wrote and can be undone, or proposed and waits for a yes."""

    def settled(values: Mapping[str, Any]) -> dict[str, Any]:
        found = swapped(values, ids, person)
        return {key: None if value == [] else value for key, value in found.items()}

    for change in await session.scalars(
        select(AutomationRowChange)
        .join(Page, Page.id == AutomationRowChange.row_id)
        .where(
            Page.workspace_id == workspace_id,
            true() if project_id is None else Page.project_id == project_id,
            naming(AutomationRowChange.previous, AutomationRowChange.proposed),
        )
        .with_for_update(of=AutomationRowChange)
        .execution_options(populate_existing=True)
    ):
        if change.state == "pending" and person is None and _only_names(change.proposed, ids):
            # A proposal to give the row to them does not become one to take it from everyone.
            change.state = "dismissed"
        change.previous = settled(change.previous)
        change.proposed = settled(change.proposed)


# --- Joining -----------------------------------------------------------------------------


async def accepted(session: AsyncSession, invite: Invite, user: User) -> list[uuid.UUID]:
    """Give the new member what was assigned to their invitation, and to the other ones of the
    same address, which it closes; returns the rows. One as a guest closes no other: who
    invites guests holds its link, and need not be an admin. Call it once they are a member, before
    ``invite.accept`` settles who reads the rows limited to their people."""
    from syna.pages import new_readers

    invite.accepted_by_id = user.id
    # After their membership and before the rows, as in any change of people.
    await new_readers.hold(session, invite.workspace_id)
    closed = (
        []
        if invite.role is Role.GUEST
        else await session.scalars(
            update(Invite)
            .where(
                Invite.workspace_id == invite.workspace_id,
                func.lower(Invite.email) == invite.email.lower(),
                Invite.accepted_at.is_(None),
                Invite.id != invite.id,
            )
            .values(accepted_at=invite.accepted_at, accepted_by_id=user.id)
            .returning(Invite.id)
            .execution_options(synchronize_session=False)
        )
    )
    ids = [invite.id, *closed]
    invite.mentioned_in = await invited_mentions.accepted(
        session, invite.workspace_id, ids, user.id
    )
    changed = await replace(session, invite.workspace_id, ids, user.id)
    return [row_id for rows in changed.values() for row_id in rows]


async def announce(
    session: AsyncSession, invite: Invite, user: User, row_ids: Collection[uuid.UUID]
) -> None:
    """One notification for everything that waited for them: the open tasks and the mentions
    they can read."""
    if invite.mentioned_in:
        invite.mentioned_in = await invited_mentions.readable(session, invite, invite.mentioned_in)
    if row_ids:
        principal = Principal(user_id=user.id, two_step_verified=True)
        scope = permissions.access_scope_cte(principal)
        waiting = (
            assigned_query(principal, scope)
            .order_by(None)
            .where(Page.workspace_id == invite.workspace_id, matches_ids(Page.id, row_ids))
            .with_only_columns(Page.id)
            .subquery()
        )
        invite.assigned_count = await session.scalar(select(func.count()).select_from(waiting)) or 0
    await tell(session, invite, user.id)


async def told_by(session: AsyncSession, closed: Invite) -> Invite | None:
    """Of the invitations one acceptance closed (``accepted``), all at the same moment, the one
    its notification is about, held: that told already, or always the same one."""
    told = exists().where(Notification.source_type == INVITE, Notification.source_id == Invite.id)
    return await session.scalar(
        select(Invite)
        .where(
            Invite.workspace_id == closed.workspace_id,
            Invite.accepted_by_id == closed.accepted_by_id,
            Invite.accepted_at == closed.accepted_at,
        )
        .order_by(told.desc(), Invite.id)
        .limit(1)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


async def tell(session: AsyncSession, invite: Invite, user_id: uuid.UUID) -> None:
    """Notify who joined of what waited for them, once for each invitation."""
    await session.flush()
    if not (invite.assigned_count or invite.mentioned_in) or await session.scalar(
        select(
            exists().where(Notification.source_type == INVITE, Notification.source_id == invite.id)
        )
    ):
        return
    created = await registry.create(
        session,
        registry.Notice(
            kind=ASSIGNED if invite.assigned_count else MENTIONED,
            workspace_id=invite.workspace_id,
            user_ids=[user_id],
            source=registry.Ref(INVITE, invite.id),
            target=registry.Ref(INVITE, invite.id),
        ),
    )
    await registry.publish(session, created)


class _InviteSource:
    """An accepted invitation, for who accepted it while they are in the workspace."""

    name = INVITE

    def tenancy(self) -> Select:
        return select(Invite.id, Invite.workspace_id, cast(null(), Uuid).label("project_id"))

    def readable(self, principal: Principal, workspace_id: uuid.UUID | None) -> Select:
        reached = permissions.workspace_scope(principal, workspace_id=workspace_id).subquery()
        return select(Invite.id).where(
            Invite.accepted_by_id == principal.user_id,
            Invite.workspace_id.in_(select(reached.c.workspace_id)),
        )

    def delivery_visible(self, principal: Principal) -> ColumnElement[bool]:
        """Mentions alone are listed and counted while one of their places can be opened."""
        return or_(
            Notification.kind != MENTIONED,
            invited_mentions.any_open(principal, Notification.source_id),
        )

    async def readers(
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        source_id: uuid.UUID,
        user_ids: Collection[uuid.UUID],
    ) -> set[uuid.UUID]:
        found = set()
        for user_id in user_ids:
            principal = Principal(user_id=user_id, two_step_verified=True)
            if await session.scalar(
                self.readable(principal, workspace_id).where(Invite.id == source_id)
            ):
                found.add(user_id)
        return found

    async def silenced(
        self, session: AsyncSession, source_id: uuid.UUID, user_ids: Collection[uuid.UUID]
    ) -> set[uuid.UUID]:
        return set()

    async def render(
        self, session: AsyncSession, principal: Principal, notifications: list[Notification]
    ) -> dict[uuid.UUID, registry.Rendered]:
        rows = await session.execute(
            self.readable(principal, None)
            .add_columns(Invite.workspace_id, Invite.assigned_count, Invite.mentioned_in)
            .add_columns(Workspace.slug)
            .join(Workspace, Workspace.id == Invite.workspace_id)
            .where(Invite.id.in_({item.source_id for item in notifications}))
        )
        waiting = {row.id: row for row in rows}
        rendered = {}
        for item in notifications:
            if (row := waiting.get(item.source_id)) is None:
                continue
            places, level_rank = await invited_mentions.places(
                session, principal, row.workspace_id, row.mentioned_in
            )
            mentions = len(places)
            if item.kind == MENTIONED and not places:
                continue
            rendered[item.id] = registry.Rendered(
                place=None,
                excerpt=None,
                count=row.assigned_count if item.kind == ASSIGNED else mentions,
                path=weblinks.tasks(row.slug) if item.kind == ASSIGNED else places[0].path,
                level_rank=level_rank,
                mentions=mentions,
                places=places[:SHOWN_PLACES],
            )
        return rendered


registry.register_source(_InviteSource())


# --- Withdrawing -------------------------------------------------------------------------


def _held(workspace_id: uuid.UUID, invite_id: uuid.UUID):
    """The rows assigned to an invitation, joined with their database, its page (returned) and
    the definition of the property (returned)."""
    parent = aliased(Page)
    prop = func.jsonb_array_elements(Database.properties).table_valued("value")
    definition = prop.c.value.cast(JSONB)
    held = func.jsonb_build_object(
        definition["id"].astext, func.jsonb_build_array(str(invite_id)), type_=JSONB
    )
    rows = (
        select(DatabaseRow.id)
        .distinct()
        .select_from(Database)
        .join(prop, true())
        .join(
            DatabaseRow,
            (DatabaseRow.database_id == Database.id) & DatabaseRow.values.contains(held),
        )
        .join(Page, Page.id == DatabaseRow.id)
        .join(parent, parent.id == Database.id)
        .where(parent.workspace_id == workspace_id, definition["type"].astext == "person")
    )
    return rows, parent, definition


async def has_assignments(
    session: AsyncSession, workspace_id: uuid.UUID, invite_id: uuid.UUID
) -> bool:
    """Whether any row is, also in the trash or where the caller does not read."""
    rows, _, _ = _held(workspace_id, invite_id)
    return bool(await session.scalar(select(rows.exists())))


async def opens_more(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    email: str,
    group_ids: Collection[uuid.UUID],
) -> bool:
    """Whether who accepts an invitation of this address, given no more than ``principal`` has
    and what these groups open, would read rows that are not of ``principal``: those a database
    keeps for the people they are assigned to. An acceptance takes what is assigned to every
    invitation of the address."""
    reader = Reader(principal)
    opened = select(GroupProject.project_id).where(
        GroupProject.workspace_id == workspace_id, matches_ids(GroupProject.group_id, group_ids)
    )
    invite_ids = await session.scalars(
        select(Invite.id).where(
            Invite.workspace_id == workspace_id,
            func.lower(Invite.email) == email.lower(),
            Invite.accepted_at.is_(None),
        )
    )
    for invite_id in invite_ids.all():
        rows, parent, _ = _held(workspace_id, invite_id)
        kept = rows.where(
            Page.audience_id.is_not(None),
            or_(
                reader.can_read(parent.project_id, parent.level_rank, parent.audience_id),
                parent.project_id.in_(opened),
            ),
            ~reader.can_read(Page.project_id, Page.level_rank, Page.audience_id),
        )
        if await session.scalar(select(kept.exists())):
            return True
    return False


async def assignments(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID, invite_id: uuid.UUID
) -> int:
    """How many rows the caller can read are assigned to an invitation. What they cannot read
    is not told, not even as a number."""
    reader = Reader(principal)
    rows, parent, definition = _held(workspace_id, invite_id)
    rows = rows.where(
        parent.trashed_at.is_(None),
        Page.trashed_at.is_(None),
        definition["deleted_at"].astext.is_(None),
        reader.can_read(parent.project_id, parent.level_rank, parent.audience_id),
        reader.can_read(Page.project_id, Page.level_rank, Page.audience_id),
    ).subquery()
    return await session.scalar(select(func.count()).select_from(rows)) or 0


async def withdraw(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    invite_id: uuid.UUID,
    *,
    clear: bool,
    reassign_to: uuid.UUID | None,
) -> str:
    """Take what is assigned to an invitation from it, before it is withdrawn, and lock it as
    an acceptance does; returns its address. Refused, with the number of rows the caller can
    read, when there are some and the caller did not say what becomes of them."""
    from syna.pages import new_readers

    await hold_writers(session, workspace_id)
    email = await session.scalar(
        select(Invite.email)
        .where(
            Invite.id == invite_id,
            Invite.workspace_id == workspace_id,
            Invite.accepted_at.is_(None),
        )
        .with_for_update()
    )
    if email is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "invite.not_found", "Invite not found")
    if reassign_to is not None:
        if clear or not await permissions.members_with_access(session, workspace_id, [reassign_to]):
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "invite.reassign_to_member",
                "Choose a member of the workspace, or leave the rows unassigned",
            )
    elif not clear and (count := await assignments(session, principal, workspace_id, invite_id)):
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "invite.has_assignments",
            f"{count} rows are assigned to this person: pass them to a member or leave them "
            "unassigned",
            params={"count": count},
        )
    await new_readers.hold(session, workspace_id)
    changed = await replace(session, workspace_id, [invite_id], reassign_to, withdrawn=True)
    if reassign_to is not None:
        for database_id in sorted(changed):
            await row_access.sync(session, database_id, changed[database_id])
        await access_changes.announce(session, workspace_id, [reassign_to])
    return email
