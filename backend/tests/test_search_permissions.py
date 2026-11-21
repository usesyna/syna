"""Search never reveals what the caller cannot read: not in hits, snippets, facets or passages.

Every item below says "falcon" and carries a code word in its title and body.
"falcon" is found by words and by meaning; "raptor" only by meaning (the fake
model treats both as birds), so each check covers the full text and the vector
paths of the query.
"""

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audiences import service as audiences
from syna.db import SessionLocal
from syna.memory import service as memory
from syna.memory.models import FactOrigin, MemoryItem
from syna.permissions import Principal
from syna.search import service as search_service

from .conftest import Actor, Api, World
from .search_support import (
    FakeEmbeddings,
    imported,
    install_embeddings,
    note,
    run_jobs,
    search,
)

CODES = ("public", "internal", "restricted", "confidential", "secret", "dm", "other")


@pytest.fixture
def embedder(monkeypatch: pytest.MonkeyPatch) -> FakeEmbeddings:
    return install_embeddings(monkeypatch)


@pytest.fixture
async def corpus(db: AsyncSession, world: World, embedder: FakeEmbeddings) -> dict[str, uuid.UUID]:
    owner = world.owner
    dm = await audiences.create_audience(
        db, uuid.UUID(world.acme), [world.editor.id, world.admin.id], direct=True
    )
    await db.commit()

    def falcon(code: str) -> tuple[str, str]:
        return f"Falcon {code}", f"A falcon was seen near the {code} tower"

    items = {
        "public": await note(db, owner, world.general, *falcon("public"), level_rank=0),
        "internal": await note(db, owner, world.general, *falcon("internal"), level_rank=10),
        "restricted": await note(db, owner, world.general, *falcon("restricted"), level_rank=20),
        "confidential": await note(
            db, owner, world.general, *falcon("confidential"), level_rank=30
        ),
        "secret": await note(db, owner, world.secret, *falcon("secret"), level_rank=0),
        "dm": await imported(db, world.general, *falcon("dm"), audience_id=dm.id),
        "other": await note(db, owner, world.other_general, *falcon("other"), level_rank=0),
    }
    await run_jobs()
    assert len(embedder.inputs) == len(items)
    return {code: item.id for code, item in items.items()}


def _code(text: str | None) -> str | None:
    words = (text or "").split()
    found = [code for code in CODES if code in words]
    return found[0] if found else None


async def visible(client: AsyncClient, q: str = "falcon", path: str = "/search", **params) -> set:
    """Codes of the items found, after checking that nothing else leaks in the response."""
    response = await client.get(path, params={"q": q, "limit": 50, **params})
    if response.status_code == 404:
        return set()
    assert response.status_code == 200, response.text
    page = response.json()
    codes = {_code(hit["title"]) for hit in page["hits"]}
    for hit in page["hits"]:
        snippet = "".join(part["text"] for part in hit["snippet"])
        assert {code for code in CODES if code in snippet.split()} <= {_code(hit["title"])}
    facets = page["facets"]
    assert sum(facet["count"] for facet in facets["kinds"]) == len(page["hits"])
    assert sum(facet["count"] for facet in facets["projects"]) == len(page["hits"])
    assert {facet["value"] for facet in facets["projects"]} == {
        hit["project_id"] for hit in page["hits"]
    }
    assert {facet["value"] for facet in facets["workspaces"]} == {
        hit["workspace_id"] for hit in page["hits"]
    }
    assert page["next_cursor"] is None
    return codes


async def both(client: AsyncClient, **params) -> set:
    """What a caller finds by words and by meaning: always the same set."""
    by_words = await visible(client, "falcon", **params)
    by_meaning = await visible(client, "raptor", **params)
    assert by_words == by_meaning
    return by_words


