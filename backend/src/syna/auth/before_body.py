"""For the routes that take large files: who is calling is known before their body is read.

FastAPI reads a form, and leaves its files on the disk, before it runs any dependency. Without
this, anybody who reaches the API could fill the disk with uploads that are refused later."""

from collections.abc import Awaitable, Callable

from fastapi import Request, Response, status
from fastapi.routing import APIRoute

from syna.auth.principal import somebody_calls
from syna.db import SessionLocal
from syna.errors import ApiError


class SignedInFirst(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        handler = super().get_route_handler()

        async def after_signing_in(request: Request) -> Response:
            # The dependencies still decide what this caller may do: here, only that it is one.
            if "form" in request.headers.get("content-type", "").lower():
                async with SessionLocal() as session:
                    known = await somebody_calls(session, request)
                if not known:
                    raise ApiError(
                        status.HTTP_401_UNAUTHORIZED, "auth.required", "Not authenticated"
                    )
            return await handler(request)

        return after_signing_in
