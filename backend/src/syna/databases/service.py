"""Databases and their schema: creation, properties, type changes.

Functions add and flush; the caller commits. Access is decided by
``syna.permissions`` through :mod:`syna.databases.access`: reading needs the
database page, changing the schema the editor role in its project.

A schema change applies to every row, including rows the caller cannot read.
Nothing the caller cannot read becomes visible through it. A type change reads
and rewrites the value of every row, so only a caller who reads every row of
the database (in the trash too) makes or previews one: that is decided from
access before any value is read, and anyone else gets the same refusal whatever
the hidden rows hold. Options are visible to every reader of the database, so a
type change only makes them from the rows at the level of the database: it is
refused when a more confidential row would need one, even for a caller who
reads that row (who can then name the options).
"""

import hmac
import json
import uuid
from collections.abc import Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, NamedTuple

from sqlalchemy import ColumnElement, Select, func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import change_history, events, permissions
from syna.auth.models import User
from syna.config import get_settings
from syna.databases import (
    formula,
    invited,
    pull_requests,
    query,
    row_access,
    status_rules,
    views,
)
from syna.databases.access import (
    DatabaseAccess,
    Reader,
    conflict,
    get_database,
    load_database,
    lock_databases,
    not_found,
    recheck_schema_edit,
)
from syna.databases.compute import Computer
from syna.databases.models import (
    Database,
    DatabaseRow,
    DatabaseTemplate,
    DatabaseView,
    DatabaseViewLayout,
    RowPageLayout,
)
from syna.databases.properties import (
    AUTOMATIC,
    COMPUTED,
    OPTION_TYPES,
    REFERENCE_TYPES,
    MemberLookup,
    Property,
    PropertyType,
    Schema,
    clean_config,
    clean_conversion_mapping,
    clean_name,
    convert,
    converted_options,
    default_schema,
    fits,
    invalid,
    is_empty,
    mapped_conversion,
    new_id,
    render,
    syncing,
)
from syna.errors import ApiError, DatabaseBusy
from syna.pages import branch_history
from syna.pages import service as pages
from syna.pages.models import Page, PageKind
from syna.permissions import Principal, ProjectAccess
from syna.workspaces import people
from syna.workspaces.models import Role, WorkspaceMember

T = PropertyType
# How long a deleted property can be restored; after that its values are removed.
PROPERTY_RETENTION = timedelta(days=30)


# --- Databases --------------------------------------------------------------


async def create_database(
    session: AsyncSession,
    principal: Principal,
    access: ProjectAccess,
    *,
    title: str = "",
    icon: str | None = None,
    description: str = "",
    parent_id: uuid.UUID | None = None,
    level_rank: int | None = None,
    properties: list[Mapping[str, Any]] | None = None,
) -> DatabaseAccess:
    """Create a database page with a title property and a table view.

    ``properties`` are added in order, as :func:`add_property` would: ``{"name",
    "type", "config"}``. Like any page, the database takes the level of its
    parent, or of the project at the root.
    """
    permissions.ensure_role(access, Role.EDITOR)
    page = await pages.create_page(
        session,
        principal,
        access,
        title=title,
        kind=PageKind.DATABASE,
        icon=icon,
        parent_id=parent_id,
        level_rank=level_rank,
    )
    database = Database(id=page.id, description=description, properties=default_schema())
    session.add(database)
    session.add(
        DatabaseView(
            database_id=page.id,
            name="Table",
            layout=DatabaseViewLayout.TABLE,
            position=0,
            config=views.default_config(),
            created_by_id=access.user_id,
        )
    )
    await session.flush()
    await events.emit(
        session,
        "database.create",
        workspace_id=page.workspace_id,
        target_type="database",
        target_id=page.id,
        metadata={"project_id": page.project_id, "level_rank": page.level_rank},
        payload={"title": title},
    )
    found = DatabaseAccess(page, access, database, principal)
    for spec in properties or []:
        await add_property(
            session,
            principal,
            found,
            name=spec["name"],
            type=PropertyType(spec["type"]),
            config=spec.get("config") or {},
        )
    return found


async def update_database(
    session: AsyncSession, found: DatabaseAccess, changes: Mapping[str, Any]
) -> None:
    """Update the supplied page metadata and database settings."""
    page_changes = {key: changes[key] for key in ("title", "icon") if key in changes}
    if page_changes:
        await pages.update_page(session, found.page_access, page_changes)
    if "task_settings" in changes:
        await pages.lock_for_content(session, found.page_access)
        database, schema = await lock_schema(session, found)
        settings = {k: v for k, v in (changes["task_settings"] or {}).items() if v is not None}
        if "assigned_property" in settings:
            person = schema.get(settings["assigned_property"])
            if person is None or person.type is not T.PERSON:
                raise invalid("Choose a person property for assignment")
        done = schema.get(settings["done_property"]) if "done_property" in settings else None
        if "done_property" in settings and (
            done is None or done.type not in (T.STATUS, T.SELECT, T.CHECKBOX)
        ):
            raise invalid("Choose a status, select or checkbox property for completion")
        if done and done.type in (T.STATUS, T.SELECT):
            if not done.option(settings.get("done_option")):
                raise invalid("Choose an existing completion option")
        elif "done_option" in settings:
            raise invalid("Only a status or select property takes a completion option")
        if settings != database.task_settings:
            database.task_settings = settings
            database.schema_version += 1
            await events.emit(
                session,
                "database.update",
                workspace_id=found.page.workspace_id,
                target_type="database",
                target_id=found.id,
                metadata={"changed": ["task_settings"]},
            )
    if "page_layout" in changes and changes["page_layout"] != found.database.page_layout:
        await pages.lock_for_content(session, found.page_access)
        database, _ = await lock_schema(session, found)
        layout = changes["page_layout"]
        database.page_layout = None if layout is None else RowPageLayout(layout)
        database.schema_version += 1
        await session.flush()
        await events.emit(
            session,
            "database.update",
            workspace_id=found.page.workspace_id,
            target_type="database",
            target_id=found.id,
            metadata={"changed": ["page_layout"]},
        )
    if "restricted_by" in changes:
        await row_access.set_restricted(session, found, changes["restricted_by"])
    if "restricted_to" in changes:
        await row_access.set_people(session, found, changes["restricted_to"])
    description = changes.get("description")
    if description is not None and description != found.database.description:
        database = await load_database(session, found.id, for_update=True)
        database.description = description
        await session.flush()
        await events.emit(
            session,
            "database.update",
            workspace_id=found.page.workspace_id,
            target_type="database",
            target_id=found.id,
            metadata={"changed": ["description"]},
            payload={"description": description},
        )


