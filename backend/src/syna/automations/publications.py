"""Digests that wait for an editor's approval before they are published.

A digest rule with ``approval`` does not write its page or post in its channel: its
run keeps the digest as a draft (``AutomationPublication``) for the approver, who
finds it in their inbox with its destination and deadline. Approving it publishes
exactly the draft, with the checks of a run made again at that moment: the rule is
unchanged and its owner still runs it, what started its run would still start it, the
destination is still there, and every source is still readable by the destination's
readers and by the approver.
Rejected, expired (``expire_due``), replaced by a newer draft or withdrawn when its
rule changes (``withdraw``), it is never published.

Events
------
``automation_publication.prepare``, ``.replace``, ``.withdraw``, ``.approve``,
``.reject``, ``.expire`` and ``.publish`` (its outcome says whether it was published) are audited.
"""

import functools
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy import String, cast, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, jobs, permissions
from syna.ask.provenance import recorded_sources_readable
from syna.auth.models import User
from syna.auth.principal import principal_of_user
from syna.automations.models import (
    AutomationPublication,
    AutomationRule,
    AutomationRun,
    PublicationState,
)
from syna.automations.schemas import RuleRowScope
from syna.databases.rows import people_lost
from syna.db import SessionLocal
from syna.errors import ApiError
from syna.memory.models import MemoryItem, MemoryKind
from syna.messaging import access as conversation_access
from syna.pages import service as pages
from syna.pages.models import Page, PageKind
from syna.permissions import Principal, Role
from syna.search import service as search
from syna.workspaces.models import Project, Workspace

logger = logging.getLogger(__name__)

# Why an approved draft was not published.
Reason = Literal[
    "rule_changed",
    "owner_lost_access",
    "approver_lost_access",
    "destination_unavailable",
    "sources_changed",
    "block_removed",
    "failed",
]
EXPIRE_BATCH = 500
PUBLISH_TASK = "automations.publish_draft"
# When the job of an approval publishes the draft, should its request end first.
RECOVERY_DELAY = timedelta(minutes=2)
LOCK_PREFIX = "automations.publication:"


class PublicationStatement(BaseModel):
    text: str
    source_ids: list[uuid.UUID]


class InboxPublication(BaseModel):
    """A draft waiting for the caller's approval. ``withheld``: the caller no longer reads
    everything it was prepared from, so its statements are not shown. When the caller no
    longer sees its rule or its destination, nothing names them either (``rule_id``,
    ``rule_name``, ``title``, ``destination_id`` and ``destination`` are null): it can
    still be rejected."""

    id: uuid.UUID
    workspace_id: uuid.UUID
    rule_id: uuid.UUID | None
    rule_name: str | None
    title: str | None
    target: Literal["page", "channel"]
    destination_id: uuid.UUID | None
    destination: str | None
    project_slug: str | None
    approver_id: uuid.UUID
    approver: str
    statements: list[PublicationStatement]
    withheld: bool
    created_at: datetime
    expires_at: datetime


class PublicationOutcome(BaseModel):
    state: Literal["published", "failed"]
    reason: Reason | None = None


async def _emit(
    session: AsyncSession,
    verb: str,
    draft: AutomationPublication,
    *,
    actor_user_id: uuid.UUID | None = None,
    outcome: Literal["success", "failure"] = "success",
    **extra: Any,
) -> None:
    await events.emit(
        session,
        f"automation_publication.{verb}",
        workspace_id=draft.workspace_id,
        target_type="automation_publication",
        target_id=draft.id,
        outcome=outcome,
        actor_user_id=actor_user_id,
        metadata={
            "rule_id": draft.rule_id,
            "target": draft.target,
            "page_id": draft.page_id,
            "conversation_id": draft.conversation_id,
            "approver_id": draft.approver_id,
            **extra,
        },
    )


