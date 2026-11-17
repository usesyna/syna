"""A tool call answers and writes only while it is still allowed to.

A call is authorised when its request arrives, then runs for a while: it waits
for a room or a lock, assembles a result. Whatever changed meanwhile (the token,
the person's membership, clearance or projects, the level of what was read)
stops it: nothing is written, stored, broadcast or returned.
"""

import dataclasses
import uuid
from collections.abc import Awaitable, Callable

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.models import PersonalAccessToken
from syna.db import SessionLocal
from syna.mcp import tools
from syna.pages.models import Page
from syna.pages.realtime import rooms

from .conftest import Api, World
from .mcp_support import call, connect, ok

SECRET = "Kestrel"


async def _page(api: Api, world: World, level_rank: int = 10) -> dict:
    _, created = await api.token(world.owner)
    async with connect(created["token"]) as client:
        return (
            await ok(
                client,
                "create_page",
                project_id=world.general,
                title=f"{SECRET} plan",
                level_rank=level_rank,
                markdown=f"The {SECRET} plan.",
            )
        ).data["page"]


async def _set(model: type, where: object, **values: object) -> None:
    """Change a row from another transaction, as someone else would meanwhile."""
    async with SessionLocal() as other:
        await other.execute(update(model).where(where).values(**values))
        await other.commit()


def _changes(world: World, page: dict, token_id: str) -> dict[str, Callable[[], Awaitable[None]]]:
    """What can happen to the editor's access while a call of theirs runs."""

    async def suspended() -> None:
        response = await world.owner.client.patch(
            f"/workspaces/{world.acme}/members/{world.editor.id}", json={"status": "suspended"}
        )
        assert response.status_code == 200, response.text

    async def clearance_lowered() -> None:
        response = await world.owner.client.patch(
            f"/workspaces/{world.acme}/members/{world.editor.id}", json={"clearance_rank": 0}
        )
        assert response.status_code == 200, response.text

    async def token_narrowed() -> None:
        await _set(
            PersonalAccessToken,
            PersonalAccessToken.id == uuid.UUID(token_id),
            max_level_rank=0,
        )

    async def page_raised() -> None:
        await _set(Page, Page.id == uuid.UUID(page["id"]), level_rank=30)

    return {
        "suspended": suspended,
        "clearance_lowered": clearance_lowered,
        "token_narrowed": token_narrowed,
        "page_raised": page_raised,
    }


REFUSALS = {
    "suspended": "auth.token_revoked",
    "clearance_lowered": "auth.token_revoked",
    "token_narrowed": "auth.token_revoked",
    "page_raised": "page.not_found",
}


@pytest.mark.parametrize("change", list(REFUSALS))
async def test_a_read_returns_nothing_once_access_changed_while_it_ran(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    """The editor's token reaches all their workspaces: losing Acme leaves it valid, and
    what get_page assembled from Acme must not leave."""
    page = await _page(api, world)
    _, created = await api.token(world.editor)
    spec = tools.TOOLS["get_page"]
    happen = _changes(world, page, created["id"])[change]

    async def then_changed(call, args):
        outcome = await spec.handler(call, args)
        await happen()
        return outcome

    monkeypatch.setitem(tools.TOOLS, "get_page", dataclasses.replace(spec, handler=then_changed))
    async with connect(created["token"]) as client:
        late = await call(client, "get_page", id=page["id"])

    assert late.error["code"] == REFUSALS[change]
    assert SECRET not in late.dump()


@pytest.mark.parametrize("change", list(REFUSALS))
async def test_a_write_waiting_for_its_room_stores_nothing_once_access_changed(
    api: Api, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    """update_page passes its checks, then waits for the page's room: the room stores
    the change in a transaction of its own, so the call is checked again inside it."""
    from syna.pages import service as pages_service

    page = await _page(api, world)
    _, created = await api.token(world.editor)
    happen = _changes(world, page, created["id"])[change]
    lock = pages_service.lock_for_content

    async def changed_meanwhile(*args, **kwargs):
        found = await lock(*args, **kwargs)
        await happen()
        return found

    monkeypatch.setattr(pages_service, "lock_for_content", changed_meanwhile)
    async with connect(created["token"]) as client:
        late = await call(client, "update_page", id=page["id"], markdown="Late", mode="append")

    assert late.error["code"] == REFUSALS[change]
    assert SECRET not in late.dump()
    await rooms.flush(uuid.UUID(page["id"]))
    text, version = (
        await db.execute(
            select(Page.content_text, Page.version).where(Page.id == uuid.UUID(page["id"]))
        )
    ).one()
    assert (text, version) == (f"The {SECRET} plan.", page["version"])
