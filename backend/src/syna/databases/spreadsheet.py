"""One transaction for a table edit, fill, paste or history replay."""

from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass
from hashlib import sha256
from typing import Any, Self
from uuid import UUID

from sqlalchemy import literal, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna import change_history
from syna.databases import rows
from syna.databases.access import (
    DatabaseAccess,
    Reader,
    RowAccess,
    get_row,
    load_database,
    recheck_schema_edit,
)
from syna.databases.models import DatabaseRow
from syna.databases.properties import REFERENCE_TYPES, TITLE_ID, Property, Schema
from syna.databases.schemas import (
    DatabaseRowDetail,
    SpreadsheetCell,
    SpreadsheetHistoryResult,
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
    readable = (
        select(Page)
        .join(parent, Page.parent_id == parent.id)
        .where(
            Page.id.in_(source_ids) | (Page.id.in_(targets) & (Page.parent_id == database.id)),
            Page.kind == PageKind.ROW,
            parent.kind == PageKind.DATABASE,
            Page.trashed_at.is_(None),
            parent.trashed_at.is_(None),
            Page.project_id == fresh.page.project_id,
            reader.can_read(Page.project_id, Page.level_rank, Page.audience_id),
            reader.can_read(parent.project_id, parent.level_rank, parent.audience_id),
        )
        .order_by(Page.id)
        .execution_options(populate_existing=True)
    )
    candidates = list(await session.scalars(readable))
    source_databases = {page.parent_id for page in candidates} - {database.id}
    schema = Schema(
        (
            await rows.lock_with_partners(
                session,
                database.id,
                exclusive=append or request.placement is not None,
                read_databases=source_databases,
            )
        ).properties
    )
    fresh_access = await recheck_schema_edit(session, database)
    schemas = {database.id: schema}
    for db_id in source_databases:
        schemas[db_id] = Schema((await load_database(session, db_id)).properties)
    snapshots = {}
    for page in await session.scalars(
        readable.where(Page.id.in_([page.id for page in candidates]))
    ):
        await rows.lock_row_snapshot(session, page.id)
        found = RowAccess(page, fresh_access.access, None, database.principal)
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
    verified_history: bool,
    has_undo_token: bool,
) -> bool:
    if (cell.row_id is None) == (cell.append_index is None):
        return False
    if cell.expected_property_type is not None and prop.type != cell.expected_property_type:
        return False
    level = database.page.level_rank
    if cell.row_id is not None:
        if snapshot is None or snapshot.access.database_id != database.id:
            return False
        row = snapshot.row
        actual, expected = _value(row, prop.id), cell.expected_value
        if prop.type in REFERENCE_TYPES:
            # A column just added has no value yet in a table read before it: no links either way.
            actual, expected = _reference_ids(actual) or [], _reference_ids(expected) or []
        if row.version != cell.expected_version or actual != expected:
            return False
        if (
            (cell.expected_history_revision is not None or has_undo_token)
            and cell.expected_history_revision != row.history_revision
            and not verified_history
        ):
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


async def _row_states(
    session: AsyncSession, ids: Collection[UUID]
) -> dict[UUID, change_history.Snapshot]:
    if not ids:
        return {}
    row_revisions = change_history.revisions(DatabaseRow, DatabaseRow.id.in_(ids))
    all_rows = await change_history.snapshot(
        session,
        change_history.revisions(Page, Page.id.in_(ids)),
        row_revisions,
        row_revisions.with_only_columns(
            literal("database_row_values").label("object_type"),
            DatabaseRow.id,
            DatabaseRow.version.label("sequence"),
            row_revisions.selected_columns.written,
        ),
    )
    states = {}
    for id_ in ids:
        keys = {f"pages:{id_}", f"database_rows:{id_}", f"database_row_values:{id_}"}
        states[id_] = change_history.Snapshot(
            {key: all_rows.sequences[key] for key in keys & all_rows.sequences.keys()},
            all_rows.written & keys,
        )
    return states


def _receipt_state(state: change_history.Snapshot, *, placement: bool) -> change_history.Sequences:
    # A board receipt guards the row's content and checks its placement separately.
    row_key = "database_row_values:" if placement else "database_rows:"
    return {
        key: value for key, value in state.sequences.items() if key.startswith(("pages:", row_key))
    }


def _history_target(id_: UUID, properties: Collection[str], placement: bool) -> str:
    # A partial row replay cannot advance the guard for an earlier step.
    selection = sha256(repr((sorted(properties), placement)).encode()).hexdigest()
    return f"{id_}/{selection}"


