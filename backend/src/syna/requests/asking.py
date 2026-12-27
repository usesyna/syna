"""From an address nobody opened to a request, and how a request ends by itself."""

import logging
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, jobs, permissions, weblinks
from syna.audiences.models import Audience
from syna.db import matches_ids
from syna.messaging.models import ConversationMember
from syna.pages.models import Page
from syna.permissions import Role
from syna.ratelimit import RateLimiter
from syna.requests import notices, things
from syna.requests.models import AccessRequest, RequestStatus, ThingKind
from syna.workspaces import access
from syna.workspaces.models import Project, ProjectMember, Workspace, WorkspaceMember

logger = logging.getLogger("syna.requests")

ASK = "requests.ask"
CLOSE = "requests.close"

NOTE_MAX = 500
#: Counted before anything is looked for, so the answer says nothing of what there is.
hourly = RateLimiter(10, 3600.0)
MAX_OPEN = 20
#: After a no, asking again for the same thing reaches nobody for a while.
AFTER_A_NO = timedelta(days=30)
KEPT = timedelta(days=90)
#: A request nobody answers ends by then. Who asked is not told: they may ask again.
UNANSWERED = timedelta(days=60)

_KINDS = {
    "page": ThingKind.PAGE,
    "whiteboard": ThingKind.WHITEBOARD,
    "memory": ThingKind.MEMORY_ITEM,
    "conversation": ThingKind.CONVERSATION,
}


async def _find(session: AsyncSession, path: str):
    named = weblinks.asked_for(path)
    if named is None:
        return None
    if named[0] == "project":
        _, workspace, project = named
        target_id = await session.scalar(
            select(Project.id)
            .join(Workspace, Workspace.id == Project.workspace_id)
            .where(Workspace.slug == workspace, Project.slug == project)
        )
        return await things.placed(session, ThingKind.PROJECT, target_id) if target_id else None
    return await things.placed(session, _KINDS[named[0]], named[1])


async def ask(session: AsyncSession, user_id: uuid.UUID, path: str, note: str | None) -> None:
    """Open a request for what the address shows, or join the one that is open. Nothing is
    said to anyone when it is not there, when they read it already, or when nobody may give
    it to them."""
    found = await _find(session, path)
    if found is None:
        return
    kind, target_id, workspace_id, _ = found
    mine = [
        AccessRequest.user_id == user_id,
        AccessRequest.kind == kind,
        AccessRequest.target_id == target_id,
    ]
    is_open = AccessRequest.status == RequestStatus.OPEN
    # The membership is locked before the request, here as by who answers and by who removes the
    # person. Of two who ask at once, the second finds the request of the first.
    member = await session.scalar(
        select(WorkspaceMember)
        .where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == user_id,
            permissions.HAS_ACCESS,
        )
        .with_for_update(key_share=True)
    )
    if member is None or await things.reads(session, user_id, kind, target_id):
        return
    refused = await session.scalar(
        select(AccessRequest.id)
        .where(
            *mine,
            AccessRequest.status == RequestStatus.DECLINED,
            AccessRequest.decided_at > func.now() - AFTER_A_NO,
        )
        .limit(1)
    )
    if refused is not None:
        return
    joined = await session.scalar(select(AccessRequest.id).where(*mine, is_open))
    if joined is not None:
        if note:
            await session.execute(
                update(AccessRequest)
                .where(AccessRequest.id == joined, is_open)
                # When it was looked at last does not change: it keeps its turn.
                .values(note=note, updated_at=AccessRequest.updated_at)
            )
        return
    waiting = await session.scalar(
        select(func.count()).where(
            AccessRequest.workspace_id == workspace_id, AccessRequest.user_id == user_id, is_open
        )
    )
    if (waiting or 0) >= MAX_OPEN:
        return
    request = await session.scalar(
        insert(AccessRequest)
        .values(
            workspace_id=workspace_id, user_id=user_id, kind=kind, target_id=target_id, note=note
        )
        .on_conflict_do_nothing()
        .returning(AccessRequest)
    )
    if request is None:
        return
    if not await tell(session, request):
        # Nobody can answer it.
        await session.delete(request)
        return
    await record(session, request, "create", actor_id=user_id)


async def record(
    session: AsyncSession, request: AccessRequest, verb: str, *, actor_id: uuid.UUID | None = None
) -> None:
    """In the log about the thing itself: who cannot open it does not see the line."""
    await events.emit(
        session,
        f"access_request.{verb}",
        workspace_id=request.workspace_id,
        target_type=request.kind,
        target_id=request.target_id,
        metadata={"user_id": request.user_id},
        actor_user_id=actor_id,
    )


