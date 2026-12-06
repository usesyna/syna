"""A create tool called again with the same idempotency key answers with the first result."""

import asyncio
import base64
import dataclasses
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.principal import Principal, principal_of_token
from syna.db import SessionLocal, engine
from syna.mcp import idempotency, tools
from syna.mcp import tasks as mcp_tasks
from syna.mcp.invoke import invoke
from syna.mcp.models import McpIdempotencyKey
from syna.messaging.models import Message, ScheduledMessage
from syna.pages.models import Page
from syna.storage.models import Attachment
from syna.whiteboards import service as board_service
from syna.whiteboards.realtime import rooms as board_rooms

from .conftest import Api, World, wait_for_waiters
from .database_support import add_property, create_database, create_row
from .mcp_support import call, connect, ok


async def _pages(db: AsyncSession, title: str) -> int:
    return await db.scalar(select(func.count()).select_from(Page).where(Page.title == title))


async def test_a_retry_with_the_same_key_creates_once(
    api: Api, world: World, db: AsyncSession
) -> None:
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        first = await ok(
            client,
            "create_page",
            project_id=world.general,
            title="Retried",
            idempotency_key="key-1",
        )
        again = await ok(
            client,
            "create_page",
            project_id=world.general,
            title="Retried",
            idempotency_key="key-1",
        )
        other = await ok(
            client,
            "create_page",
            project_id=world.general,
            title="Retried",
            idempotency_key="key-2",
        )
        without = await ok(client, "create_page", project_id=world.general, title="Retried")

    page = first.data["page"]
    assert "replayed" not in first.data
    assert again.data["replayed"] is True
    assert again.data["page"]["id"] == page["id"]
    # Ids only, where the first result held them: names are read again with get_page.
    assert again.data["page"]["project"] == {"id": page["project"]["id"]}
    assert "title" not in again.data["page"]
    assert "Nothing was written" in again.text
    assert other.data["page"]["id"] != page["id"]
    assert without.data["page"]["id"] != page["id"]
    assert await _pages(db, "Retried") == 3


async def test_keys_are_per_token_and_per_tool(api: Api, world: World, db: AsyncSession) -> None:
    _, first_token = await api.token(world.editor)
    _, second_token = await api.token(world.editor)
    async with connect(first_token["token"]) as client:
        await ok(client, "create_page", project_id=world.general, title="Mine", idempotency_key="k")
        reused = await call(
            client,
            "create_note",
            project_id=world.general,
            text="x",
            title="y",
            idempotency_key="k",
        )
    async with connect(second_token["token"]) as client:
        await ok(client, "create_page", project_id=world.general, title="Mine", idempotency_key="k")

    assert reused.error["code"] == "request.invalid"
    assert "create_page" in reused.error["message"]
    assert await _pages(db, "Mine") == 2


async def test_a_refused_call_does_not_use_up_its_key(
    api: Api, world: World, db: AsyncSession
) -> None:
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        refused = await call(
            client,
            "create_page",
            project_id=world.general,
            title="Later",
            parent_id=str(uuid.uuid4()),
            idempotency_key="k",
        )
        created = await ok(
            client, "create_page", project_id=world.general, title="Later", idempotency_key="k"
        )

    assert refused.is_error
    assert "replayed" not in created.data
    assert await _pages(db, "Later") == 1


async def test_a_replay_shows_only_the_ids_the_tool_names_now(
    api: Api, world: World, db: AsyncSession
) -> None:
    _, token = await api.token(world.editor)
    arguments = {"project_id": world.general, "title": "Shaped", "idempotency_key": "k"}
    hidden = str(uuid.uuid4())
    async with connect(token["token"]) as client:
        await ok(client, "create_page", **arguments)
        kept = await db.scalar(select(McpIdempotencyKey.result))
        await db.execute(
            update(McpIdempotencyKey).values(result={**kept, "skipped": [{"id": hidden}]})
        )
        await db.commit()
        again = await ok(client, "create_page", **arguments)

    assert again.data["replayed"] is True
    assert "skipped" not in again.data
    assert hidden not in again.text


