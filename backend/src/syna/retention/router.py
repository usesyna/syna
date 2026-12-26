"""How long messages are kept: the admins choose, everybody in a conversation sees it."""

import uuid
from datetime import datetime
from typing import Annotated, Self

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from syna import permissions
from syna.auth.principal import PrincipalDep, SessionPrincipalDep
from syna.db import SessionDep
from syna.errors import responses
from syna.messaging.access import ConversationDep
from syna.permissions import Role
from syna.retention import service
from syna.retention.service import MAX_DAYS, MIN_DAYS, Affected, Rule
from syna.workspaces import hold

router = APIRouter(tags=["retention"])

AsAdmin = Annotated[
    permissions.WorkspaceAccess, Depends(permissions.require_workspace_role(Role.ADMIN))
]


class RetentionRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    days: int | None = Field(
        ge=MIN_DAYS,
        le=MAX_DAYS,
        description="Messages older than this are deleted every night. Null: kept forever.",
    )
    keep_pinned: bool = True
    keep_saved: bool = Field(default=True, description="Those somebody saved for later.")
    keep_used: bool = Field(
        default=True, description="Those turned into a row, or that a page was written from."
    )

    def rule(self) -> Rule:
        return Rule(self.days, self.keep_pinned, self.keep_saved, self.keep_used)


class RetentionChange(RetentionRule):
    confirm: str | None = Field(
        default=None,
        max_length=200,
        description="The `confirmation` of the preview, typed by the person. Needed when the "
        "change deletes messages that are kept now.",
    )


class ConversationRetentionChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rule: RetentionRule | None = Field(description="Null: as the workspace.")
    confirm: str | None = Field(default=None, max_length=200)


class RetentionOut(BaseModel):
    days: int | None
    keep_pinned: bool
    keep_saved: bool
    keep_used: bool
    starts_at: datetime | None = Field(
        description="No message is deleted before. Null when they are kept forever."
    )

    @classmethod
    def of(cls, rule: Rule) -> Self:
        return cls(
            days=rule.days,
            keep_pinned=rule.keep_pinned,
            keep_saved=rule.keep_saved,
            keep_used=rule.keep_used,
            starts_at=rule.starts_at if rule.days is not None else None,
        )


class RetentionException(RetentionOut):
    conversation_id: uuid.UUID | None = Field(
        description="Null, like the name, for a private channel the caller is not in."
    )
    name: str | None


class WorkspaceRetentionOut(RetentionOut):
    held: bool = Field(description="On legal hold: nothing is deleted, whatever the rule says.")
    exceptions: list[RetentionException] = Field(
        description="The channels with a rule of their own."
    )


class ConversationRetentionOut(RetentionOut):
    own: bool = Field(description="Whether the conversation has a rule of its own.")
    held: bool | None = Field(
        description="On legal hold: nothing is deleted. Only for the admins of the workspace, "
        "null for the others, who are told that messages are kept (`days` null)."
    )


class RetentionConversation(BaseModel):
    id: uuid.UUID
    name: str | None = Field(description="Null for a direct or group conversation.")
    is_private: bool
    messages: int
    files: int


class RetentionPreview(BaseModel):
    messages: int = Field(
        description="How many messages would go today, at most: those saved or used count too, "
        "kept or not, since who saved a message is nobody else's business."
    )
    files: int
    conversations: list[RetentionConversation] = Field(
        description="Where from, of the conversations the caller reads. The private ones they "
        "are not in follow the same rule and are never counted here."
    )
    confirmation: str = Field(description="What to type as `confirm`.")


async def _preview(
    session: SessionDep, workspace_id: uuid.UUID, found: list[Affected]
) -> RetentionPreview:
    return RetentionPreview(
        messages=sum(item.messages for item in found),
        files=sum(item.files for item in found),
        conversations=[
            RetentionConversation(
                id=item.conversation_id,
                name=item.name,
                is_private=item.is_private,
                messages=item.messages,
                files=item.files,
            )
            for item in found
        ],
        confirmation=await service.confirmation(session, workspace_id),
    )