async def prepare(
    ctx: Any,
    *,
    target: Literal["page", "channel"],
    statements: list[tuple[str, list[uuid.UUID]]],
    read_ids: list[uuid.UUID],
    input_ids: list[uuid.UUID],
    provenance: list[dict[str, Any]],
    title: str,
    since: datetime,
    page_id: uuid.UUID | None = None,
    conversation_id: uuid.UUID | None = None,
) -> None:
    """Keep what a run would have published as a draft for the rule's approver.

    ``title`` names the draft: the heading of a message, the title of a page; ``since``
    is where what it tells starts (:func:`window_start`). ``read_ids`` are the items the
    run read, ``input_ids`` those and what they derive from.

    ``ctx`` is the run (``actions.RunContext``), holding :func:`serialize`; the draft of
    the rule still waiting is replaced by this one.
    """
    if not statements:
        ctx.skip("unchanged")
        return
    approval = ctx.action.approval
    now = datetime.now(UTC)
    session: AsyncSession = ctx.session
    replaced = list(
        await session.scalars(
            update(AutomationPublication)
            .where(
                AutomationPublication.rule_id == ctx.rule.id,
                AutomationPublication.state == PublicationState.PENDING,
            )
            .values(state=PublicationState.REPLACED, decided_at=now)
            .returning(AutomationPublication)
        )
    )
    for old in replaced:
        await _emit(session, "replace", old, actor_user_id=ctx.principal.user_id)
    draft = AutomationPublication(
        workspace_id=ctx.workspace.id,
        rule_id=ctx.rule.id,
        definition_revision=ctx.rule.definition_revision,
        run_id=ctx.run_id,
        approver_id=approval.approver_id,
        target=target,
        page_id=page_id,
        conversation_id=conversation_id,
        title=title[:120],
        statements=[[text, [str(item) for item in cited]] for text, cited in statements],
        read_ids=list(read_ids),
        input_ids=list(input_ids),
        provenance=provenance,
        window_start=since,
        expires_at=now + timedelta(hours=approval.valid_hours),
    )
    session.add(draft)
    await session.flush()
    await _emit(
        session,
        "prepare",
        draft,
        actor_user_id=ctx.principal.user_id,
        run_id=ctx.run_id,
        expires_at=draft.expires_at,
        input_ids=draft.input_ids,
    )
    ctx.skip("awaiting_approval", blocking=False)


async def serialize(session: AsyncSession, rule_id: uuid.UUID) -> None:
    """One run of the rule at a time prepares its draft, until its transaction ends."""
    await session.execute(
        select(func.pg_advisory_xact_lock(func.hashtextextended(f"{LOCK_PREFIX}{rule_id}", 0)))
    )


async def window_start(session: AsyncSession, rule_id: uuid.UUID) -> datetime | None:
    """Where the draft still waiting starts: what replaces it tells everything since, so
    that nothing it holds is lost when the run that prepared it counts as done."""
    return await session.scalar(
        select(AutomationPublication.window_start).where(
            AutomationPublication.rule_id == rule_id,
            AutomationPublication.state == PublicationState.PENDING,
        )
    )


async def waiting_inputs(session: AsyncSession, rule_id: uuid.UUID) -> set[uuid.UUID]:
    """What the run of the draft still waiting read itself: what replaces it reads it again.
    What that derives from is not read again: it is not what the draft tells."""
    inputs = await session.scalar(
        select(AutomationPublication.read_ids).where(
            AutomationPublication.rule_id == rule_id,
            AutomationPublication.state == PublicationState.PENDING,
        )
    )
    return set(inputs or ())


async def waiting_cited(session: AsyncSession, rule_id: uuid.UUID) -> set[uuid.UUID]:
    """What the statements of the draft still waiting tell of: what replaces it tells it too."""
    statements = await session.scalar(
        select(AutomationPublication.statements).where(
            AutomationPublication.rule_id == rule_id,
            AutomationPublication.state == PublicationState.PENDING,
        )
    )
    return {uuid.UUID(item) for _, cited in statements or () for item in cited}


async def withdraw(session: AsyncSession, rule_id: uuid.UUID) -> None:
    """The rule changed what it does: its waiting drafts are no longer what it would publish."""
    withdrawn = await session.scalars(
        update(AutomationPublication)
        .where(
            AutomationPublication.rule_id == rule_id,
            AutomationPublication.state == PublicationState.PENDING,
        )
        .values(state=PublicationState.WITHDRAWN, decided_at=datetime.now(UTC))
        .returning(AutomationPublication)
    )
    for draft in list(withdrawn):
        await _emit(session, "withdraw", draft)