async def test_each_member_finds_only_what_they_can_read(
    world: World, corpus: dict[str, uuid.UUID]
) -> None:
    assert await both(world.owner.client) == {
        "public",
        "internal",
        "restricted",
        "confidential",
        "secret",
        "other",
    }
    # Admin: clearance 20, reaches private projects, part of the conversation.
    assert await both(world.admin.client) == {"public", "internal", "restricted", "secret", "dm"}
    # Editor: clearance 10 here, a viewer of Other, part of the conversation.
    assert await both(world.editor.client) == {"public", "internal", "dm", "other"}
    # Viewer with the lowest clearance.
    assert await both(world.viewer.client) == {"public"}
    # Somebody else's workspace: same words, nothing of it.
    assert await both(world.outsider.client) == {"other"}


async def test_workspace_and_project_scopes(world: World, corpus: dict[str, uuid.UUID]) -> None:
    acme = f"/workspaces/{world.acme}/search"
    assert await both(world.editor.client, path=acme) == {"public", "internal", "dm"}
    assert await both(world.owner.client, workspace_id=world.other) == {"other"}
    assert await both(world.owner.client, project_id=world.secret) == {"secret"}
    # A project the caller cannot reach yields nothing, as if it did not exist.
    assert await both(world.editor.client, project_id=world.secret) == set()
    # Outside the workspace: not found, and nothing through the global endpoint either.
    response = await world.outsider.client.get(acme, params={"q": "falcon"})
    assert response.status_code == 404
    assert await both(world.outsider.client, workspace_id=world.acme) == set()


async def test_a_viewer_in_one_private_project(world: World, corpus: dict[str, uuid.UUID]) -> None:
    response = await world.owner.client.post(
        f"/projects/{world.secret}/members", json={"user_id": str(world.viewer.id)}
    )
    assert response.status_code == 201, response.text

    assert await both(world.viewer.client) == {"public", "secret"}


async def test_tokens_narrow_by_project_level_and_conversations(
    api: Api, world: World, corpus: dict[str, uuid.UUID]
) -> None:
    limited, _ = await api.token(world.owner, project_ids=[world.general], max_level_rank=10)
    assert await both(limited) == {"public", "internal"}

    plain, _ = await api.token(world.editor)
    assert await both(plain) == {"public", "internal", "other"}
    conversations, _ = await api.token(world.editor, include_conversations=True)
    assert await both(conversations) == {"public", "internal", "dm", "other"}
    scoped, _ = await api.token(world.editor, workspace_id=world.other)
    assert await both(scoped) == {"other"}


async def test_removed_and_suspended_members_lose_access_at_once(
    world: World, corpus: dict[str, uuid.UUID]
) -> None:
    removed = await world.owner.client.delete(f"/workspaces/{world.acme}/members/{world.editor.id}")
    assert removed.status_code == 204
    suspended = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.viewer.id}", json={"status": "suspended"}
    )
    assert suspended.status_code == 200, suspended.text

    assert await both(world.editor.client) == {"other"}
    assert await both(world.viewer.client) == set()
    assert await visible(world.editor.client, path=f"/workspaces/{world.acme}/search") == set()


async def test_a_raised_level_and_the_trash_apply_to_the_next_query(
    db: AsyncSession, world: World, corpus: dict[str, uuid.UUID]
) -> None:
    assert "internal" in await both(world.editor.client)

    await memory.raise_level(db, world.owner.principal, corpus["internal"], 20)
    await memory.trash_item(db, world.owner.principal, corpus["public"])
    await db.commit()

    assert await both(world.editor.client) == {"dm", "other"}
    assert await both(world.viewer.client) == set()
    assert "public" not in await both(world.owner.client)


async def while_embedding_the_query[T](
    embedder: FakeEmbeddings, query: Coroutine[Any, Any, T], change: Callable[[], Awaitable[None]]
) -> T:
    """Run ``query`` and commit ``change`` while the provider holds the query's embedding."""
    embedder.hold()
    running = asyncio.create_task(query)
    await embedder.held.wait()
    await change()
    embedder.release()
    return await running