async def list_databases(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID
) -> list[Page]:
    """Databases of a workspace the caller can open, for relation pickers."""
    reader = Reader(principal)
    pages_ = await session.scalars(
        select(Page)
        .where(
            Page.workspace_id == workspace_id,
            Page.kind == PageKind.DATABASE,
            Page.trashed_at.is_(None),
            reader.can_read(Page.project_id, Page.level_rank, Page.audience_id),
        )
        .order_by(Page.title, Page.id)
    )
    return list(pages_)


# --- Schema helpers ---------------------------------------------------------


async def lock_schema(
    session: AsyncSession, found: DatabaseAccess, partners: set[uuid.UUID] | None = None
) -> tuple[Database, Schema]:
    """Lock the schema for a change, with those of the related databases it changes too
    (``partners``: pairing and unpairing two-way relations), in one order."""
    ids = {found.id, *(partners or ())}
    database = (await lock_databases(session, ids, exclusive=ids))[found.id]
    return database, Schema(database.properties)


def _target(value: Any) -> set[uuid.UUID]:
    try:
        return {uuid.UUID(str(value))}
    except ValueError:
        return set()


def _related_of(found: DatabaseAccess, property_id: str) -> set[uuid.UUID]:
    """The database a relation points to, read before the locks: it never changes."""
    prop = Schema(found.database.properties).get(property_id, deleted=True)
    if prop is None or prop.type is not T.RELATION:
        return set()
    return _target(prop.config.get("database_id"))


async def _save(
    session: AsyncSession,
    database: Database,
    schema: Schema,
    *,
    deleted: str | None = None,
    restored: str | None = None,
) -> None:
    """Store the schema, dropping the properties deleted longer than the retention."""
    cutoff = datetime.now(UTC) - PROPERTY_RETENTION
    expired = [
        prop.id
        for prop in schema.all
        if prop.deleted_at is not None and datetime.fromisoformat(prop.deleted_at) < cutoff
    ]
    if expired:
        schema.all = [prop for prop in schema.all if prop.id not in expired]
        for property_id in expired:
            await session.execute(
                update(DatabaseRow)
                .where(
                    DatabaseRow.id.in_(_row_ids(database.id)),
                    DatabaseRow.values.has_key(property_id),
                )
                .values(values=DatabaseRow.values.op("-")(property_id))
                .execution_options(synchronize_session=False)
            )
            await session.execute(
                update(DatabaseTemplate)
                .where(
                    DatabaseTemplate.database_id == database.id,
                    DatabaseTemplate.values.has_key(property_id),
                )
                .values(values=DatabaseTemplate.values.op("-")(property_id))
                .execution_options(synchronize_session=False)
            )
    previous = {prop.id: prop for prop in Schema(database.properties).all}
    for prop in schema.all:
        old = previous.get(prop.id)
        if (
            old is not None
            and (old.type is T.RELATION or prop.type is T.RELATION)
            and (
                old.type != prop.type
                or old.config.get("database_id") != prop.config.get("database_id")
            )
        ):
            await views.clear_relation_group_keys(session, database.id, prop.id)
    database.properties = schema.dump()
    database.schema_version += 1
    if deleted is not None or restored is not None or expired:
        await views.sync_property_references(
            session, database.id, schema, deleted=deleted, restored=restored, expired=set(expired)
        )
    await session.flush()


def _row_ids(database_id: uuid.UUID) -> Select:
    return select(Page.id).where(Page.parent_id == database_id, Page.kind == PageKind.ROW)


def _unique_name(schema: Schema, name: str, *, exclude: str | None = None) -> str:
    taken = {prop.name.casefold() for prop in schema.active if prop.id != exclude}
    if name.casefold() not in taken:
        return name
    counter = 2
    while f"{name} {counter}".casefold() in taken:
        counter += 1
    return f"{name} {counter}"


def _ensure_free_name(schema: Schema, name: str, *, exclude: str | None = None) -> None:
    if _unique_name(schema, name, exclude=exclude) != name:
        raise conflict(f"A property named {name!r} already exists")


def _check_formula(schema: Schema, expression: str, own_name: str) -> None:
    try:
        node = formula.parse(expression)
    except formula.FormulaError as error:
        where = f" (at character {error.position + 1})" if error.position is not None else ""
        raise invalid(f"Formula: {error.message}{where}") from error
    for name in formula.references(node):
        if name == own_name:
            raise invalid("Formula: a formula cannot read its own property")
        if schema.by_name(name) is None:
            raise invalid(f"Formula: unknown property {name!r}")


ROLLUP_TARGETS = {
    "sum": {T.NUMBER},
    "average": {T.NUMBER},
    "median": {T.NUMBER},
    "range": {T.NUMBER},
    "min": {T.NUMBER, T.DATE, T.CREATED_TIME, T.LAST_EDITED_TIME},
    "max": {T.NUMBER, T.DATE, T.CREATED_TIME, T.LAST_EDITED_TIME},
    "earliest": {T.DATE, T.CREATED_TIME, T.LAST_EDITED_TIME},
    "latest": {T.DATE, T.CREATED_TIME, T.LAST_EDITED_TIME},
    "date_range": {T.DATE, T.CREATED_TIME, T.LAST_EDITED_TIME},
    "percent_checked": {T.CHECKBOX},
    "percent_unchecked": {T.CHECKBOX},
    "count_checked": {T.CHECKBOX},
    "count_unchecked": {T.CHECKBOX},
}


def _check_dependency(
    database_id: uuid.UUID,
    target_id: uuid.UUID,
    schema: Schema,
    prop: Property,
    config: dict[str, Any],
) -> None:
    """A dependency links the rows of one database, once, and moves one of its dates."""
    if target_id != database_id:
        raise invalid("A dependency is a relation of a database with itself")
    if any(other.id != prop.id and other.config.get("dependency") for other in schema.active):
        raise invalid("A database can have only one dependency")
    chosen = config.get("dependency_date")
    if chosen is None:
        when = next((other for other in schema.active if other.type is T.DATE), None)
    else:
        when = schema.get(str(chosen))
    if when is None or when.type is not T.DATE:
        raise invalid("A dependency needs a date property of this database")
    config["dependency_date"] = when.id


