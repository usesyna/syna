from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.metadata import version

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError

from syna.api import api_router
from syna.config import get_settings
from syna.db import engine

API_PREFIX = "/api/v1"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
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
    origins = get_settings().cors_origins
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )
    app.add_exception_handler(IntegrityError, _integrity_error)
    app.include_router(api_router, prefix=API_PREFIX)
    return app


app = create_app()
