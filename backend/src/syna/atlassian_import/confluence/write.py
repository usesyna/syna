"""A wiki of Confluence as projects: a space is a project, its tree of pages the same tree.

What each page becomes is worked out in :mod:`.plan`, away from the database; here it is put in
its place and given its readers. A page is written after the one it is in, with its versions,
comments and files, in one transaction with others. The posts of a space hang from a page of
their own, the newest first, and so do its templates.

Links go to pages that may not be there yet, of a space that comes later too: the id of a page
is known before it is written. What points to what is worked out by the memory once the space
is whole (``pages.brought_in.mark_all``).
"""

import functools
import uuid
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from itertools import batched
from typing import IO, Any, ClassVar, NamedTuple

from sqlalchemy import insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.atlassian_import import common, places
from syna.atlassian_import.confluence.plan import (
    Context,
    PagePlan,
    Wiki,
    bare,
    plan,
    plan_extra,
    plan_template,
)
from syna.atlassian_import.confluence.reports import ReportPlan
from syna.atlassian_import.model import Backup, ConfluenceBackup, Content, PageTemplate
from syna.atlassian_import.models import AtlassianObject, Product
from syna.atlassian_import.people import address
from syna.atlassian_import.rows import FilePlan, Outcome
from syna.atlassian_import.run import Phase, Run, Source, Step, Writer
from syna.audiences.models import AudienceMember
from syna.comments.models import Comment, CommentThread
from syna.config import get_settings
from syna.databases import views
from syna.databases.models import Database, DatabaseRow, DatabaseView, DatabaseViewLayout
from syna.db import SessionLocal, matches_ids
from syna.pages import brought_in
from syna.pages.models import Page, PageKind
from syna.templates.models import PageTemplate as SavedTemplate
from syna.workspaces.models import Project

# Pages and versions written in one transaction.
PAGE_BATCH = 150
# Where the page of the posts and that of the templates go: after what is in the space.
_LAST = {"blog": 1_000_000, "templates": 1_000_001}
# And the reports of a page, after the pages inside it.
_REPORTS = 1_000_000


@dataclass(frozen=True, slots=True)
class Item:
    """A page to write: where it is in the tree, and nothing of what it says."""

    id: str
    space_id: str
    kind: str
    parent_id: str | None
    position: int
    # Its versions: what it costs to write it.
    versions: int


class _Prepared(NamedTuple):
    # None for a page that is here already.
    plans: list[PagePlan | None]
    stored: common.Stored


def _wiki(backup: Backup, context: Context) -> Wiki:
    return Wiki(backup, context)  # type: ignore[arg-type]


@functools.cache
def _empty() -> dict[str, Any]:
    """A page with nothing in it: its place, its title and its dates are for who writes it."""
    return bare(uuid.UUID(int=0), "", {"type": "doc", "content": []}, datetime.now(UTC))


def _plan(source: Source, content_id: str) -> PagePlan:
    return plan(source.once(_wiki), content_id)


class ConfluenceWriter(Writer):
    product: ClassVar[Product] = Product.CONFLUENCE
    # The page takes with it what is on it; the rest is then only forgotten.
    undo_order: ClassVar[tuple[str, ...]] = (
        "template",
        "report_row",
        "report",
        "page",
        "extra_page",
        "version",
        "comment",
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
                # Not of this one: it has made none when it starts, and some when it goes on
                # after a stop, and a text has to be the same.
                AtlassianObject.import_id != run.id,
                Project.trashed_at.is_(None),
            )
        )
        issues = await session.execute(
            select(AtlassianObject.source_id, AtlassianObject.target_id).where(
                AtlassianObject.workspace_id == run.workspace_id,
                AtlassianObject.kind == "issue_key",
            )
        )
        run.give(
            Context(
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
                earlier=frozenset(earlier),
                groups=run.groups,
                people_active=run.choices.get("people_active", False),
                issues={row.source_id: row.target_id for row in issues},
            )
        )

    def phases(self, run: Run) -> Sequence[Phase]:
        work = _Work(run)
        return (
            Phase("around", work.around, work.write_around, size=1000),
            Phase("places", work.spaces, work.make_place, size=1),
            Phase(
                "pages",
                work.items,
                work.write_pages,
                prepare=work.prepare_pages,
                place=lambda item: work.place(item.space_id),
                size=PAGE_BATCH,
                weight=lambda item: 1 + item.versions,
                counted=True,
            ),
            Phase(
                "templates",
                work.templates,
                work.write_templates,
                place=lambda item: item[0],
                size=50,
            ),
            Phase(
                "open",
                work.opening,
                work.open_place,
                prepare=work.find_bytes,
                place=lambda space_id: space_id,
                size=1,
            ),
        )

    async def undo(
        self, session: AsyncSession, kind: str, objects: list[AtlassianObject]
    ) -> set[uuid.UUID]:
        return await common.UNDO[kind](session, objects)


