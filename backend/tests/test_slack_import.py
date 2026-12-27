"""The history of Slack: what is read, what is written, for whom, twice, half way and undone."""

import asyncio
import json
import logging
import re
import uuid
from collections import Counter
from io import BytesIO
from pathlib import Path

import httpx
import pytest
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import StatementError

from syna.agents.models import AgentRun
from syna.auth import principal as auth
from syna.auth.models import User
from syna.config import get_settings
from syna.db import SessionLocal
from syna.imports.archive import ArchiveRejected, Limits
from syna.main import BODY_LIMITS
from syna.memory.models import MemoryItem
from syna.messaging import catch_up
from syna.messaging.access import member_ids
from syna.messaging.models import Conversation, ConversationMember, Message, Notification
from syna.slack_import import export as reading
from syna.slack_import import run, service
from syna.slack_import.convert import Context, emoji_of, to_markdown
from syna.storage.models import Attachment

from .agents_support import VERIFIED, create_agent, run_now
from .ask_support import install_models
from .automation_support import create_rule, due_now, install_model, waiting_jobs
from .conftest import World
from .documents import PNG, make_zip
from .messaging import create_channel, history, my_conversations, post
from .route_walk import api_routes
from .search_support import run_jobs
from .slack_support import (
    ANNA,
    BOARD,
    BRUNO,
    CARLA,
    DINO,
    DM,
    DM_AWAY,
    GENERAL,
    RANDOM,
    act,
    analyzed,
    bring_in,
    channel,
    choose,
    export,
    person,
    read,
    said,
    ts,
    upload,
)
from .test_ask_agent import agent, tool_results  # noqa: F401
from .test_retention import nightly, schedule, turn_on, waiting

LIMITS = Limits(max_files=1000, max_unpacked_bytes=10 * 2**20)


def made(world: World, id: str) -> str:
    """The conversation a channel of Slack becomes."""
    return str(uuid.uuid5(service._IDS, f"{world.acme}:slack:{id}"))


def everything(world: World) -> dict[str, dict]:
    place = {"project_id": world.general, "level_rank": 0}
    return {BOARD: place, DM: place}


async def test_the_preview_says_what_is_inside_and_writes_nothing(world, db):
    found = await analyzed(world.owner, world.acme, export())
    by_name = {person["name"]: person for person in found["analysis"]["people"]}
    assert by_name["Anna Rossi"]["user_id"] == str(world.owner.id)
    assert by_name["Bruno Blu"]["user_id"] == str(world.editor.id)
    assert by_name["Dino Away"]["user_id"] is None
    general = channel(found, GENERAL)
    assert (general["messages"], general["replies"], general["files"]) == (5, 2, 1)
    assert general["first_at"].startswith("2023-11-14T22:13:30")
    assert general["place"]["project_id"] == world.general
    assert general["readers"] >= 3
    # Nothing private is chosen unless the admin does.
    assert channel(found, BOARD)["place"] is None
    assert channel(found, DM)["place"] is None
    # Of a conversation the admin was not in, who was; not what it is called, nor when.
    assert channel(found, BOARD)["name"] == "board"
    assert channel(found, DM)["name"] is None
    assert channel(found, DM)["enters"] == [BRUNO, CARLA]
    assert found["analysis"]["left_out"]["service"] == 1
    assert await db.scalar(select(func.count()).select_from(Conversation)) == 0
    assert await db.scalar(select(func.count()).select_from(Message)) == 0


async def test_messages_keep_who_when_threads_reactions_pins_and_links(world, db):
    found = await bring_in(world.owner, world.acme, export())
    assert found["state"] == "done", found["error"]
    assert found["report"] == {"messages": 6, "files": 0, "files_missing": 1}
    assert found["analysis"]["people"] == []
    mine = await my_conversations(world.owner, world.acme)
    # The archived one is there too, archived.
    [general] = mine.values()
    assert general["name"] == "general"
    assert general["topic"] == "All of us"
    assert general["id"] == channel(found, GENERAL)["conversation_id"]
    assert general["membership"]["unread_count"] == 0
    items = (await history(world.owner, general))["items"]
    hello, away, back, file = items
    random_id = channel(found, RANDOM)["conversation_id"]
    assert hello["body"] == (
        f"**Hello** [[user:{world.editor.id}]] and @Dino Away, see [[channel:{random_id}]] @channel"
    )
    assert (hello["author_id"], hello["author_kind"]) == (str(world.owner.id), "person")
    assert hello["imported_from"] == "slack"
    assert hello["created_at"].startswith("2023-11-14T22:13:30.000100")
    assert hello["pinned_at"]
    assert hello["reply_count"] == 2
    assert {r["emoji"]: (r["count"], r["user_ids"], r["names"]) for r in hello["reactions"]} == {
        "👍": (2, [str(world.editor.id)], ["Dino Away"]),
        ":party_parrot:": (1, [], ["Dino Away"]),
    }
    assert (away["author_id"], away["author_kind"]) == (None, "integration")
    assert away["integration"]["name"] == "Dino Away"
    # What somebody typed calls nobody.
    assert away["body"] == r"I am *here* \[\[everyone\]\]"
    assert away["mentions"] == []
    assert away["edited_at"].startswith("2023-11-14T22:13:45")
    assert back["broadcast"]
    assert back["thread_root_id"] == hello["id"]
    assert f"/c/{general['id']}?message={hello['id']}" in back["body"]
    assert file["body"] == "📎 budget.xlsx"
    thread = (await world.owner.client.get(f"/messages/{hello['id']}/thread")).json()
    assert next(reply["body"] for reply in thread["replies"]) == "a reply"
    archived = await db.get(Conversation, uuid.UUID(random_id))
    assert archived.archived_at is not None
    # The archive does not stay.
    await db.execute(select(1))
    row = await db.get(service.SlackImport, uuid.UUID(found["id"]))
    assert row.archive_id is None
    assert await db.scalar(select(func.count()).select_from(Attachment)) == 0


async def test_nobody_is_told(world, db, monkeypatch):
    install_model(monkeypatch)
    await create_rule(
        world.owner,
        world.acme,
        name="Every message",
        trigger={"type": "memory_item", "debounce_seconds": 3600},
        action={"type": "summarise"},
    )
    found = await bring_in(world.owner, world.acme, export(), **everything(world))
    assert await db.scalar(select(func.count()).select_from(Notification)) == 0
    for actor in (world.owner, world.editor, world.viewer):
        for conversation in (await my_conversations(actor, world.acme)).values():
            assert conversation["membership"]["unread_count"] == 0
    await remember()
    assert await db.scalar(select(func.count()).select_from(MemoryItem)) == 6
    assert await waiting_jobs() == []
    # What people write there from now on is news, and only that.
    await post(world.editor, {"id": channel(found, GENERAL)["conversation_id"]}, "news")
    await remember()
    assert len(await waiting_jobs()) == 1