async def _complete_config(
    session: AsyncSession,
    principal: Principal,
    found: DatabaseAccess,
    schema: Schema,
    prop: Property,
    config: Mapping[str, Any],
    previous: Property | None,
) -> dict[str, Any]:
    """The configuration of ``prop``, checked against the schema and the related databases."""
    if prop.type is T.SUB_PAGES and any(
        other.type is T.SUB_PAGES and other.id != prop.id for other in schema.active
    ):
        raise invalid("A database can have only one Sub-pages property")
    cleaned = clean_config(prop.type, config, previous)
    if prop.type is T.PULL_REQUESTS:
        return cleaned | pull_requests.complete_config(schema, config, previous, principal.user_id)
    if prop.type is T.STATUS:
        cleaned |= await status_rules.complete_config(
            session,
            principal,
            found.page.workspace_id,
            schema,
            prop,
            cleaned["options"],
            config,
            previous,
        )
        now = Property(prop.id, prop.name, prop.type, cleaned)
        if previous is None or cleaned != previous.config:
            status_rules.ensure_admin(found.access, previous or now, now)
    if prop.type is T.FORMULA:
        _check_formula(schema, cleaned["expression"], prop.name)
    elif prop.type is T.RELATION:
        target_id = cleaned.get("database_id")
        try:
            target_uuid = uuid.UUID(str(target_id))
        except ValueError as error:
            raise invalid("A relation needs the id of the related database") from error
        if previous is not None and previous.type is T.RELATION:
            if str(target_uuid) != str(previous.config.get("database_id")):
                raise invalid("The related database of a relation cannot change: add a new one")
        else:
            # Serialize a new relation with a workspace move of either database.
            # Even a one-way relation needs a lock on its destination page.
            same_workspace = await _relation_within_workspace(session, found.id, target_uuid)
            await _related_database(session, principal, target_uuid)
            if not same_workspace:
                raise invalid("A relation stays inside its workspace")
        cleaned["database_id"] = str(target_uuid)
        if "dependency" in cleaned:
            _check_dependency(found.id, target_uuid, schema, prop, cleaned)
    elif prop.type is T.ROLLUP:
        relation = schema.get(str(cleaned.get("relation_property_id")))
        if relation is None or relation.type is not T.RELATION:
            raise invalid("A rollup needs a relation property of this database")
        target = await _related_database(
            session, principal, uuid.UUID(relation.config["database_id"])
        )
        # A concurrent conversion must see the rollup saved against its old schema or
        # validate this edit against its new one. The owning schema is already locked.
        properties = await session.scalar(
            select(Database.properties)
            .where(Database.id == target.id)
            .with_for_update(read=True, nowait=True)
        )
        target_schema = Schema(properties if properties is not None else default_schema())
        saved = None
        computer = Computer(session, Reader(principal))
        if previous is not None and previous.type is T.ROLLUP and previous.config.get("filter"):
            same_relation = previous.config.get("relation_property_id") == relation.id
            if same_relation:
                saved = views.saved_rollup_filter(previous.config["filter"], target_schema)
            else:
                # Changing the relation replaces the old filter, including its hidden operands.
                old_schema, project = await views.rollup_filter_context(computer, schema, previous)
                await views.clean_saved_filter(
                    computer,
                    old_schema,
                    views.saved_rollup_filter(previous.config["filter"], old_schema),
                    None,
                    project_id=project,
                )
        if saved is not None and "filter" not in config:
            cleaned["filter"] = saved
        else:
            cleaned["filter"] = await views.clean_saved_filter(
                computer,
                target_schema,
                saved,
                cleaned["filter"],
                project_id=target.page.project_id,
                record_references=True,
            )
        query.refuse_this_page(cleaned["filter"])
        target_prop = target_schema.get(str(cleaned.get("target_property_id")))
        if target_prop is None:
            raise invalid("A rollup needs a property of the related database")
        allowed = ROLLUP_TARGETS.get(cleaned["function"])
        if allowed and target_prop.type not in allowed | COMPUTED:
            raise invalid(f"{cleaned['function']} cannot read a {target_prop.type.value} property")
    return cleaned


async def _relation_within_workspace(
    session: AsyncSession, database_id: uuid.UUID, related_id: uuid.UUID
) -> bool:
    locations = dict(
        (
            await session.execute(
                select(Page.id, Page.workspace_id)
                .where(Page.id.in_({database_id, related_id}))
                .order_by(Page.id)
                .with_for_update(read=True)
            )
        ).all()
    )
    return locations.get(database_id) == locations.get(related_id)


async def _related_database(
    session: AsyncSession, principal: Principal, database_id: uuid.UUID
) -> DatabaseAccess:
    try:
        return await get_database(session, principal, database_id)
    except Exception as error:
        if getattr(error, "status_code", None) in (404, 409):
            raise invalid("The related database was not found") from error
        raise


async def _pair(
    session: AsyncSession,
    principal: Principal,
    found: DatabaseAccess,
    schema: Schema,
    prop: Property,
    related_name: str | None,
) -> None:
    """Add the other side of a two-way relation to the related database."""
    target_id = uuid.UUID(prop.config["database_id"])
    if target_id == found.id:
        target_schema, target_database = schema, None
    else:
        target = await get_database(session, principal, target_id, Role.EDITOR, for_update=True)
        target_database, target_schema = target.database, Schema(target.database.properties)
    name = clean_name(related_name or "Related")
    partner = Property(
        new_id(),
        _unique_name(target_schema, name),
        T.RELATION,
        {"database_id": str(found.id), "two_way": True, "related_property_id": prop.id},
    )
    target_schema.all.append(partner)
    prop.config["related_property_id"] = partner.id
    if target_database is not None:
        await _save(session, target_database, target_schema)


async def _unpair(
    session: AsyncSession, found: DatabaseAccess, schema: Schema, prop: Property
) -> None:
    """Make both sides of a two-way relation one-way."""
    partner_id = prop.config.get("related_property_id")
    prop.config["two_way"] = False
    prop.config["related_property_id"] = None
    if not partner_id:
        return
    target_id = uuid.UUID(prop.config["database_id"])
    if target_id == found.id:
        partner = schema.get(partner_id, deleted=True)
        if partner is not None:
            partner.config["two_way"] = False
            partner.config["related_property_id"] = None
        return
    target = await session.get(Page, target_id)
    if target is None:
        return
    target_database = await load_database(session, target_id, for_update=True)
    target_schema = Schema(target_database.properties)
    partner = target_schema.get(partner_id, deleted=True)
    if partner is not None:
        partner.config["two_way"] = False
        partner.config["related_property_id"] = None
        await _save(session, target_database, target_schema)


async def _record(
    session: AsyncSession,
    found: DatabaseAccess,
    action: str,
    prop: Property,
    metadata: Mapping[str, Any] | None = None,
) -> None:
    await events.emit(
        session,
        action,
        workspace_id=found.page.workspace_id,
        target_type="database",
        target_id=found.id,
        metadata={"property_id": prop.id, "type": prop.type, **(metadata or {})},
        payload={"name": prop.name},
    )


def _position(schema: Schema, before_id: str | None, moving: str | None = None) -> int:
    order = [prop.id for prop in schema.all if prop.id != moving]
    if before_id is None:
        return len(order)
    if before_id not in order:
        raise not_found("Property to place this one before")
    return order.index(before_id)


# --- Properties -------------------------------------------------------------


