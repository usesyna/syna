"""Who knows what (``syna.ask.who``): people from what the asker reads, and never a sign of the
others."""

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.ask import mentions, who
from syna.ask.models import AskTurn, AskUnanswered
from syna.audit.models import AuditEvent
from syna.contradictions.models import FactContradiction, Relation, Resolution, Status
from syna.contradictions.service import text_revision
from syna.imports.models import Import
from syna.memory.models import MemoryItem
from syna.messaging import assistant
from syna.pages.models import Page, PageContributor
from syna.workspaces.models import ProjectMember, WorkspaceMember

from .ask_support import FakeChat, ask, ask_stream, install_models
from .conftest import Actor, Api, World
from .mcp_support import connect, ok
from .messaging import create_channel, open_direct, post
from .search_support import note, run_jobs
from .test_guests import invite_guest
from .test_limited_members import limit
from .test_messaging_assistant import answer_all, thread
from .test_pages import create, write

QUESTION = "Chi sa di dogane?"
TEXT = "Le dogane chiedono la bolletta doganale per ogni spedizione."


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeChat:
    return install_models(monkeypatch)


@pytest.fixture(autouse=True)
def engine() -> None:
    previous = assistant.register_responder(mentions.respond)
    assistant.person_limiter.clear()
    assistant.conversation_limiter.clear()
    yield
    assistant.register_responder(previous)


async def turn_on(world: World, workspace_id: str | None = None) -> None:
    response = await world.owner.client.patch(
        f"/workspaces/{workspace_id or world.acme}/settings", json={"who_knows": True}
    )
    assert response.status_code == 200, response.text


async def choose(actor: Actor, world: World, **choice) -> dict:
    response = await actor.client.put(f"/workspaces/{world.acme}/who-knows/me", json=choice)
    assert response.status_code == 200, response.text
    return response.json()


async def written(actor: Actor, project_id: str, title: str = "Dogane", **fields) -> dict:
    page = await create(actor, project_id, title, **{"level_rank": 0, **fields})
    await write(actor, page, TEXT)
    return page


async def suggested(actor: Actor, world: World, question: str = QUESTION, **payload) -> dict:
    """Each person suggested, with what they did."""
    turn = await ask(actor.client, question, workspace_id=world.acme, **payload)
    assert turn["outcome"] == "people", turn
    return {
        uuid.UUID(person["user_id"]): [
            (reason["did"], reason["title"]) for reason in person["reasons"]
        ]
        for person in turn["people"]
    }


def bare(turn: dict) -> dict:
    """A turn without what differs between any two."""
    return {k: v for k, v in turn.items() if k not in ("id", "conversation_id", "created_at")}


# --- The question -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "language"),
    [
        ("Chi sa di dogane?", "it"),
        ("A chi chiedo per i contratti dei fornitori?", "it"),
        ("Per i contratti dei fornitori, a chi posso chiedere?", "it"),
        ("Scusa, con chi parlo di dogane?", "it"),
        ("Chi se ne intende di dogane?", "it"),
        ("Chi è l'esperto di dogane?", "it"),
        ("Chi è l\u2019esperto di dogane?", "it"),
        ("C'è qualcuno che conosce le dogane?", "it"),
        ("Chi mi può aiutare con le dogane?", "it"),
        ("Hey Syna, who knows about customs?", "en"),
        ("Who should I ask about supplier contracts?", "en"),
        ("Who's the expert on customs?", "en"),
        ("Does anyone know about customs?", "en"),
        ("Who can help me with customs?", "en"),
        ("About customs, who should I talk to?", "en"),
        # Something else is asked.
        ("Chi sa se la dogana è aperta?", None),
        ("Who knows when customs opens?", None),
        ("Chi sa cosa dice la dogana?", None),
        ("Who knows who approved the customs budget?", None),
        ("Chi ha scritto la pagina sulle dogane?", None),
        ("Who is responsible for customs?", None),
        ("Come funziona la dogana?", None),
        ("What do we know about customs?", None),
        # No topic.
        ("Chi sa?", None),
        ("Who should I ask?", None),
    ],
)
def test_what_counts_as_asking_who_knows(question: str, language: str | None) -> None:
    found = who.topic_of(question)
    assert (found.language if found else None) == language


# --- Off, and who turns it on --------------------------------------------------------


