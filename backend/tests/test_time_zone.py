"""The device of a person says where they are: others see it before writing to them."""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audit.models import AuditEvent

from .conftest import World


async def test_the_zone_of_a_person_reaches_who_sees_them(world: World, db: AsyncSession) -> None:
    before = await db.scalar(select(func.count()).select_from(AuditEvent))
    saved = await world.editor.client.patch("/auth/me", json={"time_zone": "Asia/Dubai"})
    assert saved.status_code == 200, saved.text
    assert saved.json()["user"]["time_zone"] == "Asia/Dubai"
    # Told by the device, not chosen: nothing in the audit log.
    assert await db.scalar(select(func.count()).select_from(AuditEvent)) == before

    listed = (await world.owner.client.get(f"/workspaces/{world.acme}/presence")).json()
    zones = {entry["user_id"]: entry["time_zone"] for entry in listed}
    assert zones[str(world.editor.id)] == "Asia/Dubai"
    assert zones[str(world.owner.id)] is None

    # Another change leaves it as it is.
    renamed = await world.editor.client.patch("/auth/me", json={"name": "Edda"})
    assert renamed.json()["user"]["time_zone"] == "Asia/Dubai"
    refused = await world.editor.client.patch("/auth/me", json={"time_zone": "Moon/Sea"})
    assert refused.status_code == 422
