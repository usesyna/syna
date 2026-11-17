from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.metadata import version

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from syna.api import api_router
from syna.config import get_settings
from syna.crypto import verify_secret_key
from syna.db import SessionLocal, engine
from syna.events import RequestContextMiddleware
from syna.extensions import load_extensions, registry
from syna.instance.setup import announce_setup_token
from syna.limits import BodySizeLimitMiddleware

API_PREFIX = "/api/v1"
# Routes that take a file: they get the upload size limit instead of the general one.
UPLOAD_PATHS = (rf"{API_PREFIX}/projects/[^/]+/attachments",)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    try:
        async with SessionLocal() as session:
            await verify_secret_key(session)
            await session.commit()
            await announce_setup_token(session)
    except (SQLAlchemyError, OSError) as exc:
        raise RuntimeError(
            "Cannot use the database: check that it is running, that SYNA_DATABASE_URL is "
            "right and that migrations are applied (`make migrate`)."
        ) from exc
    yield
    await engine.dispose()


async def _integrity_error(request: Request, exc: IntegrityError) -> JSONResponse:
    # Services check uniqueness before writing; this covers two requests racing past the check.
    return JSONResponse(
        {"detail": "The request conflicts with the current state"},
        status_code=status.HTTP_409_CONFLICT,
    )


def create_app() -> FastAPI:
    app = FastAPI(
        title="Syna",
        version=version("syna"),
        lifespan=lifespan,
        openapi_url=f"{API_PREFIX}/openapi.json",
        docs_url=f"{API_PREFIX}/docs",
        redoc_url=None,
        # Operation ids are the handler names: stable and readable in generated clients.
        generate_unique_id_function=lambda route: route.name,
    )
    app.add_middleware(RequestContextMiddleware)
    origins = get_settings().cors_origins
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )
    # Added last, so it runs first: nothing reads a body it refuses.
    app.add_middleware(BodySizeLimitMiddleware, upload_paths=UPLOAD_PATHS)
    app.add_exception_handler(IntegrityError, _integrity_error)
    app.include_router(api_router, prefix=API_PREFIX)
    load_extensions()
    for router in registry.routers:
        app.include_router(router, prefix=API_PREFIX)
    return app


app = create_app()
