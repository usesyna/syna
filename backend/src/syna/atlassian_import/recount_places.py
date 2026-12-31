"""What an import makes around the elements of a space or a project, and is no element by itself:
the name of the project, the fields of its issues with their options, its boards and sprints,
its templates and the pages others hang from.

Of all this the source has no list of words to count again: it is compared with what the
import would write today from the same backup (``as_written``). Only for a project the import
made: one that was here before is as its people want it.
"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.atlassian_import import recount_traits
from syna.atlassian_import.access import EVERYONE, PlaceAccess
from syna.atlassian_import.confluence import plan as confluence_plan
from syna.atlassian_import.jira import plan as jira_plan
from syna.atlassian_import.jira.access import ADMINISTER, EDIT
from syna.atlassian_import.models import AtlassianImport, AtlassianObject, AtlassianReader
from syna.atlassian_import.people import People
from syna.atlassian_import.places import role_of
from syna.comments.models import Comment, CommentThread
from syna.databases import views
from syna.databases.models import Database, DatabaseRow, DatabaseRowChange, DatabaseView
from syna.db import matches_ids
from syna.pages.models import Page, PageRevision
from syna.storage.models import Attachment
from syna.templates.models import PageTemplate as SavedTemplate
from syna.workspaces.models import Project

# What the import makes in a project besides the elements.
_AROUND = (
    "extra_page", "template", "database", "sprint", "kept_comments", "report", "report_row",
)  # fmt: skip


@dataclass(slots=True)
class Made:
    """What there is around, by the name of its code (``now.<name>``) and then by id."""

    archived: bool = False
    # What each person may do there, by the address they are awaited with.
    roles: dict[str, str] = field(default_factory=dict)
    home: uuid.UUID | None = None
    pages: dict[str, dict[uuid.UUID, Any]] = field(default_factory=dict)
    # Of a page with values, those.
    values: dict[uuid.UUID, Any] = field(default_factory=dict)
    # Of each database, its properties.
    fields: dict[uuid.UUID, list[Any]] = field(default_factory=dict)
    views: dict[uuid.UUID, Any] = field(default_factory=dict)


def _page(row: Mapping[str, Any]) -> tuple[str, str]:
    return row["title"], recount_traits.digest(recount_traits.read(row["state"])[1])


def _roles(people: People, access: PlaceAccess) -> dict[str, str]:
    return {
        email: role_of(access, key).value
        for key in people.everybody()
        if (email := people.address(key)) is not None
    }


def of_space(wiki: confluence_plan.Wiki, place: str) -> Made:
    space, id_of = wiki.spaces[place], wiki.context.id_of
    made = Made(space.archived, _roles(wiki.people, wiki.access(place)))
    if space.home_page_id is not None:
        made.home = id_of("page", space.home_page_id)
    extra = {}
    for name in ("blog", "templates"):
        id = id_of("extra_page", f"{place}:{name}")
        extra[id] = _page(confluence_plan.plan_extra(wiki, id, name))
    templates = {}
    for one in wiki.backup.templates():
        # One of the whole site is in one of the spaces: in each it would be the same.
        if one.space_id in (None, place):
            row, _ = confluence_plan.plan_template(wiki, place, one)
            templates[row["id"]] = _page(row)
    made.pages = {"extra": extra, "templates": templates}
    return made


def of_project(jira: jira_plan.Jira, place: str) -> Made:
    planned, project, id_of = jira.plans[place], jira.projects[place], jira.context.id_of
    issues, sprints = id_of("database", place), id_of("database", f"{place}:sprints")
    access = jira.access(place)
    may = [access.granted(permission).always for permission in (EDIT, ADMINISTER)]
    made = Made(project.archived, _roles(jira.people, PlaceAccess(EVERYONE, *may)), issues)
    made.fields = {
        issues: [one.property().dump() for one in planned.columns],
        sprints: [one.property().dump() for one in planned.sprint_columns],
    }
    for position, one in enumerate(planned.views):
        config = {**views.default_config(), **one.config}
        made.views[uuid.uuid5(issues, f"view:{position}")] = _view(
            one.name, one.layout, position, config
        )
    made.pages["sprints"] = {one.row_id: _page(one.page) for one in planned.sprints}
    made.values = {one.row_id: one.values for one in planned.sprints}
    if planned.releases:
        made.pages["extra"] = {planned.releases["id"]: _page(planned.releases)}
    return made


def _view(name: str, layout: str, position: int, config: Any) -> tuple[str, str, int, str]:
    return name, str(layout), position, recount_traits.digest(config)


async def differs(
    session: AsyncSession, row: AtlassianImport, place: str, versions: list[Made]
) -> dict[str, int]:
    """What is not as the import made it, with how many of each. ``versions``: what it would
    make in each of the languages it may have written in."""
    target = row.targets[place]
    ours = set(
        await session.scalars(
            select(AtlassianObject.target_id).where(
                AtlassianObject.import_id == row.id, AtlassianObject.kind.in_(_AROUND)
            )
        )
    )
    project = await session.get(Project, uuid.UUID(target["project_id"]))
    if project is None:
        return {}
    now = await _now(session, versions, ours)
    found = min((_compared(one, now, ours) for one in versions), key=lambda one: sum(one.values()))
    if " ".join(project.name.split()) != " ".join(target["name"].split())[:120].strip():
        found["title"] = 1
    if (project.archived_at is not None) != versions[0].archived:
        found["archived"] = 1
    for reader in await session.execute(
        select(AtlassianReader.email, AtlassianReader.role).where(
            AtlassianReader.project_id == project.id, AtlassianReader.audience_id.is_(None)
        )
    ):
        if versions[0].roles.get(reader.email) != reader.role:
            found["awaited"] = found.get("awaited", 0) + 1
    home = versions[0].home
    if home is not None and project.home_page_id != home:
        there = select(Page.id).where(Page.id == home, Page.project_id == project.id)
        found["home"] = int(await session.scalar(there) is not None)
    return {name: count for name, count in found.items() if count}


@dataclass(slots=True)
class _Now:
    pages: dict[uuid.UUID, Any]
    values: dict[uuid.UUID, Any]
    fields: dict[uuid.UUID, dict[str, Any]]
    views: dict[uuid.UUID, Any]


async def _now(session: AsyncSession, versions: list[Made], ours: set[uuid.UUID]) -> _Now:
    one = versions[0]
    ids = {id for pages in one.pages.values() for id in pages} & ours
    pages = {
        page.id: _page(page._mapping)
        for page in await session.execute(
            select(Page.id, Page.title, Page.state).where(
                matches_ids(Page.id, ids), Page.trashed_at.is_(None)
            )
        )
    }
    # A template is offered from what was saved of its page.
    for saved in await session.execute(
        select(SavedTemplate.source_id, SavedTemplate.name, SavedTemplate.content).where(
            matches_ids(SavedTemplate.source_id, ids)
        )
    ):
        title, content = pages.get(saved.source_id, (None, None))
        if (saved.name, recount_traits.digest(saved.content)) != ((title or "")[:120], content):
            pages.pop(saved.source_id, None)
    values = await session.execute(
        select(DatabaseRow.id, DatabaseRow.values).where(matches_ids(DatabaseRow.id, one.values))
    )
    fields = await session.execute(
        select(Database.id, Database.properties).where(matches_ids(Database.id, one.fields))
    )
    shown = await session.execute(
        select(
            DatabaseView.id,
            DatabaseView.name,
            DatabaseView.layout,
            DatabaseView.position,
            DatabaseView.config,
        ).where(matches_ids(DatabaseView.id, one.views), DatabaseView.deleted_at.is_(None))
    )
    return _Now(
        pages,
        {row.id: row.values for row in values},
        {row.id: {prop["id"]: prop for prop in row.properties} for row in fields},
        {row.id: _view(row.name, row.layout, row.position, row.config) for row in shown},
    )


def _compared(made: Made, now: _Now, ours: set[uuid.UUID]) -> dict[str, int]:
    found = {
        name: sum(
            now.pages.get(id) != page or now.values.get(id) != made.values.get(id)
            for id, page in pages.items()
            if id in ours
        )
        for name, pages in made.pages.items()
    }
    found["fields"] = 0
    for id, properties in made.fields.items():
        if id not in ours:
            continue
        there = now.fields.get(id, {})
        found["fields"] += sum(there.get(prop["id"]) != prop for prop in properties)
        planned = [prop["id"] for prop in properties]
        if not found["fields"] and [key for key in there if key in set(planned)] != planned:
            # The same, in another order.
            found["fields"] = 1
        if made.views:
            found["views"] = sum(now.views.get(id) != view for id, view in made.views.items())
    return found


# --- What only Syna has -----------------------------------------------------


async def there_now(session: AsyncSession, row: AtlassianImport) -> dict[str, int]:
    """How many of each kind are in the projects this import made, whatever they come from."""
    projects = _projects(row)
    if not projects:
        return {}
    on_page = (Page.project_id.in_(projects), Page.trashed_at.is_(None))
    around = select(AtlassianObject.target_id).where(
        AtlassianObject.import_id == row.id, AtlassianObject.kind.in_(_AROUND)
    )
    counts = {
        "page": select(func.count(Page.id)).where(*on_page, Page.id.not_in(around)),
        "version": select(func.count(PageRevision.id))
        .join(Page, Page.id == PageRevision.page_id)
        .where(*on_page),
        "comment": select(func.count(Comment.id))
        .join(CommentThread, CommentThread.id == Comment.thread_id)
        .join(Page, Page.id == CommentThread.target_id)
        .where(*on_page, CommentThread.target_type == "page", Comment.deleted_at.is_(None)),
        "attachment": select(func.count(Attachment.id)).where(
            Attachment.project_id.in_(projects), Attachment.trashed_at.is_(None)
        ),
        "change": select(func.count(DatabaseRowChange.id))
        .join(Page, Page.id == DatabaseRowChange.row_id)
        .where(*on_page),
    }
    return {kind: await session.scalar(count) or 0 for kind, count in counts.items()}


def _projects(row: AtlassianImport) -> list[uuid.UUID]:
    return [
        uuid.UUID(target["project_id"])
        for target in row.targets.values()
        if target.get("created") and target.get("project_id") and not target.get("skipped")
    ]


__all__ = ["Made", "differs", "of_project", "of_space", "there_now"]
