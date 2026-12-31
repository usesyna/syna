"""A Jira as projects with databases: each project has one of its issues, one of its sprints,
and a page with its versions and components.

What each becomes is worked out in :mod:`.plan`, away from the database; here it is put in its
place and given its readers. An issue is a row, with a page of its own: its values, its text,
its comments, its files and its history are written together. What of it was for some of its
readers only is on a page inside, which those alone open.

Relations name rows that may not be there yet: the id of a row is known before it is written.
"""

import asyncio
import uuid
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import replace
from itertools import batched
from typing import IO, Any, ClassVar, NamedTuple

from sqlalchemy import insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.atlassian_import import common, places
from syna.atlassian_import.access import PlaceAccess, Readers
from syna.atlassian_import.jira.columns import Column, property_id
from syna.atlassian_import.jira.plan import (
    Context,
    IssuePlan,
    Jira,
    KeptPlan,
    ProjectPlan,
    around,
    bare,
    plan,
    plan_projects,
)
from syna.atlassian_import.model import Backup, Issue, JiraBackup
from syna.atlassian_import.models import AtlassianObject, Product
from syna.atlassian_import.people import address
from syna.atlassian_import.rows import FilePlan, Outcome
from syna.atlassian_import.run import Phase, Run, Source, Step, Writer
from syna.audiences.models import AudienceMember
from syna.comments.models import Comment, CommentThread
from syna.config import get_settings
from syna.databases import views
from syna.databases.models import Database, DatabaseRow, DatabaseRowChange, DatabaseView
from syna.databases.properties import (
    COMPUTED,
    MAX_OPTIONS,
    OPTION_TYPES,
    Property,
    PropertyType,
    Schema,
    clean_value,
    fits,
)
from syna.db import SessionLocal, matches_ids
from syna.errors import ApiError
from syna.pages import brought_in
from syna.pages.models import Page, PageKind
from syna.pages.service import lock_tree
from syna.workspaces.models import Project

# Issues written in one transaction.
ISSUE_BATCH = 200
_PAGES = ("database", "sprint", "issue", "kept_comments", "extra_page")
# What of an issue is said by the kinds of its outcomes, and where it is here.
_ELEMENTS: dict[str, Any] = {
    "issue_comment": Comment,
    "worklog": Comment,
    "attachment": common.Attachment,
    "change": DatabaseRowChange,
}


class _Prepared(NamedTuple):
    plans: list[IssuePlan]
    # The issues an earlier import brought in.
    there: set[str]
    stored: common.Stored


def _jira(backup: Backup, given: tuple[Context, Mapping[str, ProjectPlan]]) -> Jira:
    context, plans = given
    return Jira(backup, context, plans)  # type: ignore[arg-type]


def _plan(source: Source, issue: Issue) -> IssuePlan:
    return plan(source.once(_jira), issue)


