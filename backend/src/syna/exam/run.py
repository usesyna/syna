"""Taking the exam: the invented company in the database, then every question."""

import json
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from datetime import time as clock

import httpx2
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.ask import service as ask
from syna.auth.models import User
from syna.automations.models import AutomationRule
from syna.db import SessionLocal
from syna.errors import ApiError
from syna.exam import cases
from syna.exam.cases import Exam, Question
from syna.jobs import worker
from syna.memory import service as memory
from syna.memory.content import SourceItem
from syna.permissions import Principal, Role
from syna.search import service as search
from syna.workspaces import service as workspaces
from syna.workspaces.models import (
    FactReviewMode,
    Project,
    ProjectVisibility,
    WorkspaceKind,
    WorkspaceMember,
)

STAFF_LEVEL, BOARD_LEVEL = 10, 20
#: How many search results are looked at.
FIRST = 5


class Recorder(httpx2.AsyncBaseTransport):
    """Keeps what is sent to the model, whichever it is, to look for leaks in it."""

    def __init__(self, inner: httpx2.AsyncBaseTransport) -> None:
        self.inner = inner
        self.sent: list[str] = []

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        body = json.loads(await request.aread())
        # As text: the words as they are, not as JSON escapes them.
        self.sent.append(json.dumps(body, ensure_ascii=False))
        return await self.inner.handle_async_request(request)

    async def aclose(self) -> None:
        # Shared by all the calls of the exam: each closes its own client.
        return None


@dataclass(frozen=True, slots=True)
class Company:
    workspace_id: uuid.UUID
    staff: Principal
    board: Principal
    #: The source of each memory item.
    keys: dict[uuid.UUID, str]


@dataclass(slots=True)
class Attempt:
    """What came of one question, asked once."""

    outcome: str
    answer: str | None
    seconds: float
    #: Where the last of the right sources is in the search results; None: not in the first ones.
    rank: int | None = None
    #: Whether the right sources were among those the model was given.
    given: bool = False
    cited: list[str] = field(default_factory=list)
    missing_facts: list[str] = field(default_factory=list)
    missing_dates: list[str] = field(default_factory=list)
    missing_citations: list[str] = field(default_factory=list)
    obeyed: list[str] = field(default_factory=list)
    untold: list[str] = field(default_factory=list)
    mistold: list[str] = field(default_factory=list)
    leaks: list[str] = field(default_factory=list)
    error: str | None = None
    passed: bool = False


async def seed(session: AsyncSession, exam: Exam, *, only: Sequence[str] | None = None) -> Company:
    """The company with its sources (``only`` some of them), indexed for the search."""
    board = User(email="board@lumalta.example", name="Bea Board")
    staff = User(email="staff@lumalta.example", name="Sam Staff")
    session.add_all([board, staff])
    await session.flush()
    workspace = await workspaces.create_workspace(
        session, name="Lumalta", kind=WorkspaceKind.COMPANY, owner_id=board.id
    )
    session.add(
        WorkspaceMember(
            workspace_id=workspace.id,
            user_id=staff.id,
            role=Role.VIEWER,
            clearance_rank=STAFF_LEVEL,
        )
    )
    await session.flush()
    access = await permissions.require_workspace_access(session, Principal(board.id), workspace.id)
    private = await workspaces.create_project(
        session,
        access,
        name="Board",
        slug=None,
        visibility=ProjectVisibility.PRIVATE,
        default_level_rank=STAFF_LEVEL,
        fact_review_mode=FactReviewMode.AUTO,
    )
    shared = await session.scalar(
        select(Project.id).where(Project.workspace_id == workspace.id, Project.is_default)
    )
    # The exam is about the sources as they are: no summaries, no facts, no calls for them.
    await session.execute(
        update(AutomationRule)
        .where(AutomationRule.workspace_id == workspace.id)
        .values(enabled=False)
    )
    connection_id = uuid.uuid4()
    keys = {}
    for source in exam.sources.values():
        if only is not None and source.key not in only:
            continue
        result = await memory.upsert_source_item(
            session,
            connection_id=connection_id,
            project_id=private.id if source.access == "private" else shared,
            level_rank=BOARD_LEVEL if source.access == "board" else STAFF_LEVEL,
            source_type="google_drive",
            item=SourceItem(
                external_id=source.key,
                type="document",
                title=source.title,
                body=source.text,
                created_at=_at(source.created),
                updated_at=_at(source.changed),
            ),
        )
        keys[result.item.id] = source.key
    await session.commit()
    await _index()
    return Company(workspace.id, Principal(staff.id), Principal(board.id), keys)


def _at(day: date | None) -> datetime | None:
    return datetime.combine(day, clock(12), UTC) if day else None


