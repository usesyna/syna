"""Search: indexing, ranking, languages, embeddings, model changes and operations."""

import asyncio
import contextlib
import dataclasses
import itertools
import time
import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import event, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.util import await_only

from syna import cli, llm
from syna.db import SessionLocal, engine
from syna.llm import providers
from syna.llm.models import LlmUsage
from syna.memory import service as memory
from syna.memory.models import FactOrigin, MemoryItem
from syna.search import indexing
from syna.search import service as search_service
from syna.search import tasks as search_tasks
from syna.search.models import EmbeddingState, IndexedItem, MemoryChunk
from syna.search.router import search_index_section
from syna.search.text import CHUNK_OVERLAP, CHUNK_SIZE, chunk_text, snippet

from .conftest import Api, World, wait_until_blocked
from .database_support import create_database, create_row
from .search_support import (
    FakeEmbeddings,
    imported,
    install_embeddings,
    note,
    run_jobs,
    search,
    snippet_text,
    titles,
)
from .test_database_memory import sync_marked


@pytest.fixture
def embedder(monkeypatch: pytest.MonkeyPatch) -> FakeEmbeddings:
    return install_embeddings(monkeypatch)


async def chunks_of(db: AsyncSession, item_id: uuid.UUID) -> list[MemoryChunk]:
    return list(
        await db.scalars(
            select(MemoryChunk)
            .where(MemoryChunk.item_id == item_id)
            .order_by(MemoryChunk.ordinal)
            .execution_options(populate_existing=True)
        )
    )


async def entry_of(db: AsyncSession, item_id: uuid.UUID) -> IndexedItem:
    return await db.scalar(
        select(IndexedItem)
        .where(IndexedItem.item_id == item_id)
        .execution_options(populate_existing=True)
    )


# --- Chunks and snippets ----------------------------------------------------