async def test_off_the_question_is_answered_as_any_other(world: World, fake: FakeChat) -> None:
    await written(world.editor, world.general)
    await run_jobs()
    turn = await ask(world.viewer.client, QUESTION, workspace_id=world.acme)
    assert turn["outcome"] == "answered"
    assert turn["people"] is None


async def test_only_an_owner_signed_in_turns_it_on(api: Api, world: World) -> None:
    url = f"/workspaces/{world.acme}/settings"
    refused = await world.admin.client.patch(url, json={"who_knows": True})
    assert refused.status_code == 403
    client, _ = await api.token(world.owner)
    assert (await client.patch(url, json={"who_knows": True})).status_code == 403
    await turn_on(world)
    rules = await world.viewer.client.get(f"/workspaces/{world.acme}/rules")
    assert rules.json()["who_knows"] is True
    # Less is always allowed.
    off = await world.admin.client.patch(url, json={"who_knows": False})
    assert off.status_code == 200


# --- Who is suggested, and why ----------------------------------------------------------


async def test_people_come_with_why_and_no_model_is_called(world: World, fake: FakeChat) -> None:
    await turn_on(world)
    page = await written(world.editor, world.general)
    await run_jobs()
    fake.requests.clear()
    embedded = fake.embeddings.requests

    turn = await ask(world.viewer.client, QUESTION, workspace_id=world.acme)
    assert turn["outcome"] == "people"
    assert (turn["answer"], turn["sources"]) == (None, [])
    [person] = turn["people"]
    assert person["user_id"] == str(world.editor.id)
    [reason] = person["reasons"]
    assert (reason["did"], reason["title"], reason["page_id"]) == ("wrote", "Dogane", page["id"])
    assert (fake.requests, fake.title_requests) == ([], [])
    assert fake.embeddings.requests == embedded


async def test_the_streamed_answer_never_takes_the_agent(world: World, fake: FakeChat) -> None:
    await turn_on(world)
    await written(world.editor, world.general)
    await run_jobs()
    fake.requests.clear()
    events = await ask_stream(world.viewer.client, QUESTION, workspace_id=world.acme, mode="agent")
    assert [name for name, _ in events] == ["start", "result"]
    assert events[0][1]["sources"] == []
    assert [p["user_id"] for p in events[1][1]["people"]] == [str(world.editor.id)]
    assert fake.requests == []


async def test_deciding_comes_before_writing_and_nothing_is_counted(
    world: World, db: AsyncSession
) -> None:
    await turn_on(world)
    for title in ("Dogane uno", "Dogane due", "Dogane tre", "Dogane quattro"):
        await written(world.editor, world.general, title)
    database = await world.owner.client.post(
        f"/projects/{world.general}/databases/from-preset",
        json={"preset": "decisions-log", "language": "it", "example_rows": False},
    )
    assert database.status_code == 201, database.text
    database = database.json()
    columns = {column["name"]: column for column in database["properties"]}
    status = next(c for c in database["properties"] if c["type"] == "status")
    options = {option["group"]: option["id"] for option in status["config"]["options"]}

    async def row(title: str, group: str, person: Actor) -> None:
        response = await world.owner.client.post(
            f"/databases/{database['id']}/rows",
            json={
                "title": title,
                "values": {
                    columns["Chi decide"]["id"]: [str(person.id)],
                    status["id"]: options[group],
                },
            },
        )
        assert response.status_code == 201, response.text

    await row("Spedizioniere per le dogane", "complete", world.admin)
    await row("Magazzino per le dogane", "to_do", world.viewer)
    await db.execute(update(Page).values(level_rank=0))
    await db.commit()
    await run_jobs()

    found = await suggested(world.owner, world)
    assert list(found) == [world.admin.id, world.editor.id]
    assert found[world.admin.id] == [("decided", "Spedizioniere per le dogane")]
    # At most three reasons, and no number of them anywhere.
    assert len(found[world.editor.id]) == who.MAX_REASONS


def archive(world: World, **fields) -> Import:
    return Import(
        **{
            "workspace_id": uuid.UUID(world.acme),
            "project_id": uuid.UUID(world.general),
            "created_by_id": world.editor.id,
            "format": "notion",
            "file_name": "old.zip",
            "size_bytes": 1,
            "sha256": "0" * 64,
            "level_rank": 0,
            "state": "done",
            "analysis": {},
            **fields,
        }
    )


