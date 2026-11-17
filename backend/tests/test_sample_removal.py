"""Removing a sample workspace takes away what every domain attached to it, and nothing else."""

import asyncio
import uuid
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.ask import health
from syna.ask.models import AskConversation, AskTurn, AskUnanswered
from syna.audiences.models import Audience, AudienceMember
from syna.auth.models import PersonalAccessToken, User
from syna.automations.models import (
    AutomationModelUsage,
    AutomationOutboundWrite,
    AutomationPageBlock,
    AutomationRule,
    AutomationRun,
    RunStatus,
)
from syna.comments.models import Comment, CommentThread
from syna.config import get_settings
from syna.connections.models import Connection
from syna.databases.models import Database, DatabaseRow, DatabaseTemplate, DatabaseView
from syna.db import SessionLocal
from syna.exports import tasks as export_tasks
from syna.memory.models import MemoryItem
from syna.messaging import tasks as messaging_tasks
from syna.messaging.integration_models import Bot, ConversationBot, IncomingWebhook
from syna.messaging.models import (
    Conversation,
    ConversationMember,
    CustomEmoji,
    Message,
    MessageAttachment,
    MessageReaction,
    Notification,
    ScheduledMessage,
)
from syna.pages.models import Page
from syna.realtime.models import RealtimeEvent
from syna.sample import contributions, service, topup
from syna.sample.models import SampleWorkspace
from syna.sharing.models import PublicLink
from syna.storage.models import Attachment
from syna.whiteboards.models import Whiteboard
from syna.workspaces.models import Workspace

from .bot_support import add_bot, bot_post, bot_token, install_bot
from .conftest import Api
from .database_support import add_property, create_database, create_row
from .messaging import create_channel, mention, open_direct, post
from .search_support import install_embeddings, note, run_jobs
from .test_emoji import add as add_emoji
from .test_pages import write
from .test_scheduled_messages import schedule


@pytest.fixture(autouse=True)
def storage_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "blobs"
    monkeypatch.setattr(get_settings(), "storage_dir", root)
    return root


def stored_files(root: Path) -> list[Path]:
    return [path for path in root.rglob("*") if path.is_file()]


async def count(db: AsyncSession, model: type, *conditions) -> int:
    return await db.scalar(select(func.count()).select_from(model).where(*conditions))


