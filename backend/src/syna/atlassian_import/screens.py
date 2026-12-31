"""What the screens of an import ask: who reads each space or project, which people are who, and
the report. Read only, for who started the import (``service.get``).

A title or a name in the report is of something of the workspace, and is shown only when the
person may read that: running an import opens nothing. Of the rest there is the id it had.
"""

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Literal, get_args

from sqlalchemy import (
    CTE,
    Select,
    Subquery,
    and_,
    func,
    literal,
    null,
    or_,
    select,
    tuple_,
    union_all,
)
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.atlassian_import import model, service
from syna.atlassian_import.models import (
    AtlassianImport,
    AtlassianObject,
    AtlassianOutcome,
    OutcomeState,
    Product,
)
from syna.atlassian_import.people import Entrance, People, accounts_by_address
from syna.auth.models import User
from syna.auth.principal import Principal
from syna.comments.models import Comment, CommentThread
from syna.databases.models import Database, DatabaseRowChange
from syna.db import matches_ids
from syna.imports.models import ImportAsset
from syna.pages.models import Page, PageRevision
from syna.permissions import Role
from syna.storage.models import Attachment
from syna.workspaces import people as workspace_people
from syna.workspaces.models import Group, Project, WorkspaceMember

type PersonFilter = Literal["matched", "by_hand", "without_account", "inactive"]


# --- People -----------------------------------------------------------------


class Directory:
    """The people of a backup, as the analysis keeps them, and the accounts they have here."""

    def __init__(
        self,
        analysis: Mapping[str, Any],
        by_address: Mapping[str, uuid.UUID],
        matched: Mapping[str, Iterable[Mapping[str, Any]]],
        *,
        people_active: bool = False,
    ) -> None:
        """``matched``: of each group the admin said by hand, the members here, with ``id``,
        ``name`` and ``email``. ``people_active``: as in ``service.change``."""
        self.people: list[dict[str, Any]] = analysis["people"]
        self.unsaid = analysis.get("status_assumed", False) and not people_active
        who = self._who(analysis, by_address, matched, unsaid=self.unsaid)
        # Whom each one is by address: with nobody saying that they could still log in, they are
        # known and do not come in.
        said = self._who(analysis, by_address, {}, unsaid=False) if self.unsaid else who
        self.known_as = {
            key: account for key in said.known if (account := said.account(key)) is not None
        }
        self.groups, self.entering = who.groups, who.entering
        self.accounts: dict[str, uuid.UUID] = {
            key: account for key in who.everybody() if (account := who.account(key)) is not None
        }
        # Members the source does not name, who read because of the group they are in here.
        named = {one["email"]: one["name"] for members in matched.values() for one in members}
        self.added = [
            {"id": key, "name": named[email], "username": email}
            for key, email in who.added().items()
        ]

    def _who(
        self,
        analysis: Mapping[str, Any],
        by_address: Mapping[str, uuid.UUID],
        matched: Mapping[str, Iterable[Mapping[str, Any]]],
        *,
        unsaid: bool,
    ) -> People:
        """By the same rules as in the run, from what the analysis kept."""
        return People(
            (
                model.Person(one["id"], one["username"], one["name"], one["email"], one["active"])
                for one in self.people
            ),
            (
                model.Group(one["name"], frozenset(one["people"]), one["known"])
                for one in analysis["groups"]
            ),
            by_address,
            {},
            {
                name: {one["email"]: one["id"] for one in members}
                for name, members in matched.items()
            },
            Entrance.read(analysis.get("entrance")),
            barred=[one["id"] for one in self.people if one.get("barred")],
            unsaid=unsaid,
        )

    @classmethod
    async def of(cls, session: AsyncSession, row: AtlassianImport) -> "Directory":
        assert row.analysis is not None
        by_address = await accounts_by_address(session, row.workspace_id)
        chosen = {name: uuid.UUID(id) for name, id in row.choices.get("groups", {}).items()}
        members = await service.members_of_groups(session, set(chosen.values()))
        everybody = {id for ids in members.values() for id in ids if id in by_address.values()}
        users = {
            one.id: {"id": one.id, "name": one.name, "email": one.email}
            for one in await session.execute(
                select(User.id, User.name, User.email).where(User.id.in_(everybody))
            )
        }
        return cls(
            row.analysis,
            by_address,
            {
                name: [users[id] for id in members[group_id] if id in users]
                for name, group_id in chosen.items()
            },
            people_active=row.choices.get("people_active", False),
        )

    def untold(self, viewers: Mapping[str, Any]) -> bool:
        """Whether nobody said yet who reads it: a group matched by hand says it, and that the
        people it names could still log in."""
        return viewers["untold"] and not (
            any(one in self.groups for one in viewers["groups"])
            or bool(viewers["people"] and not self.unsaid)
        )

    def readers(self, viewers: Mapping[str, Any]) -> set[str]:
        """The keys of who reads a space or a project, of those who could come in at all."""
        if viewers["everyone"]:
            return set(self.entering)
        keys = set(viewers["people"]).union(
            *(self.groups.get(group, ()) for group in viewers["groups"])
        )
        return keys & self.entering