def test_long_text_is_cut_at_boundaries_with_overlap() -> None:
    paragraphs = [f"Paragraph {i} " + "word " * 60 for i in range(40)]
    body = "\n\n".join(paragraphs)

    chunks = chunk_text(body)

    assert len(chunks) > 5
    assert all(len(chunk) <= CHUNK_SIZE for chunk in chunks)
    # Every word of the body is in some chunk, and consecutive chunks share text.
    assert all(any(f"Paragraph {i} " in chunk for chunk in chunks) for i in range(40))
    for previous, following in itertools.pairwise(chunks):
        assert following[: CHUNK_OVERLAP // 4] in previous
    assert chunk_text("") == [""]


def test_snippet_is_plain_text_around_the_first_match() -> None:
    body = "x " * 400 + "<b>Budget</b> for <script>alert(1)</script> the budgets " + "y " * 400

    parts = snippet(body, ["budget"])

    assert [part.text for part in parts if part.match] == ["Budget", "budgets"]
    text_of = "".join(part.text for part in parts)
    assert "<script>alert(1)</script>" in text_of
    assert text_of.startswith("…")
    assert text_of.endswith("…")


# --- Full text --------------------------------------------------------------


async def test_items_are_found_by_full_text_as_soon_as_committed(
    db: AsyncSession, world: World
) -> None:
    item = await note(db, world.editor, world.general, "Release checklist", "Tag the build")

    page = await search(world.editor.client, "checklist")

    assert titles(page) == ["Release checklist"]
    [hit] = page["hits"]
    assert (hit["item_id"], hit["kind"], hit["project_id"]) == (
        str(item.id),
        "source",
        world.general,
    )
    assert (hit["workspace_name"], hit["project_name"], hit["source_type"]) == (
        "Acme",
        "General",
        "manual",
    )
    # No model key at all: words only, and the response says so.
    assert (page["mode"], page["notice"]) == ("text", "no_model")
    assert (await entry_of(db, item.id)).embedding_state is EmbeddingState.NOT_CONFIGURED


async def test_an_edit_rebuilds_only_the_chunks_that_changed(
    db: AsyncSession, world: World
) -> None:
    body = "\n\n".join(f"Section {i}. " + "filler " * 150 for i in range(4))
    item = await note(db, world.editor, world.general, "Handbook", body + "\n\nOld closing words")
    before = await chunks_of(db, item.id)

    await memory.update_item(db, world.editor.principal, item.id, {"body": body + "\n\nZebra"})
    await db.commit()

    after = await chunks_of(db, item.id)
    assert before[0].id == after[0].id
    assert before[-1].id != after[-1].id
    assert titles(await search(world.editor.client, "zebra")) == ["Handbook"]
    assert titles(await search(world.editor.client, "closing")) == []

    # The same content again changes nothing.
    await memory.update_item(db, world.editor.principal, item.id, {"title": "Handbook"})
    await db.commit()
    assert [chunk.id for chunk in await chunks_of(db, item.id)] == [chunk.id for chunk in after]


async def test_a_word_deep_in_a_long_item_finds_it_with_that_passage(
    db: AsyncSession, world: World
) -> None:
    body = "Introduction. " + "filler " * 800 + " The quokka appears here. " + "filler " * 100
    await note(db, world.editor, world.general, "Field notes", body)

    [hit] = (await search(world.editor.client, "quokka"))["hits"]

    assert "quokka" in snippet_text(hit)
    assert [part["text"] for part in hit["snippet"] if part["match"]] == ["quokka"]
    # The title is part of every chunk.
    assert titles(await search(world.editor.client, "field quokka")) == ["Field notes"]


async def test_trash_hides_at_once_restore_brings_back_purge_removes_chunks(
    db: AsyncSession, world: World
) -> None:
    item = await note(db, world.editor, world.general, "Ephemeral plan", "Short lived")

    await memory.trash_item(db, world.editor.principal, item.id)
    await db.commit()
    assert titles(await search(world.editor.client, "ephemeral")) == []
    # The chunks are still there: the query itself leaves trashed items out.
    assert await chunks_of(db, item.id)

    await memory.restore_item(db, world.editor.principal, item.id)
    await db.commit()
    assert titles(await search(world.editor.client, "ephemeral")) == ["Ephemeral plan"]

    await memory.purge_item(db, item.id)
    await db.commit()
    assert await chunks_of(db, item.id) == []
    assert await entry_of(db, item.id) is None


async def test_the_sweeper_repairs_what_the_events_missed(db: AsyncSession, world: World) -> None:
    item = await note(db, world.editor, world.general, "Original title", "Body")
    # A bulk update that bypasses the memory service and its events.
    await db.execute(
        update(MemoryItem)
        .where(MemoryItem.id == item.id)
        .values(title="Rewritten title", content_hash="changed")
    )
    await db.execute(text("DELETE FROM memory_chunks"))
    await db.commit()
    assert titles(await search(world.editor.client, "rewritten")) == []

    assert await indexing.sweep(db) >= 1
    await db.commit()

    assert titles(await search(world.editor.client, "rewritten")) == ["Rewritten title"]
    stored = await db.scalar(
        select(MemoryItem).where(MemoryItem.id == item.id).execution_options(populate_existing=True)
    )
    assert (await entry_of(db, item.id)).content_hash == indexing.source_hash(stored)


async def test_labels_set_by_a_rule_reach_the_index_at_once(db: AsyncSession, world: World) -> None:
    item = await note(db, world.editor, world.general, "Call with Dana", "About the renewal")
    assert titles(await search(world.editor.client, "escalation")) == []

    await memory.set_labels(db, item.id, add=["escalation"])
    await db.commit()

    assert titles(await search(world.editor.client, "escalation")) == ["Call with Dana"]
    stored = await db.scalar(
        select(MemoryItem).where(MemoryItem.id == item.id).execution_options(populate_existing=True)
    )
    assert (await entry_of(db, item.id)).content_hash == indexing.source_hash(stored)
    # The sweeper computes the same hash: nothing left to repair.
    assert await indexing.index_stale(db, workspace_id=item.workspace_id, limit=10) == 0
    await db.rollback()


async def test_a_failing_indexer_never_fails_the_change(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    async def broken(session, item_id):
        await session.execute(text("SELECT 1 / 0"))

    monkeypatch.setattr(indexing, "index_item", broken)
    item = await note(db, world.editor, world.general, "Still saved", "Body")
    monkeypatch.undo()

    assert await db.scalar(select(MemoryItem.title).where(MemoryItem.id == item.id))
    assert titles(await search(world.editor.client, "saved")) == []
    await indexing.sweep(db)
    await db.commit()
    assert titles(await search(world.editor.client, "saved")) == ["Still saved"]


# --- Ranking and languages --------------------------------------------------


async def test_an_exact_title_beats_a_passing_mention(db: AsyncSession, world: World) -> None:
    await note(
        db,
        world.editor,
        world.general,
        "Weekly sync",
        "We talked about many things, the onboarding guide among them, and lunch.",
    )
    await note(db, world.editor, world.general, "Onboarding guide", "Welcome to the team.")
    await note(db, world.editor, world.general, "Guide to onboarding new hires", "Steps.")

    page = await search(world.editor.client, "onboarding guide")

    assert titles(page)[0] == "Onboarding guide"
    assert titles(page)[-1] == "Weekly sync"


async def test_italian_and_english_words_match_across_accents_and_forms(
    db: AsyncSession, world: World
) -> None:
    await note(db, world.editor, world.general, "Città metropolitana", "Le attività del comune")
    await note(db, world.editor, world.general, "Contratti di fornitura", "Rinnovo annuale")
    await note(db, world.editor, world.general, "Deployment runbook", "Rollback steps")

    assert titles(await search(world.editor.client, "citta")) == ["Città metropolitana"]
    assert titles(await search(world.editor.client, "attivita")) == ["Città metropolitana"]
    assert titles(await search(world.editor.client, "CITTÀ")) == ["Città metropolitana"]
    assert titles(await search(world.editor.client, "contratto")) == ["Contratti di fornitura"]
    assert titles(await search(world.editor.client, "deploy")) == ["Deployment runbook"]
    assert titles(await search(world.editor.client, "runbook -rollback")) == []
    [hit] = (await search(world.editor.client, "attivita"))["hits"]
    assert [part["text"] for part in hit["snippet"] if part["match"]] == ["attività"]


async def test_pages_of_results_are_stable_and_complete(db: AsyncSession, world: World) -> None:
    for i in range(23):
        await note(db, world.editor, world.general, f"Pelican report {i:02d}", "pelican " * (i + 1))

    seen: list[str] = []
    cursor = None
    pages = 0
    while True:
        params = {"limit": 10, **({"cursor": cursor} if cursor else {})}
        page = await search(world.editor.client, "pelican", **params)
        again = await search(world.editor.client, "pelican", **params)
        assert page["hits"] == again["hits"]
        seen += [hit["item_id"] for hit in page["hits"]]
        pages += 1
        cursor = page["next_cursor"]
        if cursor is None:
            break

    assert (pages, len(seen), len(set(seen))) == (3, 23, 23)
    assert page["facets"]["kinds"] == [{"value": "source", "count": 23, "label": None}]
    other = await world.editor.client.get("/search", params={"q": "heron", "cursor": cursor or ""})
    assert other.status_code == 200
    mismatch = await world.editor.client.get(
        "/search", params={"q": "heron", "cursor": page_cursor(seen)}
    )
    assert mismatch.status_code == 422


def test_cursors_issued_before_the_database_filter_still_match() -> None:
    legacy = (
        "SearchFilters("
        + ", ".join(
            f"{f.name}={getattr(search_service.SearchFilters(), f.name)!r}"
            for f in dataclasses.fields(search_service.SearchFilters)
            if f.name != "database_id"
        )
        + ")"
    )
    assert search_service._filters_part(search_service.SearchFilters()) == legacy
    with_database = search_service.SearchFilters(database_id=uuid.uuid4())
    assert search_service._filters_part(with_database) != legacy
    assert str(with_database.database_id) in search_service._filters_part(with_database)


def page_cursor(_: list[str]) -> str:
    """A cursor of another query."""
    return search_service._encode_cursor(10, "0" * 16)


async def test_filters_narrow_the_results(db: AsyncSession, world: World) -> None:
    connection = uuid.uuid4()
    await imported(
        db, world.general, "Heron issue", "heron", connection_id=connection, level_rank=0
    )
    await imported(db, world.general, "Heron ticket", "heron", source_type="jira", level_rank=0)
    manual = await note(db, world.editor, world.general, "Heron note", "heron")
    fact = await memory.create_fact(
        db, world.editor.principal, body="Herons nest in spring", evidence_ids=[manual.id]
    )
    await db.commit()
    await note(db, world.owner, world.secret, "Heron secret", "heron")

    async def found(**params) -> set[str]:
        return set(titles(await search(world.owner.client, "heron", **params)))

    assert await found(source_type="jira") == {"Heron ticket"}
    assert await found(connection_id=str(connection)) == {"Heron issue"}
    assert await found(project_id=world.secret) == {"Heron secret"}
    assert await found(kind="fact") == {None}
    assert await found(author="EDITOR") == {"Heron note", None}
    assert await found(verified="true") == set()
    await memory.set_verified(db, world.editor.principal, fact.id, True)
    await db.commit()
    assert await found(verified="true") == {None}
    assert await found(since="2999-01-01T00:00:00Z") == set()
    assert len(await found(until="2999-01-01T00:00:00Z")) == 5


# --- Embeddings -------------------------------------------------------------


async def test_meaning_is_found_once_the_worker_has_embedded(
    db: AsyncSession, world: World, embedder: FakeEmbeddings
) -> None:
    item = await note(db, world.editor, world.general, "Car maintenance", "Change the oil yearly")
    assert (await entry_of(db, item.id)).embedding_state is EmbeddingState.PENDING

    before = await search(world.editor.client, "automobile")
    assert (before["mode"], before["notice"], titles(before)) == ("hybrid", None, [])

    await run_jobs()

    assert (await entry_of(db, item.id)).embedding_state is EmbeddingState.EMBEDDED
    [chunk] = await chunks_of(db, item.id)
    assert (chunk.embedding_model, chunk.embedding_dimensions) == ("text-embedding-3-small", 1536)
    assert embedder.inputs == ["automobile", "Car maintenance\n\nChange the oil yearly"]
    after = await search(world.editor.client, "automobile")
    assert titles(after) == ["Car maintenance"]
    # A semantic hit has a snippet without highlights.
    assert not any(part["match"] for part in after["hits"][0]["snippet"])
    usage = dict((await db.execute(select(LlmUsage.feature, LlmUsage.workspace_id))).all())
    assert usage.keys() == {"search.index", "search.query"}
    assert str(usage["search.index"]) == world.acme
    # Searching one workspace bills the query to it.
    await search(world.editor.client, "automobile", path=f"/workspaces/{world.acme}/search")
    rows = await db.scalars(
        select(LlmUsage.workspace_id)
        .where(LlmUsage.feature == "search.query")
        .order_by(LlmUsage.created_at.desc())
    )
    assert str(rows.first()) == world.acme


@pytest.mark.parametrize("kind", ["workspace", "project"])
async def test_embeddings_wait_for_restore(
    db: AsyncSession, world: World, embedder: FakeEmbeddings, kind: str
) -> None:
    item = await note(db, world.owner, world.general, "Confidential title", "private chunks")
    chunks = await chunks_of(db, item.id)
    target, name = (world.acme, "Acme") if kind == "workspace" else (world.general, "General")
    path = f"/trash/{kind}/{target}"
    assert (await world.owner.client.post(path, json={"name": name})).is_success
    section = await search_index_section(db)
    assert (section["pending"], section["oldest_pending_at"]) == (0, None)
    assert not await indexing._embed_request(uuid.UUID(world.acme), chunks, "test", 1536)
    await run_jobs()
    assert embedder.inputs == []
    assert (await entry_of(db, item.id)).embedding_state == EmbeddingState.PENDING
    assert (await world.owner.client.post(path + "/restore")).is_success
    await run_jobs()
    # Restore requeues the deferred job; a retry of the original may also send it once.
    assert set(embedder.inputs) == {"Confidential title\n\nprivate chunks"}


@pytest.mark.parametrize("kind", ["page", "note"])
async def test_trashed_item_leaves_the_embedding_backlog_until_restored(
    db: AsyncSession, world: World, embedder: FakeEmbeddings, kind: str
) -> None:
    client = world.owner.client
    if kind == "page":
        created = await client.post(f"/projects/{world.general}/pages", json={"title": "Kestrel"})
        assert created.status_code == 201, created.text
        page_id = created.json()["id"]
        path = f"/pages/{page_id}"
        item_id = await db.scalar(select(MemoryItem.id).where(MemoryItem.external_id == page_id))
        assert item_id is not None
    else:
        item = await note(db, world.owner, world.general, "Kestrel")
        item_id = item.id
        path = f"/memory/items/{item_id}"

    async def assert_backlog(pending: int, oldest: str | None) -> None:
        instance = await client.get("/instance/status")
        assert instance.status_code == 200, instance.text
        section = instance.json()["sections"]["search_index"]
        assert (section["pending"], section["oldest_pending_at"]) == (pending, oldest)
        workspace = await client.get(f"/workspaces/{world.acme}/search/status")
        assert workspace.status_code == 200, workspace.text
        assert workspace.json()["pending"] == pending

    entry = await entry_of(db, item_id)
    assert entry.embedding_state is EmbeddingState.PENDING
    requested_at = entry.embedding_requested_at.isoformat()
    await assert_backlog(1, requested_at)

    assert (await client.delete(path)).status_code == 204
    await assert_backlog(0, None)
    active = await note(db, world.owner, world.general, "Falcon")
    active_entry = await entry_of(db, active.id)
    await assert_backlog(1, active_entry.embedding_requested_at.isoformat())
    await run_jobs()
    assert embedder.inputs == ["Falcon"]
    assert (await entry_of(db, item_id)).embedding_state is EmbeddingState.PENDING
    await assert_backlog(0, None)

    assert (await client.post(f"{path}/restore")).is_success
    await assert_backlog(1, requested_at)
    await run_jobs()
    assert embedder.inputs == ["Falcon", "Kestrel"]
    assert (await entry_of(db, item_id)).embedding_state is EmbeddingState.EMBEDDED
    await assert_backlog(0, None)


async def test_content_above_the_ceiling_is_never_sent(
    db: AsyncSession, world: World, embedder: FakeEmbeddings
) -> None:
    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"external_processing_max_rank": 10}
    )
    assert response.status_code == 200
    low = await note(db, world.owner, world.general, "Car pool", "carpool rota", level_rank=10)
    high = await note(
        db, world.owner, world.general, "Car merger", "zanzibar acquisition", level_rank=20
    )

    await run_jobs()

    assert embedder.sent("carpool rota")
    assert not embedder.sent("zanzibar")
    assert not embedder.sent("Car merger")
    assert (await entry_of(db, high.id)).embedding_state is EmbeddingState.ABOVE_CEILING
    # Found by its words, not by its meaning.
    assert titles(await search(world.owner.client, "zanzibar")) == ["Car merger"]
    assert titles(await search(world.owner.client, "automobile")) == ["Car pool"]

    # Raised above the ceiling: its vectors go, and nothing more is sent.
    await memory.raise_level(db, world.owner.principal, low.id, 30)
    await db.commit()
    assert (await entry_of(db, low.id)).embedding_state is EmbeddingState.ABOVE_CEILING
    assert [chunk.embedding for chunk in await chunks_of(db, low.id)] == [None]
    assert titles(await search(world.owner.client, "automobile")) == []

    # Lowered within it again: embedded again by the worker.
    await memory.lower_level(db, world.owner.principal, high.id, 10)
    await db.commit()
    await run_jobs()
    assert embedder.sent("zanzibar")
    assert titles(await search(world.owner.client, "automobile")) == ["Car merger"]

    # The retrieval for grounding keeps only what may be sent to a provider.
    passages = await search_service.retrieve(db, world.owner.principal, "car")
    assert {passage.title for passage in passages} == {"Car merger"}
    everything = await search_service.retrieve(
        db, world.owner.principal, "car", within_ceiling=False
    )
    assert {passage.title for passage in everything} == {"Car merger", "Car pool"}