async def test_a_key_expires_after_a_day(api: Api, world: World, db: AsyncSession) -> None:
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        await ok(client, "create_page", project_id=world.general, title="Old", idempotency_key="k")
        await db.execute(
            update(McpIdempotencyKey).values(
                created_at=func.now() - func.make_interval(0, 0, 0, 0, 25)
            )
        )
        await db.commit()
        again = await ok(
            client, "create_page", project_id=world.general, title="Old", idempotency_key="k"
        )

    assert "replayed" not in again.data
    assert await _pages(db, "Old") == 2
    assert await db.scalar(select(func.count()).select_from(McpIdempotencyKey)) == 1


async def _age(db: AsyncSession, token_id: str) -> None:
    await db.execute(
        update(McpIdempotencyKey)
        .where(McpIdempotencyKey.token_id == uuid.UUID(token_id))
        .values(created_at=func.now() - func.make_interval(0, 0, 0, 0, 25))
    )
    await db.commit()


async def test_an_expired_key_is_not_replayed_while_its_deletion_is_rolled_back(
    api: Api, world: World, db: AsyncSession
) -> None:
    _, token = await api.token(world.editor)
    arguments = {"project_id": world.general, "title": "Expired", "idempotency_key": "k"}
    async with connect(token["token"]) as client:
        await ok(client, "create_page", **arguments)
        await _age(db, token["id"])
        async with engine.connect() as cleanup, asyncio.timeout(20):
            # Another transaction deletes the expired key, then rolls back.
            await cleanup.execute(delete(McpIdempotencyKey))
            retried = asyncio.create_task(call(client, "create_page", **arguments))
            await wait_for_waiters(1)
            await cleanup.rollback()
            again = await retried

    assert not again.is_error, again.text
    assert "replayed" not in again.data
    assert await _pages(db, "Expired") == 2
    kept = await db.scalar(select(McpIdempotencyKey.result))
    assert kept["page"]["id"] == again.data["page"]["id"]


async def test_a_key_that_expires_while_a_retry_waits_is_not_replayed(
    api: Api, world: World, db: AsyncSession
) -> None:
    _, token = await api.token(world.editor)
    arguments = {"project_id": world.general, "title": "Waited", "idempotency_key": "k"}
    lock = func.hashtextextended(f"mcp.idempotency:{token['id']}:k", 0)
    async with connect(token["token"]) as client:
        await ok(client, "create_page", **arguments)
        async with engine.connect() as holder, asyncio.timeout(20):
            await holder.execute(select(func.pg_advisory_xact_lock(lock)))
            retried = asyncio.create_task(call(client, "create_page", **arguments))
            await wait_for_waiters(1)
            # Still within the window when the retry began, past it once it gets the lock.
            await holder.execute(
                update(McpIdempotencyKey).values(
                    created_at=func.clock_timestamp()
                    - func.make_interval(0, 0, 0, 1)
                    + func.make_interval(0, 0, 0, 0, 0, 0, 1)
                )
            )
            await asyncio.sleep(2)
            released = await holder.scalar(select(func.clock_timestamp()))
            await holder.commit()
            again = await retried

    assert not again.is_error, again.text
    assert "replayed" not in again.data
    assert await _pages(db, "Waited") == 2
    # The new result is kept for a whole window from when it was written, not from the wait.
    kept = await db.scalar(select(McpIdempotencyKey.created_at))
    assert kept >= released


async def test_expired_keys_are_pruned_whether_their_token_is_used_again_or_not(
    api: Api, world: World, db: AsyncSession
) -> None:
    _, idle = await api.token(world.editor)
    _, active = await api.token(world.editor)
    for token in (idle, active):
        async with connect(token["token"]) as client:
            await ok(
                client, "create_page", project_id=world.general, title="x", idempotency_key="k"
            )
    await _age(db, idle["id"])

    await mcp_tasks.prune_idempotency_keys.func()

    kept = await db.scalars(select(McpIdempotencyKey.token_id))
    assert list(kept) == [uuid.UUID(active["id"])]