@router.get("/workspaces/{workspace_id}/retention", responses=responses(403, 404))
async def get_workspace_retention(
    access: AsAdmin, principal: PrincipalDep, session: SessionDep
) -> WorkspaceRetentionOut:
    """How long the messages of the workspace are kept, and the conversations that differ."""
    rule = await service.workspace_rule(session, access.workspace_id)
    exceptions = await service.exceptions(session, principal, access.workspace_id)
    return WorkspaceRetentionOut(
        **RetentionOut.of(rule).model_dump(),
        held=await hold.is_held(session, access.workspace_id),
        exceptions=[
            RetentionException(
                **RetentionOut.of(own).model_dump(),
                conversation_id=conversation and conversation.id,
                name=conversation and conversation.name,
            )
            for conversation, own in exceptions
        ],
    )


@router.post("/workspaces/{workspace_id}/retention/preview", responses=responses(403, 404))
async def preview_workspace_retention(
    payload: RetentionRule, access: AsAdmin, principal: PrincipalDep, session: SessionDep
) -> RetentionPreview:
    """How many messages a rule would delete today, and from where. Changes nothing."""
    found = await service.preview_workspace(session, principal, access.workspace_id, payload.rule())
    return await _preview(session, access.workspace_id, found)


@router.put("/workspaces/{workspace_id}/retention", responses=responses(403, 404, 409))
async def set_workspace_retention(
    payload: RetentionChange,
    access: AsAdmin,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> WorkspaceRetentionOut:
    """Choose how long messages are kept. A rule that deletes more than the one before starts
    24 hours later; keeping them forever stops it at once."""
    await service.set_workspace(
        session, access.workspace_id, payload.rule(), confirm=payload.confirm
    )
    await session.commit()
    return await get_workspace_retention(access, principal, session)


@router.get("/conversations/{conversation_id}/retention", responses=responses(404))
async def get_conversation_retention(
    access: ConversationDep, principal: PrincipalDep, session: SessionDep
) -> ConversationRetentionOut:
    """How long the messages of a conversation are kept, for everybody in it."""
    conversation = access.conversation
    row = await service.own_row(session, conversation.id)
    rule = await service.rule_of(session, conversation.id)
    held = await hold.is_held(session, conversation.workspace_id)
    admin = await service.is_admin(session, principal, conversation.workspace_id)
    if held and not admin:
        rule = service.FOREVER
    return ConversationRetentionOut(
        **RetentionOut.of(rule).model_dump(),
        own=row is not None and not row.follows_workspace,
        held=held if admin else None,
    )


@router.post(
    "/conversations/{conversation_id}/retention/preview", responses=responses(403, 404, 409)
)
async def preview_conversation_retention(
    payload: ConversationRetentionChange,
    access: ConversationDep,
    principal: PrincipalDep,
    session: SessionDep,
) -> RetentionPreview:
    """How many messages of the conversation a rule would delete today (admins)."""
    conversation = access.conversation
    await service.require_admin(session, principal, conversation.workspace_id)
    service.ensure_own_rule(conversation)
    rule = (
        payload.rule.rule()
        if payload.rule
        else await service.workspace_rule(session, conversation.workspace_id)
    )
    found = await service.preview_conversation(session, principal, conversation, rule)
    return await _preview(session, conversation.workspace_id, found)


@router.put("/conversations/{conversation_id}/retention", responses=responses(403, 404, 409))
async def set_conversation_retention(
    payload: ConversationRetentionChange,
    access: ConversationDep,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> ConversationRetentionOut:
    """Give a channel a rule of its own, or have it follow the workspace again. For the admins
    of the workspace who read it; who is in it is told, in the channel."""
    await service.require_admin(session, principal, access.conversation.workspace_id)
    await service.set_conversation(
        session, access, payload.rule and payload.rule.rule(), confirm=payload.confirm
    )
    await session.commit()
    return await get_conversation_retention(access, principal, session)
