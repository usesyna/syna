"""Changes of who reaches what, done again when they cross another."""

from collections.abc import Awaitable, Callable

from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.permissions import Duty, Principal, Role, WorkspaceAccess

# A change of access takes the member's row first, as whatever acts for them in a
# conversation does: the two wait for each other instead of crossing. Should the database
# still end the change in a deadlock, nothing of it was done: it is done again, the
# caller's access read again first, rather than leaving the person their access.
CHANGE_ATTEMPTS = 3
DEADLOCK = "40P01"


async def retried[T](
    session: AsyncSession,
    principal: Principal,
    access: WorkspaceAccess,
    minimum: Role,
    change: Callable[[WorkspaceAccess], Awaitable[T]],
    *,
    duty: Duty | None = None,
) -> T:
    attempt = 1
    while True:
        try:
            result = await change(access)
            await session.commit()
            return result
        except DBAPIError as error:
            await session.rollback()
            if getattr(error.orig, "sqlstate", None) != DEADLOCK or attempt == CHANGE_ATTEMPTS:
                raise
        attempt += 1
        access = await permissions.require_workspace_access(
            session, principal, access.workspace_id, minimum
        )
        if duty is not None:
            permissions.ensure_duty(access, duty)