async def test_removing_a_sample_leaves_nothing_of_the_newer_domains(
    api: Api, db: AsyncSession
) -> None:
    owner = await api.setup()
    sample = await service.start_sample_workspace(db, await db.get_one(User, owner.id))
    await db.commit()
    workspace_id = sample.workspace_id
    ws = str(workspace_id)
    project_id = (await api.default_project(owner, ws))["id"]
    client = owner.client
    settings = await client.patch(f"/workspaces/{ws}/settings", json={"public_links": "editors"})
    assert settings.status_code == 200, settings.text

    # A page with a comment thread, a public link and a living block.
    page = (await client.post(f"/projects/{project_id}/pages", json={"title": "Launch"})).json()
    await write(owner, page, "We launch in May.")
    thread = await client.post(
        "/comment-threads",
        json={
            "target_type": "page",
            "target_id": page["id"],
            "body": [{"type": "text", "text": "Which day?", "marks": []}],
        },
    )
    assert thread.status_code == 201, thread.text
    replied = await client.post(
        f"/comment-threads/{thread.json()['thread']['id']}/comments",
        json={"body": [{"type": "text", "text": "The 3rd.", "marks": []}]},
    )
    assert replied.status_code == 201, replied.text
    shown = await client.post(f"/pages/{page['id']}/public-link/preview", json={})
    assert shown.status_code == 200, shown.text
    scope = {
        name: shown.json()[name]
        for name in ("page_ids", "attachment_ids", "level_rank", "project_id")
    }
    published = await client.post(
        f"/pages/{page['id']}/public-link", json={"confirm": True, **scope}
    )
    assert published.status_code == 201, published.text
    token = published.json()["link"]["token"]
    assert (await api.client().get(f"/public/shares/{token}")).status_code == 200
    block = await client.post(
        f"/pages/{page['id']}/living-blocks",
        json={"instruction": "launch risks", "trigger": {"type": "manual"}},
    )
    assert block.status_code == 201, block.text
    rule_id = uuid.UUID(block.json()["id"])
    db.add(
        AutomationRun(
            rule_id=rule_id,
            workspace_id=workspace_id,
            trigger="manual",
            dedupe_key="manual:1",
            status=RunStatus.SUCCEEDED,
        )
    )

    # A database with a row, its default view and a template.
    database = await create_database(owner, project_id, "Launch checklist")
    done = await add_property(owner, database, "Done", "checkbox")
    row = await create_row(owner, database, "Book the venue", values={done["id"]: True})
    template = await client.post(f"/databases/{database['id']}/templates", json={"name": "Task"})
    assert template.status_code == 201, template.text

    # Saved answers here and elsewhere, the unanswered feed, an agent token and its counter.
    item = await note(db, owner, project_id, "Launch date", "We launch on 3 May.")
    source = {
        "number": 1,
        "item_id": str(item.id),
        "chunk_id": str(uuid.uuid4()),
        "excerpt": "We launch on 3 May.",
    }
    turns = {}
    for scope in (workspace_id, None):
        conversation = AskConversation(user_id=owner.id, title="Launch", workspace_id=scope)
        db.add(conversation)
        await db.flush()
        turns[scope] = AskTurn(
            conversation_id=conversation.id,
            question="When do we launch?",
            mode="answer",
            outcome="answered",
            answer="On 3 May [1].",
            sources=[source],
            item_ids=[item.id],
            workspace_id=workspace_id,
            level_rank=0,
        )
        db.add(turns[scope])
    await health.log(
        db,
        owner.id,
        workspace_id=workspace_id,
        project_id=uuid.UUID(project_id),
        kind="not_covered",
        question="Who caters the party?",
    )
    agent, created = await api.token(owner, workspace_id=ws, read_only=True)
    await db.execute(
        update(PersonalAccessToken)
        .where(PersonalAccessToken.id == uuid.UUID(created["id"]))
        .values(mcp_calls=4)
    )
    await db.commit()
    elsewhere = turns[None].id

    assert (await client.delete(f"/workspaces/{ws}/sample")).status_code == 204

    in_workspace = {
        CommentThread: CommentThread.workspace_id,
        PublicLink: PublicLink.workspace_id,
        AskConversation: AskConversation.workspace_id,
        AskUnanswered: AskUnanswered.workspace_id,
        AutomationRule: AutomationRule.workspace_id,
        AutomationRun: AutomationRun.workspace_id,
        AutomationPageBlock: AutomationPageBlock.workspace_id,
        PersonalAccessToken: PersonalAccessToken.workspace_id,
    }
    for model, column in in_workspace.items():
        assert await count(db, model, column == workspace_id) == 0, model
    assert (
        await count(db, Comment, Comment.thread_id == uuid.UUID(thread.json()["thread"]["id"])) == 0
    )
    database_id = uuid.UUID(database["id"])
    assert await count(db, Database, Database.id == database_id) == 0
    for model in (DatabaseView, DatabaseTemplate):
        assert await count(db, model, model.database_id == database_id) == 0, model
    assert await count(db, DatabaseRow, DatabaseRow.id == uuid.UUID(row["id"])) == 0
    # The public link stops at once; the agent token is gone with its counter.
    gone = await api.client().get(f"/public/shares/{token}")
    assert (gone.status_code, gone.json()["code"]) == (404, "public_link.not_found")
    assert (await agent.get("/workspaces")).status_code == 401
    # An answer asked of every workspace keeps the question, nothing of the removed items.
    kept = await db.scalar(
        select(AskTurn).where(AskTurn.id == elsewhere).execution_options(populate_existing=True)
    )
    assert (kept.question, kept.answer) == ("When do we launch?", None)
    assert [entry["excerpt"] for entry in kept.sources] == [""]
    assert kept.workspace_id is None


