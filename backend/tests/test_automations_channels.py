"""Rules that speak in a channel: a notification or a digest posted as the rule, only with what
every reader of the channel can read, refused at configuration when that can never hold, and
never mirrored back into the memory where it would trigger rules again."""

import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.automations import actions
from syna.automations.models import RunStatus
from syna.db import SessionLocal
from syna.memory import service as memory
from syna.memory.models import MemoryItem
from syna.messaging.integration_models import AssistantRequest
from syna.messaging.models import Message

from .automation_support import create_rule, install_model, only_defaults, run_due, runs_of
from .conftest import Actor, Api, World
from .messaging import create_channel, open_direct, post
from .search_support import note
from .test_guests import invite_guest


async def rule_messages(db: AsyncSession, channel: dict) -> list[Message]:
    found = list(
        await db.scalars(
            select(Message)
            .where(
                Message.conversation_id == uuid.UUID(channel["id"]),
                Message.author_kind == "integration",
            )
            .order_by(Message.seq)
        )
    )
    await db.commit()
    return found


async def test_a_notification_posts_the_item_where_every_reader_can_read_it(
    world: World, db: AsyncSession
) -> None:
    channel = await create_channel(world.admin, world.general, "outages", level_rank=10)
    rule = await create_rule(
        world.admin,
        world.acme,
        name="Outages",
        trigger={"type": "memory_item", "debounce_seconds": 0},
        conditions={"text_contains": "OUTAGE"},
        action={"type": "notify", "conversation_id": channel["id"]},
    )
    item = await note(db, world.editor, world.general, "Status", "Outage in Milan.", level_rank=10)
    # Above the channel's level, and in a project its readers do not reach.
    await note(db, world.admin, world.general, "Board", "Outage of the board.", level_rank=20)
    await note(db, world.owner, world.secret, "Plan", "Outage plan.", level_rank=0)
    await run_due()

    [message] = await rule_messages(db, channel)
    assert message.body == f"[[memory:{item.id}]]"
    assert message.integration["name"] == "Outages"
    assert message.integration["source"] == f"automation:{rule['id']}"
    runs = await runs_of(rule["id"])
    assert [run.status for run in runs] == [RunStatus.SUCCEEDED] * 3
    assert sum(run.written_count for run in runs) == 1
    assert sum(run.skipped.get("confidentiality", 0) for run in runs) == 2


async def test_what_a_rule_posts_is_not_mirrored_and_triggers_no_rule(
    world: World, db: AsyncSession
) -> None:
    channel = await create_channel(world.admin, world.general, "deploys", level_rank=10)
    rule = await create_rule(
        world.admin,
        world.acme,
        name="Echo",
        trigger={"type": "memory_item", "debounce_seconds": 0},
        conditions={"source_types": ["messaging"]},
        action={"type": "notify", "conversation_id": channel["id"]},
    )
    await post(world.editor, channel, "deployed build 42")
    await run_due()
    await run_due()

    assert len(await rule_messages(db, channel)) == 1
    assert len(await runs_of(rule["id"])) == 1
    bodies = list(
        await db.scalars(
            select(MemoryItem.body).where(MemoryItem.connection_id == uuid.UUID(channel["id"]))
        )
    )
    await db.commit()
    assert any("deployed build 42" in body for body in bodies)
    assert not any("[[memory:" in body or "Echo" in body for body in bodies)


