"""What Ask Syna is told about the person asking (``syna.ask.asker``)."""

import re
import time
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from syna.ask import asker, service
from syna.db import SessionLocal

from .ask_support import FAST_MODEL, FakeChat, ask, install_models
from .conftest import World
from .search_support import note, run_jobs

NEST = "The falcon nests on the north tower of the castle."
BLOCK = re.compile(r"<about-the-person-asking>\n(.*?)\n</about-the-person-asking>", re.DOTALL)


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeChat:
    return install_models(monkeypatch)


@pytest.fixture
async def falcon(db: AsyncSession, world: World, fake: FakeChat) -> None:
    await note(db, world.owner, world.general, "Falcon nesting", NEST, level_rank=0)
    await run_jobs()


def block_of(body: dict) -> str:
    [found] = BLOCK.findall(body["messages"][0]["content"])
    return found


async def prepare(world: World) -> None:
    editor = world.editor.client
    assert (await editor.patch("/auth/me", json={"language": "it"})).status_code == 200
    response = await editor.patch("/notifications/settings", json={"time_zone": "Europe/Rome"})
    assert response.status_code == 200, response.text


async def test_the_answer_prompt_carries_the_person_and_the_role_in_the_scope(
    world: World, fake: FakeChat, falcon: None
) -> None:
    await prepare(world)
    fake.reply = "It nests on the north tower [1]."

    await ask(world.editor.client, "Where does the falcon nest?", project_id=world.general)

    [body] = fake.calls()
    lines = block_of(body).splitlines()
    assert lines[0] == "Name: Editor"
    assert lines[1] == "Preferred language: it"
    assert lines[2] == "Time zone: Europe/Rome"
    assert re.fullmatch(r"Current date and time: \d{4}-\d\d-\d\d \d\d:\d\d \(\w+day\)", lines[3])
    assert lines[4] == 'Role in the workspace "Acme": editor'
    assert lines[5] == 'Role in the project "General": editor'
    assert len(lines) == 6
    system = body["messages"][0]["content"]
    assert '"I", "me", "my"' in system
    assert "language of the question" in system
    # The block is trusted data: it is not in the user message with the sources.
    assert "about-the-person-asking" not in body["messages"][1]["content"]


async def test_the_block_holds_no_email_no_clearance_and_nobody_else(
    world: World, fake: FakeChat, falcon: None
) -> None:
    await ask(world.editor.client, "Where does the falcon nest?", workspace_id=world.acme)

    [body] = fake.calls()
    block = block_of(body)
    assert "Role in the project" not in block
    for other in (world.owner, world.admin, world.viewer):
        assert other.email.split("@")[0] not in block.lower()
    assert world.editor.email not in json_of(body)
    assert "clearance" not in block.lower()


def json_of(body: dict) -> str:
    return "\n".join(message["content"] for message in body["messages"])


async def test_a_follow_up_rewrite_gets_the_block(
    world: World, fake: FakeChat, falcon: None
) -> None:
    await prepare(world)
    fake.reply = "It nests on the north tower [1]."
    first = await ask(world.editor.client, "Where does the falcon nest?", workspace_id=world.acme)
    fake.rewrite = "Where does the falcon of the castle nest?"

    await ask(world.editor.client, "And mine?", conversation_id=first["conversation_id"])

    [rewrite] = fake.calls(FAST_MODEL)
    system = rewrite["messages"][0]["content"]
    assert service.REWRITE_PROMPT in system
    assert "Name: Editor" in block_of(rewrite)
    assert 'Role in the workspace "Acme": editor' in block_of(rewrite)
    assert world.editor.email not in json_of(rewrite)


async def test_who_am_i_is_answered_from_the_block_without_a_citation(
    world: World, fake: FakeChat
) -> None:
    await prepare(world)
    fake.reply = "[ABOUT_YOU] You are Editor, an editor of Acme."

    turn = await ask(world.editor.client, "Chi sono?", workspace_id=world.acme)

    assert turn["outcome"] == "answered"
    assert turn["answer"] == "You are Editor, an editor of Acme."
    assert turn["sources"] == []
    assert "Name: Editor" in block_of(fake.calls()[0])


async def test_an_uncited_answer_without_the_profile_mark_is_still_not_covered(
    world: World, fake: FakeChat, falcon: None
) -> None:
    fake.reply = "The falcon nests on the north tower."

    turn = await ask(world.editor.client, "Who am I?", workspace_id=world.acme)

    assert turn["outcome"] == "not_covered"
    assert turn["answer"] == service.NOT_COVERED_TEXT