async def test_models_read_what_the_archive_says_as_from_slack(world, db, monkeypatch):
    """Whoever made the archive chose the words: no model takes them for the member's own."""
    fake = install_models(monkeypatch)
    catch_up._requests.clear()
    found = await bring_in(world.owner, world.acme, export(), **everything(world))
    general = {"id": channel(found, GENERAL)["conversation_id"]}
    hello = (await history(world.owner, general))["items"][0]
    await remember()
    owner = await db.scalar(select(User.name).where(User.id == world.owner.id))
    items = list(await db.scalars(select(MemoryItem).where(MemoryItem.body.contains(owner))))
    assert items
    for item in items:
        assert item.author_name is None, item.body
        assert f"**{owner} (from Slack)**" in item.body
        assert f"**{owner}**" not in item.body
        assert item.labels == ["integration"]
        assert item.meta["untrusted_authors"] is True

    fake._text = lambda body: json.dumps({"sentences": []})
    await world.editor.client.post(
        f"/global-messages/conversations/{general['id']}/catch-up", json={"since": hello["id"]}
    )
    lines = json.loads(fake.requests[-1]["messages"][-1]["content"])["messages"]
    assert lines[0]["from"] == f"{owner} (from Slack)"
    assert all(line["from"].endswith("(from Slack)") for line in lines)

    # Nor do those who read a quote of it.
    other = await create_channel(world.owner, world.general, "elsewhere", level_rank=30)
    sent = await world.owner.client.post(
        f"/messages/{hello['id']}/forward", json={"conversation_id": other["id"]}
    )
    assert sent.status_code == 201, sent.text
    assert sent.json()["forwarded"]["author_name"] == f"{owner} (Slack)"


async def remember() -> None:
    """Have the memory follow the conversations now."""
    await due_now("messaging.sync_memory")
    await run_jobs()


async def test_no_agent_starts_from_what_comes_in_or_reads_what_was_private(
    world,
    db,
    agent,  # noqa: F811
):
    agent.fake.reply = VERIFIED
    keeper = await create_agent(
        world.owner,
        world,
        abilities=["pages", "conversations"],
        write_project_ids=[],
        on_mention=True,
        event={"type": "item_added", "project_id": world.general},
    )
    files = {
        "board/2023-11-14.json": [said(ANNA, 50, "merger secretissimo")],
        "random/2023-11-14.json": [said(ANNA, 40, f"[[user:{keeper['user_id']}]] zebra random")],
    }
    # The admin behind the agent was in the private channel.
    await bring_in(world.owner, world.acme, export(**files), **everything(world))
    await remember()
    assert await db.scalar(select(func.count()).select_from(AgentRun)) == 0
    board, general = made(world, f"{BOARD}:{world.owner.id}"), made(world, GENERAL)
    assert board in await my_conversations(world.owner, world.acme)
    told = []

    def noted(body: dict) -> tuple:
        told.extend(tool_results(body))
        return "Done.", []

    agent.script = [
        (
            "",
            [
                ("list_conversations", {"workspace_id": world.acme}),
                ("read_conversation", {"conversation_id": board}),
                ("search", {"query": "secretissimo"}),
                ("read_conversation", {"conversation_id": general}),
            ],
        ),
        noted,
    ]
    await run_now(world.owner, keeper)
    said_to_it = "\n".join(told)
    assert "Hello" in said_to_it
    assert "merger" not in said_to_it
    assert board not in said_to_it.replace(f'"{board}"', "")


def test_no_guest_linked_server_or_bot_reaches_an_import_or_a_rule():
    routes = [r for r in api_routes() if "slack-import" in r.path or "retention" in r.path]
    assert len(routes) > 10
    opened = auth._guest_endpoints | auth._link_endpoints | auth._bot_endpoints
    assert not [route.path for route in routes if route.endpoint in opened]


async def test_private_conversations_are_only_for_who_was_in_them(world, db, api):
    # The admin who brings them in was in neither of them.
    found = await bring_in(world.admin, world.acme, export(), **everything(world))
    # They are not told where those are.
    assert {channel(found, id)["conversation_id"] for id in (BOARD, DM)} == {None}
    board, direct = (made(world, f"{id}:{world.admin.id}") for id in (BOARD, DM))
    await remember()
    inside = {board: {world.owner.id, world.editor.id}, direct: {world.editor.id, world.viewer.id}}
    words = {board: "secretissimo", direct: "segretissimo"}
    for conversation_id, people in inside.items():
        message_id = await db.scalar(
            select(Message.id).where(Message.conversation_id == uuid.UUID(conversation_id))
        )
        for actor in (world.owner, world.admin, world.editor, world.viewer, world.outsider):
            allowed = actor.id in people
            client = actor.client
            for url in (
                f"/conversations/{conversation_id}",
                f"/conversations/{conversation_id}/messages",
                f"/conversations/{conversation_id}/members",
                f"/messages/{message_id}",
                f"/messages/{message_id}/thread",
            ):
                assert (await client.get(url)).status_code == (200 if allowed else 404), url
            assert (await client.post(f"/conversations/{conversation_id}/join")).status_code == (
                200 if allowed else 404
            )
            if not allowed:
                added = await client.put(
                    f"/conversations/{conversation_id}/members/{actor.id}", json={}
                )
                assert added.status_code == 404
            if actor is world.outsider:
                continue
            listed = await my_conversations(actor, world.acme)
            assert (conversation_id in listed) == allowed
            word = words[conversation_id]
            messages = await client.get(
                f"/workspaces/{world.acme}/messages/search", params={"q": word}
            )
            assert messages.status_code == 200, messages.text
            assert bool(messages.json()["items"]) == allowed
            memory = await client.get("/search", params={"q": word, "workspace_id": world.acme})
            assert memory.status_code == 200, memory.text
            assert (word in memory.text) == allowed, (actor.email, word)


