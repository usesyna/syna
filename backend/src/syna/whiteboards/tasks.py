"""Whiteboards: the memory mirror, previews and trash retention."""

import uuid
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import jobs
from syna.db import SessionLocal
from syna.whiteboards import service
from syna.whiteboards.models import Whiteboard


@jobs.task("whiteboards.render_preview")
async def render_preview(whiteboard_id: uuid.UUID | str) -> None:
    async with SessionLocal() as session:
        await service.refresh_preview(session, uuid.UUID(str(whiteboard_id)))
        await session.commit()


@jobs.sweeper("whiteboards.sweep_previews")
async def sweep_previews(session: AsyncSession) -> int:
    """Backfill existing boards and recover previews whose jobs failed."""
    missing = await session.scalars(
        select(Whiteboard.id)
        .where(
            Whiteboard.preview_type.is_(None),
            Whiteboard.trashed_at.is_(None),
            Whiteboard.updated_at < func.now() - timedelta(minutes=5),
            func.jsonb_array_length(Whiteboard.content_json["elements"]) > 0,
        )
        .order_by(Whiteboard.updated_at, Whiteboard.id)
        .limit(100)
    )
    ids = list(missing)
    for whiteboard_id in ids:
        await service.enqueue_preview(session, whiteboard_id)
    return len(ids)


@jobs.task("whiteboards.mirror")
async def mirror(whiteboard_id: uuid.UUID | str) -> None:
    """Copy the text of a whiteboard into the memory when it changed since the last copy."""
    async with SessionLocal() as session:
        await service.refresh_mirror(session, uuid.UUID(str(whiteboard_id)))
        await session.commit()


@jobs.sweeper("whiteboards.sweep_mirrors")
async def sweep_mirrors(session: AsyncSession) -> int:
    """Enqueue again the mirrors that stayed pending: a lost job never loses the text."""
    stale = await service.stale_mirrors(session)
    for whiteboard_id in stale:
        await service.enqueue_mirror(session, whiteboard_id)
    return len(stale)


@jobs.periodic("whiteboards.purge_trash", cron="47 3 * * *")
async def purge_trash() -> None:
    async with SessionLocal() as session:
        await service.purge_expired_trash(session)
        await session.commit()