@pytest.mark.parametrize("change", ["raise", "trash", "membership", "token_cap"])
async def test_access_lost_during_the_query_embedding_leaves_no_trace(
    api: Api,
    db: AsyncSession,
    world: World,
    corpus: dict[str, uuid.UUID],
    embedder: FakeEmbeddings,
    change: str,
) -> None:
    """Hits, facets, labels and the cursor are those of a search started afterwards."""
    client, limit = world.editor.client, 3
    if change == "membership":
        response = await world.owner.client.post(
            f"/projects/{world.secret}/members", json={"user_id": str(world.editor.id)}
        )
        assert response.status_code == 201, response.text
        limit = 4
    elif change == "token_cap":
        client, _ = await api.token(world.owner, max_level_rank=10)

    async def apply() -> None:
        if change == "membership":
            response = await world.owner.client.delete(
                f"/projects/{world.secret}/members/{world.editor.id}"
            )
            assert response.status_code == 204, response.text
            return
        if change == "trash":
            await memory.trash_item(db, world.owner.principal, corpus["internal"])
        else:
            await memory.raise_level(db, world.owner.principal, corpus["internal"], 20)
        await db.commit()

    params = {"q": "falcon", "limit": limit}
    response = await while_embedding_the_query(
        embedder, client.get("/search", params=params), apply
    )
    assert response.status_code == 200, response.text

    fresh = await search(client, **params)
    assert len(fresh["hits"]) == limit
    assert fresh["next_cursor"] is None
    assert response.json() == fresh


@pytest.mark.parametrize("match", ["all", "any"])
async def test_access_lost_at_the_last_lookup_leaves_no_count_label_or_cursor(
    db: AsyncSession,
    world: World,
    corpus: dict[str, uuid.UUID],
    monkeypatch: pytest.MonkeyPatch,
    match: search_service.Match,
) -> None:
    """Hits, totals, labels and the cursor all come from what the caller reads at the end,
    for the search box and for a question alike."""
    revoked = False
    async with SessionLocal() as session:
        execute = session.execute

        async def raise_before_project_names(statement, *args, **kwargs):
            # The project names are the last thing read before the results are put together.
            nonlocal revoked
            if not revoked and "projects.name" in str(statement):
                revoked = True
                await memory.raise_level(db, world.owner.principal, corpus["internal"], 20)
                await db.commit()
            return await execute(statement, *args, **kwargs)

        monkeypatch.setattr(session, "execute", raise_before_project_names)
        raced = await search_service.search(
            session, world.editor.principal, "falcon", limit=3, match=match
        )
    async with SessionLocal() as session:
        fresh = await search_service.search(
            session, world.editor.principal, "falcon", limit=3, match=match
        )

    assert revoked
    assert {_code(hit.title) for hit in fresh.hits} == {"public", "dm", "other"}
    assert {_code(hit.title) for hit in raced.hits} == {"public", "dm", "other"}
    assert raced.facets == fresh.facets
    assert raced.next_cursor is fresh.next_cursor is None


@pytest.mark.parametrize("change", ["raise", "trash", "membership", "ceiling"])
async def test_passages_follow_access_lost_during_the_query_embedding(
    db: AsyncSession,
    world: World,
    corpus: dict[str, uuid.UUID],
    embedder: FakeEmbeddings,
    change: str,
) -> None:
    async def apply() -> None:
        if change == "membership":
            response = await world.owner.client.delete(
                f"/workspaces/{world.acme}/members/{world.editor.id}"
            )
            assert response.status_code == 204, response.text
            return
        if change == "ceiling":
            response = await world.owner.client.patch(
                f"/workspaces/{world.acme}/settings", json={"external_processing_max_rank": 0}
            )
            assert response.status_code == 200, response.text
            return
        if change == "trash":
            await memory.trash_item(db, world.owner.principal, corpus["internal"])
        else:
            await memory.raise_level(db, world.owner.principal, corpus["internal"], 20)
        await db.commit()

    async def passages() -> list:
        async with SessionLocal() as session:
            return await search_service.retrieve(session, world.editor.principal, "falcon", k=20)

    raced = await while_embedding_the_query(embedder, passages(), apply)

    assert "internal" not in {_code(passage.title) for passage in raced}
    assert raced == await passages()


