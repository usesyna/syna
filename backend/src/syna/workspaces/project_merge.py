"""Move a project's content as a unit and trash the empty project."""

import uuid
from collections import defaultdict

from pydantic import BaseModel, Field
from sqlalchemy import Select, exists, func, select, union_all, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna import events, permissions
from syna.ask.models import AskUnanswered
from syna.automations import service as automations
from syna.automations.models import (
    AutomationBatchCursor,
    AutomationPageBlock,
)
from syna.claude_code.models import ClaudeCodeDatabase
from syna.connections.service import list_connections, move_project_connections
from syna.databases.models import DatabaseForm, DatabaseView
from syna.errors import ApiError, raise_on_unique
from syna.imports.models import Import
from syna.memory import service as memory
from syna.memory.access import readable_items
from syna.memory.models import MemoryItem, MemoryKind
from syna.messaging.access import readable_conversations
from syna.messaging.models import Conversation, Message
from syna.pages import dependencies
from syna.pages import service as pages
from syna.pages.models import ContentDependency, Page, PageKind
from syna.sites import service as sites
from syna.sites.models import PublicSite
from syna.storage.models import Attachment
from syna.templates.models import PageTemplate
from syna.whiteboards import service as boards
from syna.whiteboards.models import Whiteboard
from syna.workspaces import service, trash
from syna.workspaces.models import Project, Role, Workspace
from syna.workspaces.schemas import AudienceGain


class ProjectMergeInput(BaseModel):
    target_project_id: uuid.UUID
    confirm_name: str = Field(max_length=120)


class ProjectMergeCounts(BaseModel):
    pages: int
    databases: int
    whiteboards: int
    memory_items: int
    connections: int
    automations: int
    forms: int
    sites: int


class ProjectMergePreview(BaseModel):
    source_name: str = Field(description="The exact project name required to confirm the move.")
    counts: ProjectMergeCounts
    gained_total: int
    gained_access: list[AudienceGain]


class ProjectMerged(BaseModel):
    container_page_id: uuid.UUID
    target_project_id: uuid.UUID


async def _authorize(session, principal, source_id, target_id):
    source = await permissions.require_project_access(session, principal, source_id, Role.ADMIN)
    # The workspace owner can trash a project. Moving it has the same requirement.
    await permissions.require_workspace_access(session, principal, source.workspace_id, Role.OWNER)
    target = await permissions.require_project_access(session, principal, target_id, Role.ADMIN)
    if source.workspace_id != target.workspace_id:
        raise ApiError(409, "project.merge_workspace", "Choose a project in the same workspace")
    if source_id == target_id:
        raise ApiError(409, "project.merge_self", "Choose a different project")
    return source, target


def _site_conflict() -> ApiError:
    return ApiError(409, "project.merge_site", "Both projects have a public site")


def _ingest_conflict() -> ApiError:
    return ApiError(
        409, "project.merge_ingest", "Both projects have imports with the same source identifier"
    )


def _question_conflict() -> ApiError:
    return ApiError(
        409, "project.merge_questions", "Both projects have matching knowledge health entries"
    )


async def _check_conflicts(
    session: AsyncSession, source: Project, target: Project
) -> PublicSite | None:
    site = await sites.project_site(session, source.id)
    if site is not None and await sites.project_site(session, target.id) is not None:
        raise _site_conflict()
    item = aliased(MemoryItem)
    if await session.scalar(
        select(
            exists().where(
                MemoryItem.project_id == source.id,
                item.project_id == target.id,
                MemoryItem.kind == MemoryKind.SOURCE,
                item.kind == MemoryKind.SOURCE,
                MemoryItem.connection_id.is_(None),
                item.connection_id.is_(None),
                MemoryItem.external_id == item.external_id,
                MemoryItem.created_by_user_id == item.created_by_user_id,
                MemoryItem.source_type == item.source_type,
            )
        )
    ):
        raise _ingest_conflict()
    question = aliased(AskUnanswered)
    if await session.scalar(
        select(
            exists().where(
                AskUnanswered.project_id == source.id,
                question.project_id == target.id,
                AskUnanswered.kind == question.kind,
                AskUnanswered.normalized == question.normalized,
            )
        )
    ):
        raise _question_conflict()
    return site


