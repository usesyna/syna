"""Living blocks: page regions kept up to date by a rule, in their page's scope, live."""

import asyncio
import io
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from httpx import AsyncClient
from pycrdt import Doc, XmlElement
from sqlalchemy import select
from sqlalchemy import update as sa_update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import llm as llm_module
from syna.ask import conversations
from syna.ask.models import AskTurn
from syna.ask.service import AskResult, AskSource
from syna.audiences import service as audiences
from syna.auth.principal import SESSION_COOKIE
from syna.automations import actions, engine, living, triggers
from syna.automations.models import AutomationPageBlock, AutomationRule, AutomationRun, RunStatus
from syna.config import get_settings
from syna.db import SessionLocal
from syna.db import engine as database_engine
from syna.exports.models import Export
from syna.llm import middleware
from syna.llm.types import LlmCall
from syna.memory import service as memory_service
from syna.memory.models import MemoryItem, MemoryKind
from syna.pages import document, realtime
from syna.pages import mirror as page_mirror
from syna.pages.models import Page
from syna.pages.realtime import RoomManager, rooms
from syna.realtime import Recipients, resolve
from syna.realtime.models import RealtimeEvent
from syna.realtime.tickets import Caller
from syna.search import service as search_service
from syna.whiteboards import tasks as board_tasks
from syna.workspaces import trash
from syna.workspaces.models import Project

from .automation_support import (
    FakeModel,
    create_rule,
    install_model,
    load_rule,
    only_defaults,
    run_due,
    runs_of,
    waiting_jobs,
)
from .conftest import BACKEND_DIR, Actor, Api, World, wait_for_waiters
from .database_support import create_database, create_row
from .messaging import create_channel, history, post
from .migration_support import UNDO_CHANGE_SEQUENCES
from .search_support import imported, note, search
from .test_database_view_block import view_block
from .test_exports import build, download
from .test_exports import request as request_export
from .test_pages import create, write
from .test_pages_realtime import Collaborator, Server, eventually, server  # noqa: F401
from .test_whiteboards import create as create_board
from .test_whiteboards import label, put_scene
from .test_whiteboards_embedding import embed, paragraph, store

INSTRUCTION = "vendor risk"

# The page of a row in a template, and the trigger that allows for its generated column.
TEMPLATE_PAGE = "7e2b9d4c6a10"
TEMPLATE_TRIGGER = "c8e1d5f2a740"


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> FakeModel:
    return install_model(monkeypatch)


