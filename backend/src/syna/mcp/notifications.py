"""The caller's scoped notification centre."""

from collections import Counter, defaultdict
from typing import Self

from pydantic import Field, model_validator
from sqlalchemy import select

from syna import permissions
from syna.errors import ApiError
from syna.mcp.tools import Arguments, Call, Id, Outcome, ToolError, _audit_write, tool
from syna.notifications import service
from syna.notifications.models import Notification


class ListNotifications(Arguments):
    workspace_id: Id | None = None
    unread: bool = False
    before: Id | None = Field(default=None, description="Continue before the last notification id.")
    limit: int = Field(default=30, ge=1, le=100)


@tool(
    "list_notifications",
    ListNotifications,
    target="notification",
    description=(
        "Read your visible notifications, newest first, with unread counts by workspace. Use "
        "before to continue."
    ),
)
async def list_notifications(call: Call, args: ListNotifications) -> Outcome:
    async def read() -> tuple[service.NotificationList, service.NotificationCounts]:
        page = await service.list_notifications(
            call.session,
            call.principal,
            workspace_id=args.workspace_id,
            unread_only=args.unread,
            before=args.before,
            limit=args.limit,
            targets=True,
        )
        counts = await service.counts(call.session, call.principal, args.workspace_id)
        return page, counts

    page, counts = await read()

    async def unchanged() -> None:
        try:
            current = await read()
        except ApiError as exc:
            raise ToolError(exc.code, str(exc.detail)) from exc
        if current != (page, counts):
            raise ToolError(
                "server.busy", "Notifications changed. Read the notification list again."
            )

    call.authorization.guard(unchanged)
    lines = [f"{counts.total} unread notifications."]
    lines.extend(
        f"Workspace {entry.workspace_id}: {entry.unread} unread." for entry in counts.workspaces
    )
    for item in page.items:
        level = f", level {item.level_rank}" if item.level_rank is not None else ""
        state = "read" if item.read_at else "unread"
        lines.append(
            f"- {item.kind} [{item.place or item.source.type}, {state}{level}] "
            f"id={item.id} {item.path}\n  {item.excerpt or ''}"
        )
        lines.extend(
            f"  mentioned you before you joined: {place.title or place.kind} {place.path}"
            for place in item.places
        )
    if page.has_more and page.items:
        lines.append(f"More: before={page.items[-1].id}")
    return Outcome(
        {**page.model_dump(mode="json"), "counts": counts.model_dump(mode="json")}, "\n".join(lines)
    )


class MarkNotificationsRead(Arguments):
    workspace_id: Id | None = None
    ids: list[Id] | None = Field(default=None, min_length=1, max_length=100)
    all: bool = Field(
        default=False, description="Mark every visible notification in scope as read."
    )

    @model_validator(mode="after")
    def select_notifications(self) -> Self:
        if self.all == (self.ids is not None):
            raise ValueError("Provide either ids or all=true")
        return self


@tool(
    "mark_notifications_read",
    MarkNotificationsRead,
    target="notification",
    writes=True,
    description=(
        "Mark your visible notifications read. Give specific ids or all=true, optionally "
        "limited to a workspace. Returns the number changed."
    ),
)
async def mark_notifications_read(call: Call, args: MarkNotificationsRead) -> Outcome:
    filters = []
    if args.workspace_id is not None:
        await permissions.require_workspace_access(
            call.session, call.principal, args.workspace_id, permissions.Role.GUEST
        )
        filters.append(Notification.workspace_id == args.workspace_id)
    if args.ids is not None:
        filters.append(Notification.id.in_(args.ids))
    changed = await service.mark_matching_read(call.session, call.principal, *filters, targets=True)
    by_source = defaultdict(list)
    for row in changed:
        by_source[row.source_type].append(row.id)
    for kind, ids in by_source.items():
        [visible] = service.visible(call.principal, args.workspace_id, only=kind, targets=True)
        call.authorization.recheck(
            select(Notification.id).where(Notification.id.in_(ids), visible), [(i,) for i in ids]
        )
    counts = Counter(row.workspace_id for row in changed)
    for workspace_id, count in counts.items() or [(args.workspace_id, 0)]:
        await _audit_write(
            call,
            workspace_id=workspace_id,
            target_type="user",
            target_id=call.principal.user_id,
            updated=count,
        )
    return Outcome({"updated": len(changed)}, f"Marked {len(changed)} notifications as read.")
