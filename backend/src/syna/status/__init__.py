"""The status page of the instance admin: ``GET /api/v1/instance/status``.

It reports the workers' heartbeats, the queue depth per task, the failed jobs
(with a retry endpoint), the migration state and the storage usage. Other
domains add their own section through :func:`register_section`, at import of
their ``router.py`` for example::

    status.register_section("embedding_backlog", embedding_backlog)

    async def embedding_backlog(session: AsyncSession) -> dict:
        return {"pending": await session.scalar(...)}

A section is an ``async (session) -> JSON value`` reported under
``sections.<name>``. It must stay cheap and must never reveal workspace
content: the instance admin has no access to it. A section that fails is
reported as ``{"error": ...}`` without breaking the page.
"""

from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

CAPABILITIES = ("instance_status",)

Section = Callable[[AsyncSession], Awaitable[Any]]

_sections: dict[str, Section] = {}


def register_section(name: str, section: Section) -> None:
    _sections[name] = section


def sections() -> dict[str, Section]:
    return dict(sorted(_sections.items()))