async def test_two_calls_at_the_same_time_with_one_key_create_once(
    api: Api, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = tools.TOOLS["create_page"]
    inside = asyncio.Event()
    release = asyncio.Event()

    async def held(call: tools.Call, args: tools.Arguments) -> tools.Outcome:
        inside.set()
        await release.wait()
        return await spec.handler(call, args)

    monkeypatch.setitem(tools.TOOLS, "create_page", dataclasses.replace(spec, handler=held))
    _, token = await api.token(world.editor)
    arguments = {"project_id": world.general, "title": "Once", "idempotency_key": "k"}
    async with connect(token["token"]) as client:
        async with asyncio.timeout(20):
            first = asyncio.create_task(call(client, "create_page", **arguments))
            await inside.wait()
            second = asyncio.create_task(call(client, "create_page", **arguments))
            # The second call waits for the lock of the key the first one holds.
            await wait_for_waiters(1)
            assert not second.done()
            release.set()
            created, replayed = await first, await second

    assert not created.is_error, created.text
    assert not replayed.is_error, replayed.text
    assert replayed.data["replayed"] is True
    assert replayed.data["page"]["id"] == created.data["page"]["id"]
    assert await _pages(db, "Once") == 1


async def test_create_rows_replays_the_ids_of_every_row(api: Api, world: World) -> None:
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        database = (
            await ok(client, "create_database", project_id=world.general, title="Leads")
        ).data["database"]
        rows = [{"title": "Ada"}, {"title": "Grace"}]
        first = await ok(
            client, "create_rows", database_id=database["id"], rows=rows, idempotency_key="r"
        )
        again = await ok(
            client, "create_rows", database_id=database["id"], rows=rows, idempotency_key="r"
        )
        listed = await ok(client, "query_database", database_id=database["id"])

    assert again.data["database_id"] == first.data["database_id"]
    assert [row["id"] for row in again.data["rows"]] == [row["id"] for row in first.data["rows"]]
    assert len(listed.data["rows"]) == 2


async def test_create_rows_replays_the_ids_of_the_rows_a_two_way_relation_changed(
    api: Api, world: World
) -> None:
    people = await create_database(world.editor, world.general, "People")
    await add_property(
        world.editor,
        people,
        "Mentor",
        "relation",
        database_id=people["id"],
        two_way=True,
        related_property_name="Mentees",
    )
    ada = await create_row(world.editor, people, "Ada")
    _, token = await api.token(world.editor)
    rows = [{"title": "Grace", "values": {"Mentor": [ada["id"]]}}]
    async with connect(token["token"]) as client:
        first = await ok(
            client, "create_rows", database_id=people["id"], rows=rows, idempotency_key="m"
        )
        again = await ok(
            client, "create_rows", database_id=people["id"], rows=rows, idempotency_key="m"
        )

    assert first.data["related_rows"] == [{"id": ada["id"], "previous_version": 0, "version": 1}]
    # Ids only: the versions are read again with get_row.
    assert again.data["related_rows"] == [{"id": ada["id"]}]


async def test_the_key_is_offered_to_tokens_on_create_tools_only(api: Api, world: World) -> None:
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        listed = {tool.name: tool.input_schema for tool in (await client.list_tools()).tools}
        bad = await call(
            client, "create_page", project_id=world.general, title="x", idempotency_key=""
        )
        read = await call(client, "list_pages", project_id=world.general, idempotency_key="k")

    assert tools.IDEMPOTENCY_KEY in listed["create_page"]["properties"]
    assert tools.IDEMPOTENCY_KEY in listed["upload_file"]["properties"]
    assert tools.IDEMPOTENCY_KEY not in listed["list_pages"]["properties"]
    assert tools.IDEMPOTENCY_KEY not in listed["create_upload_link"]["properties"]
    # The assistant writes what the person confirmed: its schema does not offer it.
    assert tools.IDEMPOTENCY_KEY not in tools.TOOLS["create_page"].input_schema()["properties"]
    assert bad.error["code"] == "request.invalid"
    assert "idempotency_key" in bad.error["message"]
    assert read.error["code"] == "request.invalid"


async def test_create_database_replays_its_property_and_option_ids(api: Api, world: World) -> None:
    _, token = await api.token(world.editor)
    arguments = {
        "project_id": world.general,
        "title": "Stages",
        "properties": [
            {
                "name": "Stage",
                "type": "select",
                "config": {"options": [{"name": "a"}, {"name": "b"}]},
            }
        ],
        "idempotency_key": "d",
    }
    async with connect(token["token"]) as client:
        first = await ok(client, "create_database", **arguments)
        again = await ok(client, "create_database", **arguments)

    stage = next(p for p in first.data["properties"] if p["name"] == "Stage")
    replayed = {p["id"]: p for p in again.data["properties"]}
    assert again.data["replayed"] is True
    assert again.data["database"]["id"] == first.data["database"]["id"]
    # Property and option ids are short generated strings, kept as they are.
    assert set(replayed) == {p["id"] for p in first.data["properties"]}
    assert replayed[stage["id"]]["config"]["options"] == [
        {"id": option["id"]} for option in stage["config"]["options"]
    ]
    assert [view["id"] for view in again.data["views"]] == [
        view["id"] for view in first.data["views"]
    ]


async def _lower_clearance(world: World, db: AsyncSession, page: dict) -> None:
    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}", json={"clearance_rank": 0}
    )
    assert response.status_code == 200, response.text


