"""Bringing a sample workspace that exists up to date: it adds what is missing, once, and
changes nothing that is there."""

import uuid
from collections import Counter

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from syna import cli
from syna.auth.models import PersonalAccessToken, User, UserKind
from syna.databases.models import Database
from syna.main import app
from syna.memory.models import MemoryItem
from syna.messaging.integration_models import AssistantRequest, Bot
from syna.messaging.models import Conversation, ConversationKind, Message, ScheduledMessage
from syna.pages.models import Page, PageKind
from syna.sample import contributions, databases, demo, service, topup
from syna.sample.models import SampleState, SampleWorkspace
from syna.whiteboards.models import Whiteboard
from syna.workspaces.models import Workspace, WorkspaceMember

from .automation_support import due_now, install_model
from .conftest import PASSWORD, Api
from .search_support import run_jobs


@pytest.fixture
def old_sample(monkeypatch: pytest.MonkeyPatch) -> None:
    """Samples are made by the code that had none of the newer parts."""
    older = contributions.CONTRIBUTIONS[: -len(contributions.TOPUP)]
    monkeypatch.setattr(service, "CONTRIBUTIONS", older)


async def count(db: AsyncSession, model: type, *conditions) -> int:
    return await db.scalar(select(func.count()).select_from(model).where(*conditions))


async def fingerprint(db: AsyncSession, workspace_id: uuid.UUID) -> dict[str, list]:
    """What a workspace holds that a top-up must leave as it is."""
    db.expire_all()
    pages = await db.execute(
        select(
            Page.id, Page.title, Page.level_rank, Page.trashed_at, Page.updated_at, Page.parent_id
        )
        .where(Page.workspace_id == workspace_id)
        .order_by(Page.id)
    )
    items = await db.execute(
        select(MemoryItem.id, MemoryItem.title, MemoryItem.level_rank, MemoryItem.trashed_at)
        .where(MemoryItem.workspace_id == workspace_id)
        .order_by(MemoryItem.id)
    )
    members = await db.execute(
        select(WorkspaceMember.user_id, WorkspaceMember.role, WorkspaceMember.clearance_rank)
        .where(WorkspaceMember.workspace_id == workspace_id)
        .order_by(WorkspaceMember.user_id)
    )
    return {
        "pages": [tuple(row) for row in pages],
        "items": [tuple(row) for row in items],
        "members": [tuple(row) for row in members],
    }


def lines(result: topup.TopUp, outcome: str) -> list[tuple[str, str]]:
    return [(line.kind, line.title) for line in result.lines if line.outcome == outcome]


async def test_a_sample_made_by_the_old_code_gets_the_newer_content_once(
    api: Api, db: AsyncSession, old_sample: None
) -> None:
    owner = await api.setup()
    workspace = await service.create_sample_workspace(
        db, await db.get_one(User, owner.id), language="it", members={}
    )
    workspace_id = workspace.id
    assert await count(db, Conversation, Conversation.workspace_id == workspace_id) == 0
    assert (
        await count(
            db, Database, Database.id.in_(select(Page.id).where(Page.workspace_id == workspace_id))
        )
        == 1
    )
    before = await fingerprint(db, workspace_id)
    assert len(before["members"]) == 1  # Only its owner: a sample made by the old web path.

    result = await topup.top_up(db, workspace_id)

    added = Counter(kind for kind, _ in lines(result, "added"))
    assert dict(added) == {
        "channel": 4,
        "database": 2,
        "whiteboard": 1,
        "page": 2,
        "bot": 1,
        "conversation": 1,
        "scheduled message": 1,
        "person": 3,
    }
    assert not lines(result, "skipped")
    assert await count(db, Conversation, Conversation.workspace_id == workspace_id) == 5
    assert (
        await count(
            db,
            Message,
            Message.conversation_id.in_(
                select(Conversation.id).where(Conversation.workspace_id == workspace_id)
            ),
        )
        >= 38
    )
    assert await count(db, Bot, Bot.workspace_id == workspace_id) == 1
    assert await count(db, ScheduledMessage, ScheduledMessage.workspace_id == workspace_id) == 1
    assert await count(db, Whiteboard, Whiteboard.workspace_id == workspace_id) == 2
    assert (
        await count(db, Page, Page.workspace_id == workspace_id, Page.kind == PageKind.DATABASE)
        == 3
    )
    # The people joined without credentials; the conversation between two of them exists.
    assert await count(db, WorkspaceMember, WorkspaceMember.workspace_id == workspace_id) == 4
    assert (
        await count(db, User, User.email.like("%@sample.example"), User.password_hash.is_(None))
        == 3
    )

    # Nothing that was there changed: every earlier page, item and member is as it was.
    after = await fingerprint(db, workspace_id)
    for kind, rows in before.items():
        assert [row for row in after[kind] if row in rows] == rows, kind

    again = await topup.top_up(db, workspace_id)

    assert not lines(again, "added")
    assert len(lines(again, "exists")) == 11
    assert await count(db, Conversation, Conversation.workspace_id == workspace_id) == 5
    assert (
        await count(db, Page, Page.workspace_id == workspace_id, Page.kind == PageKind.DATABASE)
        == 3
    )
    assert await fingerprint(db, workspace_id) == after


