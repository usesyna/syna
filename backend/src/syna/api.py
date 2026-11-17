"""The versioned REST API: the health check plus the router of every domain."""

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import text

from syna import domains
from syna.db import SessionDep

api_router = APIRouter()


class Health(BaseModel):
    status: Literal["ok"]


@api_router.get("/health", tags=["health"])
async def get_health(session: SessionDep) -> Health:
    """Liveness of the API and of its database connection."""
    await session.execute(text("SELECT 1"))
    return Health(status="ok")


for router in domains.routers():
    api_router.include_router(router)