def _forms(project_id: uuid.UUID) -> Select:
    return (
        select(DatabaseView.id)
        .join(Page, Page.id == DatabaseView.database_id)
        .where(Page.project_id == project_id)
    )


async def _preview(
    session, principal, source, target, container_level, site
) -> ProjectMergePreview:
    page_rows = (
        await session.execute(
            pages.visible_pages(principal, project_id=source.id)
            .with_only_columns(Page.kind, Page.level_rank)
            .where(Page.trashed_at.is_(None))
        )
    ).all()
    board_levels = list(
        await session.scalars(
            boards.visible_whiteboards(principal, project_id=source.id)
            .with_only_columns(Whiteboard.level_rank)
            .where(Whiteboard.trashed_at.is_(None))
        )
    )
    item_rows = (
        await session.execute(
            readable_items(principal, project_id=source.id)
            .with_only_columns(MemoryItem.level_rank, MemoryItem.audience_id)
            .where(MemoryItem.kind != MemoryKind.PAGE)
        )
    ).all()
    connections = [
        connection
        for connection in await list_connections(
            session, principal, workspace_id=source.workspace_id
        )
        if connection.project_id == source.id
    ]
    rules = await automations.list_rules(
        session, principal, source.workspace_id, project_id=source.id
    )
    forms = await session.scalar(
        select(func.count())
        .select_from(DatabaseForm)
        .where(
            DatabaseForm.id.in_(
                _forms(source.id).where(
                    DatabaseView.deleted_at.is_(None),
                    Page.id.in_(
                        pages.visible_pages(principal, project_id=source.id)
                        .with_only_columns(Page.id)
                        .where(Page.trashed_at.is_(None))
                    ),
                )
            )
        )
    )
    counts = ProjectMergeCounts(
        pages=sum(kind == PageKind.DOC for kind, _ in page_rows),
        databases=sum(kind == PageKind.DATABASE for kind, _ in page_rows),
        whiteboards=len(board_levels),
        memory_items=len(item_rows),
        connections=len(connections),
        automations=sum(entry.rule.project_id == source.id for entry in rules),
        forms=forms or 0,
        sites=int(site is not None),
    )
    channel_levels = list(
        await session.scalars(
            readable_conversations(principal, workspace_id=source.workspace_id)
            .with_only_columns(Conversation.level_rank)
            .where(
                Conversation.project_id == source.id,
                ~Conversation.is_private,
                Conversation.archived_at.is_(None),
            )
        )
    )
    scope = permissions.access_scope_cte(principal, project_id=source.id)
    attachment_levels = await session.scalars(
        select(Attachment.level_rank)
        .join(
            scope,
            permissions.content_visible(
                principal, scope, Attachment.project_id, Attachment.level_rank
            ),
        )
        .where(Attachment.trashed_at.is_(None))
        .distinct()
    )
    levels = {
        container_level,
        *board_levels,
        *channel_levels,
        *attachment_levels,
        *(rank for _, rank in page_rows),
        *(rank for rank, audience_id in item_rows if audience_id is None),
    }
    audience_levels: dict[uuid.UUID, set[int]] = defaultdict(set)
    for rank, audience_id in item_rows:
        if audience_id is not None:
            audience_levels[audience_id].add(rank)
    change = await service.move_change(
        session,
        source.workspace_id,
        source.id,
        target.id,
        levels,
        sum(counts.model_dump().values()),
        audience_levels=audience_levels,
    )
    return ProjectMergePreview(
        source_name=source.name,
        counts=counts,
        gained_total=change.gained_total,
        gained_access=change.gained_access,
    )


