"""Plan and apply the workspace-scoped part of a project move."""

import uuid
from collections import Counter
from dataclasses import dataclass, field

from pydantic import BaseModel, Field
from sqlalchemy import (
    case,
    delete,
    exists,
    func,
    literal,
    literal_column,
    or_,
    select,
    union,
    union_all,
    update,
)
from sqlalchemy.orm import aliased

from syna import permissions
from syna.ask.models import AskConversation, AskProposal, AskUnanswered
from syna.auth.models import User
from syna.auth.principal import principal_of_user
from syna.automations.models import (
    AutomationBatchCursor,
    AutomationOutboundWrite,
    AutomationPageBlock,
    AutomationRule,
    AutomationRun,
)
from syna.claude_code.models import ClaudeCodeDatabase, ClaudeCodeReceipt
from syna.comments.models import Comment, CommentThread
from syna.connections.models import Connection, ConnectionRun
from syna.databases.invited import INVITED, invited_among
from syna.databases.models import Database, DatabaseForm, DatabaseRow, DatabaseTemplate
from syna.favourites.models import Favourite
from syna.grants.models import PageGrant
from syna.imports.models import Import, ImportAsset, ImportState
from syna.memory.access import reachable
from syna.memory.models import MemoryItem, MemoryItemInputs
from syna.messaging.access import readable_conversations
from syna.messaging.integration_models import AssistantRequest, ConversationBot, IncomingWebhook
from syna.messaging.models import (
    Conversation,
    ConversationMember,
    CustomEmoji,
    Message,
    MessageAttachment,
    MessageReaction,
    ScheduledMessage,
)
from syna.messaging.references import mentioned_users as message_mentions
from syna.notifications.models import Notification
from syna.pages.models import (
    ContentDependency,
    Page,
    PageContributor,
    PageRevision,
    PurgedTarget,
)
from syna.sharing.content import mentioned_users
from syna.sharing.models import PublicLink, PublicLinkStatus, SuspendReason
from syna.sites.models import PublicSite
from syna.skills.models import Skill
from syna.storage.models import Attachment
from syna.synced_blocks.models import SyncedBlock, SyncedBlockRevision
from syna.templates.models import PageTemplate
from syna.whiteboards.models import Whiteboard
from syna.workspaces.models import (
    ConfidentialityLevel,
    Project,
    ProjectVisibility,
    Role,
    WorkspaceMember,
)
from syna.workspaces.schemas import AudienceGain

_LEVEL_CONTENT = (Page, Whiteboard, MemoryItem, Attachment, Connection, Conversation, Skill)
_LEVEL_RECORDS = (
    Import,
    PageTemplate,
    AskUnanswered,
    ClaudeCodeDatabase,
    ClaudeCodeReceipt,
    DatabaseForm,
    PublicSite,
    PublicLink,
    AssistantRequest,
)


class LevelMapping(BaseModel):
    source_rank: int
    source_name: str
    target_rank: int | None
    target_name: str | None
    count: int


class Blocker(BaseModel):
    code: str
    count: int | None = None
    names: list[str] = Field(default_factory=list)
    rank: int | None = None


class Person(BaseModel):
    user_id: uuid.UUID
    name: str


@dataclass
class Plan:
    levels: list[LevelMapping] = field(default_factory=list)
    ranks: dict[int, int] = field(default_factory=dict)
    blockers: list[Blocker] = field(default_factory=list)
    people: list[Person] = field(default_factory=list)
    gains: list[AudienceGain] = field(default_factory=list)


def mapped_rank(model, ranks: dict[int, int]):
    return case(ranks, value=model.level_rank, else_=model.level_rank)


def _project_rows(model, source_id):
    return select(model.id).where(model.project_id == source_id)


def _visible(model, principal, scope, source_id):
    if model is Conversation:
        return (
            readable_conversations(principal)
            .with_only_columns(Conversation.id)
            .where(Conversation.project_id == source_id)
        )
    if model is MemoryItem:
        return _project_rows(model, source_id).join(scope, reachable(principal, scope))
    stmt = _project_rows(model, source_id).join(
        scope,
        permissions.content_visible(
            principal,
            scope,
            model.project_id,
            model.level_rank,
            audience_id=getattr(model, "audience_id", None),
        ),
    )
    if model is Connection:
        stmt = stmt.where(model.owner_id.is_(None) | (model.owner_id == principal.user_id))
    return stmt


