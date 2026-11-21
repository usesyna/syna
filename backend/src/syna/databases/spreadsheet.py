"""One transaction for a table edit, fill, paste or history replay."""

from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Self
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna.databases import rows
from syna.databases.access import DatabaseAccess, Reader, RowAccess, get_row, load_database
from syna.databases.properties import REFERENCE_TYPES, TITLE_ID, Property, Schema
from syna.databases.schemas import (
    DatabaseRowDetail,
    SpreadsheetCell,
    SpreadsheetResult,
    SpreadsheetSource,
    SpreadsheetUpdatedRow,
    SpreadsheetWrite,
)
from syna.errors import ApiError
from syna.pages import service as pages
from syna.pages.models import Page, PageKind


def _value(row: DatabaseRowDetail, property_id: str) -> Any:
    return row.title if property_id == TITLE_ID else row.values.get(property_id)


def _reference_ids(value: Any) -> Any:
    if isinstance(value, list):
        return [item.get("id", item) if isinstance(item, dict) else item for item in value]
    return value


@dataclass
class Snapshot:
    access: RowAccess
    row: DatabaseRowDetail
    schema: Schema


async def _lock_inputs(
    session: AsyncSession, database: DatabaseAccess, request: SpreadsheetWrite
) -> tuple[Schema, dict[UUID, Snapshot]]:
    append = any(cell.append_index is not None for cell in request.cells)
    if append:
        await pages.lock_tree(session, database.page.project_id)
    fresh = await pages.lock_for_content(session, database.page_access)
    reader = Reader(database.principal)
    source_ids = {source.row_id for source in request.sources}
    targets = {cell.row_id for cell in request.cells if cell.row_id}
    parent = aliased(Page)
    readable = list(
        await session.scalars(
            select(Page)
            .join(parent, Page.parent_id == parent.id)
            .where(
                Page.id.in_(source_ids) | (Page.id.in_(targets) & (Page.parent_id == database.id)),
                Page.kind == PageKind.ROW,
                parent.kind == PageKind.DATABASE,
                Page.trashed_at.is_(None),
                parent.trashed_at.is_(None),
                Page.project_id == fresh.page.project_id,
                reader.can_read(Page.project_id, Page.level_rank),
            )
            .order_by(Page.id)
            .execution_options(populate_existing=True)
        )
    )
    source_databases = {page.parent_id for page in readable} - {database.id}
    schema = Schema(
        (
            await rows.lock_with_partners(
                session, database.id, exclusive=append, read_databases=source_databases
            )
        ).properties
    )
    schemas = {database.id: schema}
    for db_id in source_databases:
        schemas[db_id] = Schema((await load_database(session, db_id)).properties)
    snapshots = {}
    for page in readable:
        await rows.lock_row_snapshot(session, page.id)
        found = RowAccess(page, fresh.access, None, database.principal)
        snapshots[page.id] = Snapshot(
            found, await rows.row_detail(session, found), schemas[found.database_id]
        )
    return schema, snapshots


@dataclass
class Source:
    level: int
    # Cells displaying other content may only transfer references within the original property.
    reference: tuple[UUID, str] | None

    @classmethod
    def check(cls, source: SpreadsheetSource, snapshot: Snapshot | None) -> Self | None:
        if snapshot is None or snapshot.row.version != source.expected_version:
            return None
        prop = snapshot.schema.get(source.property_id)
        if prop is None or _value(snapshot.row, prop.id) != source.expected_value:
            return None
        reference = None
        if rows.reads_other_content(snapshot.schema, prop):
            if prop.type not in REFERENCE_TYPES:
                return None
            reference = (snapshot.access.database_id, prop.id)
        return cls(max(source.level_rank, snapshot.row.level_rank), reference)


