"""Search inside messages: full text, filters, and only what the caller can read."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from syna.config import get_settings

from .conftest import Actor, Api, World
from .messaging import add_member, create_channel, open_direct, post


@pytest.fixture
async def peer(api: Api, world: World) -> Actor:
    return await api.join(world.owner, world.acme, "peer@example.com", clearance_rank=10)


@pytest.fixture(autouse=True)
def storage_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path / "blobs")


async def search(actor: Actor, workspace_id: str, q: str, **params) -> list[str]:
    response = await actor.client.get(
        f"/workspaces/{workspace_id}/messages/search", params={"q": q, **params}
    )
    assert response.status_code == 200, response.text
    return [item["body"] for item in response.json()["items"]]


async def test_search_finds_only_messages_of_conversations_the_caller_can_read(
    world: World, peer: Actor
) -> None:
    public = await create_channel(world.editor, world.general, "Launch")
    restricted = await create_channel(world.admin, world.general, "Board", level_rank=20)
    private = await create_channel(world.editor, world.general, "Reorg", is_private=True)
    direct = await open_direct(world.editor, world.acme, peer)
    elsewhere = await create_channel(world.outsider, world.other_general, "Elsewhere")
    await post(world.editor, public, "the budget is public")
    await post(world.admin, restricted, "the budget is restricted")
    await post(world.editor, private, "the budget is private")
    await post(world.editor, direct, "the budget is between us")
    await post(world.outsider, elsewhere, "the budget is elsewhere")

    async def found(actor: Actor, workspace_id: str = world.acme) -> set[str]:
        return {
            body.removeprefix("the budget is ")
            for body in await search(actor, workspace_id, "budget")
        }

    assert await found(world.editor) == {"public", "private", "between us"}
    assert await found(peer) == {"public", "between us"}
    assert await found(world.admin) == {"public", "restricted"}
    assert await found(world.owner) == {"public", "restricted"}
    assert await found(world.viewer) == set()
    assert await found(world.editor, world.other) == {"elsewhere"}
    response = await world.outsider.client.get(
        f"/workspaces/{world.acme}/messages/search", params={"q": "budget"}
    )
    assert response.status_code == 404
    # Asking for a conversation by id does not open it.
    assert await search(world.owner, world.acme, "budget", conversation_id=private["id"]) == []

    await add_member(world.editor, private, peer)
    assert await found(peer) == {"public", "private", "between us"}


async def test_search_matches_words_and_applies_filters(world: World, peer: Actor) -> None:
    launch = await create_channel(world.editor, world.general, "Launch")
    lunch = await create_channel(world.editor, world.general, "Lunch")
    first = await post(world.editor, launch, "Deploy the **billing** service on Monday")
    await post(peer, launch, "the billing dashboard is ready")
    await post(world.editor, lunch, "pizza or sushi?")
    gone = await post(world.editor, launch, "billing secrets")
    await world.editor.client.delete(f"/messages/{gone['id']}")
    edited = await post(world.editor, lunch, "ramen")
    await world.editor.client.patch(f"/messages/{edited['id']}", json={"body": "billing lunch"})
    upload = await peer.client.post(
        f"/conversations/{launch['id']}/attachments",
        files={"file": ("invoice.pdf", b"%PDF", "application/pdf")},
    )
    await post(peer, launch, "billing invoice attached", attachment_ids=[upload.json()["id"]])

    async def found(q: str, **params) -> list[str]:
        return await search(world.editor, world.acme, q, **params)

    assert await found("billing") == [
        "billing invoice attached",
        "billing lunch",
        "the billing dashboard is ready",
        "Deploy the **billing** service on Monday",
    ]
    assert await found("BILLING monday") == ["Deploy the **billing** service on Monday"]
    assert await found('"billing dashboard"') == ["the billing dashboard is ready"]
    assert await found("billing -dashboard -lunch -invoice") == [
        "Deploy the **billing** service on Monday"
    ]
    assert await found("pizza or ramen") == ["pizza or sushi?"]
    assert await found("secrets") == []
    assert await found("nothing-like-this") == []
    assert await found("billing", conversation_id=lunch["id"]) == ["billing lunch"]
    assert await found("billing", author_id=str(peer.id)) == [
        "billing invoice attached",
        "the billing dashboard is ready",
    ]
    assert await found("billing", has_attachment=True) == ["billing invoice attached"]
    assert len(await found("billing", has_attachment=False)) == 3
    sent = datetime.fromisoformat(first["created_at"])
    assert len(await found("billing", after=sent.isoformat())) == 4
    assert await found("billing", before=sent.isoformat()) == []
    tomorrow = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    assert await found("billing", after=tomorrow) == []

    page = await world.editor.client.get(
        f"/workspaces/{world.acme}/messages/search",
        params={"q": "billing", "limit": 3, "offset": 0},
    )
    rest = await search(world.editor, world.acme, "billing", limit=3, offset=3)
    assert (len(page.json()["items"]), page.json()["has_more"]) == (3, True)
    assert rest == ["Deploy the **billing** service on Monday"]
    missing = await world.editor.client.get(f"/workspaces/{world.acme}/messages/search")
    assert missing.status_code == 422
