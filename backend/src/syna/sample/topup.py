"""Bring a sample workspace that already exists up to date with the sample company.

``syna sample top-up``: the sample has grown (team conversations, databases,
nested whiteboards, pages that embed them) since some workspaces were created from
it. :func:`top_up` adds the parts such a workspace lacks and nothing else. The rules:

* Only parts of the newer sample (``contributions.TOPUP``) are added, each keyed
  (``channel:launch``, ``database:launch-tasks``) and recorded in
  ``sample_workspaces.parts`` with what it made. A part that is recorded is never
  made again, even when a person renamed it, moved it or deleted it since.
* Nothing that exists is modified or deleted: no page, member, account, password,
  token, setting or message. Posting in a channel the top-up has just created is
  the only write to a conversation. A part that would clash with something a person
  made (a channel or bot with the same name, a conversation between the same two
  people) is skipped, and a part that needs a page or project that was renamed or
  removed is skipped with the reason.
* The people of the sample (``syna.sample.people``) who are not members yet join as
  fictional accounts without credentials, once.
* One transaction per part: a failure undoes that part only, and what came before
  stays, recorded. Running it again continues.
"""

import dataclasses
import logging
import uuid
from dataclasses import dataclass, field

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.auth.models import User
from syna.memory.models import MemoryItem
from syna.pages.models import Page, PageKind
from syna.sample import content, people, structure
from syna.sample.content import MEMBERSHIPS, OWNER, SampleContext
from syna.sample.contributions import TOPUP
from syna.sample.models import SampleState, SampleWorkspace
from syna.whiteboards.models import Whiteboard
from syna.workspaces.models import Project, Role, Workspace

logger = logging.getLogger("syna.sample")


class TopUpError(Exception):
    """The workspace cannot be topped up, or a part failed (``lines`` is what was done)."""

    def __init__(self, message: str, lines: list["Line"] | None = None) -> None:
        super().__init__(message)
        self.lines = lines or []


@dataclass(frozen=True, slots=True)
class Line:
    outcome: str  # "added", "exists" or "skipped"
    kind: str
    title: str
    reason: str = ""


@dataclass
class TopUp:
    workspace_id: uuid.UUID
    workspace_name: str
    lines: list[Line] = field(default_factory=list)

    def count(self, outcome: str) -> int:
        return sum(line.outcome == outcome for line in self.lines)


async def find_samples(session: AsyncSession) -> list[tuple[Workspace, User]]:
    """Every sample workspace with the person who owns it."""
    rows = await session.execute(
        select(Workspace, User)
        .join(SampleWorkspace, SampleWorkspace.workspace_id == Workspace.id)
        .join(User, User.id == SampleWorkspace.created_by_id)
        .where(Workspace.is_sample)
        .order_by(Workspace.created_at)
    )
    return [(workspace, owner) for workspace, owner in rows]