async def expire_due(session: AsyncSession) -> int:
    """Close the drafts whose deadline passed; the caller commits."""
    due = (
        select(AutomationPublication.id)
        .where(
            AutomationPublication.state == PublicationState.PENDING,
            AutomationPublication.expires_at <= datetime.now(UTC),
        )
        .limit(EXPIRE_BATCH)
        .with_for_update(skip_locked=True)
        .scalar_subquery()
    )
    expired = list(
        await session.scalars(
            update(AutomationPublication)
            .where(AutomationPublication.id.in_(due))
            .values(state=PublicationState.EXPIRED, decided_at=datetime.now(UTC))
            .returning(AutomationPublication)
        )
    )
    for draft in expired:
        await _emit(session, "expire", draft)
    return len(expired)


def pending_drafts(principal: Principal):
    """The drafts waiting for the caller: theirs to approve, not yet expired."""
    return select(AutomationPublication).where(
        AutomationPublication.approver_id == principal.user_id,
        AutomationPublication.state == PublicationState.PENDING,
        AutomationPublication.expires_at > datetime.now(UTC),
    )


async def _pending(
    session: AsyncSession,
    principal: Principal,
    publication_id: uuid.UUID,
    *,
    approved: bool = False,
) -> AutomationPublication:
    """The caller's draft, locked, while it can still be decided; with ``approved`` also
    once they approved it, until it is published or fails."""
    draft = await session.scalar(
        select(AutomationPublication)
        .where(
            AutomationPublication.id == publication_id,
            AutomationPublication.approver_id == principal.user_id,
        )
        .with_for_update()
    )
    if (
        draft is None
        or await permissions.get_workspace_access(session, principal, draft.workspace_id) is None
    ):
        raise ApiError(404, "inbox.publication_not_found", "Draft not found")
    if approved and draft.state is PublicationState.APPROVED:
        return draft
    if draft.state is not PublicationState.PENDING:
        raise ApiError(409, "inbox.publication_decided", "This draft was already decided")
    await _unexpired(session, draft, datetime.now(UTC))
    return draft


async def _unexpired(session: AsyncSession, draft: AutomationPublication, now: datetime) -> None:
    """Close the locked draft and refuse the decision when its deadline passed at ``now``."""
    if draft.expires_at > now:
        return
    draft.state = PublicationState.EXPIRED
    draft.decided_at = now
    await _emit(session, "expire", draft)
    await session.commit()
    raise ApiError(409, "inbox.publication_expired", "This draft expired")


async def edits_destination(
    session: AsyncSession,
    approver: Principal,
    *,
    page_id: uuid.UUID | None,
    conversation_id: uuid.UUID | None,
) -> bool:
    """Whether the person is an editor where a digest goes: of its page, or of the project
    of its channel, which they read. Only then may they approve it."""
    if page_id is not None:
        found = await pages.find_page(session, approver, page_id)
        return (
            found is not None
            and found.page.trashed_at is None
            and found.access.role.at_least(Role.EDITOR)
        )
    if conversation_id is None:
        return False
    found_channel = await conversation_access.get_access(session, approver, conversation_id)
    if found_channel is None or found_channel.conversation.project_id is None:
        return False
    project = await permissions.get_project_access(
        session, approver, found_channel.conversation.project_id
    )
    return project is not None and project.role.at_least(Role.EDITOR)


async def _require_editor(
    session: AsyncSession, approver: Principal, draft: AutomationPublication
) -> None:
    if not await edits_destination(
        session, approver, page_id=draft.page_id, conversation_id=draft.conversation_id
    ):
        raise ApiError(
            403,
            "inbox.publication_not_editor",
            "Only an editor of where this draft goes can approve it",
        )


async def reject(session: AsyncSession, principal: Principal, publication_id: uuid.UUID) -> None:
    draft = await _pending(session, principal, publication_id)
    draft.state = PublicationState.REJECTED
    draft.decided_at = datetime.now(UTC)
    draft.decided_by = principal.user_id
    await _emit(session, "reject", draft)
    await session.commit()