PARAGRAPHS = "\n\n".join(
    f"Paragraph {word}: " + f"{word} " * 150 for word in ("alpha", "bravo", "charlie")
)


@pytest.mark.parametrize("change", ["raise", "trash", "ceiling"])
@pytest.mark.parametrize("in_flight", ["another_item", "its_first_part"])
async def test_nothing_more_of_an_item_is_sent_once_it_may_no_longer_be(
    db: AsyncSession,
    world: World,
    embedder: FakeEmbeddings,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
    in_flight: str,
) -> None:
    """A change committed while the job embeds stops what the job has not sent yet."""
    monkeypatch.setattr(providers, "EMBEDDING_BATCH_SIZE", 1)
    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"external_processing_max_rank": 10}
    )
    assert response.status_code == 200
    await note(db, world.owner, world.general, "Kestrel", "kestrel sighting", level_rank=10)
    item = await note(db, world.owner, world.general, "Plan", PARAGRAPHS, level_rank=10)
    assert len(await chunks_of(db, item.id)) == 4

    async def apply() -> None:
        if change == "raise":
            await memory.raise_level(db, world.owner.principal, item.id, 30)
        elif change == "trash":
            await memory.trash_item(db, world.owner.principal, item.id)
        else:
            response = await world.owner.client.patch(
                f"/workspaces/{world.acme}/settings", json={"external_processing_max_rank": 0}
            )
            assert response.status_code == 200
        await db.commit()

    # The job selected both items; one request is at the provider when the change comes.
    embedder.hold(at=1 if in_flight == "another_item" else 2)
    job = asyncio.create_task(indexing.embed_pending(uuid.UUID(world.acme)))
    await embedder.held.wait()
    assert embedder.sent("alpha") is (in_flight == "its_first_part")
    changing = asyncio.create_task(apply())
    await wait_until_blocked(changing)
    # A change to what is in flight waits for the provider's answer.
    assert changing.done() is (in_flight == "another_item" and change != "ceiling")
    embedder.release()
    await changing
    await job

    assert not embedder.sent("bravo")
    assert not embedder.sent("charlie")
    assert embedder.sent("alpha") is (in_flight == "its_first_part")
    assert all(chunk.embedding is None for chunk in await chunks_of(db, item.id))