def _can_write(
    cell: SpreadsheetCell,
    prop: Property,
    database: DatabaseAccess,
    snapshot: Snapshot | None,
    sources: list[Source | None],
) -> bool:
    if (cell.row_id is None) == (cell.append_index is None):
        return False
    level = database.page.level_rank
    if cell.row_id is not None:
        if snapshot is None or snapshot.access.database_id != database.id:
            return False
        row = snapshot.row
        actual, expected = _value(row, prop.id), cell.expected_value
        if prop.type in REFERENCE_TYPES:
            actual, expected = _reference_ids(actual), _reference_ids(expected)
        if row.version != cell.expected_version or actual != expected:
            return False
        level = row.level_rank
    if level < cell.minimum_level:
        return False
    for index in cell.sources:
        if not 0 <= index < len(sources):
            return False
        source = sources[index]
        if source is None or level < source.level:
            return False
        if source.reference is not None and source.reference != (database.id, cell.property_id):
            return False
    return True


def _mirror_conflict(prop: Property, snapshot: Snapshot | None, value: Any, named: set) -> bool:
    partner = prop.config.get("related_property_id")
    if not partner or not prop.config.get("two_way"):
        return False
    before = {item["id"] for item in _value(snapshot.row, prop.id) or []} if snapshot else set()
    return any((UUID(target), partner) in named for target in before ^ set(value or []))


async def apply(
    session: AsyncSession, database: DatabaseAccess, request: SpreadsheetWrite
) -> SpreadsheetResult:
    schema, snapshots = await _lock_inputs(session, database, request)
    sources = [Source.check(source, snapshots.get(source.row_id)) for source in request.sources]
    protected = {(source.row_id, source.property_id) for source in request.sources}
    groups = defaultdict(list)
    for index, cell in enumerate(request.cells):
        groups[(cell.row_id, cell.append_index, cell.property_id)].append(index)

    # Two-way relations may write another cell indirectly. Protect all named cells from mirrors.
    named = protected | {(cell.row_id, cell.property_id) for cell in request.cells if cell.row_id}
    existing: dict[UUID, dict[str, Any]] = defaultdict(dict)
    appended: dict[int, dict[str, Any]] = defaultdict(dict)
    append_indices: dict[int, list[int]] = defaultdict(list)
    skipped = []
    for (row_id, append_index, property_id), indices in groups.items():
        prop = schema.get(property_id)
        snapshot = snapshots.get(row_id)
        value = request.cells[indices[0]].value
        if (
            prop is None
            or (row_id, property_id) in protected
            or any(
                request.cells[i].value != value
                or not _can_write(request.cells[i], prop, database, snapshot, sources)
                for i in indices
            )
        ):
            skipped.extend(indices)
            continue
        try:
            cleaned, _ = rows.clean_input(schema, {property_id: value})
            await rows.check_references(
                session, database.principal, database.page.workspace_id, schema, cleaned
            )
        except ApiError:
            skipped.extend(indices)
            continue
        if _mirror_conflict(prop, snapshot, cleaned.get(property_id), named):
            skipped.extend(indices)
            continue
        if row_id is not None:
            existing[row_id][property_id] = value
        else:
            appended[append_index][property_id] = value
            append_indices[append_index].extend(indices)

    transitions = {}
    for row_id, values in existing.items():
        transitions[row_id] = await rows.update_row(
            session, database.principal, snapshots[row_id].access, values=values
        )

    created_ids = []
    for index, values in sorted(appended.items()):
        try:
            raw = {**request.defaults, **values}
            cleaned, _ = rows.clean_input(schema, raw)
            if any(
                _mirror_conflict(schema.require(key), None, value, named)
                for key, value in cleaned.items()
            ):
                skipped.extend(append_indices[index])
                continue
            async with session.begin_nested():
                row_id = await rows.create_row(session, database.principal, database, values=raw)
        except ApiError:
            skipped.extend(append_indices[index])
            continue
        created_ids.append(row_id)

    # Read the final, scoped display values after relation mirrors and row creation have settled.
    updated = []
    for row_id, previous in transitions.items():
        before = snapshots[row_id]
        saved = await rows.row_detail(session, before.access)
        updated.append(
            SpreadsheetUpdatedRow(
                row=saved,
                previous=previous,
                previous_values={
                    key: _value(before.row, key)
                    for key in existing[row_id]
                    if _value(before.row, key) != _value(saved, key)
                },
            )
        )
    created = [
        await rows.row_detail(session, await get_row(session, database.principal, row_id))
        for row_id in created_ids
    ]
    return SpreadsheetResult(updated=updated, created=created, skipped=sorted(skipped))