async def add_property(
    session: AsyncSession,
    principal: Principal,
    found: DatabaseAccess,
    *,
    name: str,
    type: PropertyType,
    config: Mapping[str, Any] | None = None,
    before_id: str | None = None,
) -> Property:
    """Add a property. A two-way relation also adds its other side to the related database.

    For a two-way relation, ``config["related_property_name"]`` names the other
    side (default "Related"): it is written into the related database.
    """
    permissions.ensure_role(found.access, Role.EDITOR)
    wanted = config or {}
    paired = wanted.get("database_id") if type is T.RELATION and wanted.get("two_way") else None
    database, schema = await lock_schema(session, found, _target(paired) if paired else None)
    if type is T.TITLE:
        raise invalid("A database has exactly one title property")
    name = clean_name(name)
    _ensure_free_name(schema, name)
    prop = Property(new_id(), name, type)
    config = dict(config or {})
    related_name = config.pop("related_property_name", None)
    prop.config = await _complete_config(session, principal, found, schema, prop, config, None)
    schema.all.insert(_position(schema, before_id), prop)
    if type is T.RELATION and prop.config["two_way"]:
        await _pair(session, principal, found, schema, prop, related_name)
    await _save(session, database, schema)
    await _record(session, found, "database_property.create", prop)
    return prop


async def update_property(
    session: AsyncSession,
    principal: Principal,
    found: DatabaseAccess,
    property_id: str,
    *,
    name: str | None = None,
    config: Mapping[str, Any] | None = None,
    on_page: str | None = None,
) -> Property:
    """Rename a property, change when the page of a row shows it (``on_page``) or change its
    configuration (not its type: see :func:`convert_property`).

    Renaming rewrites the formulas that read the property: those of the database, and
    those of databases related to it, directly or through other databases, that read it on
    related rows, even ones the editor cannot see, so that they keep working.
    Removing options clears them from the rows that had them.
    """
    permissions.ensure_role(found.access, Role.EDITOR)
    partners = _related_of(found, property_id) if config is not None else set()
    dependents = await _reaching(session, found.id) if name is not None else set()
    ids = {found.id, *partners, *dependents}
    locked = await lock_databases(session, ids, exclusive=ids)
    # A relation saved meanwhile in a database not locked yet: try again in the same order.
    if name is not None and not await _reaching(session, found.id) <= locked.keys():
        raise DatabaseBusy()
    database = locked[found.id]
    schema = Schema(database.properties)
    prop = schema.require(property_id)
    changed = []
    if name is not None:
        new_name = clean_name(name)
        _ensure_free_name(schema, new_name, exclude=prop.id)
        if new_name != prop.name:
            old_name, prop.name = prop.name, new_name
            # Rows related to this database, directly or through other databases, read the
            # renamed property too: follow the relations as they were named.
            links = {
                str(other_id): _links(
                    schema if other_id == found.id else Schema(other_database.properties),
                    renamed=(prop.id, old_name) if other_id == found.id else None,
                )
                for other_id, other_database in locked.items()
            }
            target = str(found.id)
            for other in schema.all:
                if other.type is T.FORMULA:
                    other.config["expression"] = formula.rename_references(
                        other.config["expression"],
                        old_name,
                        new_name,
                        links,
                        database=target,
                        target=target,
                    )
            for other_id, other_database in locked.items():
                if other_id == found.id:
                    continue
                other_schema = Schema(other_database.properties)
                renamed = False
                for other in other_schema.all:
                    if other.type is T.FORMULA:
                        expression = formula.rename_references(
                            other.config["expression"],
                            old_name,
                            new_name,
                            links,
                            database=str(other_id),
                            target=target,
                        )
                        renamed = renamed or expression != other.config["expression"]
                        other.config["expression"] = expression
                if renamed:
                    other_database.properties = other_schema.dump()
                    other_database.schema_version += 1
            changed.append("name")
    if config is not None and prop.type is not T.TITLE:
        config = dict(config)
        related_name = config.pop("related_property_name", None)
        previous = Property(prop.id, prop.name, prop.type, dict(prop.config))
        cleaned = await _complete_config(session, principal, found, schema, prop, config, previous)
        if prop.synced and not syncing() and _option_names(cleaned) != _option_names(prop.config):
            raise conflict("The options of this column come from a source: only colors change here")
        if prop.type is T.RELATION:
            was, wants = bool(previous.config.get("two_way")), cleaned["two_way"]
            cleaned["related_property_id"] = previous.config.get("related_property_id")
            prop.config = cleaned
            if was and not wants:
                await _unpair(session, found, schema, prop)
            elif wants and not was:
                await _pair(session, principal, found, schema, prop, related_name)
        else:
            prop.config = cleaned
        if prop.type in OPTION_TYPES:
            kept = {option["id"] for option in prop.options}
            removed = [o["id"] for o in previous.options if o["id"] not in kept]
            if removed:
                await _clear_options(session, found.id, prop, removed)
        changed.append("config")
    if on_page is not None and on_page != prop.on_page and prop.type is not T.TITLE:
        prop.on_page = on_page
        changed.append("on_page")
    if not changed:
        return prop
    await _save(session, database, schema)
    await _record(session, found, "database_property.update", prop, {"changed": changed})
    return prop


def _option_names(config: Mapping[str, Any]) -> list[tuple[str, str]]:
    return sorted((option["id"], option["name"]) for option in config.get("options", []))


def _links(schema: Schema, *, renamed: tuple[str, str] | None = None) -> dict[str, str]:
    """The database each relation of ``schema`` leads to, by name (``renamed``: a property id
    with the name it had), deleted ones included unless an active property took their name
    since. A name two relations to different databases share is left out: it leads nowhere
    known."""
    active = {prop.id: prop.name for prop in schema.active}
    links: dict[str, str] = {}
    shared: set[str] = set()
    for prop in schema.all:
        if prop.type is not T.RELATION or (prop.id not in active and prop.name in active.values()):
            continue
        name = renamed[1] if renamed and prop.id == renamed[0] else prop.name
        target = str(prop.config.get("database_id"))
        if links.setdefault(name, target) != target:
            shared.add(name)
    return {name: target for name, target in links.items() if name not in shared}


async def _reaching(session: AsyncSession, target: uuid.UUID) -> set[uuid.UUID]:
    """The other databases with relations to ``target``, directly or through other databases,
    deleted relations included."""
    found: set[uuid.UUID] = set()
    frontier = {target}
    while frontier:
        incoming = select(Database.id).where(
            or_(*(_incoming_relations(database_id) for database_id in frontier)),
            Database.id.not_in({target, *found}),
        )
        frontier = set(await session.scalars(incoming))
        found |= frontier
    return found