async def test_shared_passages_follow_access_lost_during_the_query_embedding(
    db: AsyncSession, world: World, corpus: dict[str, uuid.UUID], embedder: FakeEmbeddings
) -> None:
    readers = [world.editor.principal, world.admin.principal]

    async def apply() -> None:
        await memory.raise_level(db, world.owner.principal, corpus["internal"], 20)
        await db.commit()

    async def passages() -> list:
        async with SessionLocal() as session:
            return await search_service.retrieve_shared(
                session, readers, "falcon", workspace_id=uuid.UUID(world.acme), k=20
            )

    raced = await while_embedding_the_query(embedder, passages(), apply)

    assert {_code(passage.title) for passage in raced} == {"public"}
    assert raced == await passages()


async def test_a_cursor_issued_before_a_revocation_reveals_nothing_after_it(
    world: World, corpus: dict[str, uuid.UUID]
) -> None:
    first = await search(world.editor.client, "falcon", limit=1)
    assert first["next_cursor"] is not None
    removed = await world.owner.client.delete(f"/workspaces/{world.acme}/members/{world.editor.id}")
    assert removed.status_code == 204

    replayed = await search(world.editor.client, "falcon", limit=1, cursor=first["next_cursor"])

    # The next page of what the editor reads now: only the item of the other workspace.
    now = await search(world.editor.client, "falcon", limit=1)
    assert [_code(hit["title"]) for hit in now["hits"]] == ["other"]
    assert replayed == {**now, "hits": [], "next_cursor": None}


async def test_facts_waiting_for_review_are_not_found(
    db: AsyncSession, world: World, corpus: dict[str, uuid.UUID]
) -> None:
    response = await world.owner.client.patch(
        f"/projects/{world.general}", json={"fact_review_mode": "queue"}
    )
    assert response.status_code == 200, response.text
    fact = await memory.create_fact(
        db,
        None,
        title="Falcon pending",
        body="The falcon nests in the tower",
        evidence_ids=[corpus["public"]],
        origin=FactOrigin.AUTO,
    )
    await db.commit()

    titles = [hit["title"] for hit in (await search_page(world.owner.client, "pending"))["hits"]]
    assert titles == []
    await memory.review_fact(
        db,
        world.owner.principal,
        fact.id,
        memory.ReviewDecision.APPROVE,
        review_revision=fact.review_revision,
    )
    await db.commit()
    titles = [hit["title"] for hit in (await search_page(world.owner.client, "pending"))["hits"]]
    assert titles == ["Falcon pending"]


async def search_page(client: AsyncClient, q: str) -> dict:
    response = await client.get("/search", params={"q": q})
    assert response.status_code == 200
    return response.json()


async def test_passages_for_grounding_follow_the_same_rules(
    db: AsyncSession, world: World, corpus: dict[str, uuid.UUID]
) -> None:
    def codes(actor: Actor):
        return search_service.retrieve(db, actor.principal, "raptor", k=20)

    viewer = await codes(world.viewer)
    assert [_code(passage.title) for passage in viewer] == ["public"]
    [passage] = viewer
    assert passage.text == "A falcon was seen near the public tower"
    assert (passage.item_id, passage.level_rank, passage.kind.value) == (
        corpus["public"],
        0,
        "source",
    )
    editor = {_code(passage.title) for passage in await codes(world.editor)}
    assert editor == {"public", "internal", "dm", "other"}
    only_acme = await search_service.retrieve(
        db, world.editor.principal, "falcon", workspace_ids=[uuid.UUID(world.acme)]
    )
    assert {_code(passage.title) for passage in only_acme} == {"public", "internal", "dm"}


async def asked(db: AsyncSession, principal: Principal) -> set:
    """Codes found by questions naming each item's own words, as passages and as hits."""
    found = set()
    for code in CODES:
        question = f"Where was a falcon seen near the {code} tower?"
        passages = await search_service.retrieve(db, principal, question, k=20)
        results = await search_service.search(db, principal, question, match="any", limit=50)
        hits = {_code(hit.title) for hit in results.hits}
        assert {_code(passage.title) for passage in passages} == hits
        assert sum(facet.count for facet in results.facets.kinds) == len(results.hits)
        assert sum(facet.count for facet in results.facets.workspaces) == len(results.hits)
        found |= hits
    return found