async def test_removing_a_sample_takes_its_conversations_with_it(
    api: Api, db: AsyncSession, storage_dir: Path
) -> None:
    """Channels, a private one and a direct conversation: messages, members, files, the
    audiences that restrict them, their mirror in the memory and the replay log."""
    owner = await api.setup()
    sample = await service.start_sample_workspace(db, await db.get_one(User, owner.id))
    await db.commit()
    workspace_id = sample.workspace_id
    ws = str(workspace_id)
    project_id = (await api.default_project(owner, ws))["id"]
    peer = await api.join(owner, ws, "peer@example.com")
    public = await create_channel(owner, project_id, "Launch")
    private = await create_channel(owner, project_id, "Reorg", is_private=True)
    direct = await open_direct(owner, ws, peer)
    uploaded = await owner.client.post(
        f"/conversations/{public['id']}/attachments",
        files={"file": ("plan.txt", b"the plan", "text/plain")},
    )
    assert uploaded.status_code == 201, uploaded.text
    said = await post(owner, public, "the plan", attachment_ids=[uploaded.json()["id"]])
    await post(owner, public, "a reply", thread_root_id=said["id"])
    await post(owner, private, "between a few")
    await post(peer, direct, "between the two of us")
    reacted = await peer.client.put(f"/messages/{said['id']}/reactions/👍")
    assert reacted.status_code < 300, reacted.text
    conversation_ids = [uuid.UUID(c["id"]) for c in (public, private, direct)]
    for conversation_id in conversation_ids:
        await messaging_tasks.sync_memory.func(conversation_id=str(conversation_id))
    before = {
        Conversation: Conversation.workspace_id == workspace_id,
        ConversationMember: ConversationMember.workspace_id == workspace_id,
        Message: Message.conversation_id.in_(conversation_ids),
        MessageAttachment: MessageAttachment.conversation_id.in_(conversation_ids),
        MessageReaction: MessageReaction.message_id == uuid.UUID(said["id"]),
        Notification: Notification.workspace_id == workspace_id,
        Audience: (Audience.workspace_id == workspace_id) & Audience.direct,
        AudienceMember: AudienceMember.workspace_id == workspace_id,
        MemoryItem: MemoryItem.connection_id.in_(conversation_ids),
        RealtimeEvent: RealtimeEvent.workspace_id == workspace_id,
        Attachment: Attachment.workspace_id == workspace_id,
    }
    for model, condition in before.items():
        if model is not Notification:
            assert await count(db, model, condition) > 0, model
    assert stored_files(storage_dir)

    assert (await owner.client.delete(f"/workspaces/{ws}/sample")).status_code == 204

    for model, condition in before.items():
        assert await count(db, model, condition) == 0, model
    assert not stored_files(storage_dir)
    assert (await peer.client.get(f"/conversations/{direct['id']}")).status_code == 404


async def test_removing_a_sample_takes_its_bots_and_integrations_with_it(
    api: Api, db: AsyncSession
) -> None:
    """A bot with its account and tokens, an incoming webhook, a scheduled message, a
    custom emoji and the notifications of the workspace."""
    owner = await api.setup()
    sample = await service.start_sample_workspace(db, await db.get_one(User, owner.id))
    await db.commit()
    workspace_id = sample.workspace_id
    ws = str(workspace_id)
    project_id = (await api.default_project(owner, ws))["id"]
    peer = await api.join(owner, ws, "peer@example.com")
    channel = await create_channel(owner, project_id, "Launch")
    bot = await install_bot(owner, ws)
    bot_client, _ = await bot_token(api, owner, bot)
    assert (await add_bot(owner, channel, bot)).status_code == 200
    await bot_post(bot_client, channel, "deployed")
    hook = await owner.client.post(f"/conversations/{channel['id']}/webhooks", json={"name": "CI"})
    assert hook.status_code == 201, hook.text
    await schedule(owner, channel)
    assert (await add_emoji(owner, ws, "shipit")).status_code == 201
    await post(peer, channel, f"look {mention(owner)}")
    bot_account = uuid.UUID(bot["user_id"])
    before = {
        Bot: Bot.workspace_id == workspace_id,
        ConversationBot: ConversationBot.workspace_id == workspace_id,
        IncomingWebhook: IncomingWebhook.workspace_id == workspace_id,
        ScheduledMessage: ScheduledMessage.workspace_id == workspace_id,
        CustomEmoji: CustomEmoji.workspace_id == workspace_id,
        Notification: Notification.workspace_id == workspace_id,
        User: User.id == bot_account,
        PersonalAccessToken: PersonalAccessToken.user_id == bot_account,
        Attachment: Attachment.workspace_id == workspace_id,
    }
    for model, condition in before.items():
        assert await count(db, model, condition) > 0, model

    assert (await owner.client.delete(f"/workspaces/{ws}/sample")).status_code == 204

    for model, condition in before.items():
        assert await count(db, model, condition) == 0, model
    # The bot is gone with its workspace: its token opens nothing.
    assert (await bot_client.get("/bots/me")).status_code == 401


