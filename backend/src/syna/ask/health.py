"""Knowledge health: the questions Ask Syna could not answer, and the answers voted down.

Privacy
-------
A question typed by one person may itself be sensitive, so:

* nothing identifies who asked: the table has no user column, the turn of the
  conversation does not point to the entry, times are kept to the hour, and
  ``ask.unanswered`` is a signal that is not written to the audit log;
* a question asked of every workspace at once is never logged, nor is a request to
  remember something about the person (``remember_about_me``), whatever became of it;
* a person can switch logging off for themselves (``log_questions``);
* entries are visible only to the workspace owners and admins, and to the
  editors of the project a question was asked in (a question asked of the
  whole workspace: owners and admins only);
* an answer voted down keeps the restrictions of what it relied on
  (:class:`Restrictions`): its highest level, its projects and its private
  audiences. Only those who can read all of it see the entry, whatever their
  role. Entries of the same question merge their restrictions.

Entries are deduplicated per workspace, project and kind by their normalised
text, with a counter. An entry marked as addressed opens again when the
question comes back; a dismissed one stays dismissed and keeps counting.
"""

import re
import uuid
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from fastapi import status
from sqlalchemy import ColumnElement, Uuid, case, cast, func, literal, literal_column, or_, select
from sqlalchemy.dialects.postgresql import ARRAY, insert
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions
from syna.ask.intent import action_request, remember_request
from syna.ask.models import AskPreference, AskTurn, AskUnanswered
from syna.errors import ApiError
from syna.memory.models import MemoryItem
from syna.pages import service as pages
from syna.permissions import Principal, Role
from syna.search.text import fold

NORMALIZED_LENGTH = 500
QUESTION_LENGTH = 1000
_NOT_WORD = re.compile(r"[\W_]+")
# The tool of Ask that remembers something about the person (``syna.ask.proposals``).
REMEMBER_TOOL = "remember_about_me"


def normalize(question: str) -> str:
    """Lower case, no accents, punctuation and spacing ignored."""
    return " ".join(_NOT_WORD.sub(" ", fold(question)).split())[:NORMALIZED_LENGTH]


def _hour(moment: datetime | None = None) -> datetime:
    return (moment or datetime.now(UTC)).replace(minute=0, second=0, microsecond=0)


async def logs_questions(session: AsyncSession, user_id: uuid.UUID) -> bool:
    enabled = await session.scalar(
        select(AskPreference.log_questions).where(AskPreference.user_id == user_id)
    )
    return enabled is not False


async def set_preference(session: AsyncSession, user_id: uuid.UUID, log_questions: bool) -> None:
    upsert = insert(AskPreference).values(user_id=user_id, log_questions=log_questions)
    await session.execute(
        upsert.on_conflict_do_update(
            index_elements=[AskPreference.user_id],
            set_={"log_questions": upsert.excluded.log_questions, "updated_at": func.now()},
        )
    )


async def claim_intro(session: AsyncSession, user_id: uuid.UUID) -> bool:
    """Claim the first empty Ask visit once, even across concurrent sessions."""
    upsert = insert(AskPreference).values(user_id=user_id, intro_seen=True)
    seen = await session.scalar(
        upsert.on_conflict_do_update(
            index_elements=[AskPreference.user_id],
            set_={"intro_seen": True, "updated_at": func.now()},
            where=~AskPreference.intro_seen,
        ).returning(AskPreference.user_id)
    )
    return seen is not None


@dataclass(frozen=True, slots=True)
class Restrictions:
    """Who may see an entry beyond the feed's own rule: whoever reads all an answer relied on."""

    level_rank: int = 0
    project_ids: frozenset[uuid.UUID] = field(default_factory=frozenset)
    audience_ids: frozenset[uuid.UUID] = field(default_factory=frozenset)


async def restrictions_of(session: AsyncSession, turn: AskTurn) -> Restrictions | None:
    """The restrictions of what an answer relied on; None when some of it no longer exists."""
    item_ids = {*turn.item_ids, *(uuid.UUID(source["item_id"]) for source in turn.sources)}
    rows = (
        await session.execute(
            select(MemoryItem.project_id, MemoryItem.level_rank, MemoryItem.audience_id).where(
                MemoryItem.id.in_(item_ids)
            )
        )
    ).all()
    if len(rows) < len(item_ids):
        return None
    # And everything else the turn read, as it was then: the notes of the person given to
    # the model with the question are of an audience of one (``syna.ask.asker``).
    read = turn.provenance or ()
    return Restrictions(
        level_rank=max(
            [
                turn.level_rank or 0,
                *(row.level_rank for row in rows),
                *(source["level_rank"] or 0 for source in read),
            ]
        ),
        project_ids=frozenset(
            [
                *(row.project_id for row in rows),
                *(uuid.UUID(source["project_id"]) for source in read if source["project_id"]),
            ]
        ),
        audience_ids=frozenset(
            [
                *(row.audience_id for row in rows if row.audience_id is not None),
                *(uuid.UUID(source["audience_id"]) for source in read if source["audience_id"]),
            ]
        ),
    )


def _union(column: str) -> ColumnElement:
    return literal_column(
        f"ARRAY(SELECT DISTINCT unnest(ask_unanswered.{column} || excluded.{column}))"
    )


