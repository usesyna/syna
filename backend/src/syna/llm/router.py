"""Models and usage: workspace model slots, the test button and the usage reports."""

import time
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.auth.models import User
from syna.auth.principal import PrincipalDep
from syna.db import SessionDep
from syna.llm import gateway, settings
from syna.llm.models import LlmUsage
from syna.llm.settings import ModelSlotOut, ModelSlotUpdate
from syna.llm.types import LlmError, Message, Slot
from syna.permissions import (
    Duty,
    Principal,
    Role,
    WorkspaceAccess,
    require_duty,
    require_instance_admin,
)
from syna.workspaces import service as workspaces
from syna.workspaces.models import Workspace

router = APIRouter(tags=["models"])

LooksAfterAi = Annotated[WorkspaceAccess, Depends(require_duty(Duty.AI))]
InstanceAdmin = Annotated[Principal, Depends(require_instance_admin)]
Days = Annotated[int, Query(ge=1, le=366, description="Period ending now, in days.")]

TEST_FEATURE = "admin.model_test"


class ModelTestResult(BaseModel):
    ok: bool
    model: str | None = None
    latency_ms: int | None = None
    error: str | None = None


class UsageTotals(BaseModel):
    calls: int
    input_tokens: int
    output_tokens: int
    cost_usd: float | None
    unpriced_calls: int


class FeatureUsage(UsageTotals):
    feature: str


class MemberUsage(UsageTotals):
    user_id: uuid.UUID | None
    name: str | None


class DayUsage(UsageTotals):
    day: date


class WorkspaceUsageReport(BaseModel):
    since: datetime
    total: UsageTotals
    by_feature: list[FeatureUsage]
    by_member: list[MemberUsage]
    by_day: list[DayUsage]


class InstanceWorkspaceUsage(UsageTotals):
    workspace_id: uuid.UUID | None
    workspace_name: str | None


class InstanceUsageReport(BaseModel):
    since: datetime
    workspaces: list[InstanceWorkspaceUsage]


# --- Model slots ------------------------------------------------------------


@router.get("/workspaces/{workspace_id}/models")
async def get_workspace_models(access: LooksAfterAi, session: SessionDep) -> list[ModelSlotOut]:
    """Effective model of each slot, without any key."""
    workspace = await workspaces.get_workspace(session, access.workspace_id)
    return await settings.describe(session, workspace)


@router.put("/workspaces/{workspace_id}/models/{slot}")
async def update_workspace_model(
    slot: Slot,
    payload: ModelSlotUpdate,
    access: LooksAfterAi,
    principal: PrincipalDep,
    session: SessionDep,
) -> list[ModelSlotOut]:
    """Use another provider, model or key for a slot in this workspace.

    It decides where the workspace's content is sent: a browser session is needed. Who looks
    after AI without being an admin chooses among the ``choices`` of the slot.
    """
    permissions.ensure_browser_session(principal)
    only_approved = not access.role.at_least(Role.ADMIN)
    if only_approved:
        await settings.ensure_approved(session, access.workspace_id, slot, payload)
    workspace = await settings.update_slot(
        session, access.workspace_id, slot, payload, approved=only_approved
    )
    await session.commit()
    return await settings.describe(session, workspace)


@router.delete("/workspaces/{workspace_id}/models/{slot}")
async def reset_workspace_model(
    slot: Slot, access: LooksAfterAi, session: SessionDep
) -> list[ModelSlotOut]:
    """Go back to the instance default for a slot; the workspace key is deleted, which takes
    an admin."""
    workspace = await settings.reset_slot(
        session, access.workspace_id, slot, approved=not access.role.at_least(Role.ADMIN)
    )
    await session.commit()
    return await settings.describe(session, workspace)