async def approve(
    session: AsyncSession, principal: Principal, publication_id: uuid.UUID
) -> PublicationOutcome:
    """Approve the draft and publish it now, as its rule would have.

    The approval is committed with a job that publishes the draft should this request
    end before its outcome; approving again a draft approved but not finished finishes
    it, or waits for the publication in progress, and answers its outcome.
    """
    draft = await _pending(session, principal, publication_id, approved=True)
    if draft.state is PublicationState.PENDING:
        await _require_editor(session, principal, draft)
        # The moment of the decision, under the draft's lock: approved before its deadline.
        now = datetime.now(UTC)
        await _unexpired(session, draft, now)
        draft.state = PublicationState.APPROVED
        draft.decided_at = now
        draft.decided_by = principal.user_id
        await _emit(session, "approve", draft)
        await jobs.enqueue(
            session,
            PUBLISH_TASK,
            idempotency_key=f"{PUBLISH_TASK}:{draft.id}",
            delay=RECOVERY_DELAY,
            publication_id=draft.id,
        )
    await session.commit()
    return await finish(draft.id, principal)


def _outcome(draft: AutomationPublication | None) -> PublicationOutcome:
    if draft is not None and draft.state is PublicationState.PUBLISHED:
        return PublicationOutcome(state="published")
    if draft is not None and draft.state is PublicationState.FAILED:
        return PublicationOutcome(state="failed", reason=draft.reason)
    # Gone with its rule.
    return PublicationOutcome(state="failed", reason="rule_changed")


async def _receipt(publication_id: uuid.UUID, session: AsyncSession) -> None:
    """The draft is published: recorded with the change of the page that publishes it."""
    draft = await session.get_one(
        AutomationPublication, publication_id, with_for_update=True, populate_existing=True
    )
    if draft.state is PublicationState.APPROVED:
        draft.state = PublicationState.PUBLISHED
        await _emit(session, "publish", draft, reason=None)


async def finish(
    publication_id: uuid.UUID, approver: Principal | None = None
) -> PublicationOutcome:
    """Publish an approved draft once, with the checks of a run made under locks held
    until it is written or posted. Its outcome is committed with the message of a
    channel, and with the change of a page (:func:`_receipt`); a draft already finished
    answers its outcome. ``approver`` is the person who approved it, read again when
    not given (the job of a request that ended first).

    A guard transaction keeps the rule (``FOR NO KEY UPDATE``: its changes, disabling and
    change of owner wait), the tenancy and the grants of its owner and of the approver as
    they were checked; the write runs beside it, through the commits of a page's room.
    """
    from syna.automations import actions, engine

    async with SessionLocal() as guard, SessionLocal() as session:
        draft = await guard.get(AutomationPublication, publication_id)
        if draft is None or draft.state is not PublicationState.APPROVED:
            return _outcome(draft)
        if approver is None and draft.decided_by is not None:
            approver = await principal_of_user(guard, draft.decided_by)
        reason, owner = (
            await _check(guard, draft, approver)
            if approver is not None
            else ("approver_lost_access", None)
        )
        # Under the rule's lock: another publication of it may have finished it meanwhile.
        await guard.refresh(draft)
        if draft.state is not PublicationState.APPROVED:
            return _outcome(draft)
        if reason is None:
            assert owner is not None
            assert approver is not None
            rule = await session.get_one(AutomationRule, draft.rule_id)
            workspace = await session.get_one(Workspace, rule.workspace_id)
            ctx = await engine._context(session, rule, owner, workspace, ready=False, dry_run=False)
            # Published only with what the approver reads too.
            ctx.caller = approver
            try:
                await actions.publish_draft(
                    ctx,
                    await session.get_one(AutomationPublication, publication_id),
                    receipt=functools.partial(_receipt, publication_id),
                )
            except actions.SourcesChanged:
                reason = "sources_changed"
            except actions.BlockRemoved:
                reason = "block_removed"
            except Exception:
                logger.exception("Publishing the draft %s failed", publication_id)
                reason = "failed"
            else:
                if not ctx.written and set(ctx.skipped) - {"unchanged"}:
                    reason = "destination_unavailable"
            if reason is not None:
                await session.rollback()
        stored = await session.get(
            AutomationPublication, publication_id, populate_existing=True, with_for_update=True
        )
        # Unless the change of its page recorded it published.
        if stored is not None and stored.state is PublicationState.APPROVED:
            stored.state = PublicationState.FAILED if reason else PublicationState.PUBLISHED
            stored.reason = reason
            await _emit(
                session,
                "publish",
                stored,
                outcome="failure" if reason else "success",
                reason=reason,
            )
        outcome = _outcome(stored)
        await session.commit()
        await guard.commit()
        return outcome