async def _clear_options(
    session: AsyncSession, database_id: uuid.UUID, prop: Property, removed: list[str]
) -> None:
    """Remove options that no longer exist from the values of every row."""
    rows = "SELECT id FROM pages WHERE parent_id = :database_id AND kind = 'row'"
    if prop.type is T.MULTI_SELECT:
        statement = f"""
            UPDATE database_rows SET version = version + 1, values = jsonb_set(
                values, ARRAY[CAST(:pid AS text)], COALESCE((
                    SELECT jsonb_agg(item)
                    FROM jsonb_array_elements(values -> CAST(:pid AS text)) AS item
                    WHERE NOT (item #>> '{{}}') = ANY(CAST(:removed AS text[]))
                ), '[]'::jsonb))
            WHERE id IN ({rows}) AND values -> CAST(:pid AS text) ?| CAST(:removed AS text[])
            AND jsonb_typeof(values -> CAST(:pid AS text)) = 'array'
        """
    else:
        statement = f"""
            UPDATE database_rows SET version = version + 1, values = values - CAST(:pid AS text)
            WHERE id IN ({rows}) AND values ->> CAST(:pid AS text) = ANY(CAST(:removed AS text[]))
        """
    await session.execute(
        text(statement), {"database_id": database_id, "pid": prop.id, "removed": removed}
    )


async def move_property(
    session: AsyncSession, found: DatabaseAccess, property_id: str, before_id: str | None
) -> Property:
    """Place a property before another, or last."""
    permissions.ensure_role(found.access, Role.EDITOR)
    database, schema = await lock_schema(session, found)
    prop = schema.require(property_id)
    if before_id == property_id:
        raise invalid("A property cannot be placed before itself")
    index = _position(schema, before_id, moving=prop.id)
    schema.all.remove(prop)
    schema.all.insert(index, prop)
    await _save(session, database, schema)
    await _record(session, found, "database_property.move", prop)
    return prop


def property_history_target(found: DatabaseAccess, property_id: str) -> str:
    return f"{found.id}/{property_id}"


async def property_history_state(
    session: AsyncSession, found: DatabaseAccess, property_id: str
) -> change_history.Snapshot:
    ids = {found.id, *_related_of(found, property_id)}
    databases = select(Page.id).where(Page.id.in_(ids), Page.kind == PageKind.DATABASE)
    rows = select(Page.id).where(Page.parent_id.in_(databases), Page.kind == PageKind.ROW)
    affected_pages = Page.id.in_(databases) | Page.id.in_(rows)
    # Direct page edits do not take the database schema lock.
    await session.execute(
        select(Page.id).where(affected_pages).order_by(Page.id).with_for_update(read=True)
    )
    return await change_history.snapshot(
        session,
        change_history.revisions(Page, affected_pages),
        change_history.revisions(DatabaseRow, DatabaseRow.id.in_(rows)),
        *branch_history.database_objects(databases),
    )


async def delete_property(
    session: AsyncSession,
    found: DatabaseAccess,
    property_id: str,
    *,
    replay: change_history.Replay | None = None,
    undo_token: str | None = None,
) -> Property:
    """Delete a property; it can be restored for :data:`PROPERTY_RETENTION`.

    The other side of a two-way relation stays, as a one-way relation.
    """
    permissions.ensure_role(found.access, Role.EDITOR)
    if replay is not None:
        await pages.lock_for_content(session, found.page_access)
    database, schema = await lock_schema(session, found, _related_of(found, property_id))
    row_access.ensure_not_deciding(database, property_id)
    if replay is not None:
        found = await recheck_schema_edit(session, found)
        target = property_history_target(found, property_id)
        action = await replay.start(
            await property_history_state(session, found, property_id),
            "property.delete",
            target,
            undo_token,
        )
    prop = schema.require(property_id)
    if prop.type is T.TITLE:
        raise invalid("The title property cannot be deleted")
    status_rules.ensure_admin(found.access, prop)
    status_rules.ensure_not_named(schema, prop.id)
    if prop.type is T.RELATION and prop.config.get("two_way"):
        await _unpair(session, found, schema, prop)
    prop.deleted_at = datetime.now(UTC).isoformat()
    await _save(session, database, schema, deleted=prop.id)
    await _record(session, found, "database_property.delete", prop)
    if replay is not None:
        replay.finish(
            action,
            await property_history_state(session, found, property_id),
            "property.restore",
            target,
        )
    return prop


async def restore_property(
    session: AsyncSession,
    found: DatabaseAccess,
    property_id: str,
    *,
    replay: change_history.Replay | None = None,
    undo_token: str | None = None,
) -> Property:
    """Bring back a deleted property with its values and saved view references."""
    permissions.ensure_role(found.access, Role.EDITOR)
    await pages.lock_for_content(session, found.page_access)
    database, schema = await lock_schema(
        session, found, _related_of(found, property_id) if undo_token is not None else None
    )
    found = await recheck_schema_edit(session, found)
    if replay is not None:
        target = property_history_target(found, property_id)
        action = await replay.start(
            await property_history_state(session, found, property_id),
            "property.restore",
            target,
            undo_token,
        )
    prop = schema.get(property_id, deleted=True)
    if prop is None or prop.deleted_at is None:
        raise not_found("Deleted property")
    if prop.type is T.SUB_PAGES and schema.has_sub_pages():
        raise invalid("A database can have only one Sub-pages property")
    if prop.type is T.RELATION and not await _relation_within_workspace(
        session, found.id, uuid.UUID(prop.config["database_id"])
    ):
        raise invalid("The related database is no longer available in this workspace")
    prop.deleted_at = None
    prop.name = _unique_name(schema, prop.name, exclude=prop.id)
    await _save(session, database, schema, restored=prop.id)
    await _record(session, found, "database_property.restore", prop)
    if replay is not None:
        replay.finish(
            action,
            await property_history_state(session, found, property_id),
            "property.delete",
            target,
        )
    return prop


# --- Type changes -----------------------------------------------------------


class RollupSource(NamedTuple):
    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    level_rank: int


@dataclass(frozen=True, slots=True)
class Conversion:
    applied: bool
    from_type: PropertyType
    to_type: PropertyType
    # Rows whose value carries over, and rows whose value is lost.
    converted: int
    lost: int
    changed: int
    emptied: int
    templates_lost: int
    # Rows more confidential than the database need options: the change is refused.
    blocked: bool
    property: Property
    undo_id: uuid.UUID | None
    preview_token: str | None
    affected_rollups: list[str]
    rollup_sources: list[RollupSource]


async def member_lookup(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    *,
    active_only: bool = False,
) -> MemberLookup:
    """Workspace members the caller may know of, indexed by ID, account email and display name."""
    statement = (
        select(User.id, User.name, User.email)
        .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
        .where(WorkspaceMember.workspace_id == workspace_id)
    )
    if active_only:
        statement = (
            permissions.workspace_members_with_access(workspace_id)
            .with_only_columns(User.id, User.name, User.email, maintain_column_froms=True)
            .join_from(WorkspaceMember, User, User.id == WorkspaceMember.user_id)
            .where(User.is_active)
            .with_for_update(read=True, of=(User, WorkspaceMember))
        )
    known = await people.seen(session, principal, workspace_id)
    rows = await session.execute(statement.where(people.among(User.id, known)))
    lookup = MemberLookup()
    for row in rows:
        lookup.add(str(row.id), row.name, row.email)
    return lookup


