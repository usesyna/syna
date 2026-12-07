"""Comments in the notification centre (``syna.notifications``).

Pages and memory items are sources of notifications, read through
``syna.comments.targets`` with the access of each person. Comment notifications come from
the events of ``syna.comments.service``, whose ``recipient_ids`` are already
limited to the people who can read the target:

* ``comment_mention``: mentioned in a comment;
* ``comment_reply``: a reply in a thread one opened or commented in;
* ``comment_thread_opened``: a thread opened on something one created;
* ``comment_thread_resolved``: a thread one took part in, or on something one
  created, was resolved.

A deleted comment, a deleted thread and a purged target take their
notifications with them.
"""

import uuid
from collections.abc import Collection
from typing import Any

from sqlalchemy import Select, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from syna import derived, events, permissions, weblinks
from syna.comments import targets
from syna.comments.models import Comment, CommentThread
from syna.memory import access
from syna.memory.models import MemoryItem, MemoryKind
from syna.notifications import registry
from syna.notifications.models import Notification
from syna.notifications.registry import Notice, Ref, Rendered
from syna.pages import verification
from syna.pages.models import Page
from syna.pages.service import visible_pages
from syna.permissions import Principal
from syna.workspaces.models import Project, Workspace

EXCERPT_LENGTH = 280


def plain_text(body: list[dict[str, Any]] | None) -> str:
    """The text of a comment: its words, mentions of people as ``@``."""
    parts = []
    for node in body or []:
        if node.get("type") == "text":
            parts.append(str(node.get("text", "")))
        elif node.get("type") == "hardBreak":
            parts.append("\n")
        elif node.get("type") == "userMention":
            parts.append("@")
    return "".join(parts).strip()


class _TargetSource:
    """A kind of comment target as a source of notifications."""

    def __init__(self, name: str) -> None:
        self.name = name

    def tenancy(self) -> Select:
        if self.name == "page":
            return select(Page.id, Page.workspace_id, Page.project_id)
        inputs = derived.item_inputs
        tenancies = (
            select(MemoryItem.id, MemoryItem.workspace_id, MemoryItem.project_id)
            .union(
                select(inputs.c.item_id, Project.workspace_id, Project.id).join(
                    Project, Project.id == inputs.c.project_id
                )
            )
            .subquery()
        )
        return select(tenancies.c.id, tenancies.c.workspace_id, tenancies.c.project_id)

    def readable(self, principal: Principal, workspace_id: uuid.UUID | None) -> Select:
        if self.name == "page":
            stmt = (
                visible_pages(principal).with_only_columns(Page.id).where(Page.trashed_at.is_(None))
            )
            if workspace_id is not None:
                stmt = stmt.where(Page.workspace_id == workspace_id)
            return stmt
        scope = permissions.access_scope_cte(principal, workspace_id=workspace_id)
        return (
            select(MemoryItem.id)
            .join(scope, access.readable(principal, scope))
            .where(access.evidence_readable(principal, scope))
            .where(MemoryItem.kind != MemoryKind.PAGE)
        )

    def delivery_visible(self, principal: Principal):
        if self.name != "page":
            return true()
        from syna.databases.tasks import current_due_reminder

        return or_(Notification.target_type != "assignment_due", current_due_reminder(principal))

    async def readers(
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        source_id: uuid.UUID,
        user_ids: Collection[uuid.UUID],
    ) -> set[uuid.UUID]:
        found: set[uuid.UUID] = set()
        for user_id in user_ids:
            # Who can read it, whatever the credential they will use later.
            principal = Principal(user_id=user_id, two_step_verified=True)
            target = (await targets.find(session, principal, self.name, [source_id])).get(source_id)
            if target is not None and target.workspace_id == workspace_id:
                found.add(user_id)
        return found

    async def silenced(
        self, session: AsyncSession, source_id: uuid.UUID, user_ids: Collection[uuid.UUID]
    ) -> set[uuid.UUID]:
        return set()

    async def render(
        self, session: AsyncSession, principal: Principal, notifications: list
    ) -> dict[uuid.UUID, Rendered]:
        ids = {notification.source_id for notification in notifications}
        found = await targets.find(session, principal, self.name, ids)
        if not found:
            return {}
        expiry_pages = {
            n.source_id
            for n in notifications
            if n.target_type == "page_verification" and n.source_id in found
        }
        current_expiries = {}
        if self.name == "page" and expiry_pages:
            rows = await session.execute(
                visible_pages(principal)
                .with_only_columns(Page.id, Page.verified_at, Page.owner_assignment_id)
                .where(
                    Page.id.in_(expiry_pages),
                    Page.trashed_at.is_(None),
                    Page.owner_id == principal.user_id,
                    verification.expired(),
                )
            )
            current_expiries = {
                page_id: verification.expiry_notice_id(page_id, verified_at, assignment_id)
                for page_id, verified_at, assignment_id in rows
            }
        due_ids = {n.id for n in notifications if n.target_type == "assignment_due"}
        if due_ids:
            due_ids = set(
                await session.scalars(
                    select(Notification.id).where(
                        Notification.id.in_(due_ids),
                        Notification.user_id == principal.user_id,
                        self.delivery_visible(principal),
                    )
                )
            )
        visible_threads = select(CommentThread.id).where(
            CommentThread.target_type == self.name,
            CommentThread.target_id.in_(self.readable(principal, None)),
        )
        slugs = dict(
            (
                await session.execute(
                    select(Workspace.id, Workspace.slug).where(
                        Workspace.id.in_({target.workspace_id for target in found.values()})
                    )
                )
            ).all()
        )
        projects = dict(
            (
                await session.execute(
                    select(Project.id, Project.slug).where(
                        Project.id.in_({target.project_id for target in found.values()})
                    )
                )
            ).all()
        )
        comment_ids = {n.target_id for n in notifications if n.target_type == "comment"}
        bodies = dict(
            (
                await session.execute(
                    select(Comment.id, Comment.body).where(
                        Comment.id.in_(comment_ids),
                        Comment.deleted_at.is_(None),
                        Comment.thread_id.in_(visible_threads),
                    )
                )
            ).all()
        )
        threads = set(
            await session.scalars(
                visible_threads.where(
                    CommentThread.id.in_({n.thread_id for n in notifications if n.thread_id})
                )
            )
        )
        rendered: dict[uuid.UUID, Rendered] = {}
        for notification in notifications:
            target = found.get(notification.source_id)
            if target is None:
                continue
            if notification.target_type == "assignment_due" and notification.id not in due_ids:
                continue
            if notification.target_type == "page_verification":
                if (
                    notification.user_id != principal.user_id
                    or current_expiries.get(target.id) != notification.target_id
                ):
                    continue
            elif (
                notification.target_type != "row_reminder"
                and notification.thread_id is not None
                and notification.thread_id not in threads
            ):
                continue
            excerpt = None
            if notification.target_type == "comment":
                if notification.target_id not in bodies:
                    continue
                excerpt = plain_text(bodies[notification.target_id])[:EXCERPT_LENGTH] or None
            slug = slugs[target.workspace_id]
            if self.name == "page":
                path = weblinks.page(
                    slug,
                    projects[target.project_id],
                    target.id,
                    comment_thread_id=notification.thread_id,
                )
            else:
                path = weblinks.memory_item(
                    slug, target.id, comment_thread_id=notification.thread_id
                )
            rendered[notification.id] = Rendered(
                place=target.title or None, excerpt=excerpt, path=path, level_rank=target.level_rank
            )
        return rendered