async def test_a_raise_holding_a_source_wins_over_a_request_holding_its_fact(
    db: AsyncSession,
    world: World,
    embedder: FakeEmbeddings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The raise never fails on the job's locks; the request comes back and sends none of it."""
    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"external_processing_max_rank": 10}
    )
    assert response.status_code == 200
    await note(db, world.owner, world.general, "Kestrel", "kestrel sighting", level_rank=10)
    source = await note(db, world.owner, world.general, "Merger", "zanzibar talks", level_rank=10)
    # Rows are locked in id order: the cycle needs a fact that comes before its source.
    facts = []
    while not facts or facts[-1].id > source.id:
        assert len(facts) < 40
        facts.append(
            await memory.create_fact(
                db,
                None,
                body="Zanzibar is the target",
                evidence_ids=[source.id],
                origin=FactOrigin.AUTO,
            )
        )
        await db.commit()
    derived_facts = memory._derived_facts
    paused, resume = asyncio.Event(), asyncio.Event()

    async def wait_before_locking_the_facts(session: AsyncSession, source_ids) -> list:
        if source.id in source_ids and not paused.is_set():
            paused.set()
            await resume.wait()
        return await derived_facts(session, source_ids)

    monkeypatch.setattr(memory, "_derived_facts", wait_before_locking_the_facts)

    async def raise_source() -> None:
        await memory.raise_level(db, world.owner.principal, source.id, 20)
        await db.commit()

    # The raise holds the source; the job's request locks the fact, then needs the source.
    raising = asyncio.create_task(raise_source())
    await paused.wait()
    job = asyncio.create_task(indexing._embed_batch(uuid.UUID(world.acme)))
    await wait_until_blocked(job)
    # The raise now locks the facts.
    resume.set()
    await raising
    assert await job is True

    levels = await db.scalars(
        select(MemoryItem.level_rank)
        .where(MemoryItem.id.in_([source.id, *(fact.id for fact in facts)]))
        .execution_options(populate_existing=True)
    )
    assert set(levels) == {20}
    await indexing.embed_pending(uuid.UUID(world.acme))
    assert embedder.sent("kestrel sighting")
    assert not embedder.sent("anzibar")
    for item_id in [source.id, *(fact.id for fact in facts)]:
        assert (await entry_of(db, item_id)).embedding_state is EmbeddingState.ABOVE_CEILING


async def _hold_entry(item_id: uuid.UUID) -> AsyncSession:
    """A session holding the index entry of an item, as a change of that item does."""
    holder = SessionLocal()
    await holder.execute(
        select(IndexedItem.id).where(IndexedItem.item_id == item_id).with_for_update()
    )
    return holder


