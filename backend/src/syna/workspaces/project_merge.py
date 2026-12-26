"""Move a project's content as a unit and trash the empty project."""

import uuid
from collections import defaultdict

from pydantic import BaseModel, Field, model_validator
from sqlalchemy import Select, case, delete, exists, func, null, select, union, union_all, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna import events, permissions, realtime
from syna.ask.models import AskConversation, AskUnanswered
from syna.automations import service as automations
from syna.automations.models import (
    AutomationBatchCursor,
    AutomationPageBlock,
    AutomationRule,
)
from syna.claude_code.models import ClaudeCodeDatabase, ClaudeCodeInstall, ClaudeCodeReceipt
from syna.connections.models import Connection, ConnectionScope
from syna.connections.service import list_connections, move_project_connections
from syna.databases import handover, invited
from syna.databases.models import DatabaseForm, DatabaseSource, DatabaseView
from syna.errors import ApiError, raise_on_unique
from syna.imports.models import Import
from syna.memory import service as memory
from syna.memory.access import readable_items
from syna.memory.models import MemoryItem, MemoryKind
from syna.messaging.models import Conversation, Message
from syna.pages import dependencies
from syna.pages import service as pages
from syna.pages.models import ContentDependency, Page, PageKind, PurgedTarget
from syna.sites import service as sites
from syna.sites.models import PublicSite
from syna.skills import service as skills
from syna.skills.content import MAX_SKILLS_PER_PROJECT
from syna.skills.models import Skill
from syna.storage.models import Attachment
from syna.templates.models import PageTemplate
from syna.whiteboards import service as boards
from syna.whiteboards.models import Whiteboard
from syna.workspaces import project_transfer, service, trash
from syna.workspaces.models import Project, Role, Workspace
from syna.workspaces.schemas import AudienceGain

_PROJECT_RECORDS = (
    Attachment,
    Import,
    PageTemplate,
    AskConversation,
    AskUnanswered,
    ClaudeCodeDatabase,
    ClaudeCodeInstall,
    ClaudeCodeReceipt,
    PurgedTarget,
    Skill,
)


class ProjectMergeDestination(BaseModel):
    target_project_id: uuid.UUID | None = None
    target_workspace_id: uuid.UUID | None = Field(
        default=None, description="Create a new project in this workspace."
    )

    @model_validator(mode="after")
    def validate_destination(self):
        if (self.target_project_id is None) == (self.target_workspace_id is None):
            raise ValueError("Choose exactly one destination.")
        return self


class ProjectMergeInput(ProjectMergeDestination):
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
    level_mapping: list[project_transfer.LevelMapping] = Field(default_factory=list)
    blockers: list[project_transfer.Blocker] = Field(default_factory=list)
    people_not_in_destination: list[project_transfer.Person] = Field(default_factory=list)
    people_not_in_destination_count: int = 0


class ProjectMerged(BaseModel):
    container_page_id: uuid.UUID | None
    target_project_id: uuid.UUID
    target_project_slug: str


async def _authorize(session, principal, source_id, target_id, new_workspace_id):
    source = await permissions.require_project_access(session, principal, source_id, Role.ADMIN)
    target = (
        await permissions.require_project_access(session, principal, target_id, Role.ADMIN)
        if target_id
        else None
    )
    workspace_id = target.workspace_id if target else new_workspace_id
    cross_workspace = source.workspace_id != workspace_id
    await permissions.require_workspace_access(session, principal, source.workspace_id, Role.OWNER)
    destination = await permissions.require_workspace_access(
        session, principal, workspace_id, Role.ADMIN
    )
    if target_id == source_id:
        raise ApiError(409, "project.merge_self", "Choose a different project")
    if target is None and not cross_workspace:
        raise ApiError(409, "project.merge_new_workspace", "Choose a different workspace")
    return source, target, destination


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


def busy_error() -> ApiError:
    return ApiError(409, "project.merge_busy", "Project content is being updated. Try again.")


def _receipt_conflict() -> ApiError:
    return ApiError(
        409,
        "project.merge_claude_receipts",
        "Matching Claude Code receipts refer to different content. Choose a different project.",
    )