async def _raise_the_page(world: World, db: AsyncSession, page: dict) -> None:
    await db.execute(update(Page).where(Page.id == uuid.UUID(page["id"])).values(level_rank=20))


async def _raise_the_parent(world: World, db: AsyncSession, page: dict) -> None:
    parent = uuid.UUID(page["parent_id"])
    await db.execute(update(Page).where(Page.id == parent).values(level_rank=20))


@pytest.mark.parametrize("structured", [True, False])
@pytest.mark.parametrize("change", [_lower_clearance, _raise_the_page, _raise_the_parent])
async def test_a_replay_shows_no_id_the_caller_no_longer_reads(
    api: Api, world: World, db: AsyncSession, structured: bool, change
) -> None:
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        parent = await ok(client, "create_page", project_id=world.general, title="Parent")
        arguments = {
            "project_id": world.general,
            "title": "Child",
            "parent_id": parent.data["page"]["id"],
            "idempotency_key": "k",
        }
        page = (await ok(client, "create_page", **arguments)).data["page"]
    await change(world, db, page)
    await db.commit()
    async with connect(token["token"], structured=structured) as client:
        again = await call(client, "create_page", **arguments)

    assert again.error["code"] == "project.not_found"
    shown = again.text + repr(again.raw.structured_content)
    assert page["id"] not in shown
    assert page["parent_id"] not in shown
    assert await _pages(db, "Child") == 1


async def test_every_replay_names_ids_of_known_kinds() -> None:
    def kinds(replay) -> set[str]:
        if isinstance(replay, str):
            return {replay}
        if isinstance(replay, list):
            return kinds(replay[0])
        return set().union(*(kinds(inner) for inner in replay.values()))

    replays = [spec.replay for spec in tools.TOOLS.values() if spec.replay is not None]
    assert replays
    assert set().union(*(kinds(replay) for replay in replays)) <= idempotency.KINDS


async def test_every_create_tool_replays_what_the_caller_reads(api: Api, world: World) -> None:
    _, token = await api.token(world.owner, include_conversations=True)
    upload = {"filename": "a.txt", "content_base64": base64.b64encode(b"hello").decode()}
    async with connect(token["token"]) as client:
        page = (await ok(client, "create_page", project_id=world.general, title="P")).data
        database = (await ok(client, "create_database", project_id=world.general, title="D")).data[
            "database"
        ]
        row = await ok(client, "create_rows", database_id=database["id"], rows=[{"title": "r"}])
        templates = await ok(client, "list_page_templates", workspace_id=world.acme)
        calls = {
            "create_note": {"project_id": world.general, "title": "n", "text": "t"},
            "add_fact": {"project_id": world.general, "text": "The sky is blue"},
            "create_page_from_template": {
                "project_id": world.general,
                "template_id": templates.data["templates"][0]["id"],
            },
            "duplicate_page": {"id": page["page"]["id"]},
            "create_html_page": {
                "project_id": world.general,
                "title": "H",
                "html": "<html><body>x</body></html>",
            },
            "create_whiteboard": {"project_id": world.general, "title": "W"},
            "create_project": {"workspace_id": world.acme, "name": "Apollo"},
            "create_channel": {"project_id": world.general, "name": "launch"},
            "create_database_from_preset": {"project_id": world.general, "preset": "crm"},
            "duplicate_row": {"row_id": row.data["rows"][0]["id"]},
            "create_view": {"database_id": database["id"], "name": "V"},
            "import_csv": {
                "database_id": database["id"],
                "csv": "Name,Notes\nAda,x\n",
                "create_missing": True,
                "dry_run": False,
            },
            "upload_file": {"page_id": page["page"]["id"], **upload},
        }
        for name, arguments in calls.items():
            first = await ok(client, name, **arguments, idempotency_key=name)
            again = await ok(client, name, **arguments, idempotency_key=name)
            assert again.data["replayed"] is True, name
            kept = again.data.keys() - {"replayed", "untrusted_content"}
            assert kept, name
            assert kept <= first.data.keys(), name


