"""Who reads, and the databases and rows a caller can reach.

Everything goes through ``syna.permissions`` and ``syna.pages.service``: a
database is a page of kind ``database``, a row a page of kind ``row`` under
it, so opening them follows the page rules (project, level, trash).
"""

import uuid
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from fastapi import status
from sqlalchemy import (
    ColumnElement,
    ScalarSelect,
    Uuid,
    and_,
    exists,
    false,
    literal,
    or_,
    select,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna import permissions
from syna.audiences.models import Audience, AudienceMember
from syna.databases.models import Database, DatabaseRow
from syna.databases.properties import default_schema
from syna.errors import ApiError
from syna.pages import service as pages
from syna.pages.models import Page, PageKind
from syna.pages.service import PageAccess
from syna.permissions import Principal, ProjectAccess
from syna.workspaces.models import Role


def open_to(
    audience_id: ColumnElement[uuid.UUID | None], user_id: uuid.UUID | None
) -> ColumnElement[bool]:
    """Whether content is open to everyone who reaches its place or, for ``user_id``, is a row
    (or inside one) that the rule of its database gives them. What people keep for themselves
    or for some people is never open this way."""
    if user_id is None:
        return audience_id.is_(None)
    theirs = (
        select(AudienceMember.audience_id)
        .join(Audience, Audience.id == AudienceMember.audience_id)
        .where(AudienceMember.user_id == user_id, Audience.row_id.is_not(None))
    )
    return or_(audience_id.is_(None), audience_id.in_(theirs))


class Reader:
    """The audience rows are read for.

    Either a principal (its access scope decides), or, for derived text such as
    the plain-text rendering of a row for indexing, the audience of one row:
    only content in its project and at most at its level, so that nothing
    derived from a row reaches people who could not read its inputs. For a
    publication, the link also restricts reads to its confirmed pages and files; one for a
    signed-in person (``rows_of``) holds the rows a row rule gives them.
    """

    def __init__(
        self,
        principal: Principal | None = None,
        *,
        project_id: uuid.UUID | None = None,
        level_rank: int | None = None,
        published_pages: Collection[uuid.UUID] | None = None,
        published_files: Collection[uuid.UUID] = (),
        rows_of: uuid.UUID | None = None,
        shown_to: Sequence[Principal] = (),
    ) -> None:
        self.principal = principal
        self.project_id = project_id
        self.level_rank = level_rank
        self.published_pages = published_pages
        self.published_files = published_files
        self.rows_of = rows_of
        # With the audience of a row: only the people all of these know of are named.
        self.shown_to = (principal,) if principal is not None else tuple(shown_to)
        self.scope = permissions.access_scope_cte(principal) if principal is not None else None

    def can_read(
        self,
        project_id: ColumnElement[uuid.UUID],
        level_rank: ColumnElement[int],
        audience_id: ColumnElement | None = None,
    ) -> ColumnElement[bool]:
        """A predicate on content columns: whether this reader can read the row."""
        if self.principal is None or self.scope is None:
            if self.project_id is None or self.level_rank is None:
                return false()
            return and_(
                project_id == self.project_id,
                level_rank <= self.level_rank,
                open_to(audience_id, self.rows_of) if audience_id is not None else True,
            )
        visible = permissions.content_visible(
            self.principal, self.scope, project_id, level_rank, audience_id=audience_id
        )
        return exists(select(1).select_from(self.scope).where(visible))

    def page_visible(
        self,
        page_id: ColumnElement[uuid.UUID],
        project_id: ColumnElement[uuid.UUID],
        level_rank: ColumnElement[int],
        audience_id: ColumnElement | None = None,
    ) -> ColumnElement[bool]:
        visible = self.can_read(project_id, level_rank, audience_id)
        if self.published_pages is not None:
            visible = and_(visible, page_id.in_(self.published_pages))
        return visible

    def rows_visible(
        self, database_id: uuid.UUID | ColumnElement[uuid.UUID], page: Any = Page
    ) -> ColumnElement[bool]:
        """:meth:`page_visible` for the rows of one database, all in its project: whether the
        reader reaches that project, and up to which level, is read once for the statement."""
        holder = aliased(Page)
        project = select(holder.project_id).where(holder.id == database_id)
        return self._visible_in(project.scalar_subquery(), page)

    def project_rows_visible(self, project_id: uuid.UUID) -> ColumnElement[bool]:
        """:meth:`rows_visible` for the rows of several databases of one project, and of those
        only: a database that left it since they were listed has none here."""
        project = select(literal(project_id, Uuid)).scalar_subquery()
        return and_(Page.project_id == project_id, self._visible_in(project, Page))

    def _visible_in(self, project_id: ScalarSelect[uuid.UUID], page: Any) -> ColumnElement[bool]:
        if self.principal is None or self.scope is None:
            return self.page_visible(page.id, page.project_id, page.level_rank, page.audience_id)
        visible = permissions.content_visible_in(
            self.principal,
            self.scope,
            project_id,
            page.project_id,
            page.level_rank,
            audience_id=page.audience_id,
        )
        if self.published_pages is not None:
            visible = and_(visible, page.id.in_(self.published_pages))
        return visible

    def file_visible(
        self,
        file_id: ColumnElement[uuid.UUID],
        project_id: ColumnElement[uuid.UUID],
        level_rank: ColumnElement[int],
        audience_id: ColumnElement | None = None,
    ) -> ColumnElement[bool]:
        visible = self.can_read(project_id, level_rank, audience_id)
        if self.published_pages is not None:
            visible = and_(visible, file_id.in_(self.published_files))
        return visible


def readable_subpage(reader: Reader, page: type[Page] = Page) -> ColumnElement[bool]:
    return and_(
        page.trashed_at.is_(None),
        reader.page_visible(page.id, page.project_id, page.level_rank, page.audience_id),
    )


@dataclass(frozen=True, slots=True)
class DatabaseAccess:
    page: Page
    access: ProjectAccess
    database: Database
    principal: Principal

    @property
    def id(self) -> uuid.UUID:
        return self.page.id

    @property
    def page_access(self) -> PageAccess:
        """For the page service, which locks the tree and checks access again itself."""
        return PageAccess(self.page, self.access, False, self.principal)


@dataclass(frozen=True, slots=True)
class RowAccess:
    page: Page
    access: ProjectAccess
    row: DatabaseRow | None
    principal: Principal

    @property
    def id(self) -> uuid.UUID:
        return self.page.id

    @property
    def page_access(self) -> PageAccess:
        """For the page service, which locks the tree and checks access again itself."""
        return PageAccess(self.page, self.access, False, self.principal)

    @property
    def database_id(self) -> uuid.UUID:
        assert self.page.parent_id is not None
        return self.page.parent_id


def not_found(what: str) -> ApiError:
    """``database.not_found`` for the database itself, ``database_<thing>.not_found`` else."""
    thing = what.split()[0].lower()
    code = "database.not_found" if thing == "database" else f"database_{thing}.not_found"
    return ApiError(status.HTTP_404_NOT_FOUND, code, f"{what} not found")


def conflict(detail: str) -> ApiError:
    return ApiError(status.HTTP_409_CONFLICT, "database.conflict", detail)


def _check_trash(page: Page, in_trash: bool | None, what: str) -> None:
    if in_trash is False and page.trashed_at is not None:
        raise conflict(f"This {what} is in the trash")
    if in_trash is True and page.trashed_at is None:
        raise conflict(f"This {what} is not in the trash")


async def load_database(
    session: AsyncSession,
    database_id: uuid.UUID,
    *,
    for_update: bool = False,
    for_share: bool = False,
) -> Database:
    """The schema row of a database page.

    A database page created through the pages API has none yet: it reads as
    the default schema, and the first change stores it.

    ``for_update`` locks it for a change of the schema; ``for_share`` for
    writing values: they are checked against the schema read under the lock,
    which no schema change can replace before the transaction ends. Locks are
    taken in one order: the project (page service), the databases (by id, see
    :func:`lock_databases` when there are several), their rows.
    """
    if for_update or for_share:
        await session.execute(
            insert(Database)
            .values(id=database_id, properties=default_schema())
            .on_conflict_do_nothing()
        )
        return await session.scalar(
            select(Database)
            .where(Database.id == database_id)
            .with_for_update(read=not for_update)
            .execution_options(populate_existing=True)
        )
    database = await session.get(Database, database_id, populate_existing=True)
    if database is None:
        return Database(
            id=database_id,
            description="",
            properties=default_schema(),
            next_number=1,
            schema_version=0,
        )
    return database


async def lock_databases(
    session: AsyncSession,
    database_ids: Iterable[uuid.UUID],
    *,
    exclusive: Iterable[uuid.UUID] = (),
) -> dict[uuid.UUID, Database]:
    """Lock the schemas of every database an operation touches, in one order: by id.

    Two-way relations reach across databases: writing a row writes rows of the
    related database, and pairing, unpairing or converting a relation changes
    the schema of the other side. Such operations take all their schema locks
    here, after the project and before any row, so two of them never wait on
    each other in a cycle. ``exclusive`` ones are locked for a schema change,
    the others for writing values. An id that is not a database page is skipped.
    """
    exclusive = set(exclusive)
    wanted = set(database_ids) | exclusive
    present = set(
        await session.scalars(
            select(Page.id).where(Page.id.in_(wanted), Page.kind == PageKind.DATABASE)
        )
    )
    return {
        database_id: await load_database(
            session,
            database_id,
            for_update=database_id in exclusive,
            for_share=database_id not in exclusive,
        )
        for database_id in sorted(wanted & present)
    }


async def get_database(
    session: AsyncSession,
    principal: Principal,
    database_id: uuid.UUID,
    minimum: Role = Role.VIEWER,
    *,
    in_trash: bool | None = False,
    for_update: bool = False,
) -> DatabaseAccess:
    """The database, or 404 when the caller cannot open it (its existence is not revealed)."""
    found = await pages.find_page(session, principal, database_id)
    if found is None or found.page.kind is not PageKind.DATABASE:
        raise not_found("Database")
    permissions.ensure_role(found.access, minimum)
    _check_trash(found.page, in_trash, "database")
    database = await load_database(session, database_id, for_update=for_update)
    return DatabaseAccess(found.page, found.access, database, principal)


async def recheck_schema_edit(session: AsyncSession, found: DatabaseAccess) -> DatabaseAccess:
    """Reauthorize after taking the project and schema locks, holding grants through commit."""
    await permissions.lock_membership(session, found.principal, found.page.workspace_id)
    return await get_database(session, found.principal, found.id, Role.EDITOR)


async def get_row(
    session: AsyncSession,
    principal: Principal,
    row_id: uuid.UUID,
    minimum: Role = Role.VIEWER,
    *,
    in_trash: bool | None = False,
    for_update: bool = False,
) -> RowAccess:
    """A row of a database, or 404 when the caller cannot open it."""
    found = await pages.find_page(session, principal, row_id)
    if found is None or found.page.kind is not PageKind.ROW or found.page.parent_id is None:
        raise not_found("Row")
    parent_kind = await session.scalar(select(Page.kind).where(Page.id == found.page.parent_id))
    if parent_kind is not PageKind.DATABASE:
        raise not_found("Row")
    permissions.ensure_role(found.access, minimum)
    _check_trash(found.page, in_trash, "row")
    stmt = select(DatabaseRow).where(DatabaseRow.id == row_id)
    if for_update:
        stmt = stmt.with_for_update()
    row = await session.scalar(stmt.execution_options(populate_existing=True))
    return RowAccess(found.page, found.access, row, principal)