async def test_matching_by_hand_gives_an_author_and_opens_nothing(world, db):
    # Bruno made the board in this export, and nobody here has his address.
    data = export(
        **{
            "users.json": [
                person(ANNA, "Anna Rossi", "OWNER@example.com"),
                person(BRUNO, "Bruno Blu", "bruno@elsewhere.example"),
                person(CARLA, "Carla Neri", None),
                person(DINO, "Dino Away", "dino@elsewhere.example"),
            ],
            "groups.json": [
                {"id": BOARD, "name": "board", "creator": BRUNO, "members": [ANNA, BRUNO]}
            ],
            "board/2023-11-14.json": [
                said(BRUNO, 50, "merger secretissimo", thread_ts=ts(50), reply_count=1),
                said(ANNA, 55, "secretissimo too", thread_ts=ts(50)),
            ],
            "board/2023-11-15.json": "not json",
        }
    )
    found = await analyzed(world.admin, world.acme, data)
    me = str(world.admin.id)
    found = await choose(
        world.admin, found, people={BRUNO: me, CARLA: me}, channels=everything(world)
    )
    board, direct = channel(found, BOARD), channel(found, DM)
    # Who gets in is who has the address Slack knows, whatever was matched.
    assert (board["enters"], board["stays_out"]) == ([ANNA], [BRUNO])
    assert (direct["enters"], direct["stays_out"]) == ([], [BRUNO, CARLA])
    # Counts and people, never what a private conversation is called.
    for hidden in (board, direct, channel(found, DM_AWAY)):
        assert [hidden[key] for key in ("name", "first_at", "last_at")] == [None] * 3
    assert board["messages"] == 2
    assert '"board' not in json.dumps(found)
    assert found["analysis"]["skipped"] == [
        {"path": f"{BOARD}/2023-11-15.json", "reason": "unreadable"}
    ]

    await act(world.admin, found, "confirm")
    await run_jobs()
    done = await read(world.admin, found)
    assert done["state"] == "done", done["error"]
    assert channel(done, DM)["skipped"] == "nobody"
    assert (channel(done, BOARD)["skipped"], channel(done, BOARD)["name"]) == (None, None)
    board = made(world, f"{BOARD}:{world.admin.id}")
    direct = made(world, f"{DM}:{world.admin.id}")
    assert await db.get(Conversation, uuid.UUID(direct)) is None
    assert await member_ids(db, uuid.UUID(board)) == {world.owner.id}
    root = await db.scalar(select(Message).where(Message.body == "merger secretissimo"))
    assert root.author_id == world.admin.id

    # The author who was matched by hand reaches it by no way, not even when it goes on.
    answer = f"secretissimo [[user:{me}]]"
    await post(world.owner, {"id": board}, answer, thread_root_id=str(root.id))
    await remember()
    client = world.admin.client
    for url in (
        f"/conversations/{board}",
        f"/conversations/{board}/messages",
        f"/messages/{root.id}",
        f"/messages/{root.id}/thread",
    ):
        assert (await client.get(url)).status_code == 404, url
    assert (await client.post(f"/conversations/{board}/join")).status_code == 404
    assert (await client.delete(f"/messages/{root.id}")).status_code == 404
    assert board not in await my_conversations(world.admin, world.acme)
    for url, params in (
        (f"/workspaces/{world.acme}/messages/search", {"q": "secretissimo"}),
        ("/search", {"q": "secretissimo", "workspace_id": world.acme}),
        ("/notifications", {}),
        (f"/slack-imports/{found['id']}", {}),
    ):
        answer = await client.get(url, params=params)
        assert answer.status_code == 200, (url, answer.text)
        assert "secretissimo" not in answer.text, url
        assert '"board"' not in answer.text, url
    # In a public channel too, the creator matched by hand gets no role.
    general = channel(done, GENERAL)["conversation_id"]
    assert await member_ids(db, uuid.UUID(general)) == {world.owner.id}


async def test_who_could_enter_and_left_before_it_runs_leaves_it_out(world, db):
    found = await analyzed(world.owner, world.acme, export())
    await choose(world.owner, found, channels=everything(world))
    await act(world.owner, found, "confirm")
    for actor in (world.editor, world.viewer):
        gone = await world.owner.client.delete(f"/workspaces/{world.acme}/members/{actor.id}")
        assert gone.status_code == 204, gone.text
    await run_jobs()
    done = await read(world.owner, found)
    assert (done["state"], channel(done, DM)["skipped"]) == ("done", "nobody")
    assert channel(done, BOARD)["conversation_id"] is not None
    assert "psst segretissimo" not in set(await db.scalars(select(Message.body)))


async def test_a_private_conversation_nobody_is_matched_in_is_left_out(world, db):
    place = {"project_id": world.general, "level_rank": 0}
    found = await bring_in(world.owner, world.acme, export(), **{DM_AWAY: place})
    assert found["state"] == "done"
    assert channel(found, DM_AWAY)["skipped"] == "nobody"
    assert channel(found, DM_AWAY)["conversation_id"] is None
    bodies = set(await db.scalars(select(Message.body)))
    assert "nobody here" not in bodies


async def test_again_adds_only_what_is_missing_in_its_place(world, db):
    data = export()
    first = await bring_in(world.owner, world.acme, data, **everything(world))
    general = {"id": channel(first, GENERAL)["conversation_id"]}
    total = await db.scalar(select(func.count()).select_from(Message))
    # Somebody goes on there, and has read everything.
    live = await post(world.editor, general, "written in Syna")
    await post(world.owner, general, "read by its author")
    again = await bring_in(world.owner, world.acme, data, **everything(world))
    assert again["report"]["messages"] == 0
    assert channel(again, GENERAL)["conversation_id"] == general["id"]
    assert await db.scalar(select(func.count()).select_from(Message)) == total + 2

    later = export({"general/2023-11-16.json": [said(CARLA, 180_000, "one more day")]})
    third = await bring_in(world.owner, world.acme, later)
    assert third["report"]["messages"] == 1
    page = await history(world.editor, general)
    bodies = [item["body"] for item in page["items"]]
    assert bodies[-3:] == ["one more day", "written in Syna", "read by its author"]
    seqs = [item["seq"] for item in page["items"]]
    assert seqs == sorted(seqs)
    mine = (await my_conversations(world.editor, world.acme))[general["id"]]
    assert mine["membership"]["unread_count"] == 1
    assert mine["last_seq"] == seqs[-1]
    assert (await history(world.owner, general, around=live["id"]))["items"]