async def test_the_clean_up_above_the_ceiling_never_waits_for_an_entry_a_change_holds(
    db: AsyncSession, world: World, embedder: FakeEmbeddings
) -> None:
    held = await note(db, world.owner, world.general, "Merger", "zanzibar talks", level_rank=20)
    free = await note(db, world.owner, world.general, "Salaries", "the new bands", level_rank=20)
    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"external_processing_max_rank": 10}
    )
    assert response.status_code == 200
    holder = await _hold_entry(held.id)
    try:
        assert await asyncio.wait_for(indexing._embed_batch(uuid.UUID(world.acme)), 5) is True
        assert (await entry_of(db, free.id)).embedding_state is EmbeddingState.ABOVE_CEILING
        assert (await entry_of(db, held.id)).embedding_state is EmbeddingState.PENDING
    finally:
        await holder.rollback()
        await holder.close()

    await indexing.embed_pending(uuid.UUID(world.acme))
    assert (await entry_of(db, held.id)).embedding_state is EmbeddingState.ABOVE_CEILING
    assert embedder.requests == 0


@pytest.mark.parametrize("status", [401, 503])
async def test_a_provider_failure_never_waits_for_an_entry_a_change_holds(
    db: AsyncSession, world: World, embedder: FakeEmbeddings, status: int
) -> None:
    """A rejected key or an outage: the entry a change holds is left to that change."""
    held = await note(db, world.owner, world.general, "Merger", "zanzibar talks")
    free = await note(db, world.owner, world.general, "Salaries", "the new bands")
    embedder.status = status
    holder = await _hold_entry(held.id)
    try:
        with contextlib.suppress(llm.ProviderError):
            await asyncio.wait_for(indexing._embed_batch(uuid.UUID(world.acme)), 5)
        recorded, left = await entry_of(db, free.id), await entry_of(db, held.id)
        assert recorded.embedding_attempts == 1
        assert (recorded.embedding_state is EmbeddingState.FAILED) == (status == 401)
        assert (left.embedding_state, left.embedding_attempts) == (EmbeddingState.PENDING, 0)
    finally:
        await holder.rollback()
        await holder.close()


@contextlib.contextmanager
def _paused_after(*fragments: str) -> Iterator[tuple[asyncio.Event, asyncio.Event]]:
    """Hold the session that ran the first statement made of these fragments, until resumed."""
    reached, resume = asyncio.Event(), asyncio.Event()

    def hold(conn, cursor, statement, parameters, context, executemany) -> None:
        if not reached.is_set() and all(fragment in statement for fragment in fragments):
            reached.set()
            await_only(resume.wait())

    event.listen(engine.sync_engine, "after_cursor_execute", hold)
    try:
        yield reached, resume
    finally:
        resume.set()
        event.remove(engine.sync_engine, "after_cursor_execute", hold)


async def test_a_purge_never_ends_in_a_deadlock_with_the_job_writing_the_vectors(
    db: AsyncSession, world: World, embedder: FakeEmbeddings
) -> None:
    """A purge deletes the chunks of an item, then its entry; the job holds the entry while
    it writes the vectors, and leaves the chunks a purge holds instead of waiting for them."""
    gone = await note(db, world.owner, world.general, "Merger", "zanzibar talks")
    kept = await note(db, world.owner, world.general, "Salaries", "the new bands")

    async def purge() -> None:
        await memory.purge_item(db, gone.id)
        await db.commit()

    # The provider has answered and the job has locked the entries it is about to write.
    with _paused_after("FROM search_indexed_items", "SKIP LOCKED") as (locked, resume):
        job = asyncio.create_task(indexing._embed_batch(uuid.UUID(world.acme)))
        await asyncio.wait_for(locked.wait(), 5)
        # The purge deletes the item and its chunks, then waits for the entry.
        purging = asyncio.create_task(purge())
        await wait_until_blocked(purging)
        waited = not purging.done()
        resume.set()
        outcome = await asyncio.gather(job, purging, return_exceptions=True)

    assert waited
    assert outcome == [True, None]
    assert await chunks_of(db, gone.id) == []
    assert await entry_of(db, gone.id) is None
    assert (await entry_of(db, kept.id)).embedding_state is EmbeddingState.EMBEDDED
    assert all(chunk.embedding is not None for chunk in await chunks_of(db, kept.id))


async def _edited_after_embedding(db: AsyncSession, world: World, *titles: str) -> list:
    """Embedded items, then edited: they wait to be embedded again, and the chunks the edit
    left alone kept their vector."""
    made = [
        await note(db, world.owner, world.general, title, PARAGRAPHS, level_rank=10)
        for title in titles
    ]
    await indexing.embed_pending(uuid.UUID(world.acme))
    for item in made:
        await memory.update_item(
            db, world.owner.principal, item.id, {"body": PARAGRAPHS + "\n\nClosing words"}
        )
        await db.commit()
        assert (await entry_of(db, item.id)).embedding_state is EmbeddingState.PENDING
        assert any(chunk.embedding is not None for chunk in await chunks_of(db, item.id))
    return made


async def _stop_sending(world: World, monkeypatch: pytest.MonkeyPatch, how: str) -> None:
    """What waits for the job may no longer be sent: the ceiling was lowered below it, or
    the gateway refuses the request."""
    if how == "ceiling":
        response = await world.owner.client.patch(
            f"/workspaces/{world.acme}/settings", json={"external_processing_max_rank": 0}
        )
        assert response.status_code == 200
        return

    async def refuse(*args: object, **kwargs: object) -> None:
        raise llm.CeilingExceeded("Above the ceiling")

    monkeypatch.setattr(llm, "embed", refuse)


async def _state_and_vectors(db: AsyncSession, item_id: uuid.UUID) -> tuple[EmbeddingState, bool]:
    """The embedding state of an item and whether any of its chunks has a vector."""
    chunks = await chunks_of(db, item_id)
    entry = await entry_of(db, item_id)
    return entry.embedding_state, any(chunk.embedding is not None for chunk in chunks)


@pytest.mark.parametrize("how", ["ceiling", "refusal"])
async def test_a_purge_never_ends_in_a_deadlock_with_the_job_dropping_the_vectors(
    db: AsyncSession,
    world: World,
    embedder: FakeEmbeddings,
    monkeypatch: pytest.MonkeyPatch,
    how: str,
) -> None:
    """The job holds the entries of what may no longer be sent while it drops their
    vectors: the chunks a purge holds are left to the next batch, with their entry."""
    gone, kept = await _edited_after_embedding(db, world, "Merger", "Salaries")
    await _stop_sending(world, monkeypatch, how)

    async def purge() -> None:
        await memory.purge_item(db, gone.id)
        await db.commit()

    # The job has locked the entries of the items it takes out of the provider's reach.
    with _paused_after("FROM search_indexed_items", "SKIP LOCKED") as (locked, resume):
        job = asyncio.create_task(indexing._embed_batch(uuid.UUID(world.acme)))
        await asyncio.wait_for(locked.wait(), 5)
        # The purge deletes the item and its chunks, then waits for the entry.
        purging = asyncio.create_task(purge())
        await wait_until_blocked(purging)
        waited = not purging.done()
        resume.set()
        outcome = await asyncio.gather(job, purging, return_exceptions=True)

    assert waited
    assert outcome == [True, None]
    assert await entry_of(db, gone.id) is None
    assert await _state_and_vectors(db, kept.id) == (EmbeddingState.ABOVE_CEILING, False)


