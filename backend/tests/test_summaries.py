"""Summaries: what a page or a fact was derived from, a redo asked of it, a source changed since."""

import asyncio
import re
import uuid

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audiences import service as audiences
from syna.audit.models import AuditEvent
from syna.config import get_settings
from syna.db import SessionLocal
from syna.memory import derivations
from syna.memory import service as memory_service
from syna.memory.errors import RuleViolation
from syna.memory.models import MemoryItem
from syna.pages import mirror as page_mirror
from syna.search import service as search_service

from .ask_support import ask, ask_stream, install_models
from .conftest import Api, World, wait_until_blocked
from .database_support import add_property, create_database, create_row, update_row
from .mcp_support import call, connect, ok
from .search_support import run_jobs, search
from .test_ask_agent import ScriptedAgent, agent, tool_results
from .test_page_memory import create, note, run_job, settle, store
from .test_sharing import allow, publish, read
from .test_sites import PUBLIC
from .test_sites import publish as publish_site

__all__ = ["agent"]

# Added to memory items after the data migrations that load them.
SUMMARY_COLUMNS = (
    "redo_requested_at",
    "redo_requested_by_id",
    "redo_requested_by_agent",
    "redo_note",
    "stale_since",
    "written_at",
    "content_changed_at",
    "synced_mark_at",
    "audience_held",
)


async def summary(client, page_id: str) -> dict:
    response = await client.get(f"/pages/{page_id}/summary")
    assert response.status_code == 200, response.text
    return response.json()


async def fact_summary(client, fact_id: str) -> dict:
    response = await client.get(f"/memory/items/{fact_id}/summary")
    assert response.status_code == 200, response.text
    return response.json()


async def set_sources(client, page_id: str, *source_ids: str):
    return await client.put(
        f"/pages/{page_id}/summary/sources", json={"source_ids": list(source_ids)}
    )


async def edit(client, item_id: str, body: str) -> None:
    response = await client.patch(f"/memory/items/{item_id}", json={"body": body})
    assert response.status_code == 200, response.text


async def summary_page(world: World, title: str = "Weekly digest") -> dict:
    page = await create(world.owner, world.general, title, level_rank=0)
    await settle(page["id"], ["Budget for the event is 4000 euros."])
    return page


async def test_page_sources_are_shown_only_to_who_reads_them(world: World) -> None:
    public = await note(world.owner, world.general, "Event budget table", level_rank=0)
    confidential = await note(world.owner, world.general, "Board minutes", level_rank=20)
    page = await summary_page(world)

    # An editor cannot link what they cannot read, and the refusal says nothing of it.
    response = await set_sources(world.editor.client, page["id"], confidential["id"])
    assert response.status_code == 404
    response = await set_sources(world.viewer.client, page["id"], public["id"])
    assert response.status_code == 403
    mirror_id = (await summary(world.owner.client, page["id"]))["item_id"]
    response = await set_sources(world.owner.client, page["id"], mirror_id)
    assert response.status_code == 422

    response = await set_sources(world.owner.client, page["id"], public["id"], confidential["id"])
    assert response.status_code == 200, response.text
    assert {s["item_id"] for s in response.json()["derived_from"]} == {
        public["id"],
        confidential["id"],
    }
    seen = await summary(world.viewer.client, page["id"])
    assert [s["item_id"] for s in seen["derived_from"]] == [public["id"]]
    assert seen["possibly_stale"] is False
    assert seen["needs_redo"] is False

    # Clearing the list removes what the editor reads and keeps the link they never saw.
    response = await set_sources(world.editor.client, page["id"])
    assert response.status_code == 200, response.text
    assert response.json()["derived_from"] == []
    kept = await summary(world.owner.client, page["id"])
    assert [s["item_id"] for s in kept["derived_from"]] == [confidential["id"]]


async def test_a_source_changed_after_the_page_makes_it_possibly_stale(
    api: Api, world: World
) -> None:
    source = await note(world.owner, world.general, "Event budget table")
    page = await summary_page(world)
    linked = await set_sources(world.owner.client, page["id"], source["id"])
    assert linked.json()["possibly_stale"] is False

    await edit(world.owner.client, source["id"], "Budget for the event is 5000 euros.")
    assert (await summary(world.viewer.client, page["id"]))["possibly_stale"] is True

    # Rewriting the page takes the sources as they are now.
    await settle(page["id"], ["Budget for the event is 5000 euros."])
    assert (await summary(world.viewer.client, page["id"]))["possibly_stale"] is False

    await edit(world.owner.client, source["id"], "Budget for the event is 6000 euros.")
    assert (await summary(world.viewer.client, page["id"]))["possibly_stale"] is True

    # Only a person confirms: a token, even an editor's, is refused.
    editor_token, _ = await api.token(world.editor, read_only=False)
    shown = {"revision": (await summary(world.editor.client, page["id"]))["revision"]}
    refused = await editor_token.post(f"/pages/{page['id']}/summary/confirm", json=shown)
    assert refused.status_code == 403
    assert (
        await world.viewer.client.post(f"/pages/{page['id']}/summary/confirm", json=shown)
    ).status_code == 403
    confirmed = await world.editor.client.post(f"/pages/{page['id']}/summary/confirm", json=shown)
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["possibly_stale"] is False


async def test_an_agent_flags_a_redo_that_a_rewrite_or_a_person_clears(
    api: Api, world: World
) -> None:
    page = await summary_page(world)
    source = await note(world.owner, world.general, "Event budget table")
    fact = await world.owner.client.post(
        "/memory/items",
        json={"kind": "fact", "body": "The budget is 4000 euros.", "evidence_ids": [source["id"]]},
    )
    assert fact.status_code == 201, fact.text
    fact_id = fact.json()["id"]

    _, token = await api.token(world.editor, read_only=False)
    async with connect(token["token"]) as mcp:
        flagged = await ok(
            mcp, "flag_needs_redo", page_id=page["id"], note="Contradicts the budget table."
        )
        assert flagged.data["needs_redo"] is True
        assert "Unverified, may be outdated" in flagged.text
        await ok(mcp, "flag_needs_redo", fact_id=fact_id)
        both = await call(mcp, "flag_needs_redo", page_id=page["id"], fact_id=fact_id)
        assert both.error["code"] == "request.invalid"

    # Every reader sees the flag, with who asked.
    seen = await summary(world.viewer.client, page["id"])
    assert seen["needs_redo"] is True
    assert seen["redo_requested_by_agent"] is True
    assert seen["redo_note"] == "Contradicts the budget table."
    assert (await fact_summary(world.viewer.client, fact_id))["needs_redo"] is True

    # Rewriting the page and the fact does the redo.
    await settle(page["id"], ["Budget for the event is 5000 euros."])
    assert (await summary(world.viewer.client, page["id"]))["needs_redo"] is False
    await edit(world.owner.client, fact_id, "The budget is 5000 euros.")
    assert (await fact_summary(world.viewer.client, fact_id))["needs_redo"] is False

    # Asked again, a person confirms the fact as it is.
    flagged = await world.editor.client.post(f"/memory/items/{fact_id}/redo", json={"note": "x"})
    assert flagged.status_code == 200, flagged.text
    assert flagged.json()["needs_redo"] is True
    editor_token, _ = await api.token(world.editor, read_only=False)
    shown = {"revision": flagged.json()["revision"]}
    assert (
        await editor_token.post(f"/memory/items/{fact_id}/confirm", json=shown)
    ).status_code == 403
    confirmed = await world.editor.client.post(f"/memory/items/{fact_id}/confirm", json=shown)
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["needs_redo"] is False
    item = (await world.viewer.client.get(f"/memory/items/{fact_id}")).json()
    assert item["verified"] is False