async def test_an_upload_lost_after_its_room_commit_is_replayed(
    api: Api, world: World, db: AsyncSession
) -> None:
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        page = (await ok(client, "create_page", project_id=world.general, title="Files")).data
    arguments = {
        "page_id": page["page"]["id"],
        "filename": "lost.txt",
        "content_base64": base64.b64encode(b"hello").decode(),
        "idempotency_key": "u",
    }
    async with SessionLocal() as session:
        principal = await principal_of_token(session, uuid.UUID(token["id"]))
    assert principal is not None

    async def lose_the_process(call: tools.Call, outcome: tools.Outcome) -> None:
        # The room committed the file and its block; the call's own transaction never does.
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await invoke(principal, tools.MCP, "upload_file", arguments, after=lose_the_process)
    async with connect(token["token"]) as client:
        again = await ok(client, "upload_file", **arguments)

    [attachment] = await db.scalars(select(Attachment).where(Attachment.file_name == "lost.txt"))
    assert again.data["replayed"] is True
    assert again.data["attachment_id"] == str(attachment.id)


async def test_an_upload_to_a_row_cell_replays_its_row_while_the_caller_reads_it(
    api: Api, world: World, db: AsyncSession
) -> None:
    database = await create_database(world.editor, world.general, level_rank=0)
    prop = (await add_property(world.editor, database, "Photos", "files"))["id"]
    row = await create_row(world.editor, database, level_rank=0)
    arguments = {
        "page_id": row["id"],
        "property_id": prop,
        "filename": "cell.txt",
        "content_base64": base64.b64encode(b"hello").decode(),
        "idempotency_key": "cell",
    }
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        first = await ok(client, "upload_file", **arguments)
        again = await ok(client, "upload_file", **arguments)
    await _raise_the_page(world, db, row)
    await db.commit()
    async with connect(token["token"]) as client:
        hidden = await call(client, "upload_file", **arguments)

    assert again.data["replayed"] is True
    assert (again.data["row_id"], again.data["property_id"]) == (row["id"], prop)
    assert again.data["attachment_id"] == first.data["attachment_id"]
    assert hidden.error is not None
    assert row["id"] not in hidden.text + repr(hidden.raw.structured_content)


async def test_a_csv_preview_leaves_its_key_to_the_import(api: Api, world: World) -> None:
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        database = (
            await ok(client, "create_database", project_id=world.general, title="Imported")
        ).data["database"]
        csv = {"database_id": database["id"], "csv": "Name\nAda\n", "idempotency_key": "c"}
        preview = await ok(client, "import_csv", **csv)
        applied = await ok(client, "import_csv", **csv, dry_run=False)
        again = await ok(client, "import_csv", **csv, dry_run=False)
        listed = await ok(client, "query_database", database_id=database["id"])

    assert preview.data["applied"] is False
    assert "replayed" not in applied.data
    assert applied.data["created"] == 1
    assert again.data["replayed"] is True
    assert again.data["row_ids"] == applied.data["row_ids"]
    assert [row["title"] for row in listed.data["rows"]] == ["Ada"]


