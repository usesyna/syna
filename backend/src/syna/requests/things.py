"""What can be asked for, as one person reads it now, each kind by the rules of its domain."""

import uuid
from collections.abc import Callable

from sqlalchemy import (
    ColumnElement,
    Select,
    String,
    and_,
    case,
    false,
    func,
    literal,
    null,
    or_,
    select,
    union_all,
)
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions, weblinks
from syna.audiences.models import Audience
from syna.grants import service as grants
from syna.memory import access as memory
from syna.memory.models import MemoryItem
from syna.messaging.access import readable_conversations
from syna.messaging.models import Conversation, ConversationKind, ConversationMember
from syna.pages.models import Page
from syna.permissions import Principal, Role
from syna.requests.models import ThingKind
from syna.whiteboards.models import Whiteboard
from syna.workspaces.models import Project, Workspace

ADMINS = (Role.ADMIN, Role.OWNER)

#: Of a kind, the ids to look at.
Among = Callable[[ThingKind], Select]


def one(kind: ThingKind, target_id: uuid.UUID) -> Among:
    return lambda wanted: select(literal(target_id)).where(literal(wanted is kind))


def _text(value: str | None) -> ColumnElement[str | None]:
    return literal(value, type_=String) if value is not None else null().cast(String)


def seen(principal: Principal, among: Among, workspace_id: uuid.UUID | None = None) -> Select:
    """``SELECT kind, id, workspace_id, project_id, level_rank, title, kept_for, shares`` of
    the things the principal reads now. ``kept_for`` says who else decides on it: ``owner`` (a
    private page), ``row`` (people named in a row) or ``members`` (a private channel).
    ``shares``: whether the principal is among those who answer for it."""
    scope = permissions.access_scope(principal, workspace_id=workspace_id).cte()
    runs = scope.c.role.in_(ADMINS)
    me = principal.user_id

    def thing(kind: ThingKind, model, level, title, kept_for, shares) -> Select:
        columns = (
            literal(kind.value, type_=String).label("kind"),
            model.id.label("id"),
            model.workspace_id.label("workspace_id"),
            (model.id if model is Project else model.project_id).label("project_id"),
            level.label("level_rank"),
            title.label("title"),
            kept_for.label("kept_for"),
            shares.label("shares"),
        )
        return select(*columns).select_from(model).where(model.id.in_(among(kind)))

    page_kept = case(
        (Page.audience_id.is_(None), _text(None)),
        (Audience.page_owner_id.is_not(None), "owner"),
        else_="row",
    )
    conversations = (
        readable_conversations(principal, workspace_id=workspace_id, scope=scope)
        .where(
            Conversation.kind == ConversationKind.CHANNEL,
            Conversation.page_id.is_(None),
            Conversation.id.in_(among(ThingKind.CONVERSATION)),
        )
        .with_only_columns(
            literal(ThingKind.CONVERSATION.value, type_=String),
            Conversation.id,
            Conversation.workspace_id,
            Conversation.project_id,
            Conversation.level_rank,
            Conversation.name,
            case((Conversation.is_private, "members"), else_=_text(None)),
            func.coalesce(or_(runs, ConversationMember.is_manager), false()),
        )
    )
    given = (
        grants._held(principal)
        .where(Page.id.in_(among(ThingKind.PAGE)))
        .with_only_columns(
            literal(ThingKind.PAGE.value, type_=String),
            Page.id,
            Page.workspace_id,
            Page.project_id,
            Page.level_rank,
            Page.title,
            _text(None),
            false(),
        )
    )
    return union_all(
        thing(ThingKind.PROJECT, Project, literal(0), Project.name, _text(None), runs).join(
            scope, scope.c.project_id == Project.id
        ),
        thing(
            ThingKind.PAGE,
            Page,
            Page.level_rank,
            Page.title,
            page_kept,
            case((Audience.page_owner_id.is_not(None), Audience.page_owner_id == me), else_=runs),
        )
        .join(
            scope,
            permissions.content_visible(
                principal, scope, Page.project_id, Page.level_rank, audience_id=Page.audience_id
            ),
        )
        .outerjoin(Audience, Audience.id == Page.audience_id)
        .where(Page.trashed_at.is_(None)),
        thing(
            ThingKind.WHITEBOARD,
            Whiteboard,
            Whiteboard.level_rank,
            Whiteboard.title,
            _text(None),
            runs,
        )
        .join(
            scope,
            permissions.content_visible(
                principal, scope, Whiteboard.project_id, Whiteboard.level_rank
            ),
        )
        .where(Whiteboard.trashed_at.is_(None)),
        thing(
            ThingKind.MEMORY_ITEM,
            MemoryItem,
            MemoryItem.level_rank,
            func.coalesce(
                func.nullif(MemoryItem.title, ""),
                func.left(func.split_part(MemoryItem.body, "\n", 1), 160),
            ),
            _text(None),
            and_(runs, MemoryItem.audience_id.is_(None)),
        )
        .join(scope, memory.readable(principal, scope))
        .where(memory.evidence_readable(principal, scope)),
        conversations,
        given,
    )