async def add_block(actor: Actor, page: dict, instruction: str = INSTRUCTION, **fields) -> dict:
    response = await actor.client.post(
        f"/pages/{page['id']}/living-blocks",
        json={"instruction": instruction, "trigger": {"type": "manual"}, **fields},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def content(actor: Actor, page: dict) -> dict:
    response = await actor.client.get(f"/pages/{page['id']}/content")
    assert response.status_code == 200, response.text
    return response.json()


def living_blocks(snapshot: dict) -> list[dict]:
    """The living blocks of a ProseMirror snapshot: attributes and the text of their content."""
    found = []
    pending = [snapshot]
    while pending:
        node = pending.pop()
        if not isinstance(node, dict):
            continue
        children = node.get("content") or []
        if (
            node.get("type") == "blockContainer"
            and children
            and children[0]["type"] == "livingBlock"
        ):
            found.append({**children[0]["attrs"], "body": json.dumps(children[1:])})
        pending.extend(children)
    return found


def citations(value: object) -> set[str]:
    found: set[str] = set()
    pending = [value]
    while pending:
        node = pending.pop()
        if isinstance(node, dict):
            if node.get("type") == "memoryCitation":
                found.add(node["attrs"]["itemId"])
            pending.extend(node.get("content") or [])
        elif isinstance(node, list):
            pending.extend(node)
    return found


async def test_a_living_block_cites_only_what_every_reader_of_its_page_can_read(
    api: Api, world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    ops = await api.create_project(world.owner, world.acme, "Ops")
    dm = await audiences.create_audience(db, uuid.UUID(world.acme), [world.owner.id])
    await db.commit()
    page = await create(world.owner, world.general, "Risks")  # Internal (10)
    await write(world.owner, page, "Our risk register.")
    usable = {
        await note(db, world.owner, world.general, "Contract", f"{INSTRUCTION}: contract ends"),
        await note(
            db, world.owner, world.general, "Backups", f"{INSTRUCTION}: no backups", level_rank=0
        ),
        await note(db, world.owner, ops["id"], "Ops", f"{INSTRUCTION}: one supplier"),
    }
    # The owner of the rule can read all of these; the page's readers cannot.
    hidden = {
        await note(
            db, world.owner, world.general, "CFO", f"{INSTRUCTION}: CFO resigns", level_rank=20
        ),
        await note(db, world.owner, world.secret, "Deal", f"{INSTRUCTION}: acquisition talks"),
        await imported(
            db, world.general, "DM", f"{INSTRUCTION}: gossip", level_rank=0, audience_id=dm.id
        ),
    }

    rule = await add_block(world.owner, page)
    assert (rule["action"]["type"], rule["project_id"]) == ("living_block", world.general)
    pending = living_blocks((await content(world.owner, page))["content"])
    assert [(block["ruleId"], block["status"]) for block in pending] == [(rule["id"], "pending")]
    await run_due()

    [run] = await runs_of(rule["id"])
    assert run.status is RunStatus.SUCCEEDED, run.error
    sent = model.prompts[0]
    assert INSTRUCTION in sent
    assert {str(item.id) for item in usable} == set(FakeModel.source_ids(model.bodies[0]))
    assert all(str(item.id) not in sent and item.title not in sent for item in hidden)
    stored = await content(world.owner, page)
    [block] = living_blocks(stored["content"])
    assert block["status"] == "ready"
    assert set(json.loads(block["sources"])) == {str(item.id) for item in usable}
    assert citations(stored["content"]) == {str(item.id) for item in usable}
    assert stored["text"].startswith("Our risk register.\nEverything is on track.")

    # Readers see when and from what it was made, as far as they may.
    listed = (await world.editor.client.get(f"/pages/{page['id']}/living-blocks")).json()
    assert listed[0]["generated_at"] is not None
    assert {source["title"] for source in listed[0]["sources"]} == {"Contract", "Backups", "Ops"}
    assert (await world.viewer.client.get(f"/pages/{page['id']}/living-blocks")).status_code == 404

    # The same result is not written again.
    version = stored["version"]
    await world.owner.client.post(f"/automation-rules/{rule['id']}/run")
    await run_due()
    runs = await runs_of(rule["id"])
    # The direct message the owner can read came back from search and was left out.
    assert runs[-1].skipped == {"unchanged": 1, "outside_page_scope": 1}
    assert (await content(world.owner, page))["version"] == version


@pytest.mark.parametrize("legacy_trash", [False, True])
async def test_source_tenancy_gates_blocks_mirrors_answers_and_archives(
    api: Api,
    world: World,
    model: FakeModel,
    db: AsyncSession,
    legacy_trash: bool,
    monkeypatch,
    tmp_path,
) -> None:
    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path)
    await only_defaults(world.acme)
    source = await api.create_project(world.owner, world.acme, "Vendors")
    vendor_item = await note(
        db, world.owner, source["id"], "Contract", "vendor risk: exclusive supplier"
    )
    vendor_id = vendor_item.id
    destination = await create(world.owner, world.general, "Risks")
    await write(world.owner, destination, "Our risk register.")
    await note(db, world.owner, world.general, "Local risk", "vendor risk: local supply")
    rule = await add_block(
        world.owner, destination, trigger={"type": "schedule", "every": "daily", "time": "07:00"}
    )
    await run_due()
    await run_due()
    before = await content(world.editor, destination)
    [block] = living_blocks(before["content"])
    assert "Everything is on track." in before["text"]

    async def mirror() -> str | None:
        return await db.scalar(
            select(MemoryItem.body).where(MemoryItem.external_id == destination["id"])
        )

    assert "Everything is on track." in (await mirror() or "")
    mirror_id = await db.scalar(
        select(MemoryItem.id).where(MemoryItem.external_id == destination["id"])
    )
    passages = await search_service.retrieve(
        db,
        world.owner.principal,
        "Everything is on track",
        workspace_ids=[uuid.UUID(world.acme)],
        project_ids=[uuid.UUID(world.general)],
        k=5,
    )
    citation = next(passage for passage in passages if passage.item_id == mirror_id)
    assert citation.input_ids
    conversation, turn = await conversations.record(
        db,
        world.owner.principal,
        conversation_id=None,
        workspace_id=uuid.UUID(world.acme),
        project_id=None,
        mode="answer",
        result=AskResult(
            outcome="answered",
            question="Status?",
            query="Status?",
            answer=before["text"],
            sources=[AskSource(1, citation)],
            item_ids=(mirror_id,),
        ),
    )
    if legacy_trash:
        # This is the only provenance a turn recorded before the upgrade.
        turn.item_ids = [mirror_id]
        turn.sources = [
            {key: value for key, value in turn.sources[0].items() if key != "input_ids"}
        ]
        # Another saved answer predates the generation that still exists at upgrade.
        unknown = await conversations.start(
            db,
            world.owner.principal,
            "Earlier?",
            workspace_id=uuid.UUID(world.acme),
            project_id=None,
        )
        unknown_id = unknown.id
        db.add(
            AskTurn(
                conversation_id=unknown_id,
                question="Earlier?",
                mode="answer",
                outcome="answered",
                answer="Older generated answer",
                sources=turn.sources,
                item_ids=[mirror_id],
                created_at=datetime.now(UTC) - timedelta(days=1),
            )
        )
    detail = f"/ask/conversations/{conversation.id}"
    await db.commit()
    archive = await build(await request_export(world.owner, world.acme, project_id=world.general))
    with await download(world.owner, archive) as zip_file:
        # Exports leave generated blocks out (``exports.service._without_generated``).
        assert not any(
            b"Everything is on track." in zip_file.read(path)
            for path in zip_file.namelist()
            if path.endswith(".md")
        )
    path = f"/trash/project/{source['id']}"
    if legacy_trash:
        script = ScriptDirectory.from_config(Config(BACKEND_DIR / "alembic.ini"))
        revision = script.get_revision("ee6734709538")
        latest = script.get_revision("e47cf5cdfbd7")
        fix = script.get_revision("53845049b3b1")
        facts = script.get_revision("fad6561e1dc0")
        undo_sequences = script.get_revision(UNDO_CHANGE_SEQUENCES)
        template_page = script.get_revision(TEMPLATE_PAGE)
        template_trigger = script.get_revision(TEMPLATE_TRIGGER)
        assert facts
        assert fix
        assert revision
        assert latest
        assert undo_sequences
        assert template_page
        assert template_trigger
        await db.rollback()
        async with database_engine.begin() as connection:
            with Operations.context(MigrationContext.configure(connection.sync_connection)):
                # The undo trigger depends on the owner assignment column dropped below.
                await connection.run_sync(lambda _: undo_sequences.module.downgrade())
                # Its trigger compares whole rows, which a generated column rules out.
                await connection.run_sync(lambda _: template_page.module.downgrade())
                await connection.run_sync(lambda _: facts.module.downgrade())
                await connection.run_sync(lambda _: fix.module.downgrade())
                await connection.run_sync(lambda _: latest.module.downgrade())
                await connection.run_sync(lambda _: revision.module.downgrade())
                await connection.execute(
                    sa_update(Project.__table__)
                    .where(Project.id == uuid.UUID(source["id"]))
                    .values(trashed_at=datetime.now(UTC))
                )
            buffer = io.StringIO()
            offline = MigrationContext.configure(
                dialect_name="postgresql", opts={"as_sql": True, "output_buffer": buffer}
            )
            with Operations.context(offline):
                revision.module.upgrade()
                latest.module.upgrade()
                fix.module.upgrade()
                facts.module.upgrade()
                undo_sequences.module.upgrade()
                template_page.module.upgrade()
                template_trigger.module.upgrade()
            await connection.exec_driver_sql(buffer.getvalue())
    else:
        moved = await world.owner.client.post(path, json={"name": "Vendors"})
        assert moved.status_code == 200, moved.text
    hidden = await content(world.editor, destination)
    assert hidden["snapshot_only"]
    assert "Our risk register." in hidden["text"]
    caller = Caller(cookie=world.editor.client.cookies.get(SESSION_COOKIE))
    with pytest.raises(realtime.Denied) as denied:
        await realtime._authorize(caller, uuid.UUID(destination["id"]))
    assert denied.value.code == realtime.CLOSE_SNAPSHOT_ONLY
    [pending] = living_blocks(hidden["content"])
    assert pending["state"] == "pending"
    assert "Everything is on track." not in hidden["text"]
    assert hidden["version"] == before["version"]
    assert "Everything is on track." in await mirror()
    [withheld] = (await world.owner.client.get(detail)).json()["turns"]
    assert withheld["withheld"]
    assert withheld["sources"] == []
    assert not (await search(world.owner.client, "Everything is on track"))["hits"]
    await download(world.owner, archive, 404)
    redacted = await build(await request_export(world.owner, world.acme, project_id=world.general))
    with await download(world.owner, redacted) as zip_file:
        markdown = [zip_file.read(path) for path in zip_file.namelist() if path.endswith(".md")]
        assert any(b"Our risk register." in page for page in markdown)
        assert all(b"Everything is on track." not in page for page in markdown)
    calls = len(model.bodies)
    for slot in range(5):
        await engine.run_rule(rule_id=uuid.UUID(rule["id"]), trigger="schedule", key=str(slot))
    assert len(model.bodies) == calls
    current = await load_rule(rule["id"])
    assert current.paused_at is None
    assert current.consecutive_failures == 0
    [listed] = (await world.editor.client.get(f"/pages/{destination['id']}/living-blocks")).json()
    assert listed["sources"] == []
    assert listed["generated_at"] is None

    assert (await world.owner.client.post(f"{path}/restore")).status_code == 204
    restored = await content(world.editor, destination)
    assert not restored["snapshot_only"]
    assert (await realtime._authorize(caller, uuid.UUID(destination["id"])))[1]
    if legacy_trash:
        [older] = (await world.owner.client.get(f"/ask/conversations/{unknown_id}")).json()["turns"]
        assert older["withheld"]
        assert older["answer"] is None
        assert not older["sources"]
    assert restored["text"] == before["text"]
    [restored_block] = living_blocks(restored["content"])
    assert json.loads(restored_block.pop("body")) == json.loads(block.pop("body"))
    assert restored_block == block
    assert (await world.owner.client.get(detail)).json()["turns"][0]["answer"] == before["text"]
    await download(world.owner, archive)
    assert any(
        job["scheduled_at"] <= datetime.now(UTC)
        for job in await waiting_jobs()
        if job["args"]["rule_id"] == rule["id"]
    )
    await run_due()
    assert "Everything is on track." in (await mirror() or "")
    # Reindex after a refresh that no longer used the vendor. The saved answer
    # and excerpt must still check the inputs of their own generation.
    await db.execute(
        sa_update(AutomationPageBlock)
        .where(AutomationPageBlock.page_id == uuid.UUID(destination["id"]))
        .values(input_ids=[])
    )
    await page_mirror.sync_page(db, uuid.UUID(destination["id"]))
    await db.commit()
    assert (await world.owner.client.post(path, json={"name": "Vendors"})).is_success
    [again] = (await world.owner.client.get(detail)).json()["turns"]
    assert again["withheld"]
    assert not again["sources"]
    await db.execute(
        sa_update(Project)
        .where(Project.id == uuid.UUID(source["id"]))
        .values(trashed_at=datetime.now(UTC) - timedelta(days=31))
    )
    assert await trash.purge(db, "project", uuid.UUID(source["id"]))
    await db.commit()
    assert await db.get(Export, uuid.UUID(archive["id"])) is None
    await db.refresh(turn)
    assert turn.answer is None
    assert turn.sources[0]["item_id"] == str(mirror_id)
    assert str(vendor_id) in turn.sources[0]["input_ids"]
    assert turn.sources[0]["excerpt"] == ""


async def test_a_living_block_says_so_when_nothing_is_found(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.editor, world.general, "Zebras")
    rule = await add_block(world.editor, page, "zebra migration routes")
    await run_due()

    [block] = living_blocks((await content(world.editor, page))["content"])
    assert block["status"] == "empty"
    assert "Nothing in the sources this block may use answers this yet." in block["body"]
    assert model.bodies == []
    [run] = await runs_of(rule["id"])
    assert run.written_count == 1


async def test_model_statements_citing_unknown_sources_are_dropped(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.editor, world.general, "Risks")
    known = await note(db, world.editor, world.general, "Contract", f"{INSTRUCTION}: contract")
    model.replies.append(
        {
            "statements": [
                {"text": "The contract ends in May.", "source_ids": [str(known.id)]},
                {"text": "Salaries leak.", "source_ids": [str(uuid.uuid4())]},
                {"text": "Uncited claim.", "source_ids": []},
            ]
        }
    )
    rule = await add_block(world.editor, page)
    await run_due()

    [block] = living_blocks((await content(world.editor, page))["content"])
    assert "The contract ends in May." in block["body"]
    assert "Salaries" not in block["body"]
    assert "Uncited" not in block["body"]
    [run] = await runs_of(rule["id"])
    assert run.skipped == {"rejected_output": 2}


async def test_living_block_uses_workspace_time_to_answer_an_upcoming_event_question(
    world: World, model: FakeModel, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 1, 1, 23, 30, tzinfo=UTC).astimezone(tz)

    monkeypatch.setattr(actions, "datetime", FixedClock)
    await only_defaults(world.acme)
    settings = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"time_zone": "Europe/Rome"}
    )
    assert settings.status_code == 200, settings.text
    page = await create(world.owner, world.general, "Events")
    await note(db, world.owner, world.general, "Claude meetup", "Claude meetup: 1 January 2026.")
    upcoming = await note(
        db, world.owner, world.general, "Claude meetup", "Claude meetup: 5 January 2026."
    )
    model.replies.append(
        {
            "statements": [
                {"text": "Il prossimo evento è il 5 gennaio.", "source_ids": [str(upcoming.id)]}
            ]
        }
    )
    rule = await add_block(world.owner, page, "Parlami del prossimo evento di Claude meetup")
    await run_due()

    [prompt] = model.prompts
    assert "2026-01-02 00:30 +0100 (Friday, Europe/Rome)" in prompt.split("<source", 1)[0]
    [run] = await runs_of(rule["id"])
    assert run.status is RunStatus.SUCCEEDED, run.error
    stored = await content(world.owner, page)
    assert "Il prossimo evento è il 5 gennaio." in stored["text"]
    assert citations(stored["content"]) == {str(upcoming.id)}


async def test_a_living_block_also_reads_what_the_searches_written_for_it_find(
    world: World, model: FakeModel, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 3, 10, 0, tzinfo=UTC).astimezone(tz)

    monkeypatch.setattr(actions, "datetime", FixedClock)
    await only_defaults(world.acme)
    page = await create(world.owner, world.general, "Eventi")
    site = await note(
        db, world.owner, world.general, "Sito", "Aggiornare il sito per il prossimo evento."
    )
    event = await note(
        db, world.owner, world.general, "Claude Conversation", "Claude Conversation, 5 dicembre."
    )
    model.searches.append(
        {"queries": ["Claude Conversation dicembre", "TLDR sul prossimo evento", " "]}
    )
    rule = await add_block(world.owner, page, "TLDR sul prossimo evento")
    await run_due()

    [search_prompt] = [body["messages"][-1]["content"] for body in model.search_bodies]
    assert "Instruction: TLDR sul prossimo evento" in search_prompt
    assert "2026-12-03 10:00 +0000 (Thursday, UTC)" in search_prompt
    assert "<source" not in search_prompt
    [body] = model.bodies
    assert set(model.source_ids(body)) == {str(site.id), str(event.id)}
    [run] = await runs_of(rule["id"])
    assert run.status is RunStatus.SUCCEEDED, run.error
    assert run.model_calls == 2