async def _level_plan(session, principal, source, source_access, destination, scope, plan):
    levels = (
        await session.execute(
            select(
                ConfidentialityLevel.workspace_id,
                ConfidentialityLevel.rank,
                ConfidentialityLevel.name,
            )
            .where(
                ConfidentialityLevel.workspace_id.in_(
                    (source.workspace_id, destination.workspace_id)
                )
            )
            .order_by(ConfidentialityLevel.workspace_id, ConfidentialityLevel.rank)
            .with_for_update(read=True)
        )
    ).all()
    target_levels = [(rank, name) for ws, rank, name in levels if ws == destination.workspace_id]
    source_names = {rank: name for ws, rank, name in levels if ws == source.workspace_id}
    visible_counts: Counter[int] = Counter()
    public_levels = set()
    private_count = 0
    has_private = False
    required = {source.default_level_rank}
    for model in (*_LEVEL_CONTENT, *_LEVEL_RECORDS):
        audience = getattr(model, "audience_id", None)
        private = audience.is_not(None) if audience is not None else literal(False)
        visible = (
            model.id.in_(_visible(model, principal, scope, source.id))
            if model in _LEVEL_CONTENT
            else literal(False)
        )
        groups = await session.execute(
            select(model.level_rank, private, func.count().filter(visible))
            .where(model.project_id == source.id, model.level_rank.is_not(None))
            .group_by(model.level_rank, private)
        )
        for rank, is_private, readable in groups:
            required.add(rank)
            if model in _LEVEL_CONTENT:
                visible_counts[rank] += readable
                if readable and not is_private:
                    public_levels.add(rank)
            if is_private:
                has_private = True
                private_count += readable

    revisions = (
        select(PageRevision.level_rank)
        .join(Page, Page.id == PageRevision.page_id)
        .where(Page.project_id == source.id)
    )
    required.update(await session.scalars(revisions.distinct()))
    contributors = (
        select(PageContributor.level_rank)
        .join(Page, Page.id == PageContributor.page_id)
        .where(Page.project_id == source.id)
    )
    required.update(await session.scalars(contributors.distinct()))
    synced = (
        select(SyncedBlockRevision.level_rank)
        .join(SyncedBlock, SyncedBlock.id == SyncedBlockRevision.block_id)
        .join(Page, Page.id == SyncedBlock.source_page_id)
        .where(Page.project_id == source.id)
    )
    required.update(await session.scalars(synced.distinct()))
    # Writer identities keep the level of their edit across workspaces.
    for model in (Page, Whiteboard):
        written_at = func.coalesce(
            model.updated_level_rank, model.updated_by_agent["level_rank"].as_integer()
        )
        writers = select(written_at).where(model.project_id == source.id, written_at.is_not(None))
        required.update(await session.scalars(writers.distinct()))
    created_at = Page.created_by_agent["level_rank"].as_integer()
    created = select(created_at).where(Page.project_id == source.id, created_at.is_not(None))
    required.update(await session.scalars(created.distinct()))
    # The floor an imported file keeps is mapped with the move, even when nothing else uses it.
    floors = select(ImportAsset.level_floor).where(
        ImportAsset.attachment_id.in_(_ids(source.id)), ImportAsset.level_floor.is_not(None)
    )
    required.update(await session.scalars(floors.distinct()))
    provenance = select(ContentDependency.provenance).where(
        ContentDependency.target_id.in_(_ids(source.id))
    )
    required.update(
        entry["level_rank"]
        for entries in await session.scalars(provenance)
        for entry in entries
        if entry["level_rank"] is not None
    )
    if has_private:
        plan.blockers.append(Blocker(code="private_audience", count=private_count or None))
    if any(rank > source_access.clearance_rank for rank in required):
        plan.blockers.append(Blocker(code="source_clearance"))
    for rank in sorted(required):
        target_rank, target_name = next(
            ((level, name) for level, name in target_levels if level >= rank), (None, None)
        )
        if target_rank is not None:
            plan.ranks[rank] = target_rank
        if visible_counts[rank] or rank == source.default_level_rank:
            plan.levels.append(
                LevelMapping(
                    source_rank=rank,
                    source_name=source_names.get(rank, str(rank)),
                    target_rank=target_rank,
                    target_name=target_name,
                    count=visible_counts[rank],
                )
            )
        if target_rank is None:
            disclose = visible_counts[rank] > 0 or rank == source.default_level_rank
            blocker = Blocker(
                code="level",
                rank=rank if disclose else None,
                count=visible_counts[rank] if disclose else None,
                names=[source_names.get(rank, str(rank))] if disclose else [],
            )
            if blocker not in plan.blockers:
                plan.blockers.append(blocker)
    return public_levels


