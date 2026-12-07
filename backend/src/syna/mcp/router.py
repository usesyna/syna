"""How to connect an agent: the configuration the "Connect an agent" screen shows."""

import uuid
from datetime import UTC, datetime
from io import BytesIO
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from syna import errors
from syna.auth.models import User
from syna.auth.principal import PrincipalDep, principal_of_token
from syna.db import SessionDep, SessionLocal
from syna.instance import settings as instance_settings
from syna.mcp import files as mcp_files
from syna.mcp import tools as mcp_tools
from syna.mcp.invoke import invoke
from syna.mcp.models import FeedbackKind, McpFeedback, RedeemedUploadLink
from syna.mcp.server import mcp_url
from syna.permissions import Principal, require_instance_admin
from syna.skills import importing
from syna.storage import service as storage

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
            "workspace, projects, highest level and read-only or read-write access. "
            "ChatGPT and Claude.ai connect with OAuth instead, without a token: add a custom "
            f"connector, choose OAuth, enter the server URL {url} and leave Client ID and "
            "Client Secret empty. Syna then asks you what to allow."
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


# --- Upload links -----------------------------------------------------------


def _refusal(
    status_code: int, code: str, detail: str, params: dict[str, Any] | None = None
) -> JSONResponse:
    return JSONResponse(
        jsonable_encoder({"detail": detail, "code": code, "params": params or {}}),
        status_code=status_code,
    )


class UploadedToPage(BaseModel):
    """A file sent to an upload link, in a new block of its page."""

    page_id: uuid.UUID
    attachment_id: uuid.UUID
    memory_item_id: uuid.UUID
    block_id: str
    url: str


class UploadedToCell(BaseModel):
    """A file sent to an upload link, added to a row's Files cell."""

    attachment_id: uuid.UUID
    memory_item_id: uuid.UUID
    url: str
    row_id: uuid.UUID
    property_id: str


class ImportedSkill(BaseModel):
    """A skill zip sent to an upload link, imported as a draft by ``import_skill_zip``."""

    skill_id: uuid.UUID
    project_id: uuid.UUID
    slug: str
    name: str
    draft_revision: int
    created: bool = Field(description="A new skill, rather than a new draft of one.")


# What a refusal of a call through a link answers with, by its code; anything else is 400.
_LINK_REFUSALS = {
    "upload_link.used": 409,
    "upload_link.project_changed": 409,
    "upload_link.invalid": 404,
    "skill.import_invalid": 422,
    "skill.not_found": 404,
    "project.not_found": 404,
    "skill.limit_reached": 409,
    "skill.slug_taken": 409,
    "skill.draft_conflict": 409,
}


@router.put(
    "/mcp/uploads/{link}",
    response_model=UploadedToPage | UploadedToCell | ImportedSkill,
    responses={
        **errors.responses(401, 404, 409, 413, 422),
        400: {"model": errors.ErrorResponse, "description": "The upload was refused: see `code`."},
    },
    openapi_extra={
        "requestBody": {
            "required": True,
            # The raw bytes of the file, described as the file downloads of the API are.
            "content": {"application/octet-stream": {"schema": {}}},
        }
    },
)
async def upload_through_link(link: str, request: Request) -> JSONResponse:
    """The raw bytes of a file sent to a link from ``create_upload_link``, added to its page
    by ``upload_file`` as the token that asked for the link, with every check of a call; a
    skill zip is imported by ``import_skill_zip`` instead (422 ``skill.import_invalid`` with
    every problem in ``params.errors``)."""
    payload = mcp_files.read_link(link)
    if payload is None:
        return _refusal(404, "upload_link.invalid", "This upload link is invalid or expired")
    nonce = uuid.UUID(payload["n"])
    async with SessionLocal() as session:
        # Skip reading the body of a replay. The write transaction claims the nonce.
        if await session.get(RedeemedUploadLink, nonce) is not None:
            return _refusal(409, "upload_link.used", "This upload link was used already")
        principal = await principal_of_token(session, uuid.UUID(payload["t"]))
    if principal is None or str(principal.user_id) != payload["u"]:
        return _refusal(401, "auth.token_invalid", "The token behind this link no longer works")
    skill = payload.get("k") == "skill"
    # A skill link names the draft revision it replaces or the level of the new skill.
    if skill and ("r" not in payload if payload.get("s") is not None else "l" not in payload):
        return _refusal(404, "upload_link.invalid", "This upload link is invalid or expired")
    limit = importing.MAX_ARCHIVE_BYTES if skill else storage.upload_limit_bytes()
    data = BytesIO()
    async for chunk in request.stream():
        if data.tell() + len(chunk) > limit:
            if skill:
                return _refusal(
                    413,
                    "skill.archive_too_large",
                    f"A zip of a skill is at most {limit // (1024 * 1024)} MB",
                )
            return _refusal(413, "attachment.too_large", f"The file is larger than {limit} bytes")
        data.write(chunk)
    size = data.tell()
    if size == 0:
        return _refusal(422, "attachment.empty", "Send the file as the body of the PUT")
    upload = mcp_files.StagedUpload(
        nonce,
        uuid.UUID(payload["project_id"]),
        datetime.fromtimestamp(payload["e"], UTC),
        mcp_files._upload(data, size, payload["f"], payload.get("m")),
    )
    staged = mcp_files.STAGED.set(upload)
    try:
        arguments: dict[str, Any]
        if skill:
            name = "import_skill_zip"
            arguments = {"staged_upload": upload.marker}
            if payload.get("s") is not None:
                arguments["skill_id"] = payload["s"]
                arguments["expected_revision"] = payload["r"]
            else:
                arguments["project_id"] = payload["project_id"]
                arguments["level_rank"] = payload["l"]
        else:
            name = "upload_file"
            arguments = {"page_id": payload["p"], "url": upload.marker, "level_rank": payload["l"]}
            if payload.get("a") is not None:
                arguments["after_block_id"] = payload["a"]
            if payload.get("property_id") is not None:
                arguments["property_id"] = payload["property_id"]
        result = await invoke(
            principal, mcp_tools.MCP, name, arguments, client_name=payload.get("c")
        )
    finally:
        mcp_files.STAGED.reset(staged)
    if result.error is not None or result.outcome is None:
        error = result.error
        return _refusal(
            _LINK_REFUSALS.get(error.code if error else "", 400),
            error.code if error else "upload_link.failed",
            error.message if error else "The upload failed",
            error.params if error else None,
        )
    return JSONResponse(jsonable_encoder(result.outcome.data))