def _skills_conflict() -> ApiError:
    return ApiError(
        409,
        "project.merge_skills",
        "Both projects have a skill with the same agent name, or more than "
        f"{MAX_SKILLS_PER_PROJECT} skills together.",
    )


def _skills_clearance_conflict() -> ApiError:
    return ApiError(
        409,
        "project.merge_skills_clearance",
        "Someone who reads every skill both projects can hold must move the skills.",
    )


def _matching_receipt(target_id: uuid.UUID, receipt, ranks: dict[int, int] | None):
    rank = (
        project_transfer.mapped_rank(ClaudeCodeReceipt, ranks)
        if ranks
        else ClaudeCodeReceipt.level_rank
    )
    return (
        receipt.project_id == target_id,
        receipt.user_id == ClaudeCodeReceipt.user_id,
        receipt.level_rank == rank,
        receipt.key == ClaudeCodeReceipt.key,
    )


async def _check_conflicts(
    session: AsyncSession,
    source: Project,
    target: Project,
    user_id: uuid.UUID | None,
    *,
    principal: permissions.Principal,
    source_access: permissions.ProjectAccess,
    target_access: permissions.ProjectAccess,
    ranks: dict[int, int] | None = None,
) -> PublicSite | None:
    personal = await session.scalar(
        select(func.count())
        .select_from(Connection)
        .where(
            Connection.project_id == source.id,
            Connection.scope == ConnectionScope.PERSONAL,
            Connection.owner_id != user_id,
        )
    )
    if user_id is not None and personal:
        subject = (
            "1 personal connection belongs"
            if personal == 1
            else f"{personal} personal connections belong"
        )
        raise ApiError(
            409,
            "project.merge_personal_connections",
            f"{subject} to other people. "
            "Ask them to change the destination or remove the connections.",
            params={"count": personal},
        )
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
    database = aliased(ClaudeCodeDatabase)
    collision = (
        await session.execute(
            select(ClaudeCodeDatabase.kind, ClaudeCodeDatabase.level_rank)
            .join(
                database,
                (database.project_id == target.id)
                & (database.kind == ClaudeCodeDatabase.kind)
                & (
                    database.level_rank
                    == (
                        project_transfer.mapped_rank(ClaudeCodeDatabase, ranks)
                        if ranks
                        else ClaudeCodeDatabase.level_rank
                    )
                ),
            )
            .where(ClaudeCodeDatabase.project_id == source.id)
            .order_by(ClaudeCodeDatabase.level_rank, ClaudeCodeDatabase.kind)
            .limit(1)
        )
    ).first()
    if collision is not None:
        kind, level = collision
        raise ApiError(
            409,
            "project.merge_claude_database",
            f"Both projects have a Claude Code {kind} database at level {level}.",
            params={"kind": kind, "level_rank": level},
        )
    receipt = aliased(ClaudeCodeReceipt)
    if await session.scalar(
        select(
            exists().where(
                ClaudeCodeReceipt.project_id == source.id,
                ClaudeCodeReceipt.page_id.is_not(None),
                *_matching_receipt(target.id, receipt, ranks),
                (
                    ClaudeCodeReceipt.page_id.is_distinct_from(receipt.page_id)
                    if ranks is None
                    else True
                ),
            )
        )
    ):
        raise _receipt_conflict()
    # The skills of both projects are looked at only by who reads every skill each can hold,
    # under the content policies of extensions too: whether an agent name is taken in the
    # target, or the source holds a skill at all, is told to nobody else. Who reads every
    # skill of the source but not of the target is refused once it holds one, whatever the
    # names; who does not read every skill of the source is refused without looking.
    if not await skills.reads_every_skill(session, principal, source_access) or (
        not await skills.reads_every_skill(session, principal, target_access)
        and await session.scalar(select(exists().where(Skill.project_id == source.id)))
    ):
        raise _skills_clearance_conflict()
    skill = aliased(Skill)
    if (
        await session.scalar(
            select(
                exists().where(
                    Skill.project_id == source.id,
                    skill.project_id == target.id,
                    skill.slug == Skill.slug,
                )
            )
        )
        or (
            await session.scalar(
                select(func.count())
                .select_from(Skill)
                .where(Skill.project_id.in_((source.id, target.id)), Skill.trashed_at.is_(None))
            )
            or 0
        )
        > MAX_SKILLS_PER_PROJECT
    ):
        raise _skills_conflict()
    return site