async def test_the_demo_sample_keeps_its_accounts_and_its_token(
    db: AsyncSession, old_sample: None
) -> None:
    seeded = await demo.seed(db, password=PASSWORD)
    accounts = await db.execute(
        select(User.id, User.email, User.password_hash, User.is_active)
        .where(User.kind == UserKind.PERSON)
        .order_by(User.email)
    )
    tokens = await db.execute(
        select(PersonalAccessToken.id, PersonalAccessToken.token_hash).order_by(
            PersonalAccessToken.id
        )
    )
    before = ([tuple(row) for row in accounts], [tuple(row) for row in tokens])

    result = await topup.top_up(db, seeded.workspace_id)

    assert not lines(result, "skipped")
    # The demo accounts play the personas: no fictional account is made.
    assert not [line for line in result.lines if line.kind == "person" and line.outcome == "added"]
    assert await count(db, User, User.email.like("%@sample.example")) == 0
    accounts = await db.execute(
        select(User.id, User.email, User.password_hash, User.is_active)
        .where(User.kind == UserKind.PERSON)
        .order_by(User.email)
    )
    tokens = await db.execute(
        select(PersonalAccessToken.id, PersonalAccessToken.token_hash).order_by(
            PersonalAccessToken.id
        )
    )
    assert ([tuple(row) for row in accounts], [tuple(row) for row in tokens]) == before
    writer = await db.scalar(select(User.id).where(User.email == demo.email_of("writer")))
    assert await count(db, Message, Message.author_id == writer) > 0
    direct = await db.scalar(
        select(Conversation).where(
            Conversation.workspace_id == seeded.workspace_id,
            Conversation.kind == ConversationKind.DIRECT,
        )
    )
    admin = await db.scalar(select(User.id).where(User.email == demo.email_of("admin")))
    assert set(direct.participant_ids) == {writer, admin}


async def test_what_a_person_made_or_changed_is_never_touched_or_made_again(
    api: Api, db: AsyncSession, old_sample: None
) -> None:
    owner = await api.setup()
    workspace = await service.create_sample_workspace(
        db, await db.get_one(User, owner.id), language="en", members={}
    )
    workspace_id = workspace.id
    launch = await db.scalar(
        select(Page.project_id).where(Page.workspace_id == workspace_id).limit(1)
    )
    # A channel with the name of one of the sample, made by the person, with a message.
    mine = await owner.client.post(
        f"/projects/{launch}/channels", json={"name": "launch", "topic": "mine"}
    )
    assert mine.status_code == 201, mine.text
    posted = await owner.client.post(
        f"/conversations/{mine.json()['id']}/messages", json={"body": "my own words"}
    )
    assert posted.status_code == 201, posted.text

    first = await topup.top_up(db, workspace_id)

    # The name is taken: that channel is skipped with the reason, the others are added, and
    # the person's channel keeps its topic and its one message.
    assert ("channel", "#launch") in lines(first, "skipped")
    assert {("channel", "#engineering"), ("channel", "#go-no-go")} <= set(lines(first, "added"))
    own = await db.scalar(
        select(Conversation).where(Conversation.id == uuid.UUID(mine.json()["id"]))
    )
    assert (own.topic, own.last_seq) == ("mine", 1)

    # Renamed, moved to the trash or removed since: not made again.
    tasks = await db.scalar(
        select(Page).where(Page.workspace_id == workspace_id, Page.title == "Launch tasks")
    )
    tasks.title = "Our tasks"
    status_page = await db.scalar(
        select(Page).where(Page.workspace_id == workspace_id, Page.title == "Work status")
    )
    status_page.title = "Renamed by a person"
    await db.commit()
    before = await fingerprint(db, workspace_id)

    second = await topup.top_up(db, workspace_id)

    assert not lines(second, "added")
    assert (
        await count(db, Page, Page.workspace_id == workspace_id, Page.title == "Launch tasks") == 0
    )
    assert await fingerprint(db, workspace_id) == before