def readers_count(
    directory: Directory, viewers: Mapping[str, Any], members: "Members", level_rank: int
) -> dict[str, int]:
    keys = directory.readers(viewers)
    here = {directory.accounts[key] for key in keys if key in directory.accounts}
    return {
        "total": len(keys),
        "with_account": len(here),
        "without_account": len(keys) - len(here),
        "below_level": sum(members.below(user_id, level_rank) for user_id in here),
        "some": viewers.get("some", 0),
    }


def _found(q: str | None, *words: str | None) -> bool:
    return not q or any(q.casefold() in word.casefold() for word in words if word)


def unsaid_people(row: AtlassianImport, directory: Directory) -> dict[str, Any] | None:
    """The people of a backup that does not say who had left; None of one that does."""
    if not service.unsaid(row):
        return None
    return {
        "total": len(directory.people),
        "with_account": len(directory.known_as),
        "active": not directory.unsaid,
    }


def people_counts(directory: Directory, chosen: Mapping[str, str]) -> dict[str, int]:
    def count(only: PersonFilter | None) -> int:
        return len(people(directory, chosen, q=None, only=only))

    return {"total": count(None), **{one: count(one) for one in get_args(PersonFilter.__value__)}}


def people(
    directory: Directory, chosen: Mapping[str, str], *, q: str | None, only: PersonFilter | None
) -> list[dict[str, Any]]:
    """The people of the backup, each with the member they are matched to."""
    found = []
    for person in directory.people:
        user_id = chosen.get(person["id"])
        active = person["active"] if directory.unsaid else person["id"] in directory.entering
        account = directory.known_as.get(person["id"])
        by = None
        if user_id is not None:
            by = "address" if account is not None and str(account) == user_id else "hand"
        keep = {
            None: True,
            "matched": user_id is not None,
            "by_hand": by == "hand",
            "without_account": user_id is None and active,
            "inactive": not active,
        }[only]
        if keep and _found(q, person["name"], person["username"], person["email"]):
            found.append({**person, "active": active, "user_id": user_id, "matched_by": by})
    return sorted(found, key=lambda one: (one["name"].casefold(), one["id"]))


def readers(
    directory: Directory,
    viewers: Mapping[str, Any],
    members: "Members",
    level_rank: int,
    *,
    q: str | None,
) -> list[dict[str, Any]]:
    keys = directory.readers(viewers)
    found = [
        {
            "id": person["id"],
            "name": person["name"],
            "user_id": (user_id := directory.accounts.get(key)),
            "below_level": members.below(user_id, level_rank),
        }
        for person in (*directory.people, *directory.added)
        if (key := person["id"]) in keys and _found(q, person["name"], person["username"])
    ]
    return sorted(found, key=lambda one: (one["name"].casefold(), one["id"]))


