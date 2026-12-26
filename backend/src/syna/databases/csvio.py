"""CSV export and import of a database.

Export writes the rows the caller can read, in the order of a view (or the
manual order), one column per property, values as plain text. Import reads a
CSV with a header row: each column maps to a property (by id, or by name when
no mapping is given), to a new text property (``create_missing``), or is
skipped. A dry run reports how each column maps and how many cells could not
be read, without writing anything. Values are read with the same rules as a
change of type (``properties.parse_text``), so an export imports back.
"""

import csv
import io
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions
from syna.databases import rows, service
from syna.databases.access import (
    DatabaseAccess,
    Reader,
    conflict,
    get_database,
    load_database,
)
from syna.databases.compute import Computer, fitting_value, row_from
from syna.databases.properties import (
    AUTOMATIC,
    COMPUTED,
    OPTION_TYPES,
    AmbiguousPerson,
    ChangedPerson,
    MemberLookup,
    Property,
    PropertyType,
    Schema,
    clean_value,
    invalid,
    parse_text,
)
from syna.databases.query import QuerySpec, plan
from syna.errors import ErrorResponse
from syna.pages import service as pages
from syna.pages.models import Page, PageKind
from syna.permissions import Principal
from syna.workspaces.models import Role

T = PropertyType
EXPORT_LIMIT = 20_000
# Times an export is made again when a page it named changed access while it was written.
EXPORT_ATTEMPTS = 3
IMPORT_ROW_LIMIT = 5_000
IMPORT_COLUMN_LIMIT = 100


# A spreadsheet runs a cell that starts with one of these as a formula.
_FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")


def _inert(cell: str) -> str:
    """The cell as text a spreadsheet does not evaluate (CSV formula injection)."""
    return f"'{cell}" if cell.startswith(_FORMULA_STARTS) else cell


async def export_csv(
    session: AsyncSession,
    principal: Principal,
    found: DatabaseAccess,
    *,
    view_id: uuid.UUID | None = None,
) -> str:
    """The readable rows as CSV, filtered and sorted like the view when one is given."""
    text, count = await rows_csv(session, principal, found, view_id=view_id)
    await events.emit(
        session,
        "database.export",
        workspace_id=found.page.workspace_id,
        target_type="database",
        target_id=found.id,
        metadata={"rows": count, "view_id": view_id},
    )
    return text


async def rows_csv(
    session: AsyncSession,
    principal: Principal,
    found: DatabaseAccess,
    *,
    view_id: uuid.UUID | None = None,
) -> tuple[str, int]:
    """:func:`export_csv` without its audit event, and the number of rows: for the
    workspace export, which records itself. Made again when a page it names, in a page
    cell or through a formula, changed access while it was written (``database.conflict``
    when that keeps happening)."""
    for _ in range(EXPORT_ATTEMPTS):
        text, count, computer = await _rows_csv(session, principal, found, view_id)
        if await computer.pages_unchanged():
            return text, count
    raise conflict("Pages of the export changed while it was written: try again")


async def _rows_csv(
    session: AsyncSession,
    principal: Principal,
    found: DatabaseAccess,
    view_id: uuid.UUID | None,
) -> tuple[str, int, Computer]:
    compiled = await plan(session, principal, found, QuerySpec(view_id=view_id))
    schema, computer = compiled.schema, compiled.computer
    visible = compiled.config.get("visible_properties")
    props = schema.active
    if visible:
        chosen = [schema.get(property_id) for property_id in visible]
        props = [prop for prop in chosen if prop is not None]
        if not any(prop.type is T.TITLE for prop in props):
            props.insert(0, next(prop for prop in schema.active if prop.type is T.TITLE))
    records = (await session.execute(compiled.ordered().limit(EXPORT_LIMIT + 1))).all()
    if len(records) > EXPORT_LIMIT:
        raise invalid(f"An export holds at most {EXPORT_LIMIT} rows: filter the view first")
    loaded = [row_from(record) for record in records]
    computer.remember(loaded)
    await computer.prepare(loaded, schema)
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow([_inert(prop.name) for prop in props])
    members = (
        await service.member_lookup(session, found.page.workspace_id)
        if any(prop.type is T.PERSON for prop in props)
        else None
    )
    for row in loaded:
        cells = []
        for prop in props:
            cell = await computer.text(row, schema, prop)
            if prop.type is T.PERSON and members is not None:
                ids = fitting_value(row, prop) or []
                cell = _person_cell(prop, cell, ids, members)
            elif prop.type is T.PAGE:
                cell = _page_cell(
                    await computer.linked_pages(fitting_value(row, prop), row.project_id)
                )
            cells.append(_inert(cell))
        writer.writerow(cells)
    return output.getvalue(), len(loaded), computer