async def _who_answers(session: AsyncSession, request: AccessRequest) -> set[uuid.UUID]:
    """Who answers for the thing and is nearest to it: its own admins, or those of the
    workspace when it has none."""
    placed = await things.placed(session, request.kind, request.target_id)
    if placed is None:
        return set()
    _, target_id, workspace_id, project_id = placed
    near = set(
        await session.scalars(
            select(ProjectMember.user_id).where(
                ProjectMember.project_id == project_id,
                ProjectMember.role == Role.ADMIN,
                access.not_ended(ProjectMember.valid_until),
            )
        )
    )
    if request.kind is ThingKind.PAGE:
        owner = await session.scalar(
            select(Audience.page_owner_id)
            .join(Page, Page.audience_id == Audience.id)
            .where(Page.id == target_id)
        )
        near |= {owner} if owner else set()
    elif request.kind is ThingKind.CONVERSATION:
        near |= set(
            await session.scalars(
                select(ConversationMember.user_id).where(
                    ConversationMember.conversation_id == target_id, ConversationMember.is_manager
                )
            )
        )
    # A clearance is raised by the owners.
    above = await notices.above_their_clearance(session, request)
    admins = set(
        await session.scalars(
            permissions.workspace_members_with_access(workspace_id)
            .with_only_columns(WorkspaceMember.user_id)
            .where(WorkspaceMember.role.in_((Role.OWNER,) if above else things.ADMINS))
        )
    )
    able = await notices.source.readers(session, workspace_id, request.id, near)
    if able and not above:
        return able
    return able | await notices.source.readers(session, workspace_id, request.id, admins)


async def tell(session: AsyncSession, request: AccessRequest) -> bool:
    """Notify who answers, those who came later too; false when nobody can."""
    who = await _who_answers(session, request)
    if who:
        await notices.asked(session, request, who)
    return bool(who)


# --- Requests that end by themselves -------------------------------------------


async def end(
    session: AsyncSession,
    request: AccessRequest,
    status: RequestStatus,
    decided_by_id: uuid.UUID | None = None,
) -> None:
    request.status = status
    request.note = None
    request.decided_by_id = decided_by_id
    request.decided_at = datetime.now(UTC)
    await session.flush()


async def close(session: AsyncSession, request_id: uuid.UUID) -> bool:
    """End a request nobody needs to answer any more; whether it did."""
    request = await session.scalar(
        select(AccessRequest)
        .where(AccessRequest.id == request_id, AccessRequest.status == RequestStatus.OPEN)
        .with_for_update(skip_locked=True)
    )
    if request is None:
        return False
    member = await session.scalar(
        select(WorkspaceMember.id).where(
            WorkspaceMember.workspace_id == request.workspace_id,
            WorkspaceMember.user_id == request.user_id,
            permissions.HAS_ACCESS,
        )
    )
    placed = await things.placed(session, request.kind, request.target_id)
    if (
        request.created_at > datetime.now(UTC) - UNANSWERED
        and member is not None
        and placed is not None
        and placed[2] == request.workspace_id
        and not await things.reads(session, request.user_id, request.kind, request.target_id)
    ):
        return False
    await end(session, request, RequestStatus.CLOSED)
    await record(session, request, "close")
    return True


async def next_to_look_at(session: AsyncSession, limit: int) -> list[uuid.UUID]:
    """The open requests looked at the longest ago, marked as looked at now."""
    longest_ago = (
        select(AccessRequest.id)
        .where(AccessRequest.status == RequestStatus.OPEN)
        .order_by(AccessRequest.updated_at, AccessRequest.id)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    return list(
        await session.scalars(
            update(AccessRequest)
            .where(AccessRequest.id.in_(longest_ago))
            .values(updated_at=func.now())
            .returning(AccessRequest.id)
            .execution_options(synchronize_session=False)
        )
    )


async def forget_old(session: AsyncSession) -> None:
    # Those of somebody who is being removed go with them.
    old = (
        select(AccessRequest.id)
        .where(
            AccessRequest.status != RequestStatus.OPEN,
            AccessRequest.decided_at < func.now() - KEPT,
        )
        .with_for_update(skip_locked=True)
    )
    await session.execute(delete(AccessRequest).where(AccessRequest.id.in_(old)))


async def _on_access(session: AsyncSession, event: events.Event) -> None:
    """Looked at again once their access is saved."""
    people = [uuid.UUID(str(user_id)) for user_id in event.payload.get("access_user_ids", ())]
    if event.action == "conversation_member.add" and event.metadata.get("user_id"):
        people = [uuid.UUID(str(event.metadata["user_id"]))]
    for request_id in await session.scalars(
        select(AccessRequest.id).where(
            AccessRequest.workspace_id == event.workspace_id,
            matches_ids(AccessRequest.user_id, people),
            AccessRequest.status == RequestStatus.OPEN,
        )
    ):
        await jobs.enqueue(
            session, CLOSE, request_id=request_id, idempotency_key=f"{CLOSE}:{request_id}"
        )


events.subscribe(_on_access, actions=["access.settled", "conversation_member.add"])