async def _test(slot: Slot, workspace_id: uuid.UUID | None, user_id: uuid.UUID) -> ModelTestResult:
    started = time.perf_counter()
    try:
        if slot == "embedding":
            result = await gateway.embed(
                ["Connection test"],
                feature=TEST_FEATURE,
                max_level_rank=0,
                workspace_id=workspace_id,
                user_id=user_id,
            )
            model = result.model
        else:
            completion = await gateway.complete(
                [Message("user", "Reply with the single word: ok")],
                feature=TEST_FEATURE,
                max_level_rank=0,
                workspace_id=workspace_id,
                user_id=user_id,
                slot=slot,
                max_tokens=512,
            )
            model = completion.model
    except LlmError as error:
        return ModelTestResult(ok=False, error=str(error))
    return ModelTestResult(
        ok=True, model=model, latency_ms=round((time.perf_counter() - started) * 1000)
    )


@router.post("/workspaces/{workspace_id}/models/{slot}/test")
async def run_workspace_model_test(slot: Slot, access: LooksAfterAi) -> ModelTestResult:
    """Send a tiny request with the effective configuration of the slot."""
    return await _test(slot, access.workspace_id, access.user_id)


@router.post("/instance/models/{slot}/test")
async def run_instance_model_test(slot: Slot, principal: InstanceAdmin) -> ModelTestResult:
    """Send a tiny request with the instance default of the slot."""
    return await _test(slot, None, principal.user_id)


# --- Usage ------------------------------------------------------------------


def _totals(stmt_columns: list) -> Select:
    return select(
        *stmt_columns,
        func.count().label("calls"),
        func.coalesce(func.sum(LlmUsage.input_tokens), 0).label("input_tokens"),
        func.coalesce(func.sum(LlmUsage.output_tokens), 0).label("output_tokens"),
        func.sum(LlmUsage.cost_usd).label("cost_usd"),
        func.count().filter(LlmUsage.cost_usd.is_(None)).label("unpriced_calls"),
    )


def _since(days: int) -> datetime:
    return datetime.now(UTC) - timedelta(days=days)


async def _rows(session: AsyncSession, stmt: Select) -> list[dict]:
    return [dict(row._mapping) for row in await session.execute(stmt)]


@router.get("/workspaces/{workspace_id}/usage")
async def get_workspace_usage(
    access: LooksAfterAi, session: SessionDep, days: Days = 30
) -> WorkspaceUsageReport:
    """Model usage of the workspace by feature, member and day (UTC)."""
    since = _since(days)
    scope = (LlmUsage.workspace_id == access.workspace_id, LlmUsage.created_at >= since)
    day = func.date(func.timezone("UTC", LlmUsage.created_at)).label("day")
    [total] = await _rows(session, _totals([]).where(*scope))
    by_feature = await _rows(
        session,
        _totals([LlmUsage.feature]).where(*scope).group_by(LlmUsage.feature).order_by("feature"),
    )
    by_member = await _rows(
        session,
        _totals([LlmUsage.user_id, User.name])
        .outerjoin(User, User.id == LlmUsage.user_id)
        .where(*scope)
        .group_by(LlmUsage.user_id, User.name)
        .order_by(User.name),
    )
    by_day = await _rows(session, _totals([day]).where(*scope).group_by(day).order_by(day))
    return WorkspaceUsageReport(
        since=since,
        total=UsageTotals(**total),
        by_feature=[FeatureUsage(**row) for row in by_feature],
        by_member=[MemberUsage(**row) for row in by_member],
        by_day=[DayUsage(**row) for row in by_day],
    )


@router.get("/instance/usage")
async def get_instance_usage(
    _: InstanceAdmin, session: SessionDep, days: Days = 30
) -> InstanceUsageReport:
    """Model usage per workspace; instance-level calls have no workspace."""
    since = _since(days)
    rows = await _rows(
        session,
        _totals([LlmUsage.workspace_id, Workspace.name.label("workspace_name")])
        .outerjoin(Workspace, Workspace.id == LlmUsage.workspace_id)
        .where(LlmUsage.created_at >= since, Workspace.trashed_at.is_(None))
        .group_by(LlmUsage.workspace_id, Workspace.name)
        .order_by(Workspace.name),
    )
    return InstanceUsageReport(
        since=since, workspaces=[InstanceWorkspaceUsage(**row) for row in rows]
    )