@pytest.mark.parametrize("how", ["ceiling", "refusal"])
async def test_nothing_is_marked_above_the_ceiling_while_its_vectors_remain(
    db: AsyncSession,
    world: World,
    embedder: FakeEmbeddings,
    monkeypatch: pytest.MonkeyPatch,
    how: str,
) -> None:
    """Vectors a change holds are never waited for, and their item stays pending until
    they are dropped: the mark never comes first."""
    held, free = await _edited_after_embedding(db, world, "Merger", "Salaries")
    await _stop_sending(world, monkeypatch, how)
    holder = SessionLocal()
    await holder.execute(
        select(MemoryChunk.id)
        .where(MemoryChunk.item_id == held.id, MemoryChunk.embedding_model.is_not(None))
        .with_for_update()
    )
    try:
        assert await asyncio.wait_for(indexing._embed_batch(uuid.UUID(world.acme)), 5) is True
        assert await _state_and_vectors(db, free.id) == (EmbeddingState.ABOVE_CEILING, False)
        assert await _state_and_vectors(db, held.id) == (EmbeddingState.PENDING, True)
    finally:
        await holder.rollback()
        await holder.close()

    assert await indexing._embed_batch(uuid.UUID(world.acme)) is True
    assert await _state_and_vectors(db, held.id) == (EmbeddingState.ABOVE_CEILING, False)


async def _embedded_then_above_the_ceiling(db: AsyncSession, world: World, *titles: str) -> list:
    """Embedded items the ceiling was then lowered below; the job that follows has not run."""
    made = [
        await note(db, world.owner, world.general, title, "zanzibar talks", level_rank=10)
        for title in titles
    ]
    await indexing.embed_pending(uuid.UUID(world.acme))
    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"external_processing_max_rank": 0}
    )
    assert response.status_code == 200
    return made


async def test_a_lowered_ceiling_never_ends_in_a_deadlock_with_a_change_of_an_item(
    db: AsyncSession, world: World, embedder: FakeEmbeddings
) -> None:
    """A change holds its item and its entry, then takes the chunks: the reconciliation
    leaves that item alone instead of holding its chunks and waiting for its entry."""
    changed, other = await _embedded_then_above_the_ceiling(db, world, "Merger", "Salaries")

    async def change() -> None:
        async with SessionLocal() as session:
            await memory.raise_level(session, world.owner.principal, changed.id, 20)
            await session.commit()

    async def reconcile() -> bool:
        async with SessionLocal() as session:
            left = await indexing.reconcile_embeddings(session, uuid.UUID(world.acme))
            await session.commit()
        return left

    # The change has locked the item and its entry.
    with _paused_after("FROM search_indexed_items", "FOR UPDATE") as (locked, resume):
        changing = asyncio.create_task(change())
        await asyncio.wait_for(locked.wait(), 5)
        reconciling = asyncio.create_task(reconcile())
        await wait_until_blocked(reconciling)
        resume.set()
        outcome = await asyncio.gather(changing, reconciling, return_exceptions=True)

    # The item was left to its change, and the reconciliation said so.
    assert outcome == [None, True]
    for item in (changed, other):
        assert await _state_and_vectors(db, item.id) == (EmbeddingState.ABOVE_CEILING, False)


async def test_the_job_of_a_lowered_ceiling_ends_once_no_vector_above_it_is_left(
    db: AsyncSession, world: World, embedder: FakeEmbeddings
) -> None:
    """An item a change holds is never waited for, nor marked before its vectors are
    dropped: the job comes back to it, and ends only when it is done."""
    held, free = await _embedded_then_above_the_ceiling(db, world, "Merger", "Salaries")
    holder = SessionLocal()
    await holder.execute(select(MemoryItem.id).where(MemoryItem.id == held.id).with_for_update())
    try:
        job = asyncio.create_task(search_tasks.reconcile_embeddings.func(workspace_id=world.acme))
        deadline = time.monotonic() + 5
        while await _state_and_vectors(db, free.id) != (EmbeddingState.ABOVE_CEILING, False):
            assert time.monotonic() < deadline
            await asyncio.sleep(0.01)
        assert not job.done()
        assert await _state_and_vectors(db, held.id) == (EmbeddingState.EMBEDDED, True)
    finally:
        await holder.rollback()
        await holder.close()

    await asyncio.wait_for(job, 5)
    assert await _state_and_vectors(db, held.id) == (EmbeddingState.ABOVE_CEILING, False)


async def test_a_new_model_re_embeds_while_search_keeps_working(
    db: AsyncSession, world: World, embedder: FakeEmbeddings, monkeypatch
) -> None:
    item = await note(db, world.editor, world.general, "Invoice process", "Send it monthly")
    await run_jobs()
    assert titles(await search(world.editor.client, "payment")) == ["Invoice process"]

    response = await world.owner.client.put(
        f"/workspaces/{world.acme}/models/embedding",
        json={"provider": "openai_compatible", "model": "text-embedding-3-large"},
    )
    assert response.status_code == 200, response.text

    # Not re-embedded yet: the old vectors are never compared with the new model.
    meantime = await search(world.editor.client, "payment")
    assert (meantime["mode"], titles(meantime)) == ("hybrid", [])
    assert titles(await search(world.editor.client, "invoice")) == ["Invoice process"]

    await run_jobs()

    [chunk] = await chunks_of(db, item.id)
    assert chunk.embedding_model == "text-embedding-3-large"
    assert titles(await search(world.editor.client, "payment")) == ["Invoice process"]

    # New dimensions from the environment: caught by the hourly reconciliation.
    from syna.config import get_settings

    monkeypatch.setattr(get_settings(), "embedding_dimensions", 64)
    await indexing.reconcile_all()
    assert (await entry_of(db, item.id)).embedding_state is EmbeddingState.PENDING
    await run_jobs()
    [chunk] = await chunks_of(db, item.id)
    assert (chunk.embedding_dimensions, len(chunk.embedding)) == (64, 64)
    assert titles(await search(world.editor.client, "payment")) == ["Invoice process"]