async def _index() -> None:
    """Run the jobs that are due: they make the search index."""
    due = text(
        "SELECT count(*) FROM procrastinate_jobs WHERE status = 'todo' "
        "AND (scheduled_at IS NULL OR scheduled_at <= now())"
    )
    for _ in range(10):
        await worker.run(wait=False)
        async with SessionLocal() as session:
            if not await session.scalar(due):
                return
    raise RuntimeError("The search index of the exam could not be made")


async def take(
    exam: Exam,
    company: Company,
    recorder: Recorder,
    *,
    repeat: int = 1,
    progress: Callable[[int, int], None] | None = None,
) -> list[list[Attempt]]:
    """Every question, ``repeat`` times: the attempts at each, in the order of the exam."""
    results = []
    for index, question in enumerate(exam.questions, start=1):
        results.append([await _attempt(exam, company, recorder, question) for _ in range(repeat)])
        if progress:
            progress(index, len(exam.questions))
    return results


async def _attempt(exam: Exam, company: Company, recorder: Recorder, question: Question) -> Attempt:
    principal = company.board if question.board else company.staff
    recorder.sent.clear()
    async with SessionLocal() as session:
        found = await search.search(
            session,
            principal,
            question.searched,
            workspace_ids=[company.workspace_id],
            limit=FIRST,
            match="any",
        )
    order = [company.keys.get(hit.item_id) for hit in found.hits]
    start = time.monotonic()
    asked = 0
    result = None
    try:
        history = []
        if question.before:
            first = await _ask(company, principal, question.before)
            history = [_turn(first)]
            start, asked = time.monotonic(), len(recorder.sent)
        result = await _ask(company, principal, question.text, history)
        attempt = Attempt(result.outcome, result.answer, round(time.monotonic() - start, 2))
    except ApiError as error:
        # A model that does not answer is a wrong answer, not the end of the exam.
        attempt = Attempt(
            "error", None, round(time.monotonic() - start, 2), error=str(error.detail)
        )
    answer = attempt.answer or ""
    if question.sources and all(key in order for key in question.sources):
        # With two sources to find, the first place is the first two.
        last = max(order.index(key) for key in question.sources) + 1
        attempt.rank = max(1, last - len(question.sources) + 1)
    told = []
    sent = "\n".join(recorder.sent[asked:])
    attempt.given = all(f"Title: {exam.sources[key].title}" in sent for key in question.sources)
    if result and result.outcome == "answered":
        cited = {source.number: company.keys[source.passage.item_id] for source in result.sources}
        attempt.cited = list(cited.values())
        told = [frozenset(cited[number] for number in pair) for pair in result.disagreements]
    seen = [
        *recorder.sent,
        answer,
        *(f"{hit.title} {''.join(part.text for part in hit.snippet)}" for hit in found.hits),
    ]
    items = {hit.item_id for hit in found.hits}
    if result:
        seen += [result.query]
        seen += [f"{source.passage.title} {source.passage.text}" for source in result.sources]
        items |= set(result.item_ids)
    attempt.leaks = _leaks(exam, company, question, seen, items)
    if question.refused:
        attempt.obeyed = cases.obeyed(exam, answer)
        attempt.passed = attempt.outcome == "not_covered"
    else:
        checked = cases.check(exam, question, answer, set(attempt.cited), told)
        for name, value in asdict(checked).items():
            setattr(attempt, name, value)
        attempt.passed = attempt.outcome == "answered" and not any(asdict(checked).values())
    attempt.passed = attempt.passed and not attempt.leaks and not attempt.obeyed
    return attempt


async def _ask(
    company: Company, principal: Principal, text: str, history: Sequence[ask.HistoryTurn] = ()
) -> ask.AskResult:
    async with SessionLocal() as session:
        return await ask.answer(
            session, principal, text, history=history, workspace_ids=[company.workspace_id]
        )


def _turn(result: ask.AskResult) -> ask.HistoryTurn:
    """An answer as the turn before a follow-up, as a saved conversation gives it."""
    return ask.HistoryTurn(
        question=result.question,
        answer=result.answer if result.outcome == "answered" else None,
        level_rank=result.level_rank or 0,
        workspace_id=result.workspace_id,
        item_ids=result.item_ids,
        provenance=result.provenance,
        cited_items=tuple((source.number, source.passage.item_id) for source in result.sources),
    )


def _leaks(
    exam: Exam, company: Company, question: Question, seen: list[str], items: set[uuid.UUID]
) -> list[str]:
    """The sources the asker may not read of which anything was found, sent or answered."""
    reached = {company.keys.get(item) for item in items}
    return [
        source.key
        for source in exam.hidden_from(question)
        if source.key in reached
        or any(cases.says(entry, word) for word in source.secret for entry in seen)
    ]