async def test_again_never_changes_who_reads_what_comes_in(world, db):
    """The conversation of an earlier import stays where it is: the history of now goes there
    or nowhere."""
    place = {"project_id": world.general, "level_rank": 0}
    await bring_in(world.owner, world.acme, export(), **{GENERAL: place, BOARD: place})
    later = export(**{"general/2023-11-15.json": [said(ANNA, 95_000, "news of today")]})
    found = await analyzed(world.owner, world.acme, later)
    # The choice starts from where it is.
    general, board, random = (channel(found, id) for id in (GENERAL, BOARD, RANDOM))
    assert (general["place"], general["existing"]) == (place, place)
    assert (board["place"], board["existing"]) == (None, place)
    assert random["existing"] == {"project_id": world.general, "level_rank": 10}
    # Another level is another audience.
    other = {"project_id": world.secret, "level_rank": 10}
    found = await choose(world.owner, found, channels={GENERAL: other, BOARD: other})
    assert channel(found, GENERAL)["skipped"] == "changed"
    assert channel(found, GENERAL)["readers"] is None
    await act(world.owner, found, "confirm")
    await run_jobs()
    done = await read(world.owner, found)
    assert [channel(done, id)["skipped"] for id in (GENERAL, BOARD)] == ["changed"] * 2
    assert "news of today" not in set(await db.scalars(select(Message.body)))
    # Where it is, it goes on.
    again = await bring_in(world.owner, world.acme, later)
    assert (again["state"], again["error"]) == ("done", None)
    assert channel(again, GENERAL)["skipped"] is None
    assert "news of today" in set(await db.scalars(select(Message.body)))


async def test_putting_a_day_in_its_place_moves_only_what_follows(world, db):
    first = await bring_in(world.owner, world.acme, export())
    general = {"id": channel(first, GENERAL)["conversation_id"]}
    for text_ in ("one", "two", "three"):
        await post(world.editor, general, text_)
    read_to = (await history(world.editor, general))["items"][-2]
    await world.admin.client.post(f"/conversations/{general['id']}/join")
    for actor, seq in ((world.owner, read_to["seq"]), (world.admin, 2)):
        await db.execute(
            update(ConversationMember)
            .where(
                ConversationMember.conversation_id == uuid.UUID(general["id"]),
                ConversationMember.user_id == actor.id,
            )
            .values(last_read_seq=seq)
        )
    await db.commit()
    versions = select(Message.id, text("xmin::text"), Message.seq).where(
        Message.conversation_id == uuid.UUID(general["id"])
    )
    before = {row.id: tuple(row) for row in await db.execute(versions)}
    later = export({"general/2023-11-16.json": [said(CARLA, 180_000, "one more day")]})
    await bring_in(world.owner, world.acme, later)
    items = (await history(world.owner, general, system=True))["items"]
    told = [item["body"] for item in items if item["body"]]
    assert told[-4:] == ["one more day", "one", "two", "three"]
    # Only what comes after the new day got another place.
    after = {row.id: tuple(row) for row in await db.execute(versions)}
    moved = {id for id, row in before.items() if after[id] != row}
    assert len(moved) == 4  # The three, and the notice that somebody joined.
    positions = dict(
        (
            await db.execute(
                select(ConversationMember.user_id, ConversationMember.last_read_seq).where(
                    ConversationMember.conversation_id == uuid.UUID(general["id"])
                )
            )
        ).all()
    )
    # What each had read stays read, and nothing more.
    assert positions[world.owner.id] == next(i["seq"] for i in items if i["body"] == "two")
    assert positions[world.admin.id] == 2


async def test_a_later_export_answers_the_threads_of_an_earlier_one(world, db):
    await bring_in(world.owner, world.acme, export())
    later = {
        "general/2023-11-14.json": [],
        "general/2023-11-15.json": [],
        "general/2023-11-20.json": [
            said(ANNA, 500_000, "answering late", thread_ts=ts(10)),
            said(ANNA, 500_010, "of a lost thread", thread_ts=ts(12)),
        ],
    }
    found = await bring_in(world.owner, world.acme, export(**later))
    general = channel(found, GENERAL)["conversation_id"]
    late = await db.scalar(select(Message).where(Message.body == "answering late"))
    lost = await db.scalar(select(Message).where(Message.body == "of a lost thread"))
    assert late.thread_root_id == service.message_id(uuid.UUID(general), reading.micros(ts(10)))
    assert lost.thread_root_id is None
    root = await db.get(Message, late.thread_root_id)
    assert root.reply_count == 3
    [listed] = [
        item
        for item in (await history(world.owner, {"id": general}))["items"]
        if item["id"] == str(root.id)
    ]
    assert listed["reply_count"] == 3


async def test_messages_do_not_expire_while_their_import_is_not_whole(world, db, monkeypatch):
    await turn_on(world, db)
    found = await analyzed(world.owner, world.acme, export())
    await act(world.owner, found, "confirm")
    finish = run._Run._finish

    async def broken(*args):
        # The pins and the replies are not written yet.
        raise RuntimeError("disk full")

    monkeypatch.setattr(run._Run, "_finish", broken)
    await run_jobs()
    total = select(func.count()).select_from(Message)
    written = await db.scalar(total)
    assert written > 0
    await nightly()
    assert await db.scalar(total) == written
    monkeypatch.setattr(run._Run, "_finish", finish)
    await act(world.owner, found, "confirm")
    await run_jobs()
    assert (await read(world.owner, found))["state"] == "done"
    await nightly()
    # The one that is pinned is kept, with nothing else.
    assert set(await db.scalars(select(Message.pinned_at.is_not(None)))) == {True}


async def test_an_expired_reply_leaves_the_first_message_of_an_import_that_is_not_whole(
    world, db, monkeypatch
):
    root = said(ANNA, 0, "", subtype="tombstone", reply_count=2)
    first = {"general/2023-11-14.json": [root, said(BRUNO, 11, "early", thread_ts=ts(0))]}
    found = await bring_in(world.owner, world.acme, export(**first))
    general = uuid.UUID(made(world, GENERAL))
    # The first message comes again with an upload that stops before its other replies.
    later = await analyzed(
        world.owner,
        world.acme,
        export(**{"general/2023-11-14.json": [root, said(BRUNO, 20, "late", thread_ts=ts(0))]}),
    )
    root_id = service.message_id(general, reading.micros(ts(0)))
    await db.execute(
        update(Message).where(Message.id == root_id).values(import_id=uuid.UUID(later["id"]))
    )
    await db.commit()
    await act(world.owner, later, "confirm")
    write = run._Run._write

    async def broken(*args):
        raise RuntimeError("disk full")

    monkeypatch.setattr(run._Run, "_write", broken)
    await run_jobs()
    assert found["state"] == "done"
    await turn_on(world, db)
    await nightly()
    left = {row.id for row in await db.execute(select(Message.id, Message.body))}
    assert left == {root_id}
    monkeypatch.setattr(run._Run, "_write", write)
    await act(world.owner, later, "confirm")
    await run_jobs()
    assert (await read(world.owner, later))["state"] == "done"
    assert await db.scalar(select(Message.thread_root_id).where(Message.body == "late")) == root_id