registry.register_source(_TargetSource("page"))
registry.register_source(_TargetSource("memory_item"))


def _notice(event: events.Event, kind: str, user_ids: Collection[uuid.UUID]) -> Notice:
    payload = event.payload
    comment_id = payload.get("comment_id")
    thread_id = uuid.UUID(payload["thread_id"])
    return Notice(
        kind=kind,
        workspace_id=event.workspace_id,
        user_ids=user_ids,
        source=Ref(payload["target_type"], uuid.UUID(payload["target_id"])),
        target=Ref("comment", uuid.UUID(comment_id))
        if comment_id
        else Ref("comment_thread", thread_id),
        actor_id=uuid.UUID(payload["actor_id"]) if payload.get("actor_id") else None,
        thread_id=thread_id,
    )


def _recipients(event: events.Event) -> set[uuid.UUID]:
    return {uuid.UUID(value) for value in event.payload.get("recipient_ids") or ()}


_KINDS = {
    "comment.mention": "comment_mention",
    "comment.reply": "comment_reply",
    "comment_thread.create": "comment_thread_opened",
}


@registry.on(*_KINDS)
async def _commented(session: AsyncSession, event: events.Event) -> list[Notice]:
    return [_notice(event, _KINDS[event.action], _recipients(event))]


@registry.on("comment_thread.resolve")
async def _resolved(session: AsyncSession, event: events.Event) -> list[Notice]:
    """The participants, and who created the target: the event names the participants."""
    recipients = _recipients(event)
    payload = event.payload
    model = Page if payload["target_type"] == "page" else MemoryItem
    owner_column = Page.created_by_id if model is Page else MemoryItem.created_by_user_id
    owner = await session.scalar(
        select(owner_column).where(model.id == uuid.UUID(payload["target_id"]))
    )
    if owner is not None:
        recipients.add(owner)
    return [_notice(event, "comment_thread_resolved", recipients)]


async def _forget_comment(session: AsyncSession, event: events.Event) -> None:
    if event.target_id is not None:
        await registry.forget(session, target=Ref("comment", uuid.UUID(event.target_id)))
    if event.metadata.get("thread_deleted"):
        await registry.forget(session, thread_id=uuid.UUID(str(event.metadata["thread_id"])))


async def _forget_page(session: AsyncSession, event: events.Event) -> None:
    for page_id in event.payload.get("page_ids") or [event.target_id]:
        if page_id is not None:
            await registry.forget(session, source=Ref("page", uuid.UUID(str(page_id))))


async def _forget_item(session: AsyncSession, event: events.Event) -> None:
    if event.target_id is not None:
        await registry.forget(session, source=Ref("memory_item", uuid.UUID(event.target_id)))


events.subscribe(_forget_comment, actions=["comment.delete"])
events.subscribe(_forget_page, actions=["page.purge"])
events.subscribe(_forget_item, actions=["memory_item.purge"])
