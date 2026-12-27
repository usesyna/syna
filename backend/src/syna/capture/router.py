"""Quick capture: add to the personal inbox, list, edit, file or discard, capture tokens."""

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Annotated, NamedTuple, Self

from fastapi import APIRouter, Depends, Form, Query, Request, Response, UploadFile, status
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field, StringConstraints, field_validator

from syna import events, jobs
from syna.auth import principal as auth
from syna.auth import two_step
from syna.auth.principal import PrincipalDep, SessionPrincipalDep
from syna.capture import inbound, mail, service
from syna.capture.models import Capture, CaptureAddress, CaptureFile, CaptureToken, FetchState
from syna.config import get_settings
from syna.connections import service as connections
from syna.db import SessionDep
from syna.errors import ApiError, declares, responses
from syna.storage.download import content_response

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

    attempt_id: uuid.UUID | None = Field(
        default=None,
        description="An identifier the client makes for this capture. Sent again with the same "
        "one, as when the answer was lost, nothing is added: the answer is the first capture. "
        "With something else it is refused.",
    )

    _url = field_validator("url")(_web_url)


class CaptureWithFiles(CaptureCreate):
    files: list[UploadFile] = Field(description="Photos, recordings and any other file.")


class CaptureUpdate(BaseModel):
    title: Title | None = None
    text: Text | None = None
    note: Note | None = None


class CaptureFetch(BaseModel):
    state: FetchState | None = Field(
        description="Null: nothing to read. pending, done, or failed with `error`."
    )
    error: str | None = Field(description="Why the page could not be read, in plain language.")


class CaptureFileOut(BaseModel):
    id: uuid.UUID
    name: str
    content_type: str
    size_bytes: int

    @classmethod
    def of(cls, file: CaptureFile) -> Self:
        return cls(
            id=file.id,
            name=file.file_name,
            content_type=file.content_type,
            size_bytes=file.size_bytes,
        )


class CaptureAdded(BaseModel):
    """What a capture token hears back: it adds, and reads nothing."""

    id: uuid.UUID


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
    sender: str | None = Field(description="Who sent it, when it came by e-mail.")
    files: list[CaptureFileOut] = Field(description="Its files: added by you, or of a mail.")
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, capture: Capture, files: list[CaptureFile] | None = None) -> Self:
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
            sender=capture.sender,
            files=[CaptureFileOut.of(file) for file in files or []],
            created_at=capture.created_at,
            updated_at=capture.updated_at,
        )


class CaptureDetail(CaptureOut):
    page_text: str | None = Field(description="The readable text of the page. Untrusted.")

    @classmethod
    def of(cls, capture: Capture, files: list[CaptureFile] | None = None) -> Self:
        return cls(**CaptureOut.of(capture, files).model_dump(), page_text=capture.page_text)


async def _detail(session: SessionDep, capture: Capture) -> CaptureDetail:
    return CaptureDetail.of(
        capture, (await service.files_of(session, [capture.id])).get(capture.id)
    )


class CaptureAddressOut(BaseModel):
    enabled: bool = Field(description="Whether capture by e-mail is set up on this instance.")
    address: str | None = Field(description="capture+<token>@<domain>; null until one is made.")
    last_used_at: datetime | None

    @classmethod
    def of(cls, address: CaptureAddress | None) -> Self:
        return cls(
            enabled=service.mail_domain() is not None,
            address=service.address_of(address),
            last_used_at=address.last_used_at if address else None,
        )


class InboundAck(BaseModel):
    status: str = Field(description="Always accepted: it never says what became of the mail.")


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


class Adder(NamedTuple):
    """Who adds to an inbox, and whether with a capture token."""

    user_id: uuid.UUID
    by_token: bool


@declares(401, writes=(403,))
async def capture_owner(
    request: Request,
    session: SessionDep,
    bearer: Annotated[HTTPAuthorizationCredentials | None, Depends(auth._bearer)],
    cookie: Annotated[str | None, Depends(auth._cookie)],
) -> Adder:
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
        return Adder(user_id, by_token=True)
    # As on every route: no bot, and no account that is only a guest.
    principal = await auth.current_principal(
        request, session, await auth.optional_principal(request, session, bearer, cookie)
    )
    return Adder(principal.user_id, by_token=False)


CaptureOwner = Annotated[Adder, Depends(capture_owner)]


