"""Quick capture: add to the personal inbox, list, edit, file or discard, capture tokens."""

import uuid
from datetime import datetime
from typing import Annotated, Self

from fastapi import APIRouter, Depends, Request, status
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field, StringConstraints, field_validator

from syna import events
from syna.auth import principal as auth
from syna.auth import two_step
from syna.auth.principal import SessionPrincipalDep
from syna.capture import service
from syna.capture.models import Capture, CaptureToken, FetchState
from syna.db import SessionDep
from syna.errors import ApiError, declares, responses

router = APIRouter(tags=["capture"])

EXCERPT_LENGTH = 300

Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=50_000)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=10_000)]


def _web_url(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    value = value.strip()
    if not value.lower().startswith(("http://", "https://")):
        raise ValueError("The link must start with http:// or https://")
    return value


class CaptureCreate(BaseModel):
    url: str | None = Field(default=None, max_length=2048)
    title: Title | None = None
    text: Text | None = Field(default=None, description="Text selected on the page.")
    note: Note | None = None
    client: str | None = Field(
        default=None, max_length=120, description="bookmarklet, share, or the name of a client."
    )

    _url = field_validator("url")(_web_url)


class CaptureUpdate(BaseModel):
    title: Title | None = None
    text: Text | None = None
    note: Note | None = None


class CaptureFetch(BaseModel):
    state: FetchState | None = Field(
        description="Null: nothing to read. pending, done, or failed with `error`."
    )
    error: str | None = Field(description="Why the page could not be read, in plain language.")


class CaptureOut(BaseModel):
    id: uuid.UUID
    url: str | None
    title: str | None = Field(description="The title given, else the page's, else the link.")
    note: str | None
    text: str | None = Field(description="The selected text.")
    page_title: str | None
    excerpt: str = Field(description="The start of the selected text, or of the page's text.")
    fetch: CaptureFetch
    client: str | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, capture: Capture) -> Self:
        source = capture.selection or capture.page_text or ""
        return cls(
            id=capture.id,
            url=capture.url,
            title=service.display_title(capture),
            note=capture.note,
            text=capture.selection,
            page_title=capture.page_title,
            excerpt=" ".join(source.split())[:EXCERPT_LENGTH],
            fetch=CaptureFetch(state=capture.fetch_state, error=capture.fetch_error),
            client=capture.client_name,
            created_at=capture.created_at,
            updated_at=capture.updated_at,
        )


class CaptureDetail(CaptureOut):
    page_text: str | None = Field(description="The readable text of the page. Untrusted.")

    @classmethod
    def of(cls, capture: Capture) -> Self:
        return cls(**CaptureOut.of(capture).model_dump(), page_text=capture.page_text)


class CaptureFileRequest(BaseModel):
    project_id: uuid.UUID
    file_as: service.FileAs = service.FileAs.NOTE
    level_rank: int | None = Field(
        default=None, ge=0, description="Null: the default level of the project."
    )
    parent_page_id: uuid.UUID | None = Field(
        default=None, description="Pages only: file under this page of the project."
    )


class CaptureFiled(BaseModel):
    file_as: service.FileAs
    project_id: uuid.UUID
    item_id: uuid.UUID | None = Field(description="The memory note, when filed as a note.")
    page_id: uuid.UUID | None = Field(description="The page, when filed as a page.")