async def _relation_blocker(session, principal, source, scope, plan):
    prop = func.jsonb_array_elements(Database.properties).table_valued("value").lateral()
    related = aliased(Page)
    pairs = (
        select(Page.id, related.id.label("related_id"))
        .join(Database, Database.id == Page.id)
        .join(prop, prop.c.value.op("->>")("type") == "relation")
        .outerjoin(
            related,
            prop.c.value.op("->")("config").op("->>")("database_id")
            == related.id.cast(Page.title.type),
        )
        .where(
            or_(Page.project_id == source.id, related.project_id == source.id),
            Page.project_id.is_distinct_from(related.project_id),
            prop.c.value.op("->>")("deleted_at").is_(None),
        )
        .subquery()
    )
    ids = union(select(pairs.c.id), select(pairs.c.related_id))
    readable = (
        select(Page.title)
        .join(
            scope,
            permissions.content_visible(
                principal, scope, Page.project_id, Page.level_rank, audience_id=Page.audience_id
            ),
        )
        .where(Page.id.in_(ids))
    )
    if await session.scalar(select(exists(select(pairs.c.id)))):
        plan.blockers.append(
            Blocker(code="relations", names=sorted(set(await session.scalars(readable))))
        )


async def _destination_access(session, source, target, workspace_id):
    if target is not None:
        scope = permissions.workspace_access_overview(workspace_id).subquery()
        rows = await session.execute(
            select(scope.c.user_id, scope.c.role, scope.c.clearance_rank).where(
                scope.c.project_id == target.id
            )
        )
        return {user_id: (role, level) for user_id, role, level in rows}
    members = permissions.workspace_members_with_access(workspace_id).subquery()
    rows = await session.execute(
        select(members.c.user_id, members.c.role, WorkspaceMember.clearance_rank).join(
            WorkspaceMember,
            (WorkspaceMember.workspace_id == workspace_id)
            & (WorkspaceMember.user_id == members.c.user_id),
        )
    )
    return {
        user_id: (role, permissions.UNLIMITED_CLEARANCE if role == Role.OWNER else level)
        for user_id, role, level in rows
        if source.visibility == ProjectVisibility.WORKSPACE or role.at_least(Role.ADMIN)
    }


async def _connection_blocker(
    session, principal, source, source_access, target, destination, access, plan
):
    connections = await session.scalars(
        select(Connection)
        .where(Connection.project_id == source.id)
        .order_by(Connection.id)
        .with_for_update(key_share=True, nowait=True)
    )
    names = []
    blocked = False
    for connection in connections:
        # Shared sources have no personal owner; their creator is responsible for transfer.
        owner = connection.owner_id or connection.created_by_id
        rank = plan.ranks.get(connection.level_rank)
        grant = access.get(owner)
        allowed = grant is not None and rank is not None and grant[1] >= rank
        if allowed:
            allowed = grant[0].at_least(Role.EDITOR)
        if allowed:
            identity = await principal_of_user(session, owner)
            workspace = await permissions.get_workspace_access(
                session, identity, destination.workspace_id
            )
            allowed = workspace is not None
            if allowed and target is not None:
                allowed = (
                    await permissions.get_project_access(session, identity, target.id) is not None
                )
        if not allowed:
            blocked = True
            if (
                connection.owner_id in (None, principal.user_id)
                and connection.level_rank <= source_access.clearance_rank
                and connection.audience_id is None
            ):
                names.append(connection.name)
    if blocked:
        plan.blockers.append(Blocker(code="connections", names=sorted(names)))

    split = await session.scalar(
        select(
            exists().where(
                MemoryItem.connection_id == Connection.id,
                (MemoryItem.project_id == source.id).is_distinct_from(
                    Connection.project_id == source.id
                ),
                or_(MemoryItem.project_id == source.id, Connection.project_id == source.id),
            )
        )
    )
    if split:
        plan.blockers.append(Blocker(code="connection_items"))