async def _lock(session: AsyncSession, workspace_id: uuid.UUID) -> SampleWorkspace:
    """The sample row, locked: two top-ups of one workspace take their parts one after the other."""
    sample = await session.scalar(
        select(SampleWorkspace)
        .where(SampleWorkspace.workspace_id == workspace_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if sample is None:
        raise TopUpError("This workspace is not a sample workspace")
    return sample


async def _context(session: AsyncSession, sample: SampleWorkspace) -> SampleContext:
    """What the contributions need, found in the workspace as it is now."""
    workspace = await session.get_one(Workspace, sample.workspace_id)
    data = content.load(sample.language)
    context = SampleContext(
        session=session,
        workspace=workspace,
        language=sample.language,
        data=data,
        people={**await people.members_of(session, workspace.id), OWNER: sample.created_by_id},
        parts=dict(sample.parts),
        topup=True,
    )
    # Projects by the names of the data, pages and memory items by their titles (the oldest
    # of a title is the sample's): what a person renamed or removed is simply not found.
    names = {spec["name"]: spec["key"] for spec in data["workspace"]["projects"]}
    for project_id, name, is_default in await session.execute(
        select(Project.id, Project.name, Project.is_default).where(
            Project.workspace_id == workspace.id
        )
    ):
        if is_default:
            context.projects["general"] = project_id
        if name in names:
            context.projects[names[name]] = project_id
    page_keys = {
        spec["key"]: spec["title"]
        for spec in [*data["pages"]["pages"], *data["databases"]["databases"]]
    }
    found = await session.execute(
        select(Page.title, Page.id)
        .where(
            Page.workspace_id == workspace.id,
            Page.title.in_(set(page_keys.values())),
            Page.kind.in_([PageKind.DOC, PageKind.DATABASE]),
            Page.trashed_at.is_(None),
        )
        .order_by(Page.created_at.desc())
    )
    by_title = dict(found.all())
    context.pages.update(
        {key: by_title[title] for key, title in page_keys.items() if title in by_title}
    )
    item_keys = {item["key"]: item["title"] for item in data["memory"]["ingested"]}
    found = await session.execute(
        select(MemoryItem.title, MemoryItem.id)
        .where(
            MemoryItem.workspace_id == workspace.id,
            MemoryItem.title.in_(set(item_keys.values())),
            MemoryItem.trashed_at.is_(None),
        )
        .order_by(MemoryItem.created_at.desc())
    )
    items = dict(found.all())
    context.items.update({key: items[title] for key, title in item_keys.items() if title in items})
    await _recorded(context)
    return context


async def _recorded(context: SampleContext) -> None:
    """What the earlier top-ups made, found by id: the recorded databases, boards and pages."""
    session = context.session
    for key, value in context.parts.items():
        kind, _, name = key.partition(":")
        if kind not in ("database", "page", "whiteboard"):
            continue
        model = Whiteboard if kind == "whiteboard" else Page
        if await session.scalar(select(model.id).where(model.id == uuid.UUID(value))) is not None:
            context.pages[name] = uuid.UUID(value)


async def _add_people(context: SampleContext) -> None:
    """The personas that are not members of the workspace join as fictional accounts, once."""
    session = context.session
    names = {p: person["name"] for p, person in context.data["workspace"]["people"].items()}
    for persona, membership in MEMBERSHIPS.items():
        key = f"person:{persona}"
        if persona in context.people:
            context.parts.setdefault(key, str(context.people[persona]))
            continue
        title = names[persona]
        if key in context.parts:
            context.report.append(
                ("exists", "person", title, "no longer a member: not added again")
            )
            continue
        if absent := context.missing(projects=membership.projects):
            context.report.append(("skipped", "person", title, f"not found: {', '.join(absent)}"))
            continue
        created = await people.add_people(
            session, context.workspace.id, names, context.language, [persona]
        )
        joining = dataclasses.replace(context, people={OWNER: context.people[OWNER], **created})
        await structure.add_members(joining)
        context.people[persona] = created[persona]
        context.parts[key] = str(created[persona])
        context.report.append(("added", "person", title, "member without credentials"))


async def top_up(session: AsyncSession, workspace_id: uuid.UUID) -> TopUp:
    """Add what the sample workspace lacks; commits after each part."""
    sample = await _lock(session, workspace_id)
    workspace = await session.get_one(Workspace, workspace_id)
    if not workspace.is_sample:
        raise TopUpError("Only a sample workspace can be topped up")
    if sample.state is not SampleState.READY:
        raise TopUpError(f"The sample workspace is {sample.state}: wait for it, or remove it")
    result = TopUp(workspace_id, workspace.name)
    await session.commit()
    for step in [_add_people, *TOPUP]:
        context = None
        try:
            context = await _context(session, await _lock(session, workspace_id))
            # The owner writes everything: they must still own the workspace.
            await permissions.require_workspace_access(
                session, context.principal(OWNER), workspace_id, Role.OWNER
            )
            await step(context)
            await session.execute(
                update(SampleWorkspace)
                .where(SampleWorkspace.workspace_id == workspace_id)
                .values(parts=context.parts)
            )
            await session.commit()
        except Exception as error:
            await session.rollback()
            logger.exception("Topping up the sample workspace %s", workspace_id)
            partial = [
                *result.lines,
                *(Line(*entry) for entry in (context.report if context else [])),
            ]
            raise TopUpError(f"{step.__name__} failed: {error}", partial) from error
        result.lines.extend(Line(*entry) for entry in context.report)
    return result
