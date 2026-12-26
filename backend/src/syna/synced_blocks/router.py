import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request, Response, status
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.models import User
from syna.auth.principal import PrincipalDep
from syna.db import SessionDep
from syna.errors import responses
from syna.mcp.content import BLOCK_ID_PATTERN
from syna.permissions import Principal
from syna.synced_blocks import service
from syna.synced_blocks.models import MAX_LINE, MAX_LINES, MAX_TITLE


class SyncedBlockRoute(APIRoute):
    """While the instance keeps synced blocks off, every route answers 404 before anything
    else: who is signed in, the path and the body are not even read. What a route answers,
    an error included, is for the caller alone and as of now: never kept by a browser or a
    proxy."""

    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        handler = super().get_route_handler()

        async def gated(request: Request) -> Response:
            try:
                service.require_enabled()
                response = await handler(request)
            except Exception as exc:
                # Answered here by the application's own handler, to carry the header too.
                answer = next(
                    (
                        request.app.exception_handlers[kind]
                        for kind in type(exc).__mro__
                        if kind in request.app.exception_handlers
                    ),
                    None,
                )
                if answer is None:
                    raise
                response = await answer(request, exc)
            response.headers["Cache-Control"] = "private, no-store"
            return response

        return gated


router = APIRouter(tags=["synced-blocks"], route_class=SyncedBlockRoute)


class SyncedBlockSource(BaseModel):
    page_id: uuid.UUID
    title: str
    level_rank: int


class SyncedBlockPlacement(BaseModel):
    page_id: uuid.UUID
    title: str


class SyncedBlockOut(BaseModel):
    id: uuid.UUID
    title: str
    lines: list[str]
    version: int
    updated_at: datetime
    source: SyncedBlockSource = Field(description="The original page, which decides who reads it.")
    can_edit: bool = Field(
        description="Whether the caller can change it: they edit the original page, and it is "
        "not locked."
    )
    shown_in: list[SyncedBlockPlacement] = Field(
        description="The pages showing the block that the caller can open, the original included."
    )


class SyncedBlockContent(BaseModel):
    title: str = Field(default="", max_length=MAX_TITLE)
    lines: list[str] = Field(
        default_factory=list,
        max_length=MAX_LINES,
        description=f"One entry per line, at most {MAX_LINE} characters each.",
    )


class SyncedBlockCreate(SyncedBlockContent):
    anchor_id: str | None = Field(
        default=None,
        pattern=BLOCK_ID_PATTERN,
        description="The block of the page where it was asked for: it takes the place of "
        "that block when it is an empty paragraph, else comes right after it. Without it, "
        "the block goes at the end of the page.",
    )
    replace_ids: list[Annotated[str, StringConstraints(pattern=BLOCK_ID_PATTERN)]] = Field(
        default_factory=list,
        max_length=MAX_LINES,
        description="Blocks of text of the page, one run of siblings, to make it from: it "
        "takes their text (a first heading, wholly bold block, or paragraph of at most 200 "
        "characters leading into a list as the title, less a closing colon; the others and "
        "the blocks nested in them as lines) and their place. With it, `title` and `lines` "
        "are that text as the caller sees it: 409 `synced_block.blocks_changed` when the "
        "page holds other text there. The text as read before (a first heading or wholly "
        "bold block as the title, as it is) is still taken.",
    )


class SyncedBlockCreated(BaseModel):
    block: SyncedBlockOut
    container_id: str = Field(description="The block of the page that shows it.")


class SyncedBlockUpdate(SyncedBlockContent):
    base_version: int = Field(ge=1)


class SyncedBlockRestore(BaseModel):
    base_version: int = Field(ge=1, description="The version of the block the caller saw.")


class SyncedBlockChoice(BaseModel):
    id: uuid.UUID
    title: str
    source: SyncedBlockSource


class SyncedBlockRevisionOut(BaseModel):
    id: uuid.UUID
    version: int = Field(description="The version of the block; 1 is the block as it was made.")
    title: str
    lines: list[str]
    author_name: str | None
    created_at: datetime


class SyncedBlockHistory(BaseModel):
    version: int = Field(
        description="The version of the block now: the one a restore is made over, newer "
        "than every revision listed when the newest were written at a level the caller "
        "does not read."
    )
    revisions: list[SyncedBlockRevisionOut] = Field(description="Newest first.")


class SyncedBlockDetach(BaseModel):
    allowed: bool
    reason: Literal["audience", "public", "original"] | None = Field(
        description="`audience`: some readers of the page cannot read the original; "
        "`public`: the page is published with a link or a site; `original`: the page is "
        "the original of the block, which keeps it."
    )


class SyncedBlockDetachRequest(BaseModel):
    page_id: uuid.UUID = Field(description="The page showing the block, which the caller edits.")
    container_id: str = Field(
        pattern=BLOCK_ID_PATTERN, description="The block of the page that shows it."
    )
    base_version: int = Field(ge=1, description="The version of the content the caller saw.")


class SyncedBlockDetached(BaseModel):
    page_version: int = Field(description="The version of the page with the text in it.")


async def _out(session: AsyncSession, principal: Principal, found: service.Found) -> SyncedBlockOut:
    block, page = found.block, found.source.page
    return SyncedBlockOut(
        id=block.id,
        title=block.title,
        lines=list(block.lines),
        version=block.version,
        updated_at=block.updated_at,
        source=SyncedBlockSource(page_id=page.id, title=page.title, level_rank=page.level_rank),
        can_edit=found.can_edit,
        shown_in=[
            SyncedBlockPlacement(page_id=page_id, title=title)
            for page_id, title in await service.shown_in(session, principal, block.id)
        ],
    )