async def test_a_digest_in_a_channel_carries_only_what_its_readers_can_read(
    api: Api, world: World, db: AsyncSession
) -> None:
    channel = await create_channel(world.admin, world.general, "weekly", level_rank=10)
    rule = await create_rule(
        world.admin,
        world.acme,
        name="Weekly",
        trigger={"type": "manual"},
        action={"type": "digest", "target": "channel", "conversation_id": channel["id"]},
    )
    project = await api.create_project(world.owner, world.acme, "Plans")
    visible = await note(db, world.editor, project["id"], "Roadmap", "Q3.", level_rank=0)
    await note(db, world.owner, world.general, "Layoffs", "Plan.", level_rank=30)
    await note(db, world.owner, world.secret, "Acquisition", "Target.", level_rank=0)
    assert (await world.admin.client.post(f"/automation-rules/{rule['id']}/run")).is_success
    await run_due()

    [message] = await rule_messages(db, channel)
    assert "Roadmap" in message.body
    assert f"[[memory:{visible.id}]]" in message.body
    assert "Layoffs" not in message.body
    assert "Acquisition" not in message.body

    from alembic.config import Config
    from alembic.script import ScriptDirectory
    from sqlalchemy import delete

    from syna.pages.models import ContentDependency

    dep = await db.scalar(
        select(ContentDependency).where(ContentDependency.target_id == message.id)
    )
    assert visible.id in dep.source_ids
    await db.execute(delete(ContentDependency).where(ContentDependency.id == dep.id))
    migration = ScriptDirectory.from_config(Config("alembic.ini")).get_revision("547263946591")
    await migration.module._recover(await db.connection())
    await db.commit()
    dep = await db.scalar(
        select(ContentDependency).where(ContentDependency.target_id == message.id)
    )
    assert visible.id in dep.source_ids
    narrowed = await world.owner.client.patch(
        f"/projects/{project['id']}", json={"visibility": "private"}
    )
    assert narrowed.status_code == 200
    await db.refresh(message)
    assert message.body == ""
    assert message.deleted_at is not None

    # A guest reads the channel and nothing of the memory: the next digest is not posted.
    await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", channel)
    await note(db, world.editor, world.general, "Launch", "Friday.", level_rank=0)
    assert (await world.admin.client.post(f"/automation-rules/{rule['id']}/run")).is_success
    await run_due()
    assert len(await rule_messages(db, channel)) == 1
    last = (await runs_of(rule["id"]))[-1]
    assert last.written_count == 0
    assert last.skipped == {"confidentiality": 1}


async def test_a_channel_that_can_never_receive_the_rule_is_refused(api: Api, world: World) -> None:
    channel = await create_channel(world.owner, world.general, "general-news", level_rank=10)
    hidden = await create_channel(world.owner, world.general, "board", is_private=True)
    direct = await open_direct(world.owner, world.acme, world.editor)

    async def attempt(project_id: str | None, action: dict, **fields) -> dict:
        response = await world.owner.client.post(
            f"/workspaces/{world.acme}/automation-rules",
            json={
                "name": "Rule",
                "project_id": project_id,
                "trigger": {"type": "memory_item"},
                "action": action,
                **fields,
            },
        )
        assert response.status_code in (404, 422), response.text
        return response.json()

    notify = {"type": "notify", "conversation_id": channel["id"]}
    # The Secret project is read by fewer people than the channel.
    refused = await attempt(world.secret, notify)
    assert refused["code"] == "automation_rule.channel_audience"
    assert refused["params"] == {"reason": "project"}
    refused = await attempt(None, notify, conditions={"min_level_rank": 20})
    assert refused["code"] == "automation_rule.channel_audience"
    assert refused["params"] == {"reason": "level"}
    refused = await attempt(None, {"type": "notify", "conversation_id": direct["id"]})
    assert refused["code"] == "automation_rule.channel_target"

    # A channel the author does not read answers like one that does not exist.
    unreadable = await world.admin.client.post(
        f"/workspaces/{world.acme}/automation-rules",
        json={
            "name": "Rule",
            "trigger": {"type": "memory_item"},
            "action": {"type": "notify", "conversation_id": hidden["id"]},
        },
    )
    missing = await world.admin.client.post(
        f"/workspaces/{world.acme}/automation-rules",
        json={
            "name": "Rule",
            "trigger": {"type": "memory_item"},
            "action": {"type": "notify", "conversation_id": str(uuid.uuid4())},
        },
    )
    assert unreadable.status_code == missing.status_code == 404
    assert unreadable.json() == missing.json()