async def test_questions_matching_any_word_follow_the_same_rules(
    world: World, db: AsyncSession, corpus: dict[str, uuid.UUID]
) -> None:
    # Every word of "... near the secret tower?" is in the Secret item: still out of reach.
    assert await asked(db, world.viewer.principal) == {"public"}
    assert await asked(db, world.editor.principal) == {"public", "internal", "dm", "other"}
    assert await asked(db, world.admin.principal) == {
        "public",
        "internal",
        "restricted",
        "secret",
        "dm",
    }
    assert await asked(db, world.outsider.principal) == {"other"}
    capped = Principal(user_id=world.owner.id, token_id=uuid.uuid4(), max_level_rank=10)
    assert await asked(db, capped) == {"public", "internal", "secret", "other"}


# --- Answers several people read --------------------------------------------


async def shared(
    db: AsyncSession, world: World, readers: list, audience_id: uuid.UUID | None = None, **kw
) -> set:
    principals = [reader.principal if isinstance(reader, Actor) else reader for reader in readers]
    found = []
    for q in ("falcon", "raptor"):
        passages = await search_service.retrieve_shared(
            db,
            principals,
            q,
            workspace_id=uuid.UUID(world.acme),
            audience_id=audience_id,
            k=20,
            **kw,
        )
        found.append({_code(passage.title) for passage in passages})
    by_words, by_meaning = found
    assert by_words == by_meaning
    return by_words


async def dm_of(db: AsyncSession, corpus: dict[str, uuid.UUID]) -> uuid.UUID:
    return await db.scalar(select(MemoryItem.audience_id).where(MemoryItem.id == corpus["dm"]))


async def test_shared_passages_are_what_every_reader_can_read(
    db: AsyncSession, world: World, corpus: dict[str, uuid.UUID]
) -> None:
    assert await shared(db, world, []) == set()
    assert await shared(db, world, [world.owner, world.admin]) == {
        "public",
        "internal",
        "restricted",
        "secret",
    }
    # One reader with a low clearance removes the higher levels for everybody.
    assert await shared(db, world, [world.owner, world.admin, world.viewer]) == {"public"}
    # One reader outside the private project removes that project.
    assert await shared(db, world, [world.owner, world.editor]) == {"public", "internal"}
    # Somebody outside the workspace: nothing in common.
    assert await shared(db, world, [world.owner, world.outsider]) == set()


async def test_shared_passages_of_a_private_audience(
    db: AsyncSession, world: World, corpus: dict[str, uuid.UUID]
) -> None:
    dm = await dm_of(db, corpus)
    readers = [world.editor, world.admin]

    assert await shared(db, world, readers, dm) == {"public", "internal", "dm"}
    # Not the conversation the answer is posted in: its content stays out.
    assert await shared(db, world, readers) == {"public", "internal"}
    elsewhere = await audiences.create_audience(
        db, uuid.UUID(world.acme), [world.editor.id, world.admin.id]
    )
    await db.commit()
    assert await shared(db, world, readers, elsewhere.id) == {"public", "internal"}
    # The right conversation, but one reader is not part of it.
    assert await shared(db, world, [*readers, world.owner], dm) == {"public", "internal"}
    # A token reader without the conversations option, then one with it.
    token = Principal(user_id=world.admin.id, token_id=uuid.uuid4())
    assert await shared(db, world, [world.editor, token], dm) == {"public", "internal"}
    opted = Principal(user_id=world.admin.id, token_id=uuid.uuid4(), include_conversations=True)
    assert await shared(db, world, [world.editor, opted], dm) == {"public", "internal", "dm"}
    # A direct conversation has no level: a token capped at one never reaches it.
    capped = Principal(
        user_id=world.admin.id, token_id=uuid.uuid4(), include_conversations=True, max_level_rank=0
    )
    assert await shared(db, world, [world.editor, capped], dm) == {"public"}


