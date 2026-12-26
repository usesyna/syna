"""Save and reuse a page snapshot without widening access to its content."""

import uuid
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import CTE, ColumnElement, Select, Text, and_, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from syna import events, permissions
from syna.audit import router as audit
from syna.audit.models import AuditEvent
from syna.errors import ApiError
from syna.memory import access as memory
from syna.pages import dependencies, document, markdown
from syna.pages import service as pages
from syna.pages.models import Page, PageKind
from syna.pages.realtime import rooms
from syna.pages.template_catalog import BUILT_INS, Language
from syna.permissions import Principal, ProjectAccess
from syna.templates.models import PageTemplate
from syna.workspaces import hold
from syna.workspaces.models import Project, ProjectVisibility, Role

type Json = dict[str, Any]


class SavePageTemplate(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    description: str = Field(default="", max_length=500)
    shared: bool = False
    structure_only: bool = False


class CreateFromPageTemplate(BaseModel):
    template_id: str = Field(max_length=64)
    language: Language = "en"
    parent_id: uuid.UUID | None = None


class PageTemplateOut(BaseModel):
    id: str
    name: str
    description: str
    scope: Literal["built_in", "workspace", "personal"]
    project_id: uuid.UUID | None = Field(
        default=None,
        description="The only project it can be used in; null for every project of the workspace.",
    )
    can_manage: bool = Field(
        default=False, description="Whether the caller may rename or delete it."
    )
    level_rank: int | None = None
    preview: str


class UpdatePageTemplate(BaseModel):
    """Only the fields present in the body change."""

    name: Annotated[
        str | None, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
    ] = None
    description: str | None = Field(default=None, max_length=500)


def _travels() -> ColumnElement[bool]:
    """Whether a template can be used outside the project it comes from: only when everyone in
    the workspace may open that project, and its page has no narrower readers or sources."""
    return and_(
        Page.audience_id.is_(None),
        PageTemplate.has_inserted_answer.is_(False),
        ~dependencies.has_inputs(Page.id),
        select(Project.id)
        .where(
            Project.id == PageTemplate.project_id,
            permissions.readership() == ProjectVisibility.WORKSPACE,
        )
        .exists(),
    )


def _manages(principal: Principal, scope: CTE) -> ColumnElement[bool]:
    """Who made a template, or an admin of its project, may rename or delete it."""
    return or_(
        PageTemplate.created_by_id == principal.user_id,
        scope.c.role.in_([Role.OWNER, Role.ADMIN]),
    )


def _visible(principal: Principal, workspace_id: uuid.UUID) -> Select:
    scope = permissions.access_scope_cte(principal, workspace_id=workspace_id)
    return (
        select(PageTemplate, func.greatest(PageTemplate.level_rank, Page.level_rank))
        .join(Page, Page.id == PageTemplate.source_id)
        .join(scope, scope.c.project_id == Page.project_id)
        .where(
            PageTemplate.workspace_id == workspace_id,
            Page.project_id == PageTemplate.project_id,
            Page.trashed_at.is_(None),
            permissions.content_visible(
                principal, scope, Page.project_id, Page.level_rank, audience_id=Page.audience_id
            ),
            permissions.content_visible(
                principal, scope, PageTemplate.project_id, PageTemplate.level_rank
            ),
            or_(PageTemplate.shared, PageTemplate.created_by_id == principal.user_id),
        )
    )


async def _audited_template(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    _include_deleted: bool = False,
) -> ColumnElement[bool]:
    visible_ids = _visible(principal, workspace_id).with_only_columns(cast(PageTemplate.id, Text))
    return AuditEvent.target_id.in_(visible_ids)


audit.restrict_to_readers("page_template", _audited_template)


def _prune(
    node: Json,
    *,
    items: set[str],
    mentioned: set[str],
    structure_only: bool = False,
    keep_text: bool = True,
    synced: bool = True,
) -> Json | None:
    kind = node["type"]
    attrs = node.get("attrs", {})
    if kind == "userMention":
        return None
    if kind == "databaseFilter" and attrs.get("person") != "me":
        return {**node, "attrs": {**attrs, "person": ""}}
    if kind == document.DATE_MENTION:
        # A copy reminds nobody.
        return {**node, "attrs": {**attrs, "remind": ""}} if keep_text else None
    if kind == "memoryCitation" and attrs.get("itemId") not in items:
        return None
    if kind == "pageMention" and attrs.get("pageId") not in mentioned:
        return None
    if kind in {"text", "memoryCitation", "pageMention", "hardBreak"} and not keep_text:
        return None
    if kind in {
        "image",
        "video",
        "audio",
        "file",
        "databaseView",
        "whiteboard",
        "embed",
        "childPages",
    }:
        return {"type": "paragraph"}
    if kind == document.SYNCED_BLOCK and not synced:
        return {"type": "paragraph"}
    if kind == document.BUTTON and (
        structure_only or not str(attrs.get("url") or "").startswith("https://")
    ):
        return {"type": "paragraph"}
    if structure_only and kind in {"bookmark", "math"}:
        return {"type": "paragraph"}
    result = node.copy()
    if kind == "checkListItem":
        result["attrs"] = {**attrs, "checked": False}
    if "content" in node:
        retain = keep_text
        if structure_only and kind not in {
            "doc",
            "blockGroup",
            "blockContainer",
            "heading",
            "columnList",
            "column",
            "table",
            "tableRow",
            "tableCell",
            "tableHeader",
        }:
            retain = False
        result["content"] = [
            kept
            for child in node["content"]
            if (
                kept := _prune(
                    child,
                    items=items,
                    mentioned=mentioned,
                    structure_only=structure_only,
                    keep_text=retain,
                    synced=synced,
                )
            )
            is not None
        ]
    if kind == document.COLUMN and not result.get("content"):
        result["content"] = [
            {
                "type": "blockContainer",
                "attrs": {"id": str(uuid.uuid4())},
                "content": [{"type": "paragraph"}],
            }
        ]
    return result


async def _filtered(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    content: Json | None,
    rank: int,
    *,
    structure_only: bool = False,
    synced: bool = True,
) -> Json | None:
    if content is None:
        return None
    item_ids, page_ids = document.references(content)
    resolved = await memory.resolve_references(
        session, principal, item_ids, workspace_id=workspace_id
    )
    # The copy may have other readers. Only in-project references without a narrower
    # audience can travel with it.
    mentions = (
        await session.scalars(
            pages.visible_pages(principal, project_id=project_id)
            .with_only_columns(Page.id)
            .where(
                Page.id.in_(page_ids),
                Page.workspace_id == workspace_id,
                Page.trashed_at.is_(None),
                Page.audience_id.is_(None),
                Page.level_rank <= rank,
            )
        )
        if page_ids
        else ()
    )
    return _prune(
        content,
        items={
            str(item_id)
            for item_id, ref in resolved.items()
            if ref.item is not None
            and ref.item.project_id == project_id
            and ref.item.audience_id is None
            and ref.item.level_rank <= rank
        },
        mentioned={str(page_id) for page_id in mentions},
        structure_only=structure_only,
        synced=synced,
    )


async def list_page_templates(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    language: Language,
    *,
    with_preview: bool = True,
) -> list[PageTemplateOut]:
    await permissions.require_workspace_access(session, principal, workspace_id)
    result = [
        PageTemplateOut(
            id=key,
            name=name,
            description=description,
            scope="built_in",
            preview=body if with_preview else "",
        )
        for key, variants in BUILT_INS.items()
        for name, description, body in [variants[language]]
    ]
    query = (
        _visible(principal, workspace_id)
        .add_columns(_travels())
        .order_by(PageTemplate.name, PageTemplate.id)
    )
    managed = set(
        await session.scalars(_managed(principal, workspace_id).with_only_columns(PageTemplate.id))
    )
    if not with_preview:
        query = query.options(defer(PageTemplate.content))
    for template, rank, travels in await session.execute(query):
        snapshot = (
            await _filtered(
                session, principal, workspace_id, template.project_id, template.content, rank
            )
            if with_preview
            else None
        )
        result.append(
            PageTemplateOut(
                id=str(template.id),
                name=template.name,
                description=template.description,
                scope="workspace" if template.shared else "personal",
                project_id=None if travels else template.project_id,
                can_manage=template.id in managed,
                level_rank=rank,
                preview=markdown.page_content_to_markdown(snapshot),
            )
        )
    return result


async def save_page_template(
    session: AsyncSession, principal: Principal, page_id: uuid.UUID, args: SavePageTemplate
) -> uuid.UUID:
    found = await pages.get_page(session, principal, page_id, Role.EDITOR, in_trash=False)
    await rooms.flush(page_id)
    found = await pages.lock_for_content(session, found, allow_locked=True)
    page = found.page
    if page.kind is not PageKind.DOC:
        raise ApiError(
            409, "page_template.source_kind", "Only document pages can be saved as templates"
        )
    source = (
        await session.execute(
            select(Page.state, Page.has_inserted_answer).where(Page.id == page.id)
        )
    ).one()
    _, snapshot = document.derive(document.for_copy(source.state)) if source.state else ("", None)
    template = PageTemplate(
        workspace_id=page.workspace_id,
        project_id=page.project_id,
        source_id=page.id,
        created_by_id=principal.user_id,
        shared=args.shared,
        name=args.name,
        description=args.description,
        level_rank=page.level_rank,
        icon=page.icon,
        has_inserted_answer=source.has_inserted_answer,
        content=await _filtered(
            session,
            principal,
            page.workspace_id,
            page.project_id,
            snapshot,
            page.level_rank,
            structure_only=args.structure_only,
        ),
    )
    session.add(template)
    await session.flush()
    await events.emit(
        session,
        "page_template.save",
        workspace_id=page.workspace_id,
        target_type="page_template",
        target_id=template.id,
    )
    return template.id


def _managed(principal: Principal, workspace_id: uuid.UUID) -> Select:
    scope = permissions.access_scope_cte(principal, workspace_id=workspace_id)
    visible = _visible(principal, workspace_id).with_only_columns(PageTemplate.id)
    return (
        select(PageTemplate)
        .join(scope, scope.c.project_id == PageTemplate.project_id)
        .where(PageTemplate.id.in_(visible), _manages(principal, scope))
    )


async def _lock_managed(
    session: AsyncSession, principal: Principal, template_id: uuid.UUID
) -> PageTemplate:
    workspace_id = await session.scalar(
        select(PageTemplate.workspace_id).where(PageTemplate.id == template_id)
    )
    template = (
        await session.scalar(
            _managed(principal, workspace_id)
            .where(PageTemplate.id == template_id)
            .with_for_update(of=PageTemplate)
        )
        if workspace_id is not None
        else None
    )
    if template is None:
        raise ApiError(404, "page_template.not_found", "Page template not found")
    await permissions.require_project_access(session, principal, template.project_id)
    return template


async def update_page_template(
    session: AsyncSession, principal: Principal, template_id: uuid.UUID, args: UpdatePageTemplate
) -> None:
    template = await _lock_managed(session, principal, template_id)
    if args.name is not None:
        template.name = args.name
    if args.description is not None:
        template.description = args.description
    await _record_change(session, "page_template.update", template)


async def delete_page_template(
    session: AsyncSession, principal: Principal, template_id: uuid.UUID
) -> None:
    """Pages made from it stay as they are."""
    template = await _lock_managed(session, principal, template_id)
    await hold.ensure_not_held(session, template.workspace_id)
    await _record_change(session, "page_template.delete", template)
    await session.delete(template)


async def _record_change(session: AsyncSession, action: str, template: PageTemplate) -> None:
    await events.emit(
        session,
        action,
        workspace_id=template.workspace_id,
        target_type="page_template",
        target_id=template.id,
    )


async def create_from_page_template(
    session: AsyncSession, principal: Principal, access: ProjectAccess, args: CreateFromPageTemplate
) -> Page:
    permissions.ensure_role(access, Role.EDITOR)
    await permissions.require_workspace_access(session, principal, access.workspace_id)
    icon = None
    rank = None
    source = None
    has_inserted_answer = False
    if args.template_id in BUILT_INS:
        title, _, body = BUILT_INS[args.template_id][args.language]
        snapshot = markdown.markdown_to_page_content(body)
    else:
        try:
            template_id = uuid.UUID(args.template_id)
        except ValueError:
            template_id = None
        # Lock before checking source and parent levels again. A template leaves its project
        # only when the copy cannot have readers its source would not have had.
        await pages.lock_tree(session, access.project_id)
        result = (
            await session.execute(
                _visible(principal, access.workspace_id)
                .add_columns(Page)
                .where(
                    PageTemplate.id == template_id,
                    or_(PageTemplate.project_id == access.project_id, _travels()),
                )
            )
        ).one_or_none()
        if result is None:
            raise ApiError(
                404, "page_template.not_found", "Page template not found for this project"
            )
        template, rank, source = result
        title, icon = template.name, template.icon
        has_inserted_answer = template.has_inserted_answer
        parent_audience = None
        if args.parent_id is None:
            parent_rank = await session.scalar(
                select(Project.default_level_rank).where(Project.id == access.project_id)
            )
        else:
            parent = await pages.get_page(session, principal, args.parent_id, in_trash=False)
            if parent.page.project_id != access.project_id:
                raise ApiError(404, "page.not_found", "Parent page not found")
            parent_rank = parent.page.level_rank
            parent_audience = parent.page.audience_id
        if source.audience_id is not None and source.audience_id != parent_audience:
            raise ApiError(409, "content.source_audience", "This audience cannot read every source")
        rank = max(rank, parent_rank or 0)
        snapshot = await _filtered(
            session,
            principal,
            access.workspace_id,
            access.project_id,
            template.content,
            rank,
            # A synced block stays a window on the page it comes from: it goes nowhere else.
            synced=template.project_id == access.project_id,
        )
    page = await pages.create_page(
        session,
        principal,
        access,
        title=title,
        kind=PageKind.DOC,
        icon=icon,
        parent_id=args.parent_id,
        level_rank=rank,
    )
    # A template is a starting point: its pages follow the restrictions of what it copied,
    # and a template made from ordinary text leaves its pages free to publish.
    if source is not None and await _restricted(session, source):
        await dependencies.inherit(session, source, page.id)
    page.has_inserted_answer = has_inserted_answer
    if snapshot is not None:
        doc = document.load(None)
        document.replace_content(doc, snapshot)
        text, content = document.derive(doc)
        await pages.store_content(
            session,
            page.id,
            state=doc.get_update(),
            text=text,
            snapshot=content,
            editor_id=access.user_id,
        )
    await events.emit(
        session,
        "page_template.use",
        workspace_id=page.workspace_id,
        target_type="page",
        target_id=page.id,
    )
    return page


async def _restricted(session: AsyncSession, source: Page) -> bool:
    if source.audience_id is not None:
        return True
    if await session.scalar(select(dependencies.has_inputs(source.id))):
        return True
    visibility = await session.scalar(
        select(permissions.readership()).where(Project.id == source.project_id)
    )
    return visibility == ProjectVisibility.PRIVATE