async def test_a_channel_with_a_guest_is_refused_and_checked_again_at_each_run(
    api: Api, world: World, db: AsyncSession
) -> None:
    shared = await create_channel(world.owner, world.general, "partners", level_rank=10)
    await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", shared)
    refused = await world.owner.client.post(
        f"/workspaces/{world.acme}/automation-rules",
        json={
            "name": "Rule",
            "trigger": {"type": "memory_item"},
            "action": {"type": "notify", "conversation_id": shared["id"]},
        },
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "automation_rule.channel_audience"
    assert refused.json()["params"] == {"reason": "guest"}

    # A guest who comes after the rule: nothing is posted from then on.
    channel = await create_channel(world.owner, world.general, "outages", level_rank=10)
    rule = await create_rule(
        world.owner,
        world.acme,
        name="Outages",
        trigger={"type": "memory_item", "debounce_seconds": 0},
        conditions={"text_contains": "OUTAGE"},
        action={"type": "notify", "conversation_id": channel["id"]},
    )
    await note(db, world.editor, world.general, "Status", "Outage in Milan.", level_rank=10)
    await run_due()
    [earlier] = await rule_messages(db, channel)
    # The existing sourced post must be withdrawn before the channel can admit a guest.
    removed = await world.owner.client.delete(f"/messages/{earlier.id}")
    assert removed.status_code == 204, removed.text
    await invite_guest(api, world.owner, world.acme, "gus@partner.example.com", channel)
    await note(db, world.editor, world.general, "Status", "Outage in Rome.", level_rank=10)
    await run_due()
    assert len(await rule_messages(db, channel)) == 1
    last = (await runs_of(rule["id"]))[-1]
    assert (last.written_count, last.skipped) == (0, {"confidentiality": 1})


async def test_what_a_rule_posts_never_asks_the_assistant(world: World, db: AsyncSession) -> None:
    channel = await create_channel(world.admin, world.general, "weekly", level_rank=10)
    rule = await create_rule(
        world.admin,
        world.acme,
        name="[[syna]] weekly",
        trigger={"type": "manual"},
        action={"type": "digest", "target": "channel", "conversation_id": channel["id"]},
    )
    await note(db, world.editor, world.general, "[[syna]] when is the launch?", "Q3.", level_rank=0)
    assert (await world.admin.client.post(f"/automation-rules/{rule['id']}/run")).is_success
    await run_due()

    [message] = await rule_messages(db, channel)
    assert message.integration["source"] == f"automation:{rule['id']}"
    assert await db.scalar(select(func.count()).select_from(AssistantRequest)) == 0


async def test_what_a_digest_imports_mentions_nobody_and_refers_to_nothing(
    world: World, db: AsyncSession
) -> None:
    from syna.messaging.models import Notification

    channel = await create_channel(world.admin, world.general, "weekly", level_rank=10)
    rule = await create_rule(
        world.admin,
        world.acme,
        name="Weekly [[here]]",
        trigger={"type": "manual"},
        action={
            "type": "digest",
            "target": "channel",
            "conversation_id": channel["id"],
            "title": "Digest [[everyone]]",
        },
    )
    item = await note(
        db,
        world.editor,
        world.general,
        f"[[everyone]] Urgent [[user:{world.viewer.id}]] http://localhost:5180/pages/{uuid.uuid4()}",
        "Act now.",
        level_rank=0,
    )
    before = await db.scalar(select(func.count()).select_from(Notification))
    await db.commit()
    assert (await world.admin.client.post(f"/automation-rules/{rule['id']}/run")).is_success
    await run_due()

    [message] = await rule_messages(db, channel)
    # Only the citation the server made is a reference; the words stay, as text.
    assert message.mentions == [{"type": "memory", "id": str(item.id)}]
    assert "everyone" in message.body
    assert "Urgent" in message.body
    after = await db.scalar(select(func.count()).select_from(Notification))
    await db.commit()
    assert after == before


# --- Sources that change while a rule runs ------------------------------------------------

CHANGED = (
    "What this rule read may not be shown where it writes: a source is above the level of the "
    "destination, or changed while the rule ran. Nothing was written."
)


def raise_after(
    monkeypatch: pytest.MonkeyPatch,
    step: str,
    by: Actor,
    item_ids: list[uuid.UUID],
    level_rank: int,
) -> None:
    """Raise the items once ``step`` of the action is done: between their retrieval and the
    post."""
    original = getattr(actions, step)

    async def then_raise(*args, **kwargs):
        result = await original(*args, **kwargs)
        async with SessionLocal() as session:
            for item_id in item_ids:
                await memory.raise_level(session, by.principal, item_id, level_rank)
            await session.commit()
        return result

    monkeypatch.setattr(actions, step, then_raise)


@pytest.mark.parametrize("with_model", [True, False])
async def test_a_digest_is_not_posted_when_a_source_was_raised_while_it_was_written(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch, with_model: bool
) -> None:
    if with_model:
        install_model(monkeypatch)
    channel = await create_channel(world.admin, world.general, "weekly", level_rank=10)
    rule = await create_rule(
        world.admin,
        world.acme,
        name="Weekly",
        trigger={"type": "manual"},
        action={"type": "digest", "target": "channel", "conversation_id": channel["id"]},
    )
    item = await note(db, world.editor, world.general, "Roadmap", "Launch on 3 May.", level_rank=0)
    await run_due()
    # Above the channel's level once the digest is written, still readable by the rule's owner.
    raise_after(monkeypatch, "_digest_statements", world.owner, [item.id], 20)
    assert (await world.admin.client.post(f"/automation-rules/{rule['id']}/run")).is_success
    await run_due()

    assert await rule_messages(db, channel) == []
    last = (await runs_of(rule["id"]))[-1]
    assert (last.status, last.written_count) == (RunStatus.FAILED, 0)
    # The reason says nothing of which source changed, or how.
    assert last.error == CHANGED


async def test_a_notification_is_not_posted_when_its_item_was_raised_meanwhile(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    channel = await create_channel(world.admin, world.general, "outages", level_rank=10)
    rule = await create_rule(
        world.admin,
        world.acme,
        name="Outages",
        trigger={"type": "memory_item", "debounce_seconds": 0},
        conditions={"text_contains": "OUTAGE"},
        action={"type": "notify", "conversation_id": channel["id"]},
    )
    # The run has loaded the item and found the channel: raised before the post.
    raised: list[uuid.UUID] = []
    raise_after(monkeypatch, "_channel", world.owner, raised, 20)
    item = await note(db, world.editor, world.general, "Status", "Outage in Milan.", level_rank=10)
    raised.append(item.id)
    await run_due()

    assert await rule_messages(db, channel) == []
    last = (await runs_of(rule["id"]))[-1]
    assert (last.written_count, last.skipped) == (0, {"confidentiality": 1})


@pytest.mark.parametrize("with_model", [True, False])
async def test_a_dry_run_shows_nothing_built_from_what_the_caller_no_longer_reads(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch, with_model: bool
) -> None:
    if with_model:
        install_model(monkeypatch)
    channel = await create_channel(world.admin, world.general, "weekly", level_rank=10)
    rule = await create_rule(
        world.admin,
        world.acme,
        name="Weekly",
        project_id=world.general,
        trigger={"type": "manual"},
        action={"type": "digest", "target": "channel", "conversation_id": channel["id"]},
    )
    item = await note(db, world.editor, world.general, "Roadmap", "Launch on 3 May.", level_rank=0)
    await run_due()
    url = f"/automation-rules/{rule['id']}/dry-run"
    shown = await world.editor.client.post(url, json={})
    assert shown.status_code == 200, shown.text
    assert shown.json()["statements"]

    # The owner of the rule (clearance 20) still reads it, the caller (10) no longer does.
    raise_after(monkeypatch, "_digest_statements", world.owner, [item.id], 20)
    tried = await world.editor.client.post(url, json={})

    assert tried.status_code == 409, tried.text
    assert tried.json()["code"] == "automation_rule.action_failed"
    assert tried.json()["detail"] == CHANGED
    assert "Roadmap" not in tried.text


# --- Who may know of the runs ---------------------------------------------------------------


async def test_runs_on_a_private_conversation_are_only_for_who_reads_it(
    api: Api, world: World, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    private = await create_channel(world.editor, world.general, "reorg", is_private=True)
    rule = await create_rule(
        world.editor,
        world.acme,
        name="Mentions of the reorg",
        project_id=world.general,
        trigger={"type": "memory_item", "debounce_seconds": 0},
        conditions={"source_types": ["messaging"]},
        action={"type": "notify", "user_ids": [str(world.editor.id)]},
    )
    await post(world.editor, private, "the reorg starts in May")
    await run_due()
    url = f"/automation-rules/{rule['id']}/runs"
    [run] = (await world.editor.client.get(url)).json()["items"]
    assert run["target_type"] == "memory_item"
    overview = f"/workspaces/{world.acme}/automation-overview"

    async def known_to(client) -> tuple[list, tuple]:
        listed = await client.get(url)
        assert listed.status_code == 200, listed.text
        rules = (await client.get(overview)).json()["rules"]
        [entry] = [entry for entry in rules if entry["id"] == rule["id"]]
        return listed.json()["items"], (entry["runs_24h"], entry["last_run_at"])

    # The owner of the workspace is cleared for everything and is not in the conversation.
    assert await known_to(world.owner.client) == ([], (0, None))
    # A token of the member who reads it: only with the conversations option.
    plain, _ = await api.token(world.editor)
    assert await known_to(plain) == ([], (0, None))
    opted, _ = await api.token(world.editor, include_conversations=True)
    assert await known_to(opted) == ([run], (1, run["created_at"]))


async def test_runs_that_post_in_a_channel_are_only_for_who_reads_the_channel(
    api: Api, world: World, db: AsyncSession
) -> None:
    board = await create_channel(world.admin, world.general, "board", is_private=True)
    rule = await create_rule(
        world.admin,
        world.acme,
        name="Weekly",
        project_id=world.general,
        trigger={"type": "manual"},
        action={"type": "digest", "target": "channel", "conversation_id": board["id"]},
    )
    await note(db, world.editor, world.general, "Roadmap", "Q3.", level_rank=0)
    assert (await world.admin.client.post(f"/automation-rules/{rule['id']}/run")).is_success
    await run_due()
    assert len(await rule_messages(db, board)) == 1
    url = f"/automation-rules/{rule['id']}/runs"
    overview = f"/workspaces/{world.acme}/automation-overview"
    assert len((await world.admin.client.get(url)).json()["items"]) == 1
    missing = await world.owner.client.get(f"/automation-rules/{uuid.uuid4()}/runs")

    plain, _ = await api.token(world.admin)
    for outside in (world.owner.client, world.editor.client, plain):
        # Like a rule that does not exist, and absent from the overview with its numbers.
        hidden = await outside.get(url)
        assert (hidden.status_code, hidden.json()) == (404, missing.json())
        listed = (await outside.get(overview)).json()
        assert rule["id"] not in {entry["id"] for entry in listed["rules"]}
    opted, _ = await api.token(world.admin, include_conversations=True)
    assert len((await opted.get(url)).json()["items"]) == 1


async def test_a_run_that_posted_a_digest_is_hidden_from_who_no_longer_reads_a_source(
    world: World, db: AsyncSession
) -> None:
    channel = await create_channel(world.admin, world.general, "weekly", level_rank=10)
    rule = await create_rule(
        world.admin,
        world.acme,
        name="Weekly",
        project_id=world.general,
        trigger={"type": "manual"},
        action={"type": "digest", "target": "channel", "conversation_id": channel["id"]},
    )
    item = await note(db, world.editor, world.general, "Roadmap", "Q3.", level_rank=0)
    assert (await world.admin.client.post(f"/automation-rules/{rule['id']}/run")).is_success
    await run_due()
    url = f"/automation-rules/{rule['id']}/runs"
    assert len((await world.editor.client.get(url)).json()["items"]) == 1

    # The editor (clearance 10) still reads the channel, no longer what the run read.
    await memory.raise_level(db, world.owner.principal, item.id, 20)
    await db.commit()
    assert (await world.editor.client.get(url)).json()["items"] == []
    assert len((await world.admin.client.get(url)).json()["items"]) == 1


async def test_a_digest_is_not_posted_when_its_owner_lost_the_channel_while_it_was_written(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy import update

    from syna.workspaces.models import WorkspaceMember

    channel = await create_channel(world.admin, world.general, "weekly", level_rank=10)
    rule = await create_rule(
        world.admin,
        world.acme,
        name="Weekly",
        trigger={"type": "manual"},
        action={"type": "digest", "target": "channel", "conversation_id": channel["id"]},
    )
    await note(db, world.editor, world.general, "Roadmap", "Launch on 3 May.", level_rank=0)
    await run_due()
    original = actions._digest_statements

    async def then_lower(*args, **kwargs):
        result = await original(*args, **kwargs)
        # The owner of the rule no longer reads the channel; its other readers read the item.
        async with SessionLocal() as session:
            await session.execute(
                update(WorkspaceMember)
                .where(
                    WorkspaceMember.workspace_id == uuid.UUID(world.acme),
                    WorkspaceMember.user_id == world.admin.id,
                )
                .values(clearance_rank=0, given_clearance_rank=0)
            )
            await session.commit()
        return result

    monkeypatch.setattr(actions, "_digest_statements", then_lower)
    assert (await world.admin.client.post(f"/automation-rules/{rule['id']}/run")).is_success
    await run_due()

    assert await rule_messages(db, channel) == []
    last = (await runs_of(rule["id"]))[-1]
    assert last.written_count == 0
    assert last.error == CHANGED


async def test_digest_keeps_the_level_of_the_revision_it_read(world, db):
    from sqlalchemy import update

    channel = await create_channel(world.owner, world.general, "weekly", level_rank=30)
    rule = await create_rule(
        world.owner,
        world.acme,
        name="Weekly",
        trigger={"type": "manual"},
        action={"type": "digest", "target": "channel", "conversation_id": channel["id"]},
    )
    source = await note(
        db, world.owner, world.general, "Acquisition", "Original revision", level_rank=30
    )
    assert (await world.owner.client.post(f"/automation-rules/{rule['id']}/run")).is_success
    await run_due()
    [message] = await rule_messages(db, channel)
    assert "Acquisition" in message.body
    await db.execute(
        update(MemoryItem)
        .where(MemoryItem.id == source.id)
        .values(title="News", body="Public revision", level_rank=0)
    )
    await db.commit()
    lowered = await world.owner.client.patch(
        f"/conversations/{channel['id']}", json={"level_rank": 0, "confirm_widening": True}
    )
    assert lowered.status_code == 409, lowered.text
    assert lowered.json()["code"] == "content.source_audience"