async def test_shared_passages_stay_within_the_ceiling(
    db: AsyncSession, world: World, corpus: dict[str, uuid.UUID]
) -> None:
    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"external_processing_max_rank": 10}
    )
    assert response.status_code == 200

    readers = [world.owner, world.admin]
    assert await shared(db, world, readers) == {"public", "internal", "secret"}
    assert "restricted" in await shared(db, world, readers, within_ceiling=False)


# --- While typing -----------------------------------------------------------


async def suggested(client: AsyncClient, q: str, **params) -> list[str]:
    response = await client.get("/search/suggest", params={"q": q, **params})
    assert response.status_code == 200, response.text
    return [item["title"] for item in response.json()["items"]]


async def test_suggestions_follow_the_access_scope(
    api: Api, db: AsyncSession, world: World, corpus: dict[str, uuid.UUID]
) -> None:
    assert await suggested(world.viewer.client, "falc") == ["Falcon public"]
    assert set(await suggested(world.editor.client, "fal", limit=20)) == {
        "Falcon public",
        "Falcon internal",
        "Falcon dm",
        "Falcon other",
    }
    assert await suggested(world.outsider.client, "falcon") == ["Falcon other"]
    assert await suggested(world.editor.client, "falcon", workspace_id=world.other) == [
        "Falcon other"
    ]
    plain, _ = await api.token(world.editor)
    assert "Falcon dm" not in await suggested(plain, "falcon", limit=20)

    await memory.raise_level(db, world.owner.principal, corpus["internal"], 20)
    await memory.trash_item(db, world.owner.principal, corpus["public"])
    await db.commit()
    assert set(await suggested(world.editor.client, "falcon", limit=20)) == {
        "Falcon dm",
        "Falcon other",
    }
    assert await suggested(world.viewer.client, "falcon") == []


async def test_suggestions_name_their_workspace_and_project(
    api: Api, world: World, corpus: dict[str, uuid.UUID]
) -> None:
    async def project_name(workspace_id: str, project_id: str) -> str:
        projects = (await world.owner.client.get(f"/workspaces/{workspace_id}/projects")).json()
        return next(project["name"] for project in projects if project["id"] == project_id)

    async def suggestions(client: AsyncClient, **params) -> dict[str, dict]:
        response = await client.get(
            "/search/suggest", params={"q": "falcon", "limit": 20, **params}
        )
        assert response.status_code == 200, response.text
        return {item["title"]: item for item in response.json()["items"]}

    owner = await suggestions(world.owner.client)
    general = await project_name(world.acme, world.general)
    secret = await project_name(world.acme, world.secret)
    assert general != secret
    assert (owner["Falcon public"]["workspace_name"], owner["Falcon public"]["project_name"]) == (
        "Acme",
        general,
    )
    assert owner["Falcon secret"]["project_name"] == secret
    assert owner["Falcon other"]["workspace_name"] == "Other"
    assert owner["Falcon other"]["project_name"] == await project_name(
        world.other, world.other_general
    )

    # Only what the caller reads is named: another workspace or a private project do not
    # appear in what an editor, a viewer or an outsider is shown.
    for actor, hidden in (
        (world.editor, [secret]),
        (world.viewer, [secret, "Other"]),
        (world.outsider, ["Acme", secret]),
    ):
        response = await actor.client.get("/search/suggest", params={"q": "falcon", "limit": 20})
        text = response.text
        for name in hidden:
            assert name not in text, (actor.email, name)
    # A token capped to a project shows no other project either.
    plain, _ = await api.token(world.editor)
    names = {i["project_name"] for i in (await suggestions(plain)).values()}
    assert secret not in names

    # A rename shows at once.
    renamed = await world.owner.client.patch(
        f"/projects/{world.general}", json={"name": "Headquarters"}
    )
    assert renamed.status_code == 200, renamed.text
    assert (await suggestions(world.viewer.client))["Falcon public"]["project_name"] == (
        "Headquarters"
    )