@pytest.mark.parametrize("reply", ["not json", {"queries": "Claude"}, {"queries": []}])
async def test_a_living_block_searches_its_instruction_alone_when_no_search_is_written(
    world: World, model: FakeModel, db: AsyncSession, reply: object
) -> None:
    await only_defaults(world.acme)
    page = await create(world.owner, world.general, "Eventi")
    site = await note(
        db, world.owner, world.general, "Sito", "Aggiornare il sito per il prossimo evento."
    )
    await note(
        db, world.owner, world.general, "Claude Conversation", "Claude Conversation, 5 dicembre."
    )
    model.searches.append(reply)
    rule = await add_block(world.owner, page, "TLDR sul prossimo evento")
    await run_due()

    assert len(model.search_bodies) == 1
    [body] = model.bodies
    assert model.source_ids(body) == [str(site.id)]
    [run] = await runs_of(rule["id"])
    assert run.status is RunStatus.SUCCEEDED, run.error
    stored = await content(world.owner, page)
    assert citations(stored["content"]) == {str(site.id)}


async def test_a_living_block_answers_when_its_searches_cannot_be_written(
    world: World, model: FakeModel, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await only_defaults(world.acme)
    page = await create(world.owner, world.general, "Risks")
    known = await note(db, world.owner, world.general, "Contract", f"{INSTRUCTION}: contract")
    original = actions.ask

    async def ask(ctx, **kwargs):
        if kwargs["feature"] == "automation.living_block_search":
            raise llm_module.LlmError("unavailable")
        return await original(ctx, **kwargs)

    monkeypatch.setattr(actions, "ask", ask)
    rule = await add_block(world.owner, page)
    await run_due()

    [body] = model.bodies
    assert model.source_ids(body) == [str(known.id)]
    [run] = await runs_of(rule["id"])
    assert run.status is RunStatus.SUCCEEDED, run.error
    assert "Everything is on track." in (await content(world.owner, page))["text"]


def test_the_passages_of_several_searches_are_merged_at_their_best_rank() -> None:
    def passage(chunk: uuid.UUID, item: uuid.UUID) -> search_service.RetrievedChunk:
        return search_service.RetrievedChunk(
            chunk_id=chunk,
            item_id=item,
            workspace_id=item,
            project_id=item,
            kind=MemoryKind.SOURCE,
            title=None,
            text="",
            url=None,
            page_id=None,
            whiteboard_id=None,
            source_type="note",
            item_type="note",
            level_rank=0,
            origin=None,
            verified=False,
            occurred_at=datetime.now(UTC),
            score=0.0,
        )

    items = [uuid.uuid4() for _ in range(3)]
    a, b, c, d = (passage(uuid.uuid4(), items[i % 3]) for i in range(4))
    merged = actions._merged_passages([[a, b, c], [d, c], []])
    assert [p.chunk_id for p in merged] == [a.chunk_id, d.chunk_id, b.chunk_id, c.chunk_id]
    many = [passage(uuid.uuid4(), items[0]) for _ in range(actions.LIVING_PASSAGES)]
    assert len(actions._merged_passages([many, [a]])) == actions.LIVING_PASSAGES
    assert actions._merged_passages([many, [a]])[1] is a


async def test_living_block_cites_each_source_once_per_statement(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.owner, world.general, "Risks")
    first = await note(db, world.owner, world.general, "Contract", f"{INSTRUCTION}: contract")
    second = await note(db, world.owner, world.general, "Backups", f"{INSTRUCTION}: backups")
    model.replies.append(
        {
            "statements": [
                {
                    "text": "The contract ends in May.",
                    "source_ids": [str(first.id), str(first.id)],
                },
                {
                    "text": "The contract ends in May.",
                    "source_ids": [str(second.id), str(first.id)],
                },
                {"text": "It renews in July.", "source_ids": [str(first.id)]},
            ]
        }
    )
    await add_block(world.owner, page)
    await run_due()

    [block] = living_blocks((await content(world.owner, page))["content"])
    [group] = json.loads(block["body"])
    bullets = [container["content"][0]["content"] for container in group["content"]]
    assert [bullet[0]["text"] for bullet in bullets] == [
        "The contract ends in May.",
        "It renews in July.",
    ]
    assert [[node["attrs"]["itemId"] for node in bullet[1:]] for bullet in bullets] == [
        [str(first.id), str(second.id)],
        [str(first.id)],
    ]


@pytest.mark.parametrize(
    "shared_field",
    [
        "title",
        "jira_id",
        "canonical_url",
        "idna_host",
        "encoded_host",
        "encoded_idna_host",
        "invalid_encoded_host",
        "ipv6_host",
        "url_path",
        "url_space",
        "url_unreserved",
        "relative_url",
        "different_relative_url",
        "url_encoded_separator",
        "url_encoded_backslash",
        "url_query",
        "url_anchor",
    ],
)
async def test_living_block_groups_citations_by_source_identity(
    world: World, model: FakeModel, db: AsyncSession, shared_field: str
) -> None:
    await only_defaults(world.acme)
    page = await create(world.owner, world.general, "Risks")
    first_fields = {"title": "Release checklist", "url": "https://one.example/browse/REL-1"}
    second_fields = {"title": "Contract copy", "url": "https://one.example/browse/REL-2"}
    if shared_field == "title":
        second_fields["title"] = first_fields["title"]
    elif shared_field == "jira_id":
        first_fields.update(source_type="jira", external_id="10000")
        second_fields.update(
            source_type="jira", external_id="10000", url="https://two.example/browse/REL-1"
        )
    elif shared_field == "canonical_url":
        second_fields["url"] = "HTTPS://ONE.EXAMPLE:443/browse/REL-1"
    elif shared_field == "idna_host":
        first_fields["url"] = "https://bücher.example/guide"
        second_fields["url"] = "https://xn--bcher-kva.example/guide"
    elif shared_field in {"encoded_host", "encoded_idna_host", "invalid_encoded_host"}:
        first_fields["url"], second_fields["url"] = {
            "encoded_host": ("https://%65xample.org/guide", "https://example.org/guide"),
            "encoded_idna_host": (
                "https://b%C3%9Ccher.example/guide",
                "https://xn--bcher-kva.example/guide",
            ),
            "invalid_encoded_host": (
                "https://example.org%2fother/guide",
                "https://example.org/guide",
            ),
        }[shared_field]
    elif shared_field == "ipv6_host":
        first_fields["url"] = "https://[2001:0db8:0:0:0:0:0:1]/guide"
        second_fields["url"] = "https://[2001:db8::1]/guide"
    elif shared_field == "url_path":
        second_fields["url"] = "https://one.example/import/a/../%2E%2e/browse/./REL-1"
    elif shared_field == "url_space":
        first_fields["url"] = "https://one.example/browse/release notes"
        second_fields["url"] = "https://one.example/browse/release%20notes"
    elif shared_field == "url_unreserved":
        second_fields["url"] = "https://one.example/browse/%52EL%2d1"
    elif shared_field in {"relative_url", "different_relative_url"}:
        first_fields["url"] = "/docs/releases"
        second_fields["url"] = (
            "/docs/releases" if shared_field == "relative_url" else "/docs/./releases"
        )
    elif shared_field == "url_encoded_separator":
        second_fields["url"] = "https://one.example/browse%2FREL-1"
    elif shared_field == "url_encoded_backslash":
        first_fields["url"] = "https://one.example/browse\\REL-1"
        second_fields["url"] = "https://one.example/browse%5CREL-1"
    elif shared_field == "url_query":
        first_fields["url"] = "https://one.example/browse/REL-1?version=two"
        second_fields["url"] = "https://one.example/browse/REL-1?version=%74wo"
    else:
        first_fields["url"] = "https://one.example/browse/REL-1#comment-2"
        second_fields["url"] = "https://one.example/browse/REL-1#%63omment-2"
    first = await imported(db, world.general, body=f"{INSTRUCTION}: contract", **first_fields)
    second = await imported(
        db, world.general, body=f"{INSTRUCTION}: contract copy", **second_fields
    )
    other = await note(db, world.owner, world.general, "Backups", f"{INSTRUCTION}: backups")

    def answer(body: dict) -> dict:
        assert set(FakeModel.source_ids(body)) == {str(item.id) for item in (first, second, other)}
        return {
            "statements": [
                {
                    "text": "The contract needs backups.",
                    "source_ids": [str(item.id) for item in (first, second, other)],
                },
                {"text": "The contract expires in May.", "source_ids": [str(second.id)]},
            ]
        }

    model.replies.append(answer)
    await add_block(world.owner, page)
    await run_due()

    [block] = living_blocks((await content(world.owner, page))["content"])
    [group] = json.loads(block["body"])
    bullets = [container["content"][0]["content"] for container in group["content"]]
    distinct = (
        (first, other)
        if shared_field
        in {
            "canonical_url",
            "idna_host",
            "encoded_host",
            "encoded_idna_host",
            "ipv6_host",
            "url_path",
            "url_space",
            "url_unreserved",
            "relative_url",
        }
        else (first, second, other)
    )
    assert [[node["attrs"]["itemId"] for node in bullet[1:]] for bullet in bullets] == [
        [str(item.id) for item in distinct],
        [str(second.id)],
    ]


def test_external_id_groups_citations_only_with_the_same_connector_and_connection() -> None:
    connection = uuid.uuid4()
    jira = MemoryItem(
        id=uuid.uuid4(), source_type="jira", connection_id=connection, external_id="1"
    )
    moved = MemoryItem(
        id=uuid.uuid4(), source_type="jira", connection_id=connection, external_id="1"
    )
    github = MemoryItem(
        id=uuid.uuid4(), source_type="github", connection_id=connection, external_id="1"
    )
    unscoped = [
        MemoryItem(id=uuid.uuid4(), source_type="ingest", external_id="1") for _ in range(2)
    ]
    items = {item.id: item for item in (jira, moved, github, *unscoped)}

    assert actions._distinct_statement_sources(list(items), items) == [
        item.id for item in (jira, github, *unscoped)
    ]


@pytest.mark.parametrize("abandoned", [False, True], ids=["queued", "recoverable"])
async def test_interval_refresh_runs_after_a_late_scheduler_tick(
    world: World, model: FakeModel, db: AsyncSession, abandoned: bool
) -> None:
    await only_defaults(world.acme)
    page = await create(world.owner, world.general, "Risks")
    source = await note(db, world.owner, world.general, "Contract", f"{INSTRUCTION}: contract")
    rule = await add_block(
        world.owner, page, trigger={"type": "schedule", "every": "interval", "interval_minutes": 30}
    )
    await run_due()

    rule_id = uuid.UUID(rule["id"])
    slot = datetime.fromisoformat(rule["next_run_at"])
    tick = slot + timedelta(seconds=2)
    next_run = tick + timedelta(minutes=30)
    dedupe_key = f"schedule:{slot.isoformat()}"
    async with SessionLocal() as session:
        if abandoned:
            await session.execute(
                sa_update(AutomationRule)
                .where(AutomationRule.id == rule_id)
                .values(next_run_at=next_run)
            )
            run = AutomationRun(
                rule_id=rule_id,
                workspace_id=uuid.UUID(world.acme),
                trigger="schedule",
                dedupe_key=dedupe_key,
                status=RunStatus.RUNNING,
                lease_until=datetime.now(UTC) - timedelta(seconds=1),
            )
            session.add(run)
            await session.flush()
            assert await engine.recover_abandoned(session) == 1
        else:
            assert await triggers.enqueue_due(session, tick) == 1
        await session.commit()

    assert (await load_rule(rule_id)).next_run_at == next_run
    model.replies.append(
        {"statements": [{"text": "The contract is due.", "source_ids": [str(source.id)]}]}
    )
    await run_due()

    _, refresh = await runs_of(rule_id)
    assert (refresh.status, refresh.dedupe_key, refresh.written_count) == (
        RunStatus.SUCCEEDED,
        dedupe_key,
        1,
    )
    if abandoned:
        assert (refresh.id, refresh.attempts) == (run.id, 2)


async def test_a_living_block_is_written_live_without_touching_the_rest_of_the_page(
    world: World,
    model: FakeModel,
    db: AsyncSession,
    server: Server,  # noqa: F811
) -> None:
    await only_defaults(world.acme)
    page = await create(world.editor, world.general, "Status")
    await write(world.editor, page, "Intro")
    await note(db, world.editor, world.general, "Contract", f"{INSTRUCTION}: contract")
    rule = await add_block(world.editor, page)
    alice = await Collaborator.join(server, world.editor, page)
    bob = await Collaborator.join(server, world.admin, page)
    # Alice types into the page she received, not into a document of her own beside it.
    await eventually(
        lambda: (
            "This block is being prepared." in alice.text
            and "This block is being prepared." in bob.text
        )
    )
    await alice.type("Typed live")
    await eventually(lambda: "Typed live" in bob.text)
    before = living.strip_living(document.to_json(bob.doc))

    await run_due()  # the rule runs in this process, where the page is open

    await eventually(lambda: "Everything is on track." in alice.text)
    await eventually(lambda: "Everything is on track." in bob.text)
    assert living.strip_living(document.to_json(bob.doc)) == before
    assert alice.text == bob.text
    # Where the typed paragraph lands depends on the caret when the block arrived.
    assert sorted(alice.text.split("\n")) == ["Everything is on track.", "Intro", "Typed live"]

    # Another process (the worker) writes the stored document while the page is open here:
    # the room merges it and its clients receive it; nobody's edit is lost.
    model.replies.append(
        lambda body: {
            "statements": [{"text": "Now at risk.", "source_ids": FakeModel.source_ids(body)}]
        }
    )
    original = living.rooms
    living.rooms = RoomManager()
    try:
        await world.editor.client.post(f"/automation-rules/{rule['id']}/run")
        await run_due()
    finally:
        living.rooms = original
    await eventually(lambda: "Now at risk." in alice.text)
    await alice.type("After the merge")
    await eventually(lambda: "After the merge" in bob.text)
    await rooms.flush(uuid.UUID(page["id"]))
    await alice.leave()
    await bob.leave()
    stored = (await content(world.editor, page))["text"].split("\n")
    # Nothing is lost; the order of the typed paragraphs depends on the carets, as above.
    assert sorted(stored) == ["After the merge", "Intro", "Now at risk.", "Typed live"]


async def test_the_state_of_a_living_block_is_the_servers(
    world: World,
    model: FakeModel,
    db: AsyncSession,
    server: Server,  # noqa: F811
) -> None:
    await only_defaults(world.acme)
    page = await create(world.editor, world.general, "Status")
    await note(db, world.editor, world.general, "Contract", f"{INSTRUCTION}: contract")
    rule = await add_block(world.editor, page)
    await run_due()
    # The next refresh fails for good: the block keeps its text and says so.
    model.status = 400
    await world.editor.client.post(f"/automation-rules/{rule['id']}/run")
    await run_due()
    alice = await Collaborator.join(server, world.editor, page)
    bob = await Collaborator.join(server, world.admin, page)

    def states(doc: Doc) -> list[str]:
        return [block.attributes["state"] for block in document.living_block_elements(doc)]

    await eventually(lambda: states(alice.doc) == states(bob.doc) == ["failed"])

    def forge(doc: Doc) -> None:
        with doc.transaction():
            document.living_block_elements(doc)[0].attributes["state"] = "ready"

    await alice.edit(forge)
    await rooms.flush(uuid.UUID(page["id"]))

    # Put back for everyone, and never believed.
    await eventually(lambda: states(alice.doc) == states(bob.doc) == ["failed"])
    listed = await world.admin.client.get(f"/pages/{page['id']}/living-blocks")
    assert [block["content_state"] for block in listed.json()] == ["failed"]
    [block] = living_blocks((await content(world.admin, page))["content"])
    assert block["state"] == "failed"
    await alice.leave()
    await bob.leave()


async def test_detaching_turns_the_block_into_ordinary_content(
    world: World,
    model: FakeModel,
    db: AsyncSession,
    server: Server,  # noqa: F811
) -> None:
    await only_defaults(world.acme)
    page = await create(world.editor, world.general, "Status")
    source = await note(db, world.editor, world.general, "Contract", f"{INSTRUCTION}: contract")
    rule = await add_block(world.editor, page)
    await run_due()
    alice = await Collaborator.join(server, world.editor, page)
    await eventually(lambda: "Everything is on track." in alice.text)

    viewer = await world.viewer.client.post(
        f"/pages/{page['id']}/living-blocks/{rule['id']}/detach"
    )
    assert viewer.status_code == 404
    detached = await world.editor.client.post(
        f"/pages/{page['id']}/living-blocks/{rule['id']}/detach"
    )
    assert detached.status_code == 204

    await eventually(lambda: living_blocks(document.to_json(alice.doc)) == [])
    assert alice.text == "Everything is on track."
    await alice.leave()
    stored = await content(world.editor, page)
    assert living_blocks(stored["content"]) == []
    assert citations(stored["content"]) == {str(source.id)}
    assert (await world.editor.client.get(f"/automation-rules/{rule['id']}")).status_code == 404
    assert (await world.editor.client.get(f"/pages/{page['id']}/living-blocks")).json() == []


async def test_a_rule_whose_block_was_removed_pauses(
    world: World,
    model: FakeModel,
    db: AsyncSession,
    server: Server,  # noqa: F811
) -> None:
    await only_defaults(world.acme)
    page = await create(world.editor, world.general, "Status")
    await note(db, world.editor, world.general, "Contract", f"{INSTRUCTION}: contract")
    rule = await add_block(world.editor, page)
    await run_due()
    alice = await Collaborator.join(server, world.editor, page)
    await eventually(lambda: "Everything is on track." in alice.text)

    def remove(doc: Doc) -> None:
        group = alice.fragment.children[0]
        with doc.transaction():
            for index, child in enumerate(group.children):
                if isinstance(child, XmlElement) and child.children[0].tag == "livingBlock":
                    del group.children[index]
                    return

    await alice.edit(remove)
    await alice.leave()
    await world.editor.client.post(f"/automation-rules/{rule['id']}/run")
    await run_due()

    paused = await load_rule(rule["id"])
    assert paused.pause_code == "block_removed"
    assert (await runs_of(rule["id"]))[-1].status is RunStatus.FAILED


async def test_changes_written_by_rules_do_not_trigger_page_rules(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.editor, world.general, "Status")
    await write(world.editor, page, "Intro")
    await note(db, world.editor, world.general, "Contract", f"{INSTRUCTION}: contract")
    watcher = await create_rule(
        world.editor,
        world.acme,
        name="Summarise edited pages",
        project_id=world.general,
        trigger={"type": "page", "page_id": page["id"]},
        action={"type": "summarise", "min_chars": 1},
    )
    await add_block(world.editor, page)
    await run_due()

    # The block was written, and nothing waits for the page rule.
    assert "Everything is on track." in (await content(world.editor, page))["text"]
    assert [job for job in await waiting_jobs() if watcher["id"] in job["queueing_lock"]] == []
    first_runs = await runs_of(watcher["id"])

    await write(world.editor, page, "Intro, edited by a person")
    [job] = await waiting_jobs()
    assert job["queueing_lock"] == f"automation:{watcher['id']}:page:{page['id']}:1"
    await run_due()
    runs = await runs_of(watcher["id"])
    assert len(runs) == len(first_runs) + 1
    assert (runs[-1].trigger, runs[-1].target_id) == ("page", uuid.UUID(page["id"]))


async def test_page_edit_after_rule_change_queues_a_fresh_debounced_run(world, model):
    await only_defaults(world.acme)
    page = await create(world.editor, world.general, "Status")
    rule = await create_rule(
        world.editor,
        world.acme,
        name="Summarise edited pages",
        project_id=world.general,
        trigger={"type": "page", "page_id": page["id"], "debounce_seconds": 60},
        action={"type": "summarise", "min_chars": 1},
    )
    await write(world.editor, page, "Initial update")
    [stale] = await waiting_jobs()
    result = await world.editor.client.patch(
        f"/automation-rules/{rule['id']}", json={"action": {"type": "summarise", "min_chars": 2}}
    )
    assert result.status_code == 200, result.text
    await write(world.editor, page, "Revised update")
    _, fresh = await waiting_jobs()
    assert fresh["queueing_lock"] != stale["queueing_lock"]
    assert fresh["args"]["revision"] == stale["args"]["revision"] + 1

    await run_due()

    [run] = await runs_of(rule["id"])
    assert run.definition_revision == fresh["args"]["revision"]
    assert run.written_count == 1


async def test_a_digest_page_never_cites_what_its_readers_cannot_read(
    api: Api, world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.admin, world.general, "Weekly")
    rule = await create_rule(
        world.admin,
        world.acme,
        name="Weekly",
        project_id=world.general,
        trigger={"type": "schedule", "every": "weekly", "weekday": "friday", "time": "17:00"},
        action={"type": "digest", "page_id": page["id"]},
    )
    visible = await note(db, world.admin, world.general, "Roadmap", "Q3 roadmap.")
    above = await note(db, world.admin, world.general, "Salaries", "Raises.", level_rank=20)
    await world.admin.client.post(f"/automation-rules/{rule['id']}/run")
    await run_due()

    [run] = await runs_of(rule["id"])
    assert run.status is RunStatus.SUCCEEDED, run.error
    sent = " ".join(model.prompts)
    assert str(visible.id) in sent
    assert str(above.id) not in sent
    assert "Raises" not in sent
    stored = await content(world.admin, page)
    assert citations(stored["content"]) == {str(visible.id)}
    async with SessionLocal() as session:
        binding = await session.scalar(
            select(AutomationPageBlock).where(AutomationPageBlock.rule_id == uuid.UUID(rule["id"]))
        )
        assert binding is not None
        assert binding.source_ids == [visible.id]
        assert await session.get(AutomationRule, uuid.UUID(rule["id"])) is not None
        assert (await session.get(Page, uuid.UUID(page["id"]))).title == "Weekly"


async def test_purging_a_rule_project_blanks_its_block_on_a_moved_page(
    api: Api, world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    rule_project = await api.create_project(world.owner, world.acme, "Old plans")
    source_project = await api.create_project(world.owner, world.acme, "Vendors")
    source = await note(
        db, world.owner, source_project["id"], "Contract", "vendor risk: exclusive supplier"
    )
    page = await create(world.owner, rule_project["id"], "Risks")
    rule = await add_block(world.owner, page, project_ids=[source_project["id"]])
    await run_due()
    binding = await db.scalar(
        select(AutomationPageBlock).where(AutomationPageBlock.rule_id == uuid.UUID(rule["id"]))
    )
    assert binding.input_ids == [source.id]
    assert "Everything is on track." in (await content(world.owner, page))["text"]
    moved = await world.owner.client.post(
        f"/pages/{page['id']}/move", json={"project_id": world.general, "parent_id": None}
    )
    assert moved.is_success, moved.text
    for project in (rule_project, source_project):
        response = await world.owner.client.post(
            f"/trash/project/{project['id']}", json={"name": project["name"]}
        )
        assert response.is_success, response.text
    assert (await content(world.owner, page))["snapshot_only"]

    rule_project_id = uuid.UUID(rule_project["id"])
    await db.execute(
        sa_update(Project)
        .where(Project.id == rule_project_id)
        .values(trashed_at=datetime.now(UTC) - timedelta(days=31))
    )
    assert await trash.purge(db, "project", rule_project_id)
    await db.commit()
    after = await content(world.owner, page)
    assert not after["snapshot_only"]
    assert "Everything is on track." not in after["text"]


async def test_channel_digest_is_withheld_when_an_uncited_input_is_trashed(
    api: Api, world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    project = await api.create_project(world.owner, world.acme, "Vendors")
    source = await note(db, world.owner, project["id"], "Suppliers", "Vendor risk", level_rank=0)
    local = await note(db, world.owner, world.general, "Roadmap", "Delivery risk", level_rank=0)
    channel = await create_channel(world.owner, world.general, "weekly", level_rank=0)
    rule = await create_rule(
        world.owner,
        world.acme,
        name="Weekly",
        trigger={"type": "schedule", "every": "weekly", "weekday": "friday", "time": "17:00"},
        action={"type": "digest", "target": "channel", "conversation_id": channel["id"]},
    )
    model.replies.append(
        {"statements": [{"text": "Delivery is at risk.", "source_ids": [str(local.id)]}]}
    )
    assert (await world.owner.client.post(f"/automation-rules/{rule['id']}/run")).is_success
    await run_due()
    assert str(source.id) in " ".join(model.prompts)
    [before] = (await history(world.owner, channel))["items"]
    assert "Delivery is at risk." in before["body"]
    assert before["mentions"] == [{"type": "memory", "id": str(local.id)}]
    event = await db.scalar(
        select(RealtimeEvent).where(RealtimeEvent.subject == f"message:{before['id']}")
    )
    assert event is not None
    audience = Recipients.from_json(event.recipients)
    assert await resolve(db, audience, [world.owner.id]) == {world.owner.id}

    endpoint = f"/trash/project/{project['id']}"
    assert (await world.owner.client.post(endpoint, json={"name": project["name"]})).is_success
    [hidden] = (await history(world.owner, channel))["items"]
    assert (hidden["withheld"], hidden["body"], hidden["mentions"]) == (True, "", [])
    assert await resolve(db, audience, [world.owner.id]) == set()

    visible = await post(world.owner, channel, "Delivery is on schedule.")
    search_path = f"/workspaces/{world.acme}/messages/search"
    params = {"q": "delivery", "limit": 1}
    first = await world.owner.client.get(search_path, params=params)
    assert first.is_success, first.text
    assert [item["id"] for item in first.json()["items"]] == [visible["id"]]
    assert first.json()["has_more"] is False
    next_page = await world.owner.client.get(search_path, params={**params, "offset": 1})
    assert next_page.json() == {"items": [], "has_more": False}

    assert (await world.owner.client.post(f"{endpoint}/restore")).is_success
    restored = next(
        item
        for item in (await history(world.owner, channel))["items"]
        if item["id"] == before["id"]
    )
    assert restored["body"] == before["body"]
    first = await world.owner.client.get(search_path, params=params)
    assert first.json()["has_more"] is True
    next_page = await world.owner.client.get(search_path, params={**params, "offset": 1})
    assert [item["id"] for item in next_page.json()["items"]] == [before["id"]]


async def test_http_content_cannot_replace_a_read_only_snapshot(
    api: Api, world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    source = await api.create_project(world.owner, world.acme, "Vendors")
    await note(db, world.owner, source["id"], "Contract", "vendor risk: exclusive supplier")
    page = await create(world.owner, world.general, "Risks")
    await write(world.owner, page, "Risk register.")
    await add_block(world.owner, page)
    await run_due()
    before = await content(world.editor, page)
    assert "Everything is on track." in before["text"]

    endpoint = f"/trash/project/{source['id']}"
    assert (await world.owner.client.post(endpoint, json={"name": source["name"]})).is_success
    snapshot = await content(world.editor, page)
    assert snapshot["snapshot_only"]
    response = await world.editor.client.put(
        f"/pages/{page['id']}/content",
        json={"base_version": snapshot["version"], "text": snapshot["text"]},
    )
    assert response.status_code == 409
    assert response.json()["code"] == "page.snapshot_only"

    assert (await world.owner.client.post(f"{endpoint}/restore")).is_success
    assert await content(world.editor, page) == before


async def test_a_redacted_page_cannot_be_verified_until_its_source_is_restored(
    api: Api, world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    source = await api.create_project(world.owner, world.acme, "Vendors")
    await note(db, world.owner, source["id"], "Contract", "vendor risk: exclusive supplier")
    page = await create(world.owner, world.general, "Risks")
    await add_block(world.owner, page)
    await run_due()
    assert "Everything is on track." in (await content(world.editor, page))["text"]

    page_url = f"/pages/{page['id']}"
    assert (await world.editor.client.get(page_url)).json()["verification"]["can_verify"]
    endpoint = f"/trash/project/{source['id']}"
    assert (await world.owner.client.post(endpoint, json={"name": source["name"]})).is_success
    assert (await content(world.editor, page))["snapshot_only"]
    snapshot = await world.editor.client.get(page_url)
    assert snapshot.json()["verification"]["can_verify"] is False
    refused = await world.editor.client.post(f"{page_url}/verification")
    assert (refused.status_code, refused.json()["code"]) == (409, "page.snapshot_only")

    assert (await world.owner.client.post(f"{endpoint}/restore")).is_success
    restored = await world.editor.client.get(page_url)
    assert restored.json()["verification"]["state"] == "unverified"
    assert restored.json()["verification"]["can_verify"] is True
    verified = await world.editor.client.post(f"{page_url}/verification")
    assert verified.is_success, verified.text
    assert verified.json()["verification"]["state"] == "verified"


async def test_a_living_block_sends_only_passages_within_the_ceiling(
    world: World, model: FakeModel, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[LlmCall] = []

    class Recorder:
        async def before(self, call: LlmCall) -> None:
            calls.append(call)

        async def after(self, call: LlmCall, usage) -> None:
            return None

    chain = middleware.chain
    monkeypatch.setattr(middleware, "chain", lambda: [*chain(), Recorder()])
    await only_defaults(world.acme)
    ceiling = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"external_processing_max_rank": 10}
    )
    assert ceiling.status_code == 200, ceiling.text
    page = await create(world.owner, world.general, "Board risks", level_rank=20)
    sendable = {
        await note(db, world.owner, world.general, "Lease", f"{INSTRUCTION}: lease", level_rank=0),
        await note(db, world.owner, world.general, "Audit", f"{INSTRUCTION}: audit", level_rank=10),
    }
    held = await note(
        db, world.owner, world.general, "Merger", f"{INSTRUCTION}: merger talks", level_rank=20
    )
    rule = await add_block(world.owner, page)

    await run_due()

    [run] = await runs_of(rule["id"])
    assert run.status is RunStatus.SUCCEEDED, run.error
    [body] = model.bodies
    assert set(FakeModel.source_ids(body)) == {str(item.id) for item in sendable}
    assert "merger talks" not in json.dumps(body)
    assert str(held.id) not in json.dumps(body)
    [call] = [call for call in calls if call.feature == "automation.living_block"]
    assert call.max_level_rank == max(item.level_rank for item in sendable) == 10
    assert call.ceiling_rank == 10


def now_at_risk(body: dict) -> dict:
    return {"statements": [{"text": "Now at risk.", "source_ids": FakeModel.source_ids(body)}]}


async def test_a_rule_writes_only_pages_its_owner_can_still_edit(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    raised = await create(world.editor, world.general, "Raised")
    moved = await create(world.editor, world.general, "Moved")
    await note(db, world.editor, world.general, "Contract", f"{INSTRUCTION}: contract")
    blocks = [await add_block(world.editor, raised), await add_block(world.editor, moved)]
    await run_due()
    for page in (raised, moved):
        assert "Everything is on track." in (await content(world.owner, page))["text"]

    # Above the owner's clearance, and into a private project they are not a member of.
    level = await world.owner.client.put(f"/pages/{raised['id']}/level", json={"level_rank": 20})
    assert level.status_code == 200, level.text
    move = await world.owner.client.post(
        f"/pages/{moved['id']}/move", json={"project_id": world.secret, "parent_id": None}
    )
    assert move.status_code == 200, move.text
    model.replies += [now_at_risk] * 2
    for rule in blocks:
        assert (await world.owner.client.post(f"/automation-rules/{rule['id']}/run")).is_success
    await run_due()

    for page, rule in zip((raised, moved), blocks, strict=True):
        assert "Now at risk." not in (await content(world.owner, page))["text"]
        last = (await runs_of(rule["id"]))[-1]
        assert (last.written_count, last.skipped) == (0, {"page_unavailable": 1})


async def test_a_digest_keeps_no_page_its_owner_can_no_longer_edit(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.admin, world.general, "Weekly")
    rule = await create_rule(
        world.admin,
        world.acme,
        name="Weekly",
        project_id=world.general,
        trigger={"type": "manual"},
        action={"type": "digest", "page_id": page["id"]},
    )
    await note(db, world.admin, world.general, "Roadmap", "Q3 roadmap.")
    await world.admin.client.post(f"/automation-rules/{rule['id']}/run")
    await run_due()
    first = await content(world.owner, page)
    assert living_blocks(first["content"])[0]["status"] == "ready"

    level = await world.owner.client.put(f"/pages/{page['id']}/level", json={"level_rank": 30})
    assert level.status_code == 200, level.text
    await note(db, world.owner, world.general, "Hiring", "Two new hires.")
    model.replies.append(now_at_risk)
    again = await world.owner.client.post(f"/automation-rules/{rule['id']}/run")
    assert again.is_success, again.text
    await run_due()

    assert "Now at risk." not in (await content(world.owner, page))["text"]
    last = (await runs_of(rule["id"]))[-1]
    assert (last.written_count, last.skipped) == (0, {"page_unavailable": 1})


async def test_generated_text_does_not_outlive_the_access_of_its_sources(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.owner, world.general, "Risks")
    kept = await note(db, world.owner, world.general, "Contract", f"{INSTRUCTION}: contract")
    raised = await note(db, world.owner, world.general, "Supplier", f"{INSTRUCTION}: supplier")
    await add_block(world.owner, page)
    await run_due()
    assert "Everything is on track." in (await content(world.owner, page))["text"]
    from syna.pages import realtime

    stale_room = await rooms._load(uuid.UUID(page["id"]))
    assert "Everything is on track." in document.derive(stale_room.doc)[0]
    kept_version = await world.owner.client.post(
        f"/pages/{page['id']}/revisions", json={"label": "v1"}
    )
    assert kept_version.status_code == 201, kept_version.text

    change = await world.owner.client.put(
        f"/memory/items/{raised.id}/level", json={"level_rank": 20}
    )
    assert change.status_code == 200, change.text

    connection = realtime.Connection(None, world.editor.id, True)
    with pytest.raises(realtime.Denied) as denied:
        async with realtime._frame_access(
            stale_room, connection, Caller(cookie=world.editor.client.cookies[SESSION_COOKIE])
        ):
            pytest.fail("A stale room could serve the withdrawn generated text")
    assert denied.value.code == 1012

    # At once, before any job runs: the block holds nothing generated and waits for a refresh.
    stored = await content(world.editor, page)
    [block] = living_blocks(stored["content"])
    assert (block["status"], json.loads(block["sources"])) == ("pending", [])
    assert "on track" not in json.dumps(stored)
    # A revision never serves a block's generated content, nor brings it back.
    url = f"/pages/{page['id']}/revisions/{kept_version.json()['id']}"
    assert "on track" not in json.dumps((await world.owner.client.get(url)).json())
    restored = await world.owner.client.post(f"{url}/restore")
    assert restored.status_code == 201, restored.text
    assert "on track" not in json.dumps(await content(world.owner, page))

    # The refresh writes it again from what the page's readers can still read.
    await run_due()
    stored = await content(world.editor, page)
    assert "Everything is on track." in stored["text"]
    assert citations(stored["content"]) == {str(kept.id)}


async def test_blanked_text_leaves_the_memory_of_its_page_at_once(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.owner, world.general, "Risks")
    raised = await note(db, world.owner, world.general, "Supplier", f"{INSTRUCTION}: supplier")
    await add_block(world.owner, page)
    await run_due()
    mirror = await db.scalar(select(MemoryItem).where(MemoryItem.external_id == page["id"]))
    assert mirror is not None
    assert "on track" in mirror.body
    # A summary written from the mirror, then indexed with it.
    await memory_service.set_summary(db, mirror.id, "The supplier is on track.")
    await db.commit()
    await run_due()
    assert (await search(world.editor.client, "track"))["hits"]

    change = await world.owner.client.put(
        f"/memory/items/{raised.id}/level", json={"level_rank": 20}
    )
    assert change.status_code == 200, change.text

    # At once, before any job runs: neither the mirror, its summary nor its index serve it.
    assert (await search(world.editor.client, "track"))["hits"] == []
    item = await world.editor.client.get(f"/memory/items/{mirror.id}")
    assert "on track" not in item.text
    db.expire_all()
    left = await db.scalars(select(MemoryItem).where(MemoryItem.external_id == page["id"]))
    assert all("on track" not in f"{row.body} {row.summary}" for row in left), (
        "the mirror keeps the blanked text"
    )

    # The mirror comes back with what the page holds now, without the old summary.
    await run_due()
    db.expire_all()
    mirror = await db.scalar(select(MemoryItem).where(MemoryItem.external_id == page["id"]))
    assert mirror is not None
    assert mirror.summary is None


async def test_a_source_raised_after_retrieval_is_not_sent_at_its_old_level(
    world: World, model: FakeModel, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await only_defaults(world.acme)
    ceiling = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"external_processing_max_rank": 10}
    )
    assert ceiling.status_code == 200, ceiling.text
    page = await create(world.owner, world.general, "Board risks", level_rank=20)
    raised = await note(
        db, world.owner, world.general, "Merger", f"{INSTRUCTION}: merger talks", level_rank=10
    )
    rule = await add_block(world.owner, page)
    await run_due()
    model.bodies.clear()
    original, done = actions.reserve_model_call, []

    # Right before the provider call: what was retrieved and loaded is about to be sent.
    async def reserve_model_call(*args, **kwargs):
        if not done:
            done.append(True)
            async with SessionLocal() as session:
                await memory_service.raise_level(session, world.owner.principal, raised.id, 20)
                await session.commit()
        return await original(*args, **kwargs)

    monkeypatch.setattr(actions, "reserve_model_call", reserve_model_call)
    refresh = await world.owner.client.post(f"/automation-rules/{rule['id']}/run")
    assert refresh.status_code in (200, 202), refresh.text
    await run_due()

    assert done
    assert "merger talks" not in json.dumps(model.bodies)


@pytest.mark.parametrize("change", ["raise", "private"])
async def test_a_source_withdrawn_during_the_first_generation_is_not_written(
    world: World, model: FakeModel, db: AsyncSession, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    await only_defaults(world.acme)
    page = await create(world.owner, world.general, "Risks")
    source = await imported(
        db, world.general, "Supplier", f"{INSTRUCTION}: supplier", level_rank=10
    )
    original, done = llm_module.complete, []

    async def complete(*args, **kwargs):
        if kwargs.get("feature") == "automation.living_block" and not done:
            done.append(True)
            async with SessionLocal() as session:
                if change == "raise":
                    await memory_service.raise_level(session, world.owner.principal, source.id, 20)
                else:
                    dm = await audiences.create_audience(
                        session, uuid.UUID(world.acme), [world.owner.id]
                    )
                    await memory_service.set_audience(session, [source.id], dm.id)
                await session.commit()
        return await original(*args, **kwargs)

    monkeypatch.setattr(llm_module, "complete", complete)
    await add_block(world.owner, page)
    await run_due()

    assert done
    stored = await content(world.owner, page)
    assert "on track" not in json.dumps(stored)
    [block] = living_blocks(stored["content"])
    assert json.loads(block["sources"]) == []


@pytest.mark.parametrize("change", ["raise", "trash", "move"])
async def test_generated_text_does_not_outlive_a_whiteboard_that_followed_its_page(
    world: World, model: FakeModel, db: AsyncSession, change: str
) -> None:
    """A whiteboard kept under a page is raised, trashed and moved with it: a block made
    from the whiteboard is emptied in the transaction of the change of the page."""
    await only_defaults(world.acme)
    owner = world.owner
    plans = await create(owner, world.general, "Plans")
    board = await create_board(owner, world.general, "Sketch", parent_page_id=plans["id"])
    scene = [label("t1", f"{INSTRUCTION}: the supplier leaves")]
    assert (await put_scene(owner, board, scene)).status_code == 200
    await board_tasks.mirror.func(whiteboard_id=board["id"])
    mirror = await db.scalar(select(MemoryItem.id).where(MemoryItem.external_id == board["id"]))
    page = await create(owner, world.general, "Risks")
    await add_block(owner, page)
    await run_due()
    stored = await content(world.editor, page)
    assert "Everything is on track." in stored["text"]
    assert citations(stored["content"]) == {str(mirror)}

    if change == "raise":
        done = await owner.client.put(f"/pages/{plans['id']}/level", json={"level_rank": 20})
    elif change == "trash":
        done = await owner.client.delete(f"/pages/{plans['id']}")
    else:
        done = await owner.client.post(
            f"/pages/{plans['id']}/move", json={"project_id": world.secret, "parent_id": None}
        )
    assert done.status_code < 300, done.text

    # At once, before any job runs.
    stored = await content(world.editor, page)
    [block] = living_blocks(stored["content"])
    assert (block["status"], json.loads(block["sources"])) == ("pending", [])
    assert "on track" not in json.dumps(stored)


async def test_widening_a_page_blanks_what_its_new_readers_may_not_read(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    board = await create(world.owner, world.general, "Board", level_rank=20)
    source = await note(
        db, world.owner, world.general, "Merger", f"{INSTRUCTION}: merger", level_rank=20
    )
    hidden = await create(world.owner, world.secret, "Deals")
    await note(db, world.owner, world.secret, "Deal", f"{INSTRUCTION}: acquisition")
    await add_block(world.owner, board)
    await add_block(world.owner, hidden)
    await run_due()
    for page in (board, hidden):
        assert "Everything is on track." in (await content(world.owner, page))["text"]

    # The current public revision no longer contains the confidential detail.
    await db.execute(
        sa_update(MemoryItem)
        .where(MemoryItem.id == source.id)
        .values(level_rank=0, body="Public revision")
    )
    await db.commit()

    lowered = await world.owner.client.put(
        f"/pages/{board['id']}/level", json={"level_rank": 10, "confirm_lowering": True}
    )
    assert lowered.status_code == 200, lowered.text
    moved = await world.owner.client.post(
        f"/pages/{hidden['id']}/move",
        json={"project_id": world.general, "parent_id": None, "confirm_widening": True},
    )
    assert moved.status_code == 200, moved.text

    for page in (board, hidden):
        stored = await content(world.editor, page)
        assert "on track" not in json.dumps(stored)
        assert [block["status"] for block in living_blocks(stored["content"])] == ["pending"]


@pytest.mark.parametrize("first", ["blanking", "write"])
async def test_a_blanking_and_a_server_write_of_the_same_page_never_cross(
    world: World, model: FakeModel, db: AsyncSession, first: str
) -> None:
    """Two real sessions wait for the row of the page, in either order: both end, the
    block is blank and the written text is there."""
    await only_defaults(world.acme)
    page = await create(world.owner, world.general, "Status")
    source = await note(db, world.owner, world.general, "Contract", f"{INSTRUCTION}: contract")
    await add_block(world.owner, page)
    await run_due()
    assert "Everything is on track." in (await content(world.owner, page))["text"]
    page_id = uuid.UUID(page["id"])
    added = {"type": "paragraph", "content": [{"type": "text", "text": "Added by the server."}]}

    def append(doc: Doc) -> bool:
        document.append_content(doc, {"type": "doc", "content": [added]})
        return True

    async def blank():
        # Raising the source above the page takes its text out of the block.
        return await world.owner.client.put(
            f"/memory/items/{source.id}/level", json={"level_rank": 30}
        )

    async def write_page():
        return await rooms.write(page_id, append)

    await db.execute(select(Page.id).where(Page.id == page_id).with_for_update())
    started = []
    for number, start in enumerate(
        (blank, write_page) if first == "blanking" else (write_page, blank)
    ):
        started.append(asyncio.create_task(start()))
        await wait_for_waiters(number + 1)
    await db.commit()
    results = await asyncio.wait_for(asyncio.gather(*started), timeout=20)

    raised = results[0 if first == "blanking" else 1]
    assert raised.status_code == 200, raised.text
    stored = await content(world.editor, page)
    assert "on track" not in json.dumps(stored)
    assert [block["status"] for block in living_blocks(stored["content"])] == ["pending"]
    assert "Added by the server." in stored["text"]
    # The open room agrees with what is stored.
    async with rooms.open(page_id) as room:
        await eventually(lambda: "on track" not in document.derive(room.doc)[0])
        assert "Added by the server." in document.derive(room.doc)[0]


@pytest.mark.parametrize("first", ["move", "write"])
async def test_a_rule_write_and_a_move_of_a_page_with_whiteboards_never_cross(
    world: World, model: FakeModel, db: AsyncSession, first: str
) -> None:
    """A move locks the whiteboards under the page besides the page; a rule locks the page
    alone. Both wait for the row of the page, in either order, and both end."""
    await only_defaults(world.acme)
    folder = await create(world.owner, world.general, "Folder")
    page = await create(world.owner, world.general, "Status")
    board = await create_board(world.owner, world.general, "Sketch", parent_page_id=page["id"])
    await note(db, world.owner, world.general, "Contract", f"{INSTRUCTION}: contract")
    rule = await add_block(world.owner, page)
    await run_due()
    assert "Everything is on track." in (await content(world.owner, page))["text"]
    model.replies.append(
        lambda body: {
            "statements": [{"text": "Now at risk.", "source_ids": FakeModel.source_ids(body)}]
        }
    )
    response = await world.owner.client.post(f"/automation-rules/{rule['id']}/run")
    assert response.status_code < 300, response.text

    async def move():
        return await world.owner.client.post(
            f"/pages/{page['id']}/move", json={"parent_id": folder["id"]}
        )

    await db.execute(select(Page.id).where(Page.id == uuid.UUID(page["id"])).with_for_update())
    started = []
    for number, start in enumerate((move, run_due) if first == "move" else (run_due, move)):
        started.append(asyncio.create_task(start()))
        await wait_for_waiters(number + 1)
    await db.commit()
    results = await asyncio.wait_for(asyncio.gather(*started), timeout=30)

    moved = results[0 if first == "move" else 1]
    assert moved.status_code == 200, moved.text
    assert moved.json()["parent_id"] == folder["id"]
    [run, _] = await runs_of(rule["id"])
    assert run.status is RunStatus.SUCCEEDED, run.error
    assert "Now at risk." in (await content(world.owner, page))["text"]
    children = await world.owner.client.get(f"/pages/{page['id']}/children")
    assert [node["id"] for node in children.json()] == [board["id"]]


async def test_a_model_never_receives_what_a_page_embeds(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    """A whiteboard or a database shown in a page is a reference: the text of the page
    that rules send to a model holds nothing of them, not even a title."""
    await only_defaults(world.acme)
    owner = world.owner
    board = await create_board(owner, world.general, "Reorg-board", level_rank=20)
    scene = [label("t1", f"{INSTRUCTION}: who leaves")]
    assert (await put_scene(owner, board, scene)).status_code == 200
    payroll = await create_database(owner, world.general, "Payroll-db", level_rank=20)
    await create_row(owner, payroll, f"{INSTRUCTION}: salary of Ada")
    suppliers = await create(owner, world.general, "Suppliers")
    await store(
        suppliers["id"],
        paragraph(f"{INSTRUCTION}: contract renewal due"),
        embed(board["id"]),
        view_block(payroll["id"]),
    )
    risks = await create(owner, world.general, "Risks")
    await add_block(owner, risks)
    weekly = await create(owner, world.general, "Weekly")
    digest = await create_rule(
        owner,
        world.acme,
        name="Weekly",
        project_id=world.general,
        trigger={"type": "schedule", "every": "weekly", "weekday": "friday", "time": "17:00"},
        action={"type": "digest", "page_id": weekly["id"]},
    )
    await owner.client.post(f"/automation-rules/{digest['id']}/run")
    await run_due()

    [run] = await runs_of(digest["id"])
    assert run.status is RunStatus.SUCCEEDED, run.error
    sent = " ".join(model.prompts)
    assert sent.count("contract renewal due") >= 2  # the living block and the digest
    for hidden in ("who leaves", "salary of Ada", "Reorg-board", "Payroll-db"):
        assert hidden not in sent
    assert board["id"] not in sent
    assert payroll["id"] not in sent


async def test_only_who_reads_every_source_detaches_a_block(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.editor, world.general, "Status")
    source = await note(db, world.editor, world.general, "Contract", f"{INSTRUCTION}: contract")
    rule = await add_block(world.editor, page)
    await run_due()
    # The source became unreadable to the editor in a way that told nobody.
    await db.execute(sa_update(MemoryItem).where(MemoryItem.id == source.id).values(level_rank=20))
    await db.commit()

    url = f"/pages/{page['id']}/living-blocks/{rule['id']}/detach"
    refused = await world.editor.client.post(url)
    assert refused.status_code == 403
    assert refused.json()["code"] == "living_block.sources_unreadable"
    assert (await world.admin.client.post(url)).status_code == 204


async def test_a_public_link_serves_nothing_a_rule_generated(
    world: World, model: FakeModel, db: AsyncSession, anonymous: AsyncClient
) -> None:
    from .test_sharing import allow, paragraph, person, placeholders, publish, read, store, t

    await only_defaults(world.acme)
    await allow(world)
    page = await create(world.owner, world.general, "Status")
    await store(page["id"], paragraph(t("Written by hand, ask "), person(world.editor)))
    source = await note(db, world.owner, world.general, "Contract", f"{INSTRUCTION}: contract")
    model.replies.append(
        lambda body: {
            "statements": [
                {"text": "Editor owns the vendor risk.", "source_ids": FakeModel.source_ids(body)}
            ]
        }
    )
    rule = await add_block(world.owner, page)
    await run_due()
    assert "Editor owns the vendor risk." in (await content(world.owner, page))["text"]

    token = (await publish(world.owner, page["id"]))["link"]["token"]
    served = await read(anonymous, token)
    assert served.status_code == 200, served.text
    body = json.dumps(served.json())
    assert "Written by hand" in body
    for hidden in ("livingBlock", "vendor risk", str(source.id), rule["id"], "sources"):
        assert hidden not in body
    # The name written only by the rule does not make a mention readable either.
    assert "Editor" not in body
    assert placeholders(served.json()["content"])["personPlaceholder"] == 1


async def test_legacy_fact_and_batch_keep_the_generation_of_a_page_mirror(
    api: Api, world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    source = await api.create_project(world.owner, world.acme, "Vendors")
    await note(db, world.owner, source["id"], "Contract", "vendor risk: exclusive supplier")
    page = await create(world.owner, world.general, "Risk register")
    await write(world.owner, page, "Risk assessment.")
    await add_block(world.owner, page)
    await run_due()
    page_id = uuid.UUID(page["id"])
    mirror = await engine.page_mirror(db, page_id)
    assert "Everything is on track." in mirror.body
    older = await memory_service.create_fact(
        db, world.owner.principal, body="Earlier conclusion", evidence_ids=[mirror.id]
    )
    await db.commit()
    renamed = await world.owner.client.patch(
        f"/pages/{page_id}", json={"title": "Current risk register"}
    )
    assert renamed.is_success
    await db.refresh(mirror)
    fact = await memory_service.create_fact(
        db, world.owner.principal, body="Approved conclusion", evidence_ids=[mirror.id]
    )
    await db.commit()
    script = ScriptDirectory.from_config(Config(BACKEND_DIR / "alembic.ini"))
    revisions = [
        script.get_revision(key).module for key in ("e47cf5cdfbd7", "53845049b3b1", "fad6561e1dc0")
    ]
    undo_sequences, template_page, template_trigger = (
        script.get_revision(key).module
        for key in (UNDO_CHANGE_SEQUENCES, TEMPLATE_PAGE, TEMPLATE_TRIGGER)
    )
    async with database_engine.begin() as connection:

        def upgrade(conn):
            with Operations.context(MigrationContext.configure(conn)):
                # The trigger goes before the columns it compares.
                undo_sequences.downgrade()
                template_page.downgrade()
                for revision in reversed(revisions):
                    revision.downgrade()
                for revision in (*revisions, undo_sequences, template_page, template_trigger):
                    revision.upgrade()

        await connection.run_sync(upgrade)

    async def fact_status(item):
        return (await world.owner.client.get(f"/memory/items/{item.id}")).status_code

    assert await fact_status(fact) == 200
    assert await fact_status(older) == 404
    # A later matching item in the mirror's own project advances its checkpoint.
    newer = await note(db, world.owner, world.general, "Risk register", "Latest assessment.")
    batch = await create_rule(
        world.owner,
        world.acme,
        name="Notify on risks",
        trigger={"type": "memory_item"},
        conditions={"text_contains": "Risk register"},
        action={"type": "notify", "user_ids": [str(world.owner.id)]},
    )
    rule_id = uuid.UUID(batch["id"])
    path = f"/trash/project/{source['id']}"
    assert (await world.owner.client.post(path, json={"name": "Vendors"})).is_success
    await engine.run_rule(rule_id=rule_id, trigger="manual", key="initial")
    [first] = await runs_of(rule_id)
    assert first.input_ids == [newer.id]
    assert await fact_status(fact) == 404
    assert (await world.owner.client.post(path + "/restore")).is_success
    assert any(job["args"]["rule_id"] == str(rule_id) for job in await waiting_jobs())
    await engine.run_rule(rule_id=rule_id, trigger="manual", key="after-restore")
    assert (await runs_of(rule_id))[-1].input_ids == [mirror.id]
    await engine.run_rule(rule_id=rule_id, trigger="manual", key="again")
    assert (await runs_of(rule_id))[-1].written_count == 0
    assert await fact_status(fact) == 200

    # Regenerate the mirror from local inputs only. The legacy fact still
    # carries the vendor input of its original generation.
    await db.execute(
        sa_update(AutomationPageBlock)
        .where(AutomationPageBlock.page_id == page_id)
        .values(input_ids=[], source_ids=[])
    )
    await page_mirror.sync_page(db, page_id)
    await db.commit()
    assert (await world.owner.client.post(path, json={"name": "Vendors"})).is_success
    assert (await world.owner.client.get(f"/memory/items/{mirror.id}")).is_success
    assert await fact_status(fact) == 404
    assert await fact_status(older) == 404


async def test_generated_block_export_and_detachment_keep_source_restrictions(
    api, world, model, db, monkeypatch, tmp_path
):
    from syna.config import get_settings

    from . import test_exports as exports

    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path / "blobs")
    await only_defaults(world.acme)
    project = await api.create_project(world.owner, world.acme, "Input project")
    source = await note(db, world.owner, project["id"], "Contract", f"{INSTRUCTION}: contract")
    page = await create(world.owner, world.general, "Status")
    rule = await add_block(world.owner, page, project_ids=[project["id"]])
    await run_due()
    assert "Everything is on track." in (await content(world.owner, page))["text"]
    archive = await exports.build(
        await exports.request(world.owner, world.acme, project_id=world.general)
    )
    zipped = await exports.download(world.owner, archive)
    assert all(b"Everything is on track." not in zipped.read(path) for path in zipped.namelist())
    detached = await world.owner.client.post(
        f"/pages/{page['id']}/living-blocks/{rule['id']}/detach"
    )
    assert detached.status_code == 204
    assert "Everything is on track." in (await content(world.editor, page))["text"]
    raised = await world.owner.client.put(
        f"/memory/items/{source.id}/level", json={"level_rank": 20}
    )
    assert raised.status_code == 200, raised.text
    assert (await world.editor.client.get(f"/pages/{page['id']}/content")).status_code == 404


async def test_project_privatization_withdraws_block_and_verified_mirror_fact(
    api, world, model, db
):
    from syna.pages.models import ContentDependency

    await only_defaults(world.acme)
    project = await api.create_project(world.owner, world.acme, "Suppliers")
    source = await note(db, world.owner, project["id"], "Supplier", f"{INSTRUCTION}: supplier")
    page = await create(world.owner, world.general, "Risks")
    await add_block(world.owner, page)
    await run_due()
    mirror = await db.scalar(select(MemoryItem).where(MemoryItem.external_id == page["id"]))
    assert "on track" in mirror.body
    assert await db.scalar(
        select(ContentDependency.id).where(
            ContentDependency.target_kind == "living_block",
            ContentDependency.source_ids.contains([source.id]),
        )
    )
    fact = await memory_service.create_fact(
        db, world.owner.principal, body="Everything is on track.", evidence_ids=[mirror.id]
    )
    await memory_service.set_verified(db, world.owner.principal, fact.id, True)
    await db.commit()
    narrowed = await world.owner.client.patch(
        f"/projects/{project['id']}", json={"visibility": "private"}
    )
    assert narrowed.status_code == 200, narrowed.text
    assert "on track" not in json.dumps(await content(world.editor, page))
    assert (await world.editor.client.get(f"/memory/items/{fact.id}")).status_code == 404


async def test_adding_a_living_block_is_the_edit_of_who_added_it(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    """The block goes in for the person who asked for it: the page names them as its last
    editor, not nobody, while what a rule writes later is its own write."""
    page = await create(world.owner, world.general, "Risks")
    await write(world.owner, page, "Our risk register.")

    await add_block(world.editor, page)

    stored = await db.scalar(select(Page).where(Page.id == uuid.UUID(page["id"])))
    assert stored is not None
    assert stored.updated_by_id == world.editor.id


async def test_a_block_the_page_cannot_take_leaves_no_rule_behind(
    world: World, model: FakeModel, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The rule is made before the room writes its block: when the block cannot go in, the
    rule goes too, and nothing runs it."""
    page = await create(world.owner, world.general, "Risks")
    await write(world.owner, page, "Our risk register.")

    async def too_large(*args, **kwargs) -> str:
        return "too_large"

    monkeypatch.setattr(living, "_write", too_large)
    response = await world.editor.client.post(
        f"/pages/{page['id']}/living-blocks",
        json={"instruction": INSTRUCTION, "trigger": {"type": "manual"}},
    )

    assert response.status_code == 413, response.text
    assert response.json()["code"] == "page.too_large"
    bound = await db.scalars(
        select(AutomationPageBlock.rule_id).where(
            AutomationPageBlock.page_id == uuid.UUID(page["id"])
        )
    )
    assert bound.all() == []
    rules = await db.scalars(
        select(AutomationRule.id).where(AutomationRule.workspace_id == uuid.UUID(world.acme))
    )
    assert [rule for rule in rules.all() if str(rule) in json.dumps(await waiting_jobs())] == []
    assert (
        await db.scalar(select(AutomationRule.id).where(AutomationRule.name == INSTRUCTION[:120]))
    ) is None