def _person_cell(prop: Property, label: str, ids: list[str], members: MemberLookup) -> str:
    """Keep readable names when importing the exported cell selects the same people."""
    try:
        parsed, valid = parse_text(prop, _inert(label), members.resolve)
        if valid and parsed == ids:
            return label
    except AmbiguousPerson:
        pass
    separator = ", "
    # A display name can even spell a list of UUIDs. Spaces between IDs are optional.
    while len(ids) > 1 and separator.join(ids) in members.by_name:
        separator += " "
    return separator.join(ids)


def _page_cell(pages: list[Any]) -> str:
    """Each page by its title and its id, "Title (id)": the id imports back to the same page
    whoever imports it, where a title could name another page of the project for them."""
    return ", ".join(f"{page.title} ({page.id})".lstrip() for page in pages)


@dataclass
class ImportColumn:
    name: str
    action: str  # map, create, skip
    property_id: str | None = None
    property_name: str | None = None
    type: PropertyType | None = None
    invalid: int = 0
    new_options: list[str] = field(default_factory=list)
    reason: str | None = None
    blocking_reason: ErrorResponse | None = None
    # Each name several members share, with those members, to choose from.
    ambiguous_people: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class ImportOutcome:
    applied: bool
    rows: int
    columns: list[ImportColumn]
    created: list[uuid.UUID] = field(default_factory=list)


def _read(text: str) -> tuple[list[str], list[list[str]]]:
    if text.startswith("﻿"):
        text = text[1:]
    try:
        records = list(csv.reader(io.StringIO(text)))
    except csv.Error as error:
        raise invalid(f"The file is not valid CSV: {error}") from error
    records = [record for record in records if any(cell.strip() for cell in record)]
    if not records:
        raise invalid("The file is empty")
    header = [" ".join(name.split()) for name in records[0]]
    if len(header) > IMPORT_COLUMN_LIMIT:
        raise invalid(f"An import has at most {IMPORT_COLUMN_LIMIT} columns")
    if len(records) - 1 > IMPORT_ROW_LIMIT:
        raise invalid(f"An import has at most {IMPORT_ROW_LIMIT} rows")
    if any(not name for name in header) or len(set(header)) != len(header):
        raise invalid("Every column needs a name, and names must be different")
    body = [record + [""] * (len(header) - len(record)) for record in records[1:]]
    return header, body


def _plan_columns(
    header: list[str],
    mapping: Mapping[str, str | None],
    schema: Schema,
    create_missing: bool,
) -> list[ImportColumn]:
    columns, used = [], set()
    for name in header:
        if name in mapping:
            target = mapping[name]
            prop = schema.get(target) if target else None
            if target and prop is None:
                raise invalid(f"Column {name!r} maps to an unknown property")
        else:
            prop = schema.by_name_folded(name)
        column = ImportColumn(name=name, action="skip")
        if prop is not None:
            if prop.id in used:
                raise invalid(f"Two columns map to {prop.name!r}")
            column.property_id, column.property_name, column.type = prop.id, prop.name, prop.type
            if prop.type in COMPUTED | AUTOMATIC or prop.type in (
                T.FILES,
                T.SUB_PAGES,
                T.PULL_REQUESTS,
            ):
                column.reason = "This property is computed or holds files: it cannot be imported"
            else:
                column.action = "map"
                used.add(prop.id)
        elif create_missing and name not in mapping:
            column.action, column.type, column.property_name = "create", T.TEXT, name
        columns.append(column)
    return columns


