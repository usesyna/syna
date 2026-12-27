"""Reversible deletion of workspaces and projects."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import Select, delete, func, literal, or_, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, jobs, mail, permissions, realtime
from syna.ask import conversations as ask_conversations
from syna.auth.models import PersonalAccessToken, User, UserKind
from syna.automations import provenance
from syna.automations.models import AutomationRule
from syna.config import get_settings
from syna.connections.service import list_connections
from syna.db import Base
from syna.errors import ApiError
from syna.exports import service as exports
from syna.exports.models import Export
from syna.memory.models import MemoryItem
from syna.messaging.access import readable_conversations
from syna.messaging.integration_models import Bot, BotDelivery
from syna.messaging.messages import attachment_visible
from syna.messaging.models import Conversation, MessageAttachment
from syna.notifications import email as notification_email
from syna.pages.models import Page, PageKind
from syna.pages.service import visible_pages
from syna.storage.backend import get_storage
from syna.storage.models import Attachment
from syna.whiteboards.models import Whiteboard
from syna.whiteboards.service import visible_whiteboards
from syna.workspaces import hold, service
from syna.workspaces.models import (
    FactReviewMode,
    Invite,
    MembershipStatus,
    Project,
    ProjectVisibility,
    Role,
    Workspace,
    WorkspaceKind,
    WorkspaceMember,
)

RETENTION = timedelta(days=30)
TrashKind = Literal["workspace", "project"]
Target = Workspace | Project


class DefaultProjectOption(BaseModel):
    id: uuid.UUID
    name: str


class TrashSummary(BaseModel):
    name: str
    projects: int | None
    pages: int
    databases: int
    whiteboards: int
    sources: int
    conversations: int
    files: int
    file_bytes: int
    members: int
    last_company_workspace: bool = False
    default_project_options: list[DefaultProjectOption] | None = None


class TrashConfirmation(BaseModel):
    name: str
    confirm_last_company_workspace: bool = False
    new_default_project_id: uuid.UUID | None = None


class TrashEntry(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    kind: TrashKind
    name: str
    icon: str | None
    trashed_at: datetime
    purge_at: datetime


class ServerTrashEntry(TrashEntry):
    owners: list[str]
    size_bytes: int


def _model(kind: TrashKind) -> type[Workspace] | type[Project]:
    return Workspace if kind == "workspace" else Project


def _workspace_id(target: Target) -> uuid.UUID:
    return target.workspace_id if isinstance(target, Project) else target.id


def _entry(target: Target) -> TrashEntry:
    assert target.trashed_at is not None
    return TrashEntry(
        id=target.id,
        workspace_id=_workspace_id(target),
        kind="project" if isinstance(target, Project) else "workspace",
        name=target.name,
        icon=target.icon,
        trashed_at=target.trashed_at,
        purge_at=target.trashed_at + RETENTION,
    )


def _not_found() -> ApiError:
    return ApiError(404, "trash.not_found", "Trash entry not found")


async def _authorize(
    session: AsyncSession,
    principal: permissions.Principal,
    kind: TrashKind,
    target_id: uuid.UUID,
) -> None:
    permissions.ensure_browser_session(principal)
    if kind == "workspace":
        await permissions.require_workspace_access(session, principal, target_id, Role.OWNER)
    else:
        project = await permissions.require_project_access(session, principal, target_id)
        await permissions.require_workspace_access(
            session, principal, project.workspace_id, Role.OWNER
        )


async def _active_target(
    session: AsyncSession,
    principal: permissions.Principal,
    kind: TrashKind,
    target_id: uuid.UUID,
    *,
    lock: bool = False,
) -> Target:
    await _authorize(session, principal, kind, target_id)
    model = _model(kind)
    stmt = select(model).where(model.id == target_id, model.trashed_at.is_(None))
    if lock:
        # Workspace first, including when two projects are changed concurrently.
        workspace_id = (
            select(Project.workspace_id).where(Project.id == target_id).scalar_subquery()
            if kind == "project"
            else target_id
        )
        await session.execute(
            select(Workspace.id).where(Workspace.id == workspace_id).with_for_update(key_share=True)
        )
        await _authorize(session, principal, kind, target_id)
        stmt = stmt.with_for_update(key_share=True).execution_options(populate_existing=True)
    target = await session.scalar(stmt)
    if target is None:
        raise _not_found()
    if isinstance(target, Workspace) and target.kind == WorkspaceKind.PERSONAL:
        raise ApiError(409, "trash.personal_workspace", "A personal workspace cannot be deleted")
    return target


def _default_project_options(principal: permissions.Principal, project: Project) -> Select:
    scope = permissions.access_scope_cte(principal, workspace_id=project.workspace_id)
    return (
        select(Project)
        .join(scope, scope.c.project_id == Project.id)
        .where(
            Project.id != project.id,
            Project.archived_at.is_(None),
            scope.c.role.in_([Role.OWNER, Role.ADMIN]),
        )
        .order_by(Project.updated_at.desc(), Project.id)
    )


async def _last_company(
    session: AsyncSession, principal: permissions.Principal, workspace_id: uuid.UUID
) -> bool:
    # Ownership for the warning is independent of a session's two-step verification.
    other = await session.scalar(
        select(Workspace.id)
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
        .where(
            WorkspaceMember.user_id == principal.user_id,
            WorkspaceMember.role == Role.OWNER,
            WorkspaceMember.status == MembershipStatus.ACTIVE,
            Workspace.trashed_at.is_(None),
            Workspace.kind == WorkspaceKind.COMPANY,
            Workspace.id != workspace_id,
        )
        .limit(1)
    )
    return other is None


async def summary(
    session: AsyncSession, principal: permissions.Principal, kind: TrashKind, target_id: uuid.UUID
) -> TrashSummary:
    target = await _active_target(session, principal, kind, target_id)
    workspace_id = _workspace_id(target)
    project_id = target.id if isinstance(target, Project) else None
    page_rows = (
        visible_pages(principal, project_id=project_id)
        .where(Page.workspace_id == workspace_id, Page.trashed_at.is_(None))
        .with_only_columns(Page.kind)
    ).subquery()
    page_counts = dict(
        (
            await session.execute(select(page_rows.c.kind, func.count()).group_by(page_rows.c.kind))
        ).all()
    )
    boards = visible_whiteboards(principal, project_id=project_id).where(
        Whiteboard.workspace_id == workspace_id, Whiteboard.trashed_at.is_(None)
    )
    conversations = readable_conversations(principal, workspace_id=workspace_id)
    if project_id is not None:
        conversations = conversations.where(Conversation.project_id == project_id)
    conversation_ids = conversations.with_only_columns(Conversation.id).subquery()
    scope = permissions.access_scope(
        principal, workspace_id=workspace_id, project_id=project_id
    ).cte("trash_attachment_scope")
    project_files = select(Attachment.id).join(
        scope,
        permissions.content_visible(
            principal,
            scope,
            Attachment.project_id,
            Attachment.level_rank,
            audience_id=Attachment.audience_id,
        ),
    )
    message_files = select(MessageAttachment.attachment_id).where(
        MessageAttachment.conversation_id.in_(select(conversation_ids.c.id)),
        attachment_visible(principal.user_id),
        MessageAttachment.attachment_id == Attachment.id,
    )
    files, file_bytes = (
        await session.execute(
            select(func.count(), func.coalesce(func.sum(Attachment.size_bytes), 0))
            .select_from(Attachment)
            .where(
                Attachment.trashed_at.is_(None),
                or_(Attachment.id.in_(project_files), message_files.exists()),
            )
        )
    ).one()
    sources = await list_connections(session, principal, workspace_id=workspace_id)
    if project_id is None:
        members = (
            select(WorkspaceMember.user_id)
            .join(User, User.id == WorkspaceMember.user_id)
            .where(
                WorkspaceMember.workspace_id == workspace_id,
                permissions.HAS_ACCESS,
            )
        )
    else:
        overview = permissions.workspace_access_overview(workspace_id).subquery()
        members = select(overview.c.user_id).where(overview.c.project_id == project_id)
    options = None
    if isinstance(target, Project) and target.is_default:
        options = [
            DefaultProjectOption(id=row.id, name=row.name)
            for row in await session.scalars(_default_project_options(principal, target))
        ]
    return TrashSummary(
        name=target.name,
        projects=(
            await session.scalar(select(func.count()).select_from(scope))
            if project_id is None
            else None
        ),
        pages=page_counts.get(PageKind.DOC, 0) + page_counts.get(PageKind.HTML, 0),
        databases=page_counts.get(PageKind.DATABASE, 0),
        whiteboards=await session.scalar(select(func.count()).select_from(boards.subquery())),
        sources=sum(project_id is None or source.project_id == project_id for source in sources),
        conversations=await session.scalar(select(func.count()).select_from(conversation_ids)),
        files=files,
        file_bytes=file_bytes,
        members=await session.scalar(select(func.count()).select_from(members.subquery())),
        last_company_workspace=project_id is None
        and await _last_company(session, principal, workspace_id),
        default_project_options=options,
    )


async def _record(
    session: AsyncSession, target: Target, kind: TrashKind, verb: str, *, server: bool = False
) -> None:
    await events.emit(
        session,
        f"{kind}.{verb}",
        workspace_id=_workspace_id(target),
        target_type=kind,
        target_id=target.id,
    )
    if server:
        await events.emit(
            session, f"server_workspace.{verb}", target_type=kind, target_id=target.id
        )


_NOTICES = {
    "en": {
        "trashed": "{workspace} is in the trash",
        "trashed_body": "{who} moved the workspace to the trash, with everything it holds.",
        "trashed_by_nobody": "The workspace is in the trash, with everything it holds.",
        "until": "You can restore it until {date}",
        "after": "After that day it is deleted for good.",
        "open_trash": "Open the trash",
        "restored": "{workspace} is back",
        "restored_body": "The workspace was restored from the trash and is available again.",
        "open": "Open the workspace",
        "footer": "You receive this e-mail because you are an owner of {workspace}.",
    },
    "it": {
        "trashed": "{workspace} è nel cestino",
        "trashed_body": "{who} ha spostato lo spazio nel cestino, con tutto quello che contiene.",
        "trashed_by_nobody": "Lo spazio è nel cestino, con tutto quello che contiene.",
        "until": "Puoi ripristinarlo fino al {date}",
        "after": "Dopo quel giorno viene eliminato per sempre.",
        "open_trash": "Apri il cestino",
        "restored": "{workspace} è di nuovo disponibile",
        "restored_body": "Lo spazio è stato ripristinato dal cestino, con tutto il suo contenuto.",
        "open": "Apri lo spazio",
        "footer": "Ricevi questa email perché sei tra i proprietari di {workspace}.",
    },
}


async def _notice(
    session: AsyncSession,
    workspace: Workspace,
    *,
    restored: bool,
    except_user: uuid.UUID | None = None,
) -> None:
    if not mail.configured():
        return
    owners = await session.scalars(
        select(User)
        .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
        .where(
            WorkspaceMember.workspace_id == workspace.id,
            WorkspaceMember.role == Role.OWNER,
            WorkspaceMember.status == MembershipStatus.ACTIVE,
            User.is_active,
        )
    )
    who = await session.scalar(select(User.name).where(User.id == except_user))
    base = get_settings().public_base_url.rstrip("/")
    for owner in owners:
        if owner.id == except_user:
            continue
        language = mail.language_of(owner.language)
        text = _NOTICES[language]
        info = None
        if restored:
            title, body = text["restored"], text["restored_body"]
            link = f"{base}/w/{workspace.slug}"
        else:
            title, body = text["trashed"], text["trashed_body" if who else "trashed_by_nobody"]
            link = f"{base}/settings/trash"
            # The last whole day: it is deleted at some hour of the next one.
            until = mail.format_date(
                (workspace.trashed_at or datetime.now(UTC)) + RETENTION - timedelta(days=1),
                language,
            )
            info = (text["until"].format(date=until), text["after"])
        await mail.enqueue(
            session,
            mail.compose(
                owner.email,
                title.format(workspace=workspace.name),
                title=title.format(workspace=workspace.name),
                language=language,
                workspace=mail.Place(workspace.name, workspace.icon),
                paragraphs=(body.format(who=who),),
                info=info,
                action=(text["open" if restored else "open_trash"], link),
                footer=text["footer"].format(workspace=workspace.name),
            ),
        )


async def move_to_trash(
    session: AsyncSession,
    principal: permissions.Principal,
    kind: TrashKind,
    target_id: uuid.UUID,
    confirmation: TrashConfirmation,
) -> TrashEntry:
    if kind == "workspace":
        # Concurrent requests by the same owner must agree on which is their last workspace.
        await _authorize(session, principal, kind, target_id)
        await session.execute(
            select(User.id).where(User.id == principal.user_id).with_for_update(key_share=True)
        )
    target = await _active_target(session, principal, kind, target_id, lock=True)
    if confirmation.name != target.name:
        raise ApiError(409, "trash.name_mismatch", "Type the exact name to confirm")
    workspace_id = _workspace_id(target)
    if kind == "workspace":
        # Its admins could no longer end the hold.
        await hold.ensure_not_held(session, workspace_id)
    recipients: set[uuid.UUID] = set()
    if isinstance(target, Workspace):
        if not confirmation.confirm_last_company_workspace and await _last_company(
            session, principal, workspace_id
        ):
            raise ApiError(
                409,
                "trash.last_company_workspace",
                "Confirm deletion of your last company workspace",
            )
        members = list(
            await session.scalars(
                select(WorkspaceMember.user_id).where(WorkspaceMember.workspace_id == workspace_id)
            )
        )
        recipients = await permissions.members_with_access(
            session, workspace_id, members, guests=True
        )
    replacement = None
    requested = confirmation.new_default_project_id
    if isinstance(target, Project) and target.is_default:
        options = _default_project_options(principal, target)
        if requested is not None:
            options = options.where(Project.id == requested)
        replacement = await session.scalar(options.limit(1))
    if requested is not None and replacement is None:
        raise ApiError(409, "trash.invalid_default_project", "Choose an active project you manage")

    target.trashed_at = datetime.now(UTC)
    if isinstance(target, Project):
        target.was_default_when_trashed = target.is_default
        target.is_default = False
    await session.flush()
    if isinstance(target, Project) and target.was_default_when_trashed:
        if replacement is None:
            replacement = await service.create_project(
                session,
                permissions.WorkspaceAccess(
                    principal.user_id, workspace_id, Role.ADMIN, permissions.UNLIMITED_CLEARANCE
                ),
                name=service.DEFAULT_PROJECT_NAME,
                slug=None,
                visibility=ProjectVisibility.WORKSPACE,
                default_level_rank=target.default_level_rank,
                fact_review_mode=FactReviewMode.AUTO,
                by_system=True,
            )
            # Only generated replacements can be retired on restore.
            target.trash_replacement_id = replacement.id
        await service.set_default_project(session, replacement)
    await _record(session, target, kind, "trash")
    await enqueue_purge(session, kind, target_id, delay=RETENTION)
    if isinstance(target, Workspace):
        await _notice(session, target, restored=False, except_user=principal.user_id)
    audience = (
        realtime.to_workspace(workspace_id) if kind == "project" else realtime.to_users(recipients)
    )
    await realtime.publish(session, "tenancy.changed", {}, audience)
    return _entry(target)


async def list_trash(session: AsyncSession, principal: permissions.Principal) -> list[TrashEntry]:
    cutoff = datetime.now(UTC) - RETENTION
    workspaces = await session.scalars(
        select(Workspace).where(
            Workspace.id.in_(permissions.owned_workspaces(principal)), Workspace.trashed_at > cutoff
        )
    )
    projects = await session.scalars(
        select(Project).where(
            Project.id.in_(permissions.managed_trashed_projects(principal)),
            or_(Project.trashed_at > cutoff, Project.workspace_id.in_(hold.held())),
        )
    )
    return sorted(
        (_entry(item) for item in [*workspaces, *projects]),
        key=lambda item: item.trashed_at,
        reverse=True,
    )


async def list_server_trash(session: AsyncSession) -> list[ServerTrashEntry]:
    size = (
        select(func.coalesce(func.sum(Attachment.size_bytes), 0))
        .where(Attachment.workspace_id == Workspace.id)
        .scalar_subquery()
    )
    rows = (
        await session.execute(
            select(Workspace, size)
            .where(Workspace.trashed_at.is_not(None))
            .order_by(Workspace.trashed_at.desc())
        )
    ).all()
    owners: dict[uuid.UUID, list[str]] = {}
    for workspace_id, name in await session.execute(
        select(WorkspaceMember.workspace_id, User.name)
        .join(User, User.id == WorkspaceMember.user_id)
        .where(
            WorkspaceMember.workspace_id.in_([workspace.id for workspace, _ in rows]),
            WorkspaceMember.role == Role.OWNER,
        )
        .order_by(User.name, User.id)
    ):
        owners.setdefault(workspace_id, []).append(name)
    return [
        ServerTrashEntry(
            **_entry(workspace).model_dump(),
            owners=owners.get(workspace.id, []),
            size_bytes=size_bytes,
        )
        for workspace, size_bytes in rows
    ]


async def _retire_replacement(session: AsyncSession, target: Project) -> None:
    replacement_id = target.trash_replacement_id
    target.trash_replacement_id = None
    if replacement_id is None:
        return
    replacement = await session.scalar(
        select(Project.id)
        .where(
            Project.id == replacement_id,
            Project.workspace_id == target.workspace_id,
            Project.trashed_at.is_(None),
            Project.updated_at == Project.created_at,
        )
        .with_for_update()
    )
    if replacement is None:
        return
    # Any dependent row makes the replacement worth keeping, even if it is hidden.
    references = {
        key.parent
        for table in Base.metadata.tables.values()
        for key in table.foreign_keys
        if key.target_fullname == "projects.id"
    }
    project_ids = [str(replacement)]
    used = union_all(
        *(select(literal(1)).where(column == replacement) for column in references),
        select(literal(1)).where(PersonalAccessToken.project_ids.contains([replacement])),
        select(literal(1)).where(Export.contents["project_ids"].contains(project_ids)),
        select(literal(1)).where(
            Invite.workspace_id == target.workspace_id,
            Invite.accepted_at.is_(None),
            Invite.expires_at > func.now(),
            Invite.project_memberships.contains([{"project_id": str(replacement)}]),
        ),
        select(literal(1)).where(
            or_(
                AutomationRule.conditions["project_ids"].contains(project_ids),
                AutomationRule.action["project_ids"].contains(project_ids),
            )
        ),
    )
    if await session.scalar(used.limit(1)) is None:
        await session.execute(delete(Project).where(Project.id == replacement))


async def restore(
    session: AsyncSession,
    principal: permissions.Principal,
    kind: TrashKind,
    target_id: uuid.UUID,
    *,
    server: bool = False,
) -> None:
    model = _model(kind)
    stmt = select(model).where(model.id == target_id, model.trashed_at.is_not(None))
    project_workspace = select(Project.workspace_id).where(Project.id == target_id)
    if not server:
        managed = (
            permissions.owned_workspaces(principal)
            if kind == "workspace"
            else permissions.managed_trashed_projects(principal)
        )
        stmt = stmt.where(model.id.in_(managed))
        if kind == "project":
            project_workspace = project_workspace.where(Project.id.in_(managed))
    if kind == "project":
        locked = await session.scalar(
            select(Workspace.id)
            .where(Workspace.id == project_workspace.scalar_subquery())
            .with_for_update(key_share=True)
        )
        if locked is None:
            raise _not_found()
    target = await session.scalar(stmt.with_for_update(key_share=True))
    if target is None:
        raise _not_found()
    if target.trashed_at <= (datetime.now(UTC) - RETENTION) and not await hold.is_held(
        session, _workspace_id(target)
    ):
        raise ApiError(409, "trash.expired", "The restore period has ended")
    if isinstance(target, Project) and target.was_default_when_trashed:
        if target.trash_replacement_id is not None:
            await _retire_replacement(session, target)
            await service.set_default_project(session, target)
        target.was_default_when_trashed = False
    target.trashed_at = None
    await session.flush()
    await notification_email.resume_pending(
        session, _workspace_id(target), target.id if isinstance(target, Project) else None
    )
    await _record(session, target, kind, "restore", server=server)
    if server and isinstance(target, Workspace):
        await _notice(session, target, restored=True)
    await realtime.publish(
        session, "tenancy.changed", {}, realtime.to_workspace(_workspace_id(target))
    )


async def enqueue_purge(
    session: AsyncSession,
    kind: TrashKind,
    target_id: uuid.UUID,
    *,
    delay: timedelta | None = None,
) -> None:
    await jobs.enqueue(
        session,
        "workspaces.purge_trash",
        kind=kind,
        target_id=target_id,
        delay=delay,
        idempotency_key=f"trash:{kind}:{target_id}" if delay is None else None,
    )


async def sweep(session: AsyncSession) -> int:
    cutoff = datetime.now(UTC) - RETENTION
    count = 0
    for kind in ("workspace", "project"):
        model = _model(kind)
        workspace_id = Workspace.id if kind == "workspace" else Project.workspace_id
        expired = select(model.id).where(model.trashed_at <= cutoff, hold.not_held(workspace_id))
        for target_id in await session.scalars(expired.order_by(model.trashed_at).limit(100)):
            await enqueue_purge(session, kind, target_id)
            count += 1
    return count


async def delete_now(session: AsyncSession, workspace: Workspace) -> None:
    """Delete for good a workspace nobody is in any more: closed in this transaction, its
    content goes as soon as the worker gets to it. The caller made sure it is not on hold."""
    workspace.trashed_at = datetime.now(UTC) - RETENTION
    await session.flush()
    await _record(session, workspace, "workspace", "trash")
    await enqueue_purge(session, "workspace", workspace.id)


async def purge(session: AsyncSession, kind: TrashKind, target_id: uuid.UUID) -> bool:
    model = _model(kind)
    if kind == "project":
        parent = await session.scalar(
            select(Workspace.id)
            .where(
                Workspace.id
                == select(Project.workspace_id).where(Project.id == target_id).scalar_subquery(),
            )
            .with_for_update()
        )
        if parent is None:
            return False
    target = await session.scalar(
        select(model)
        .where(model.id == target_id, model.trashed_at <= (datetime.now(UTC) - RETENTION))
        .with_for_update()
    )
    if target is None:
        return False
    workspace_id = _workspace_id(target)
    if await hold.is_held(session, workspace_id):
        return False
    project_id = target.id if isinstance(target, Project) else None
    conversation_ids = select(Conversation.id).where(Conversation.workspace_id == workspace_id)
    files = select(Attachment.id).where(Attachment.workspace_id == workspace_id)
    export_ids = select(Export.id).where(Export.workspace_id == workspace_id)
    if project_id is not None:
        conversation_ids = conversation_ids.where(Conversation.project_id == project_id)
        files = files.where(
            or_(
                Attachment.project_id == project_id,
                Attachment.id.in_(
                    select(MessageAttachment.attachment_id).where(
                        MessageAttachment.conversation_id.in_(conversation_ids)
                    )
                ),
            )
        )
        export_ids = export_ids.where(
            or_(
                Export.project_id == project_id,
                Export.contents["project_ids"].contains([str(project_id)]),
                # Older ZIPs may hold a block derived from any project in this workspace.
                (
                    Export.storage_key.is_not(None)
                    & ~func.coalesce(Export.contents.has_key("source_projects_recorded"), False)
                ),
            )
        )
    # Blob deletion is idempotent. Keep the expired root and its keys until all deletes succeed.
    storage = get_storage()
    file_rows = await session.execute(
        select(Attachment.id, Attachment.storage_key).where(Attachment.id.in_(files))
    )
    references = []
    for attachment_id, key in file_rows:
        references.append(attachment_id)
        await storage.delete(key)
    ids = list(await session.scalars(export_ids))
    for export_id in ids:
        await storage.delete(exports.storage_key(export_id))
    await session.execute(delete(Export).where(Export.id.in_(ids)))
    await session.execute(delete(Attachment).where(Attachment.id.in_(files)))
    await session.execute(
        delete(BotDelivery).where(BotDelivery.conversation_id.in_(conversation_ids))
    )
    for content in (MemoryItem, Page, Whiteboard, Conversation):
        stmt = select(content.id).where(content.workspace_id == workspace_id)
        if project_id is not None:
            stmt = stmt.where(content.project_id == project_id)
        references.extend(await session.scalars(stmt))
    if project_id is not None:
        await provenance.purge_project_inputs(session, project_id)
    await ask_conversations.forget_items(session, references)
    if project_id is None:
        await session.execute(
            delete(User).where(
                User.kind == UserKind.BOT,
                User.id.in_(select(Bot.user_id).where(Bot.workspace_id == workspace_id)),
            )
        )
        # Children refer to levels and audiences as well as to their workspace.
        await session.execute(delete(Project).where(Project.workspace_id == workspace_id))
    await session.execute(delete(model).where(model.id == target_id))
    await _record(session, target, kind, "purge", server=kind == "workspace")
    return True