async def _ensure_reads_every_row(
    session: AsyncSession, principal: Principal, found: DatabaseAccess
) -> None:
    """Refuse a change that reads every row to a caller who cannot read them all.

    Decided from access alone, before any value is read: the answer is the same
    whatever the rows the caller cannot read hold.
    """
    reader = Reader(principal)
    hidden = await session.scalar(
        select(Page.id)
        .where(
            Page.id.in_(_row_ids(found.id)),
            ~reader.can_read(Page.project_id, Page.level_rank, Page.audience_id),
        )
        .limit(1)
    )
    if hidden is not None:
        raise ApiError(
            403,
            "database.conversion_needs_full_access",
            "Changing the type of a property rewrites the value of every row, and you cannot "
            "read every row of this database: ask someone who can read every row to change it",
        )


async def _lock_conversion_project(session: AsyncSession, found: DatabaseAccess) -> DatabaseAccess:
    fresh = await pages.lock_for_content(session, found.page_access)
    database = await load_database(session, fresh.page.id)
    return DatabaseAccess(fresh.page, fresh.access, database, fresh.principal)


def _preview_required() -> ApiError:
    return ApiError(
        409,
        "database_property.conversion_preview_required",
        "Preview the conversion again before applying it",
    )


def conversion_digest(*impact: Any) -> hmac.HMAC:
    secret = get_settings().secret_key.get_secret_value().encode()
    digest = hmac.new(secret, b"syna property conversion preview", "sha256")
    _sign_impact(digest, *impact)
    return digest


def _sign_impact(digest: hmac.HMAC, *impact: Any) -> None:
    digest.update(json.dumps(impact, sort_keys=True, default=str).encode())
    digest.update(b"\n")


def _incoming_rollups(properties: list[Property], target: uuid.UUID) -> Iterable[Property]:
    relations = {
        prop.id
        for prop in properties
        if prop.type is T.RELATION and prop.config.get("database_id") == str(target)
    }
    return (
        prop
        for prop in properties
        if prop.type is T.ROLLUP and prop.config.get("relation_property_id") in relations
    )


def _incoming_relations(target: uuid.UUID) -> ColumnElement[bool]:
    return Database.properties.contains(
        [{"type": "relation", "config": {"database_id": str(target)}}]
    )


async def _conversion_schemas(
    session: AsyncSession, target: uuid.UUID, partners: set[uuid.UUID], *, apply: bool
) -> dict[uuid.UUID, Database]:
    ids = {target, *partners}
    if not apply:
        return await lock_databases(session, ids, exclusive=ids)
    # Keep dependent filters in step even in databases the editor cannot see.
    incoming = select(Database.id).where(
        _incoming_relations(target), Database.properties.contains([{"type": "rollup"}])
    )
    ids.update(await session.scalars(incoming))
    locked = await lock_databases(session, ids, exclusive=ids)
    # A new owner may have saved its first rollup before we obtained the target lock.
    # Retry to acquire that owner's lock in the same global order.
    if not set(await session.scalars(incoming)) <= locked.keys():
        raise DatabaseBusy()
    return locked


def _converted_condition(leaf: Mapping[str, Any], old: Property, new: Property) -> dict[str, Any]:
    updated = dict(leaf)
    if updated.get("needs_repair") or updated["property"] != old.id:
        return updated
    if "reference" not in updated and query.has_reference_operand(leaf):
        if old.type in query.REFERENCE_OPERANDS:
            updated["reference"] = query.REFERENCE_OPERANDS[old.type]
        else:
            # An untyped legacy UUID may have survived an earlier conversion from a reference.
            updated["needs_repair"] = True
    if not query.rollup_condition_fits(new, updated):
        updated["needs_repair"] = True
    return updated