class JiraWriter(Writer):
    product: ClassVar[Product] = Product.JIRA
    # A page takes with it what is on it; the rest is then only forgotten.
    undo_order: ClassVar[tuple[str, ...]] = (
        "kept_comments",
        "issue",
        "issue_key",
        "sprint",
        "database",
        "extra_page",
        "attachment",
        "audience",
        "project",
    )

    def survey(self, backup: Backup) -> dict[str, Any]:
        return survey(backup)  # type: ignore[arg-type]

    async def prepare(self, session: AsyncSession, run: Run) -> None:
        known = run.people.known
        accounts = {key: run.people.account(key) for key in known}
        authors = {key: run.people.author(key).user_id for key in known}
        earlier = await session.scalars(
            select(AtlassianObject.source_id)
            .join(Project, Project.id == AtlassianObject.target_id)
            .where(
                AtlassianObject.workspace_id == run.workspace_id,
                AtlassianObject.site == run.site,
                AtlassianObject.kind == "project",
                # Not those of this run: started again, it has to find what it found before.
                AtlassianObject.import_id != run.id,
                Project.trashed_at.is_(None),
            )
        )
        pages = await session.execute(
            select(
                AtlassianObject.site, AtlassianObject.source_id, AtlassianObject.target_id
            ).where(
                AtlassianObject.workspace_id == run.workspace_id, AtlassianObject.kind == "page"
            )
        )
        context = Context(
            workspace_id=run.workspace_id,
            site=run.site,
            levels={key: target["level_rank"] for key, target in run.targets.items()},
            by_address={
                email: account
                for key, account in accounts.items()
                if account is not None and (email := address(known[key].email)) is not None
            },
            authors={key: author for key, author in authors.items() if author is not None},
            max_file_bytes=get_settings().atlassian_import_max_attachment_mb * 2**20,
            language=run.language,
            opened=frozenset(key for key, target in run.targets.items() if target.get("open")),
            groups=run.groups,
            earlier=frozenset(earlier),
            pages={(row.site, row.source_id): row.target_id for row in pages},
        )
        # Nothing is held open in the database while every issue is read.
        await session.commit()
        plans = await asyncio.to_thread(plan_projects, run.backup, context)
        run.give((context, plans))

    def phases(self, run: Run) -> Sequence[Phase]:
        work = _Work(run)
        return (
            Phase("around", work.around, work.say, size=1000),
            Phase("places", work.projects, work.make_place, size=1),
            Phase("databases", work.coming, work.make_databases, place=_itself, size=1),
            Phase("told", work.told, work.say_of, place=lambda one: one[0], size=1000),
            Phase(
                "issues",
                work.issues,
                work.write_issues,
                prepare=work.prepare_issues,
                place=lambda issue: work.place(issue.project_id),
                size=ISSUE_BATCH,
            ),
            Phase(
                "open",
                work.coming,
                work.open_place,
                prepare=work.find_bytes,
                place=_itself,
                size=1,
            ),
        )

    async def undo(
        self, session: AsyncSession, kind: str, objects: list[AtlassianObject]
    ) -> set[uuid.UUID]:
        if kind in ("issue", "sprint", "database"):
            return await _undo_rows(session, kind, objects)
        if kind == "kept_comments":
            return await common.undo_pages(session, objects)
        if kind == "issue_key":
            ids = {one.target_id for one in objects}
            left = set(await session.scalars(select(Page.id).where(matches_ids(Page.id, ids))))
            return {one.id for one in objects if one.target_id in left}
        return await common.UNDO[kind](session, objects)


def _itself(project_id: str) -> str:
    return project_id


async def _undo_rows(
    session: AsyncSession, kind: str, objects: list[AtlassianObject]
) -> set[uuid.UUID]:
    """As :func:`common.undo_pages`, and a row whose values somebody changed stays too, as a
    database whose properties were."""
    model, version = (
        (Database, Database.schema_version)
        if kind == "database"
        else (
            DatabaseRow,
            DatabaseRow.version,
        )
    )
    ids = {one.target_id: one for one in objects}
    found = await session.execute(
        select(model.id, version)
        .where(matches_ids(model.id, ids))
        .order_by(model.id)
        .with_for_update()
    )
    changed = {id for id, now in found if now != (ids[id].mark or {}).get("row")}
    kept = await common.undo_pages(
        session, [one for one in objects if one.target_id not in changed]
    )
    return kept | {ids[id].id for id in changed}


# --- What is in it ----------------------------------------------------------


def survey(backup: JiraBackup) -> dict[str, Any]:
    """The projects, with what is in each and who browses it, as the source names them."""
    # Any workspace says who reads what in the source.
    jira = Jira(backup, Context(uuid.UUID(int=0), "", levels={}))
    found = []
    kinds = ("issue", "issue_comment", "worklog", "attachment")
    total = dict.fromkeys(kinds, 0)
    for project in jira.projects.values():
        access = jira.access(project.id)
        counts = dict.fromkeys(kinds, 0)
        restricted = nobody = file_bytes = 0
        reading: set[Readers] = set()
        for issue in backup.issues(project.id):
            counts["issue"] += 1
            counts["issue_comment"] += sum(1 for _ in backup.comments(issue.id))
            counts["worklog"] += sum(1 for _ in backup.worklogs(issue.id))
            for file in backup.attachments(issue.id):
                counts["attachment"] += 1
                file_bytes += (file.size or 0) if file.present else 0
            restricted += issue.security_level_id is not None
            readers = access.readers(issue)
            nobody += not jira.anybody(readers)
            reading.add(readers)
        for kind, count in counts.items():
            total[kind] += count
        browse = access.browse.always
        # Who reads only some issues: those they asked for, have in charge or are named in.
        some = set().union(*(one.keys for one in reading)) - browse.keys
        found.append(
            {
                "id": project.id,
                "key": project.key,
                "name": project.name,
                "personal": False,
                "archived": project.archived,
                "elements": counts["issue"],
                "counts": counts,
                "restricted": restricted,
                # Issues nobody could open here, which are left out.
                "nobody": nobody,
                # What its files take in the storage.
                "file_bytes": file_bytes,
                "viewers": {
                    **jira.viewers(project.id),
                    "some": 0 if browse.everyone else len(some),
                },
            }
        )
    return {"places": found, "counts": {"project": len(found), **total}}