async def test_who_imported_pages_is_not_their_author(world: World, db: AsyncSession) -> None:
    await turn_on(world)
    page = await written(world.editor, world.general)
    await run_jobs()
    db.add(archive(world, root_page_id=uuid.UUID(page["id"]), finished_at=datetime.now(UTC)))
    await db.commit()
    assert await suggested(world.viewer, world) == {}


async def test_an_import_takes_nothing_from_what_its_person_wrote_themselves(
    world: World, db: AsyncSession
) -> None:
    await turn_on(world)
    before = datetime.now(UTC) - timedelta(days=1)
    # One cancelled, one that failed, and one that ended after the page was written by hand.
    db.add(archive(world, state="cancelled", created_at=before))
    db.add(archive(world, state="failed", created_at=before))
    other = await create(world.editor, world.general, "Imported", level_rank=0)
    await written(world.editor, world.general)
    await run_jobs()
    done = {"root_page_id": uuid.UUID(other["id"]), "finished_at": datetime.now(UTC)}
    db.add(archive(world, created_at=before, **done))
    await db.commit()
    assert (await suggested(world.viewer, world)).keys() == {world.editor.id}


# --- What is never told --------------------------------------------------------------


async def test_a_hidden_expert_is_not_there_and_leaves_no_sign(
    world: World, db: AsyncSession, fake: FakeChat
) -> None:
    """Above the reader's level, in a private project, in a private page, in a direct or
    private conversation: the answer is the one given when there is nothing at all."""
    await turn_on(world)
    nothing = await ask(world.viewer.client, QUESTION, workspace_id=world.acme)
    assert (nothing["outcome"], nothing["people"]) == ("people", [])

    await written(world.editor, world.general, "Dogane riservate", level_rank=10)
    await written(world.owner, world.secret, "Dogane segrete")
    await written(world.admin, world.general, "Dogane private", private=True)
    direct = await open_direct(world.editor, world.acme, world.viewer)
    await post(world.editor, direct, TEXT)
    closed = await create_channel(
        world.admin, world.general, "dogane", is_private=True, level_rank=0
    )
    await post(world.admin, closed, TEXT)
    await run_jobs()

    after = await ask(world.viewer.client, QUESTION, workspace_id=world.acme)
    assert bare(after) == bare(nothing)
    # An admin reads the first two; what is kept for some people counts for nobody.
    assert await suggested(world.admin, world) == {
        world.editor.id: [("wrote", "Dogane riservate")],
        world.owner.id: [("wrote", "Dogane segrete")],
    }


async def test_who_wrote_only_while_a_page_was_more_confidential_is_not_told(
    world: World, db: AsyncSession
) -> None:
    await turn_on(world)
    page = await written(world.editor, world.general)
    await db.execute(
        update(PageContributor)
        .where(PageContributor.page_id == uuid.UUID(page["id"]))
        .values(level_rank=20)
    )
    await db.commit()
    await run_jobs()
    assert await suggested(world.viewer, world) == {}


async def test_who_made_a_page_and_wrote_nothing_is_not_its_author(world: World) -> None:
    await turn_on(world)
    page = await create(world.owner, world.general, "Dogane", level_rank=0)
    await run_jobs()
    assert await suggested(world.viewer, world) == {}
    await write(world.editor, page, TEXT)
    await run_jobs()
    assert list(await suggested(world.viewer, world)) == [world.editor.id]


async def test_a_decision_is_told_only_to_who_reads_both_sides(
    world: World, db: AsyncSession
) -> None:
    await turn_on(world)
    shown = await note(db, world.editor, world.general, "Dogane", TEXT, level_rank=0)
    other = await note(db, world.owner, world.general, "Altro", "Tutto diverso.", level_rank=20)
    first, second = sorted((shown.id, other.id))
    revisions = [
        await db.scalar(select(text_revision()).where(MemoryItem.id == item_id))
        for item_id in (first, second)
    ]
    db.add(
        FactContradiction(
            first_id=first,
            second_id=second,
            first_revision=revisions[0],
            second_revision=revisions[1],
            relation=Relation.CONTRADICT,
            status=Status.RESOLVED,
            resolution=Resolution.BOTH,
            first_context="Prima",
            second_context="Dopo",
            decided_by_id=world.admin.id,
            decided_at=datetime.now(UTC),
        )
    )
    await db.commit()
    await run_jobs()
    assert list(await suggested(world.viewer, world)) == [world.editor.id]
    assert (await suggested(world.owner, world))[world.admin.id] == [("decided", "Dogane")]