async def test_removing_a_sample_takes_what_its_rules_recorded_with_it(
    api: Api, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What rules wrote in a source and the model calls of the day."""
    install_embeddings(monkeypatch)
    owner = await api.setup()
    created = await owner.client.post("/sample-workspace", json={"language": "en"})
    assert created.status_code == 202, created.text
    workspace_id = uuid.UUID(created.json()["sample"]["workspace_id"])
    # The worker adds the content, the pretend connection included.
    await run_jobs()
    connection_id = await db.scalar(
        select(Connection.id).where(Connection.workspace_id == workspace_id).limit(1)
    )
    assert connection_id is not None
    db.add_all(
        [
            AutomationModelUsage(workspace_id=workspace_id, day=date(2026, 11, 17), calls=3),
            AutomationOutboundWrite(
                workspace_id=workspace_id,
                connection_id=connection_id,
                key="rule:item",
                url="https://tracker.example.com/issues/7#comment-1",
            ),
        ]
    )
    await db.commit()

    removed = await owner.client.delete(f"/workspaces/{workspace_id}/sample")
    assert removed.status_code == 204, removed.text

    for model in (AutomationModelUsage, AutomationOutboundWrite, Connection):
        assert await count(db, model, model.workspace_id == workspace_id) == 0, model


async def test_removing_a_sample_takes_its_export_files_with_it(
    api: Api, db: AsyncSession, storage_dir: Path
) -> None:
    owner = await api.setup()
    sample = await service.start_sample_workspace(db, await db.get_one(User, owner.id))
    await db.commit()
    ws = str(sample.workspace_id)
    requested = await owner.client.post(f"/workspaces/{ws}/exports", json={})
    assert requested.status_code == 201, requested.text
    await export_tasks.build_export.func(export_id=requested.json()["id"])
    blob = storage_dir / "exports" / uuid.UUID(requested.json()["id"]).hex
    assert blob.exists()

    assert (await owner.client.delete(f"/workspaces/{ws}/sample")).status_code == 204

    assert not blob.exists()


async def test_removing_a_sample_survives_a_deadlock_with_a_running_job(
    api: Api, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A job holding a row of the workspace while it writes a run: the removal and the job
    wait for each other. The database ends the removal, and the request does it again."""
    owner = await api.setup()
    sample = await service.start_sample_workspace(db, await db.get_one(User, owner.id))
    await db.commit()
    workspace_id = sample.workspace_id
    rule_id = await db.scalar(
        select(AutomationRule.id).where(AutomationRule.workspace_id == workspace_id).limit(1)
    )
    assert rule_id is not None
    holding = asyncio.Event()

    async def job() -> None:
        """What a rule run does: lock the rule, then write its run (which needs the workspace)."""
        async with SessionLocal() as session:
            await session.execute(text("SET deadlock_timeout = '10s'"))
            await session.execute(
                select(AutomationRule.id).where(AutomationRule.id == rule_id).with_for_update()
            )
            holding.set()
            await asyncio.sleep(1.0)  # The removal has the workspace and waits for the rule.
            session.add(
                AutomationRun(
                    rule_id=rule_id,
                    workspace_id=workspace_id,
                    trigger="manual",
                    dedupe_key="job:1",
                    status=RunStatus.SUCCEEDED,
                )
            )
            try:
                await session.commit()
            except Exception:  # The database may end the job instead: it is retried.
                await session.rollback()

    remove = service.remove_sample_workspace
    attempts = []

    async def impatient(session: AsyncSession, removed_id: uuid.UUID) -> None:
        # The database ends the one whose wait it examines first: the removal, which
        # starts waiting first, looks again once the job waits too (after one second).
        attempts.append(removed_id)
        await session.execute(text("SET LOCAL deadlock_timeout = '1500ms'"))
        await remove(session, removed_id)

    monkeypatch.setattr(service, "remove_sample_workspace", impatient)

    async def removal() -> None:
        await holding.wait()
        removed = await owner.client.delete(f"/workspaces/{workspace_id}/sample")
        assert removed.status_code == 204, removed.text

    async with asyncio.timeout(60):
        await asyncio.gather(job(), removal())

    assert len(attempts) == 2
    assert await count(db, Workspace, Workspace.id == workspace_id) == 0
    assert await count(db, AutomationRule, AutomationRule.workspace_id == workspace_id) == 0


@pytest.mark.parametrize("how", ["created", "topped_up"])
async def test_removing_a_sample_leaves_nothing_of_the_newer_content(
    api: Api, db: AsyncSession, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    """Conversations, bots with their accounts, scheduled messages, databases with their rows
    and views, whiteboards, pages that embed them and the fictional people: whether the sample
    was created with them or topped up afterwards."""
    owner = await api.setup()
    user = await db.get_one(User, owner.id)
    if how == "created":
        workspace = await service.create_sample_workspace(db, user, language="it")
    else:
        monkeypatch.setattr(
            service,
            "CONTRIBUTIONS",
            contributions.CONTRIBUTIONS[: -len(contributions.TOPUP)],
        )
        workspace = await service.create_sample_workspace(db, user, language="it", members={})
        await topup.top_up(db, workspace.id)
    workspace_id = workspace.id
    conversation_ids = select(Conversation.id).where(Conversation.workspace_id == workspace_id)
    bot_accounts = select(Bot.user_id).where(Bot.workspace_id == workspace_id)
    page_ids = select(Page.id).where(Page.workspace_id == workspace_id)
    before = {
        Conversation: Conversation.workspace_id == workspace_id,
        ConversationMember: ConversationMember.workspace_id == workspace_id,
        Message: Message.conversation_id.in_(conversation_ids),
        MessageReaction: MessageReaction.message_id.in_(
            select(Message.id).where(Message.conversation_id.in_(conversation_ids))
        ),
        Bot: Bot.workspace_id == workspace_id,
        ConversationBot: ConversationBot.workspace_id == workspace_id,
        User: User.id.in_(bot_accounts),
        ScheduledMessage: ScheduledMessage.workspace_id == workspace_id,
        Notification: Notification.workspace_id == workspace_id,
        Audience: Audience.workspace_id == workspace_id,
        Database: Database.id.in_(page_ids),
        DatabaseRow: DatabaseRow.id.in_(page_ids),
        DatabaseView: DatabaseView.database_id.in_(page_ids),
        Whiteboard: Whiteboard.workspace_id == workspace_id,
        Page: Page.workspace_id == workspace_id,
        RealtimeEvent: RealtimeEvent.workspace_id == workspace_id,
    }
    for model, condition in before.items():
        assert await count(db, model, condition) > 0, model
    people = User.email.like("%@sample.example")
    assert await count(db, User, people) == 3
    assert await count(db, SampleWorkspace, SampleWorkspace.workspace_id == workspace_id) == 1

    removed = await owner.client.delete(f"/workspaces/{workspace_id}/sample")
    assert removed.status_code == 204, removed.text

    for model, condition in before.items():
        assert await count(db, model, condition) == 0, model
    assert await count(db, User, people) == 0
    assert await count(db, SampleWorkspace, SampleWorkspace.workspace_id == workspace_id) == 0
    assert await db.get(User, owner.id) is not None