async def _check_derived(session, principal, source, target) -> None:
    from syna.ask.provenance import Place

    older_pages = await session.execute(
        select(Page.level_rank, Page.source_ids).where(
            Page.project_id == source.id, func.cardinality(Page.source_ids) > 0
        )
    )
    for level, inputs in older_pages:
        await dependencies.check_records(
            session,
            principal,
            [ContentDependency(source_ids=inputs, provenance=[])],
            Place(source.workspace_id, target.id, level),
        )
    for model in (MemoryItem, Attachment):
        entries = await session.execute(
            select(model.id, model.level_rank).where(
                model.project_id == source.id, dependencies.has_inputs(model.id)
            )
        )
        for entry_id, level in entries:
            await dependencies.check_place(
                session, principal, entry_id, source.workspace_id, target.id, level
            )
    messages = await session.execute(
        select(Message.id, Conversation.level_rank)
        .join(Conversation)
        .where(
            Conversation.project_id == source.id,
            Message.deleted_at.is_(None),
            dependencies.has_inputs(Message.id),
        )
    )
    for message_id, level in messages:
        await dependencies.check_place(
            session, principal, message_id, source.workspace_id, target.id, level
        )
    bindings = await session.execute(
        select(AutomationPageBlock.id, Page.level_rank)
        .join(Page, Page.id == AutomationPageBlock.page_id)
        .where(Page.project_id == source.id, dependencies.has_inputs(AutomationPageBlock.id))
    )
    for binding_id, level in bindings:
        await dependencies.check_place(
            session, principal, binding_id, source.workspace_id, target.id, level
        )


async def _move_tree(session, principal, target_id, roots, root_boards, parent_id=None) -> None:
    for page_id, _ in roots:
        found = await pages.get_page(session, principal, page_id)
        await pages.move_page(
            session,
            principal,
            found,
            project_id=target_id,
            parent_id=parent_id,
            before_id=None,
            whole_tree=True,
            dry_run=parent_id is None,
            confirm_widening=True,
        )
    for board_id, _ in root_boards:
        found = await boards.get_whiteboard(session, principal, board_id)
        await boards.move_whiteboard(
            session,
            principal,
            found,
            target_id,
            parent_page_id=parent_id,
            include_trashed=True,
            dry_run=parent_id is None,
            confirm_widening=True,
        )


async def _dependency_ids(
    session: AsyncSession, source_id: uuid.UUID
) -> tuple[list[uuid.UUID], list[uuid.UUID]]:
    sources = list(
        await session.scalars(
            union_all(
                *(
                    select(model.id).where(model.project_id == source_id)
                    for model in (Page, Whiteboard, Attachment, Conversation)
                ),
                select(Message.id).join(Conversation).where(Conversation.project_id == source_id),
            )
        )
    )
    bindings = list(
        await session.scalars(
            select(AutomationPageBlock.id)
            .join(Page, Page.id == AutomationPageBlock.page_id)
            .where(Page.project_id == source_id)
        )
    )
    return sources, bindings


async def _move_project_records(session, source, target, container, site, forms, rules) -> None:
    # Content and its original owners/audiences follow. Project capabilities and historical
    # confirmations stay scoped to their original project.
    for model in (
        Attachment,
        Import,
        PageTemplate,
        AskUnanswered,
    ):
        await session.execute(
            update(model).where(model.project_id == source.id).values(project_id=target.id)
        )
    await session.execute(
        update(DatabaseForm).where(DatabaseForm.id.in_(forms)).values(project_id=target.id)
    )
    # Prefer the target's existing integration routing or workspace automation checkpoint.
    for model, keys in (
        (ClaudeCodeDatabase, ("level_rank", "kind")),
        (AutomationBatchCursor, ("rule_id",)),
    ):
        current = aliased(model)
        await session.execute(
            update(model)
            .where(
                model.project_id == source.id,
                ~exists().where(
                    current.project_id == target.id,
                    *(getattr(current, key) == getattr(model, key) for key in keys),
                ),
            )
            .values(project_id=target.id)
        )
    current_block = aliased(AutomationPageBlock)
    await session.execute(
        update(AutomationPageBlock)
        .where(
            AutomationPageBlock.scope_project_id == source.id,
            ~exists().where(
                current_block.scope_project_id == target.id,
                current_block.rule_id == AutomationPageBlock.rule_id,
            ),
        )
        .values(scope_project_id=target.id)
    )
    await automations.move_project_rules(session, source.id, target.id, rules)
    if site is not None:
        await sites.move_site(session, site, source.workspace_id, target.id, container.id)