async def test_messages_and_properties_are_created_once_per_key(
    api: Api, world: World, db: AsyncSession
) -> None:
    _, token = await api.token(world.editor, include_conversations=True)
    async with connect(token["token"]) as client:
        channel = (
            await ok(client, "create_channel", project_id=world.general, name="retries")
        ).data["conversation"]
        database = (
            await ok(client, "create_database", project_id=world.general, title="Props")
        ).data["database"]
        calls = {
            "post_message": ("message", {"conversation_id": channel["id"], "text": "once"}),
            "schedule_message": (
                "scheduled_message",
                {
                    "conversation_id": channel["id"],
                    "text": "later",
                    "send_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
                },
            ),
            "add_property": (
                "property",
                {
                    "database_id": database["id"],
                    "name": "Stage",
                    "type": "select",
                    "config": {"options": [{"name": "a"}]},
                },
            ),
        }
        made = {}
        for name, (field, arguments) in calls.items():
            first = await ok(client, name, **arguments, idempotency_key=name)
            again = await ok(client, name, **arguments, idempotency_key=name)
            assert again.data["replayed"] is True, name
            assert again.data[field]["id"] == first.data[field]["id"], name
            made[name] = first.data[field]
        properties = (await ok(client, "get_database", id=database["id"])).data["properties"]

    conversation = uuid.UUID(channel["id"])
    messages = select(func.count()).where(Message.conversation_id == conversation)
    assert await db.scalar(messages.where(Message.body == "once")) == 1
    scheduled = select(func.count()).select_from(ScheduledMessage)
    assert await db.scalar(scheduled.where(ScheduledMessage.conversation_id == conversation)) == 1
    assert [p["name"] for p in properties].count("Stage") == 1
    option = made["add_property"]["config"]["options"][0]["id"]
    assert again.data["property"]["config"]["options"] == [{"id": option}]


async def test_a_reply_to_a_deleted_root_with_replies_is_replayed(api: Api, world: World) -> None:
    _, token = await api.token(world.editor, include_conversations=True)
    async with connect(token["token"]) as client:
        channel = (
            await ok(client, "create_channel", project_id=world.general, name="threads")
        ).data["conversation"]
        root = (await ok(client, "post_message", conversation_id=channel["id"], text="root")).data[
            "message"
        ]
        await ok(
            client,
            "post_message",
            conversation_id=channel["id"],
            text="reply",
            thread_root_id=root["id"],
        )
        # The thread still hangs from the root's placeholder and takes replies.
        await ok(client, "delete_message", message_id=root["id"])
        reply = {"conversation_id": channel["id"], "thread_root_id": root["id"]}
        calls = {
            "post_message": ("message", {**reply, "text": "again"}),
            "schedule_message": (
                "scheduled_message",
                {
                    **reply,
                    "text": "later",
                    "send_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
                },
            ),
        }
        for name, (field, arguments) in calls.items():
            first = await ok(client, name, **arguments, idempotency_key=name)
            again = await ok(client, name, **arguments, idempotency_key=name)
            assert again.data["replayed"] is True, name
            assert again.data[field]["id"] == first.data[field]["id"], name
            assert again.data[field]["thread_root_id"] == root["id"], name


async def test_drawing_on_a_whiteboard_is_done_once_per_key(
    api: Api, world: World, db: AsyncSession
) -> None:
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        board = (await ok(client, "create_whiteboard", project_id=world.general, title="W")).data[
            "whiteboard"
        ]
        elements = {
            "whiteboard_id": board["id"],
            "elements": [
                {"kind": "rectangle", "ref": "my-ref-box", "x": 0, "y": 0, "text": "Box"},
                {"kind": "text", "x": 0, "y": 100, "text": "Note"},
            ],
            "idempotency_key": "e",
        }
        diagram = {
            "whiteboard_id": board["id"],
            "nodes": [{"id": "my-node-a", "label": "A"}, {"id": "my-node-b", "label": "B"}],
            "edges": [{"from": "my-node-a", "to": "my-node-b"}],
            "idempotency_key": "d",
        }
        added = await ok(client, "add_whiteboard_elements", **elements)
        drawn = await ok(client, "add_whiteboard_diagram", **diagram)
        count = (await ok(client, "get_whiteboard", whiteboard_id=board["id"])).data[
            "element_count"
        ]
        added_again = await ok(client, "add_whiteboard_elements", **elements)
        drawn_again = await ok(client, "add_whiteboard_diagram", **diagram)
        read = await ok(client, "get_whiteboard", whiteboard_id=board["id"])

    assert added_again.data["replayed"] is True
    assert added_again.data["whiteboard"] == {"id": board["id"]}
    # Ids only: nothing the caller wrote (refs, the names of nodes) is kept or shown again.
    assert added_again.data["created"] == [{"id": item["id"]} for item in added.data["created"]]
    assert drawn_again.data["replayed"] is True
    assert drawn_again.data["nodes"] == list(drawn.data["nodes"].values())
    assert drawn_again.data["edges"] == [{"id": edge["id"]} for edge in drawn.data["edges"]]
    kept = await db.scalars(
        select(McpIdempotencyKey.result).where(McpIdempotencyKey.key.in_(["e", "d"]))
    )
    for shown in [str(added_again.data), str(drawn_again.data), *map(str, kept)]:
        assert "my-ref-box" not in shown
        assert "my-node-" not in shown
    assert read.data["element_count"] == count
    assert read.data["whiteboard"]["version"] == drawn.data["whiteboard"]["version"]