async def _check(
    guard: AsyncSession, draft: AutomationPublication, approver: Principal
) -> tuple[Reason | None, Principal | None]:
    """Why the draft may not be published now, else None and the owner's access.

    Locks what it checks until ``guard`` ends: the tenancy, then the rule, then the
    grants of the owner and of the approver, then the project the page is in.
    """
    from syna.automations import engine

    unlocked = await guard.get(AutomationRule, draft.rule_id)
    if unlocked is None or not await permissions.lock_active_tenancy(
        guard, draft.workspace_id, unlocked.project_id
    ):
        return "rule_changed", None
    rule = await guard.get(
        AutomationRule,
        draft.rule_id,
        with_for_update={"key_share": True},
        populate_existing=True,
    )
    if (
        rule is None
        or rule.project_id != unlocked.project_id
        or not rule.enabled
        or rule.paused_at is not None
        or rule.definition_revision != draft.definition_revision
    ):
        return "rule_changed", None
    owner, _, _ = await engine.owner_access(guard, rule)
    if owner is None:
        return "owner_lost_access", None
    for person in (owner, approver):
        await permissions.lock_membership(guard, person, draft.workspace_id)
    # Again, now that their grants wait for the publication.
    owner, _, _ = await engine.owner_access(guard, rule)
    if owner is None:
        return "owner_lost_access", None
    # What started the run that prepared it would still start it.
    run = await guard.get(AutomationRun, draft.run_id) if draft.run_id is not None else None
    if not await engine.trigger_holds(guard, rule, run):
        return "sources_changed", None
    if draft.page_id is not None:
        # Where the page is now waits for the publication (a move, a level change, the
        # trash), whatever the rule's project: the approver edits it there until it is written.
        found = await pages.find_page(guard, approver, draft.page_id)
        if found is None:
            return "approver_lost_access", None
        try:
            await pages.lock_for_content(guard, found)
        except HTTPException:
            return "approver_lost_access", None
    if not await edits_destination(
        guard, approver, page_id=draft.page_id, conversation_id=draft.conversation_id
    ):
        return "approver_lost_access", None
    # What was read, as it was read: a source lowered since keeps the level it had.
    for reader in (owner, approver):
        if not await readable_by(guard, reader, draft):
            return "sources_changed", None
    definition = engine.definition_of(rule)
    if definition.action.type == "digest" and definition.action.rows:
        from syna.automations.database_rules import validate
        from syna.databases.access import lock_databases

        # The rows of a database, as a run checks them: its schema waits for the publication,
        # as changes of the project's tree do (its project is locked above).
        await lock_databases(guard, [definition.action.rows.database_id])
        try:
            await validate(guard, owner, draft.workspace_id, rule.project_id, definition)
        except (ApiError, HTTPException):
            return "rule_changed", None
        # Every row it tells of still matches its filters: the values of those rows wait
        # for the publication, tree changes on the project locked above.
        if await _rows_left(guard, owner, rule.project_id, definition.action.rows, draft):
            return "sources_changed", None
    return None, owner