# --- The run ----------------------------------------------------------------


class _Holder(NamedTuple):
    """The database of the issues as it is now."""

    schema: Schema
    level_rank: int
    # Who reads it, when it is for some people: their accounts.
    readers: set[uuid.UUID] | None
    # Made by an earlier import: people may have changed it.
    earlier: bool


class _Work:
    def __init__(self, run: Run) -> None:
        self.run = run
        self.backup: JiraBackup = run.backup  # type: ignore[assignment]
        self.jira = run.once(_jira)

    # What is of no project that comes.

    def around(self) -> Iterator[Outcome]:
        for person in self.run.people.known.values():
            yield common.person_outcome(self.run, person)
        for group in self.backup.groups():
            yield common.group_outcome(self.run, group)
        yield from around(self.jira)

    async def say(self, step: Step, batch: list[Outcome], _: Any) -> None:
        common.say(step, batch)

    # The projects.

    def projects(self) -> Iterator[str]:
        chosen = (key for key in self.run.targets if key in self.jira.plans)
        return iter(sorted(chosen, key=lambda key: (len(key), key)))

    def coming(self) -> Iterator[str]:
        return (project_id for project_id in self.projects() if self.place(project_id) is not None)

    def place(self, project_id: str) -> str | None:
        """The place of a step on this project: none for one of nobody, which is not made."""
        return project_id if self.jira.plans[project_id].comes else None

    def access(self, project_id: str) -> PlaceAccess:
        return self.jira.plans[project_id].access

    async def make_place(self, step: Step, batch: list[str], _: Any) -> None:
        for project_id in batch:
            step.place = project_id
            if self.place(project_id) is None:
                untold = self.jira.access(project_id).untold
                step.missing("project", project_id, "access.untold" if untold else "access.nobody")
            else:
                await places.make(step, project_id, self.access(project_id))

    def told(self) -> Iterator[tuple[str, Outcome]]:
        for project_id in self.coming():
            for one in self.jira.plans[project_id].outcomes:
                yield project_id, one

    async def say_of(self, step: Step, batch: list[tuple[str, Outcome]], _: Any) -> None:
        common.say(step, [one for _, one in batch])

    # The databases.

    async def make_databases(self, step: Step, batch: list[str], _: Any) -> None:
        for project_id in batch:
            await self._databases(step, project_id)

    async def _databases(self, step: Step, project_id: str) -> None:
        run, jira = self.run, self.jira
        project, planned = jira.projects[project_id], jira.plans[project_id]
        whole = jira.kept_place(project_id)
        kept = [replace(whole, readers=one.readers) for one in planned.sprints]
        audiences = await places.audiences(step, self.access(project_id), [whole, *kept])
        at = self.backup.created_at or step.now
        spot = {
            "parent_id": None,
            "level_rank": run.targets[project_id]["level_rank"],
            "audience_id": audiences[whole.readers],
        }
        await self._database(
            step,
            project_id,
            bare(uuid.UUID(int=0), f"{jira.word('issues')} {project.key}", at),
            {**spot, "position": 0},
            planned.columns,
            planned.next_number,
        )
        if planned.releases:
            await self._extra(
                step, f"{project_id}:releases", planned.releases, {**spot, "position": 2}
            )
        if not planned.sprints:
            return
        name = f"{project_id}:sprints"
        await self._database(
            step,
            name,
            bare(uuid.UUID(int=0), f"{jira.word('sprints')} {project.key}", at),
            {**spot, "position": 1},
            planned.sprint_columns,
            len(planned.sprints) + 1,
        )
        await self._write_sprints(step, name, planned, audiences)

    async def _extra(
        self, step: Step, source_id: str, row: dict[str, Any], spot: dict[str, Any]
    ) -> None:
        if await self._found(step.session, [row["id"]]):
            return
        await self._insert(step, [{**row, **spot, "kind": PageKind.DOC}])
        step.made("extra_page", source_id, mark=common.mark(row))

    async def _found(self, session: AsyncSession, ids: Collection[uuid.UUID]) -> set[uuid.UUID]:
        return set(await session.scalars(select(Page.id).where(matches_ids(Page.id, ids))))

    async def _insert(self, step: Step, rows: list[dict[str, Any]]) -> None:
        """Pages of any kind, in the project of the step. Their level and their readers are
        worked out by who calls it, never wider than those of what holds them."""
        assert step.place is not None
        run = self.run
        await step.session.execute(
            insert(Page),
            [
                {
                    "workspace_id": run.workspace_id,
                    "project_id": run.project_id(step.place),
                    "updated_level_rank": row["level_rank"] if row["updated_by_id"] else None,
                    **row,
                }
                for row in rows
            ],
        )

    async def _database(
        self,
        step: Step,
        source_id: str,
        row: dict[str, Any],
        spot: dict[str, Any],
        columns: list[Column],
        next_number: int,
    ) -> None:
        run, session = self.run, step.session
        id = run.id_of("database", source_id)
        await lock_tree(session, run.project_id(step.place or ""))
        there = await session.get(Database, id, with_for_update=True)
        if there is not None:
            _complete(there, columns)
            there.next_number = max(there.next_number, next_number)
            await session.flush()
            return
        row = {**row, **spot, "id": id, "kind": PageKind.DATABASE}
        await self._insert(step, [row])
        await session.execute(
            insert(Database),
            [
                {
                    "id": id,
                    "properties": [one.property().dump() for one in columns],
                    "next_number": next_number,
                }
            ],
        )
        planned = self.jira.plans.get(source_id)
        shown = planned.views if planned is not None else []
        first = {"name": self.jira.word("sprints"), "layout": "table", "config": {}}
        rows = [
            {"name": one.name, "layout": one.layout, "config": one.config} for one in shown
        ] or [first]
        await session.execute(
            insert(DatabaseView),
            [
                {
                    **one,
                    "id": uuid.uuid5(id, f"view:{position}"),
                    "database_id": id,
                    "position": position,
                    "config": {**views.default_config(), **one["config"]},
                }
                for position, one in enumerate(rows)
            ],
        )
        step.made("database", source_id, mark={**common.mark(row), "row": 0})

    async def _write_sprints(
        self,
        step: Step,
        database: str,
        planned: ProjectPlan,
        audiences: Mapping[Readers, uuid.UUID | None],
    ) -> None:
        holder = await self._holder(step, database)
        there = await self._found(step.session, [one.row_id for one in planned.sprints])
        new = [one for one in planned.sprints if one.row_id not in there]
        if holder is None or not new:
            return
        pages, rows = [], []
        for one in new:
            audience_id = audiences[one.readers]
            if not self._inside(holder, one.readers, audience_id):
                step.missing("sprint", one.source_id.partition(":")[2], "access.nobody")
                continue
            pages.append(
                {
                    **one.page,
                    "kind": PageKind.ROW,
                    "parent_id": self.run.id_of("database", database),
                    "position": one.number,
                    "level_rank": holder.level_rank,
                    "audience_id": audience_id,
                }
            )
            values, _ = _fitting(holder, one.values)
            rows.append(
                {
                    "id": one.row_id,
                    "values": values,
                    "position": float(one.number),
                    "number": one.number,
                }
            )
            step.made("sprint", one.source_id, mark={**common.mark(one.page), "row": 0})
        if pages:
            await self._insert(step, pages)
            await step.session.execute(insert(DatabaseRow), rows)

    async def _holder(self, step: Step, source_id: str) -> _Holder | None:
        """The database where rows go; None when somebody took it elsewhere, or to the trash."""
        id = self.run.id_of("database", source_id)
        assert step.place is not None
        found = (
            await step.session.execute(
                select(
                    Database.properties,
                    Page.level_rank,
                    Page.audience_id,
                    AtlassianObject.import_id,
                )
                .join(Page, Page.id == Database.id)
                .outerjoin(AtlassianObject, AtlassianObject.id == id)
                .where(
                    Database.id == id,
                    Page.project_id == self.run.project_id(step.place),
                    Page.trashed_at.is_(None),
                )
                .with_for_update(of=Database, key_share=True)
            )
        ).one_or_none()
        if found is None:
            return None
        readers = None
        if found.audience_id is not None:
            members = select(AudienceMember.user_id).where(
                AudienceMember.audience_id == found.audience_id
            )
            readers = set(await step.session.scalars(members))
        return _Holder(
            Schema(found.properties), found.level_rank, readers, found.import_id != self.run.id
        )

    def _inside(self, holder: _Holder, readers: Readers, audience_id: uuid.UUID | None) -> bool:
        """Whether who reads a row reads its database too: an earlier import, or people here
        since, may have said otherwise."""
        if holder.readers is None:
            return True
        return audience_id is not None and self.run.people.accounts(readers) <= holder.readers

    # The issues.

    def issues(self) -> Iterator[Issue]:
        for project_id in self.projects():
            yield from self.backup.issues(project_id)

    async def prepare_issues(self, batch: list[Issue]) -> _Prepared:
        ids = {self.run.id_of("issue", issue.id): issue.id for issue in batch}
        async with SessionLocal() as session:
            there = {ids[id] for id in await self._found(session, ids)}
        plans = await self.run.read(_plan, batch)
        files = [file for one in plans if one.issue_id not in there for file in one.files]
        return _Prepared(plans, there, await common.store(self.run, files, self._bytes))

    def _bytes(self, file: FilePlan) -> IO[bytes]:
        return self.backup.open_attachment(file.attachment_id)

    async def write_issues(self, step: Step, batch: list[Issue], prepared: _Prepared) -> None:
        if step.place is None:
            for issue, one in zip(batch, prepared.plans, strict=True):
                step.place = issue.project_id
                common.say(step, one.outcomes)
            return
        assert step.place is not None
        await lock_tree(step.session, self.run.project_id(step.place))
        holder = await self._holder(step, step.place)
        new = []
        for issue, one in zip(batch, prepared.plans, strict=True):
            if one.issue_id in prepared.there:
                await self._is_here(step, one)
            elif one.page and holder is None:
                common.say(step, _all_missing(one.outcomes, "project.database_gone"))
            else:
                common.say(step, one.outcomes)
                if one.page:
                    new.append((issue, one))
        if new and holder is not None:
            await self._write(step, step.place, holder, new, prepared.stored)

    async def _write(
        self,
        step: Step,
        project_id: str,
        holder: _Holder,
        new: list[tuple[Issue, IssuePlan]],
        stored: common.Stored,
    ) -> None:
        run, session, jira = self.run, step.session, self.jira
        kept = {issue.id: jira.kept(project_id, issue) for issue, _ in new}
        inner = {
            page.source_id: jira.kept(project_id, issue, page.holder)
            for issue, one in new
            for page in one.kept
        }
        audiences = await places.audiences(
            step, self.access(project_id), [*kept.values(), *inner.values()]
        )
        taken = await self._taken(session, project_id, holder, [one for _, one in new])
        pages, insides, rows, files, threads, comments, changes = [], [], [], [], [], [], []
        for issue, one in new:
            readers = kept[issue.id].readers
            audience_id = audiences[readers]
            if not self._inside(holder, readers, audience_id):
                common.say(step, _all_missing(one.outcomes, "issue.readers_changed"))
                continue
            lost = {str(file.id) for file in one.files if stored.get(file.id) is None}
            values, left = _fitting(holder, _without(one.values, lost))
            place = {"level_rank": holder.level_rank, "audience_id": audience_id}
            pages.append(
                {
                    **one.page,
                    **place,
                    "kind": PageKind.ROW,
                    "parent_id": run.id_of("database", project_id),
                    "position": int(one.position),
                }
            )
            rows.append(
                {
                    "id": one.page["id"],
                    "values": values,
                    "position": one.position,
                    "number": one.number,
                }
            )
            files += [
                common.Placed(file, one.page["id"], holder.level_rank, audience_id, issue.id)
                for file in one.files
            ]
            insides += [
                self._kept_page(step, page, one, holder, audiences[inner[page.source_id].readers])
                for page in one.kept
            ]
            threads += one.threads
            comments += one.comments
            changes += one.changes
            step.made("issue", issue.id, mark={**common.mark(one.page), "row": 0})
            for page in one.kept:
                step.made("kept_comments", page.source_id, mark=common.mark(page.page))
            for key in one.keys:
                step.made("issue_key", key, one.page["id"])
            if one.number in taken:
                step.changed("issue", issue.id, "issue.number_taken", one.page["id"])
            elif left:
                step.changed(
                    "issue", issue.id, "issue.value_left_out", one.page["id"], {"fields": left}
                )
        if not pages:
            return
        await self._insert(step, pages)
        await session.execute(insert(DatabaseRow), rows)
        if insides:
            await self._insert(step, insides)
        await common.write_files(step, files, stored)
        if threads:
            of = {"workspace_id": run.workspace_id}
            await session.execute(insert(CommentThread), [{**of, **one} for one in threads])
            await session.execute(insert(Comment), comments)
        if changes:
            await session.execute(insert(DatabaseRowChange), changes)

    def _kept_page(
        self,
        step: Step,
        page: KeptPlan,
        one: IssuePlan,
        holder: _Holder,
        audience_id: uuid.UUID | None,
    ) -> dict[str, Any]:
        # Those it is for are always fewer than who reads the issue: they have an audience.
        assert audience_id is not None
        return {
            **page.page,
            "kind": PageKind.DOC,
            "parent_id": one.page["id"],
            "position": 0,
            "level_rank": holder.level_rank,
            "audience_id": audience_id,
        }

    async def _taken(
        self, session: AsyncSession, project_id: str, holder: _Holder, new: list[IssuePlan]
    ) -> set[int]:
        """The numbers a row made here has already: both keep it, and that is said."""
        if not holder.earlier:
            return set()
        numbers = select(DatabaseRow.number).where(
            DatabaseRow.database_id == self.run.id_of("database", project_id),
            DatabaseRow.number.in_([one.number for one in new]),
        )
        return {number for number in await session.scalars(numbers) if number is not None}

    async def _is_here(self, step: Step, one: IssuePlan) -> None:
        """An issue an earlier import brought in is left as it is: somebody may have changed it
        here. What the source has now that is not here is said."""
        code, behind, said = "issue.already_here", False, []
        found: set[uuid.UUID] = set()
        for kind, model in _ELEMENTS.items():
            ids = {
                self.run.id_of(kind, item.source_id) for item in one.outcomes if item.kind == kind
            }
            if kind == "attachment":
                ids = {file.id for file in one.files}
            if ids:
                there = select(model.id).where(matches_ids(model.id, ids))
                found |= set(await step.session.scalars(there))
        for item in one.outcomes:
            if item.kind in _ELEMENTS and not item.missing and item.target_id not in found:
                behind = True
                item = Outcome(item.kind, item.source_id, code, missing=True)
            if item.kind != "issue":
                said.append(item)
        for file in one.files:
            here = file.id in found
            behind |= not here
            said.append(
                Outcome("attachment", file.source_id, None if here else code, not here, file.id)
            )
        common.say(step, said)
        page_id = self.run.id_of("issue", one.issue_id)
        if behind:
            step.changed("issue", one.issue_id, code, page_id)
        else:
            step.same("issue", one.issue_id, page_id)

    # The end.

    async def find_bytes(self, batch: list[str]) -> None:
        """Store again the files of a project that lost their bytes."""
        for project_id in batch:
            lost = await common.without_bytes(self.run, project_id)
            if not lost:
                continue
            async with SessionLocal() as session:
                sources = await session.scalars(
                    select(AtlassianObject.source_id).where(
                        AtlassianObject.import_id == self.run.id,
                        AtlassianObject.kind == "issue",
                        matches_ids(AtlassianObject.target_id, set(lost.values())),
                    )
                )
                ids = set(sources)
            issues = (one for one in self.backup.issues(project_id) if one.id in ids)
            for some in batched(issues, ISSUE_BATCH):
                plans = await self.run.read(_plan, list(some))
                files = [file for one in plans for file in one.files if file.id in lost]
                await common.store(self.run, files, self._bytes)

    async def open_place(self, step: Step, batch: list[str], _: Any) -> None:
        for project_id in batch:
            await self._open(step, project_id)

    async def _open(self, step: Step, place: str) -> None:
        run, session, project = self.run, step.session, self.jira.projects[place]
        project_id, target = run.project_id(place), run.targets[place]
        mine = select(AtlassianObject.target_id).where(
            AtlassianObject.import_id == run.id, AtlassianObject.kind.in_(_PAGES)
        )
        await brought_in.mark_all(session, project_id, mine)
        if target["created"]:
            await session.execute(
                update(Project)
                .where(Project.id == project_id)
                .values(home_page_id=run.id_of("database", place))
            )
        told = await places.let_in(step, self.access(place))
        if target["created"] and project.archived:
            # Last: nobody is let in a project that is archived.
            await session.execute(
                update(Project).where(Project.id == project_id).values(archived_at=step.now)
            )
        detail = {key: count for key, count in told.items() if count}
        code = None
        if target["created"] and places.is_open(target, self.access(place)):
            code = "project.opened_by_admin"
        elif not target["created"]:
            code = "project.already_here"
        elif self.jira.access(place).public:
            code = "project.was_public"
        elif told.get("below_level"):
            code = "project.level_hides_it"
        common.say(step, [Outcome("project", place, code, target_id=project_id, detail=detail)])