def _convert_rollup_filters(
    locked: dict[uuid.UUID, Database],
    target: uuid.UUID,
    schema: Schema,
    old: Property,
    new: Property,
    *,
    snapshot: bool = False,
    restore: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    undo = {}
    for database in locked.values():
        other = schema if database.id == target else Schema(database.properties)
        changed = False
        for prop in _incoming_rollups(other.all, target):
            tree = prop.config.get("filter")
            if not tree:
                continue
            key = f"{database.id}/{prop.id}"
            saved = (restore or {}).get(key)
            restored = (
                set(saved["leaves"])
                if saved and conversion_digest(tree).hexdigest() == saved["digest"]
                else set()
            )
            after = deepcopy(tree)
            marked = []
            for index, leaf in enumerate(views._filter_leaves(after)):
                if index in restored:
                    leaf.pop("needs_repair", None)
                updated = _converted_condition(leaf, old, new)
                if updated.get("needs_repair") and not leaf.get("needs_repair"):
                    marked.append(index)
                leaf.update(updated)
            if after != tree:
                prop.config["filter"] = after
                changed = True
                if snapshot and marked:
                    # An undo can restore an unchanged filter without copying private operands.
                    undo[key] = {"digest": conversion_digest(after).hexdigest(), "leaves": marked}
        if changed and database.id != target:
            database.properties = other.dump()
            database.schema_version += 1
    return undo


async def _affected_rollups(
    session: AsyncSession, found: DatabaseAccess, schema: Schema, old: Property, new: Property
) -> tuple[list[str], list[RollupSource]]:
    names = [
        prop.name
        for prop in schema.active
        if old.type is T.RELATION
        and prop.type is T.ROLLUP
        and prop.config.get("relation_property_id") == old.id
    ]
    sources = {}
    if names:
        sources[found.id] = RollupSource(
            found.id, found.page.workspace_id, found.page.project_id, found.page.level_rank
        )
    # Only name incoming rollups whose database this editor can read.
    reader = Reader(found.principal)
    incoming = await session.execute(
        select(
            Database.properties,
            Page.id,
            Page.workspace_id,
            Page.project_id,
            Page.level_rank,
        )
        .join(Page, Page.id == Database.id)
        .where(
            _incoming_relations(found.id),
            Page.trashed_at.is_(None),
            reader.page_visible(Page.id, Page.project_id, Page.level_rank, Page.audience_id),
        )
        .order_by(Database.id)
    )
    for properties, page_id, workspace_id, project_id, level_rank in incoming:
        before = len(names)
        for prop in _incoming_rollups(Schema(properties).active, found.id):
            if (
                prop.config.get("target_property_id") == old.id
                and (allowed := ROLLUP_TARGETS.get(prop.config["function"]))
                and new.type not in allowed | COMPUTED
            ) or any(
                not leaf.get("needs_repair")
                and _converted_condition(leaf, old, new).get("needs_repair")
                for leaf in query._leaves(prop.config.get("filter"))
            ):
                names.append(prop.name)
        if len(names) > before:
            sources[page_id] = RollupSource(page_id, workspace_id, project_id, level_rank)
    return list(dict.fromkeys(names)), list(sources.values())


async def convert_property(
    session: AsyncSession,
    principal: Principal,
    found: DatabaseAccess,
    property_id: str,
    *,
    type: PropertyType,
    config: Mapping[str, Any] | None = None,
    mapping: Mapping[str, list[str]] | None = None,
    dry_run: bool = False,
    preview_token: str | None = None,
    confirm_loss: bool = False,
) -> Conversion:
    """Change the type of a property and convert the stored values.

    Lossless where the types allow it (see ``properties.convert``); converting
    plain values to options creates the options from the rows every reader of
    the database can read (its project, at its level). ``dry_run`` reports how
    many rows keep or lose their value and which template defaults are lost.
    Loss requires the matching preview and explicit confirmation. Only a
    caller who reads every row may convert or preview (403
    ``database.conversion_needs_full_access``); the change is refused
    (``blocked``) when a more confidential row needs an option made from its text.
    """
    found = await _lock_conversion_project(session, found)
    partners = _related_of(found, property_id)
    if type is T.RELATION and config:
        partners |= _target(config.get("database_id"))
    locked = await _conversion_schemas(session, found.id, partners, apply=not dry_run)
    database = locked[found.id]
    row_access.ensure_not_deciding(database, property_id)
    if Schema(database.properties).require(property_id).synced:
        raise conflict("This column is filled from a source: its type cannot change")
    schema = Schema(database.properties)
    old = schema.require(property_id)
    if old.type is T.TITLE or type is T.TITLE:
        raise invalid("The title property keeps its type")
    if type is old.type:
        if preview_token is not None:
            raise _preview_required()
        raise invalid("The property already has this type")
    status_rules.ensure_admin(found.access, old)
    status_rules.ensure_not_named(schema, old.id)
    if old.type is T.RELATION and not _target(old.config.get("database_id")) <= partners:
        raise _preview_required()
    await _ensure_reads_every_row(session, principal, found)
    config = dict(config or {})
    config.pop("related_property_name", None)
    carried = converted_options(old, type)
    if carried is not None and "options" not in config:
        config["options"] = carried

    # Everyone who opens the database, kept for some people or not: option names are shown
    # to all of them.
    audience = Reader(project_id=found.page.project_id, level_rank=found.page.level_rank)
    rows = (
        await session.execute(
            select(
                DatabaseRow.id,
                DatabaseRow.values,
                audience.can_read(
                    Page.project_id,
                    Page.level_rank,
                    func.nullif(Page.audience_id, found.page.audience_id),
                ).label("shared"),
            )
            .join(Page, Page.id == DatabaseRow.id)
            .where(DatabaseRow.id.in_(_row_ids(found.id)), DatabaseRow.values.has_key(old.id))
            .order_by(Page.created_at, DatabaseRow.id)
            .with_for_update(of=DatabaseRow)
        )
    ).all()
    members = await member_lookup(
        session,
        found.principal,
        found.page.workspace_id,
        active_only=type is T.PERSON,
    )
    waiting = (
        await invited.labels(session, found.page.workspace_id)
        if T.PERSON in (old.type, type)
        else {}
    )
    names_for_render = {**waiting, **members.names} if old.type is T.PERSON else {}

    new = Property(old.id, old.name, type, on_page=old.on_page)
    makes_options = (
        type in OPTION_TYPES
        and old.type not in OPTION_TYPES | REFERENCE_TYPES | COMPUTED | AUTOMATIC
        and "options" not in config
    )

    def current(row: Any) -> Any:
        value = row.values.get(old.id)
        return value if fits(old, value) else None

    hidden_texts: set[str] = set()
    if makes_options:
        options: list[dict[str, Any]] = []
        seen: set[str] = set()
        for row in rows:
            text_value = render(old, current(row), names_for_render)
            parts = text_value.split(",") if type is T.MULTI_SELECT else [text_value]
            for part in (" ".join(p.split()) for p in parts):
                if not part or "," in part or len(part) > 100:
                    continue
                if not row.shared:
                    hidden_texts.add(part.casefold())
                elif part.casefold() not in seen and len(options) < 200:
                    seen.add(part.casefold())
                    options.append({"name": part})
        config["options"] = options
    previous = old if carried is not None else None
    new.config = await _complete_config(session, principal, found, schema, new, config, previous)

    resolved = (
        clean_conversion_mapping(old, new, mapping, {**waiting, **members.names}) if mapping else {}
    )

    def transformed(stored: Any) -> tuple[Any, bool, bool]:
        if resolved:
            return mapped_conversion(old, new, stored, resolved, members.resolve)
        result, was_lost = convert(old, new, stored, names_for_render, members.resolve)
        return result, was_lost, False

    def convert_stored(stored: Any) -> tuple[Any, bool, bool]:
        if not fits(old, stored):
            return None, not is_empty(stored), False
        return transformed(stored)

    converted = lost = changed = emptied = 0
    blocked = bool(hidden_texts - {o["name"].casefold() for o in new.options})
    applied = not dry_run
    if applied and blocked:
        if preview_token is not None:
            raise _preview_required()
        raise conflict(
            "Rows more confidential than this database hold values that are not options "
            "yet: name the options yourself, knowing that every reader of the database "
            "sees them"
        )
    affected_rollups, rollup_sources = await _affected_rollups(session, found, schema, old, new)
    # New options receive fresh IDs on each request. Use their positions to compare previews.
    old_ids = {option["id"] for option in old.options}
    new_ids: dict[str | None, int] = {
        option["id"]: index
        for index, option in enumerate(new.options)
        if option["id"] not in old_ids
    }

    def option_key(value: str | None) -> str | int | None:
        return new_ids.get(value, value)

    preview_config = dict(new.config)
    if type in OPTION_TYPES:
        preview_config["options"] = [
            {**option, "id": option_key(option["id"])} for option in new.options
        ]
        if type is T.STATUS:
            preview_config["default_option_id"] = option_key(new.config["default_option_id"])
    digest = conversion_digest(
        principal.user_id,
        found.id,
        found.page.project_id,
        found.page.level_rank,
        database.schema_version,
        old.id,
        type,
        preview_config,
        mapping,
        blocked,
        affected_rollups,
        rollup_sources,
    )

    def sign_value(item_id: uuid.UUID, stored: Any, value: Any, was_lost: bool) -> None:
        if type is T.MULTI_SELECT and isinstance(value, list):
            value = [option_key(item) for item in value]
        elif type in (T.SELECT, T.STATUS):
            value = option_key(value)
        _sign_impact(digest, item_id, stored, value, was_lost)

    updates = []
    row_undo = {}
    for row in rows:
        stored = row.values[old.id]
        value, was_lost, was_mapped = convert_stored(stored)
        sign_value(row.id, stored, value, was_lost)
        lost += was_lost
        converted += not was_lost
        changed += was_mapped and not is_empty(value)
        emptied += not is_empty(stored) and is_empty(value)
        if applied:
            values = _replace_value(row.values, old.id, value)
            if resolved:
                row_undo[str(row.id)] = [stored, values.get(old.id)]
            updates.append({"id": row.id, "values": values})

    _sign_impact(digest, "templates")
    templates = await _conversion_templates(session, found.id, old.id)
    templates_lost = 0
    template_updates = []
    template_undo = {}
    for template in templates:
        stored = template.values[old.id]
        value, was_lost, _ = convert_stored(stored)
        sign_value(template.id, stored, value, was_lost)
        templates_lost += was_lost
        if applied:
            values = _replace_value(template.values, old.id, value)
            template_updates.append((template, values))
            if resolved:
                template_undo[str(template.id)] = [stored, values.get(old.id)]

    token = digest.hexdigest()
    undo_id = None
    if applied:
        losing = bool(lost or templates_lost)
        if preview_token is None:
            if losing or affected_rollups:
                raise _preview_required()
        elif not hmac.compare_digest(token, preview_token):
            raise _preview_required()
        if losing and not confirm_loss:
            raise ApiError(
                409,
                "database_property.conversion_confirmation_required",
                "Confirm the loss shown in the conversion preview",
            )
        await _write_values(session, updates)
        for template, values in template_updates:
            template.values = values
        filter_undo = await views.suspend_property_filters(session, found.id, property_id, old.type)
        if old.type is T.RELATION and old.config.get("two_way"):
            await _unpair(session, found, schema, old)
        if type is T.RELATION and new.config["two_way"]:
            await _pair(session, principal, found, schema, new, None)
        rollup_undo = _convert_rollup_filters(
            locked, found.id, schema, old, new, snapshot=bool(resolved)
        )
        schema.all[schema.all.index(old)] = new
        if resolved:
            undo_id = uuid.uuid4()
            database.conversion_undo = {
                "id": str(undo_id),
                "before": old.dump(),
                "after": new.dump(),
                "rows": row_undo,
                "templates": template_undo,
                "filters": filter_undo,
                "rollups": rollup_undo,
            }
        else:
            database.conversion_undo = None
        await _save(session, database, schema)
        await _record(
            session,
            found,
            "database_property.convert",
            new,
            {"from": old.type, "to": type},
        )
    return Conversion(
        applied=applied,
        from_type=old.type,
        to_type=type,
        converted=converted,
        lost=lost,
        changed=changed,
        emptied=emptied,
        templates_lost=templates_lost,
        blocked=blocked,
        property=new,
        undo_id=undo_id,
        preview_token=token if dry_run and not blocked else None,
        affected_rollups=affected_rollups,
        rollup_sources=rollup_sources,
    )


def _replace_value(values: dict[str, Any], property_id: str, value: Any) -> dict[str, Any]:
    updated = dict(values)
    if value is None or value == []:
        updated.pop(property_id, None)
    else:
        updated[property_id] = value
    return updated


async def _conversion_templates(
    session: AsyncSession,
    database_id: uuid.UUID,
    property_id: str | None = None,
) -> list[DatabaseTemplate]:
    statement = select(DatabaseTemplate).where(DatabaseTemplate.database_id == database_id)
    if property_id is not None:
        statement = statement.where(DatabaseTemplate.values.has_key(property_id))
    return list(
        await session.scalars(
            statement.order_by(DatabaseTemplate.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )


async def undo_conversion(
    session: AsyncSession,
    principal: Principal,
    found: DatabaseAccess,
    property_id: str,
    undo_id: uuid.UUID,
) -> Property:
    """Restore the property and its exact values while they still match the conversion."""
    found = await _lock_conversion_project(session, found)
    locked = await _conversion_schemas(session, found.id, set(), apply=True)
    database = locked[found.id]
    row_access.ensure_not_deciding(database, property_id)
    schema = Schema(database.properties)
    found = await recheck_schema_edit(session, found)
    current = schema.require(property_id)
    await _ensure_reads_every_row(session, principal, found)
    await session.refresh(database, ["conversion_undo"])
    backup = database.conversion_undo
    if (
        not backup
        or backup["id"] != str(undo_id)
        or backup["after"]["id"] != property_id
        or backup["after"]["type"] != current.type
        or backup["after"]["config"] != current.config
    ):
        raise _conversion_undo_conflict()

    restored = Property.load(backup["before"])
    status_rules.ensure_admin(found.access, restored, current)
    status_rules.ensure_not_named(schema, current.id)
    if restored.type is T.RELATION and not await _relation_within_workspace(
        session, found.id, uuid.UUID(restored.config["database_id"])
    ):
        raise invalid("The related database is no longer available in this workspace")

    rows = (
        await session.execute(
            select(DatabaseRow.id, DatabaseRow.values)
            .where(DatabaseRow.id.in_(_row_ids(found.id)))
            .with_for_update()
        )
    ).all()
    templates = await _conversion_templates(session, found.id)

    def restored_values(items: Any, saved: dict[str, Any]) -> dict[uuid.UUID, dict[str, Any]]:
        updates = {}
        for item in items:
            before, after = saved.get(str(item.id), (None, None))
            if item.values.get(property_id) != after:
                raise _conversion_undo_conflict()
            if str(item.id) in saved:
                updates[item.id] = _replace_value(item.values, property_id, before)
        return updates

    row_updates = restored_values(rows, backup["rows"])
    template_updates = restored_values(templates, backup["templates"])
    await _write_values(
        session, [{"id": id, "values": values} for id, values in row_updates.items()]
    )
    for template in templates:
        if template.id in template_updates:
            template.values = template_updates[template.id]
    restored.name = current.name
    await views.suspend_property_filters(
        session, found.id, property_id, current.type, restore=backup.get("filters")
    )
    _convert_rollup_filters(
        locked, found.id, schema, current, restored, restore=backup.get("rollups")
    )
    schema.all[schema.all.index(current)] = restored
    database.conversion_undo = None
    await _save(session, database, schema)
    await _record(
        session,
        found,
        "database_property.undo_conversion",
        restored,
        {"from": current.type, "to": restored.type},
    )
    return restored


def _conversion_undo_conflict() -> ApiError:
    return ApiError(
        409,
        "database_property.conversion_undo_conflict",
        "The conversion can no longer be undone because the property or its values changed",
    )


async def _write_values(session: AsyncSession, updates: list[dict[str, Any]]) -> None:
    for item in updates:
        await session.execute(
            update(DatabaseRow)
            .where(DatabaseRow.id == item["id"])
            .values(values=item["values"], version=DatabaseRow.version + 1)
            .execution_options(synchronize_session=False)
        )
