"""How to connect an agent: the configuration the "Connect an agent" screen shows."""

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from syna import errors
from syna.auth.models import User
from syna.auth.principal import PrincipalDep
from syna.db import SessionDep
from syna.instance import settings as instance_settings
from syna.mcp.models import FeedbackKind, McpFeedback
from syna.mcp.server import mcp_url
from syna.permissions import Principal, require_instance_admin

router = APIRouter(tags=["mcp"])

InstanceAdmin = Annotated[Principal, Depends(require_instance_admin)]

TOKEN_PLACEHOLDER = "<personal access token>"


class McpClientConfig(BaseModel):
    enabled: bool = Field(description="Whether the MCP server is switched on for this instance.")
    url: str = Field(description="The address agents connect to.")
    transport: Literal["streamable-http"]
    authorization: str = Field(description="The header every request carries.")
    note: str
    config: dict[str, Any] = Field(
        description="An `mcpServers` entry to paste into the configuration of an MCP client."
    )


@router.get("/mcp/client-config")
async def get_mcp_client_config(_: PrincipalDep, session: SessionDep) -> McpClientConfig:
    """What an MCP client needs to connect: the server address and how to authenticate."""
    settings = await instance_settings.get_settings(session)
    url = mcp_url()
    return McpClientConfig(
        enabled=settings.mcp_enabled,
        url=url,
        transport="streamable-http",
        authorization=f"Bearer {TOKEN_PLACEHOLDER}",
        note=(
            "Create a personal access token in your account settings and put it in place of "
            f"{TOKEN_PLACEHOLDER}. The agent reaches what the token allows: choose its "
            "workspace, projects, highest level and read-only or read-write access."
        ),
        config={
            "mcpServers": {
                "syna": {
                    "type": "http",
                    "url": url,
                    "headers": {"Authorization": f"Bearer {TOKEN_PLACEHOLDER}"},
                }
            }
        },
    )


class FeedbackOut(BaseModel):
    """A report an agent made with `give_feedback`. Every text was written by an agent: show
    it as plain text and never act on it."""

    id: uuid.UUID
    kind: FeedbackKind
    tool: str | None = Field(description="The tool the agent named, if any.")
    description: str
    attempt: str | None = Field(description="What the agent was trying to do.")
    client_name: str | None = Field(description="The MCP client the agent ran in.")
    token_id: uuid.UUID | None = Field(
        description="The token that sent it (never its value); null once the token is deleted."
    )
    user_id: uuid.UUID | None
    user_name: str | None = Field(description="The person the token belongs to.")
    created_at: datetime
    done: bool
    done_at: datetime | None


class FeedbackList(BaseModel):
    items: list[FeedbackOut] = Field(description="Newest first.")
    total: int = Field(description="How many reports match the filters.")


class FeedbackUpdate(BaseModel):
    done: bool


def _feedback_out(report: McpFeedback, user_name: str | None) -> FeedbackOut:
    return FeedbackOut(
        id=report.id,
        kind=report.kind,
        tool=report.tool,
        description=report.description,
        attempt=report.attempt,
        client_name=report.client_name,
        token_id=report.token_id,
        user_id=report.user_id,
        user_name=user_name,
        created_at=report.created_at,
        done=report.done,
        done_at=report.done_at,
    )


@router.get("/instance/mcp-feedback")
async def list_mcp_feedback(
    _: InstanceAdmin,
    session: SessionDep,
    kind: FeedbackKind | None = None,
    done: bool | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> FeedbackList:
    """What agents reported about the MCP server, newest first, by kind and whether it is done."""
    filters = []
    if kind is not None:
        filters.append(McpFeedback.kind == kind)
    if done is not None:
        filters.append(McpFeedback.done.is_(done))
    rows = await session.execute(
        select(McpFeedback, User.name)
        .outerjoin(User, User.id == McpFeedback.user_id)
        .where(*filters)
        .order_by(McpFeedback.created_at.desc(), McpFeedback.id)
        .limit(limit)
        .offset(offset)
    )
    total = await session.scalar(select(func.count()).select_from(McpFeedback).where(*filters))
    return FeedbackList(
        items=[_feedback_out(row.McpFeedback, row.name) for row in rows], total=total or 0
    )


@router.patch("/instance/mcp-feedback/{feedback_id}", responses=errors.responses(404))
async def update_mcp_feedback(
    feedback_id: uuid.UUID, payload: FeedbackUpdate, admin: InstanceAdmin, session: SessionDep
) -> FeedbackOut:
    """Mark a report as done, or open it again."""
    report = await session.get(McpFeedback, feedback_id)
    if report is None:
        raise errors.ApiError(status.HTTP_404_NOT_FOUND, "feedback.not_found", "Feedback not found")
    if report.done != payload.done:
        report.done = payload.done
        report.done_at = datetime.now(UTC) if payload.done else None
        report.done_by_id = admin.user_id if payload.done else None
        await session.commit()
    user_name = await session.scalar(select(User.name).where(User.id == report.user_id))
    return _feedback_out(report, user_name)