async def test_a_part_that_fails_is_undone_alone_and_the_next_run_goes_on(
    api: Api, db: AsyncSession, old_sample: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await api.setup()
    workspace = await service.create_sample_workspace(
        db, await db.get_one(User, owner.id), members={}
    )
    workspace_id = workspace.id

    async def failing(context) -> None:
        context.report.append(("added", "channel", "#half", ""))
        raise RuntimeError("the database went away")

    complete = list(topup.TOPUP)
    monkeypatch.setattr(topup, "TOPUP", [databases.add_tracking, failing])
    with pytest.raises(topup.TopUpError, match="failing failed"):
        await topup.top_up(db, workspace_id)
    # The databases of the first part are there and recorded; nothing of the second.
    assert (
        await count(db, Page, Page.workspace_id == workspace_id, Page.kind == PageKind.DATABASE)
        == 3
    )
    assert await count(db, Conversation, Conversation.workspace_id == workspace_id) == 0
    sample = await db.scalar(
        select(SampleWorkspace).where(SampleWorkspace.workspace_id == workspace_id)
    )
    assert {"database:launch-tasks", "database:customers"} <= set(sample.parts)

    monkeypatch.setattr(topup, "TOPUP", complete)
    result = await topup.top_up(db, workspace_id)

    assert ("database", "Launch tasks") in lines(result, "exists")
    assert (
        await count(db, Page, Page.workspace_id == workspace_id, Page.kind == PageKind.DATABASE)
        == 3
    )
    assert await count(db, Conversation, Conversation.workspace_id == workspace_id) == 5


async def test_only_a_ready_sample_workspace_is_topped_up(api: Api, db: AsyncSession) -> None:
    owner = await api.setup()
    real = await api.create_workspace(owner, "Real company")
    with pytest.raises(topup.TopUpError, match="not a sample"):
        await topup.top_up(db, uuid.UUID(real["id"]))
    sample = await service.start_sample_workspace(db, await db.get_one(User, owner.id))
    await db.commit()
    with pytest.raises(topup.TopUpError, match="creating"):
        await topup.top_up(db, sample.workspace_id)
    sample.state = SampleState.FAILED
    await db.commit()
    with pytest.raises(topup.TopUpError, match="failed"):
        await topup.top_up(db, sample.workspace_id)
    assert await db.get(Workspace, uuid.UUID(real["id"])) is not None


async def test_the_command_tops_up_the_only_sample_and_asks_when_there_are_several(
    api: Api, db: AsyncSession, old_sample: None
) -> None:
    owner = await api.setup()
    with pytest.raises(cli.CommandError, match="no sample workspace"):
        await cli.sample_top_up(db, None)
    first = await service.create_sample_workspace(
        db, await db.get_one(User, owner.id), language="it", members={}
    )

    output = await cli.sample_top_up(db, None)

    assert f"Sample workspace Larice Software ({first.id})" in output
    assert "channel: #lancio" in output
    assert "added" in output.splitlines()[-2]
    assert "Nothing that was there has been changed" in output
    again = await cli.sample_top_up(db, None)
    assert "0 added" in again

    other = await api.join(owner, str(first.id), "other@example.com", role="admin")
    second = await service.create_sample_workspace(
        db, await db.get_one(User, uuid.UUID(str(other.id))), language="en", members={}
    )
    with pytest.raises(cli.CommandError, match="2 sample workspaces"):
        await cli.sample_top_up(db, None)
    assert "Larchwood" in await cli.sample_top_up(db, second.id)
    args = cli._parser().parse_args(["sample", "top-up", "--workspace", str(second.id)])
    assert (args.group, args.command, args.workspace) == ("sample", "top-up", second.id)


async def to_the_end() -> None:
    """Run what was queued, the delayed jobs too: a job that fails fails the test."""
    await run_jobs()
    await due_now()
    await run_jobs()


async def asked_the_assistant(db: AsyncSession, workspace_id: uuid.UUID) -> bool:
    mentions = await db.scalars(
        select(Message.mentions).where(
            Message.conversation_id.in_(
                select(Conversation.id).where(Conversation.workspace_id == workspace_id)
            )
        )
    )
    mentioned = [m for each in mentions for m in each if m.get("type") == "syna"]
    return bool(mentioned) or await count(db, AssistantRequest) > 0


async def test_writing_a_sample_asks_no_model_and_its_jobs_all_finish(
    api: Api, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With a model configured, as on the instance of someone who uses the product: writing
    the content sends nothing to it and wakes no assistant, and what the content queued
    (mirrors, indexing, unread counts, rule runs) runs to the end without a job failing."""
    model = install_model(monkeypatch)
    owner = await api.setup()
    workspace = await service.create_sample_workspace(
        db, await db.get_one(User, owner.id), language="en"
    )

    assert model.bodies == []
    assert not await asked_the_assistant(db, workspace.id)

    await to_the_end()

    assert not await asked_the_assistant(db, workspace.id)


async def test_a_top_up_spends_nothing_of_the_model_budget(
    api: Api, db: AsyncSession, monkeypatch: pytest.MonkeyPatch, old_sample: None
) -> None:
    """On a sample whose rules have a model: neither the top-up nor the jobs it queues send
    anything to it, and none of those jobs fails."""
    model = install_model(monkeypatch)
    owner = await api.setup()
    workspace = await service.create_sample_workspace(
        db, await db.get_one(User, owner.id), language="en", members={}
    )
    await to_the_end()
    spent = len(model.bodies)  # By the rules of the sample, on what it was created with.

    result = await topup.top_up(db, workspace.id)

    assert lines(result, "added")
    assert len(model.bodies) == spent
    assert not await asked_the_assistant(db, workspace.id)

    await to_the_end()

    assert len(model.bodies) == spent
    assert not await asked_the_assistant(db, workspace.id)


async def every_row(db: AsyncSession) -> dict[str, Counter[str]]:
    """Every row of every table of the product, as the text of all its columns."""
    await db.rollback()
    tables = await db.scalars(
        text(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
            "AND tablename NOT LIKE 'procrastinate%' ORDER BY tablename"
        )
    )
    rows = {}
    for table in list(tables):
        columns = "to_jsonb(t)" + (" - 'parts'" if table == "sample_workspaces" else "")
        rows[table] = Counter(await db.scalars(text(f'SELECT ({columns})::text FROM "{table}" t')))
    await db.rollback()
    return rows


async def test_a_top_up_of_a_sample_people_work_in_leaves_every_earlier_row_as_it_was(
    db: AsyncSession, old_sample: None
) -> None:
    """The demo sample made by the older code, then used: a page of their own, a channel with
    the name of one the sample has since gained, a database of the sample renamed. The first
    top-up adds what is missing and says what it skips and why; the second adds nothing. No
    row that was there (accounts, password hashes and tokens among them) changes or goes:
    the only write to an earlier row is the record of the parts on the sample itself."""
    seeded = await demo.seed(db, password=PASSWORD)
    workspace_id = seeded.workspace_id
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test/api/v1"
    ) as admin:
        logged = await admin.post(
            "/auth/login", json={"email": demo.email_of("admin"), "password": PASSWORD}
        )
        assert logged.status_code == 200, logged.text
        project = await db.scalar(
            select(Page.project_id).where(
                Page.workspace_id == workspace_id, Page.title == "Pilot feedback tracker"
            )
        )
        tracker = await db.scalar(
            select(Page.id).where(
                Page.workspace_id == workspace_id, Page.title == "Pilot feedback tracker"
            )
        )
        own = await admin.post(f"/projects/{project}/pages", json={"title": "My own notes"})
        assert own.status_code == 201, own.text
        channel = await admin.post(
            f"/projects/{project}/channels", json={"name": "engineering", "topic": "mine"}
        )
        assert channel.status_code == 201, channel.text
        said = await admin.post(
            f"/conversations/{channel.json()['id']}/messages", json={"body": "my own words"}
        )
        assert said.status_code == 201, said.text
        renamed = await admin.patch(f"/pages/{tracker}", json={"title": "Our feedback"})
        assert renamed.status_code == 200, renamed.text
    before = await every_row(db)

    first = await cli.sample_top_up(db, None)

    after = await every_row(db)
    for table, rows in before.items():
        assert not rows - after[table], table
    assert "skipped  channel: #engineering" in first
    assert "skipped  bot: Deploy bot" not in first
    added = sum(line.startswith("  added") for line in first.splitlines())
    assert added >= 8
    assert f"{added} added" in first
    assert "Nothing that was there has been changed or removed" in first
    assert await count(db, Page, Page.workspace_id == workspace_id, Page.title == "Our feedback")
    assert not await count(
        db, Page, Page.workspace_id == workspace_id, Page.title == "Pilot feedback tracker"
    )

    second = await cli.sample_top_up(db, None)

    assert "0 added" in second
    assert not [line for line in second.splitlines() if line.startswith("  added")]
    assert await every_row(db) == after