async def reads(
    session: AsyncSession, user_id: uuid.UUID, kind: ThingKind, target_id: uuid.UUID
) -> bool:
    """Whether the person opens it now."""
    principal = Principal(user_id=user_id, two_step_verified=True)
    found = seen(principal, one(kind, target_id)).subquery()
    return bool(await session.scalar(select(select(found.c.id).exists())))


async def placed(
    session: AsyncSession, kind: ThingKind, target_id: uuid.UUID
) -> tuple[ThingKind, uuid.UUID, uuid.UUID, uuid.UUID] | None:
    """The kind, id, workspace and project of something that is there, for the server only.
    What only repeats another thing is that thing."""
    model = {
        ThingKind.PROJECT: Project,
        ThingKind.PAGE: Page,
        ThingKind.WHITEBOARD: Whiteboard,
        ThingKind.MEMORY_ITEM: MemoryItem,
        ThingKind.CONVERSATION: Conversation,
    }[kind]
    found = await session.get(model, target_id)
    if found is None:
        return None
    if isinstance(found, Conversation):
        if found.kind is not ConversationKind.CHANNEL or found.project_id is None:
            return None
        if found.page_id is not None:
            return await placed(session, ThingKind.PAGE, found.page_id)
    elif found.trashed_at is not None:
        return None
    project_id = found.id if isinstance(found, Project) else found.project_id
    active = await session.scalar(
        select(Project.id)
        .join(Workspace, Workspace.id == Project.workspace_id)
        .where(Project.id == project_id, permissions.active_project(Project.id))
    )
    if active is None:
        return None
    return kind, found.id, found.workspace_id, project_id


async def level_of(session: AsyncSession, kind: ThingKind, target_id: uuid.UUID) -> int:
    model = {
        ThingKind.PAGE: Page,
        ThingKind.WHITEBOARD: Whiteboard,
        ThingKind.MEMORY_ITEM: MemoryItem,
        ThingKind.CONVERSATION: Conversation,
    }.get(kind)
    if model is None:
        # Any clearance opens a project.
        return 0
    return await session.scalar(select(model.level_rank).where(model.id == target_id)) or 0


def path(kind: ThingKind, target_id: uuid.UUID, workspace: str, project: str) -> str:
    match kind:
        case ThingKind.PROJECT:
            return weblinks.project(workspace, project)
        case ThingKind.PAGE:
            return weblinks.any_page(target_id)
        case ThingKind.WHITEBOARD:
            return weblinks.whiteboard(workspace, project, target_id)
        case ThingKind.MEMORY_ITEM:
            return weblinks.memory_item(workspace, target_id)
        case ThingKind.CONVERSATION:
            return weblinks.conversation(workspace, target_id)
