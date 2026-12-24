"""Drafts that follow a person to their devices."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update

from syna.db import SessionLocal
from syna.messaging import drafts
from syna.messaging.models import MessageDraft

from .conftest import Actor, World


def key_of(actor: Actor, conversation: uuid.UUID | None = None) -> str:
    return f"account:{actor.id}:{conversation or uuid.uuid4()}"


async def save(
    actor: Actor, key: str, text: str | None, at: datetime | None = None, expected: int = 204
) -> None:
    response = await actor.client.put(
        "/me/drafts",
        json={
            "key": key,
            "content": None if text is None else {"blocks": [text], "attachments": []},
            "saved_at": (at or datetime.now(UTC)).isoformat(),
        },
    )
    assert response.status_code == expected, response.text


async def kept(actor: Actor) -> dict[str, dict | None]:
    response = await actor.client.get("/me/drafts")
    assert response.is_success, response.text
    return {item["key"]: item["content"] for item in response.json()}


async def test_the_last_draft_written_is_kept(world: World) -> None:
    key = key_of(world.editor)
    now = datetime.now(UTC)
    await save(world.editor, key, "second", now)
    await save(world.editor, key, "first, late to arrive", now - timedelta(minutes=5))
    assert await kept(world.editor) == {key: {"blocks": ["second"], "attachments": []}}
    assert await kept(world.owner) == {}
    # Sent: the key stays, empty, for the other devices.
    await save(world.editor, key, None)
    assert await kept(world.editor) == {key: None}


async def test_a_clock_that_runs_ahead_does_not_win_for_ever(world: World) -> None:
    key = key_of(world.editor)
    await save(world.editor, key, "from the future", datetime.now(UTC) + timedelta(days=9))
    await save(world.editor, key, "now")
    assert await kept(world.editor) == {key: {"blocks": ["now"], "attachments": []}}


async def test_a_draft_is_refused_under_the_key_of_someone_else(world: World) -> None:
    await save(world.editor, key_of(world.owner), "mine", expected=422)
    await save(world.editor, "anything", "mine", expected=422)
    await save(world.editor, key_of(world.editor), "x" * drafts.MAX_BYTES, expected=422)
    assert await kept(world.editor) == {}


async def test_old_drafts_are_forgotten(world: World) -> None:
    old, new = key_of(world.editor), key_of(world.editor)
    await save(world.editor, old, "old")
    await save(world.editor, new, "new")
    async with SessionLocal() as session:
        await session.execute(
            update(MessageDraft)
            .where(MessageDraft.key == old)
            .values(saved_at=datetime.now(UTC) - timedelta(days=31))
        )
        await session.commit()
        assert set(await kept(world.editor)) == {new}
        await drafts.prune(session)
        await session.commit()
        assert set(await session.scalars(select(MessageDraft.key))) == {new}