async def test_what_another_removal_takes_while_a_batch_starts_comes_in_again(
    world, db, monkeypatch
):
    data = export()
    await bring_in(world.owner, world.acme, data)
    total = await db.scalar(select(func.count()).select_from(Message))
    found = await analyzed(world.owner, world.acme, data)
    await act(world.owner, found, "confirm")
    lock = run._Run.lock_conversation

    async def after_a_removal(self, session, item):
        # Between the first look at what is there and the lock.
        async with SessionLocal() as other:
            await other.execute(delete(Message).where(Message.import_id != self.import_id))
            await other.commit()
        return await lock(self, session, item)

    monkeypatch.setattr(run._Run, "lock_conversation", after_a_removal)
    await run_jobs()
    assert (await read(world.owner, found))["state"] == "done"
    assert await db.scalar(select(func.count()).select_from(Message)) == total


async def test_pins_of_earlier_imports_leave_room_for_the_new_ones(world, db, monkeypatch):
    monkeypatch.setattr(run, "MAX_PINS", 2)
    old = {
        "id": GENERAL,
        "name": "general",
        "members": [ANNA],
        "pins": [{"id": ts(100), "created": 1700000900}],
    }
    first = {
        "channels.json": [old],
        "general/2023-11-14.json": [said(ANNA, 100, "old pin")],
    }
    await bring_in(world.owner, world.acme, export(**first))
    pins = [*old["pins"], {"id": ts(200), "created": 1700000800}]
    second = {
        "channels.json": [{**old, "pins": pins}],
        "general/2023-11-14.json": [said(ANNA, 100, "old pin"), said(ANNA, 200, "new pin")],
    }
    await bring_in(world.owner, world.acme, export(**second))
    pinned = select(Message.body).where(Message.pinned_at.is_not(None))
    assert set(await db.scalars(pinned)) == {"old pin", "new pin"}


async def test_what_moves_while_it_is_written_stops(world, db):
    found = await analyzed(world.owner, world.acme, export())
    await act(world.owner, found, "confirm")
    general = uuid.UUID(made(world, GENERAL))
    write = run._Run._write

    async def moved(self, item, batch):
        async with SessionLocal() as session:
            await session.execute(
                update(Conversation).where(Conversation.id == general).values(level_rank=30)
            )
            await session.commit()
        await write(self, item, batch)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(run._Run, "_write", moved)
        await run_jobs()
    assert (await read(world.owner, found))["error"] == "conversation_moved"
    assert await db.scalar(select(func.count()).select_from(Message)) == 0


async def test_a_private_one_whose_people_changed_is_left_alone(world):
    data = export()
    first = await bring_in(world.owner, world.acme, data, **everything(world))
    board = channel(first, BOARD)["conversation_id"]
    added = await world.owner.client.put(
        f"/conversations/{board}/members/{world.admin.id}", json={}
    )
    assert added.status_code == 200, added.text
    more = export({"board/2023-11-20.json": [said(ANNA, 500_000, "only for the board")]})
    again = await bring_in(world.owner, world.acme, more, **everything(world))
    assert channel(again, BOARD)["skipped"] == "changed"
    items = (await history(world.admin, {"id": board}))["items"]
    assert "only for the board" not in [item["body"] for item in items]


async def test_another_admin_reaches_no_private_conversation_with_a_made_up_archive(world):
    data = export()
    first = await bring_in(world.owner, world.acme, data, **everything(world))
    board = channel(first, BOARD)["conversation_id"]
    forged = export(
        **{
            "groups.json": [{"id": BOARD, "name": "board", "members": ["U0EVE"]}],
            "users.json": [
                {"id": "U0EVE", "name": "eve", "profile": {"email": "admin@example.com"}}
            ],
        }
    )
    second = await bring_in(world.admin, world.acme, forged, **everything(world))
    theirs = channel(second, BOARD)["conversation_id"]
    # A conversation of its own: the first one is neither opened nor told of.
    assert theirs not in (None, board)
    assert channel(second, BOARD)["skipped"] is None
    assert (await world.admin.client.get(f"/conversations/{board}")).status_code == 404


async def test_stopped_half_way_it_goes_on_and_writes_nothing_twice(world, db, monkeypatch):
    days = {
        f"general/2024-01-{day:02}.json": [
            said(ANNA, 4_000_000 + day * 100 + n, f"day {day} number {n}") for n in range(10)
        ]
        for day in range(1, 11)
    }
    found = await analyzed(world.owner, world.acme, export(days))
    await act(world.owner, found, "confirm")
    monkeypatch.setattr(run, "BATCH", 7)
    written = run._Run._insert
    calls = 0

    async def interrupted(self, *args):
        nonlocal calls
        calls += 1
        if calls == 6:
            raise KeyboardInterrupt
        await written(self, *args)

    monkeypatch.setattr(run._Run, "_insert", interrupted)
    with pytest.raises(KeyboardInterrupt):
        await run.run(uuid.UUID(found["id"]))
    half = await read(world.owner, found)
    assert half["state"] == "running"
    assert 0 < half["report"]["messages"] < 105
    general_id = uuid.UUID(made(world, GENERAL))
    # Until it is whole, nobody finds it or writes in it.
    assert not await my_conversations(world.owner, world.acme)
    refused = await world.owner.client.post(
        f"/conversations/{general_id}/messages", json={"body": "early"}
    )
    assert refused.status_code == 409
    monkeypatch.setattr(run._Run, "_insert", written)
    await run_jobs()
    done = await read(world.owner, found)
    assert done["state"] == "done"
    assert done["report"]["messages"] == 106
    rows = (
        await db.execute(
            select(Message.seq, Message.created_at)
            .where(Message.conversation_id == general_id)
            .order_by(Message.seq)
        )
    ).all()
    assert [row.seq for row in rows] == list(range(1, 106))
    assert [row.created_at for row in rows] == sorted(row.created_at for row in rows)