# --- What is in it ----------------------------------------------------------


def survey(backup: ConfluenceBackup) -> dict[str, Any]:
    """The spaces, with what is in each and who reads it, as the source names them."""
    spaces = list(backup.spaces())
    # Any workspace says who reads what in the source.
    context = Context(uuid.UUID(int=0), "", levels={space.id: 0 for space in spaces})
    wiki = Wiki(backup, context)
    # As it would be once the admin says who could still log in.
    said = Wiki(backup, replace(context, people_active=True)) if wiki.unsaid else wiki
    found = []
    total = dict.fromkeys(("page", "blog", "version", "comment", "attachment"), 0)
    for space in spaces:
        counts = dict.fromkeys(total, 0)
        restricted = nobody = nobody_said = file_bytes = 0
        for page in backup.contents(space.id):
            counts["blog" if page.kind == "blog" else "page"] += 1
            counts["version"] += 1 + sum(1 for _ in backup.versions(page.id))
            counts["comment"] += sum(1 for _ in backup.comments(page.id))
            counts["attachment"] += sum(1 for _ in backup.attachments(page.id))
            restricted += any(one.mode == "view" for one in page.restrictions)
            nobody += not wiki.anybody(wiki.readers(page), space.id)
            comes = said.anybody(said.readers(page), space.id)
            nobody_said += not comes
            for file in backup.attachments(page.id) if comes else ():
                versions = (file, *backup.attachment_versions(file.id))
                file_bytes += sum(one.size or 0 for one in versions if one.present)
        for kind, count in counts.items():
            total[kind] += count
        found.append(
            {
                "id": space.id,
                "key": space.key,
                "name": space.name,
                "personal": space.personal,
                "archived": space.archived,
                "elements": counts["page"] + counts["blog"],
                "counts": counts,
                "restricted": restricted,
                # Pages nobody could open here, which are left out.
                "nobody": nobody,
                "nobody_said": nobody_said,
                # What its files take in the storage, for ``run``.
                "file_bytes": file_bytes,
                "viewers": wiki.viewers(space.id),
            }
        )
    return {"places": found, "counts": {"space": len(spaces), **total}}


# --- The run ----------------------------------------------------------------