async def test_a_project_search_sends_the_query_only_to_its_workspace_provider(
    db: AsyncSession, world: World, embedder: FakeEmbeddings
) -> None:
    response = await world.owner.client.put(
        f"/workspaces/{world.other}/models/embedding",
        json={"provider": "openai_compatible", "model": "text-embedding-3-large"},
    )
    assert response.status_code == 200, response.text
    await note(db, world.editor, world.general, "Invoice process", "Send it monthly")
    await run_jobs()
    sent = len(embedder.models)

    # No workspace named: the project's own workspace chooses the provider.
    page = await search(world.editor.client, "payment", project_id=world.general)
    assert (page["mode"], titles(page)) == ("hybrid", ["Invoice process"])
    assert embedder.models[sent:] == ["text-embedding-3-small"]

    sent = len(embedder.models)
    page = await search(world.editor.client, "payment")
    assert sorted(embedder.models[sent:]) == ["text-embedding-3-large", "text-embedding-3-small"]


async def test_a_database_search_sends_the_query_only_to_its_workspace_provider(
    db: AsyncSession, world: World, embedder: FakeEmbeddings
) -> None:
    response = await world.owner.client.put(
        f"/workspaces/{world.other}/models/embedding",
        json={"provider": "openai_compatible", "model": "text-embedding-3-large"},
    )
    assert response.status_code == 200, response.text
    pumps = await create_database(world.owner, world.general, "Pump catalog", level_rank=0)
    await create_row(world.owner, pumps, "Payment pump", level_rank=0)
    await sync_marked(db)
    await run_jobs()

    sent = len(embedder.models)
    filters = search_service.SearchFilters(database_id=uuid.UUID(pumps["id"]))
    await search_service.search(db, world.owner.principal, "payment", filters=filters)
    assert embedder.models[sent:] == ["text-embedding-3-small"]

    # A database the caller does not see is searched like one that does not exist.
    hidden = await create_database(world.owner, world.general, "Payroll", level_rank=30)
    sent = len(embedder.models)
    results = []
    for database_id in (uuid.UUID(hidden["id"]), uuid.uuid4(), uuid.UUID(pumps["id"])):
        filters = search_service.SearchFilters(database_id=database_id)
        found = await search_service.search(db, world.editor.principal, "payment", filters=filters)
        results.append((found.hits, found.mode))
    assert results[0] == results[1] == ([], "text")
    assert results[2][1] == "hybrid"
    assert embedder.models[sent:] == ["text-embedding-3-small"]

    # A database outside the project named finds nothing, without asking any provider.
    elsewhere = await search_service.search(
        db,
        world.owner.principal,
        "payment",
        project_ids=[uuid.UUID(world.secret)],
        filters=search_service.SearchFilters(database_id=uuid.UUID(pumps["id"])),
    )
    assert (elsewhere.hits, elsewhere.mode) == ([], "text")
    assert embedder.models[sent:] == ["text-embedding-3-small"]


async def test_an_unreadable_project_is_searched_like_one_that_does_not_exist(
    db: AsyncSession, world: World, embedder: FakeEmbeddings
) -> None:
    await note(db, world.owner, world.secret, "Invoice process", "Send it monthly")
    await run_jobs()
    sent = embedder.requests

    # The editor of Acme does not read its private project Secret.
    hidden = await search(world.editor.client, "payment", project_id=world.secret)
    missing = await search(world.editor.client, "payment", project_id=str(uuid.uuid4()))
    assert hidden == missing
    assert (hidden["mode"], titles(hidden)) == ("text", [])
    assert embedder.requests == sent


async def test_provider_errors_fall_back_to_words_and_are_retried(
    db: AsyncSession, world: World, embedder: FakeEmbeddings
) -> None:
    embedder.status = 503
    item = await note(db, world.editor, world.general, "Car wash", "Bucket and sponge")

    await run_jobs(failing=[indexing.EMBED_TASK])

    entry = await entry_of(db, item.id)
    assert entry.embedding_state is EmbeddingState.PENDING
    assert entry.embedding_attempts == 1
    assert entry.embedding_error.startswith("The provider returned an error (503)")
    page = await search(world.editor.client, "car wash")
    assert (page["mode"], page["notice"], titles(page)) == ("text", "provider_error", ["Car wash"])
    section = await search_index_section(db)
    assert (section["pending"], section["failed"]) == (1, 0)
    assert "wait for semantic indexing" in section["summary"]

    # A refusal retrying cannot fix: failed, with the reason in plain words.
    embedder.status = 401
    await indexing.embed_pending(uuid.UUID(world.acme))
    entry = await entry_of(db, item.id)
    assert entry.embedding_state is EmbeddingState.FAILED
    section = await search_index_section(db)
    assert section["failed"] == 1
    assert "The provider rejected the API key" in section["summary"]
    status = await world.owner.client.get(f"/workspaces/{world.acme}/search/status")
    assert status.json()["failed"] == 1
    assert status.json()["last_error"] == "The provider rejected the API key"

    # Fixed: a new key reconciles the workspace and the item is embedded.
    embedder.status = 200
    response = await world.owner.client.put(
        f"/workspaces/{world.acme}/models/embedding",
        json={"provider": "openai_compatible", "model": "text-embedding-3-small", "api_key": "k"},
    )
    assert response.status_code == 200
    await run_jobs()
    # The job still waiting to retry the 503 runs after its backoff; run it now.
    await indexing.embed_pending(uuid.UUID(world.acme))
    assert (await entry_of(db, item.id)).embedding_state is EmbeddingState.EMBEDDED
    assert (await search_index_section(db))["summary"] == "Semantic indexing is up to date."


# --- Operations -------------------------------------------------------------


async def test_reindex_from_the_api_and_the_command_line(
    api: Api, db: AsyncSession, world: World, embedder: FakeEmbeddings
) -> None:
    item = await note(db, world.editor, world.general, "Kestrel log", "Morning sighting")
    await run_jobs()
    sent = len(embedder.inputs)

    assert (
        await world.editor.client.post(f"/workspaces/{world.acme}/search/reindex", json={})
    ).status_code == 403
    response = await world.admin.client.post(f"/workspaces/{world.acme}/search/reindex", json={})
    assert response.status_code == 202
    assert (await entry_of(db, item.id)).index_version == 0
    await run_jobs()
    assert (await entry_of(db, item.id)).index_version == indexing.INDEX_VERSION
    # Unchanged chunks keep their vectors: nothing new was sent.
    assert len(embedder.inputs) == sent
    [event] = await api.audit(world.owner, world.acme, action="search.reindex")
    assert event["metadata"] == {"embeddings": False}

    message = await cli.reindex(db, None, embeddings=True)
    await db.commit()
    assert "every workspace" in message
    await run_jobs()
    assert embedder.inputs[sent:] == ["Kestrel log\n\nMorning sighting"]