async def test_other_questions_without_sources_still_make_no_model_call(
    world: World, fake: FakeChat
) -> None:
    turn = await ask(world.editor.client, "Refund policy for enterprise?", workspace_id=world.acme)

    assert turn["outcome"] == "not_covered"
    assert fake.calls() == []


async def test_the_block_without_a_time_zone_or_language_says_so(world: World) -> None:
    async with SessionLocal() as session:
        found = await asker.about(
            session,
            world.viewer.principal,
            workspace_ids=[uuid.UUID(world.acme)],
            now=datetime(2026, 11, 20, 23, 30, tzinfo=UTC),
        )

    assert found is not None
    text = found.block
    assert "Preferred language: not set" in text
    assert "Time zone: UTC" in text
    assert "Current date and time: 2026-11-20 23:30 (Friday)" in text
    assert 'Role in the workspace "Acme": viewer' in text
    assert "@" not in text


async def test_the_profile_mark_never_spares_content_from_a_citation(
    world: World, fake: FakeChat, falcon: None
) -> None:
    fake.reply = "[ABOUT_YOU] The falcon nests on the north tower."

    turn = await ask(world.editor.client, "Where does the falcon nest?", workspace_id=world.acme)

    assert turn["outcome"] == "not_covered"
    assert turn["answer"] == service.NOT_COVERED_TEXT


async def test_a_question_of_every_workspace_names_no_workspace_role(
    world: World, fake: FakeChat, falcon: None
) -> None:
    fake.reply = "It nests on the north tower [1]."

    await ask(world.editor.client, "Where does the falcon nest?")

    [body] = fake.calls()
    assert "Role in the workspace" not in block_of(body)


async def test_a_question_about_what_i_wrote_is_answered_from_what_i_wrote(
    db: AsyncSession, world: World, fake: FakeChat
) -> None:
    """Answer mode keeps what the asker wrote: their notes and the pages they edited."""
    from .test_pages import create as create_page
    from .test_pages import write as write_page

    mine = await note(db, world.editor, world.general, "Falcon survey", NEST, level_rank=0)
    theirs = await note(
        db,
        world.owner,
        world.general,
        "Falcon nesting",
        "The falcon nests in spring.",
        level_rank=0,
    )
    page = await create_page(world.owner, world.general, "Falcon watch", level_rank=0)
    await write_page(world.editor, page, "The falcon was seen on the tower.")
    await run_jobs()
    fake.reply = "You wrote about the falcon [1, 2]."

    turn = await ask(
        world.editor.client, "What did I write about the falcon?", workspace_id=world.acme
    )

    given = "\n".join(fake.prompts())
    assert "Falcon survey" in given
    assert "Falcon watch" in given
    assert "Falcon nesting" not in given
    assert turn["outcome"] == "answered"
    cited = {source["item_id"] for source in turn["sources"]}
    assert str(mine.id) in cited
    assert str(theirs.id) not in cited


async def test_what_i_wrote_stays_mine_with_other_filters(
    db: AsyncSession, world: World, fake: FakeChat
) -> None:
    await note(db, world.editor, world.general, "Falcon survey", NEST, level_rank=0)
    await note(
        db,
        world.owner,
        world.general,
        "Falcon nesting",
        "The falcon nests in spring.",
        level_rank=0,
    )
    await run_jobs()
    fake.reply = "You wrote about the falcon [1]."

    await ask(
        world.editor.client,
        "What did I write about the falcon?",
        workspace_id=world.acme,
        filters={"since": "2000-01-01T00:00:00Z"},
    )

    given = "\n".join(fake.prompts())
    assert "Falcon survey" in given
    assert "Falcon nesting" not in given


async def test_a_summary_with_someone_elses_writing_reads_theirs_too(
    db: AsyncSession, world: World, fake: FakeChat
) -> None:
    await note(db, world.editor, world.general, "Falcon survey", NEST, level_rank=0)
    await note(
        db,
        world.owner,
        world.general,
        "Falcon nesting",
        "The falcon nests in spring.",
        level_rank=0,
    )
    await run_jobs()
    fake.reply = "The falcon nests on the tower [1]."

    await ask(
        world.editor.client,
        "Compare my notes on the falcon with my notes on the tower",
        workspace_id=world.acme,
    )
    assert "Falcon nesting" not in "\n".join(fake.prompts())

    fake.requests.clear()
    await ask(
        world.editor.client,
        "Riassumi le mie note sul falco e quelle di Owner",
        workspace_id=world.acme,
    )
    given = "\n".join(fake.prompts())
    assert "Falcon survey" in given
    assert "Falcon nesting" in given