async def groups(session: AsyncSession, row: AtlassianImport) -> list[dict[str, Any]]:
    """The groups the backup names without saying who is in them, with the group of here the
    admin said each one is. One that has the same name is only suggested: nothing says that it
    is the same people."""
    assert row.analysis is not None
    here = {
        one.id: one.title or one.name
        for one in await session.execute(
            select(Group.id, Group.name, Group.title)
            .where(Group.workspace_id == row.workspace_id)
            .order_by(Group.name)
        )
    }
    called: dict[str, uuid.UUID] = {}
    for id, name in here.items():
        called.setdefault(_plain(name), id)
    chosen = row.choices.get("groups", {})
    found = []
    for group in row.analysis["groups"]:
        if group["known"]:
            continue
        like = called.get(_plain(group["name"]))
        found.append(
            {
                "name": group["name"],
                "group_id": chosen.get(group["name"]),
                "suggested": {"id": like, "name": here[like]} if like is not None else None,
            }
        )
    return sorted(found, key=lambda one: one["name"].casefold())


def _plain(name: str) -> str:
    return "".join(letter for letter in name.casefold() if letter.isalnum())


@dataclass(frozen=True, slots=True)
class Members:
    """The people of the workspace, guests left out, and what each may read."""

    clearances: Mapping[uuid.UUID, int]
    # Who gets in the projects open to the whole workspace.
    everywhere: frozenset[uuid.UUID]

    @classmethod
    async def of(cls, session: AsyncSession, row: AtlassianImport) -> "Members":
        members = (
            await session.execute(
                permissions.workspace_members_with_access(row.workspace_id).add_columns(
                    WorkspaceMember.clearance_rank, WorkspaceMember.all_projects
                )
            )
        ).all()
        return cls(
            {
                one.user_id: permissions.UNLIMITED_CLEARANCE
                if one.role is Role.OWNER
                else one.clearance_rank
                for one in members
            },
            frozenset(
                one.user_id for one in members if one.all_projects or one.role.at_least(Role.ADMIN)
            ),
        )

    def below(self, user_id: uuid.UUID | None, level_rank: int) -> bool:
        return self.clearances.get(user_id, level_rank) < level_rank


def if_open(
    directory: Directory, viewers: Mapping[str, Any], members: Members, level_rank: int
) -> tuple[int, int] | None:
    """If the admin opened it to everybody, how many members would read it and, of them, how
    many the backup does not say that read it there. None when it cannot be opened: it says who
    did, and they are not everybody."""
    if not viewers["everyone"] and not directory.untold(viewers):
        return None
    there = {
        directory.accounts[key] for key in directory.readers(viewers) if key in directory.accounts
    }
    reading = {id for id in members.everywhere if not members.below(id, level_rank)}
    return len(reading), len(reading - there)


# --- Where it goes ----------------------------------------------------------


async def earlier_projects(
    session: AsyncSession, principal: Principal, row: AtlassianImport
) -> dict[str, dict[str, Any]]:
    """The project an earlier import of the same site made for each space or project, where
    this one goes on, with its name when the caller may see it."""
    visible = select(permissions.access_scope_cte(principal).c.project_id)
    found = await session.execute(
        select(
            AtlassianObject.source_id,
            Project.id,
            Project.name,
            Project.id.in_(visible).label("visible"),
            Project.trashed_at,
        )
        .join(Project, Project.id == AtlassianObject.target_id)
        .where(
            AtlassianObject.workspace_id == row.workspace_id,
            AtlassianObject.site == row.site,
            AtlassianObject.kind == "project",
            AtlassianObject.import_id.is_distinct_from(row.id),
        )
    )
    return {
        one.source_id: {
            "project_id": one.id,
            "name": one.name if one.visible else None,
            "trashed": one.trashed_at is not None,
        }
        for one in found
    }


# --- The report -------------------------------------------------------------


async def totals(session: AsyncSession, row: AtlassianImport) -> list[dict[str, Any]]:
    """The outcomes counted by kind, state and code: what the filters of the report offer."""
    found = await session.execute(
        select(
            AtlassianOutcome.kind,
            AtlassianOutcome.state,
            AtlassianOutcome.code,
            func.count().label("count"),
        )
        .where(AtlassianOutcome.import_id == row.id)
        .group_by(AtlassianOutcome.kind, AtlassianOutcome.state, AtlassianOutcome.code)
        .order_by(AtlassianOutcome.kind, AtlassianOutcome.state, AtlassianOutcome.code)
    )
    return [dict(one._mapping) for one in found]