async def test_a_drawing_lost_after_its_room_commit_is_replayed(api: Api, world: World) -> None:
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        board = (await ok(client, "create_whiteboard", project_id=world.general, title="W")).data[
            "whiteboard"
        ]
    arguments = {
        "whiteboard_id": board["id"],
        "elements": [{"kind": "sticky", "ref": "s", "x": 0, "y": 0, "text": "Lost"}],
        "idempotency_key": "w",
    }
    async with SessionLocal() as session:
        principal = await principal_of_token(session, uuid.UUID(token["id"]))
    assert principal is not None

    async def lose_the_process(call: tools.Call, outcome: tools.Outcome) -> None:
        # The room committed the elements; the call's own transaction never does.
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await invoke(
            principal, tools.MCP, "add_whiteboard_elements", arguments, after=lose_the_process
        )
    async with connect(token["token"]) as client:
        again = await ok(client, "add_whiteboard_elements", **arguments)
        read = await ok(client, "get_whiteboard", whiteboard_id=board["id"])

    assert again.data["replayed"] is True
    assert read.data["element_count"] == 1
    [element] = read.data["elements"]
    assert again.data["created"] == [{"id": element["id"]}]


async def _principal(token: dict) -> Principal:
    async with SessionLocal() as session:
        principal = await principal_of_token(session, uuid.UUID(token["id"]))
    assert principal is not None
    return principal