def _forms(project_id: uuid.UUID) -> Select:
    return (
        select(DatabaseView.id)
        .join(Page, Page.id == DatabaseView.database_id)
        .where(Page.project_id == project_id)
    )


async def _preview_counts(session, principal, source, site) -> ProjectMergeCounts:
    page_kinds = list(
        await session.scalars(
            pages.visible_pages(principal, project_id=source.id)
            .with_only_columns(Page.kind)
            .where(Page.trashed_at.is_(None))
        )
    )
    active_boards = boards.visible_whiteboards(principal, project_id=source.id).where(
        Whiteboard.trashed_at.is_(None)
    )
    active_items = readable_items(principal, project_id=source.id).where(
        MemoryItem.kind != MemoryKind.PAGE
    )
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
    return ProjectMergeCounts(
        pages=page_kinds.count(PageKind.DOC) + page_kinds.count(PageKind.HTML),
        databases=page_kinds.count(PageKind.DATABASE),
        whiteboards=await session.scalar(active_boards.with_only_columns(func.count())),
        memory_items=await session.scalar(active_items.with_only_columns(func.count())),
        connections=len(connections),
        automations=sum(entry.rule.project_id == source.id for entry in rules),
        forms=forms or 0,
        sites=int(site is not None),
    )


async def _preview(
    session, principal, source, target, container_level, site
) -> ProjectMergePreview:
    counts = await _preview_counts(session, principal, source, site)
    # The counts describe what the caller can read. Access gains use only the levels
    # and audiences of what moves, including rows the caller cannot currently read.
    moving_levels = await session.execute(
        union(
            *(
                select(model.level_rank, model.audience_id).where(model.project_id == source.id)
                for model in (Page, MemoryItem)
            ),
            *(
                select(model.level_rank, null()).where(model.project_id == source.id)
                for model in (Whiteboard, Attachment)
            ),
            # A skill takes the default level of the target when that is higher.
            select(func.greatest(Skill.level_rank, target.default_level_rank), null()).where(
                Skill.project_id == source.id
            ),
            select(Connection.level_rank, Connection.audience_id).where(
                Connection.project_id == source.id,
                Connection.owner_id.is_(None) | (Connection.owner_id == principal.user_id),
            ),
            select(
                Conversation.level_rank,
                case((Conversation.is_private, Conversation.audience_id)),
            ).where(
                Conversation.project_id == source.id,
                ~Conversation.is_private | Conversation.audience_id.is_not(None),
            ),
        )
    )
    levels = {container_level}
    audience_levels: dict[uuid.UUID, set[int]] = defaultdict(set)
    for rank, audience_id in moving_levels:
        if audience_id is None:
            levels.add(rank)
        else:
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
                model.project_id == source.id, dependencies.has_inputs_shown(model.id)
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


async def _retarget_questions(session: AsyncSession, source: Project, target: Project) -> None:
    questions = await session.scalars(
        select(AskUnanswered)
        .where(
            AskUnanswered.workspace_id == source.workspace_id,
            AskUnanswered.project_ids.contains([source.id]),
        )
        .order_by(AskUnanswered.id)
        .with_for_update(key_share=True, nowait=True)
    )
    for question in questions:
        question.project_ids = list(
            dict.fromkeys(target.id if id_ == source.id else id_ for id_ in question.project_ids)
        )


async def _deduplicate_receipts(session, source_id, target_id, ranks=None) -> None:
    receipt = aliased(ClaudeCodeReceipt)
    await session.execute(
        delete(ClaudeCodeReceipt).where(
            ClaudeCodeReceipt.project_id == source_id,
            exists().where(
                *_matching_receipt(target_id, receipt, ranks),
                ClaudeCodeReceipt.page_id.is_(None)
                | (ClaudeCodeReceipt.page_id == receipt.page_id),
            ),
        )
    )


