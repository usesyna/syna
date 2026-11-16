"""The versioned REST API. Feature routers are registered here."""

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import text

from syna.auth.router import router as auth_router
from syna.db import SessionDep
from syna.workspaces.projects import router as projects_router
from syna.workspaces.router import router as workspaces_router

api_router = APIRouter()


class Health(BaseModel):
    status: Literal["ok"]


@api_router.get("/health", tags=["health"])
async def health(session: SessionDep) -> Health:
    """Liveness of the API and of its database connection."""
    await session.execute(text("SELECT 1"))
    return Health(status="ok")


api_router.include_router(auth_router)
api_router.include_router(workspaces_router)
api_router.include_router(projects_router)