async def _relation_lookup(
    session: AsyncSession, principal: Principal, prop: Property
) -> Callable[[str], str | None]:
    reader = Reader(principal)
    targets = await session.execute(
        select(Page.id, Page.title)
        .where(
            Page.parent_id == uuid.UUID(prop.config["database_id"]),
            Page.kind == PageKind.ROW,
            Page.trashed_at.is_(None),
            reader.can_read(Page.project_id, Page.level_rank, Page.audience_id),
        )
        .order_by(Page.created_at, Page.id)
    )
    lookup: dict[str, str] = {}
    for target in targets:
        lookup.setdefault(target.title.casefold(), str(target.id))
    return lambda label: lookup.get(label.casefold())


async def _page_lookup(
    session: AsyncSession, principal: Principal, project_id: uuid.UUID
) -> Callable[[str], str | None]:
    """Standalone pages of the project the caller reads, by id (as an export writes them) or
    by title (the oldest of a name, for a CSV written by hand)."""
    reader = Reader(principal)
    targets = await session.execute(
        select(Page.id, Page.title)
        .where(
            Page.project_id == project_id,
            Page.kind == PageKind.DOC,
            Page.trashed_at.is_(None),
            reader.can_read(Page.project_id, Page.level_rank, Page.audience_id),
        )
        .order_by(Page.created_at, Page.id)
    )
    found = targets.all()
    lookup = {str(target.id): str(target.id) for target in found}
    for target in found:
        lookup.setdefault(target.title.casefold(), str(target.id))
    return lambda label: lookup.get(label.casefold())


def _read_cell(
    prop: Property, text: str, lookup: Callable[[str], str | None] | None
) -> tuple[Any, bool]:
    """A cell read as the import writes it: a value the property takes from no one (more
    pages than one chooses at a time, a title too long) is not read, in the preview as in
    the import, instead of failing the whole import."""
    value, ok = parse_text(prop, text, lookup)
    if not ok:
        return value, False
    try:
        clean_value(prop, value)
    except HTTPException:
        return None, False
    return value, True


def _option_names(prop: Property, cells: list[str]) -> list[str]:
    """Names in the cells that are not options of the property yet."""
    known = {option["name"].casefold() for option in prop.options}
    known |= {option["id"] for option in prop.options}
    found: dict[str, str] = {}
    for cell in cells:
        parts = cell.split(",") if prop.type is T.MULTI_SELECT else [cell]
        for part in (" ".join(p.split()) for p in parts):
            if part and "," not in part and len(part) <= 100 and part.casefold() not in known:
                found.setdefault(part.casefold(), part)
    return list(found.values())


def _choosing(members: MemberLookup, people: Mapping[str, str]) -> Callable[[str], str | None]:
    """Read a name shared by several members as the member chosen for it, if one was."""
    chosen = {name.strip().casefold(): user_id for name, user_id in people.items()}

    def resolve(label: str) -> str | None:
        folded = label.strip().casefold()
        if folded not in chosen:
            return members.resolve(label)
        user_id = chosen[folded]
        # The choice holds only while that member still has the name: a rename or a departure
        # since the preview asks again rather than settling on whoever is left.
        if user_id not in members.namesakes(label):
            raise ChangedPerson(label)
        return user_id

    return resolve