async def _rows_left(
    session: AsyncSession,
    owner: Principal,
    project_id: uuid.UUID,
    bound: RuleRowScope,
    draft: AutomationPublication,
) -> bool:
    """Whether a row of the database the draft was prepared from no longer matches.

    The rows it read are share-locked first, by id, until the transaction ends: a change
    of their values (``update_row`` locks its row to write) waits for the publication."""
    from syna.automations.database_rules import matching_rows
    from syna.databases.models import DatabaseRow

    drafted = (
        select(Page.id)
        .join(MemoryItem, cast(Page.id, String) == MemoryItem.external_id)
        .where(
            MemoryItem.id.in_(draft.read_ids),
            MemoryItem.kind == MemoryKind.PAGE,
            Page.parent_id == bound.database_id,
            Page.kind == PageKind.ROW,
        )
    )
    await session.execute(
        select(DatabaseRow.id)
        .where(DatabaseRow.id.in_(drafted))
        .order_by(DatabaseRow.id)
        .with_for_update(read=True)
    )
    matching = matching_rows(owner, project_id, bound).with_only_columns(Page.id)
    left = await session.scalar(drafted.where(Page.id.not_in(matching)).limit(1))
    return left is not None


async def readable_by(
    session: AsyncSession, principal: Principal, draft: AutomationPublication
) -> bool:
    """Whether the person reads everything the draft was prepared from: each input as it
    is now and as it was when it was read (a source lowered since keeps its old level)."""
    needed = set(draft.input_ids) | {
        uuid.UUID(item) for _, cited in draft.statements for item in cited
    }
    readable = await search.readable_now(
        session, principal, needed, workspace_ids=[draft.workspace_id]
    )
    return (
        readable.keys() == needed
        and await recorded_sources_readable(session, principal, draft.provenance)
        and not await people_lost(session, [principal], draft.provenance)
    )


async def shown_drafts(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID | None,
    hidden: list[uuid.UUID] | None,
) -> dict[uuid.UUID, InboxPublication]:
    """Every draft waiting for the caller, as the inbox shows it now: what it shows changes
    when a source, the rule or the destination does, not only when a draft comes or goes."""
    stmt = pending_drafts(principal).with_only_columns(AutomationPublication.id)
    if workspace_id is not None:
        stmt = stmt.where(AutomationPublication.workspace_id == workspace_id)
    if hidden:
        stmt = stmt.where(AutomationPublication.id.not_in(hidden))
    ids = list(await session.scalars(stmt))
    return {card.id: card for card in await inbox_items(session, principal, ids)} if ids else {}


async def inbox_items(
    session: AsyncSession, principal: Principal, ids: list[uuid.UUID]
) -> list[InboxPublication]:
    """The caller's drafts among ``ids``, with only what they can read of them."""
    from syna.automations.service import rule_visible

    rows = (
        await session.execute(
            select(AutomationPublication, AutomationRule, User.name)
            .join(AutomationRule, AutomationRule.id == AutomationPublication.rule_id)
            .join(User, User.id == AutomationPublication.approver_id)
            .where(
                AutomationPublication.id.in_(ids),
                AutomationPublication.approver_id == principal.user_id,
            )
        )
    ).all()
    result = []
    for draft, rule, approver_name in rows:
        destination = project_slug = None
        if draft.target == "page":
            assert draft.page_id is not None
            found = await pages.find_page(session, principal, draft.page_id)
            if found is not None and found.page.trashed_at is None:
                destination = found.page.title or ""
                project_slug = await session.scalar(
                    select(Project.slug).where(Project.id == found.page.project_id)
                )
        else:
            assert draft.conversation_id is not None
            access = await conversation_access.get_access(session, principal, draft.conversation_id)
            if access is not None:
                destination = access.conversation.name
        # Out of reach now: the card says nothing of the rule, the page or the channel.
        named = destination is not None and await rule_visible(session, principal, rule)
        statements = [
            PublicationStatement(text=text, source_ids=[uuid.UUID(i) for i in cited])
            for text, cited in draft.statements
        ]
        withheld = not named or not await readable_by(session, principal, draft)
        result.append(
            InboxPublication(
                id=draft.id,
                workspace_id=draft.workspace_id,
                rule_id=draft.rule_id if named else None,
                rule_name=rule.name if named else None,
                title=draft.title if named else None,
                target=draft.target,
                destination_id=(draft.page_id or draft.conversation_id) if named else None,
                destination=destination if named else None,
                project_slug=project_slug if named else None,
                approver_id=principal.user_id,
                approver=approver_name,
                statements=[] if withheld else statements,
                withheld=withheld,
                created_at=draft.created_at,
                expires_at=draft.expires_at,
            )
        )
    return result