async def _channel_blockers(session, principal, source, members, plan):
    channels = _project_rows(Conversation, source.id)
    readable = readable_conversations(principal).with_only_columns(Conversation.id)
    missing = select(ConversationMember.conversation_id).where(
        ConversationMember.conversation_id.in_(channels),
        ConversationMember.user_id.not_in(members),
    )
    blocked = select(Conversation.name, Conversation.id.in_(readable)).where(
        Conversation.id.in_(missing)
    )
    rows = (await session.execute(blocked)).all()
    if rows:
        plan.blockers.append(
            Blocker(code="channels", names=sorted(name for name, shown in rows if shown and name))
        )
    for model in (ConversationBot, IncomingWebhook):
        if await session.scalar(select(exists().where(model.conversation_id.in_(channels)))):
            plan.blockers.append(Blocker(code="channel_integrations"))
            break


async def _people(session, principal, source, scope, members):
    page_ids = _visible(Page, principal, scope, source.id)
    item_ids = _visible(MemoryItem, principal, scope, source.id)
    channel_ids = _visible(Conversation, principal, scope, source.id)
    threads = select(CommentThread.id).where(
        or_(CommentThread.target_id.in_(page_ids), CommentThread.target_id.in_(item_ids))
    )
    ids = set()
    for snapshot, owner_id in await session.execute(
        select(Page.content_json, Page.owner_id).where(Page.id.in_(page_ids))
    ):
        ids.update(mentioned_users(snapshot))
        if owner_id is not None:
            ids.add(owner_id)
    templates = (
        select(PageTemplate.content)
        .join(
            scope,
            permissions.content_visible(
                principal, scope, PageTemplate.project_id, PageTemplate.level_rank
            ),
        )
        .where(
            PageTemplate.source_id.in_(page_ids),
            PageTemplate.shared | (PageTemplate.created_by_id == principal.user_id),
        )
    )
    for snapshot in await session.scalars(templates):
        ids.update(mentioned_users(snapshot))
    for author, mentions in await session.execute(
        select(Comment.author_id, Comment.mentioned_user_ids).where(
            Comment.thread_id.in_(threads), Comment.deleted_at.is_(None)
        )
    ):
        if author:
            ids.add(author)
        ids.update(mentions)
    for mentions in await session.scalars(
        select(Message.mentions).where(
            Message.conversation_id.in_(channel_ids), Message.deleted_at.is_(None)
        )
    ):
        ids.update(message_mentions(mentions))
    for model, database_id in (
        (DatabaseRow, Page.parent_id),
        (DatabaseTemplate, DatabaseTemplate.database_id),
    ):
        rows = await session.execute(
            select(Database.properties, model.values)
            .select_from(model)
            .join(Page, Page.id == (model.id if model is DatabaseRow else database_id))
            .join(Database, Database.id == database_id)
            .where(Page.id.in_(page_ids))
        )
        for properties, values in rows:
            for prop in properties:
                if prop["type"] == "person":
                    ids.update(uuid.UUID(value) for value in (values.get(prop["id"]) or ()))
    if not ids:
        return []
    waiting = await invited_among(session, ids)
    return [
        # Rows assigned to people who are only invited here: they stay unassigned there.
        *(Person(user_id=invite_id, name=INVITED) for invite_id in sorted(waiting)),
    ] + [
        Person(user_id=user_id, name=name)
        for user_id, name in await session.execute(
            select(User.id, User.name)
            .where(User.id.in_(ids), User.id.not_in(members))
            .order_by(User.name, User.id)
        )
    ]


def _ids(source_id):
    page_ids = _project_rows(Page, source_id)
    channel_ids = _project_rows(Conversation, source_id)
    board_ids = _project_rows(Whiteboard, source_id)
    items = _project_rows(MemoryItem, source_id)
    messages = select(Message.id).where(Message.conversation_id.in_(channel_ids))
    bindings = select(AutomationPageBlock.id).where(AutomationPageBlock.page_id.in_(page_ids))
    comments = (
        select(Comment.id)
        .join(CommentThread, CommentThread.id == Comment.thread_id)
        .where(CommentThread.target_id.in_(union_all(page_ids, items)))
    )
    channel_files = select(MessageAttachment.attachment_id).where(
        MessageAttachment.conversation_id.in_(channel_ids)
    )
    content = union_all(
        page_ids,
        channel_ids,
        board_ids,
        items,
        messages,
        bindings,
        comments,
        channel_files,
        _project_rows(Attachment, source_id),
    )
    return content