async def test_a_failure_is_told_and_can_be_resumed(world, monkeypatch):
    found = await analyzed(world.owner, world.acme, export())
    await act(world.owner, found, "confirm")
    finish = run._Run._finish

    async def broken(*args):
        raise RuntimeError("disk full")

    monkeypatch.setattr(run._Run, "_finish", broken)
    await run_jobs()
    failed = await read(world.owner, found)
    assert (failed["state"], failed["error"], failed["can_resume"]) == (
        "failed",
        "unexpected",
        True,
    )
    monkeypatch.setattr(run._Run, "_finish", finish)
    await act(world.owner, found, "confirm")
    await run_jobs()
    done = await read(world.owner, found)
    assert done["state"] == "done"
    assert done["report"]["messages"] == 6


async def test_an_error_leaves_no_message_in_the_logs(world, monkeypatch, caplog):
    found = await analyzed(world.owner, world.acme, export())
    await act(world.owner, found, "confirm")
    row_of = run._Run._row
    # The database refuses the row: its error quotes the whole of it.
    monkeypatch.setattr(run._Run, "_row", lambda *args: row_of(*args) | {"conversation_id": None})
    await run_jobs()
    assert (await read(world.owner, found))["error"] == "unexpected"
    assert "NotNullViolation" in caplog.text
    assert "run.py" in caplog.text
    assert not [body for body in ("_here_", "a reply", "zebra random") if body in caplog.text]
    with pytest.raises(StatementError) as raised:
        async with SessionLocal() as session:
            await session.execute(text("SELECT :body, 1 / 0"), {"body": "segretissimo"})
    assert "segretissimo" not in str(raised.value)


async def test_another_upload_finishes_what_a_failed_one_began(world, db, monkeypatch):
    data = export()
    found = await analyzed(world.owner, world.acme, data)
    await act(world.owner, found, "confirm")
    finish = run._Run._finish

    async def broken(*args):
        raise RuntimeError("disk full")

    monkeypatch.setattr(run._Run, "_finish", broken)
    await run_jobs()
    monkeypatch.setattr(run._Run, "_finish", finish)
    again = await bring_in(world.owner, world.acme, data)
    assert again["state"] == "done"
    general = made(world, GENERAL)
    [mine] = (await my_conversations(world.editor, world.acme)).values()
    assert mine["id"] == general
    assert mine["archived_at"] is None
    items = (await history(world.editor, {"id": general}))["items"]
    assert [item["seq"] for item in items] == [1, 2, 4, 5]


async def test_removing_takes_everything_and_keeps_what_people_wrote(world, db):
    found = await bring_in(world.owner, world.acme, export(), **everything(world))
    general = {"id": channel(found, GENERAL)["conversation_id"]}
    root = (await history(world.owner, general))["items"][0]
    reply = await post(world.editor, general, "a new reply", thread_root_id=root["id"])
    await remember()
    assert await db.scalar(select(func.count()).select_from(MemoryItem)) > 0
    # Any admin may take it out, without reading what was in it.
    assert (await world.admin.client.get(f"/slack-imports/{found['id']}")).status_code == 404
    listed = (await world.admin.client.get(f"/workspaces/{world.acme}/slack-imports")).json()
    assert [(row["id"], row["mine"], row["can_remove"]) for row in listed] == [
        (found["id"], False, True)
    ]
    assert "general" not in json.dumps(listed)
    await act(world.admin, found, "remove")
    await run_jobs()
    assert (await read(world.owner, found))["state"] == "removed"
    left = list(await db.scalars(select(Message).order_by(Message.seq)))
    assert [(message.body, message.deleted_at is None) for message in left] == [
        ("", False),
        ("a new reply", True),
    ]
    assert list(await db.scalars(select(Conversation.id))) == [uuid.UUID(general["id"])]
    thread = (await world.editor.client.get(f"/messages/{root['id']}/thread")).json()
    assert [item["id"] for item in thread["replies"]] == [reply["id"]]
    bodies = " ".join(await db.scalars(select(MemoryItem.body)))
    assert "a new reply" in bodies
    assert "Hello" not in bodies
    assert "secretissimo" not in bodies
    [removed] = await audit(world, "slack_import.removed")
    assert removed["metadata"] == {"messages": 8, "files": 0}


async def test_removing_keeps_what_somebody_wrote_to_send_later(world, db):
    found = await bring_in(world.owner, world.acme, export())
    general, random = (channel(found, id)["conversation_id"] for id in (GENERAL, RANDOM))
    root = (await history(world.editor, {"id": general}))["items"][0]
    later = await schedule(world.editor, {"id": general}, "to say", thread_root_id=root["id"])
    await act(world.owner, found, "remove")
    await run_jobs()
    assert (await read(world.owner, found))["state"] == "removed"
    [kept] = await waiting(world.editor, {"id": general})
    assert (kept["id"], kept["body"]) == (later["id"], "to say")
    left = set(await db.scalars(select(Conversation.id)))
    assert (uuid.UUID(general) in left, uuid.UUID(random) in left) == (True, False)
    assert set(await db.scalars(select(Message.body))) == {""}


async def test_removing_leaves_what_moved_to_another_workspace(world, db):
    found = await bring_in(world.owner, world.acme, export())
    general = uuid.UUID(channel(found, GENERAL)["conversation_id"])
    # What moving a project does: its conversations keep their ids.
    await db.execute(
        delete(ConversationMember).where(ConversationMember.conversation_id == general)
    )
    await db.execute(
        update(Conversation)
        .where(Conversation.id == general)
        .values(workspace_id=uuid.UUID(world.other), project_id=uuid.UUID(world.other_general))
    )
    await db.commit()
    await act(world.admin, found, "remove")
    await run_jobs()
    assert (await read(world.owner, found))["state"] == "removed"
    kept = select(func.count()).select_from(Message).where(Message.conversation_id == general)
    assert await db.scalar(kept) == 5


async def test_a_hold_waits_for_the_batch_of_a_removal(world, db, monkeypatch):
    found = await bring_in(world.owner, world.acme, export())
    await act(world.admin, found, "remove")
    expunge = run.expunge
    turned_on = []

    async def slow(*args, **options):
        if not turned_on:
            path, on = f"/workspaces/{world.acme}/settings", {"legal_hold": True}
            turned_on.append(asyncio.create_task(world.owner.client.patch(path, json=on)))
            await asyncio.sleep(0.5)
            assert not turned_on[0].done()
        return await expunge(*args, **options)

    monkeypatch.setattr(run, "expunge", slow)
    await run_jobs()
    assert (await turned_on[0]).status_code == 200
    # What came after the first batch is all there.
    assert (await read(world.owner, found))["state"] == "removing"
    assert await db.scalar(select(func.count()).select_from(Message)) > 0


