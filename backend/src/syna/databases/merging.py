"""Merging duplicate rows: one row keeps what several held, the others go to the trash.

The row kept keeps its own values; what it lacks comes from the others, in the order
given, and lists (options, people, links, files) are joined. Rows that link to a duplicate
link to the row kept too. The duplicates hold on to what they had, so one taken out of the
trash is whole again, apart from links that take one row only: those move.
"""

import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from fastapi import status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions
from syna.databases import rows, status_rules
from syna.databases.access import (
    DatabaseAccess,
    Reader,
    get_database,
    load_database,
    lock_databases,
)
from syna.databases.models import Database, DatabaseRow
from syna.databases.properties import (
    MAX_LIST,
    Property,
    PropertyType,
    Schema,
    fits,
    invalid,
    is_empty,
)
from syna.errors import ApiError
from syna.pages import document, locking
from syna.pages import service as pages
from syna.pages.models import Page, PageKind
from syna.pages.service import PageAccess
from syna.permissions import Principal
from syna.workspaces.models import Role

T = PropertyType
MAX_MERGED = 20


def _joined(
    schema: Schema, kept: Mapping[str, Any], others: Sequence[Mapping[str, Any]], gone: set[str]
) -> dict[str, Any]:
    result = dict(kept)
    for prop in schema.active:
        found = [
            values[prop.id]
            for values in (kept, *others)
            if not is_empty(values.get(prop.id)) and fits(prop, values[prop.id])
        ]
        if not found:
            continue
        value = found[0]
        if isinstance(value, list) and not prop.config.get("single"):
            value = list(dict.fromkeys(item for items in found for item in items))
        if prop.type is T.RELATION:
            # A row linked to its duplicate does not end up linked to itself.
            value = [item for item in value if item not in gone]
        if prop.type is T.FILES and len(value) > MAX_LIST:
            raise invalid(f"{prop.name}: at most {MAX_LIST} items")
        if is_empty(value):
            result.pop(prop.id, None)
        else:
            result[prop.id] = value
    return result


async def _single_partner(session: AsyncSession, prop: Property) -> bool:
    partner = prop.config.get("related_property_id")
    if prop.type is not T.RELATION or not prop.config.get("two_way") or not partner:
        return False
    target = await load_database(session, uuid.UUID(str(prop.config["database_id"])))
    other = Schema(target.properties).get(partner)
    return other is not None and bool(other.config.get("single"))


async def _write(
    session: AsyncSession,
    schema: Schema,
    page: Page,
    row: DatabaseRow,
    after: dict[str, Any],
    user_id: uuid.UUID,
    related: dict[uuid.UUID, int] | None,
) -> None:
    # A two-way relation of an earlier write may have changed it meanwhile.
    await session.refresh(row)
    before = dict(row.values)
    changed = [key for key in {**before, **after} if before.get(key) != after.get(key)]
    if not changed:
        return
    if related is not None:
        related.setdefault(row.id, row.version)
    row.values = after
    row.version += 1
    await session.flush()
    await rows._sync_two_way(session, schema, row.id, before, after, related)
    await rows._touch(session, [row.id], user_id, page.level_rank)
    await session.refresh(row)
    await events.emit(
        session,
        "database_row.update",
        workspace_id=page.workspace_id,
        target_type="database_row",
        target_id=row.id,
        metadata={"database_id": page.parent_id, "changed": changed},
        payload={
            "database_id": page.parent_id,
            "version": row.version,
            "values": {key: after.get(key) for key in changed},
            "before": {key: before.get(key) for key in changed},
        },
        audit=False,
    )
    await rows._announce(session, "database_row.updated", [row.id])


async def _linking(
    session: AsyncSession, principal: Principal, found: DatabaseAccess
) -> list[tuple[DatabaseAccess, list[Property]]]:
    """The databases the caller edits with one-way relations to this one."""
    ids = await session.scalars(
        select(Database.id)
        .join(Page, Page.id == Database.id)
        .where(
            Page.workspace_id == found.page.workspace_id,
            Page.trashed_at.is_(None),
            Database.properties.contains(
                [{"type": "relation", "config": {"database_id": str(found.id)}}]
            ),
        )
        .order_by(Database.id)
    )
    linking = []
    for database_id in list(ids):
        try:
            access = await get_database(session, principal, database_id, Role.EDITOR)
        except ApiError:
            continue
        props = [
            prop
            for prop in Schema(access.database.properties).active
            if prop.type is T.RELATION
            and str(prop.config.get("database_id")) == str(found.id)
            and not prop.config.get("two_way")
        ]
        if props:
            linking.append((access, props))
    return linking


