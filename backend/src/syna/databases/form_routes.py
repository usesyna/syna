"""Management, internal intake, and anonymous intake endpoints for database forms."""

import uuid
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from fastapi.routing import APIRoute

from syna.auth.principal import SessionPrincipalDep
from syna.databases import forms
from syna.databases.access import DatabaseAccess, get_database
from syna.databases.form_schemas import (
    FormAccepting,
    FormContent,
    FormEditorState,
    FormPreview,
    FormPublish,
    FormReceipt,
    FormSettings,
    FormSubmission,
    InternalFormReceipt,
    PublicForm,
)
from syna.db import SessionDep
from syna.errors import ApiError, responses
from syna.instance import settings as instance_settings
from syna.sharing.limits import RateLimiter
from syna.sharing.router import PUBLIC_HEADERS, Public, _gone
from syna.sharing.schemas import PublicAppearance
from syna.workspaces.models import Role

router = APIRouter(tags=["database forms"])
address_limiter = RateLimiter(10, 60)
accepted_address_limiter = RateLimiter(10, 60)
form_limiter = RateLimiter(60, 60)
internal_limiter = RateLimiter(60, 60)
MANAGE = "/databases/{database_id}/forms/{view_id}"


def _throttle(wait: int | None, code: str = "public_link.throttled") -> None:
    if wait is not None:
        raise ApiError(
            429,
            code,
            "Too many requests",
            params={"retry_after": wait},
            headers={**PUBLIC_HEADERS, "Retry-After": str(wait)},
        )


def _client_address(request: Request) -> str:
    return request.client.host if request.client else "unknown"


class PublicFormSubmissionRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        handler = super().get_route_handler()

        async def limited(request: Request) -> Response:
            # FastAPI parses the body before dependencies and the endpoint.
            _throttle(address_limiter.hit(_client_address(request)))
            return await handler(request)

        return limited


public_submissions = APIRouter(route_class=PublicFormSubmissionRoute)


async def _editable(
    database_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> DatabaseAccess:
    return await get_database(session, principal, database_id, Role.EDITOR)


Editable = Annotated[DatabaseAccess, Depends(_editable)]


@router.get(MANAGE, responses=responses(404))
async def get_database_form(
    view_id: uuid.UUID, found: Editable, session: SessionDep
) -> FormEditorState:
    return await forms.editor_state(session, found, view_id)


@router.put(MANAGE, responses=responses(404, 422))
async def save_database_form(
    view_id: uuid.UUID, payload: FormSettings, found: Editable, session: SessionDep
) -> FormEditorState:
    return await forms.save(session, found, view_id, payload)


@router.patch(f"{MANAGE}/accepting", responses=responses(404, 422))
async def set_database_form_accepting(
    view_id: uuid.UUID, payload: FormAccepting, found: Editable, session: SessionDep
) -> FormEditorState:
    return await forms.set_accepting(session, found, view_id, payload.enabled)


@router.get(f"{MANAGE}/public-preview", responses=responses(403, 404, 422))
async def preview_database_form_link(
    view_id: uuid.UUID, found: Editable, session: SessionDep
) -> FormPreview:
    return await forms.preview(session, found, view_id)


@router.post(f"{MANAGE}/public-link", responses=responses(403, 404, 409, 422))
async def publish_database_form_link(
    view_id: uuid.UUID, payload: FormPublish, found: Editable, session: SessionDep
) -> FormEditorState:
    return await forms.publish(session, found, view_id, payload)


@router.delete(f"{MANAGE}/public-link", status_code=204, responses=responses(404))
async def revoke_database_form_link(
    view_id: uuid.UUID, found: Editable, session: SessionDep
) -> None:
    await forms.revoke(session, found, view_id)


@router.get("/database-forms/{view_id}", responses=responses(404))
async def read_internal_database_form(
    view_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep, response: Response
) -> FormContent:
    response.headers.update(PUBLIC_HEADERS)
    opened = await forms.open_form(session, view_id=view_id, principal=principal)
    return opened.projection.content


@router.post(
    "/database-forms/{view_id}/submissions", status_code=201, responses=responses(404, 422, 429)
)
async def submit_internal_database_form(
    view_id: uuid.UUID,
    payload: FormSubmission,
    principal: SessionPrincipalDep,
    session: SessionDep,
    response: Response,
) -> InternalFormReceipt:
    response.headers.update(PUBLIC_HEADERS)
    _throttle(internal_limiter.hit(str(principal.user_id)), "database_form.throttled")
    opened = await forms.open_form(session, view_id=view_id, principal=principal)
    opened = await forms.lock_submission(session, opened, principal=principal)
    return await forms.submit(session, opened, payload.values, submitter=principal)


async def _public_form(session: SessionDep, token: str) -> forms.OpenForm:
    try:
        return await forms.open_form(session, token=token)
    except ApiError as error:
        if error.status_code != 404:
            raise
        raise _gone() from None


@router.get("/public/forms/{token}", dependencies=[Public], responses=responses(404, 429))
async def read_public_database_form(token: str, session: SessionDep) -> PublicForm:
    opened = await _public_form(session, token)
    look = await instance_settings.get_settings(session)
    content = opened.projection.content
    return PublicForm(
        title=content.title,
        description=content.description,
        fields=content.fields,
        appearance=PublicAppearance(palette=look.palette, font_pair=look.font_pair),
    )


@public_submissions.post(
    "/public/forms/{token}/submissions",
    status_code=201,
    dependencies=[Public],
    responses=responses(404, 422, 429),
)
async def submit_public_database_form(
    token: str, payload: FormSubmission, session: SessionDep, request: Request
) -> FormReceipt:
    opened = await _public_form(session, token)
    _throttle(form_limiter.hit(str(opened.view_id)))
    try:
        opened = await forms.lock_submission(session, opened, token=token)
        _throttle(accepted_address_limiter.hit(_client_address(request)))
        return await forms.submit(session, opened, payload.values)
    except ApiError as error:
        if error.status_code == 404:
            raise _gone() from None
        error.headers = {**PUBLIC_HEADERS, **(error.headers or {})}
        raise


router.include_router(public_submissions)