async def test_a_removal_that_failed_goes_on_removing(world, monkeypatch):
    found = await analyzed(world.owner, world.acme, export())
    await act(world.owner, found, "confirm")
    finish, close = run._Run._finish, run._close

    async def broken(*args):
        raise RuntimeError("disk full")

    # An import that stopped half way, whose archive is still there.
    monkeypatch.setattr(run._Run, "_finish", broken)
    await run_jobs()
    monkeypatch.setattr(run._Run, "_finish", finish)
    monkeypatch.setattr(run, "_close", broken)
    await act(world.owner, found, "remove")
    await run_jobs()
    stopped = await read(world.owner, found)
    assert (stopped["state"], stopped["can_resume"], stopped["can_remove"]) == (
        "remove_failed",
        False,
        True,
    )
    refused = await world.owner.client.post(f"/slack-imports/{found['id']}/confirm")
    assert refused.json()["code"] == "slack_import.not_waiting"
    monkeypatch.setattr(run, "_close", close)
    await act(world.owner, found, "remove")
    await run_jobs()
    assert (await read(world.owner, found))["state"] == "removed"


class Killed(BaseException):
    """The worker dies: nothing after it runs."""


async def test_an_archive_that_kills_the_worker_is_given_up(world, db, monkeypatch):
    found = await upload(world.owner, world.acme, export())
    id = uuid.UUID(found["id"])

    async def killed(*args):
        raise Killed

    monkeypatch.setattr(run, "_open", killed)
    for _ in range(3):
        with pytest.raises(Killed):
            await run.analyze(id)
    await run.analyze(id)
    failed = await read(world.owner, found)
    assert (failed["state"], failed["error"]) == ("failed", "gave_up")


async def test_an_import_that_goes_on_after_each_stop_is_not_given_up(world, monkeypatch):
    found = await analyzed(world.owner, world.acme, export())
    await act(world.owner, found, "confirm")
    monkeypatch.setattr(run, "BATCH", 1)
    report = run._Run._report
    written = 0

    async def killed(self, session, **counts):
        nonlocal written
        await report(self, session, **counts)
        written += 1
        if written % 2 == 0:
            await session.commit()
            raise Killed

    monkeypatch.setattr(run._Run, "_report", killed)
    deaths = 0
    while (await read(world.owner, found))["state"] == "running":
        try:
            await run.run(uuid.UUID(found["id"]))
        except Killed:
            deaths += 1
    done = await read(world.owner, found)
    assert (done["state"], done["report"]["messages"]) == ("done", 6)
    assert deaths == 3


async def audit(world: World, action: str) -> list[dict]:
    response = await world.owner.client.get(
        f"/workspaces/{world.acme}/audit", params={"action": action}
    )
    assert response.status_code == 200, response.text
    return response.json()["items"]


async def test_files_come_only_from_slack_while_their_links_answer(world, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="httpx")
    asked = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        if "gone" in request.url.path:
            return httpx.Response(302, headers={"location": "http://169.254.169.254/"})
        if "login" in request.url.path:
            return httpx.Response(200, headers={"content-type": "text/html"}, content=b"<html>")
        return httpx.Response(200, headers={"content-type": "image/png"}, content=PNG)

    monkeypatch.setattr(
        run, "file_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(answer))
    )
    base = "https://files.slack.com/files-pri/T1-F1"
    urls = {
        "logo.png": f"{base}/logo.png?t=xoxe-1",
        "gone.png": f"{base}/gone.png",
        "login.pdf": f"{base}/login.pdf",
        "local.txt": "https://localhost/local.txt",
        "fake.txt": "https://files.slack.com.evil.example/fake.txt",
        "plain.txt": "http://files.slack.com/plain.txt",
        "none.txt": None,
    }
    files = [{"name": name, "url_private_download": url} for name, url in urls.items()]
    data = export(
        **{"random/2023-11-14.json": [said(ANNA, 40, "the files", files=files)], "groups.json": []}
    )
    found = await bring_in(world.owner, world.acme, data)
    assert found["report"]["files"] == 1
    assert found["report"]["files_missing"] == 7
    assert [url.rpartition("/")[2] for url in asked] == [
        "logo.png?t=xoxe-1",
        "gone.png",
        "login.pdf",
    ]
    random = {"id": channel(found, RANDOM)["conversation_id"]}
    [message] = (await history(world.owner, random))["items"]
    assert [file["file_name"] for file in message["attachments"]] == ["logo.png"]
    assert "📎 gone.png\n📎 login.pdf\n📎 local.txt" in message["body"]
    file_id = message["attachments"][0]["id"]
    content = await world.owner.client.get(
        f"/conversations/{random['id']}/attachments/{file_id}/content"
    )
    assert content.status_code == 200
    assert content.content == PNG
    # The links of an export carry a token.
    assert "https://files.slack.com/[hidden]" in caplog.text
    assert "xoxe-1" not in caplog.text


async def test_only_admins_at_a_browser_and_only_where_they_may_create(world, api):
    data = export()
    for actor in (world.editor, world.viewer, world.outsider):
        response = await actor.client.post(
            f"/workspaces/{world.acme}/slack-imports", files={"file": ("slack.zip", data)}
        )
        assert response.status_code in (403, 404)
        listed = await actor.client.get(f"/workspaces/{world.acme}/slack-imports")
        assert listed.status_code in (403, 404)
    token, _ = await api.token(world.owner)
    refused = await token.get(f"/workspaces/{world.acme}/slack-imports")
    assert refused.status_code == 403
    found = await analyzed(world.admin, world.acme, data)
    # A project of another workspace, a level above the clearance.
    for project_id, level, status in (
        (world.other_general, 0, 404),
        (world.general, 30, 403),
    ):
        await choose(
            world.admin,
            found,
            status,
            channels={GENERAL: {"project_id": project_id, "level_rank": level}},
        )
    await choose(world.admin, found, 404, people={DINO: str(world.outsider.id)})
    await choose(world.admin, found, 404, people={"U0NOBODY": None})
    chosen = await choose(world.admin, found, people={DINO: str(world.viewer.id), BRUNO: None})
    matched = {p["id"]: p["user_id"] for p in chosen["analysis"]["people"]}
    assert matched[DINO] == str(world.viewer.id)
    assert matched[BRUNO] is None