@router.post(
    "/pages/{page_id}/synced-blocks",
    status_code=status.HTTP_201_CREATED,
    responses=responses(401, 403, 404, 409, 413, 422, 429),
)
async def create_synced_block(
    page_id: uuid.UUID, payload: SyncedBlockCreate, principal: PrincipalDep, session: SessionDep
) -> SyncedBlockCreated:
    """Make a synced block whose original is this page and show it there, in one change of
    the page. The caller must edit the page. 409 `synced_block.blocks_missing` when the
    page no longer holds `anchor_id` or `replace_ids` side by side, `synced_block.
    blocks_changed` when those hold other text than the one given, `synced_block.
    derived_text` when some of those are text unsynced from another page, or written by the
    assistant or an agent from other content: nothing is made."""
    found, container_id = await service.create(
        session,
        principal,
        page_id,
        title=payload.title,
        lines=payload.lines,
        anchor_id=payload.anchor_id,
        replace_ids=payload.replace_ids,
    )
    return SyncedBlockCreated(
        block=await _out(session, principal, found), container_id=container_id
    )


@router.get("/workspaces/{workspace_id}/synced-blocks", responses=responses(404))
async def list_synced_blocks(
    workspace_id: uuid.UUID,
    principal: PrincipalDep,
    session: SessionDep,
    q: str = Query(default="", max_length=200),
) -> list[SyncedBlockChoice]:
    """The synced blocks the caller can read, to show one on a page."""
    return [
        SyncedBlockChoice(
            id=choice.block.id,
            title=choice.block.title,
            source=SyncedBlockSource(
                page_id=choice.page_id, title=choice.page_title, level_rank=choice.level_rank
            ),
        )
        for choice in await service.choices(session, principal, workspace_id, q)
    ]


@router.get("/synced-blocks/{block_id}", responses=responses(404))
async def get_synced_block(
    block_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> SyncedBlockOut:
    """The content, for a caller who can read the original page; 404 for anyone else."""
    found = await service.find(session, principal, block_id)
    return await _out(session, principal, found)


@router.put("/synced-blocks/{block_id}", responses=responses(403, 404, 409, 422, 429))
async def update_synced_block(
    block_id: uuid.UUID, payload: SyncedBlockUpdate, principal: PrincipalDep, session: SessionDep
) -> SyncedBlockOut:
    """Change the content on every page that shows it. The caller must edit the original,
    which must not be locked (409 `page.locked`)."""
    found = await service.update(
        session,
        principal,
        block_id,
        title=payload.title,
        lines=payload.lines,
        base_version=payload.base_version,
    )
    await session.commit()
    return await _out(session, principal, found)


@router.get("/synced-blocks/{block_id}/revisions", responses=responses(404))
async def list_synced_block_revisions(
    block_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> SyncedBlockHistory:
    """The latest changes of the content the caller may read, newest first, with the
    version of the block they were read at."""
    version, rows = await service.revisions(session, principal, block_id)
    authors = {row.author_id for row in rows if row.author_id}
    names: dict[uuid.UUID, str] = {}
    if authors:
        found = await session.execute(select(User.id, User.name).where(User.id.in_(authors)))
        names = {row.id: row.name for row in found}
    return SyncedBlockHistory(
        version=version,
        revisions=[
            SyncedBlockRevisionOut(
                id=row.id,
                version=row.version,
                title=row.title,
                lines=list(row.lines),
                author_name=names.get(row.author_id) if row.author_id else None,
                created_at=row.created_at,
            )
            for row in rows
        ],
    )


@router.post(
    "/synced-blocks/{block_id}/revisions/{revision_id}/restore",
    responses=responses(403, 404, 409, 429),
)
async def restore_synced_block_revision(
    block_id: uuid.UUID,
    revision_id: uuid.UUID,
    payload: SyncedBlockRestore,
    principal: PrincipalDep,
    session: SessionDep,
) -> SyncedBlockOut:
    """Write the content of a revision again, as a new change seen on every page. 409 when
    the block is no longer at ``base_version``."""
    found = await service.restore(
        session, principal, block_id, revision_id, base_version=payload.base_version
    )
    await session.commit()
    return await _out(session, principal, found)


@router.get("/synced-blocks/{block_id}/detach", responses=responses(403, 404, 409))
async def check_synced_block_detach(
    block_id: uuid.UUID, principal: PrincipalDep, session: SessionDep, page_id: uuid.UUID
) -> SyncedBlockDetach:
    """Whether the content may become ordinary text of a page that shows it."""
    reason = await service.detach_refusal(session, principal, block_id, page_id)
    return SyncedBlockDetach(allowed=reason is None, reason=reason)


@router.post("/synced-blocks/{block_id}/detach", responses=responses(401, 403, 404, 409, 413, 429))
async def detach_synced_block(
    block_id: uuid.UUID,
    payload: SyncedBlockDetachRequest,
    principal: PrincipalDep,
    session: SessionDep,
) -> SyncedBlockDetached:
    """Make the content ordinary text of a page that shows it, in place of the block that
    shows it there, keeping what is nested under it. Everything is checked again right
    before the change: 409 `synced_block.version_conflict` when the content changed since
    `base_version`, `synced_block.detach_refused` (with the `reason` of the check) when it
    may not become text of the page, `synced_block.placement_missing` when the page no
    longer shows it there."""
    version = await service.detach(
        session,
        principal,
        block_id,
        page_id=payload.page_id,
        container_id=payload.container_id,
        base_version=payload.base_version,
    )
    return SyncedBlockDetached(page_version=version)