async def _move_project_records(session, source, target, container, site, forms, rules) -> None:
    # Content and its original owners/audiences follow. Project capabilities and historical
    # confirmations stay scoped to their original project.
    await _deduplicate_receipts(session, source.id, target.id)
    for model in _PROJECT_RECORDS:
        await session.execute(
            update(model).where(model.project_id == source.id).values(project_id=target.id)
        )
    await _retarget_questions(session, source, target)
    await session.execute(
        update(DatabaseForm).where(DatabaseForm.id.in_(forms)).values(project_id=target.id)
    )
    # Prefer the target's existing automation checkpoint.
    cursor = aliased(AutomationBatchCursor)
    await session.execute(
        update(AutomationBatchCursor)
        .where(
            AutomationBatchCursor.project_id == source.id,
            ~exists().where(
                cursor.project_id == target.id, cursor.rule_id == AutomationBatchCursor.rule_id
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


async def _ensure_empty(
    session: AsyncSession, source_id: uuid.UUID, *, cross_workspace: bool = False
) -> None:
    """Refuse to trash the project if a writer added anything after it was moved."""
    await session.flush()
    # A pending insert may already hold a foreign-key lock even if its row is
    # not visible yet. Retry instead of waiting with the moved content locked.
    await session.execute(
        select(Project.id).where(Project.id == source_id).with_for_update(nowait=True)
    )
    if await session.scalar(
        select(
            union_all(
                *(
                    select(model.id).where(model.project_id == source_id)
                    for model in (
                        Page,
                        Whiteboard,
                        MemoryItem,
                        Conversation,
                        Connection,
                        AutomationRule,
                        DatabaseForm,
                        PublicSite,
                        *(
                            model
                            for model in _PROJECT_RECORDS
                            if not (cross_workspace and model is ClaudeCodeInstall)
                        ),
                    )
                )
            ).exists()
        )
    ):
        raise busy_error()


async def merge_project(
    session: AsyncSession,
    principal: permissions.Principal,
    source_id: uuid.UUID,
    target_id: uuid.UUID | None,
    *,
    target_workspace_id: uuid.UUID | None = None,
    confirm_name: str | None = None,
) -> ProjectMergePreview | ProjectMerged:
    """Preview or move both projects under the same workspace and tree locks."""
    permissions.ensure_browser_session(principal)
    if principal.session_id is None:
        raise ApiError(403, "auth.session_required", "This endpoint requires a browser session")
    source_access, _, destination = await _authorize(
        session, principal, source_id, target_id, target_workspace_id
    )
    workspace_ids = sorted({source_access.workspace_id, destination.workspace_id})
    await session.execute(
        select(Workspace.id)
        .where(Workspace.id.in_(workspace_ids))
        .order_by(Workspace.id)
        .with_for_update(key_share=True)
    )
    await pages.lock_tree(session, source_id, *([target_id] if target_id else []))
    for workspace_id in workspace_ids:
        await permissions.lock_membership(session, principal, workspace_id)
    source_access, target_access, destination = await _authorize(
        session, principal, source_id, target_id, target_workspace_id
    )
    source = await session.get_one(Project, source_id, populate_existing=True)
    target = (
        await session.get_one(Project, target_id, populate_existing=True) if target_id else None
    )
    if confirm_name is not None and confirm_name != source.name:
        raise ApiError(409, "trash.name_mismatch", "Type the exact name to confirm")
    if len(workspace_ids) == 2:
        return await _transfer(
            session,
            principal,
            source,
            source_access,
            target,
            target_access,
            destination,
            confirm_name,
        )
    assert target is not None
    assert target_access is not None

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
    site = await _check_conflicts(
        session,
        source,
        target,
        principal.user_id,
        principal=principal,
        source_access=source_access,
        target_access=target_access,
    )
    await _check_derived(session, principal, source, target)
    preview = await _preview(session, principal, source, target, container_level, site)
    if confirm_name is None:
        return preview

    with raise_on_unique(
        {
            "uq_memory_items_ingest_external_id": _ingest_conflict,
            "uq_ask_unanswered_workspace_id_project_id_kind_normalized": _question_conflict,
            "uq_public_sites_project_id": _site_conflict,
            "uq_claude_code_databases_project_id_level_rank_kind": busy_error,
            "uq_claude_code_receipts_project_id_user_id_level_rank_key": _receipt_conflict,
            "uq_skills_project_id_slug": _skills_conflict,
        }
    ):
        form_ids = list(
            await session.scalars(
                _forms(source.id).join(DatabaseForm, DatabaseForm.id == DatabaseView.id)
            )
        )
        dependency_ids, binding_ids = await _dependency_ids(session, source.id)
        rules = await automations.retarget_project_rules(
            session, source.workspace_id, source.id, target.id
        )
        await move_project_connections(session, source.id, target.id, principal.user_id)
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
        # The connections and what they imported came along: databases go on following them.
        await session.execute(
            update(DatabaseSource)
            .where(DatabaseSource.project_id == source.id)
            .values(project_id=target.id)
        )
        # Recheck dependencies after all their inputs and outputs have moved.
        session.info["project_merge"] = True
        try:
            await _move_tree(session, principal, target.id, roots, root_boards, container.id)
        finally:
            session.info.pop("project_merge")
        await skills.leave_project(
            session, source.workspace_id, source.id, actor_id=principal.user_id
        )
        await session.execute(
            update(Skill)
            .where(Skill.project_id == source.id, Skill.level_rank < target.default_level_rank)
            .values(level_rank=target.default_level_rank)
        )
        await _move_project_records(session, source, target, container, site, form_ids, rules)
        await memory.publish_project_move(session, items, source.id)
        await _ensure_empty(session, source.id)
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
    return ProjectMerged(
        container_page_id=container.id,
        target_project_id=target.id,
        target_project_slug=target.slug,
    )


async def _transfer(
    session, principal, source, source_access, target, target_access, destination, confirm_name
) -> ProjectMergePreview | ProjectMerged:
    if confirm_name is not None:
        await project_transfer.lock_content(session, source, destination.workspace_id)
    plan = await project_transfer.plan_transfer(
        session, principal, source, source_access, target, destination
    )
    site = await sites.project_site(session, source.id)
    floor = await project_transfer.container_level(session, source)
    initial_rank = source.default_level_rank if target is None else floor
    if plan.ranks.get(initial_rank, 0) > (
        target_access.clearance_rank if target_access else destination.clearance_rank
    ):
        plan.blockers.append(project_transfer.Blocker(code="destination_clearance"))
    if target is not None:
        try:
            assert target_access is not None
            await _check_conflicts(
                session,
                source,
                target,
                None,
                principal=principal,
                source_access=source_access,
                target_access=target_access,
                ranks=plan.ranks,
            )
        except ApiError as error:
            plan.blockers.append(project_transfer.Blocker(code=error.code))
    visible_site = (
        site if site is not None and site.level_rank <= source_access.clearance_rank else None
    )
    counts = await _preview_counts(session, principal, source, visible_site)
    preview = ProjectMergePreview(
        source_name=source.name,
        counts=counts,
        gained_access=plan.gains,
        gained_total=sum(gain.count for gain in plan.gains),
        level_mapping=plan.levels,
        blockers=plan.blockers,
        people_not_in_destination=plan.people,
        people_not_in_destination_count=len(plan.people),
    )
    if confirm_name is None:
        return preview
    if plan.blockers:
        reasons = {
            "level": "A source confidentiality level has no equivalent in the destination",
            "private_audience": "Make private content non-private first",
            "source_clearance": "Someone with higher source clearance must move this project",
            "destination_clearance": "Higher destination clearance is required",
            "claude_levels": "Mapped levels would combine integration configurations or receipts",
            "automation_blocks": "Living blocks are linked to a rule or scope outside the move",
            "relations": "Remove database relations crossing the project boundary",
            "connections": "Connection owners need access to the destination",
            "connection_items": "A connection and its imported items span projects",
            "channels": "Channel members need membership in the destination workspace",
            "channel_integrations": "Disconnect workspace bots and webhooks from moving channels",
            "derived": "Some content depends on restricted or external sources",
            "imports_running": "Wait for running imports to finish",
            "project.merge_site": "Both projects have a public site",
            "project.merge_ingest": "Both projects have imports with the same source identifier",
            "project.merge_questions": "Both projects have matching knowledge health entries",
            "project.merge_claude_database": "Integration database configurations conflict",
            "project.merge_claude_receipts": "The destination has conflicting integration receipts",
            "project.merge_skills": "Both projects have skills with the same agent name",
            "project.merge_skills_clearance": (
                "Someone who reads every skill both projects can hold must move the skills"
            ),
        }
        detail = ". ".join(
            dict.fromkeys(reasons.get(block.code, block.code) for block in plan.blockers)
        )
        raise ApiError(
            409,
            "project.merge_blocked",
            f"{detail}.",
            params={"blockers": [block.model_dump(mode="json") for block in plan.blockers]},
        )

    with raise_on_unique(
        {
            "uq_memory_items_ingest_external_id": _ingest_conflict,
            "uq_ask_unanswered_workspace_id_project_id_kind_normalized": _question_conflict,
            "uq_public_sites_project_id": _site_conflict,
            "uq_claude_code_databases_project_id_level_rank_kind": lambda: ApiError(
                409,
                "project.merge_claude_database",
                "Confidentiality mapping would merge Claude Code database configurations.",
            ),
            "uq_claude_code_receipts_project_id_user_id_level_rank_key": _receipt_conflict,
            "uq_skills_project_id_slug": _skills_conflict,
        }
    ):
        return await _apply_transfer(
            session, principal, source, target, target_access, destination, plan, site, confirm_name
        )


async def _apply_transfer(
    session, principal, source, target, target_access, destination, plan, site, confirm_name
) -> ProjectMerged:
    container = None
    if target is None:
        target = await service.create_project(
            session,
            destination,
            name=source.name,
            slug=None,
            icon=source.icon,
            visibility=source.visibility,
            default_level_rank=plan.ranks[source.default_level_rank],
            fact_review_mode=source.fact_review_mode,
            include_name_in_audit=False,
        )
    else:
        floor = await project_transfer.container_level(session, source)
        container = await pages.create_page(
            session,
            principal,
            target_access,
            title=source.name,
            icon=source.icon,
            kind=PageKind.DOC,
            parent_id=None,
            level_rank=plan.ranks[floor],
        )
    container_id = container.id if container is not None else None
    rules = await automations.retarget_project_rules(
        session, source.workspace_id, source.id, target.id, cross_workspace=True
    )
    await _deduplicate_receipts(session, source.id, target.id, plan.ranks)
    await skills.leave_project(
        session, source.workspace_id, source.id, actor_id=principal.user_id, other_workspace=True
    )
    # An invitation stays in its workspace, and so does what is assigned to it.
    await handover.replace(
        session,
        source.workspace_id,
        [uuid.UUID(key) for key in await invited.labels(session, source.workspace_id)],
        None,
        project_id=source.id,
    )
    moved_ids = await project_transfer.move_content(
        session, source, target, plan.ranks, container_id
    )
    items = await memory.move_project_items(
        session, source.id, target.id, workspace_id=target.workspace_id, level_ranks=plan.ranks
    )
    await move_project_connections(
        session, source.id, target.id, None, workspace_id=target.workspace_id, ranks=plan.ranks
    )
    await automations.move_project_rules(
        session, source.id, target.id, rules, workspace_id=target.workspace_id
    )
    await project_transfer.move_automation_state(session, source, target, rules)
    if site is not None:
        site.level_rank = plan.ranks[site.level_rank]
        await sites.move_site(session, site, source.workspace_id, target.id, container_id)
    await memory.publish_project_move(session, items, source.id)
    await _ensure_empty(session, source.id, cross_workspace=True)
    await trash.move_to_trash(
        session,
        principal,
        "project",
        source.id,
        trash.TrashConfirmation(name=confirm_name),
    )
    await events.emit(
        session,
        "project.merged_into",
        workspace_id=source.workspace_id,
        target_type="project",
        target_id=source.id,
        metadata={"target_project_id": target.id, "target_workspace_id": target.workspace_id},
        payload={"source_ids": moved_ids, "retained_ids": moved_ids},
    )
    await realtime.publish(
        session, "tenancy.changed", {}, realtime.to_workspace(target.workspace_id)
    )
    return ProjectMerged(
        container_page_id=container_id,
        target_project_id=target.id,
        target_project_slug=target.slug,
    )