# --- Pieces -----------------------------------------------------------------


def _all_missing(outcomes: Iterable[Outcome], code: str) -> list[Outcome]:
    return [
        one if one.missing else Outcome(one.kind, one.source_id, code, missing=True)
        for one in outcomes
    ]


def _without(values: dict[str, Any], files: set[str]) -> dict[str, Any]:
    """The values without the files the backup could not give."""
    key = property_id("attachments")
    if not files or key not in values:
        return values
    left = [id for id in values[key] if id not in files]
    return {**values, key: left} if left else {k: v for k, v in values.items() if k != key}


def _fitting(holder: _Holder, values: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """The values as the database takes them now, and the names of the properties of those it
    does not: people may have changed them since an earlier import."""
    if not holder.earlier:
        return values, []
    found, left = {}, []
    for key, value in values.items():
        prop = holder.schema.get(key)
        try:
            if prop is None or not fits(prop, value):
                raise ValueError
            found[key] = clean_value(prop, value, stored=True)
        except (ApiError, ValueError):
            left.append(prop.name if prop is not None else key)
    return found, left[:20]


def _complete(database: Database, columns: Iterable[Column]) -> None:
    """Add to a database of an earlier import the properties and the options that are new: what
    people changed in it stays as they want it."""
    schema = Schema(database.properties)
    known = {prop.id: prop for prop in schema.all}
    names = {prop.name.casefold() for prop in schema.active}
    changed = False
    for column in columns:
        prop = known.get(column.id)
        if prop is None:
            new = column.property()
            if new.name.casefold() in names:
                continue
            if new.type is PropertyType.STATUS or new.type in COMPUTED:
                continue
            schema.all.append(new)
            names.add(new.name.casefold())
            changed = True
        elif prop.type is column.type and prop.type in OPTION_TYPES:
            changed |= _more_options(prop, column)
    if changed:
        database.properties = schema.dump()
        database.schema_version += 1


def _more_options(prop: Property, column: Column) -> bool:
    ids = {option["id"] for option in prop.options}
    names = {option["name"].casefold() for option in prop.options}
    new = [
        option
        for option in column.config["options"]
        if option["id"] not in ids and option["name"].casefold() not in names
    ][: MAX_OPTIONS - len(ids)]
    if new:
        prop.config = {**prop.config, "options": [*prop.options, *new]}
    return bool(new)


__all__ = ["JiraWriter"]