async def log(
    session: AsyncSession,
    user_id: uuid.UUID,
    *,
    workspace_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    kind: str,
    question: str,
    reason: str | None = None,
    restrictions: Restrictions = Restrictions(),
    steps: Iterable[Mapping[str, Any]] = (),
) -> uuid.UUID | None:
    """Count a question in the feed of its scope, unless it must not be logged. ``steps``
    are the tools the turn called (``AskTurn.steps``)."""
    normalized = normalize(question)
    if (
        workspace_id is None
        or not normalized
        or action_request(question) is not None
        # What the person says about themselves is for them alone, proposed or not: asked in
        # words Syna recognises, or taken as such by the model, refused or not.
        or remember_request(question)
        or any(step.get("tool") == REMEMBER_TOOL for step in steps)
        or not await logs_questions(session, user_id)
    ):
        return None
    hour = _hour()
    table = AskUnanswered.__table__
    upsert = insert(AskUnanswered).values(
        workspace_id=workspace_id,
        project_id=project_id,
        kind=kind,
        question=question[:QUESTION_LENGTH],
        normalized=normalized,
        first_asked_at=hour,
        last_asked_at=hour,
        created_at=hour,
        last_reason=reason,
        level_rank=restrictions.level_rank,
        project_ids=sorted(restrictions.project_ids),
        audience_ids=sorted(restrictions.audience_ids),
    )
    entry_id = await session.scalar(
        upsert.on_conflict_do_update(
            index_elements=[
                table.c.workspace_id,
                table.c.project_id,
                table.c.kind,
                table.c.normalized,
            ],
            set_={
                "count": table.c.count + 1,
                "last_asked_at": upsert.excluded.last_asked_at,
                "question": upsert.excluded.question,
                "last_reason": func.coalesce(upsert.excluded.last_reason, table.c.last_reason),
                "status": case((table.c.status == "addressed", "open"), else_=table.c.status),
                # The same question from elsewhere: whoever sees it must read both.
                "level_rank": func.greatest(table.c.level_rank, upsert.excluded.level_rank),
                "project_ids": _union("project_ids"),
                "audience_ids": _union("audience_ids"),
            },
        ).returning(table.c.id)
    )
    await events.emit(
        session,
        "ask.unanswered",
        workspace_id=workspace_id,
        target_type="ask_unanswered",
        target_id=entry_id,
        metadata={"kind": kind, "project_id": project_id},
        audit=False,
    )
    return entry_id


# --- Reading and reviewing ------------------------------------------------------


def _within(column: ColumnElement, values: Collection[uuid.UUID]) -> ColumnElement[bool]:
    return column.contained_by(cast(literal(sorted(values), ARRAY(Uuid)), ARRAY(Uuid)))


async def _visible(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID
) -> ColumnElement[bool]:
    """Which entries of the workspace the caller may see; raises 403 when none."""
    workspace = await permissions.require_workspace_access(session, principal, workspace_id)
    projects = await permissions.list_project_access(session, principal, workspace_id=workspace_id)
    reachable = {project.project_id for project in projects}
    audiences = set(await session.scalars(permissions.audiences_reached(principal)))
    condition = (
        (AskUnanswered.workspace_id == workspace_id)
        & or_(AskUnanswered.project_id.is_(None), AskUnanswered.project_id.in_(reachable))
        & (AskUnanswered.level_rank <= workspace.clearance_rank)
        & _within(AskUnanswered.project_ids, reachable)
        & _within(AskUnanswered.audience_ids, audiences)
    )
    if workspace.role.at_least(Role.ADMIN):
        return condition
    editable = [project.project_id for project in projects if project.role.at_least(Role.EDITOR)]
    if not editable:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "permission.role_required",
            "Knowledge health is for workspace admins and project editors",
            params={"role": Role.EDITOR.value},
        )
    return condition & ~AskUnanswered.admins_only & AskUnanswered.project_id.in_(editable)


async def list_entries(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    *,
    project_id: uuid.UUID | None,
    status_: str | None,
    kind: str | None,
    limit: int,
    offset: int,
) -> tuple[list[AskUnanswered], int]:
    conditions = [await _visible(session, principal, workspace_id)]
    if project_id is not None:
        conditions.append(AskUnanswered.project_id == project_id)
    if status_ is not None:
        conditions.append(AskUnanswered.status == status_)
    if kind is not None:
        conditions.append(AskUnanswered.kind == kind)
    total = await session.scalar(select(func.count()).select_from(AskUnanswered).where(*conditions))
    rows = await session.scalars(
        select(AskUnanswered)
        .where(*conditions)
        .order_by(AskUnanswered.count.desc(), AskUnanswered.last_asked_at.desc(), AskUnanswered.id)
        .limit(limit)
        .offset(offset)
    )
    return list(rows), total or 0


async def readable_pages(
    session: AsyncSession, principal: Principal, page_ids: set[uuid.UUID]
) -> set[uuid.UUID]:
    """The pages the caller can open among these, outside the trash."""
    found = set()
    for page_id in page_ids:
        page = await pages.find_page(session, principal, page_id)
        if page is not None and page.page.trashed_at is None:
            found.add(page_id)
    return found


async def review(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    entry_id: uuid.UUID,
    *,
    status_: str,
    page_id: uuid.UUID | None,
) -> AskUnanswered:
    visible = await _visible(session, principal, workspace_id)
    entry = await session.scalar(
        select(AskUnanswered).where(visible, AskUnanswered.id == entry_id).with_for_update()
    )
    if entry is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "ask.unanswered_not_found", "Question not found")
    if page_id is not None:
        page = await pages.find_page(session, principal, page_id)
        if (
            page is None
            or page.page.trashed_at is not None
            or page.page.workspace_id != workspace_id
        ):
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "ask.page_not_found",
                "The page does not exist in this workspace or you cannot open it",
            )
    entry.status = status_
    entry.page_id = page_id if status_ == "addressed" else None
    await session.flush()
    await events.emit(
        session,
        "ask.review_unanswered",
        workspace_id=workspace_id,
        target_type="ask_unanswered",
        target_id=entry.id,
        metadata={"status": status_, "page_id": entry.page_id},
    )
    return entry