async def test_a_drawing_whose_store_failed_is_drawn_once_while_the_board_is_open(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        board = (await ok(client, "create_whiteboard", project_id=world.general, title="W")).data[
            "whiteboard"
        ]
    arguments = {
        "whiteboard_id": board["id"],
        "elements": [{"kind": "sticky", "x": 0, "y": 0, "text": "Once"}],
        "idempotency_key": "f",
    }
    principal = await _principal(token)
    store = board_service.store_content
    failures = [OSError("the disk is gone")]

    async def fail_once(*args, **kwargs):
        if failures:
            raise failures.pop()
        return await store(*args, **kwargs)

    monkeypatch.setattr(board_service, "store_content", fail_once)
    # Someone else has the board open: the room outlives the call that failed.
    async with board_rooms.open(uuid.UUID(board["id"])):
        failed = await invoke(principal, tools.MCP, "add_whiteboard_elements", arguments)
        assert failed.error is not None
        # The request's session is closed: a save of the room must not need it.
        await board_rooms.flush(uuid.UUID(board["id"]))
        async with connect(token["token"]) as client:
            await ok(client, "add_whiteboard_elements", **arguments)
            read = await ok(client, "get_whiteboard", whiteboard_id=board["id"])

    assert read.data["element_count"] == 1


async def test_a_drawing_lost_before_its_room_commit_is_drawn_once_while_the_board_is_open(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        board = (await ok(client, "create_whiteboard", project_id=world.general, title="W")).data[
            "whiteboard"
        ]
    arguments = {
        "whiteboard_id": board["id"],
        "elements": [{"kind": "sticky", "x": 0, "y": 0, "text": "Once"}],
        "idempotency_key": "c",
    }
    principal = await _principal(token)
    store = board_service.store_content
    lost = [asyncio.CancelledError()]

    async def lose_once(*args, **kwargs):
        if lost:
            # The process goes away before the room's transaction commits.
            raise lost.pop()
        return await store(*args, **kwargs)

    monkeypatch.setattr(board_service, "store_content", lose_once)
    async with board_rooms.open(uuid.UUID(board["id"])) as room:
        with pytest.raises(asyncio.CancelledError):
            await invoke(principal, tools.MCP, "add_whiteboard_elements", arguments)
        assert not room.dirty
        async with connect(token["token"]) as client:
            again = await ok(client, "add_whiteboard_elements", **arguments)
            read = await ok(client, "get_whiteboard", whiteboard_id=board["id"])

    assert "replayed" not in again.data
    assert read.data["element_count"] == 1


@pytest.mark.parametrize(
    ("tool", "drawing"),
    [
        (
            "add_whiteboard_elements",
            {
                "elements": [
                    {"kind": "rectangle", "ref": "my-ref-box", "x": 0, "y": 0, "text": "Box"},
                    {"kind": "arrow", "from": "my-ref-box", "to": {"x": 300, "y": 0}},
                ]
            },
        ),
        (
            "add_whiteboard_diagram",
            {
                "nodes": [{"id": "my-node-a", "label": "A"}, {"id": "my-node-b", "label": "B"}],
                "edges": [{"from": "my-node-a", "to": "my-node-b"}],
            },
        ),
    ],
)
async def test_a_drawing_that_fails_after_its_room_commit_answers_with_ids_only(
    api: Api, world: World, tool: str, drawing: dict
) -> None:
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        board = (await ok(client, "create_whiteboard", project_id=world.general, title="W")).data[
            "whiteboard"
        ]
    principal = await _principal(token)

    async def fail_after(call: tools.Call, outcome: tools.Outcome) -> None:
        raise RuntimeError("the answer could not be built")

    done = await invoke(
        principal, tools.MCP, tool, {"whiteboard_id": board["id"], **drawing}, after=fail_after
    )
    async with connect(token["token"]) as client:
        read = await ok(client, "get_whiteboard", whiteboard_id=board["id"])

    assert done.error is None
    assert done.outcome is not None
    data, text = done.outcome.data, done.outcome.text
    assert data["whiteboard"] == {"id": board["id"], "version": read.data["whiteboard"]["version"]}
    drawn = {element["id"] for element in read.data["elements"]}
    if tool == "add_whiteboard_elements":
        assert {item["id"] for item in data["created"]} == drawn
        assert all(item.keys() == {"id"} for item in data["created"])
    else:
        assert {*data["nodes"], *(edge["id"] for edge in data["edges"])} == drawn
        assert all(edge.keys() == {"id"} for edge in data["edges"])
    for shown in (str(data), text):
        assert "my-ref-box" not in shown
        assert "my-node-" not in shown


async def test_a_drawing_kept_under_the_earlier_shape_replays_its_ids_only(
    api: Api, world: World, db: AsyncSession
) -> None:
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        board = (await ok(client, "create_whiteboard", project_id=world.general, title="W")).data[
            "whiteboard"
        ]
        arguments = {
            "whiteboard_id": board["id"],
            "nodes": [{"id": "my-node-a", "label": "A"}, {"id": "my-node-b", "label": "B"}],
            "edges": [{"from": "my-node-a", "to": "my-node-b"}],
            "idempotency_key": "old",
        }
        drawn = await ok(client, "add_whiteboard_diagram", **arguments)
        # As it was kept before: the nodes by the caller's names, the edges by theirs.
        legacy = {
            "whiteboard": {"id": board["id"]},
            "nodes": drawn.data["nodes"],
            "edges": drawn.data["edges"],
        }
        await db.execute(
            update(McpIdempotencyKey).where(McpIdempotencyKey.key == "old").values(result=legacy)
        )
        await db.commit()
        again = await ok(client, "add_whiteboard_diagram", **arguments)

    assert again.data["replayed"] is True
    assert again.data["nodes"] == list(drawn.data["nodes"].values())
    assert again.data["edges"] == [{"id": edge["id"]} for edge in drawn.data["edges"]]
    assert "my-node-" not in str(again.data)
    assert "my-node-" not in again.text