def _on_pages(principal: Principal, scope: CTE) -> dict[str, Select]:
    """By kind, what is on a page and is not one: its id, that of the page, and a name of its
    own. A file may be kept for fewer people than its page: who may not have it is not told of
    it."""
    said = (
        select(Comment.id, CommentThread.target_id.label("page_id"), null().label("name"))
        .join(CommentThread, CommentThread.id == Comment.thread_id)
        .where(CommentThread.target_type == "page")
    )
    return {
        "comment": said,
        "issue_comment": said,
        "worklog": said,
        "version": select(PageRevision.id, PageRevision.page_id, null().label("name")),
        "change": select(
            DatabaseRowChange.id, DatabaseRowChange.row_id.label("page_id"), null().label("name")
        ),
        "attachment": select(Attachment.id, ImportAsset.page_id, Attachment.file_name.label("name"))
        .join(ImportAsset, ImportAsset.attachment_id == Attachment.id)
        .join(
            scope,
            permissions.content_visible(
                principal,
                scope,
                Attachment.project_id,
                Attachment.level_rank,
                audience_id=Attachment.audience_id,
            ),
        )
        .where(Attachment.trashed_at.is_(None)),
    }


_PLACES = frozenset({"space", "project"})
# In Jira their names are read by who administers them, and may say what they are about.
_NAMELESS = frozenset({"automation_rule", "script"})
# Of a project, and made in the database of its issues.
_OF_DATABASE = frozenset({"field", "transition"})


def _holder(row: AtlassianImport) -> str:
    """The kind of what the things of a source are on."""
    return "issue" if row.product is Product.JIRA else "page"


def _source_of(row: AtlassianImport, one: AtlassianOutcome) -> tuple[str, str] | None:
    """The kind and the id in the source of what holds it, for what has nothing of its own
    here: a field is of the database of its project; what is missing may say what it was on."""
    if one.kind in _OF_DATABASE:
        return ("database", one.place) if one.place else None
    on = (one.detail or {}).get("on")
    return (_holder(row), str(on)) if on else None


async def _held(
    session: AsyncSession,
    row: AtlassianImport,
    shown: Iterable[AtlassianOutcome],
    parts: Mapping[str, Select],
    readable: Subquery,
) -> dict[uuid.UUID, dict[str, Any]]:
    """By outcome, the page it is on and its name, when the caller may read them: one query for
    each kind, and one for what is known by the source alone."""
    held: dict[uuid.UUID, dict[str, Any]] = {}
    of_kind: dict[str, dict[uuid.UUID, uuid.UUID]] = {}
    of_source: dict[uuid.UUID, tuple[str, str]] = {}
    for one in shown:
        if one.kind in parts and one.target_id is not None:
            of_kind.setdefault(one.kind, {})[one.target_id] = one.id
        elif one.target_id is None and (source := _source_of(row, one)) is not None:
            of_source[one.id] = source
    for kind, targets in of_kind.items():
        part = parts[kind].subquery()
        found = await session.execute(
            select(part.c.id, part.c.name, readable.c.id.label("page_id"), readable.c.title)
            .join(readable, readable.c.id == part.c.page_id)
            .where(matches_ids(part.c.id, targets))
        )
        for each in found:
            held[targets[each.id]] = {
                "on_page": {"id": each.page_id, "title": each.title},
                "name": each.name,
            }
    if of_source:
        made = await session.execute(
            select(AtlassianObject.kind, AtlassianObject.source_id, readable.c.id, readable.c.title)
            .join(readable, readable.c.id == AtlassianObject.target_id)
            .where(
                AtlassianObject.workspace_id == row.workspace_id,
                AtlassianObject.site == row.site,
                tuple_(AtlassianObject.kind, AtlassianObject.source_id).in_(
                    set(of_source.values())
                ),
            )
        )
        there = {(one.kind, one.source_id): {"id": one.id, "title": one.title} for one in made}
        for outcome_id, source in of_source.items():
            if source in there:
                held[outcome_id] = {"on_page": there[source], "name": None}
    return held


