"""API errors: one way to refuse a request.

Raise :class:`ApiError` with the HTTP status, a stable dotted ``code`` that
clients match on, a ``detail`` sentence for people and, when it helps, ``params``
with the values the sentence is about::

    raise ApiError(409, "member.last_owner", "The last owner of a workspace cannot be removed")
    raise ApiError(429, "auth.throttled", "Too many attempts", params={"retry_after": 60})

Every error response has the body of :class:`ErrorResponse`: ``detail``,
``code`` and ``params``. A code is ``<target>.<reason>`` and never changes once
published; the detail may be reworded at any time. Request validation errors
have the code ``request.invalid`` with the failing fields in
``params["errors"]``; a plain ``HTTPException`` gets ``http.<status name>``.

A unique constraint that a concurrent request can violate after the checks of a
service passed is turned into a conflict with :func:`raise_on_unique`.
"""

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from http import HTTPStatus
from typing import Any, TypeVar

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from pydantic_core import to_jsonable_python
from sqlalchemy.exc import DBAPIError, IntegrityError
from starlette.exceptions import HTTPException as StarletteHTTPException

__all__ = [
    "ApiError",
    "ErrorResponse",
    "declares",
    "install",
    "raise_on_unique",
    "responses",
    "unique_constraint",
]

STATUS_DESCRIPTIONS = {
    401: "Not signed in, or the credential is invalid or expired.",
    403: "The caller is not allowed to do this.",
    404: "Not found, or out of the caller's reach.",
    409: "The request conflicts with the current state.",
    413: "The content is too large.",
    422: "The request is not valid.",
    429: "Too many attempts: retry after `params.retry_after` seconds.",
    502: "A service Syna relies on refused or did not answer.",
    503: "A concurrent change is in progress. Retry after the `Retry-After` delay.",
}

LOCK_NOT_AVAILABLE = "55P03"


class ErrorResponse(BaseModel):
    """The body of every error response."""

    detail: str = Field(description="What happened, in plain English. May be reworded.")
    code: str = Field(description="Stable dotted identifier, e.g. `invite.email_mismatch`.")
    params: dict[str, Any] = Field(description="Values the error is about, e.g. `retry_after`.")


class ApiError(HTTPException):
    """An error answered with an :class:`ErrorResponse` body."""

    def __init__(
        self,
        status_code: int,
        code: str,
        detail: str,
        *,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(status_code, detail, dict(headers) if headers else None)
        self.code = code
        self.params = dict(params or {})


class DatabaseBusy(ApiError):
    """A database lock would delay the request. The caller can try again."""

    def __init__(self) -> None:
        super().__init__(
            503,
            "server.busy",
            "Another change is in progress. Try again.",
            params={"retry_after": 1},
            headers={"Retry-After": "1"},
        )


def is_lock_unavailable(exc: DBAPIError) -> bool:
    return getattr(exc.orig, "sqlstate", None) == LOCK_NOT_AVAILABLE


def responses(*status_codes: int) -> dict[int | str, dict[str, Any]]:
    """OpenAPI ``responses`` of a route for the errors its own code raises.

    Errors raised by authentication and permission dependencies, and request
    validation, are declared automatically.
    """
    return {
        status: {"model": ErrorResponse, "description": STATUS_DESCRIPTIONS[status]}
        for status in status_codes
    }


_Dependency = TypeVar("_Dependency", bound=Callable[..., Any])


def declares(
    *status_codes: int, writes: tuple[int, ...] = ()
) -> Callable[[_Dependency], _Dependency]:
    """Mark a dependency with the error statuses it can raise, for the OpenAPI schema.

    ``writes`` are raised only on methods that change state (not GET or HEAD).
    """

    def mark(dependency: _Dependency) -> _Dependency:
        dependency.error_statuses = status_codes  # type: ignore[attr-defined]
        dependency.write_error_statuses = writes  # type: ignore[attr-defined]
        return dependency

    return mark


def unique_constraint(exc: IntegrityError) -> str | None:
    """The name of the unique constraint ``exc`` violates, if that is what it is."""
    diag = getattr(exc.orig, "diag", None)
    if getattr(exc.orig, "sqlstate", None) != "23505" or diag is None:
        return None
    return diag.constraint_name


@contextmanager
def raise_on_unique(errors: Mapping[str, Callable[[], ApiError]]) -> Iterator[None]:
    """Turn the violation of one of these unique constraints into its error.

    Wrap the flush that inserts or updates the row: a concurrent request can
    commit the same value between the check of the service and the write.
    """
    try:
        yield
    except IntegrityError as exc:
        error = errors.get(unique_constraint(exc) or "")
        if error is None:
            raise
        raise error() from exc


def _body(code: str, detail: str, params: Mapping[str, Any] | None = None) -> dict[str, Any]:
    return {"detail": detail, "code": code, "params": to_jsonable_python(params or {})}


def _status_code(status: int) -> str:
    try:
        name = HTTPStatus(status).phrase
    except ValueError:
        return f"http.{status}"
    return "http." + name.lower().replace(" ", "_").replace("-", "_")


async def _http_error(request: Request, exc: StarletteHTTPException) -> Response:
    if exc.status_code in (204, 304):
        return Response(status_code=exc.status_code, headers=exc.headers)
    if isinstance(exc, ApiError):
        body = _body(exc.code, exc.detail, exc.params)
    else:
        body = _body(_status_code(exc.status_code), str(exc.detail))
    return JSONResponse(body, status_code=exc.status_code, headers=exc.headers)


def _location(loc: tuple[int | str, ...]) -> str:
    return ".".join(str(part) for part in loc)


async def _validation_error(request: Request, exc: RequestValidationError) -> Response:
    # The submitted values are left out: they can be passwords or tokens.
    errors = [
        {"loc": list(error["loc"]), "message": error["msg"], "type": error["type"]}
        for error in exc.errors()
    ]
    summary = "; ".join(f"{_location(error['loc'])}: {error['message']}" for error in errors)
    return JSONResponse(
        _body("request.invalid", f"The request is not valid ({summary})", {"errors": errors}),
        status_code=422,
    )


async def _integrity_error(request: Request, exc: IntegrityError) -> Response:
    # Services check before writing and map the races they expect with
    # raise_on_unique; this covers any other write that lost a race.
    return JSONResponse(
        _body("request.conflict", "The request conflicts with a change made at the same time"),
        status_code=409,
    )


async def _database_error(request: Request, exc: DBAPIError) -> Response:
    if not is_lock_unavailable(exc):
        raise exc
    return await _http_error(request, DatabaseBusy())


def install(app: FastAPI) -> None:
    """Answer every error of ``app`` with an :class:`ErrorResponse` body."""
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(IntegrityError, _integrity_error)
    app.add_exception_handler(DBAPIError, _database_error)