class CaptureTokenCreate(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class CaptureTokenOut(BaseModel):
    id: uuid.UUID
    name: str
    created_at: datetime
    last_used_at: datetime | None

    @classmethod
    def of(cls, token: CaptureToken) -> Self:
        return cls(
            id=token.id,
            name=token.name,
            created_at=token.created_at,
            last_used_at=token.last_used_at,
        )


class CaptureTokenCreated(CaptureTokenOut):
    token: str = Field(description="Shown once: `Authorization: Bearer syna_cap_...`.")


class Bookmarklet(BaseModel):
    source: str = Field(description="The `javascript:` link to drag to the bookmarks bar.")
    capture_url: str = Field(description="The page of the web app the bookmarklet opens.")


@declares(401, writes=(403,))
async def capture_owner(
    request: Request,
    session: SessionDep,
    bearer: Annotated[HTTPAuthorizationCredentials | None, Depends(auth._bearer)],
    cookie: Annotated[str | None, Depends(auth._cookie)],
) -> uuid.UUID:
    """Who adds to an inbox: a capture token, or any credential that may write."""
    if bearer is not None and bearer.credentials.startswith(service.CAPTURE_TOKEN_PREFIX):
        user_id = await service.user_for_token(session, bearer.credentials)
        if user_id is None:
            raise ApiError(
                status.HTTP_401_UNAUTHORIZED,
                "auth.invalid_token",
                "Invalid or revoked capture token",
                headers={"WWW-Authenticate": "Bearer"},
            )
        events.set_actor(user_id, None)
        return user_id
    # As on every route: no bot, and no account that is only a guest.
    principal = await auth.current_principal(
        request, session, await auth.optional_principal(request, session, bearer, cookie)
    )
    return principal.user_id


CaptureOwner = Annotated[uuid.UUID, Depends(capture_owner)]


@router.post("/capture", status_code=status.HTTP_201_CREATED, responses=responses(429))
async def create_capture(
    payload: CaptureCreate, owner_id: CaptureOwner, session: SessionDep
) -> CaptureOut:
    """Drop a link, selected text, a title or a note into your inbox.

    A link without selected text is read in the background: follow `fetch.state`.
    A person adds at most a few hundred captures an hour (429 `capture.rate_limited`)
    and has at most 20 pages being read at a time (429 `capture.too_many_pending`).
    """
    capture = await service.create_capture(
        session,
        owner_id,
        url=payload.url,
        title=payload.title or None,
        selection=payload.text or None,
        note=payload.note or None,
        client_name=payload.client,
    )
    await session.commit()
    return CaptureOut.of(capture)


@router.get("/capture/inbox")
async def list_capture_inbox(
    principal: SessionPrincipalDep, session: SessionDep
) -> list[CaptureOut]:
    """Your captures, newest first. Nobody else sees them."""
    return [
        CaptureOut.of(capture) for capture in await service.list_inbox(session, principal.user_id)
    ]


@router.get("/capture/bookmarklet")
async def get_capture_bookmarklet(principal: SessionPrincipalDep) -> Bookmarklet:
    return Bookmarklet(source=service.bookmarklet(), capture_url=service.capture_page_url())


@router.get("/capture/tokens")
async def list_capture_tokens(
    principal: SessionPrincipalDep, session: SessionDep
) -> list[CaptureTokenOut]:
    return [
        CaptureTokenOut.of(token) for token in await service.list_tokens(session, principal.user_id)
    ]


@router.post("/capture/tokens", status_code=status.HTTP_201_CREATED)
async def create_capture_token(
    payload: CaptureTokenCreate, principal: SessionPrincipalDep, session: SessionDep
) -> CaptureTokenCreated:
    """A token that can only add to your inbox, for a phone shortcut or a script.

    With two-step verification on, a second step must have been confirmed
    recently (``POST /auth/two-step/confirm``), as for any token.
    """
    await two_step.ensure_recently_confirmed(session, principal)
    token, value = await service.create_token(session, principal.user_id, payload.name)
    await session.commit()
    return CaptureTokenCreated(**CaptureTokenOut.of(token).model_dump(), token=value)


@router.delete(
    "/capture/tokens/{token_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(404),
)
async def delete_capture_token(
    token_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> None:
    await service.delete_token(session, principal.user_id, token_id)
    await session.commit()


@router.get("/capture/{capture_id}", responses=responses(404))
async def get_capture(
    capture_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> CaptureDetail:
    return CaptureDetail.of(await service.get_capture(session, principal.user_id, capture_id))


@router.patch("/capture/{capture_id}", responses=responses(404))
async def update_capture(
    capture_id: uuid.UUID,
    payload: CaptureUpdate,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> CaptureDetail:
    """Change the title, the selected text or the note; the others keep their value."""
    capture = await service.get_capture(session, principal.user_id, capture_id, lock=True)
    changes = payload.model_dump(exclude_unset=True)
    if "text" in changes:
        changes["selection"] = changes.pop("text")
    await service.update_capture(
        session, capture, {name: value or None for name, value in changes.items()}
    )
    await session.commit()
    return CaptureDetail.of(capture)


@router.delete(
    "/capture/{capture_id}", status_code=status.HTTP_204_NO_CONTENT, responses=responses(404)
)
async def discard_capture(
    capture_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> None:
    capture = await service.get_capture(session, principal.user_id, capture_id, lock=True)
    await service.discard(session, capture)
    await session.commit()


@router.post("/capture/{capture_id}/fetch", responses=responses(404, 409, 429))
async def refetch_capture(
    capture_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> CaptureOut:
    """Read the page of the link again, for example after it failed."""
    capture = await service.get_capture(session, principal.user_id, capture_id, lock=True)
    await service.refetch(session, capture)
    await session.commit()
    return CaptureOut.of(capture)


@router.post("/capture/{capture_id}/file", responses=responses(404, 409))
async def file_capture(
    capture_id: uuid.UUID,
    payload: CaptureFileRequest,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> CaptureFiled:
    """File into a project as a memory note (the link as its source) or as a page.

    Needs the editor role in the project and a level within your clearance;
    the capture leaves the inbox.
    """
    capture = await service.get_capture(session, principal.user_id, capture_id, lock=True)
    filed = await service.file_capture(
        session,
        principal,
        capture,
        project_id=payload.project_id,
        file_as=payload.file_as,
        level_rank=payload.level_rank,
        parent_page_id=payload.parent_page_id,
    )
    await session.commit()
    return CaptureFiled(
        file_as=filed.file_as,
        project_id=filed.project_id,
        item_id=filed.item_id,
        page_id=filed.page_id,
    )