async def apply(
    session: AsyncSession,
    database: DatabaseAccess,
    request: SpreadsheetWrite,
    *,
    replay: change_history.Replay | None = None,
) -> SpreadsheetResult:
    schema, snapshots = await _lock_inputs(session, database, request)
    placement = request.placement
    placement_id = placement.row_id if placement else None
    actions = {}
    verified = set()
    undo_tokens = request.undo_tokens or {}
    if replay is not None:
        requested = defaultdict(set)
        for cell in request.cells:
            snapshot = snapshots.get(cell.row_id)
            if snapshot is not None and snapshot.access.database_id == database.id:
                requested[cell.row_id].add(cell.property_id)
        for id_, state in (await _row_states(session, requested.keys())).items():
            token = undo_tokens.get(id_)
            target = _history_target(id_, requested[id_], placement_id == id_)
            try:
                # A table step can outlast the short-lived checkpoint. Its
                # signed revision can still be checked against recent replays.
                actions[id_] = await replay.start(
                    state,
                    "spreadsheet.replay",
                    target,
                    token,
                    keep_revision=True,
                    receipt_state=_receipt_state(state, placement=False),
                    placement_state=_receipt_state(state, placement=True),
                )
            except ApiError:
                # A replay without a usable receipt needs an exact history revision.
                actions[id_] = change_history.Action(state)
            else:
                if token is not None:
                    verified.add(id_)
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
                or not _can_write(
                    request.cells[i],
                    prop,
                    database,
                    snapshot,
                    sources,
                    row_id in verified,
                    row_id in undo_tokens,
                )
                for i in indices
            )
        ):
            skipped.extend(indices)
            continue
        try:
            cleaned, _ = rows.clean_input(schema, {property_id: value})
            await rows.check_references(
                session,
                database.principal,
                database.page.workspace_id,
                schema,
                cleaned,
                project_id=database.page.project_id,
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
            session,
            database.principal,
            snapshots[row_id].access,
            values=values,
            batch=existing.keys(),
        )

    previous_placement = None
    visible_anchors = None
    if placement and placement.row_id in transitions:
        row_id = placement.row_id
        found = snapshots[row_id].access
        history = None
        if replay is not None and row_id in (request.undo_tokens or {}):
            receipt = actions[row_id].receipt
            if receipt is None:
                raise change_history.changed()
            history = replay, receipt
        previous_placement = await rows.row_neighbours(session, found)
        await rows.move_row(
            session,
            database.principal,
            found,
            before_id=placement.before_id,
            after_id=placement.after_id,
            position_hint=placement.position_hint,
            history=history,
        )
        if replay is not None:
            visible_anchors = await rows.placement_anchors(session, found, previous_placement)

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
    saved_states = await _row_states(session, transitions.keys()) if replay is not None else {}
    for row_id, previous in transitions.items():
        before = snapshots[row_id]
        saved = await rows.row_detail(session, before.access)
        placed = placement_id == row_id
        previous_values = {
            key: _value(before.row, key)
            for key in existing[row_id]
            if _value(before.row, key) != _value(saved, key)
            or (placed and previous.position != saved.position)
        }
        if replay is not None and previous_values:
            action = actions[row_id]
            if previous_values.keys() != requested[row_id]:
                action = change_history.Action(action.before)
            visible_neighbours = None
            if placed:
                current_placement = await rows.row_neighbours(session, before.access)
                visible_neighbours = current_placement.after_id, current_placement.before_id
            replay.finish(
                action,
                saved_states[row_id],
                "spreadsheet.replay",
                _history_target(row_id, previous_values.keys(), placed),
                key=str(row_id),
                visible_anchors=visible_anchors if placed else None,
                visible_neighbours=visible_neighbours,
                receipt_state=_receipt_state(saved_states[row_id], placement=placed),
            )
        updated.append(
            SpreadsheetUpdatedRow(
                row=saved,
                previous=previous,
                previous_history_revision=before.row.history_revision,
                previous_placement=previous_placement if placed else None,
                previous_values=previous_values,
            )
        )
    created = [
        await rows.row_detail(session, await get_row(session, database.principal, row_id))
        for row_id in created_ids
    ]
    if replay is not None and replay.tokens:
        return SpreadsheetHistoryResult(
            updated=updated,
            created=created,
            skipped=sorted(skipped),
            undo_tokens=replay.tokens,
            undo_replay=replay.id if replay.replayed else None,
        )
    return SpreadsheetResult(updated=updated, created=created, skipped=sorted(skipped))