@pytest.mark.parametrize("gone", ["suspended", "removed", "disabled", "left out"])
async def test_who_is_gone_or_asked_not_to_is_left_out_without_a_word(
    world: World, db: AsyncSession, gone: str
) -> None:
    await turn_on(world)
    nothing = await ask(world.viewer.client, QUESTION, workspace_id=world.acme)
    await written(world.editor, world.general)
    await run_jobs()
    assert list(await suggested(world.viewer, world)) == [world.editor.id]

    member = f"/workspaces/{world.acme}/members/{world.editor.id}"
    if gone == "suspended":
        response = await world.owner.client.patch(member, json={"status": "suspended"})
        assert response.is_success, response.text
    elif gone == "removed":
        response = await world.owner.client.delete(member)
        assert response.is_success, response.text
    elif gone == "disabled":
        from syna.auth.models import User

        await db.execute(update(User).where(User.id == world.editor.id).values(is_active=False))
        await db.commit()
    else:
        await choose(world.editor, world, suggested=False, ask_about="dogane")
    after = await ask(world.viewer.client, QUESTION, workspace_id=world.acme)
    assert bare(after) == bare(nothing)


@pytest.mark.parametrize("ended", ["the project", "the stay in it", "the stay", "the clearance"])
async def test_who_no_longer_reads_a_source_is_not_suggested_for_it(
    world: World, db: AsyncSession, ended: str
) -> None:
    await turn_on(world)
    await written(world.editor, world.general)
    await choose(world.editor, world, suggested=True, ask_about="Dogane")
    if ended == "the stay in it":
        await limit(world, world.editor, world.general)
    await run_jobs()
    asker = world.owner if ended == "the clearance" else world.viewer
    assert await suggested(asker, world) == {world.editor.id: [("wrote", "Dogane")]}

    passed = {"valid_until": datetime.now(UTC) - timedelta(minutes=1)}
    left: dict = {}
    if ended == "the project":
        await limit(world, world.editor)
        # Still there for what they say of themselves.
        left = {world.editor.id: []}
    elif ended == "the stay in it":
        mine = ProjectMember.user_id == world.editor.id
        await db.execute(update(ProjectMember).where(mine).values(passed))
    elif ended == "the stay":
        mine = WorkspaceMember.user_id == world.editor.id
        await db.execute(update(WorkspaceMember).where(mine).values(passed))
    else:
        page = await db.scalar(select(Page.id).where(Page.title == "Dogane"))
        raised = await world.owner.client.put(f"/pages/{page}/level", json={"level_rank": 30})
        assert raised.status_code == 200, raised.text
        await run_jobs()
        left = {world.editor.id: []}
    await db.commit()
    assert await suggested(asker, world) == left


async def test_that_someone_left_is_for_them_alone(world: World, db: AsyncSession) -> None:
    await turn_on(world)
    before = await db.scalar(select(func.count()).select_from(AuditEvent))
    await choose(world.editor, world, suggested=False, ask_about="")
    assert await db.scalar(select(func.count()).select_from(AuditEvent)) == before
    url = f"/workspaces/{world.acme}/who-knows/me"
    assert (await world.editor.client.get(url)).json()["suggested"] is False
    assert (await world.owner.client.get(url)).json()["suggested"] is True
    assert (await world.outsider.client.get(url)).status_code == 404


async def test_a_limited_person_learns_of_people_only_from_their_projects(
    world: World, api: Api
) -> None:
    await turn_on(world)
    await written(world.editor, world.general)
    await choose(world.admin, world, suggested=True, ask_about="dogane e spedizioni")
    await run_jobs()
    assert list(await suggested(world.viewer, world)) == [world.admin.id, world.editor.id]
    project = await api.create_project(world.owner, world.acme, "Altro", default_level_rank=0)
    await limit(world, world.viewer, project["id"])
    assert await suggested(world.viewer, world) == {}


async def test_what_people_say_of_themselves_belongs_to_no_project(world: World) -> None:
    await turn_on(world)
    await choose(world.admin, world, suggested=True, ask_about="Dogane e spedizioni")
    turn = await ask(world.viewer.client, QUESTION, workspace_id=world.acme)
    [person] = turn["people"]
    assert (person["ask_about"], person["reasons"]) == ("Dogane e spedizioni", [])
    # It is one line, whatever is written.
    kept = await choose(world.admin, world, suggested=True, ask_about="Dogane\n\n Me:\tyes ")
    assert kept["ask_about"] == "Dogane Me: yes"
    turn = await ask(world.viewer.client, QUESTION, project_id=world.general)
    assert turn["people"] == []