async def test_cancelled_before_it_starts_leaves_nothing(world, db):
    found = await analyzed(world.owner, world.acme, export())
    await act(world.owner, found, "remove", 409)
    cancelled = await act(world.owner, found, "cancel")
    assert cancelled["state"] == "cancelled"
    assert cancelled["analysis"] is None
    await act(world.owner, found, "confirm", 409)
    assert (await world.owner.client.get(f"/workspaces/{world.acme}/slack-imports")).json() == []


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (b"not a zip", "archive_not_zip"),
        (make_zip({"notes.md": "hello"}), "not_an_export"),
        (make_zip({"users.json": "[]"}), "not_an_export"),
        (make_zip({"users.json": "[]", "channels.json": " " * 30_000_000}), "archive_suspicious"),
    ],
)
async def test_an_archive_that_is_not_an_export_is_refused(world, data, reason):
    found = await upload(world.owner, world.acme, data)
    await run_jobs()
    found = await read(world.owner, found)
    assert (found["state"], found["error"], found["can_resume"]) == ("failed", reason, False)


def test_a_hostile_archive_is_read_only_where_it_is_sound(monkeypatch):
    monkeypatch.setattr(reading, "MAX_JSON_BYTES", 5000)
    data = export(
        {
            "../../etc/passwd": "root",
            "general/2023-11-16.json": "{broken",
            "general/2023-11-17.json": "[" * 4000,
            "general/2023-11-18.json": [{"text": "x" * 6000}],
            "general/2023-11-19.json": {"not": "a list"},
            "general/2023-11-20.json": [
                None,
                {"type": "message", "ts": "NaN", "text": "no time"},
                {"type": "message", "ts": "99999999999999.1", "text": "no time"},
                {"type": "message", "ts": ts(600_000), "text": {"a": 1}, "user": ["U1"]},
                {"type": "message", "ts": ts(600_001), "text": "nul \x00 half \ud800", "user": 7},
                {"type": "message", "ts": ts(600_002), "text": "ok", "reactions": "no"},
            ],
            "loose/2023-11-20.json": [],
        }
    )
    found = reading.open_export(BytesIO(data), LIMITS)
    general = next(item for item in found.channels if item.id == GENERAL)
    left_out: Counter[str] = Counter()
    texts = [message.text for message in found.messages(general, left_out)]
    assert texts[-2:] == ["nul  half ?", "ok"]
    assert left_out["unreadable"] == 2
    assert left_out["empty"] == 1
    assert {(issue.path, issue.reason) for issue in found.skipped} == {
        ("../../etc/passwd", "unsafe"),
        ("general/2023-11-16.json", "unreadable"),
        ("general/2023-11-17.json", "unreadable"),
        ("general/2023-11-18.json", "too_large"),
    }
    assert found.unknown_files == 1
    with pytest.raises(ArchiveRejected):
        reading.open_export(BytesIO(data), Limits(max_files=5, max_unpacked_bytes=10**7))


def test_files_of_a_channel_that_overlap_are_read_in_order_of_time(monkeypatch):
    data = export(
        **{
            "general/2023-11-14.json": [said(ANNA, at, f"{at}") for at in (100, 300, 500)],
            "general/2023-11-15.json": [
                said(BRUNO, 400, "400", thread_ts=ts(200)),
                said(ANNA, 200, "200"),
                said(ANNA, 300, "again"),
            ],
        }
    )
    found = reading.open_export(BytesIO(data), LIMITS)
    general = found.channels[0]
    left_out = Counter()
    told = [message.text for message in found.messages(general, left_out)]
    assert told == ["100", "200", "300", "400", "500"]
    assert left_out["repeated"] == 1
    index = run._index(found, general)
    [reply] = [m for m in found.messages(general, Counter()) if m.text == "400"]
    assert index.root_of(reply) is not None
    # More than this is never held: rather than lose what is older, the export is refused.
    monkeypatch.setattr(reading, "MAX_HELD", 1)
    with pytest.raises(ArchiveRejected) as refused:
        list(found.messages(general, Counter()))
    assert refused.value.code == "slack_import.files_overlap"


async def test_an_export_whose_files_overlap_too_much_is_refused_with_its_reason(
    world, monkeypatch
):
    monkeypatch.setattr(reading, "MAX_HELD", 1)
    data = export(
        **{
            "general/2023-11-14.json": [said(ANNA, at, f"{at}") for at in (100, 300, 500)],
            "general/2023-11-15.json": [said(BRUNO, 200, "200")],
        }
    )
    found = await upload(world.owner, world.acme, data)
    await run_jobs()
    found = await read(world.owner, found)
    assert (found["state"], found["error"]) == ("failed", "files_overlap")


def test_the_text_of_slack_becomes_markdown():
    context = Context({"U1": "[[user:x]]"}, {"C1": "[[channel:y]]"}, lambda channel, at: None)
    for source, expected in {
        "*bold* _it_ ~no~ `a*b`": "**bold** *it* ~~no~~ `a*b`",
        "snake_case 2 * 3": "snake_case 2 * 3",
        "<@U1> <@U9|bob> <#C1|a> <#C2|hidden>": "[[user:x]] @bob [[channel:y]] #…",
        "[[user:1]] [a](b)": r"\[\[user:1\]\] \[a\](b)",
        "# title\n&gt; quote": "\\# title\n> quote",
        "&lt;script&gt; &amp;amp;": r"\<script> &amp;",
        "<https://a.example/x|a [b]>": r"[a \[b\]](<https://a.example/x>)",
        "<javascript:alert(1)|click>": "click",
        "```a &lt; b```": "```\na < b\n```",
        "• one\n• two": "- one\n- two",
        ":tada: :+1::skin-tone-3: :our_logo:": "🎉 👍🏼 :our_logo:",
    }.items():
        assert to_markdown(source, context) == expected
    assert emoji_of("heart") == "❤️"
    assert emoji_of("flag-it") == "🇮🇹"


def test_a_large_archive_passes_the_ceilings_of_the_api_and_of_the_proxy():
    path = f"/api/v1/workspaces/{uuid.uuid4()}/slack-imports"
    limits = [limit() for route, limit in BODY_LIMITS if re.fullmatch(route, path)]
    assert [limit > get_settings().import_max_mb * 2**20 for limit in limits] == [True]
    proxy = (Path(__file__).parents[2] / "docker/Caddyfile").read_text()
    bulk = re.search(r"@bulk path_regexp (\S+)", proxy)[1]
    assert re.search(bulk, path)
    assert re.search(bulk, f"/api/v1/projects/{uuid.uuid4()}/imports")
    assert not re.search(bulk, path + "/other")
    # What is not large is under the other ceiling.
    assert re.search(r"@other \{\s+not path_regexp (\S+)", proxy)[1] == bulk