async def _dependencies_blocker(session, source, visibility, plan):
    ids = list(await session.scalars(_ids(source.id)))
    moved = set(ids)
    external = False
    for inputs in await session.scalars(
        select(Page.source_ids).where(Page.project_id == source.id)
    ):
        external |= not moved.issuperset(inputs)
    for row in await session.scalars(
        select(ContentDependency).where(ContentDependency.target_id.in_(ids))
    ):
        external |= not moved.issuperset(row.source_ids) or any(
            entry.get("audience_id")
            or (entry.get("project_private") and visibility == ProjectVisibility.WORKSPACE)
            for entry in row.provenance
        )
    for row in await session.scalars(select(MemoryItemInputs).where(MemoryItemInputs.id.in_(ids))):
        external |= row.unknown or not moved.issuperset(row.input_ids)
    for question in await session.scalars(
        select(AskUnanswered).where(AskUnanswered.project_id == source.id)
    ):
        external |= bool(question.audience_ids or set(question.project_ids) - {source.id})
        external |= question.page_id is not None and question.page_id not in moved
    external |= bool(
        await session.scalar(
            select(
                exists().where(
                    AskUnanswered.project_id.is_distinct_from(source.id),
                    AskUnanswered.workspace_id == source.workspace_id,
                    AskUnanswered.project_ids.contains([source.id]),
                )
            )
        )
    )
    # Leave dependent content in other projects intact by refusing the split.
    if ids:
        external |= bool(
            await session.scalar(
                select(
                    exists().where(
                        ContentDependency.target_id.not_in(ids),
                        ContentDependency.source_ids.overlap(ids),
                    )
                    | exists().where(Page.project_id != source.id, Page.source_ids.overlap(ids))
                    | exists().where(
                        MemoryItemInputs.id.not_in(ids), MemoryItemInputs.input_ids.overlap(ids)
                    )
                )
            )
        )
    binding_crosses_projects = await session.scalar(
        select(
            exists().where(
                AutomationPageBlock.page_id == Page.id,
                AutomationPageBlock.rule_id == AutomationRule.id,
                or_(
                    (Page.project_id == source.id)
                    & AutomationRule.project_id.is_distinct_from(source.id),
                    (Page.project_id != source.id) & (AutomationRule.project_id == source.id),
                    (Page.project_id == source.id)
                    & AutomationPageBlock.scope_project_id.is_not(None)
                    & (AutomationPageBlock.scope_project_id != source.id),
                ),
            )
        )
    )
    if binding_crosses_projects:
        plan.blockers.append(Blocker(code="automation_blocks"))
    if external:
        plan.blockers.append(Blocker(code="derived"))


async def plan_transfer(session, principal, source, source_access, target, destination):
    plan = Plan()
    scope = permissions.access_scope_cte(principal)
    members = permissions.workspace_members_with_access(
        destination.workspace_id, guests=True
    ).with_only_columns(WorkspaceMember.user_id)
    levels = await _level_plan(session, principal, source, source_access, destination, scope, plan)
    await _relation_blocker(session, principal, source, scope, plan)
    access = await _destination_access(session, source, target, destination.workspace_id)
    await _connection_blocker(
        session, principal, source, source_access, target, destination, access, plan
    )
    await _channel_blockers(session, principal, source, members, plan)
    await _dependencies_blocker(
        session, source, target.visibility if target else source.visibility, plan
    )
    if plan.ranks:
        for model, keys in (
            (ClaudeCodeDatabase, (ClaudeCodeDatabase.kind,)),
            (ClaudeCodeReceipt, (ClaudeCodeReceipt.user_id, ClaudeCodeReceipt.key)),
        ):
            collision = (
                select(model.project_id)
                .where(model.project_id == source.id)
                .group_by(model.project_id, mapped_rank(model, plan.ranks), *keys)
                .having(func.count() > 1)
            )
            if await session.scalar(select(collision.exists())):
                plan.blockers.append(Blocker(code="claude_levels"))
                break
    if await session.scalar(
        select(
            exists().where(
                Import.project_id == source.id,
                Import.state.in_((ImportState.QUEUED, ImportState.RUNNING)),
            )
        )
    ):
        plan.blockers.append(Blocker(code="imports_running"))
    plan.people = await _people(session, principal, source, scope, members)
    if not plan.blockers:
        before = permissions.workspace_access_overview(source.workspace_id).subquery()
        clearances = dict(
            (
                await session.execute(
                    select(before.c.user_id, before.c.clearance_rank).where(
                        before.c.project_id == source.id
                    )
                )
            ).all()
        )
        container_rank = (
            plan.ranks[await container_level(session, source)] if target is not None else None
        )
        gains = Counter(
            (role, clearance)
            for user_id, (role, clearance) in access.items()
            if (
                user_id not in clearances
                and (container_rank is None or container_rank <= clearance)
            )
            or any(
                clearances.get(user_id, -1) < rank and plan.ranks[rank] <= clearance
                for rank in levels
            )
        )
        plan.gains = [
            AudienceGain(role=role, clearance_rank=clearance, count=count)
            for (role, clearance), count in sorted(gains.items())
        ]
    return plan