async def merge_project(
    session: AsyncSession,
    principal: permissions.Principal,
    source_id: uuid.UUID,
    target_id: uuid.UUID,
    *,
    confirm_name: str | None = None,
) -> ProjectMergePreview | ProjectMerged:
    """Preview or move both projects under the same workspace and tree locks."""
    permissions.ensure_browser_session(principal)
    if principal.session_id is None:
        raise ApiError(403, "auth.session_required", "This endpoint requires a browser session")
    source_access, _ = await _authorize(session, principal, source_id, target_id)
    await session.execute(
        select(Workspace.id)
        .where(Workspace.id == source_access.workspace_id)
        .with_for_update(key_share=True)
    )
    await pages.lock_tree(session, source_id, target_id)
    await permissions.lock_membership(session, principal, source_access.workspace_id)
    source_access, target_access = await _authorize(session, principal, source_id, target_id)
    source = await session.get_one(Project, source_id, populate_existing=True)
    target = await session.get_one(Project, target_id, populate_existing=True)
    if confirm_name is not None and confirm_name != source.name:
        raise ApiError(409, "trash.name_mismatch", "Type the exact name to confirm")

    await pages.ensure_project_tree_movable(session, source.id)
    roots = (
        await session.execute(
            pages.visible_pages(principal, project_id=source.id)
            .with_only_columns(Page.id, Page.level_rank)
            .where(Page.parent_id.is_(None))
            .order_by(Page.position, Page.id)
        )
    ).all()
    root_boards = (
        await session.execute(
            boards.visible_whiteboards(principal, project_id=source.id)
            .with_only_columns(Whiteboard.id, Whiteboard.level_rank)
            .where(Whiteboard.parent_page_id.is_(None))
            .order_by(Whiteboard.created_at, Whiteboard.id)
        )
    ).all()
    # Children and their boards already obey their parent's level floor.
    container_level = min(
        (rank for _, rank in (*roots, *root_boards)), default=source.default_level_rank
    )
    await _move_tree(session, principal, target.id, roots, root_boards)
    site = await _check_conflicts(session, source, target)
    await _check_derived(session, principal, source, target)
    preview = await _preview(session, principal, source, target, container_level, site)
    if confirm_name is None:
        return preview

    with raise_on_unique(
        {
            "uq_memory_items_ingest_external_id": _ingest_conflict,
            "uq_ask_unanswered_workspace_id_project_id_kind_normalized": _question_conflict,
            "uq_public_sites_project_id": _site_conflict,
        }
    ):
        form_ids = list(
            await session.scalars(
                _forms(source.id).join(DatabaseForm, DatabaseForm.id == DatabaseView.id)
            )
        )
        dependency_ids, binding_ids = await _dependency_ids(session, source.id)
        rules = await automations.retarget_project_rules(session, source.id, target.id)
        await move_project_connections(session, source.id, target.id)
        await session.execute(
            update(Conversation)
            .where(Conversation.project_id == source.id)
            .values(project_id=target.id)
        )
        container = await pages.create_page(
            session,
            principal,
            target_access,
            title=source.name,
            icon=source.icon,
            kind=PageKind.DOC,
            parent_id=None,
            level_rank=container_level,
        )
        # Move the mirrors before the structure events refresh them, so none of the facts
        # along for the move lose their evidence.
        items = await memory.move_project_items(session, source.id, target.id)
        # Recheck dependencies after all their inputs and outputs have moved.
        session.info["project_merge"] = True
        try:
            await _move_tree(session, principal, target.id, roots, root_boards, container.id)
        finally:
            session.info.pop("project_merge")
        await _move_project_records(session, source, target, container, site, form_ids, rules)
        await memory.publish_project_move(session, items, source.id)
        await trash.move_to_trash(
            session,
            principal,
            "project",
            source.id,
            trash.TrashConfirmation(
                name=confirm_name, new_default_project_id=target.id if source.is_default else None
            ),
        )
        await events.emit(
            session,
            "project.merged_into",
            workspace_id=source.workspace_id,
            target_type="project",
            target_id=source.id,
            metadata={"target_project_id": target.id, "counts": preview.counts.model_dump()},
            payload={
                "source_ids": [*dependency_ids, *items],
                "retained_ids": [*dependency_ids, *items, *binding_ids],
            },
        )
    return ProjectMerged(container_page_id=container.id, target_project_id=target.id)