async def test_index_status_of_a_workspace_counts_only_what_the_caller_reads(
    db: AsyncSession, world: World, embedder: FakeEmbeddings
) -> None:
    await note(db, world.owner, world.general, "Visible", "x", level_rank=10)
    await note(db, world.owner, world.general, "Hidden", "x", level_rank=30)

    owner = (await world.owner.client.get(f"/workspaces/{world.acme}/search/status")).json()
    admin = (await world.admin.client.get(f"/workspaces/{world.acme}/search/status")).json()

    assert (owner["semantic"], owner["model"], owner["pending"]) == (
        "available",
        "text-embedding-3-small",
        2,
    )
    assert admin["pending"] == 1
    viewer = await world.viewer.client.get(f"/workspaces/{world.acme}/search/status")
    assert viewer.status_code == 403


# --- Summary, labels and suggestions ----------------------------------------


async def test_the_summary_and_the_labels_are_found(db: AsyncSession, world: World) -> None:
    item = await memory.create_note(
        db,
        world.editor.principal,
        project_id=uuid.UUID(world.general),
        title="Vendor call",
        body="Notes of the call",
        labels=["procurement"],
    )
    await db.commit()
    assert titles(await search(world.editor.client, "procurement")) == ["Vendor call"]

    await memory.set_summary(db, item.id, "They will ship the platypus kit in May")
    await db.commit()
    [hit] = (await search(world.editor.client, "platypus"))["hits"]
    assert "platypus" in snippet_text(hit)

    await memory.set_summary(db, item.id, "Shipping slips to June")
    await db.commit()
    assert titles(await search(world.editor.client, "platypus")) == []
    assert titles(await search(world.editor.client, "june")) == ["Vendor call"]


async def suggested(client, q: str, **params) -> list[dict]:
    response = await client.get("/search/suggest", params={"q": q, **params})
    assert response.status_code == 200, response.text
    return response.json()["items"]


async def test_suggestions_match_word_prefixes_and_rank_title_starts_first(
    db: AsyncSession, world: World
) -> None:
    await note(db, world.editor, world.general, "Guide to onboarding new hires", "Steps")
    await note(db, world.editor, world.general, "Onboarding guide", "Welcome")
    await note(db, world.editor, world.general, "Città metropolitana", "Comune")
    await note(db, world.editor, world.general, "Weekly sync", "about onboarding, in the body")
    page_id = uuid.uuid4()
    await memory.mirror_page(
        db,
        page_id=page_id,
        project_id=uuid.UUID(world.general),
        level_rank=0,
        title="Onboarding checklist",
        body="Laptop, badge",
    )
    await db.commit()

    found = await suggested(world.editor.client, "onb")
    assert [item["title"] for item in found] == [
        "Onboarding guide",
        "Onboarding checklist",
        "Guide to onboarding new hires",
    ]
    assert found[1]["page_id"] == str(page_id)
    assert found[1]["kind"] == "page"
    assert set(found[0]) >= {"item_id", "project_id", "workspace_id", "level_rank", "url"}
    assert "snippet" not in found[0]
    assert [i["title"] for i in await suggested(world.editor.client, "gu onbo")] == [
        "Onboarding guide",
        "Guide to onboarding new hires",
    ]
    assert [i["title"] for i in await suggested(world.editor.client, "CITTA met")] == [
        "Città metropolitana"
    ]
    assert [i["title"] for i in await suggested(world.editor.client, "onb", kind="page")] == [
        "Onboarding checklist"
    ]
    assert len(await suggested(world.editor.client, "onb", limit=1)) == 1
    # Query syntax typed by a person is only text.
    assert await suggested(world.editor.client, "onb:* | !x & (") == []
    assert await suggested(world.editor.client, "!!!") == []
    assert (await world.editor.client.get("/search/suggest", params={"q": ""})).status_code == 422


async def test_suggestions_match_words_with_punctuation_inside(
    db: AsyncSession, world: World
) -> None:
    """Version numbers, e-mail addresses and the like are one word of the title."""
    for title in (
        "Dispatch 3.0 launch plan",
        "Release notes v2.1",
        "C++ style guide",
        "Discount of 50% for pilots",
        "Write to ops@example.com",
        "Feature-flag rollout",
    ):
        await note(db, world.editor, world.general, title, "Body")

    async def titles(q: str) -> list[str]:
        return [item["title"] for item in await suggested(world.editor.client, q)]

    assert await titles("Dispatch 3.0 launch plan") == ["Dispatch 3.0 launch plan"]
    assert await titles("dispatch 3.") == ["Dispatch 3.0 launch plan"]
    assert await titles("3.0 launch") == ["Dispatch 3.0 launch plan"]
    assert await titles("notes v2.1") == ["Release notes v2.1"]
    assert await titles("v2") == ["Release notes v2.1"]
    assert await titles("C++ style") == ["C++ style guide"]
    assert await titles("50% for") == ["Discount of 50% for pilots"]
    assert await titles("ops@example.com") == ["Write to ops@example.com"]
    assert await titles("write ops@exam") == ["Write to ops@example.com"]
    assert await titles("feature-flag") == ["Feature-flag rollout"]
    assert await titles("flag roll") == ["Feature-flag rollout"]
    assert await titles("3.1") == []

    # The full search reads the same words as the index does.
    for query, title in (
        ("Dispatch 3.0 launch plan", "Dispatch 3.0 launch plan"),
        ("v2.1", "Release notes v2.1"),
        ("ops@example.com", "Write to ops@example.com"),
    ):
        response = await world.editor.client.get("/search", params={"q": query})
        assert response.status_code == 200, response.text
        assert title in [hit["title"] for hit in response.json()["hits"]]


def test_database_filter_suffix_only_strips_the_trailing_field() -> None:
    tricky = search_service.SearchFilters(author="Smith, database_id=None)")
    plain = search_service.SearchFilters(author="Smith)")
    assert search_service._filters_part(tricky) != search_service._filters_part(plain)
    assert "author='Smith, database_id=None)'" in search_service._filters_part(tricky)