async def merge_rows(
    session: AsyncSession,
    principal: Principal,
    found: DatabaseAccess,
    keep_id: uuid.UUID,
    row_ids: Sequence[uuid.UUID],
    *,
    related: dict[uuid.UUID, int] | None = None,
) -> list[uuid.UUID]:
    """Merge ``row_ids`` into ``keep_id``; returns the ids of the pages trashed.

    Links from rows the caller cannot edit stay as they are. The text of the pages is left
    where it is (see :func:`body_blocks`). The rows written are noted in ``related`` when
    given, each with its version before the merge.
    """
    permissions.ensure_role(found.access, Role.EDITOR)
    others = [row_id for row_id in dict.fromkeys(row_ids) if row_id != keep_id]
    if not others or len(others) > MAX_MERGED:
        raise invalid(f"Pass from 1 to {MAX_MERGED} rows to merge into the one kept")
    # Every project first, then every database, then the rows: the order of all writes.
    linking = await _linking(session, principal, found)
    projects = {found.page.project_id, *(access.page.project_id for access, _ in linking)}
    await pages.lock_tree(session, *sorted(projects))
    found = await get_database(session, principal, found.id, Role.EDITOR)
    linking = [
        (access, props)
        for access, props in await _linking(session, principal, found)
        if access.page.project_id in projects
    ]
    schema = Schema(found.database.properties)
    await lock_databases(
        session,
        {found.id, *(access.id for access, _ in linking), *rows.two_way_targets(schema)},
    )
    by_id = {
        page.id: page
        for page in await rows._readable_rows(session, principal, found, [keep_id, *others])
    }
    keep = by_id[keep_id]
    await locking.require_unlocked(session, keep.id)
    if any(
        by_id[row_id].level_rank > keep.level_rank or by_id[row_id].audience_id != keep.audience_id
        for row_id in others
    ):
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "database_row.merge_confidential",
            "A row is read by fewer people than the one kept: keep the more confidential one",
        )
    locked = {row_id: await rows._lock_row(session, row_id) for row_id in sorted(by_id)}
    gone = {str(row_id) for row_id in by_id}
    kept = locked[keep_id]
    after = _joined(schema, kept.values, [locked[row_id].values for row_id in others], gone)

    user_id = found.access.user_id
    for prop in schema.active:
        # The other side takes one row only: the duplicate lets go before the kept row takes it.
        if not await _single_partner(session, prop):
            continue
        taken = set(after.get(prop.id) or [])
        for row_id in others:
            row = locked[row_id]
            left = [item for item in row.values.get(prop.id) or [] if item not in taken]
            await _write(
                session,
                schema,
                by_id[row_id],
                row,
                {**row.values, prop.id: left},
                user_id,
                related,
            )
    # Its title may be taken over below, without its values changing.
    if related is not None:
        related.setdefault(keep.id, kept.version)
    title = next((by_id[item].title for item in others if by_id[item].title.strip()), None)
    if moves := await status_rules.Moves.load(session, principal, found.access, schema):
        # A status it lacks comes from the others only where its rules lead there.
        change = status_rules.RowChange(
            kept.values, after, keep.title.strip() or title or "", keep.created_by_id, keep.id
        )
        status_rules.merge(after, moves.check(change))
    await _write(session, schema, keep, kept, after, user_id, related)
    if not keep.title.strip() and title is not None:
        await pages.update_page(
            session, PageAccess(keep, found.access, False, principal), {"title": title}
        )

    reader = Reader(principal)
    for access, props in linking:
        linked = (
            await session.execute(
                select(Page, DatabaseRow)
                .join(DatabaseRow, DatabaseRow.id == Page.id)
                .where(
                    Page.parent_id == access.id,
                    Page.kind == PageKind.ROW,
                    Page.trashed_at.is_(None),
                    Page.id.not_in(by_id),
                    reader.can_read(Page.project_id, Page.level_rank, Page.audience_id),
                    or_(
                        *(
                            DatabaseRow.values.contains({prop.id: [str(row_id)]})
                            for prop in props
                            for row_id in others
                        )
                    ),
                )
                .order_by(Page.id)
                .with_for_update(of=DatabaseRow)
            )
        ).all()
        for page, row in linked:
            values = dict(row.values)
            for prop in props:
                items = values.get(prop.id) or []
                if not gone.intersection(items):
                    continue
                values[prop.id] = (
                    [str(keep_id)]
                    if prop.config.get("single")
                    else list(dict.fromkeys([*items, str(keep_id)]))
                )
            await _write(
                session, Schema(access.database.properties), page, row, values, user_id, related
            )
    trashed, _ = await rows.bulk_trash(session, principal, found, others)
    return trashed


async def body_blocks(
    session: AsyncSession, keep_id: uuid.UUID, row_ids: Sequence[uuid.UUID]
) -> list[document.Json]:
    """The text of the duplicates, as blocks to add to the page of the row kept.

    One with the same text, such as that of a shared template, adds nothing. Views embedded
    in a page stay with it.
    """
    stored = {
        row_id: (text, state)
        for row_id, text, state in await session.execute(
            select(Page.id, Page.content_text, Page.state).where(Page.id.in_([keep_id, *row_ids]))
        )
    }
    seen = {(stored[keep_id][0] or "").strip(), ""}
    blocks: list[document.Json] = []
    for row_id in row_ids:
        text, state = stored[row_id]
        if state is None or (text or "").strip() in seen:
            continue
        seen.add(text.strip())
        content = document.to_json(document.for_copy(state))
        for block in document.top_level_nodes(content):
            if any(node["type"] == document.DATABASE_VIEW_BLOCK for node in document.nodes(block)):
                continue
            for node in document.nodes(block):
                if node["type"] == "blockContainer":
                    node.setdefault("attrs", {})["id"] = str(uuid.uuid4())
            blocks.append(block)
    return blocks