async def move_content(session, source, target, ranks, container_id):
    source_id = source.id
    workspace_id = target.workspace_id
    location = {"workspace_id": workspace_id, "project_id": target.id}
    page_ids = list(await session.scalars(_project_rows(Page, source_id)))
    board_ids = list(await session.scalars(_project_rows(Whiteboard, source_id)))
    channel_ids = list(await session.scalars(_project_rows(Conversation, source_id)))
    form_ids = list(await session.scalars(_project_rows(DatabaseForm, source_id)))
    content_ids = list(await session.scalars(_ids(source_id)))
    thread_ids = list(
        await session.scalars(
            select(CommentThread.id).where(CommentThread.target_id.in_(content_ids))
        )
    )

    def writer_levels(model):
        rank = model.updated_level_rank
        agent_rank = model.updated_by_agent["level_rank"].as_integer()
        return {
            "updated_level_rank": case(ranks, value=rank, else_=rank),
            "updated_by_agent": func.jsonb_set(
                model.updated_by_agent,
                literal_column("'{level_rank}'::text[]"),
                func.to_jsonb(case(ranks, value=agent_rank, else_=agent_rank)),
            ),
        }

    created_rank = Page.created_by_agent["level_rank"].as_integer()

    # The composite parent foreign keys are checked at the end of each statement.
    boards = (
        update(Whiteboard)
        .where(Whiteboard.project_id == source_id)
        .values(
            **location,
            level_rank=mapped_rank(Whiteboard, ranks),
            **writer_levels(Whiteboard),
            parent_page_id=func.coalesce(
                Whiteboard.parent_page_id, container_id, type_=Whiteboard.parent_page_id.type
            ),
        )
        .cte("moved_boards")
    )
    await session.execute(
        update(Page)
        .where(Page.project_id == source_id)
        .values(
            **location,
            level_rank=mapped_rank(Page, ranks),
            parent_id=func.coalesce(Page.parent_id, container_id, type_=Page.parent_id.type),
            **writer_levels(Page),
            created_by_agent=func.jsonb_set(
                Page.created_by_agent,
                literal_column("'{level_rank}'::text[]"),
                func.to_jsonb(case(ranks, value=created_rank, else_=created_rank)),
            ),
        )
        .add_cte(boards)
    )
    await session.execute(
        update(PageRevision)
        .where(PageRevision.page_id.in_(page_ids))
        .values(level_rank=mapped_rank(PageRevision, ranks))
    )
    await session.execute(
        update(PageContributor)
        .where(PageContributor.page_id.in_(page_ids))
        .values(level_rank=mapped_rank(PageContributor, ranks))
    )
    # Synced blocks belong to the workspace of their original page, and so do the levels
    # their revisions were written at.
    await session.execute(
        update(SyncedBlockRevision)
        .where(
            SyncedBlockRevision.block_id.in_(
                select(SyncedBlock.id).where(SyncedBlock.source_page_id.in_(page_ids))
            )
        )
        .values(level_rank=mapped_rank(SyncedBlockRevision, ranks))
    )
    await session.execute(
        update(SyncedBlock)
        .where(SyncedBlock.source_page_id.in_(page_ids))
        .values(workspace_id=workspace_id, updated_at=SyncedBlock.updated_at)
    )
    await session.execute(
        update(PurgedTarget)
        .where(PurgedTarget.project_id == source_id)
        .values(project_id=target.id, level_rank=mapped_rank(PurgedTarget, ranks))
    )
    channel_members = (
        update(ConversationMember)
        .where(ConversationMember.conversation_id.in_(channel_ids))
        .values(workspace_id=workspace_id)
        .cte("moved_members")
    )
    await session.execute(
        update(Conversation)
        .where(Conversation.project_id == source_id)
        .values(
            **location,
            level_rank=mapped_rank(Conversation, ranks),
            updated_at=Conversation.updated_at,
        )
        .add_cte(channel_members)
    )
    await session.execute(
        update(Attachment)
        .where(
            Attachment.id.in_(
                select(MessageAttachment.attachment_id).where(
                    MessageAttachment.conversation_id.in_(channel_ids)
                )
            )
        )
        .values(workspace_id=workspace_id)
    )
    # A reaction keeps its text when its original workspace emoji is unavailable.
    await session.execute(
        update(MessageReaction)
        .where(
            MessageReaction.message_id.in_(
                select(Message.id).where(Message.conversation_id.in_(channel_ids))
            ),
            MessageReaction.custom_emoji_id.in_(
                select(CustomEmoji.id).where(CustomEmoji.workspace_id == source.workspace_id)
            ),
        )
        .values(custom_emoji_id=None)
    )
    await session.execute(
        update(ScheduledMessage)
        .where(ScheduledMessage.conversation_id.in_(channel_ids))
        .values(workspace_id=workspace_id)
    )
    for model in (
        Attachment,
        Import,
        PageTemplate,
        AskUnanswered,
        ClaudeCodeDatabase,
        ClaudeCodeReceipt,
        DatabaseForm,
        AssistantRequest,
    ):
        values = location if hasattr(model, "workspace_id") else {"project_id": target.id}
        await session.execute(
            update(model)
            .where(model.project_id == source_id)
            .values(**values, level_rank=mapped_rank(model, ranks))
        )
    # A skill is never less confidential than the default level of the project it joins.
    await session.execute(
        update(Skill)
        .where(Skill.project_id == source_id)
        .values(
            **location,
            level_rank=func.greatest(mapped_rank(Skill, ranks), target.default_level_rank),
        )
    )
    await session.execute(
        update(DatabaseForm)
        .where(DatabaseForm.id.in_(form_ids), DatabaseForm.token_hash.is_not(None))
        .values(needs_attention=True)
    )
    await session.execute(
        update(AskProposal)
        .where(
            AskProposal.conversation_id.in_(_project_rows(AskConversation, source_id)),
            AskProposal.status.in_(("pending", "applying")),
        )
        .values(status="stale")
    )
    await session.execute(
        update(AskConversation).where(AskConversation.project_id == source_id).values(**location)
    )
    # Historical turns keep the workspace whose model wrote the answer. Workspace-wide
    # knowledge health entries stay in their original workspace and retain their guards.
    await session.execute(
        update(AskUnanswered)
        .where(
            AskUnanswered.workspace_id == workspace_id,
            AskUnanswered.project_id == target.id,
            AskUnanswered.project_ids.contains([source_id]),
        )
        .values(project_ids=[target.id])
    )
    for model, owner in (
        (ImportAsset, ImportAsset.attachment_id),
        (AutomationOutboundWrite, AutomationOutboundWrite.connection_id),
        (ConnectionRun, ConnectionRun.connection_id),
        (CommentThread, CommentThread.target_id),
        (ContentDependency, ContentDependency.target_id),
        (AutomationPageBlock, AutomationPageBlock.page_id),
    ):
        ids = (
            _project_rows(Connection, source_id)
            if model in (AutomationOutboundWrite, ConnectionRun)
            else content_ids
        )
        await session.execute(update(model).where(owner.in_(ids)).values(workspace_id=workspace_id))
    # The floor an imported file keeps is a level of the workspace too.
    await session.execute(
        update(ImportAsset)
        .where(ImportAsset.attachment_id.in_(content_ids), ImportAsset.level_floor.is_not(None))
        .values(
            level_floor=case(ranks, value=ImportAsset.level_floor, else_=ImportAsset.level_floor)
        )
    )
    # Internal provenance follows the relocated inputs. Private historical grants
    # and inputs outside this move are checked while building the plan.
    for dependency in await session.scalars(
        select(ContentDependency).where(ContentDependency.target_id.in_(content_ids))
    ):
        dependency.provenance = [
            {
                **entry,
                "workspace_id": str(workspace_id),
                "project_id": str(target.id),
                "level_rank": ranks[entry["level_rank"]]
                if entry["level_rank"] is not None
                else None,
            }
            for entry in dependency.provenance
        ]
    await session.execute(
        update(Notification)
        .where(
            Notification.workspace_id == source.workspace_id,
            Notification.source_id.in_(content_ids)
            | Notification.target_id.in_(content_ids)
            | Notification.thread_id.in_(thread_ids),
        )
        .values(workspace_id=workspace_id)
    )
    await session.execute(
        update(PublicLink)
        .where(PublicLink.page_id.in_(page_ids), PublicLink.status != PublicLinkStatus.REVOKED)
        .values(
            **location,
            level_rank=mapped_rank(PublicLink, ranks),
            status=PublicLinkStatus.SUSPENDED,
            suspended_reason=SuspendReason.MOVED,
        )
    )
    # Shared with people of the workspace it leaves: they are not in the other one.
    await session.execute(delete(PageGrant).where(PageGrant.page_id.in_(page_ids)))
    await _move_favourites(session, source, target, page_ids, board_ids, channel_ids)
    return content_ids


