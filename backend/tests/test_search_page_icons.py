"""Search hits and suggestions carry the icon of the page they mirror, under the title's rule.

A reader who cannot read a page learns neither its title nor its icon: the icon is
only looked up for pages that readable hits already name.
"""

import json

import pytest

from .conftest import World
from .search_support import FakeEmbeddings, install_embeddings, run_jobs, search
from .test_page_memory import create, settle


@pytest.fixture
def embedder(monkeypatch: pytest.MonkeyPatch) -> FakeEmbeddings:
    return install_embeddings(monkeypatch)


@pytest.fixture
async def pages(world: World, embedder: FakeEmbeddings) -> dict[str, dict]:
    made = {
        "handbook": await create(
            world.owner, world.general, "Falcon handbook", icon="🦅", level_rank=0
        ),
        "payroll": await create(
            world.owner, world.general, "Falcon payroll", icon="💰", level_rank=30
        ),
        "plain": await create(world.owner, world.general, "Falcon notes", level_rank=0),
    }
    for page in made.values():
        await settle(page["id"], [f"{page['title']}: the falcon nests on the tower"])
    await run_jobs()
    return made


def _icons(entries: list[dict]) -> dict[str, str | None]:
    return {entry["page_id"]: entry["icon"] for entry in entries if entry["page_id"]}


async def test_hits_and_suggestions_carry_the_page_icon(world: World, pages: dict) -> None:
    hits = (await search(world.owner.client, "falcon"))["hits"]
    assert _icons(hits) == {
        pages["handbook"]["id"]: "🦅",
        pages["payroll"]["id"]: "💰",
        pages["plain"]["id"]: None,
    }
    response = await world.owner.client.get("/search/suggest", params={"q": "Falcon"})
    assert response.status_code == 200
    assert _icons(response.json()["items"]) == _icons(hits)


async def test_a_reader_without_access_gets_neither_title_nor_icon(
    world: World, pages: dict
) -> None:
    page = await search(world.viewer.client, "falcon")
    assert _icons(page["hits"]) == {pages["handbook"]["id"]: "🦅", pages["plain"]["id"]: None}
    response = await world.viewer.client.get("/search/suggest", params={"q": "Falcon"})
    suggestions = response.json()
    assert _icons(suggestions["items"]) == _icons(page["hits"])
    for body in (page, suggestions):
        text = json.dumps(body, ensure_ascii=False)
        assert "payroll" not in text
        assert "💰" not in text