async def test_writing_known_only_above_the_ceiling_does_not_make_a_page_mine(
    world: World, fake: FakeChat
) -> None:
    """The page is lowered within the ceiling since; that the asker wrote in it is not."""
    from .test_pages import create as create_page
    from .test_pages import write as write_page

    page = await create_page(world.owner, world.general, "Falcon watch", level_rank=20)
    await write_page(world.admin, page, "The falcon was seen on the tower.")
    lowered = await world.owner.client.put(
        f"/pages/{page['id']}/level", json={"level_rank": 0, "confirm_lowering": True}
    )
    assert lowered.status_code == 200, lowered.text
    await write_page(world.owner, page, "The falcon was seen on the north tower.")
    await run_jobs()
    question = "What did I write about the falcon?"
    fake.reply = "You wrote about the falcon [1]."

    await ask(world.admin.client, question, workspace_id=world.acme)
    assert "Falcon watch" in "\n".join(fake.prompts())

    fake.requests.clear()
    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"external_processing_max_rank": 10}
    )
    assert response.status_code == 200, response.text
    await ask(world.admin.client, question, workspace_id=world.acme)
    assert "Falcon watch" not in "\n".join(fake.prompts())


def test_questions_about_what_i_wrote_are_told_apart() -> None:
    for question in (
        "What did I write last week?",
        "Which pages did I write?",
        "my notes about the launch",
        "Cosa ho scritto la settimana scorsa?",
        "Quali pagine ho modificato?",
        "le mie pagine sul lancio",
    ):
        assert asker.asks_about_own_writing(question), question
    for question in (
        "Where does the falcon nest?",
        "What are my tasks?",
        "Chi mi ha menzionato?",
        "Compare my notes with Alice's notes on the launch",
        "Confronta le mie note con quelle di Alice",
        "Compare my notes with the launch plan",
        "Confronta le mie note con il piano di lancio",
    ):
        assert not asker.asks_about_own_writing(question), question


def test_whose_writing_each_part_of_a_question_names_decides() -> None:
    """Writing set side by side, or summed up with more: the filter holds only when every
    part is the asker's own."""
    for question in (
        "Compare my notes from June with my notes from July",
        "Compare my June notes and my July notes",
        "Confronta le mie note di giugno con le mie note di luglio",
        "Confronta le mie pagine di giugno con le mie pagine di luglio",
        "What did I write about Alice and Bob?",
        "Cosa ho scritto su Alice e Bob?",
        "Compare my notes from June and July?",
        "Confronta le mie note di giugno e luglio",
        "Summarize my notes from last week and yesterday",
    ):
        assert asker.asks_about_own_writing(question), question
    for question in (
        "Summarize my notes and those by Alice",
        "Summarize my notes and Alice's",
        "Riassumi le mie note e quelle di Alice",
        "Riassumi le mie note e le note di Marco",
        "Riassumi le mie note e quelle di mia madre",
        "Summarize my notes and those of my manager",
        "Summarize my notes and my manager's",
        "Summarize my notes and my manager's notes",
        "Summarize my notes and my manager\u2019s notes",
        "Summarize my notes and Alice\u2019s",
        "Compare my notes from June with the plan from July",
    ):
        assert not asker.asks_about_own_writing(question), question


def test_a_long_part_that_is_not_only_a_date_is_told_apart_at_once() -> None:
    question = "Summarize my notes and " + "the " * 40 + "pages"
    started = time.monotonic()
    assert not asker.asks_about_own_writing(question)
    assert time.monotonic() - started < 0.5
    assert asker.asks_about_own_writing("Summarize my notes and " + "the " * 40 + "june")


def test_what_the_asker_asked_to_remember_goes_only_with_questions_about_them() -> None:
    for question in (
        "Who am I?",
        "Cosa devo fare io?",
        "What are my tasks?",
        "How do I submit expenses?",
        "what do i have to do today",
        "Mi riassumi il piano?",
        "Please also remember that I work part time",
        "What\u2019s my role?",
        "i\u2019ve just joined the team",
        "I think the launch slipped",
        "What should I read first?",
        "I need you to remember that I work part time",
    ):
        assert asker.gives_memory(question), question
    for question in (
        "Where does the falcon nest?",
        "Quali sono i clienti B2B?",
        "Summarize the launch plan",
        "Create a page titled Meeting agenda",
        "Crea una pagina con le mie note",
        "I need you to create a page titled Meeting agenda",
        "I want you to update my notes on the launch",
        "I clienti hanno confermato il piano?",
        "Ciao. I clienti hanno confermato il piano?",
    ):
        assert not asker.gives_memory(question), question
