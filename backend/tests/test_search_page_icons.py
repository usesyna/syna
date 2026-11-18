"""Search hits and suggestions carry the icon of the page they mirror, under the title's rule.

A reader who cannot read a page learns neither its title nor its icon: the icon is
only looked up for pages that readable hits already name.
"""

import json
import uuid

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.pages.models import Page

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


async def test_an_icon_set_after_the_page_was_raised_is_not_shown(
    world: World, pages: dict, db: AsyncSession
) -> None:
    # Between the read of the hits and the read of the icons: the page is raised above the
    # viewer's clearance and given a new icon, while its hit is still the old one.
    await db.execute(
        update(Page)
        .where(Page.id == uuid.UUID(pages["handbook"]["id"]))
        .values(level_rank=30, icon="🔐")
    )
    await db.commit()
    page = await search(world.viewer.client, "falcon")
    response = await world.viewer.client.get("/search/suggest", params={"q": "Falcon"})
    for entries in (page["hits"], response.json()["items"]):
        icons = _icons(entries)
        assert icons.get(pages["handbook"]["id"]) is None
        assert "🔐" not in json.dumps(entries, ensure_ascii=False)