@router.post("/capture", status_code=status.HTTP_201_CREATED, responses=responses(409, 429))
async def create_capture(
    payload: CaptureCreate, owner: CaptureOwner, session: SessionDep
) -> CaptureOut | CaptureAdded:
    """Drop a link, selected text, a title or a note into your inbox.

    A link without selected text is read in the background: follow `fetch.state`.
    A person adds at most a few hundred captures an hour (429 `capture.rate_limited`)
    and has at most 20 pages being read at a time (429 `capture.too_many_pending`).
    409 `capture.already_taken` when the same `attempt_id` made one that was filed or
    deleted since: there is nothing left to send; `capture.attempt_reused` when it was sent
    with something else. A capture token hears back only the `id`.
    """
    return await _create(session, owner, payload)


@router.post(
    "/capture/files",
    status_code=status.HTTP_201_CREATED,
    responses=responses(409, 413, 429),
)
async def create_capture_with_files(
    payload: Annotated[CaptureWithFiles, Form(media_type="multipart/form-data")],
    owner: CaptureOwner,
    session: SessionDep,
) -> CaptureOut | CaptureAdded:
    """Drop files into your inbox, with or without the rest of a capture.

    At most ten, each within the upload limit of the server and 100 MB together (or the
    upload limit, when it is higher). As `POST /capture` otherwise.
    """
    return await _create(session, owner, payload, payload.files)


async def _create(
    session: SessionDep,
    owner: Adder,
    payload: CaptureCreate,
    uploads: Sequence[UploadFile] = (),
) -> CaptureOut | CaptureAdded:
    capture = await service.create_capture(
        session,
        owner.user_id,
        url=payload.url,
        title=payload.title or None,
        selection=payload.text or None,
        note=payload.note or None,
        client_name=payload.client,
        attempt_id=payload.attempt_id,
        uploads=uploads,
    )
    await session.commit()
    if owner.by_token:
        return CaptureAdded(id=capture.id)
    return await _detail(session, capture)


@router.get("/capture/inbox")
async def list_capture_inbox(
    principal: SessionPrincipalDep, session: SessionDep
) -> list[CaptureOut]:
    """Your captures, newest first. Nobody else sees them."""
    captures = await service.list_inbox(session, principal.user_id)
    files = await service.files_of(session, [capture.id for capture in captures])
    return [CaptureOut.of(capture, files.get(capture.id)) for capture in captures]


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


# --- Capture by e-mail ------------------------------------------------------


@router.get("/capture/address")
async def get_capture_address(
    principal: SessionPrincipalDep, session: SessionDep
) -> CaptureAddressOut:
    """Your private capture address: mail you send or forward to it lands in your captures.

    Only mail from the address of your account is kept.
    """
    return CaptureAddressOut.of(await service.get_address(session, user_id=principal.user_id))


@router.post("/capture/address", responses=responses(409))
async def renew_capture_address(
    principal: SessionPrincipalDep, session: SessionDep
) -> CaptureAddressOut:
    """Make your capture address, or replace it: the old one stops working at once.

    409 `capture.mail_off` when capture by e-mail is not set up on the instance.
    """
    address = await service.renew_address(session, user_id=principal.user_id)
    await session.commit()
    return CaptureAddressOut.of(address)


async def _email_connection(
    session: SessionDep, principal: PrincipalDep, connection_id: uuid.UUID
) -> uuid.UUID:
    connection = await connections.get_connection(
        session, principal, connection_id, manage=True, lock=True
    )
    if connection.connector_key != inbound.CONNECTOR:
        raise ApiError(
            status.HTTP_404_NOT_FOUND,
            "capture.no_address",
            "This connection has no capture address",
        )
    return connection.workspace_id