async def _move_favourites(session, source, target, pages, boards, channels):
    moved = (
        Favourite.page_id.in_(pages)
        | Favourite.whiteboard_id.in_(boards)
        | Favourite.conversation_id.in_(channels)
        | (Favourite.project_id == source.id)
    )
    members = permissions.workspace_members_with_access(target.workspace_id, guests=True)
    duplicate = aliased(Favourite)
    duplicates = exists().where(
        duplicate.workspace_id == target.workspace_id,
        duplicate.user_id == Favourite.user_id,
        or_(
            duplicate.page_id == Favourite.page_id,
            duplicate.whiteboard_id == Favourite.whiteboard_id,
            duplicate.conversation_id == Favourite.conversation_id,
            (Favourite.project_id == source.id) & (duplicate.project_id == target.id),
        ),
    )
    await session.execute(
        delete(Favourite).where(
            Favourite.workspace_id == source.workspace_id,
            moved,
            Favourite.user_id.not_in(members.with_only_columns(WorkspaceMember.user_id))
            | duplicates,
        )
    )
    await session.execute(
        update(Favourite)
        .where(Favourite.workspace_id == source.workspace_id, moved)
        .values(
            workspace_id=target.workspace_id,
            project_id=case(
                (Favourite.project_id == source.id, target.id), else_=Favourite.project_id
            ),
        )
    )