async def _name_fields(
    session: AsyncSession, shown: Iterable[AtlassianOutcome], held: dict[uuid.UUID, dict[str, Any]]
) -> None:
    """The name a field has here, of the databases found readable."""
    from syna.atlassian_import.jira.columns import property_id

    fields = [one for one in shown if one.kind == "field" and one.id in held]
    if not fields:
        return
    databases = {held[one.id]["on_page"]["id"] for one in fields}
    names = {
        database_id: {one["id"]: one["name"] for one in schema if not one.get("deleted_at")}
        for database_id, schema in await session.execute(
            select(Database.id, Database.properties).where(matches_ids(Database.id, databases))
        )
    }
    for one in fields:
        known = names.get(held[one.id]["on_page"]["id"], {})
        held[one.id]["name"] = known.get(property_id(one.source_id.partition(":")[2]))


async def _names(
    session: AsyncSession,
    principal: Principal,
    scope: CTE,
    row: AtlassianImport,
    shown: Iterable[AtlassianOutcome],
) -> dict[uuid.UUID, str]:
    """By outcome, the name of a person or of a space: the one they have here, when the caller
    may know of them, and in the source for a space that did not come. Of who has no account
    there is only the id: who is who in the source is not kept once the import is confirmed."""
    people = {one.id: one.target_id for one in shown if one.kind == "person" and one.target_id}
    places = [one for one in shown if one.kind in _PLACES]
    here: dict[uuid.UUID, str] = {}
    if people:
        known = await workspace_people.limits(session, principal, row.workspace_id)
        name = workspace_people.named(known, literal(row.workspace_id))
        found = await session.execute(
            select(User.id, name).where(matches_ids(User.id, set(people.values())))
        )
        here |= {user_id: name for user_id, name in found if name is not None}
    if made := {one.target_id for one in places if one.target_id is not None}:
        projects = await session.execute(
            select(Project.id, Project.name)
            .join(scope, scope.c.project_id == Project.id)
            .where(matches_ids(Project.id, made))
        )
        here |= {one.id: one.name for one in projects}
    names = {id: here[target_id] for id, target_id in people.items() if target_id in here}
    called = {
        one["id"]: one["name"] or one["key"] for one in (row.analysis or {}).get("places", ())
    }
    for one in places:
        name = here.get(one.target_id) if one.target_id else called.get(one.source_id)
        if name:
            names[one.id] = name
    return names


