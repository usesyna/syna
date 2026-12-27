"""User administration for the instance admin: accounts, not content.

Nothing here reads or grants access to a workspace.
"""

import uuid

from fastapi import status
from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events
from syna.auth import service as auth
from syna.auth import two_step
from syna.auth.models import User
from syna.auth.principal import Principal
from syna.auth.token_locks import lock_token_owner_for_change
from syna.errors import ApiError


async def list_users(session: AsyncSession, *, limit: int, offset: int) -> list[User]:
    users = await session.scalars(
        select(User)
        .where(User.deleted_at.is_(None))
        .order_by(User.created_at, User.id)
        .limit(limit)
        .offset(offset)
    )
    return list(users)


async def _record(session: AsyncSession, action: str, user: User, **metadata: object) -> None:
    await events.emit(
        session,
        action,
        target_type="user",
        target_id=user.id,
        metadata={"email": user.email, **metadata},
    )


async def grant_instance_admin(session: AsyncSession, user: User, **metadata: object) -> None:
    if not user.is_instance_admin:
        user.is_instance_admin = True
        await session.flush()
        await _record(session, "user.grant_instance_admin", user, **metadata)


async def update_user(
    session: AsyncSession,
    user_id: uuid.UUID,
    *,
    is_active: bool | None,
    is_instance_admin: bool | None,
    actor: Principal | None = None,
) -> User:
    """Activate or deactivate an account, grant or revoke the instance admin role.

    The instance always keeps one active instance admin. Deactivating an account
    ends its sessions and revokes its tokens. A change that hands out the role,
    or gives it back by reactivating an admin, needs a recent second step of the
    ``actor`` when they have two-step verification on.
    """
    if is_active is False:
        await lock_token_owner_for_change(session, user_id)
    # Locking the admins with the target makes the last-admin rule hold under concurrency.
    rows = (
        await session.scalars(
            select(User)
            .where(or_(User.is_instance_admin, User.id == user_id))
            .order_by(User.id)
            .with_for_update()
        )
    ).all()
    user = next((row for row in rows if row.id == user_id), None)
    if user is None or user.deleted_at is not None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "user.not_found", "User not found")
    is_last_admin = (
        user.is_instance_admin
        and user.is_active
        and not any(row.is_instance_admin and row.is_active for row in rows if row.id != user_id)
    )
    removes_admin = is_instance_admin is False and user.is_instance_admin
    deactivates = is_active is False and user.is_active
    if is_last_admin and (removes_admin or deactivates):
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "user.last_instance_admin",
            "The instance must keep one active instance admin",
        )

    grants = bool(is_instance_admin) and not user.is_instance_admin
    restores = bool(is_active) and not user.is_active and user.is_instance_admin
    if actor is not None and (grants or restores):
        await two_step.ensure_recently_confirmed(session, actor)

    if is_instance_admin:
        await grant_instance_admin(session, user)
    elif removes_admin:
        user.is_instance_admin = False
        await _record(session, "user.revoke_instance_admin", user)
    if deactivates:
        from syna.databases.models import CalendarFeed

        user.is_active = False
        revoked = await auth.revoke_credentials(session, user.id)
        await session.execute(delete(CalendarFeed).where(CalendarFeed.user_id == user.id))
        await _record(session, "user.deactivate", user, revoked=revoked)
    elif is_active and not user.is_active:
        user.is_active = True
        await _record(session, "user.reactivate", user)
    await session.flush()
    return user
