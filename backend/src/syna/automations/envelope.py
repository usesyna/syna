"""The limits an agent's token puts on the rules it writes through the agent server (MCP).

A rule created or last changed through MCP keeps the limits of the token that wrote it in
``AutomationRule.envelope``: the token, its name, its workspace, its projects, its maximum
level and whether it reaches conversations. Every run reads and writes with the access of
the rule's owner narrowed to them (:func:`limited`, applied once in
``engine.owner_access``, which every run, dry run, draft and delivery goes through), and
only while that token still authenticates: revoked, expired or deleted, the rule pauses
(:data:`PAUSE_TOKEN`). A person changing the rule keeps the limits; its owner removes them
from a browser session (``service.remove_agent_limits``).
"""

import dataclasses
import uuid
from typing import Any

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.models import PersonalAccessToken
from syna.auth.principal import principal_of_token
from syna.errors import ApiError
from syna.permissions import Principal

PAUSE_TOKEN = "agent_token_revoked"


def _ids(values: frozenset[uuid.UUID] | None) -> list[str] | None:
    return None if values is None else sorted(str(value) for value in values)


async def of(session: AsyncSession, principal: Principal) -> dict[str, Any]:
    """The limits of the token ``principal`` calls with, to keep on a rule it writes.

    Only a token that may write has any: a browser session or a read-only token is refused.
    """
    if principal.token_id is None or principal.read_only:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "automation_rule.token_required",
            "Rules are written here only with an access token that is not read-only",
        )
    name = await session.scalar(
        select(PersonalAccessToken.name).where(PersonalAccessToken.id == principal.token_id)
    )
    return {
        "token_id": str(principal.token_id),
        "token_name": name or "",
        "workspace_id": str(principal.workspace_id) if principal.workspace_id else None,
        "project_ids": _ids(principal.project_ids),
        "max_level_rank": principal.max_level_rank,
        "read_only": principal.read_only,
        "include_conversations": principal.include_conversations,
    }


def _both(
    first: frozenset[uuid.UUID] | None, second: frozenset[uuid.UUID] | None
) -> frozenset[uuid.UUID] | None:
    if first is None:
        return second
    return first if second is None else first & second


def _lowest(first: int | None, second: int | None) -> int | None:
    if first is None:
        return second
    return first if second is None else min(first, second)


def within(limits: Principal, reader: Principal) -> Principal:
    """``reader`` narrowed by the token limits of ``limits`` too, when it has any: for a
    reader a run builds from its own principal (a page's readers, say)."""
    if limits.token_id is None:
        return reader
    return dataclasses.replace(
        reader,
        token_id=limits.token_id,
        read_only=reader.read_only or limits.read_only,
        project_ids=_both(reader.project_ids, limits.project_ids),
        max_level_rank=_lowest(reader.max_level_rank, limits.max_level_rank),
        include_conversations=limits.include_conversations,
    )


def limited(principal: Principal, envelope: dict[str, Any] | None) -> Principal:
    """The owner's ``principal`` narrowed to the limits of ``envelope`` (None: unchanged).

    Outside the envelope's workspace it reaches nothing."""
    if envelope is None:
        return principal
    projects = envelope.get("project_ids")
    workspace_id = envelope.get("workspace_id")
    token = Principal(
        user_id=principal.user_id,
        token_id=uuid.UUID(envelope["token_id"]),
        read_only=bool(envelope.get("read_only")),
        project_ids=None if projects is None else frozenset(uuid.UUID(p) for p in projects),
        max_level_rank=envelope.get("max_level_rank"),
        include_conversations=bool(envelope.get("include_conversations")),
    )
    narrowed = within(token, principal)
    if workspace_id is None:
        return narrowed
    if principal.workspace_id is None:
        return dataclasses.replace(narrowed, workspace_id=uuid.UUID(workspace_id))
    if str(principal.workspace_id) != workspace_id:
        return dataclasses.replace(narrowed, project_ids=frozenset())
    return narrowed


async def holds(session: AsyncSession, envelope: dict[str, Any]) -> bool:
    """Whether the token of ``envelope`` still authenticates and may write."""
    current = await principal_of_token(session, uuid.UUID(envelope["token_id"]))
    return current is not None and not current.read_only and not envelope.get("read_only")


def revoked_reason(envelope: dict[str, Any]) -> str:
    name = envelope.get("token_name")
    token = f"the access token “{name}”" if name else "the access token of an agent"
    return (
        f"This rule works within the limits of {token}, which was revoked or expired: its "
        "owner can remove the limits, or an agent with a valid token can change the rule."
    )