@router.get("/connections/{connection_id}/capture-address", responses=responses(403, 404))
async def get_connection_capture_address(
    connection_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> CaptureAddressOut:
    """The capture address of an e-mail connection, for who manages it."""
    await _email_connection(session, principal, connection_id)
    return CaptureAddressOut.of(await service.get_address(session, connection_id=connection_id))


@router.post("/connections/{connection_id}/capture-address", responses=responses(403, 404, 409))
async def renew_connection_capture_address(
    connection_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> CaptureAddressOut:
    """Make the capture address of an e-mail connection, or replace it at once."""
    workspace_id = await _email_connection(session, principal, connection_id)
    address = await service.renew_address(
        session, connection_id=connection_id, workspace_id=workspace_id
    )
    await session.commit()
    return CaptureAddressOut.of(address)


async def _raw_body(request: Request, limit: int = mail.MAX_MAIL_BYTES) -> bytes:
    """The body, refused as soon as it is known to exceed ``limit``."""
    too_large = ApiError(
        status.HTTP_413_CONTENT_TOO_LARGE, "capture.mail_too_large", "The mail is too large"
    )
    length = request.headers.get("content-length", "")
    if length.isascii() and length.isdigit() and int(length) > limit:
        raise too_large
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            raise too_large
    return bytes(body)


def _not_set_up() -> ApiError:
    return ApiError(status.HTTP_404_NOT_FOUND, "capture.mail_off", "Not found")


@router.post(
    "/capture/mail/inbound",
    status_code=status.HTTP_202_ACCEPTED,
    responses=responses(401, 404, 413, 429),
)
async def receive_mail(
    request: Request,
    session: SessionDep,
    to: Annotated[list[str], Query(max_length=50, description="Envelope recipients.")] = [],  # noqa: B006
) -> InboundAck:
    """Where a mail provider or relay posts each message it receives, as raw MIME.

    Authenticated with the instance's inbound secret, as a Bearer token or the password
    of basic authentication. The answer never says what became of the mail. A client that
    gave a wrong secret too often in the last minute waits (429 `capture.mail_throttled`).
    """
    secret = inbound.webhook_secret()
    if secret is None or service.mail_domain() is None:
        raise _not_set_up()
    client = request.client.host if request.client else "unknown"
    if (wait := inbound.secret_failures.waiting(client)) is not None:
        raise ApiError(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "capture.mail_throttled",
            "Too many requests",
            params={"retry_after": wait},
            headers={"Retry-After": str(wait)},
        )
    if not inbound.shared_secret_matches(request.headers.get("authorization"), secret):
        inbound.secret_failures.hit(client)
        raise ApiError(
            status.HTTP_401_UNAUTHORIZED,
            "auth.invalid_token",
            "Invalid secret",
            headers={"WWW-Authenticate": "Bearer"},
        )
    await inbound.deliver(session, await _raw_body(request), recipients=to)
    await session.commit()
    return InboundAck(status="accepted")


@router.post(
    "/capture/mail/resend",
    status_code=status.HTTP_202_ACCEPTED,
    responses=responses(401, 404, 413),
)
async def receive_resend_mail(request: Request, session: SessionDep) -> InboundAck:
    """Where Resend sends its `email.received` events, signed with the webhook's secret.

    The message is read from Resend in the background.
    """
    settings = get_settings()
    if not inbound.resend_configured() or service.mail_domain() is None:
        raise _not_set_up()
    invalid = ApiError(status.HTTP_401_UNAUTHORIZED, "auth.invalid_signature", "Invalid signature")
    headers = {name.lower(): value for name, value in request.headers.items()}
    # Unsigned or stale requests are refused before anything is read; events are small.
    if not inbound.svix_fresh(headers):
        raise invalid
    body = await _raw_body(request, inbound.RESEND_MAX_EVENT_BYTES)
    assert settings.capture_mail_resend_signing_secret is not None
    if not inbound.svix_signed(
        settings.capture_mail_resend_signing_secret.get_secret_value(), headers, body
    ):
        raise invalid
    email_id = inbound.resend_email_id(body)
    if email_id is not None:
        await jobs.enqueue(
            session,
            "capture.receive_resend",
            email_id=email_id,
            idempotency_key=f"capture.receive_resend:{email_id}",
        )
        await session.commit()
    return InboundAck(status="accepted")


# --- One capture ------------------------------------------------------------


@router.get("/capture/{capture_id}", responses=responses(404))
async def get_capture(
    capture_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> CaptureDetail:
    return await _detail(session, await service.get_capture(session, principal.user_id, capture_id))


@router.get(
    "/capture/{capture_id}/files/{file_id}",
    response_class=StreamingResponse,
    responses=responses(404),
)
async def download_capture_file(
    capture_id: uuid.UUID, file_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> Response:
    """A file of a capture, downloaded; its owner alone reaches it."""
    return await content_response(
        await service.get_file(session, principal.user_id, capture_id, file_id)
    )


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
    return await _detail(session, capture)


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
    return await _detail(session, capture)


@router.post("/capture/{capture_id}/file", responses=responses(404, 409))
async def file_capture(
    capture_id: uuid.UUID,
    payload: CaptureFileRequest,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> CaptureFiled:
    """File into a project as a memory note (the link as its source) or as a page.

    Needs the editor role in the project and a level within your clearance;
    its files join the files of the project at the same level, and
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