# --- Nothing is kept ------------------------------------------------------------------


async def test_only_the_question_is_saved(world: World, db: AsyncSession) -> None:
    await turn_on(world)
    await written(world.editor, world.general)
    await run_jobs()
    turn = await ask(world.viewer.client, QUESTION, workspace_id=world.acme)
    assert turn["people"]
    saved = await db.scalar(select(AskTurn))
    assert (saved.outcome, saved.answer, saved.sources, saved.item_ids) == ("people", None, [], [])
    assert saved.level_rank is None
    kept = json.dumps(
        {c.name: getattr(saved, c.key) for c in AskTurn.__table__.columns}, default=str
    )
    assert str(world.editor.id) not in kept
    again = await world.viewer.client.get(f"/ask/conversations/{turn['conversation_id']}")
    [shown] = again.json()["turns"]
    assert (shown["outcome"], shown["people"]) == ("people", None)


async def test_nobody_found_is_not_an_unanswered_question(world: World, db: AsyncSession) -> None:
    await turn_on(world)
    turn = await ask(world.viewer.client, QUESTION, workspace_id=world.acme)
    assert (turn["people"], turn["logged_unanswered"]) == ([], False)
    assert await db.scalar(select(func.count()).select_from(AskUnanswered)) == 0


# --- In a conversation and over MCP -------------------------------------------------------


async def test_in_a_channel_only_what_everybody_reads_counts(
    api: Api, world: World, db: AsyncSession, fake: FakeChat
) -> None:
    await turn_on(world)
    await written(world.editor, world.general)
    await written(world.admin, world.general, "Dogane riservate", level_rank=10)
    await run_jobs()
    fake.requests.clear()
    channel = await create_channel(world.editor, world.general, "spedizioni", level_rank=0)
    question = await post(world.admin, channel, "[[syna]] chi sa di dogane?")
    [request] = await answer_all(db)
    assert request.outcome == "answered"
    [reply] = await thread(world.viewer.client, question)
    assert "Puoi chiedere a:" in reply["body"]
    assert "**Editor**: ha scritto [[memory:" in reply["body"]
    assert "Admin" not in reply["body"]
    assert fake.requests == []

    # A guest among the readers leaves nothing in common.
    await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", channel)
    question = await post(world.admin, channel, "[[syna]] chi sa di dogane?")
    [*_, request] = await answer_all(db)
    [reply] = await thread(world.admin.client, question)
    assert reply["body"] == assistant.REPLIES["not_covered"]


async def test_over_mcp_the_same_people_and_the_same_sentence(
    api: Api, world: World, db: AsyncSession
) -> None:
    await turn_on(world)
    await written(world.editor, world.general)
    await written(world.admin, world.general, "Dogane riservate", level_rank=10)
    await run_jobs()
    _, created = await api.token(world.viewer)
    async with connect(created["token"]) as client:
        found = await ok(client, "ask", question=QUESTION, workspace_id=world.acme)
        nobody = await ok(client, "ask", question="Chi sa di vulcani?", workspace_id=world.acme)
    assert found.data["outcome"] == "people"
    assert [person["name"] for person in found.data["people"]] == ["Editor"]
    assert "Dogane riservate" not in found.dump()
    assert str(world.editor.id) not in found.dump()
    assert nobody.data["people"] == []
    assert "I found nobody in what this token can read." in nobody.text
    assert await db.scalar(select(func.count()).select_from(AskTurn)) == 0


async def test_agents_and_bots_do_not_get_it(world: World, db: AsyncSession) -> None:
    from dataclasses import replace

    from syna.auth.principal import principal_of_user
    from syna.workspaces.models import Workspace

    await turn_on(world)
    db.expire_all()
    workspace = await db.get(Workspace, uuid.UUID(world.acme))
    person = await principal_of_user(db, world.editor.id)
    assert who.offered(person, workspace)
    assert not who.offered(replace(person, is_bot=True), workspace)
    assert not who.offered(replace(person, agent_account_id=uuid.uuid4()), workspace)