async def test_search_and_ask_name_flagged_summaries_and_their_sources(
    api: Api, db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    chat = install_models(monkeypatch)
    page = await create(world.owner, world.general, "Falcon digest", level_rank=0)
    await settle(page["id"], ["Falcon count in the north tower is twelve."])
    source = await note(world.owner, world.general, "Falcon census")
    await edit(
        world.owner.client, source["id"], "Falcon census: the north tower counts ten falcons."
    )
    _, token = await api.token(world.owner, read_only=False)
    async with connect(token["token"]) as mcp:
        linked = await ok(mcp, "set_derived_from", page_id=page["id"], source_ids=[source["id"]])
        assert [entry["id"] for entry in linked.data["derived_from"]] == [source["id"]]
    await edit(
        world.owner.client, source["id"], "Falcon census: the north tower counts nine falcons."
    )
    await run_jobs()

    hits = (await search(world.viewer.client, "falcon north tower"))["hits"]
    digest = next(hit for hit in hits if hit["page_id"] == page["id"])
    assert digest["possibly_stale"] is True
    assert [entry["item_id"] for entry in digest["derived_from"]] == [source["id"]]
    census = next(hit for hit in hits if hit["item_id"] == source["id"])
    assert census["possibly_stale"] is False
    assert census["derived_from"] == []

    chat.reply = "The north tower counts nine falcons [1, 2]."
    turn = await ask(world.viewer.client, "How many falcons in the north tower?")
    prompt = chat.prompts()[-1]
    numbers = {title: number for number, title, _ in chat.sources_of(prompt)}
    assert "Verification: unverified, may be outdated" in prompt
    derived = re.search(r"<derived-(\w+)>(.*?)</derived-\1>", prompt, re.DOTALL)
    assert derived is not None
    assert (
        f"Source [{numbers['Falcon digest']}] was derived from source "
        f"[{numbers['Falcon census']}]" in derived.group(2)
    )
    assert "<review-" not in prompt
    cited = {entry["title"]: entry for entry in turn["sources"]}
    assert cited["Falcon digest"]["possibly_stale"] is True
    assert [entry["item_id"] for entry in cited["Falcon digest"]["derived_from"]] == [source["id"]]

    async with connect(token["token"]) as mcp:
        found = await ok(mcp, "search", query="falcon north tower")
        entry = next(hit for hit in found.data["hits"] if hit.get("page_id") == page["id"])
        assert entry["possibly_stale"] is True
        assert "Unverified, may be outdated" in found.text
        read = await ok(mcp, "get_page", id=page["id"])
        assert "Derived from: Falcon census" in read.text


async def test_a_redo_asked_after_an_edit_waits_for_the_next_one(world: World) -> None:
    page = await summary_page(world)
    # The edit is stored, its mirror is refreshed later: a redo asked in between is not done.
    await store(page["id"], ["Budget for the event is 4500 euros."])
    flagged = await world.editor.client.post(
        f"/pages/{page['id']}/summary/redo", json={"note": "Check the table."}
    )
    assert flagged.status_code == 200, flagged.text
    assert flagged.json()["redo_requested_by_agent"] is False
    await run_job(page["id"])
    assert (await summary(world.viewer.client, page["id"]))["needs_redo"] is True

    # A person verifying the page as they were shown it confirms it as a summary too, and
    # only so: a verification that does not say what it saw leaves both flags.
    source = await note(world.owner, world.general, "Event budget table")
    assert (await set_sources(world.owner.client, page["id"], source["id"])).is_success
    await edit(world.owner.client, source["id"], "Budget for the event is 4600 euros.")
    url = f"/pages/{page['id']}/verification"
    shown = await summary(world.owner.client, page["id"])
    assert (await world.owner.client.post(url)).is_success
    kept = await summary(world.viewer.client, page["id"])
    assert (kept["needs_redo"], kept["possibly_stale"]) == (True, True)
    # Asked again after the person looked: their verification is refused.
    again = await world.editor.client.post(
        f"/pages/{page['id']}/summary/redo", json={"note": "Check the venue too."}
    )
    assert again.status_code == 200, again.text
    stale = await world.owner.client.post(url, json={"summary_revision": shown["revision"]})
    assert stale.status_code == 409, stale.text
    assert (await summary(world.viewer.client, page["id"]))["redo_note"] == "Check the venue too."
    shown = await summary(world.owner.client, page["id"])
    verified = await world.owner.client.post(url, json={"summary_revision": shown["revision"]})
    assert verified.status_code == 200, verified.text
    verified = await summary(world.viewer.client, page["id"])
    assert verified["needs_redo"] is False
    assert verified["possibly_stale"] is False


async def test_verifying_a_fact_never_clears_a_redo_asked_after_it_was_shown(
    world: World,
) -> None:
    source = await note(world.owner, world.general, "Event budget table")
    fact = await world.owner.client.post(
        "/memory/items",
        json={"kind": "fact", "body": "Budget is 4000.", "evidence_ids": [source["id"]]},
    )
    assert fact.status_code == 201, fact.text
    fact_id = fact.json()["id"]
    url = f"/memory/items/{fact_id}/verified"
    shown = await fact_summary(world.owner.client, fact_id)
    asked = await world.editor.client.post(
        f"/memory/items/{fact_id}/redo", json={"note": "Check the table."}
    )
    assert asked.status_code == 200, asked.text
    refused = await world.owner.client.put(
        url, json={"verified": True, "summary_revision": shown["revision"]}
    )
    assert refused.status_code == 409, refused.text
    # Without what they saw, the fact is verified and the redo stays.
    assert (await world.owner.client.put(url, json={"verified": True})).is_success
    assert (await fact_summary(world.viewer.client, fact_id))["needs_redo"] is True
    shown = await fact_summary(world.owner.client, fact_id)
    confirmed = await world.owner.client.put(
        url, json={"verified": True, "summary_revision": shown["revision"]}
    )
    assert confirmed.status_code == 200, confirmed.text
    assert (await fact_summary(world.viewer.client, fact_id))["needs_redo"] is False


async def test_a_source_changed_before_the_mirror_caught_up_keeps_the_page_stale(
    world: World,
) -> None:
    source = await note(world.owner, world.general, "Event budget table")
    page = await summary_page(world)
    linked = await set_sources(world.owner.client, page["id"], source["id"])
    assert linked.json()["possibly_stale"] is False

    # The page is written, then its source changes, then the mirror is refreshed.
    await store(page["id"], ["Budget for the event is 4500 euros."])
    await edit(world.owner.client, source["id"], "Budget for the event is 4600 euros.")
    await run_job(page["id"])
    assert (await summary(world.viewer.client, page["id"]))["possibly_stale"] is True


async def test_the_dependency_upgrade_loads_facts_from_before_summaries(
    db: AsyncSession, world: World
) -> None:
    """An earlier data migration loads memory items with the model of today: the summary
    columns, added later, must not be selected with them."""
    source = await note(world.owner, world.general, "Event budget table")
    fact = await world.owner.client.post(
        "/memory/items",
        json={"kind": "fact", "body": "The budget is 4000 euros.", "evidence_ids": [source["id"]]},
    )
    assert fact.status_code == 201, fact.text
    db.add(
        AuditEvent(
            workspace_id=uuid.UUID(fact.json()["workspace_id"]),
            actor_user_id=world.owner.id,
            action="assistant.write",
            target_type="memory_item",
            target_id=fact.json()["id"],
            outcome="success",
            details={"tool": "add_fact"},
        )
    )
    await db.flush()
    # The schema as it was then.
    await db.execute(text("DROP TABLE memory_derivations"))
    for column in SUMMARY_COLUMNS:
        await db.execute(text(f"ALTER TABLE memory_items DROP COLUMN {column}"))
    migration = ScriptDirectory.from_config(Config("alembic.ini")).get_revision("afa05deda3c9")
    try:
        await migration.module._recover_writes(await db.connection())
    finally:
        await db.rollback()


async def test_renaming_a_flagged_fact_keeps_the_redo(api: Api, world: World) -> None:
    source = await note(world.owner, world.general, "Event budget table")
    fact = await world.owner.client.post(
        "/memory/items",
        json={"kind": "fact", "body": "The budget is 4000 euros.", "evidence_ids": [source["id"]]},
    )
    assert fact.status_code == 201, fact.text
    fact_id = fact.json()["id"]
    editor_token, _ = await api.token(world.editor, read_only=False)
    flagged = await editor_token.post(f"/memory/items/{fact_id}/redo", json={"note": "Wrong."})
    assert flagged.status_code == 200, flagged.text

    # A token renames the fact or changes its labels: the text it was asked to redo stays.
    for change in ({"title": "Budget"}, {"labels": ["budget"]}):
        response = await editor_token.patch(f"/memory/items/{fact_id}", json=change)
        assert response.status_code == 200, response.text
        assert (await fact_summary(world.viewer.client, fact_id))["needs_redo"] is True

    response = await editor_token.patch(
        f"/memory/items/{fact_id}", json={"body": "The budget is 4500 euros."}
    )
    assert response.status_code == 200, response.text
    assert (await fact_summary(world.viewer.client, fact_id))["needs_redo"] is False


async def test_rewriting_a_fact_takes_its_evidence_as_it_is_now(world: World) -> None:
    source = await note(world.owner, world.general, "Event budget table")
    fact = await world.owner.client.post(
        "/memory/items",
        json={"kind": "fact", "body": "The budget is 4000 euros.", "evidence_ids": [source["id"]]},
    )
    assert fact.status_code == 201, fact.text
    fact_id = fact.json()["id"]
    await edit(world.owner.client, source["id"], "Budget for the event is 5000 euros.")
    assert (await fact_summary(world.viewer.client, fact_id))["possibly_stale"] is True

    await edit(world.owner.client, fact_id, "The budget is 5000 euros.")
    assert (await fact_summary(world.viewer.client, fact_id))["possibly_stale"] is False
    item = (await world.viewer.client.get(f"/memory/items/{fact_id}")).json()
    assert item["evidence_changed"] is False
    assert [entry["changed"] for entry in item["evidence"]] == [False]

    # A change of the evidence after the rewrite flags it again.
    await edit(world.owner.client, source["id"], "Budget for the event is 6000 euros.")
    assert (await fact_summary(world.viewer.client, fact_id))["possibly_stale"] is True


async def test_a_rename_after_a_redo_does_not_do_it(world: World) -> None:
    page = await summary_page(world)
    # The text is stored, a redo is asked, the page is renamed: the rename brings the stored
    # text into the memory, written before the redo was asked.
    await store(page["id"], ["Budget for the event is 4500 euros."])
    flagged = await world.editor.client.post(f"/pages/{page['id']}/summary/redo", json={})
    assert flagged.status_code == 200, flagged.text
    renamed = await world.owner.client.patch(f"/pages/{page['id']}", json={"title": "Digest"})
    assert renamed.status_code == 200, renamed.text
    assert (await summary(world.viewer.client, page["id"]))["needs_redo"] is True
    await run_job(page["id"])
    assert (await summary(world.viewer.client, page["id"]))["needs_redo"] is True

    await settle(page["id"], ["Budget for the event is 4600 euros."])
    assert (await summary(world.viewer.client, page["id"]))["needs_redo"] is False


async def test_a_formatting_save_after_a_redo_does_not_do_it(world: World) -> None:
    page = await summary_page(world)
    # The text is stored, a redo is asked, then a save leaves the text as it is (formatting)
    # before the mirror catches up: the text was still written before the redo was asked.
    await store(page["id"], ["Budget for the event is 4500 euros."])
    flagged = await world.editor.client.post(f"/pages/{page['id']}/summary/redo", json={})
    assert flagged.status_code == 200, flagged.text
    await store(page["id"], ["Budget for the event is 4500 euros."])
    await run_job(page["id"])
    assert (await summary(world.viewer.client, page["id"]))["needs_redo"] is True

    await settle(page["id"], ["Budget for the event is 4600 euros."])
    assert (await summary(world.viewer.client, page["id"]))["needs_redo"] is False


async def test_removing_a_changed_source_keeps_the_page_stale(api: Api, world: World) -> None:
    source = await note(world.owner, world.general, "Event budget table")
    other = await note(world.owner, world.general, "Venue table")
    page = await summary_page(world)
    _, token = await api.token(world.editor, read_only=False)
    async with connect(token["token"]) as mcp:
        await ok(mcp, "set_derived_from", page_id=page["id"], source_ids=[source["id"]])
        await edit(world.owner.client, source["id"], "Budget for the event is 5000 euros.")
        assert (await summary(world.viewer.client, page["id"]))["possibly_stale"] is True

        # The agent removes the changed source, then links it again as it is now: the page
        # was still written before it changed.
        removed = await ok(mcp, "set_derived_from", page_id=page["id"], source_ids=[other["id"]])
        assert removed.data["possibly_stale"] is True
        again = await ok(
            mcp, "set_derived_from", page_id=page["id"], source_ids=[source["id"], other["id"]]
        )
        assert again.data["possibly_stale"] is True
    assert (await summary(world.viewer.client, page["id"]))["possibly_stale"] is True

    # Only a rewrite or a person clears it.
    await settle(page["id"], ["Budget for the event is 5000 euros."])
    assert (await summary(world.viewer.client, page["id"]))["possibly_stale"] is False
    await edit(world.owner.client, source["id"], "Budget for the event is 6000 euros.")
    cleared = await set_sources(world.editor.client, page["id"])
    assert cleared.json()["possibly_stale"] is True
    confirmed = await world.editor.client.post(
        f"/pages/{page['id']}/summary/confirm", json={"revision": cleared.json()["revision"]}
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["possibly_stale"] is False


async def test_a_source_that_changed_before_it_was_linked_makes_the_page_stale(
    api: Api, world: World
) -> None:
    source = await note(world.owner, world.general, "Event budget table")
    page = await summary_page(world)
    # The source changes after the page was written, before the agent names it.
    await edit(world.owner.client, source["id"], "Budget for the event is 5000 euros.")
    _, token = await api.token(world.editor, read_only=False)
    async with connect(token["token"]) as mcp:
        linked = await ok(mcp, "set_derived_from", page_id=page["id"], source_ids=[source["id"]])
        assert linked.data["possibly_stale"] is True

    # Written again, the page takes it as it is now.
    await settle(page["id"], ["Budget for the event is 5000 euros."])
    assert (await summary(world.viewer.client, page["id"]))["possibly_stale"] is False
    unchanged = await note(world.owner, world.general, "Venue table")
    await settle(page["id"], ["Budget for the event is 5000 euros, venue included."])
    response = await set_sources(world.editor.client, page["id"], source["id"], unchanged["id"])
    assert response.status_code == 200, response.text
    assert response.json()["possibly_stale"] is False


async def test_a_page_written_before_the_upgrade_is_not_rewritten_by_a_rename(
    world: World, db: AsyncSession
) -> None:
    source = await note(world.owner, world.general, "Event budget table")
    page = await summary_page(world)
    mirror_id = (await summary(world.owner.client, page["id"]))["item_id"]
    # As before the upgrade: nothing says when the text was written, until it backfills it.
    await db.execute(
        text("UPDATE memory_items SET written_at = NULL WHERE id = :i"), {"i": mirror_id}
    )
    migration = ScriptDirectory.from_config(Config("alembic.ini")).get_revision("5d2b8e41c7a3")
    await db.execute(text(migration.module.WRITTEN_BEFORE))
    await db.commit()

    # The source changes, then the page is renamed before the source is linked.
    await edit(world.owner.client, source["id"], "Budget for the event is 5000 euros.")
    renamed = await world.owner.client.patch(f"/pages/{page['id']}", json={"title": "Digest"})
    assert renamed.status_code == 200, renamed.text
    linked = await set_sources(world.owner.client, page["id"], source["id"])
    assert linked.status_code == 200, linked.text
    assert linked.json()["possibly_stale"] is True


async def test_an_agent_search_under_a_level_loads_no_source_above_it(
    world: World, agent: ScriptedAgent
) -> None:
    source = await note(world.owner, world.general, "Board minutes", level_rank=20)
    page = await create(world.owner, world.general, "Falcon digest", level_rank=0)
    await settle(page["id"], ["Falcon count in the north tower is twelve."])
    assert (await set_sources(world.owner.client, page["id"], source["id"])).is_success
    await run_jobs()
    results: list[str] = []

    def answer(body: dict) -> str:
        results.extend(tool_results(body))
        return "Twelve falcons [1]."

    agent.script = [("", [("search", {"query": "falcon north tower", "max_level": 0})]), answer]
    await ask_stream(world.owner.client, "How many falcons?", workspace_id=world.acme)
    [result] = results
    assert "Falcon digest" in result
    assert "Board minutes" not in result
    assert source["id"] not in result


async def test_mcp_names_the_level_of_each_source(api: Api, world: World) -> None:
    public = await note(world.owner, world.general, "Event budget table", level_rank=0)
    secret = await note(world.owner, world.general, "Board minutes", level_rank=20)
    page = await summary_page(world)
    response = await set_sources(world.owner.client, page["id"], public["id"], secret["id"])
    assert response.status_code == 200, response.text
    levels = {
        level["rank"]: level["name"]
        for level in (await world.owner.client.get(f"/workspaces/{world.acme}/levels")).json()
    }
    _, token = await api.token(world.owner, read_only=False)
    async with connect(token["token"]) as mcp:
        read = await ok(mcp, "get_page", id=page["id"])
    ranks = {entry["title"]: entry["level"]["rank"] for entry in read.data["page"]["derived_from"]}
    assert ranks == {"Event budget table": 0, "Board minutes": 20}
    assert f"Board minutes [{levels[20]}] syna://" in read.text
    assert f"Event budget table [{levels[0]}] syna://" in read.text


@pytest.mark.parametrize("target", ["page", "fact"])
async def test_a_summary_answer_rereads_access_after_its_write(
    world: World, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    source = await note(world.owner, world.general, "Event budget table")
    page = await summary_page(world)
    if target == "page":
        url = f"/pages/{page['id']}/summary/redo"
        revoke = (f"/pages/{page['id']}/level", {"level_rank": 20})
    else:
        fact = await world.owner.client.post(
            "/memory/items",
            json={"kind": "fact", "body": "Budget is 4000.", "evidence_ids": [source["id"]]},
        )
        assert fact.status_code == 201, fact.text
        url = f"/memory/items/{fact.json()['id']}/redo"
        revoke = (f"/memory/items/{fact.json()['id']}/level", {"level_rank": 20})
    # The page or the fact is raised above the editor's clearance once the flag is stored,
    # before the answer is read.
    armed = False
    request_redo = derivations.request_redo
    commit = AsyncSession.commit

    def arm(*args, **kwargs) -> None:
        nonlocal armed
        request_redo(*args, **kwargs)
        armed = True

    async def commit_then_revoke(self: AsyncSession) -> None:
        nonlocal armed
        await commit(self)
        if armed:
            armed = False
            path, body = revoke
            raised = await world.owner.client.put(path, json=body)
            assert raised.status_code == 200, raised.text

    monkeypatch.setattr(derivations, "request_redo", arm)
    monkeypatch.setattr(AsyncSession, "commit", commit_then_revoke)
    response = await world.editor.client.post(url, json={"note": "Check the table."})
    assert response.status_code == 404, response.text
    assert "Check the table" not in response.text


@pytest.mark.parametrize("target", ["page", "fact"])
async def test_a_summary_answer_is_withheld_from_a_token_revoked_after_its_write(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    source = await note(world.owner, world.general, "Event budget table")
    page = await summary_page(world)
    assert (await set_sources(world.owner.client, page["id"], source["id"])).is_success
    if target == "page":
        url = f"/pages/{page['id']}/summary/redo"
    else:
        fact = await world.owner.client.post(
            "/memory/items",
            json={"kind": "fact", "body": "Budget is 4000.", "evidence_ids": [source["id"]]},
        )
        assert fact.status_code == 201, fact.text
        url = f"/memory/items/{fact.json()['id']}/redo"
    client, credential = await api.token(world.editor, read_only=False)
    armed = False
    request_redo = derivations.request_redo
    commit = AsyncSession.commit

    def arm(*args, **kwargs) -> None:
        nonlocal armed
        request_redo(*args, **kwargs)
        armed = True

    async def commit_then_revoke(self: AsyncSession) -> None:
        nonlocal armed
        await commit(self)
        if armed:
            armed = False
            revoked = await world.editor.client.delete(f"/auth/tokens/{credential['id']}")
            assert revoked.status_code == 204, revoked.text

    monkeypatch.setattr(derivations, "request_redo", arm)
    monkeypatch.setattr(AsyncSession, "commit", commit_then_revoke)
    response = await client.post(url, json={"note": "Check the table."})
    assert response.status_code == 401, response.text
    assert "Check the table" not in response.text
    assert "Event budget table" not in response.text


@pytest.mark.parametrize("target", ["page", "fact"])
async def test_a_person_confirms_only_the_warning_they_saw(
    api: Api, world: World, target: str
) -> None:
    source = await note(world.owner, world.general, "Event budget table")
    page = await summary_page(world)
    if target == "page":
        assert (await set_sources(world.owner.client, page["id"], source["id"])).is_success
        base = f"/pages/{page['id']}/summary"
        tool = {"page_id": page["id"]}
    else:
        fact = await world.owner.client.post(
            "/memory/items",
            json={"kind": "fact", "body": "Budget is 4000.", "evidence_ids": [source["id"]]},
        )
        assert fact.status_code == 201, fact.text
        base = f"/memory/items/{fact.json()['id']}"
        tool = {"fact_id": fact.json()["id"]}
    _, token = await api.token(world.editor, read_only=False)
    async with connect(token["token"]) as mcp:
        await ok(mcp, "flag_needs_redo", note="The table changed.", **tool)
        seen = await world.editor.client.get(f"{base}/summary" if target == "fact" else base)
        revision = seen.json()["revision"]

        # Asked again meanwhile: the warning the person saw is not the one there is.
        await ok(mcp, "flag_needs_redo", note="And the venue too.", **tool)
    refused = await world.editor.client.post(f"{base}/confirm", json={"revision": revision})
    assert refused.status_code == 409, refused.text
    current = await world.editor.client.get(f"{base}/summary" if target == "fact" else base)
    revision = current.json()["revision"]

    # A source changed since it was shown: also refused.
    await edit(world.owner.client, source["id"], "Budget for the event is 5000 euros.")
    refused = await world.editor.client.post(f"{base}/confirm", json={"revision": revision})
    assert refused.status_code == 409, refused.text
    current = await world.editor.client.get(f"{base}/summary" if target == "fact" else base)
    assert current.json()["possibly_stale"] is True
    confirmed = await world.editor.client.post(
        f"{base}/confirm", json={"revision": current.json()["revision"]}
    )
    assert confirmed.status_code == 200, confirmed.text
    assert (confirmed.json()["needs_redo"], confirmed.json()["possibly_stale"]) == (False, False)


async def test_two_editors_never_overwrite_each_others_sources(world: World) -> None:
    budget = await note(world.owner, world.general, "Event budget table")
    venue = await note(world.owner, world.general, "Venue table")
    page = await summary_page(world)
    revision = (await summary(world.editor.client, page["id"]))["revision"]
    url = f"/pages/{page['id']}/summary/sources"
    first = await world.editor.client.put(
        url, json={"source_ids": [budget["id"]], "revision": revision}
    )
    assert first.status_code == 200, first.text
    second = await world.owner.client.put(
        url, json={"source_ids": [venue["id"]], "revision": revision}
    )
    assert second.status_code == 409, second.text
    kept = await summary(world.owner.client, page["id"])
    assert [entry["item_id"] for entry in kept["derived_from"]] == [budget["id"]]


async def test_sources_chosen_for_an_older_text_are_never_saved(world: World) -> None:
    budget = await note(world.owner, world.general, "Event budget table")
    page = await summary_page(world)
    revision = (await summary(world.editor.client, page["id"]))["revision"]
    # Someone rewrites the page meanwhile, without touching what it was derived from.
    await settle(page["id"], ["The venue is booked for May."])
    response = await world.editor.client.put(
        f"/pages/{page['id']}/summary/sources",
        json={"source_ids": [budget["id"]], "revision": revision},
    )
    assert response.status_code == 409, response.text
    assert (await summary(world.owner.client, page["id"]))["derived_from"] == []


async def test_confirming_never_waits_for_a_source_being_changed(world: World) -> None:
    source = await note(world.owner, world.general, "Event budget table")
    page = await summary_page(world)
    assert (await set_sources(world.owner.client, page["id"], source["id"])).is_success
    await edit(world.owner.client, source["id"], "The budget is now 5000 euros.")
    shown = await summary(world.owner.client, page["id"])
    assert shown["possibly_stale"] is True
    async with SessionLocal() as other:
        # Another request is changing the source, its row locked until it commits.
        await other.execute(
            text("SELECT id FROM memory_items WHERE id = :id FOR UPDATE"), {"id": source["id"]}
        )
        confirmed = await asyncio.wait_for(
            world.owner.client.post(
                f"/pages/{page['id']}/summary/confirm", json={"revision": shown["revision"]}
            ),
            timeout=10,
        )
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json()["possibly_stale"] is False
        await other.execute(
            text("UPDATE memory_items SET content_hash = 'changed meanwhile' WHERE id = :id"),
            {"id": source["id"]},
        )
        await other.commit()
    # The change committed after the confirmation flags the page again.
    assert (await summary(world.owner.client, page["id"]))["possibly_stale"] is True


async def test_the_evidence_of_a_fact_is_corrected_under_the_rules_of_facts(
    api: Api, world: World
) -> None:
    budget = await note(world.owner, world.general, "Event budget table")
    venue = await note(world.owner, world.general, "Venue table")
    board = await note(world.owner, world.general, "Board minutes", level_rank=10)
    elsewhere = await note(world.owner, world.secret, "Secret table")
    fact = await world.owner.client.post(
        "/memory/items",
        json={"kind": "fact", "body": "Budget is 4000.", "evidence_ids": [budget["id"]]},
    )
    assert fact.status_code == 201, fact.text
    fact_id = fact.json()["id"]
    url = f"/memory/items/{fact_id}/summary/sources"

    assert (
        await world.viewer.client.put(url, json={"source_ids": [venue["id"]]})
    ).status_code == 403
    # Another project, or above the level of the fact: it would be read by who cannot read it.
    for wrong in (elsewhere, board):
        response = await world.owner.client.put(url, json={"source_ids": [wrong["id"]]})
        assert response.status_code == 422, response.text
    response = await world.editor.client.put(url, json={"source_ids": [budget["id"], venue["id"]]})
    assert response.status_code == 200, response.text
    assert {entry["item_id"] for entry in response.json()["derived_from"]} == {
        budget["id"],
        venue["id"],
    }
    assert response.json()["possibly_stale"] is False

    # An agent removes evidence that changed after the fact was written: it stays flagged.
    await edit(world.owner.client, venue["id"], "The venue holds 300 people.")
    _, token = await api.token(world.editor, read_only=False)
    async with connect(token["token"]) as mcp:
        corrected = await ok(mcp, "set_derived_from", fact_id=fact_id, source_ids=[budget["id"]])
        assert [entry["id"] for entry in corrected.data["derived_from"]] == [budget["id"]]
        assert corrected.data["possibly_stale"] is True
        both = await call(mcp, "set_derived_from", page_id=fact_id, fact_id=fact_id, source_ids=[])
        assert both.error["code"] == "request.invalid"
    item = (await world.viewer.client.get(f"/memory/items/{fact_id}")).json()
    assert [entry["id"] for entry in item["evidence"]] == [budget["id"]]


async def test_correcting_evidence_never_deadlocks_with_a_change_of_it(world: World) -> None:
    budget = await note(world.owner, world.general, "Event budget table")
    venue = await note(world.owner, world.general, "Venue table")
    fact = await world.owner.client.post(
        "/memory/items",
        json={"kind": "fact", "body": "Budget is 4000.", "evidence_ids": [budget["id"]]},
    )
    assert fact.status_code == 201, fact.text
    fact_id = fact.json()["id"]
    lock = text("SELECT id FROM memory_items WHERE id = :i FOR UPDATE")
    async with SessionLocal() as changing:
        # A change of the evidence holds it, then flags the facts derived from it.
        await changing.execute(lock, {"i": budget["id"]})
        correcting = asyncio.create_task(
            world.owner.client.put(
                f"/memory/items/{fact_id}/summary/sources",
                json={"source_ids": [budget["id"], venue["id"]]},
            )
        )
        await wait_until_blocked(correcting)
        await changing.execute(text("SET LOCAL lock_timeout = '3s'"))
        await changing.execute(lock, {"i": fact_id})
        await changing.commit()
    response = await correcting
    assert response.status_code == 200, response.text
    assert {entry["item_id"] for entry in response.json()["derived_from"]} == {
        budget["id"],
        venue["id"],
    }


async def test_a_flagged_verified_summary_is_cited_as_unverified(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    chat = install_models(monkeypatch)
    source = await note(world.owner, world.general, "Heron census")
    page = await create(world.owner, world.general, "Heron digest", level_rank=0)
    await settle(page["id"], ["Heron count in the west marsh is forty."])
    assert (await set_sources(world.owner.client, page["id"], source["id"])).is_success
    assert (await world.owner.client.post(f"/pages/{page['id']}/verification")).is_success
    flagged = await world.editor.client.post(f"/pages/{page['id']}/summary/redo", json={})
    assert flagged.status_code == 200, flagged.text
    await run_jobs()

    chat.reply = "The west marsh counts forty herons [1]."
    turn = await ask(world.viewer.client, "How many herons in the west marsh?")
    cited = {entry["title"]: entry for entry in turn["sources"]}
    assert cited["Heron digest"]["needs_redo"] is True
    assert cited["Heron digest"]["verification_state"] == "unverified"
    # The search shows it as Ask cites it.
    hits = (await search(world.viewer.client, "herons west marsh"))["hits"]
    [digest] = [hit for hit in hits if hit["page_id"] == page["id"]]
    assert digest["page_verification"] == "unverified"
    _, token = await api.token(world.owner, read_only=False)
    async with connect(token["token"]) as mcp:
        answered = await ok(mcp, "ask", question="How many herons in the west marsh?")
    entry = next(s for s in answered.data["sources"] if s["title"] == "Heron digest")
    assert entry["verification_state"] == "unverified"


async def test_a_flagged_summary_never_crowds_its_source_out_of_ask(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    chat = install_models(monkeypatch)
    source = await world.owner.client.post(
        "/memory/items",
        json={
            "project_id": world.general,
            "title": "Heron census",
            "body": "Heron census: the west marsh counts thirty-five herons.",
            "level_rank": 0,
        },
    )
    assert source.status_code == 201, source.text
    page = await create(world.owner, world.general, "Heron digest", level_rank=0)
    filler = " ".join(["Reeds and water along the west marsh paths."] * 22)
    await settle(
        page["id"],
        *[
            [f"Heron count in the west marsh, part {part}: forty herons. {filler}"]
            for part in range(12)
        ],
    )
    assert (await set_sources(world.owner.client, page["id"], source.json()["id"])).is_success
    assert (await world.owner.client.post(f"/pages/{page['id']}/verification")).is_success
    flagged = await world.editor.client.post(f"/pages/{page['id']}/summary/redo", json={})
    assert flagged.status_code == 200, flagged.text
    await run_jobs()

    chat.reply = "The west marsh counts thirty-five herons [1]."
    await ask(world.viewer.client, "How many herons in the west marsh?")
    titles = [title for _, title, _ in chat.sources_of(chat.prompts()[-1])]
    assert "Heron census" in titles
    assert titles.index("Heron census") < titles.index("Heron digest")


async def test_a_flagged_summary_keeps_its_place_among_unrelated_passages(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    chat = install_models(monkeypatch)
    page = await create(world.owner, world.general, "Heron digest", level_rank=0)
    await settle(page["id"], ["Heron count in the west marsh: forty herons, counted in spring."])
    flagged = await world.editor.client.post(f"/pages/{page['id']}/summary/redo", json={})
    assert flagged.status_code == 200, flagged.text
    # A weaker match that the digest was not written from.
    weaker = await world.owner.client.post(
        "/memory/items",
        json={
            "project_id": world.general,
            "title": "Marsh paths",
            "body": "The west marsh paths reopen in spring.",
            "level_rank": 0,
        },
    )
    assert weaker.status_code == 201, weaker.text
    await run_jobs()

    chat.reply = "The west marsh counts forty herons [1]."
    await ask(world.viewer.client, "How many herons in the west marsh?")
    titles = [title for _, title, _ in chat.sources_of(chat.prompts()[-1])]
    assert titles.index("Heron digest") < titles.index("Marsh paths")


async def test_a_public_link_shows_the_flags_and_nothing_behind_them(
    api: Api, world: World
) -> None:
    source = await note(world.owner, world.general, "Board minutes")
    page = await summary_page(world)
    assert (await set_sources(world.owner.client, page["id"], source["id"])).is_success
    await allow(world)
    token = (await publish(world.editor, page["id"]))["link"]["token"]
    anonymous = api.client()
    shown = (await read(anonymous, token)).json()
    assert (shown["needs_redo"], shown["possibly_stale"]) == (False, False)

    flagged = await world.editor.client.post(
        f"/pages/{page['id']}/summary/redo", json={"note": "Ask Board about the totals."}
    )
    assert flagged.status_code == 200, flagged.text
    await edit(world.owner.client, source["id"], "The board moved the date.")
    response = await read(anonymous, token)
    assert (response.json()["needs_redo"], response.json()["possibly_stale"]) == (True, True)
    assert "Ask Board" not in response.text
    assert source["id"] not in response.text
    assert "Board minutes" not in response.text


async def test_a_published_site_shows_the_flags_and_nothing_behind_them(
    api: Api, world: World
) -> None:
    source = await note(world.owner, world.general, "Board minutes")
    page = await summary_page(world)
    assert (await set_sources(world.owner.client, page["id"], source["id"])).is_success
    await allow(world)
    await publish_site(world, root_id=page["id"])
    anonymous = api.client()
    item = (await anonymous.get(PUBLIC)).json()["item"]
    assert (item["needs_redo"], item["possibly_stale"]) == (False, False)

    flagged = await world.editor.client.post(
        f"/pages/{page['id']}/summary/redo", json={"note": "Ask Board about the totals."}
    )
    assert flagged.status_code == 200, flagged.text
    await edit(world.owner.client, source["id"], "The board moved the date.")
    response = await anonymous.get(f"{PUBLIC}/items/{page['id']}")
    assert response.status_code == 200, response.text
    assert (response.json()["needs_redo"], response.json()["possibly_stale"]) == (True, True)
    assert "Ask Board" not in response.text
    assert source["id"] not in response.text
    assert "Board minutes" not in response.text


async def test_an_agent_never_approves_a_fact_after_changing_its_evidence(
    api: Api, world: World
) -> None:
    queue = await api.create_project(
        world.owner, world.acme, "Queue", fact_review_mode="queue", level_rank=0
    )
    budget = await note(world.owner, queue["id"], "Event budget table")
    venue = await note(world.owner, queue["id"], "Venue table")
    created = await world.owner.client.post(
        "/memory/items",
        json={
            "kind": "fact",
            "project_id": queue["id"],
            "body": "Budget is 4000.",
            "evidence_ids": [budget["id"]],
        },
    )
    assert created.status_code == 201, created.text
    fact_id = created.json()["id"]
    assert created.json()["review_status"] == "approved"
    before = (await fact_summary(world.owner.client, fact_id))["revision"]
    assert before

    _, token = await api.token(world.editor, read_only=False)
    async with connect(token["token"]) as mcp:
        await ok(mcp, "set_derived_from", fact_id=fact_id, source_ids=[venue["id"]])
    # A person adds to it after the agent, keeping what the agent added.
    kept = await world.owner.client.put(
        f"/memory/items/{fact_id}/summary/sources",
        json={"source_ids": [venue["id"], budget["id"]]},
    )
    assert kept.status_code == 200, kept.text
    async with connect(token["token"]) as mcp:
        listed = await ok(mcp, "list_review_items", project_id=queue["id"])
        [waiting] = [item for item in listed.data["items"] if item["id"] == fact_id]
        own = await call(
            mcp, "approve_fact", id=fact_id, review_revision=waiting["review_revision"]
        )
    assert own.error["code"] == "fact.self_review"
    # A revision listed before the change does not approve the fact as it is now.
    old = created.json()["review_revision"]
    assert old != waiting["review_revision"]
    response = await world.owner.client.post(
        f"/memory/items/{fact_id}/review", json={"decision": "approve", "review_revision": old}
    )
    assert response.status_code == 409, response.text
    response = await world.owner.client.post(
        f"/memory/items/{fact_id}/review",
        json={"decision": "approve", "review_revision": waiting["review_revision"]},
    )
    assert response.status_code == 200, response.text


async def test_only_a_person_approves_a_fact_an_agent_reworked(api: Api, world: World) -> None:
    queue = await api.create_project(
        world.owner, world.acme, "Queue", fact_review_mode="queue", level_rank=0
    )
    budget = await note(world.owner, queue["id"], "Event budget table")
    venue = await note(world.owner, queue["id"], "Venue table")
    created = await world.owner.client.post(
        "/memory/items",
        json={
            "kind": "fact",
            "project_id": queue["id"],
            "body": "Budget is 4000.",
            "evidence_ids": [budget["id"]],
        },
    )
    assert created.status_code == 201, created.text
    fact_id = created.json()["id"]
    _, editor_token = await api.token(world.editor, read_only=False)
    other, admin_token = await api.token(world.admin, read_only=False)
    async with connect(editor_token["token"]) as mcp:
        await ok(mcp, "set_derived_from", fact_id=fact_id, source_ids=[venue["id"]])

    # Another editor's agent cannot approve it back, over MCP or the API.
    waiting = (await world.owner.client.get(f"/memory/items/{fact_id}")).json()
    assert waiting["review_status"] == "pending"
    decision = {"decision": "approve", "review_revision": waiting["review_revision"]}
    async with connect(admin_token["token"]) as mcp:
        refused = await call(
            mcp, "approve_fact", id=fact_id, **{"review_revision": waiting["review_revision"]}
        )
    assert refused.error["code"] == "fact.person_review_required"
    response = await other.post(f"/memory/items/{fact_id}/review", json=decision)
    assert response.status_code == 403, response.text
    assert (await world.viewer.client.get(f"/memory/items/{fact_id}")).status_code == 404
    response = await world.admin.client.post(f"/memory/items/{fact_id}/review", json=decision)
    assert response.status_code == 200, response.text

    # A fact waiting with a redo asked of it waits for a person too.
    async with connect(editor_token["token"]) as mcp:
        added = await ok(
            mcp,
            "add_fact",
            project_id=queue["id"],
            text="Venue holds 300.",
            evidence_ids=[venue["id"]],
        )
    added_id = added.data["item"]["id"]
    asked = await world.owner.client.post(f"/memory/items/{added_id}/redo", json={})
    assert asked.status_code == 200, asked.text
    pending = (await world.owner.client.get(f"/memory/items/{added_id}")).json()
    response = await other.post(
        f"/memory/items/{added_id}/review",
        json={"decision": "approve", "review_revision": pending["review_revision"]},
    )
    assert response.status_code == 403, response.text
    assert response.json()["code"] == "fact.person_review_required"


async def test_a_fact_corrected_while_reviewed_is_set_against_its_evidence_as_it_is(
    api: Api, world: World
) -> None:
    queue = await api.create_project(
        world.owner, world.acme, "Queue", fact_review_mode="queue", level_rank=0
    )
    source = await note(world.owner, queue["id"], "Event budget table")
    _, token = await api.token(world.editor, read_only=False)
    async with connect(token["token"]) as mcp:
        added = await ok(
            mcp,
            "add_fact",
            project_id=queue["id"],
            text="Budget is 4000.",
            evidence_ids=[source["id"]],
        )
    fact_id = added.data["item"]["id"]
    await edit(world.owner.client, source["id"], "The budget is now 5000 euros.")
    waiting = (await world.owner.client.get(f"/memory/items/{fact_id}")).json()
    assert (waiting["review_status"], waiting["evidence_changed"]) == ("pending", True)

    response = await world.owner.client.post(
        f"/memory/items/{fact_id}/review",
        json={
            "decision": "approve",
            "review_revision": waiting["review_revision"],
            "body": "Budget is 5000.",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["evidence_changed"] is False
    assert (await fact_summary(world.viewer.client, fact_id))["possibly_stale"] is False


async def test_a_fact_stays_flagged_after_its_changed_evidence_is_removed(world: World) -> None:
    budget = await note(world.owner, world.general, "Event budget table")
    venue = await note(world.owner, world.general, "Venue table")
    fact = await world.owner.client.post(
        "/memory/items",
        json={
            "kind": "fact",
            "body": "Budget is 4000.",
            "evidence_ids": [budget["id"], venue["id"]],
        },
    )
    assert fact.status_code == 201, fact.text
    fact_id = fact.json()["id"]
    await edit(world.owner.client, budget["id"], "The budget is now 5000 euros.")
    response = await world.owner.client.put(
        f"/memory/items/{fact_id}/summary/sources", json={"source_ids": [venue["id"]]}
    )
    assert response.status_code == 200, response.text
    assert response.json()["possibly_stale"] is True
    # What it still names changes and changes back: the removed change still stands, also
    # for the review of the fact.
    await edit(world.owner.client, venue["id"], "The venue holds 300 people.")
    await edit(world.owner.client, venue["id"], "Body of Venue table")
    assert (await fact_summary(world.viewer.client, fact_id))["possibly_stale"] is True
    item = (await world.owner.client.get(f"/memory/items/{fact_id}")).json()
    assert item["evidence_changed"] is True


async def test_a_fact_keeps_the_audience_of_evidence_removed_from_it(
    db: AsyncSession, world: World
) -> None:
    private = await note(world.owner, world.general, "Salary talk")
    public = await note(world.owner, world.general, "Offer letter")
    workspace_id = uuid.UUID(world.acme)
    members = (
        await audiences.create_audience(db, workspace_id, [world.owner.id, world.editor.id])
    ).id
    await memory_service.set_audience(db, [uuid.UUID(private["id"])], members)
    await db.commit()
    fact = await world.owner.client.post(
        "/memory/items",
        json={
            "kind": "fact",
            "body": "Ada got an offer.",
            "evidence_ids": [private["id"], public["id"]],
        },
    )
    assert fact.status_code == 201, fact.text
    fact_id = fact.json()["id"]
    assert fact.json()["audience_id"] == str(members)
    response = await world.owner.client.put(
        f"/memory/items/{fact_id}/summary/sources", json={"source_ids": [public["id"]]}
    )
    assert response.status_code == 200, response.text

    # What it still names becomes private to others: the fact never reaches them.
    others = (
        await audiences.create_audience(db, workspace_id, [world.owner.id, world.viewer.id])
    ).id
    await db.commit()
    with pytest.raises(RuleViolation, match="different audiences"):
        await memory_service.set_audience(db, [uuid.UUID(public["id"])], others)
    await db.rollback()
    await memory_service.set_audience(db, [uuid.UUID(public["id"])], others, retire_conflicts=True)
    await db.commit()
    assert (await world.viewer.client.get(f"/memory/items/{fact_id}")).status_code == 404
    assert (await world.owner.client.get(f"/memory/items/{fact_id}")).status_code == 404


async def test_purging_a_changed_source_leaves_its_summary_possibly_stale(
    world: World, db: AsyncSession
) -> None:
    source = await note(world.owner, world.general, "Event budget table")
    page = await summary_page(world)
    assert (await set_sources(world.owner.client, page["id"], source["id"])).is_success
    await edit(world.owner.client, source["id"], "The budget is now 5000 euros.")
    assert (await summary(world.viewer.client, page["id"]))["possibly_stale"] is True
    await memory_service.purge_item(db, uuid.UUID(source["id"]))
    await db.commit()
    shown = await summary(world.viewer.client, page["id"])
    assert shown["derived_from"] == []
    assert shown["possibly_stale"] is True


async def test_renaming_a_row_is_no_rewrite_of_it(world: World) -> None:
    database = await create_database(world.owner, world.general, "Events", level_rank=0)
    notes = await add_property(world.owner, database, "Notes", "text")
    row = await create_row(world.owner, database, "Spring fair")
    await run_job(row["id"])
    asked = await world.editor.client.post(
        f"/pages/{row['id']}/summary/redo", json={"note": "Check the budget."}
    )
    assert asked.status_code == 200, asked.text

    for title in ("Spring fair 2027", "Spring fair\n2027", ""):
        await update_row(world.owner, row, {}, title=title)
        await run_job(row["id"])
        assert (await summary(world.viewer.client, row["id"]))["needs_redo"] is True

    await update_row(world.owner, row, {notes["id"]: "Budget is 4000 euros."})
    await run_job(row["id"])
    assert (await summary(world.viewer.client, row["id"]))["needs_redo"] is False


async def test_a_source_only_verified_after_the_summary_is_not_a_change(world: World) -> None:
    source = await note(world.owner, world.general, "Event budget table")
    fact = await world.owner.client.post(
        "/memory/items",
        json={"kind": "fact", "body": "Budget is 4000.", "evidence_ids": [source["id"]]},
    )
    assert fact.status_code == 201, fact.text
    page = await summary_page(world)
    verified = await world.owner.client.put(
        f"/memory/items/{fact.json()['id']}/verified", json={"verified": True}
    )
    assert verified.status_code == 200, verified.text
    linked = await set_sources(world.owner.client, page["id"], fact.json()["id"])
    assert linked.status_code == 200, linked.text
    assert linked.json()["possibly_stale"] is False
    # Its text written again after a page was written is a change for that page.
    other = await summary_page(world, "Monthly digest")
    rewritten = await world.owner.client.patch(
        f"/memory/items/{fact.json()['id']}", json={"body": "Budget is 5000."}
    )
    assert rewritten.status_code == 200, rewritten.text
    relinked = await set_sources(world.owner.client, other["id"], fact.json()["id"])
    assert relinked.status_code == 200, relinked.text
    assert relinked.json()["possibly_stale"] is True


async def test_verifying_a_fact_without_what_was_shown_keeps_its_changed_evidence(
    world: World,
) -> None:
    source = await note(world.owner, world.general, "Event budget table")
    fact = await world.owner.client.post(
        "/memory/items",
        json={"kind": "fact", "body": "Budget is 4000.", "evidence_ids": [source["id"]]},
    )
    assert fact.status_code == 201, fact.text
    fact_id = fact.json()["id"]
    await edit(world.owner.client, source["id"], "The budget is now 5000 euros.")
    verified = await world.owner.client.put(
        f"/memory/items/{fact_id}/verified", json={"verified": True}
    )
    assert verified.status_code == 200, verified.text
    assert verified.json()["evidence_changed"] is True
    shown = await fact_summary(world.viewer.client, fact_id)
    assert shown["possibly_stale"] is True
    detail = (await world.owner.client.get(f"/memory/items/{fact_id}")).json()
    assert [entry["changed"] for entry in detail["evidence"]] == [True]


async def test_a_confirmation_covers_the_sources_the_person_cannot_read(world: World) -> None:
    hidden = await note(world.owner, world.general, "Board minutes", level_rank=20)
    page = await summary_page(world)
    assert (await set_sources(world.owner.client, page["id"], hidden["id"])).is_success
    await edit(world.owner.client, hidden["id"], "The board moved the date.")
    shown = await summary(world.editor.client, page["id"])
    assert (shown["possibly_stale"], shown["derived_from"]) == (True, [])
    # The source the editor cannot read changes again: what they saw no longer holds.
    await edit(world.owner.client, hidden["id"], "The board moved the date again.")
    url = f"/pages/{page['id']}/summary/confirm"
    refused = await world.editor.client.post(url, json={"revision": shown["revision"]})
    assert refused.status_code == 409, refused.text
    shown = await summary(world.editor.client, page["id"])
    confirmed = await world.editor.client.post(url, json={"revision": shown["revision"]})
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["possibly_stale"] is False


async def test_a_revision_is_keyed_by_the_server(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = await summary_page(world)
    before = (await summary(world.viewer.client, page["id"]))["revision"]
    assert (await summary(world.viewer.client, page["id"]))["revision"] == before
    monkeypatch.setattr(get_settings(), "secret_key", SecretStr("another server key"))
    assert (await summary(world.viewer.client, page["id"]))["revision"] != before


async def test_a_stored_rewrite_refuses_sources_chosen_before_it(world: World) -> None:
    budget = await note(world.owner, world.general, "Event budget table")
    page = await summary_page(world)
    revision = (await summary(world.editor.client, page["id"]))["revision"]
    # The new text is stored; its mirror follows a few seconds later.
    await store(page["id"], ["The venue is booked for May."])
    response = await world.editor.client.put(
        f"/pages/{page['id']}/summary/sources",
        json={"source_ids": [budget["id"]], "revision": revision},
    )
    assert response.status_code == 409, response.text


async def test_a_source_renamed_after_the_summary_is_a_change(world: World) -> None:
    source = await note(world.owner, world.general, "Event budget table")
    fact = await world.owner.client.post(
        "/memory/items",
        json={"kind": "fact", "body": "Budget is 4000.", "evidence_ids": [source["id"]]},
    )
    assert fact.status_code == 201, fact.text
    page = await summary_page(world)
    renamed = await world.owner.client.patch(
        f"/memory/items/{fact.json()['id']}", json={"title": "Budget of the spring fair"}
    )
    assert renamed.status_code == 200, renamed.text
    linked = await set_sources(world.owner.client, page["id"], fact.json()["id"])
    assert linked.status_code == 200, linked.text
    assert linked.json()["possibly_stale"] is True


async def test_removing_a_source_page_with_a_stored_edit_keeps_the_summary_stale(
    world: World,
) -> None:
    source = await create(world.owner, world.general, "Budget page", level_rank=0)
    await settle(source["id"], ["Budget for the event is 4000 euros."])
    source_item = (await summary(world.owner.client, source["id"]))["item_id"]
    page = await summary_page(world)
    assert (await set_sources(world.owner.client, page["id"], source_item)).is_success
    shown = await summary(world.editor.client, page["id"])
    # The source page gets new text; its mirror follows later.
    await store(source["id"], ["Budget for the event is 5000 euros."])
    url = f"/pages/{page['id']}/summary/sources"
    refused = await world.editor.client.put(
        url, json={"source_ids": [], "revision": shown["revision"]}
    )
    assert refused.status_code == 409, refused.text
    shown = await summary(world.editor.client, page["id"])
    removed = await world.editor.client.put(
        url, json={"source_ids": [], "revision": shown["revision"]}
    )
    assert removed.status_code == 200, removed.text
    assert removed.json()["possibly_stale"] is True
    await run_job(source["id"])
    assert (await summary(world.viewer.client, page["id"]))["possibly_stale"] is True


async def test_a_rename_taken_in_with_a_stored_edit_dates_the_change_now(world: World) -> None:
    source = await create(world.owner, world.general, "Budget page", level_rank=0)
    await settle(source["id"], ["Budget for the event is 4000 euros."])
    source_item = (await summary(world.owner.client, source["id"]))["item_id"]
    await store(source["id"], ["Budget for the event is 5000 euros."])
    page = await summary_page(world)
    renamed = await world.owner.client.patch(
        f"/pages/{source['id']}", json={"title": "Budget of the spring fair"}
    )
    assert renamed.status_code == 200, renamed.text
    await run_job(source["id"])
    linked = await set_sources(world.owner.client, page["id"], source_item)
    assert linked.status_code == 200, linked.text
    assert linked.json()["possibly_stale"] is True


async def test_a_stored_edit_already_mirrored_by_a_rename_is_no_pending_change(
    world: World,
) -> None:
    source = await create(world.owner, world.general, "Budget page", level_rank=0)
    await settle(source["id"], ["Budget for the event is 4000 euros."])
    source_item = (await summary(world.owner.client, source["id"]))["item_id"]
    page = await summary_page(world)
    assert (await set_sources(world.owner.client, page["id"], source_item)).is_success
    # The new text is stored, then a rename mirrors it at once; its job has not run yet.
    await store(source["id"], ["Budget for the event is 5000 euros."])
    renamed = await world.owner.client.patch(
        f"/pages/{source['id']}", json={"title": "Budget of the spring fair"}
    )
    assert renamed.status_code == 200, renamed.text
    shown = await summary(world.owner.client, page["id"])
    assert shown["possibly_stale"] is True
    confirmed = await world.owner.client.post(
        f"/pages/{page['id']}/summary/confirm", json={"revision": shown["revision"]}
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["possibly_stale"] is False
    removed = await world.owner.client.put(
        f"/pages/{page['id']}/summary/sources",
        json={"source_ids": [], "revision": confirmed.json()["revision"]},
    )
    assert removed.status_code == 200, removed.text
    assert removed.json()["possibly_stale"] is False


async def _renamed_after_edit(world: World, text_now: str) -> tuple[dict, dict, dict]:
    """A summary page of a source page whose stored text a rename took in before its job,
    confirmed since: the source, the page and the confirmed summary."""
    source = await create(world.owner, world.general, "Budget page", level_rank=0)
    await settle(source["id"], ["Budget for the event is 4000 euros."])
    source_item = (await summary(world.owner.client, source["id"]))["item_id"]
    page = await summary_page(world)
    assert (await set_sources(world.owner.client, page["id"], source_item)).is_success
    await store(source["id"], [text_now])
    renamed = await world.owner.client.patch(
        f"/pages/{source['id']}", json={"title": "Budget of the spring fair"}
    )
    assert renamed.status_code == 200, renamed.text
    shown = await summary(world.owner.client, page["id"])
    confirmed = await world.owner.client.post(
        f"/pages/{page['id']}/summary/confirm", json={"revision": shown["revision"]}
    )
    assert confirmed.status_code == 200, confirmed.text
    return source, page, confirmed.json()


async def test_a_stored_edit_of_formatting_taken_in_by_a_rename_is_no_pending_change(
    world: World,
) -> None:
    _, page, confirmed = await _renamed_after_edit(world, "Budget for the event is 4000 euros.")
    removed = await world.owner.client.put(
        f"/pages/{page['id']}/summary/sources",
        json={"source_ids": [], "revision": confirmed["revision"]},
    )
    assert removed.status_code == 200, removed.text
    assert removed.json()["possibly_stale"] is False


async def test_a_source_page_edit_marked_out_of_order_is_still_pending(
    world: World, db: AsyncSession
) -> None:
    source, page, confirmed = await _renamed_after_edit(
        world, "Budget for the event is 5000 euros."
    )
    # An edit whose transaction began earlier is stored with an older mark.
    await db.execute(
        text("UPDATE pages SET memory_sync_requested_at = now() - interval '1 hour' WHERE id = :i"),
        {"i": source["id"]},
    )
    await db.commit()
    removed = await world.owner.client.put(
        f"/pages/{page['id']}/summary/sources",
        json={"source_ids": [], "revision": confirmed["revision"]},
    )
    assert removed.status_code == 409, removed.text


async def test_a_row_renamed_with_new_values_has_no_pending_change(world: World) -> None:
    database = await create_database(world.owner, world.general, "Events", level_rank=0)
    notes = await add_property(world.owner, database, "Notes", "text")
    row = await create_row(world.owner, database, "Spring fair")
    await run_job(row["id"])
    source_item = (await summary(world.owner.client, row["id"]))["item_id"]
    page = await summary_page(world)
    assert (await set_sources(world.owner.client, page["id"], source_item)).is_success
    await update_row(world.owner, row, {notes["id"]: "Budget is 5000 euros."}, title="Fair")
    shown = await summary(world.owner.client, page["id"])
    confirmed = await world.owner.client.post(
        f"/pages/{page['id']}/summary/confirm", json={"revision": shown["revision"]}
    )
    assert confirmed.status_code == 200, confirmed.text
    removed = await world.owner.client.put(
        f"/pages/{page['id']}/summary/sources",
        json={"source_ids": [], "revision": confirmed.json()["revision"]},
    )
    assert removed.status_code == 200, removed.text
    assert removed.json()["possibly_stale"] is False


async def test_an_edit_after_a_refresh_in_one_transaction_is_pending(world: World) -> None:
    source = await create(world.owner, world.general, "Budget page", level_rank=0)
    await settle(source["id"], ["Budget for the event is 4000 euros."])
    source_item = uuid.UUID((await summary(world.owner.client, source["id"]))["item_id"])
    page_id = uuid.UUID(source["id"])
    async with SessionLocal() as session:
        # An edit, a refresh that takes it in (a rename), then another edit.
        await page_mirror.mark_for_sync(session, [page_id])
        assert await page_mirror.sync_page(session, page_id)
        await page_mirror.mark_for_sync(session, [page_id])
        assert (await derivations.contents(session, [source_item]))[source_item][1] is not None
        await session.rollback()


async def test_a_row_renamed_with_new_values_is_mirrored_as_it_is_left(
    world: World, db: AsyncSession
) -> None:
    database = await create_database(world.owner, world.general, "Events", level_rank=0)
    notes = await add_property(world.owner, database, "Notes", "text")
    row = await create_row(world.owner, database, "Spring fair")
    await run_job(row["id"])
    await update_row(world.owner, row, {notes["id"]: "Budget is 5000 euros."}, title="Fair")
    updated_at, mirrored_at = (
        await db.execute(
            text(
                "SELECT p.updated_at, m.source_updated_at FROM pages p JOIN memory_items m"
                " ON m.external_id = p.id::text AND m.kind = 'page' WHERE p.id = :i"
            ),
            {"i": row["id"]},
        )
    ).one()
    assert mirrored_at == updated_at


async def test_pages_marked_together_share_their_mark(world: World) -> None:
    first = await create(world.owner, world.general, "Budget page", level_rank=0)
    second = await create(world.owner, world.general, "Venue page", level_rank=0)
    ids = [uuid.UUID(first["id"]), uuid.UUID(second["id"])]
    async with SessionLocal() as session:
        await page_mirror.mark_for_sync(session, ids)
        marks = set(
            (
                await session.execute(
                    text("SELECT memory_sync_requested_at FROM pages WHERE id = ANY(:ids)"),
                    {"ids": ids},
                )
            ).scalars()
        )
        await session.rollback()
    assert len(marks) == 1


async def test_unlinking_a_source_saved_with_the_same_text_keeps_the_page_current(
    world: World,
) -> None:
    source = await create(world.owner, world.general, "Budget page", level_rank=0)
    await settle(source["id"], ["Budget for the event is 4000 euros."])
    source_item = (await summary(world.owner.client, source["id"]))["item_id"]
    page = await summary_page(world)
    assert (await set_sources(world.owner.client, page["id"], source_item)).is_success
    # Saved again with its text as it was (its formatting changed); its job has not run yet.
    await store(source["id"], ["Budget for the event is 4000 euros."])
    removed = await set_sources(world.owner.client, page["id"])
    assert removed.status_code == 200, removed.text
    assert removed.json()["possibly_stale"] is False
    await run_job(source["id"])
    assert (await summary(world.viewer.client, page["id"]))["possibly_stale"] is False


async def test_an_icon_set_after_a_redo_does_not_do_it(world: World) -> None:
    database = await create_database(world.owner, world.general, "Events", level_rank=0)
    notes = await add_property(world.owner, database, "Notes", "text")
    row = await create_row(world.owner, database, "Spring fair")
    await run_job(row["id"])
    # A value changes, a redo is asked, then the icon is set, all before the job runs.
    await update_row(world.owner, row, {notes["id"]: "Budget is 4000 euros."})
    asked = await world.editor.client.post(f"/pages/{row['id']}/summary/redo", json={})
    assert asked.status_code == 200, asked.text
    await update_row(world.owner, row, {}, icon="🎪")
    await run_job(row["id"])
    assert (await summary(world.viewer.client, row["id"]))["needs_redo"] is True

    await update_row(world.owner, row, {notes["id"]: "Budget is 5000 euros."})
    await run_job(row["id"])
    assert (await summary(world.viewer.client, row["id"]))["needs_redo"] is False


async def _summary_of_source_page(world: World) -> tuple[dict, str, dict]:
    """A source page, its mirror item and a summary page written from it."""
    source = await create(world.owner, world.general, "Budget page", level_rank=0)
    await settle(source["id"], ["Budget for the event is 4000 euros."])
    source_item = (await summary(world.owner.client, source["id"]))["item_id"]
    page = await summary_page(world)
    assert (await set_sources(world.owner.client, page["id"], source_item)).is_success
    return source, source_item, page


async def test_a_stored_source_page_edit_flags_the_summary_before_its_mirror(
    world: World, db: AsyncSession
) -> None:
    source, _, page = await _summary_of_source_page(world)
    fact = await world.owner.client.post(
        "/memory/items",
        json={
            "kind": "fact",
            "body": "Budget is 4000.",
            "evidence_ids": [(await summary(world.owner.client, source["id"]))["item_id"]],
        },
    )
    assert fact.status_code == 201, fact.text
    await store(source["id"], ["Budget for the event is 5000 euros."])
    assert (await summary(world.viewer.client, page["id"]))["possibly_stale"] is True
    assert (await fact_summary(world.viewer.client, fact.json()["id"]))["possibly_stale"] is True
    # Ask ranks it as flagged too.
    page_item = uuid.UUID((await summary(world.viewer.client, page["id"]))["item_id"])
    assert await db.scalar(select(derivations.flagged()).where(MemoryItem.id == page_item))


async def test_purging_a_source_page_with_a_stored_edit_keeps_the_summary_stale(
    world: World,
) -> None:
    source, _, page = await _summary_of_source_page(world)
    await store(source["id"], ["Budget for the event is 5000 euros."])
    trashed = await world.owner.client.delete(f"/pages/{source['id']}")
    assert trashed.is_success, trashed.text
    await run_job(source["id"])
    purged = await world.owner.client.post(f"/pages/{source['id']}/purge")
    assert purged.status_code == 204, purged.text
    shown = await summary(world.viewer.client, page["id"])
    assert (shown["derived_from"], shown["possibly_stale"]) == ([], True)


async def test_a_fact_keeps_the_audience_of_private_evidence_removed_from_it(
    db: AsyncSession, world: World
) -> None:
    salary = await note(world.owner, world.general, "Salary talk")
    offer = await note(world.owner, world.general, "Offer letter")
    members = (
        await audiences.create_audience(
            db, uuid.UUID(world.acme), [world.owner.id, world.editor.id]
        )
    ).id
    await memory_service.set_audience(
        db, [uuid.UUID(salary["id"]), uuid.UUID(offer["id"])], members
    )
    await db.commit()
    fact = await world.owner.client.post(
        "/memory/items",
        json={
            "kind": "fact",
            "body": "Ada got an offer.",
            "evidence_ids": [salary["id"], offer["id"]],
        },
    )
    assert fact.status_code == 201, fact.text
    fact_id = fact.json()["id"]
    response = await world.owner.client.put(
        f"/memory/items/{fact_id}/summary/sources", json={"source_ids": [offer["id"]]}
    )
    assert response.status_code == 200, response.text

    # What it still names becomes readable by the project: the fact stays with the audience.
    await memory_service.set_audience(db, [uuid.UUID(offer["id"])], None)
    await db.commit()
    assert (await world.viewer.client.get(f"/memory/items/{fact_id}")).status_code == 404
    kept = await world.owner.client.get(f"/memory/items/{fact_id}")
    assert kept.json()["audience_id"] == str(members)

    # Written again, its text no longer holds what only the audience read.
    await edit(world.owner.client, fact_id, "Ada got an offer, the letter says.")
    await memory_service.set_audience(db, [uuid.UUID(offer["id"])], members)
    await memory_service.set_audience(db, [uuid.UUID(offer["id"])], None)
    await db.commit()
    assert (await world.viewer.client.get(f"/memory/items/{fact_id}")).status_code == 200


async def test_only_a_person_approves_a_fact_whose_evidence_changed(api: Api, world: World) -> None:
    queue = await api.create_project(
        world.owner, world.acme, "Queue", fact_review_mode="queue", level_rank=0
    )
    source = await note(world.owner, queue["id"], "Event budget table")
    _, editor_token = await api.token(world.editor, read_only=False)
    _, admin_token = await api.token(world.admin, read_only=False)
    async with connect(editor_token["token"]) as mcp:
        added = await ok(
            mcp,
            "add_fact",
            project_id=queue["id"],
            text="Budget is 4000.",
            evidence_ids=[source["id"]],
        )
    fact_id = added.data["item"]["id"]
    await edit(world.owner.client, source["id"], "The budget is now 5000 euros.")
    waiting = (await world.owner.client.get(f"/memory/items/{fact_id}")).json()
    assert (waiting["review_status"], waiting["evidence_changed"]) == ("pending", True)

    # Another person's agent cannot approve what may no longer hold.
    async with connect(admin_token["token"]) as mcp:
        refused = await call(
            mcp, "approve_fact", id=fact_id, review_revision=waiting["review_revision"]
        )
    assert refused.error["code"] == "fact.person_review_required"
    response = await world.admin.client.post(
        f"/memory/items/{fact_id}/review",
        json={"decision": "approve", "review_revision": waiting["review_revision"]},
    )
    assert response.status_code == 200, response.text


async def test_adding_a_page_as_evidence_never_deadlocks_with_its_trash(world: World) -> None:
    budget = await note(world.owner, world.general, "Event budget table")
    page = await summary_page(world, "Budget page")
    page_item = (await summary(world.owner.client, page["id"]))["item_id"]
    fact = await world.owner.client.post(
        "/memory/items",
        json={"kind": "fact", "body": "Budget is 4000.", "evidence_ids": [budget["id"]]},
    )
    assert fact.status_code == 201, fact.text
    fact_id = fact.json()["id"]
    async with SessionLocal() as trashing:
        # Trashing the page holds its project, then takes its mirror out of the memory.
        await trashing.execute(
            text("SELECT id FROM projects WHERE id = :i FOR NO KEY UPDATE"), {"i": world.general}
        )
        correcting = asyncio.create_task(
            world.owner.client.put(
                f"/memory/items/{fact_id}/summary/sources",
                json={"source_ids": [budget["id"], page_item]},
            )
        )
        await wait_until_blocked(correcting)
        await trashing.execute(text("SET LOCAL lock_timeout = '3s'"))
        await trashing.execute(
            text("SELECT id FROM memory_items WHERE id = :i FOR UPDATE"), {"i": page_item}
        )
        await trashing.commit()
    response = await correcting
    assert response.status_code == 200, response.text


async def test_a_flagged_summary_and_its_source_stay_together_at_the_cutoff(
    world: World, db: AsyncSession
) -> None:
    async def item(title: str, body: str, **fields) -> str:
        created = await world.owner.client.post(
            "/memory/items",
            json={
                "project_id": world.general,
                "title": title,
                "body": body,
                "level_rank": 0,
                **fields,
            },
        )
        assert created.status_code == 201, created.text
        return created.json()["id"]

    source = await item("Census sheet", "Census sheet: herons of the marsh, by the rangers.")
    digest = await item(
        "Heron digest",
        "Heron count in the west marsh: forty herons.",
        kind="fact",
        evidence_ids=[source],
    )
    for name in ("North", "South", "East"):
        await item(
            f"{name} paths",
            f"The west marsh {name.lower()} paths reopen in spring; herons nest nearby.",
        )
    # What matches nothing: the words asked stay rare enough to rank by.
    for number in range(24):
        await item(f"Lunch {number}", f"The canteen serves soup number {number} on Fridays.")
    asked = await world.editor.client.post(f"/memory/items/{digest}/redo", json={})
    assert asked.status_code == 200, asked.text
    await run_jobs()

    async def titles(k: int) -> list[str | None]:
        passages = await search_service.retrieve(
            db,
            world.viewer.principal,
            "How many herons in the west marsh?",
            k=k,
            within_ceiling=False,
            rank_verified=True,
        )
        return [passage.title for passage in passages]

    # By relevance: the digest, the three paths, then the census it was written from.
    first, second, third = await titles(3)
    assert (first, second) == ("Census sheet", "Heron digest")
    assert third in ("North paths", "South paths", "East paths")


async def test_flags_read_again_are_given_only_for_a_summary_still_read(
    world: World, db: AsyncSession
) -> None:
    source = await note(world.owner, world.general, "Heron census")
    created = await world.owner.client.post(
        "/memory/items",
        json={
            "project_id": world.general,
            "kind": "fact",
            "body": "Forty herons nest in the west marsh.",
            "level_rank": 0,
            "evidence_ids": [source["id"]],
        },
    )
    assert created.status_code == 201, created.text
    fact_id = uuid.UUID(created.json()["id"])
    asked = await world.editor.client.post(f"/memory/items/{fact_id}/redo", json={})
    assert asked.status_code == 200, asked.text

    seen = await derivations.shown(db, world.viewer.principal, [fact_id], recheck=True)
    assert seen[fact_id].needs_redo is True
    # Above the level the caller limited itself to, the flags are not read.
    capped = await derivations.shown(
        db, world.viewer.principal, [fact_id], max_level_rank=-1, recheck=True
    )
    assert capped == {}

    # Raised above the reader after a search checked it: its flags are no longer theirs.
    await db.execute(
        text("UPDATE memory_items SET level_rank = 20 WHERE id = :id"), {"id": fact_id}
    )
    await db.commit()
    assert await derivations.shown(db, world.viewer.principal, [fact_id], recheck=True) == {}
    owner = await derivations.shown(db, world.owner.principal, [fact_id], recheck=True)
    assert owner[fact_id].needs_redo is True


async def test_search_shows_a_flagged_verified_fact_as_unverified(api: Api, world: World) -> None:
    source = await note(world.owner, world.general, "Osprey census")
    created = await world.owner.client.post(
        "/memory/items",
        json={
            "project_id": world.general,
            "kind": "fact",
            "body": "Seven ospreys nest on the east cliff.",
            "evidence_ids": [source["id"]],
        },
    )
    assert created.status_code == 201, created.text
    fact_id = created.json()["id"]
    verified = await world.owner.client.put(
        f"/memory/items/{fact_id}/verified", json={"verified": True}
    )
    assert verified.status_code == 200, verified.text
    await run_jobs()

    def ids(found: dict) -> set[str]:
        return {hit["item_id"] for hit in found["hits"]}

    assert fact_id in ids(await search(world.viewer.client, "ospreys east cliff", verified=True))
    asked = await world.editor.client.post(f"/memory/items/{fact_id}/redo", json={})
    assert asked.status_code == 200, asked.text

    # As Ask cites it: unverified, out of the verified results, in the unverified ones.
    found = await search(world.viewer.client, "ospreys east cliff")
    [hit] = [hit for hit in found["hits"] if hit["item_id"] == fact_id]
    assert hit["verified"] is False
    assert hit["needs_redo"] is True
    assert fact_id not in ids(
        await search(world.viewer.client, "ospreys east cliff", verified=True)
    )
    listed = await world.viewer.client.get(
        "/memory/items", params={"q": "ospreys east cliff", "verified": False}
    )
    assert listed.status_code == 200, listed.text
    [item] = [item for item in listed.json()["items"] if item["id"] == fact_id]
    assert item["verified"] is False
    _, token = await api.token(world.viewer, read_only=True)
    async with connect(token["token"]) as mcp:
        answered = await ok(mcp, "search", query="ospreys east cliff")
        [entry] = [entry for entry in answered.data["hits"] if entry["id"] == fact_id]
        assert entry["verified"] is False
        answered = await ok(mcp, "search", query="ospreys east cliff", verified=True)
        assert fact_id not in {entry["id"] for entry in answered.data["hits"]}


async def test_a_flag_changed_after_the_verified_filter_refuses_the_page(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = await note(world.owner, world.general, "Kite census")
    created = await world.owner.client.post(
        "/memory/items",
        json={
            "project_id": world.general,
            "kind": "fact",
            "body": "Three kites hunt over the south meadow.",
            "evidence_ids": [source["id"]],
        },
    )
    assert created.status_code == 201, created.text
    fact_id = created.json()["id"]
    url = f"/memory/items/{fact_id}/verified"
    assert (await world.owner.client.put(url, json={"verified": True})).is_success
    await run_jobs()
    assert fact_id in {
        hit["item_id"]
        for hit in (await search(world.viewer.client, "kites south meadow", verified=True))["hits"]
    }

    # A redo asked between the filter and the read of the flags.
    shown = derivations.shown

    async def flagged_meanwhile(*args, **kwargs):
        found = await shown(*args, **kwargs)
        return found | {item_id: derivations.Shown(needs_redo=True) for item_id in args[2]}

    monkeypatch.setattr(derivations, "shown", flagged_meanwhile)
    response = await world.viewer.client.get(
        "/search", params={"q": "kites south meadow", "verified": True}
    )
    assert response.status_code == 503, response.text
    assert response.json()["code"] == "server.busy"