async def outcomes(
    session: AsyncSession,
    principal: Principal,
    row: AtlassianImport,
    *,
    kind: str | None,
    state: OutcomeState | None,
    code: str | None,
    place: str | None,
    q: str | None,
    after: uuid.UUID | None,
    limit: int,
) -> tuple[list[dict[str, Any]], uuid.UUID | None]:
    """A page of the report, and where the next one starts."""
    scope = permissions.access_scope_cte(principal)
    readable = (
        select(Page.id, Page.title)
        .join(
            scope,
            permissions.content_visible(
                principal, scope, Page.project_id, Page.level_rank, audience_id=Page.audience_id
            ),
        )
        .where(Page.workspace_id == row.workspace_id, Page.trashed_at.is_(None))
    )
    parts = _on_pages(principal, scope)
    query = (
        select(AtlassianOutcome)
        .where(AtlassianOutcome.import_id == row.id)
        .order_by(AtlassianOutcome.id)
        .limit(limit + 1)
    )
    query = _narrowed(query, kind=kind, state=state, code=code, place=place)
    if q:
        titled = (
            readable.where(Page.title.icontains(q, autoescape=True))
            .with_only_columns(Page.id)
            .cte("titled")
        )
        ids = select(titled.c.id)
        # What is on these pages too, in one set: a report is read whole when little is found.
        wanted = parts.values() if kind is None else [parts[kind]] if kind in parts else []
        on_them = [
            part.where(part.selected_columns.page_id.in_(ids)).with_only_columns(
                part.selected_columns.id
            )
            for part in dict.fromkeys(wanted)
        ]
        sources = select(AtlassianObject.source_id).where(
            AtlassianObject.workspace_id == row.workspace_id,
            AtlassianObject.site == row.site,
            AtlassianObject.kind == _holder(row),
            AtlassianObject.target_id.in_(ids),
        )
        known = await workspace_people.seen(session, principal, row.workspace_id)
        members = (
            select(User.id)
            .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
            .where(
                WorkspaceMember.workspace_id == row.workspace_id,
                User.name.icontains(q, autoescape=True),
                workspace_people.among(User.id, known),
            )
        )
        projects = (
            select(Project.id)
            .join(scope, scope.c.project_id == Project.id)
            .where(Project.name.icontains(q, autoescape=True))
        )
        left_out = [
            one["id"]
            for one in (row.analysis or {}).get("places", ())
            if _found(q, one["name"], one["key"])
        ]
        query = query.where(
            or_(
                AtlassianOutcome.source_id.startswith(q, autoescape=True),
                AtlassianOutcome.target_id.in_(union_all(ids, *on_them, members, projects)),
                and_(
                    AtlassianOutcome.kind.in_(_PLACES),
                    AtlassianOutcome.target_id.is_(None),
                    AtlassianOutcome.source_id.in_(left_out),
                ),
                AtlassianOutcome.detail["on"].astext.in_(sources),
            )
        )
    if after is not None:
        query = query.where(AtlassianOutcome.id > after)
    found = list(await session.scalars(query))
    shown = found[:limit]
    targets = {one.target_id for one in shown if one.target_id is not None}
    titles = {
        one.id: one.title
        for one in await session.execute(readable.where(matches_ids(Page.id, targets)))
    }
    held = await _held(session, row, shown, parts, readable.subquery())
    await _name_fields(session, shown, held)
    names = await _names(session, principal, scope, row, shown)
    items = [
        {
            "kind": one.kind,
            "source_id": one.source_id,
            "place": one.place,
            "state": one.state,
            "code": one.code,
            # What it was on is told below, and only to who may read it.
            "detail": {
                key: value
                for key, value in (one.detail or {}).items()
                if key != "on" and not (key == "name" and one.kind in _NAMELESS)
            },
            "page_id": one.target_id if one.target_id in titles else None,
            "title": titles.get(one.target_id),
            **held.get(one.id, {"on_page": None, "name": names.get(one.id)}),
        }
        for one in shown
    ]
    return items, shown[-1].id if len(found) > limit else None


def _narrowed(query: Select, **wanted: Any) -> Select:
    for name, value in wanted.items():
        if value is not None:
            query = query.where(getattr(AtlassianOutcome, name) == value)
    return query


async def changed_here(session: AsyncSession, row: AtlassianImport) -> dict[str, int]:
    """Of what the import made, what somebody changed since, by kind: removing it leaves that,
    and what holds it."""
    talked = (
        select(Comment.id)
        .join(CommentThread, CommentThread.id == Comment.thread_id)
        .where(
            CommentThread.target_type == "page",
            CommentThread.target_id == Page.id,
            Comment.created_at > AtlassianObject.created_at,
        )
        .exists()
    )
    found = await session.execute(
        select(AtlassianObject.kind, func.count().label("number"))
        .join(Page, Page.id == AtlassianObject.target_id)
        .where(
            AtlassianObject.import_id == row.id,
            Page.workspace_id == row.workspace_id,
            or_(
                Page.version != AtlassianObject.mark["version"].as_integer(),
                func.round(func.extract("epoch", Page.updated_at), 5)
                != func.round(AtlassianObject.mark["at"].as_numeric(20, 6), 5),
                Page.cover_attachment_id.is_not(None),
                talked,
            ),
        )
        .group_by(AtlassianObject.kind)
    )
    return {one.kind: one.number for one in found}


__all__ = [
    "Directory",
    "Members",
    "changed_here",
    "earlier_projects",
    "groups",
    "outcomes",
    "people",
    "people_counts",
    "readers",
    "readers_count",
    "totals",
]