async def import_csv(
    session: AsyncSession,
    principal: Principal,
    found: DatabaseAccess,
    *,
    csv_text: str,
    mapping: Mapping[str, str | None] | None = None,
    create_missing: bool = False,
    people: Mapping[str, str] | None = None,
    dry_run: bool = True,
    related: dict[uuid.UUID, int] | None = None,
) -> ImportOutcome:
    """Create one row per CSV record. Options missing from a select are added. The rows a
    two-way relation changes are noted in ``related`` when given (see ``rows.create_rows``)."""
    permissions.ensure_role(found.access, Role.EDITOR)
    header, body = _read(csv_text)
    schema = Schema(found.database.properties)
    columns = _plan_columns(header, mapping or {}, schema, create_missing)
    if not any(column.action != "skip" for column in columns):
        raise invalid("No column maps to a property of this database")

    workspace_id = found.page.workspace_id
    members = (
        await service.member_lookup(session, workspace_id)
        if any(column.action == "map" and column.type is T.PERSON for column in columns)
        else None
    )
    lookups: dict[str, Callable[[str], str | None]] = {}
    for index, column in enumerate(columns):
        if column.action != "map":
            continue
        prop = schema.require(column.property_id or "")
        cells = [record[index] for record in body]
        if prop.type in OPTION_TYPES:
            column.new_options = _option_names(prop, cells)
            prop = Property(
                prop.id,
                prop.name,
                prop.type,
                {
                    **prop.config,
                    "options": prop.options
                    + [
                        {"id": name, "name": name, "color": "default"}
                        for name in column.new_options
                    ],
                },
            )
        if prop.type is T.PERSON and members is not None:
            lookups[column.name] = _choosing(members, people or {})
        elif prop.type is T.RELATION:
            lookups[column.name] = await _relation_lookup(session, principal, prop)
        elif prop.type is T.PAGE:
            lookups[column.name] = await _page_lookup(session, principal, found.page.project_id)
        for cell in cells:
            try:
                _, valid = _read_cell(prop, cell, lookups.get(column.name))
            except AmbiguousPerson as error:
                if not dry_run:
                    raise
                column.reason = column.reason or error.detail
                column.blocking_reason = column.blocking_reason or ErrorResponse(
                    code=error.code, detail=error.detail, params=error.params
                )
                name = error.params["name"]
                if all(entry["name"] != name for entry in column.ambiguous_people):
                    column.ambiguous_people.append(
                        {"name": name, "user_ids": members.namesakes(name) if members else []}
                    )
                valid = False
            if not valid:
                column.invalid += 1
    if dry_run:
        return ImportOutcome(False, len(body), columns)

    # Rows are pages: the tree is locked before the schema, as row creation does,
    # and the schema with those its two-way relations write into, in their order.
    await pages.lock_tree(session, found.page.project_id)
    await rows.lock_with_partners(session, found.id, exclusive=True)
    for column in columns:
        if column.action == "create":
            created = await service.add_property(
                session, principal, found, name=column.name, type=T.TEXT
            )
            column.property_id, column.property_name = created.id, created.name
        elif column.action == "map" and column.new_options:
            prop = schema.require(column.property_id or "")
            options = prop.options + [{"name": name} for name in column.new_options]
            await service.update_property(
                session, principal, found, prop.id, config={**prop.config, "options": options}
            )
    database = await load_database(session, found.id)
    schema = Schema(database.properties)
    refreshed = await get_database(session, principal, found.id, Role.EDITOR)
    entries: list[tuple[str, dict[str, Any]]] = []
    for record in body:
        values: dict[str, Any] = {}
        title = ""
        for index, column in enumerate(columns):
            if column.action == "skip":
                continue
            prop = schema.require(column.property_id or "")
            value, ok = _read_cell(prop, record[index], lookups.get(column.name))
            if not ok:
                continue
            if prop.type is T.TITLE:
                title = value or ""
            else:
                values[prop.id] = value
        entries.append((title, values))
    created_rows = await rows.create_rows(
        session, principal, refreshed, entries, defer_mirror=True, announce=False, related=related
    )
    await events.emit(
        session,
        "database.import",
        workspace_id=workspace_id,
        target_type="database",
        target_id=found.id,
        metadata={"rows": len(created_rows), "columns": len(header)},
    )
    await rows.announce_batch(session, refreshed, created_rows)
    return ImportOutcome(True, len(body), columns, created_rows)