async def move_automation_state(session, source, target, rules):
    await session.execute(
        update(AutomationRun)
        .where(AutomationRun.rule_id.in_([rule.id for rule in rules]))
        .values(workspace_id=target.workspace_id)
    )
    moved_rules = select(AutomationRule.id).where(AutomationRule.project_id == target.id)
    await session.execute(
        update(AutomationOutboundWrite)
        .where(AutomationOutboundWrite.rule_id.in_(moved_rules))
        .values(workspace_id=target.workspace_id)
    )
    await session.execute(
        update(AutomationBatchCursor)
        .where(
            AutomationBatchCursor.project_id == source.id,
            AutomationBatchCursor.rule_id.in_(moved_rules),
        )
        .values(project_id=target.id)
    )
    await session.execute(
        update(AutomationPageBlock)
        .where(
            AutomationPageBlock.scope_project_id == source.id,
            AutomationPageBlock.workspace_id == target.workspace_id,
        )
        .values(scope_project_id=target.id)
    )

    await session.execute(
        update(AutomationPageBlock)
        .where(
            AutomationPageBlock.scope_project_id == source.id,
            AutomationPageBlock.workspace_id == source.workspace_id,
        )
        .values(scope_project_id=None)
    )


async def container_level(session, source):
    roots = union_all(
        select(Page.level_rank).where(Page.project_id == source.id, Page.parent_id.is_(None)),
        select(Whiteboard.level_rank).where(
            Whiteboard.project_id == source.id, Whiteboard.parent_page_id.is_(None)
        ),
    ).subquery()
    floor = await session.scalar(select(func.min(roots.c.level_rank)))
    return source.default_level_rank if floor is None else floor


async def lock_content(session, source, destination_id):
    # New project-owned rows and channel members take foreign-key locks.
    await session.execute(
        select(Project.id).where(Project.id == source.id).with_for_update(nowait=True)
    )
    await session.execute(
        select(WorkspaceMember.id)
        .where(WorkspaceMember.workspace_id == destination_id)
        .order_by(WorkspaceMember.id)
        .with_for_update(read=True, nowait=True)
    )
    await session.execute(
        select(Database.id)
        .where(Database.id.in_(_project_rows(Page, source.id)))
        .order_by(Database.id)
        .with_for_update(key_share=True, nowait=True)
    )
    for model in (Page, Whiteboard, MemoryItem, Conversation, Skill, *_LEVEL_RECORDS):
        # Keep ranks, provenance and channel membership stable until relocation.
        await session.execute(
            _project_rows(model, source.id).order_by(model.id).with_for_update(nowait=True)
        )
