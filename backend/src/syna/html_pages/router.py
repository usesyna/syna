import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from syna.auth.principal import PrincipalDep, SessionPrincipalDep
from syna.db import SessionDep
from syna.errors import responses
from syna.html_pages import document, service
from syna.pages.models import Page, PageKind
from syna.pages.service import visible_pages
from syna.permissions import ProjectAccess, require_project_role
from syna.workspaces.models import Role

router = APIRouter(tags=["html-pages"])
ProjectReader = Annotated[ProjectAccess, Depends(require_project_role())]


class HtmlSource(BaseModel):
    html: str
    revision: int


class HtmlSourceUpdate(BaseModel):
    html: str
    base_revision: int = Field(ge=0)


class HtmlPageChoice(BaseModel):
    id: uuid.UUID
    title: str
    icon: str | None


@router.get("/projects/{project_id}/html-pages", responses=responses(404))
async def list_html_pages(
    access: ProjectReader, principal: PrincipalDep, session: SessionDep
) -> list[HtmlPageChoice]:
    rows = await session.execute(
        visible_pages(principal, project_id=access.project_id)
        .with_only_columns(Page.id, Page.title, Page.icon)
        .where(Page.kind == PageKind.HTML, Page.trashed_at.is_(None))
        .order_by(Page.title, Page.id)
    )
    return [HtmlPageChoice(id=row.id, title=row.title, icon=row.icon) for row in rows]


@router.get("/html-pages/{page_id}/source", responses=responses(404))
async def get_html_page_source(
    page_id: uuid.UUID, principal: PrincipalDep, session: SessionDep, response: Response
) -> HtmlSource:
    found = await service.get_page(session, principal, page_id)
    source, revision = await service.read(session, found)
    response.headers["Cache-Control"] = "private, no-store"
    return HtmlSource(html=source, revision=revision)


@router.put("/html-pages/{page_id}/source", responses=responses(404, 409, 413))
async def update_html_page_source(
    page_id: uuid.UUID, payload: HtmlSourceUpdate, principal: PrincipalDep, session: SessionDep
) -> HtmlSource:
    found = await service.get_page(session, principal, page_id, Role.EDITOR)
    revision = await service.write(
        session, found, payload.html, base_revision=payload.base_revision
    )
    await session.commit()
    return HtmlSource(html=payload.html, revision=revision)


@router.get(
    document.PRIVATE_PATH,
    # The document is HTML; its errors are JSON like every other.
    response_class=Response,
    responses={200: {"content": {"text/html": {"schema": {"type": "string"}}}}, **responses(404)},
)
async def get_html_page_document(
    page_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> HTMLResponse:
    found = await service.get_page(session, principal, page_id)
    source, _ = await service.read(session, found)
    return HTMLResponse(source)
