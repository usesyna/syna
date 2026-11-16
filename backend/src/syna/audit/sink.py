from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

from syna.audit.models import AuditEvent

if TYPE_CHECKING:
    from syna.events import Event


class PostgresAuditSink:
    """The core audit sink: a row of ``audit_events`` in the transaction of the change."""

    async def record(self, session: AsyncSession, event: Event) -> None:
        session.add(
            AuditEvent(
                created_at=event.occurred_at,
                workspace_id=event.workspace_id,
                actor_user_id=event.actor_user_id,
                actor_token_id=event.actor_token_id,
                action=event.action,
                target_type=event.target_type,
                target_id=event.target_id,
                outcome=event.outcome,
                details=event.metadata,
                ip=event.ip,
            )
        )