class _Work:
    def __init__(self, run: Run) -> None:
        self.run = run
        self.backup: ConfluenceBackup = run.backup  # type: ignore[assignment]
        self.wiki = run.once(_wiki)

    # What is not in a space that comes.

    def around(self) -> Iterator[Outcome]:
        for person in self.run.people.known.values():
            yield common.person_outcome(self.run, person)
        for group in self.backup.groups():
            yield common.group_outcome(self.run, group)
        for space in self.backup.spaces():
            if space.id not in self.run.targets:
                yield Outcome("space", space.id, "space.not_chosen", missing=True)
        for template in self.backup.templates():
            if self._space_of(template) is None:
                code = "template.global" if template.space_id is None else "template.no_space"
                yield Outcome("template", template.id, code, missing=True)

    async def write_around(self, step: Step, batch: list[Outcome], _: Any) -> None:
        common.say(step, batch)

    # The spaces.

    def spaces(self) -> Iterator[str]:
        chosen = (key for key in self.run.targets if key in self.wiki.spaces)
        return iter(sorted(chosen, key=lambda key: (len(key), key)))

    def opening(self) -> Iterator[str]:
        return (space_id for space_id in self.spaces() if self.place(space_id) is not None)

    def place(self, space_id: str) -> str | None:
        """The place of a step on this space: none for a space of nobody, which is not made."""
        viewers = self.wiki.access(space_id).viewers
        return space_id if self.wiki.anybody(viewers, space_id) else None

    async def make_place(self, step: Step, batch: list[str], _: Any) -> None:
        for space_id in batch:
            step.place = space_id
            if self.place(space_id) is not None:
                await places.make(step, space_id, self.wiki.access(space_id))
            else:
                code = "access.untold" if self.wiki.untold(space_id) else "access.nobody"
                step.missing("space", space_id, code)

    async def find_bytes(self, batch: list[str]) -> None:
        """Store again the files of a space that lost their bytes."""
        for space_id in batch:
            lost = await common.without_bytes(self.run, space_id)
            if not lost:
                continue
            async with SessionLocal() as session:
                sources = await session.scalars(
                    select(AtlassianObject.source_id).where(
                        AtlassianObject.import_id == self.run.id,
                        AtlassianObject.kind == "page",
                        matches_ids(AtlassianObject.target_id, set(lost.values())),
                    )
                )
                pages = sorted(sources)
            for some in batched(pages, PAGE_BATCH):
                plans = await self.run.read(_plan, some)
                files = [file for one in plans for file in one.files if file.id in lost]
                await common.store(self.run, files, self._bytes)

    async def open_place(self, step: Step, batch: list[str], _: Any) -> None:
        for space_id in batch:
            await self._open(step, space_id)

    async def _open(self, step: Step, space_id: str) -> None:
        run, session, space = self.run, step.session, self.wiki.spaces[space_id]
        project_id, target = run.project_id(space_id), run.targets[space_id]
        mine = select(AtlassianObject.target_id).where(
            AtlassianObject.import_id == run.id,
            AtlassianObject.kind.in_(("page", "extra_page", "template")),
        )
        await brought_in.mark_all(session, project_id, mine)
        if target["created"] and space.home_page_id is not None:
            home_id = run.id_of("page", space.home_page_id)
            await session.execute(
                update(Project)
                .where(
                    Project.id == project_id,
                    select(Page.id)
                    .where(Page.id == home_id, Page.project_id == project_id)
                    .exists(),
                )
                .values(home_page_id=home_id)
            )
        told = await places.let_in(step, self.wiki.access(space_id))
        if target["created"] and space.archived:
            # Last: nobody is let in a project that is archived.
            await session.execute(
                update(Project).where(Project.id == project_id).values(archived_at=step.now)
            )
        detail = {key: count for key, count in told.items() if count}
        code = None
        if target["created"] and places.is_open(target, self.wiki.access(space_id)):
            code = "space.opened_by_admin"
        elif not target["created"]:
            code = "space.already_here"
        elif told.get("below_level"):
            code = "space.level_hides_it"
        elif space.description is not None and space.description.text.strip():
            code = "space.description_left_out"
        common.say(step, [Outcome("space", space_id, code, target_id=project_id, detail=detail)])

    # The pages.

    def items(self) -> Iterator[Item]:
        for space_id in self.spaces():
            siblings: dict[str | None, int] = {}
            for page in self.backup.contents(space_id):
                position = siblings.get(page.parent_id, 0)
                siblings[page.parent_id] = position + 1
                if page.kind == "blog":
                    # The newest first: the minutes fit in a whole number.
                    position = -int(page.at.timestamp() // 60) if page.at else 0
                yield Item(page.id, space_id, page.kind, page.parent_id, position, page.version)

    async def prepare_pages(self, batch: list[Item]) -> _Prepared:
        async with SessionLocal() as session:
            there = await self._here(session, batch)
        made = iter(await self.run.read(_plan, [one.id for one in batch if one.id not in there]))
        plans = [None if one.id in there else next(made) for one in batch]
        files = [file for one in plans if one is not None for file in one.files]
        return _Prepared(plans, await common.store(self.run, files, self._bytes))

    def _bytes(self, file: FilePlan) -> IO[bytes]:
        return self.backup.open_attachment(file.attachment_id, file.version)

    async def _here(self, session: AsyncSession, batch: list[Item]) -> set[str]:
        """The pages an earlier import brought in, wherever they are now."""
        ids = {self.run.id_of("page", item.id): item.id for item in batch}
        return {
            ids[id]
            for id in await session.scalars(select(Page.id).where(matches_ids(Page.id, ids)))
        }

    async def write_pages(self, step: Step, batch: list[Item], prepared: _Prepared) -> None:
        there = await self._here(step.session, batch)
        coming: list[tuple[Item, Content, PagePlan]] = []
        for item, page in zip(batch, prepared.plans, strict=True):
            step.place = item.space_id
            if item.id in there:
                await self._is_here(step, item)
            elif page is not None:
                common.say(step, page.outcomes)
                if page.page:
                    source = self.backup.content(item.id)
                    assert source is not None
                    coming.append((item, source, page))
        if coming:
            # Those that come are of one space, that of the step.
            step.place = coming[0][0].space_id
            await self._write(step, step.place, coming, prepared.stored)

    async def _write(
        self,
        step: Step,
        space_id: str,
        coming: list[tuple[Item, Content, PagePlan]],
        stored: common.Stored,
    ) -> None:
        run, session, access = self.run, step.session, self.wiki.access(space_id)
        kept = [self.wiki.kept(source) for _, source, _ in coming]
        audiences = await places.audiences(step, access, [*kept, self.wiki.kept_space(space_id)])
        spots = await _Spots.find(self, step, coming, audiences[access.viewers])
        rows, revisions, contributors, files = [], [], {}, []
        for (item, _, page), one in zip(coming, kept, strict=True):
            row = {**page.page, **spots.of(item, one, audiences[one.readers])}
            row["locked_at"] = step.now if row.pop("locked") else None
            rows.append(row)
            revisions += page.revisions
            contributors[row["id"]] = page.contributors
            files += [
                common.Placed(file, row["id"], row["level_rank"], row["audience_id"], item.id)
                for file in page.files
            ]
            step.made("page", item.id, mark=common.mark(row))
        await brought_in.insert_pages(
            session,
            workspace_id=run.workspace_id,
            project_id=run.project_id(space_id),
            pages=rows,
            revisions=revisions,
            contributors=contributors,
        )
        for row, (_, _, page) in zip(rows, coming, strict=True):
            for position, report in enumerate(page.reports):
                await self._write_report(step, row, position, report)
        await common.write_files(step, files, stored)
        threads = [
            {"workspace_id": run.workspace_id, **thread}
            for _, _, page in coming
            for thread in page.threads
        ]
        if threads:
            await session.execute(insert(CommentThread), threads)
            comments = [comment for _, _, page in coming for comment in page.comments]
            await session.execute(insert(Comment), comments)
        for _, _, page in coming:
            for one in page.outcomes:
                if one.kind in ("version", "comment") and one.target_id is not None:
                    step.made(one.kind, one.source_id)

    async def _write_report(
        self, step: Step, page: dict[str, Any], position: int, report: ReportPlan
    ) -> None:
        """A database in the page it was a macro of, for who reads that page."""
        run, session = self.run, step.session
        assert step.place is not None
        spot = {"level_rank": page["level_rank"], "audience_id": page["audience_id"]}
        plain = {**_empty(), "created_at": page["updated_at"], "updated_at": page["updated_at"]}
        # After the pages that are inside it.
        place = {"parent_id": page["id"], "position": _REPORTS + position, **spot}
        holder = {**plain, **place, "id": report.id, "title": report.title}
        inside = [
            {**plain, **spot, "parent_id": report.id, "position": n, "id": one.id}
            | {"title": one.title, "kind": PageKind.ROW}
            for n, one in enumerate(report.rows)
        ]
        await brought_in.insert_pages(
            session,
            workspace_id=run.workspace_id,
            project_id=run.project_id(step.place),
            pages=[{**holder, "kind": PageKind.DATABASE}, *inside],
        )
        await session.execute(
            insert(Database),
            [
                {
                    "id": report.id,
                    "properties": report.properties,
                    "next_number": len(report.rows) + 1,
                }
            ],
        )
        await session.execute(
            insert(DatabaseView),
            [
                {
                    "id": uuid.uuid5(report.id, "view:0"),
                    "database_id": report.id,
                    "name": report.title[:120],
                    "layout": DatabaseViewLayout.TABLE,
                    "position": 0,
                    "config": views.default_config(),
                }
            ],
        )
        if report.rows:
            await session.execute(
                insert(DatabaseRow),
                [
                    {"id": one.id, "values": one.values, "position": float(n), "number": n + 1}
                    for n, one in enumerate(report.rows)
                ],
            )
        step.made("report", report.source_id, mark={**common.mark(holder), "row": 0})
        for one in report.rows:
            step.made("report_row", one.source_id, mark={**common.mark(holder), "row": 0})

    async def _is_here(self, step: Step, item: Item) -> None:
        """A page an earlier import brought in is left as it is: somebody may have changed it
        here. What the source has now that is not here is said."""
        backup, source = self.backup, self.backup.content(item.id)
        assert source is not None
        elements = {
            "version": [one.id for one in backup.versions(item.id)],
            "comment": [one.id for one in backup.comments(item.id)],
            "attachment": [one.id for one in backup.attachments(item.id)],
        }
        behind = False
        for kind, source_ids in elements.items():
            here = await step.there(kind, source_ids)
            for source_id in source_ids:
                if source_id in here:
                    step.same(kind, source_id, here[source_id])
                else:
                    behind = True
                    step.missing(kind, source_id, "page.already_here", {"on": item.id})
        page_id = self.run.id_of("page", item.id)
        if behind:
            step.changed("page", item.id, "page.already_here", page_id)
        else:
            step.same("page", item.id, page_id)

    # The templates.

    def _space_of(self, template: PageTemplate) -> str | None:
        """Where a template goes. One of the whole site goes in a space everybody reads, as
        they read it there."""
        if template.space_id is not None:
            chosen = template.space_id in self.run.targets and template.space_id in self.wiki.spaces
            return self.place(template.space_id) if chosen else None
        return next((id for id in self.opening() if self.wiki.access(id).viewers.everyone), None)

    def templates(self) -> Iterator[tuple[str, PageTemplate]]:
        found = [(self._space_of(one), one) for one in self.backup.templates()]
        placed = [(space_id, one) for space_id, one in found if space_id is not None]
        return iter(sorted(placed, key=lambda one: (one[0], one[1].name, one[1].id)))

    async def write_templates(
        self, step: Step, batch: list[tuple[str, PageTemplate]], _: Any
    ) -> None:
        run, session, space_id = self.run, step.session, batch[0][0]
        ids = {template.id: run.id_of("template", template.id) for _, template in batch}
        there = set(
            await session.scalars(select(Page.id).where(matches_ids(Page.id, ids.values())))
        )
        for template_id, id in ids.items():
            if id in there:
                step.same("template", template_id, id)
        new = [template for _, template in batch if ids[template.id] not in there]
        if not new:
            return
        whole = self.wiki.kept_space(space_id)
        audience_id = (await places.audiences(step, self.wiki.access(space_id), [whole]))[
            whole.readers
        ]
        level, project_id = run.targets[space_id]["level_rank"], run.project_id(space_id)
        spot = {
            "parent_id": await self.extra(step, "templates", audience_id),
            "level_rank": level,
            "audience_id": audience_id,
        }
        rows, saved = [], []
        for template in new:
            row, lost = plan_template(self.wiki, space_id, template)
            rows.append({**row, **spot, "position": len(there) + len(rows)})
            saved.append(
                {
                    "id": uuid.uuid5(row["id"], "template"),
                    "workspace_id": run.workspace_id,
                    "project_id": project_id,
                    "source_id": row["id"],
                    # Who saved it as a template here; who reads it is who reads its page.
                    "created_by_id": run.started_by,
                    "shared": True,
                    "level_rank": level,
                    "name": row["title"][:120] or "—",
                    "description": (template.description or "")[:500],
                    "content": row["content_json"],
                }
            )
            if lost:
                step.changed(
                    "template", template.id, "template.text_changed", row["id"], {"lost": lost}
                )
            else:
                step.same("template", template.id, row["id"])
            step.made("template", template.id, mark=common.mark(row))
        await brought_in.insert_pages(
            session, workspace_id=run.workspace_id, project_id=project_id, pages=rows
        )
        await session.execute(insert(SavedTemplate), saved)

    async def extra(self, step: Step, name: str, audience_id: uuid.UUID | None) -> uuid.UUID:
        """The page of the posts of a space, or of its templates: made when it is needed."""
        run, place = self.run, step.place
        assert place is not None
        page_id = run.id_of("extra_page", f"{place}:{name}")
        if await step.session.scalar(select(Page.id).where(Page.id == page_id)) is not None:
            return page_id
        row = {
            **plan_extra(self.wiki, page_id, name),
            "parent_id": None,
            "position": _LAST[name],
            "level_rank": run.targets[place]["level_rank"],
            "audience_id": audience_id,
        }
        await brought_in.insert_pages(
            step.session,
            workspace_id=run.workspace_id,
            project_id=run.project_id(place),
            pages=[row],
        )
        step.made("extra_page", f"{place}:{name}", mark=common.mark(row))
        return page_id


class _Spots:
    """Where each page of a batch goes: inside the one it is in there, when that one is still
    where the import put it."""

    def __init__(self, work: _Work, step: Step) -> None:
        assert step.place is not None
        self.work, self.step = work, step
        self.project_id = work.run.project_id(step.place)
        self.level: int = work.run.targets[step.place]["level_rank"]
        # Where the pages of the batch go, and those above them, with who reads the second ones
        # when it is for some people.
        self._there: dict[uuid.UUID, brought_in.Parent] = {}
        self._readers: dict[uuid.UUID, set[uuid.UUID]] = {}
        self._blog: uuid.UUID | None = None

    @classmethod
    async def find(
        cls,
        work: _Work,
        step: Step,
        coming: list[tuple[Item, Content, PagePlan]],
        whole: uuid.UUID | None,
    ) -> "_Spots":
        """``whole``: the audience of what is for the whole space."""
        spots, session = cls(work, step), step.session
        items = [item for item, _, _ in coming]
        above = {work.run.id_of("page", one.parent_id) for one in items if one.parent_id}
        if any(one.kind == "blog" for one in items):
            spots._blog = await work.extra(step, "blog", whole)
            above.add(spots._blog)
        spots._there = await brought_in.parents(session, above)
        for audience_id, user_id in await session.execute(
            select(AudienceMember.audience_id, AudienceMember.user_id).where(
                matches_ids(
                    AudienceMember.audience_id,
                    {one.audience_id for one in spots._there.values() if one.audience_id},
                )
            )
        ):
            spots._readers.setdefault(audience_id, set()).add(user_id)
        return spots

    def of(self, item: Item, kept: places.Kept, audience_id: uuid.UUID | None) -> dict[str, Any]:
        """The place of a page. One whose parent went somewhere else, or is kept now for people
        chosen here, goes at the top of the project, and that is said."""
        run, parent_id, level = self.work.run, None, self.level
        page_id = run.id_of("page", item.id)
        wanted = self._blog if item.kind == "blog" else None
        if item.parent_id is not None:
            wanted = run.id_of("page", item.parent_id)
        if wanted is not None:
            parent = self._there.get(wanted)
            if parent is not None and self._fits(parent, kept, audience_id):
                parent_id, level = wanted, max(level, parent.level_rank)
            else:
                self.step.changed("page", item.id, "page.parent_changed", page_id)
        self._there[page_id] = brought_in.Parent(self.project_id, level, audience_id)
        if audience_id is not None:
            self._readers.setdefault(audience_id, run.people.accounts(kept.readers))
        return {
            "parent_id": parent_id,
            "position": item.position,
            "level_rank": level,
            "audience_id": audience_id,
        }

    def _fits(
        self, parent: brought_in.Parent, kept: places.Kept, audience_id: uuid.UUID | None
    ) -> bool:
        if parent.project_id != self.project_id:
            return False
        if parent.audience_id is None:
            return True
        above = self._readers.get(parent.audience_id, set())
        return audience_id is not None and self.work.run.people.accounts(kept.readers) <= above
