"""Checks that stand behind others, each asked by itself.

A search, a public link or an export looks at who reads more than once, so that taking one of
these away shows nothing from outside: each is called here directly, with what it keeps out."""

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.config import get_settings
from syna.exports import service as exports
from syna.home import briefing
from syna.memory.models import MemoryItem
from syna.search import service as search
from syna.sharing import content
from syna.sites import scope
from syna.sites.schemas import SiteSettings
from syna.whiteboards import cards

from .conftest import World
from .database_support import create_database
from .search_support import imported
from .test_sharing import page, upload
from .test_whiteboards import create as create_board


@pytest.fixture(autouse=True)
def _storage(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path / "blobs")


def ids(*made: dict | str) -> set[uuid.UUID]:
    return {uuid.UUID(one if isinstance(one, str) else one["id"]) for one in made}


async def alone(world: World, made: dict) -> dict:
    """The page, now of the owner only."""
    url = f"/pages/{made['id']}/privacy"
    response = await world.owner.client.put(url, json={"mode": "self", "confirm": True})
    assert response.status_code == 200, response.text
    return made


async def fact(world: World, project_id: str, level_rank: int, *evidence: str) -> dict:
    body = {"project_id": project_id, "body": "A fact", "kind": "fact", "level_rank": level_rank}
    body["evidence_ids"] = list(evidence)
    response = await world.owner.client.post("/memory/items", json=body)
    assert response.status_code == 201, response.text
    return response.json()


async def test_only_workspaces_with_something_to_read_are_searched(
    db: AsyncSession, world: World
) -> None:
    opened = await create_database(world.owner, world.general, level_rank=0)
    high = await create_database(world.owner, world.general, level_rank=10)
    secret = await create_database(world.owner, world.secret, level_rank=0)

    seen, unseen = uuid.uuid4(), uuid.uuid4()
    await imported(db, world.general, "Seen", connection_id=seen, level_rank=0)
    await imported(db, world.general, "High", connection_id=unseen, level_rank=10)
    await imported(db, world.secret, "Secret", connection_id=unseen, level_rank=0)

    async def searched(
        workspaces=None, projects=None, database=None, connection=None
    ) -> set[uuid.UUID]:
        found = await search._workspaces(
            db,
            world.viewer.principal,
            [uuid.UUID(one) for one in workspaces] if workspaces else None,
            [uuid.UUID(one) for one in projects] if projects else None,
            uuid.UUID(database["id"]) if database else None,
            connection,
        )
        # Not the personal workspace of the person.
        return {workspace.id for workspace in found} & ids(world.acme, world.other)

    acme = ids(world.acme)
    assert await searched() == acme
    assert await searched(workspaces=[world.acme, world.other]) == acme
    assert await searched(projects=[world.general]) == acme
    assert await searched(projects=[world.secret, world.other_general]) == set()
    assert await searched(database=opened) == acme
    assert await searched(connection=seen) == acme
    assert await searched(connection=unseen) == set()
    for database in (high, secret):
        assert await searched(database=database) == set()


async def test_a_briefing_keeps_only_what_is_read_now(db: AsyncSession, world: World) -> None:
    opened = await page(world.owner, world.general, level_rank=0)
    closed = [
        await page(world.owner, world.general, level_rank=20),
        await page(world.owner, world.secret, level_rank=0),
        await alone(world, await page(world.owner, world.general, level_rank=0)),
    ]
    facts = [
        await fact(world, project, level)
        for project, level in ((world.general, 0), (world.general, 20), (world.secret, 0))
    ]
    # As it is for a moment, before the facts taken from a source follow its level.
    source = await imported(db, world.general, "Source", level_rank=0)
    facts.append(await fact(world, world.general, 0, str(source.id)))
    await db.execute(update(MemoryItem).where(MemoryItem.id == source.id).values(level_rank=20))
    await db.commit()
    keys = {("page", key) for key in ids(opened, *closed)}
    keys |= {("review", key) for key in ids(*facts)}
    readable = await briefing._readable(db, world.editor.principal, keys)
    assert readable == {("page", *ids(opened)), ("review", *ids(facts[0]))}


async def test_a_link_publishes_only_what_is_as_open_as_its_page(
    db: AsyncSession, world: World
) -> None:
    root = await page(world.owner, world.general, "Root", level_rank=0)
    within = {"parent_id": root["id"], "level_rank": 0}
    child = await page(world.owner, world.general, "Child", **within)
    trashed = await page(world.owner, world.general, "Trashed", **within)
    await world.owner.client.delete(f"/pages/{trashed['id']}")
    await page(world.owner, world.general, "High", **within | {"level_rank": 10})
    await alone(world, await page(world.owner, world.general, "Mine", **within))

    async def published(of: dict, project: str = world.general) -> set[uuid.UUID] | None:
        found = await content.publication(
            db,
            page_id=uuid.UUID(of["id"]),
            project_id=uuid.UUID(project),
            ceiling=0,
            include_subpages=True,
        )
        return found and found.page_ids

    assert await published(root) == ids(root, child)
    assert await published(root, world.secret) is None
    assert await published(trashed) is None
    high = await page(world.owner, world.general, "Above", level_rank=10)
    alone_page = await alone(world, await page(world.owner, world.general, "Own", level_rank=0))
    assert await published(high) is None
    assert await published(alone_page) is None


async def test_the_preview_of_a_site_names_only_what_its_reader_reads(
    db: AsyncSession, world: World
) -> None:
    opened = await page(world.owner, world.general, "Open", level_rank=0)
    high = await page(world.owner, world.general, "High", level_rank=10)
    board = await create_board(world.owner, world.general, title="Open board", level_rank=0)
    above = await create_board(world.owner, world.general, title="High board", level_rank=10)
    settings = SiteSettings(title="Site", slug="handbook", level_rank=10)

    async def named(reader) -> set[uuid.UUID]:
        project = uuid.UUID(world.general)
        found = await scope.tree(db, project, settings, principal=reader.principal)
        return set(found.entries)

    assert await named(world.editor) == ids(opened, high, board, above)
    assert await named(world.viewer) == ids(opened, board)
    assert await named(world.outsider) == set()


async def test_the_path_of_a_card_names_only_pages_that_are_read(
    db: AsyncSession, world: World
) -> None:
    opened = await page(world.owner, world.general, "Open", level_rank=0)
    under = await page(world.owner, world.general, "Under", parent_id=opened["id"], level_rank=10)
    secret = await page(world.owner, world.secret, "Secret", level_rank=0)
    mine = await alone(world, await page(world.owner, world.general, "Mine", level_rank=0))
    paths = await cards._paths(db, world.viewer.principal, ids(under, secret, mine))
    assert {start: [step.title for step in path] for start, path in paths.items()} == {
        uuid.UUID(under["id"]): ["Open"]
    }


async def test_an_export_takes_only_the_files_its_requester_reads(
    db: AsyncSession, world: World
) -> None:
    opened = await upload(world.owner, world.general, 0)
    await upload(world.owner, world.general, 20)
    await upload(world.owner, world.secret, 0)
    wanted = SimpleNamespace(
        principal=world.editor.principal,
        workspace=SimpleNamespace(id=uuid.UUID(world.acme)),
        project_id=None,
        items={},
    )
    taken = await exports._attachments(db, wanted)
    assert [file.id for file, _ in taken] == [uuid.UUID(opened)]
