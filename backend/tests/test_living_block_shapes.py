"""The shapes of a living block: chosen or fixed, built from the page's own blocks only."""

import asyncio
import json
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.automations import living, shapes
from syna.automations.models import AutomationPageBlock, AutomationRule
from syna.db import SessionLocal
from syna.pages import document
from syna.pages.markdown import page_content, page_content_to_markdown

from .automation_support import (
    FakeModel,
    create_rule,
    install_model,
    only_defaults,
    run_due,
    runs_of,
)
from .conftest import World, wait_for_waiters
from .search_support import note
from .test_automations_living import INSTRUCTION, add_block, citations, content, living_blocks
from .test_pages import create

SOURCE = uuid.UUID("11111111-1111-4111-8111-111111111111")
OTHER = uuid.UUID("22222222-2222-4222-8222-222222222222")


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> FakeModel:
    return install_model(monkeypatch)


def answer(choice: str, said: dict) -> shapes.Answer:
    """An answer as a run reads it, each entry citing one source."""
    shape = shapes.chosen(choice, said)
    read = [shapes.read(shape, entry, entry.get("text"), [SOURCE]) for entry in said["statements"]]
    return shapes.arrange(shape, said, shapes.merge_repeated([s for s in read if s is not None]))


def markdown(blocks: list[dict]) -> str:
    return page_content_to_markdown(page_content(blocks), directives=True).strip()


def kinds(value: object) -> list[str]:
    return [node["type"] for node in document.nodes(value)]


SAID = {
    "list": {"statements": [{"text": "Contract ends in May."}, {"text": "Backups fail."}]},
    "headings": {
        "statements": [
            {"group": "Legal", "text": "Contract ends in May."},
            {"group": "Systems", "text": "Backups fail."},
            {"group": "legal", "text": "Notice is due in March."},
        ]
    },
    "callouts": {
        "statements": [
            {"tone": "decision", "text": "Renew the contract."},
            {"tone": "warning", "text": "Backups fail."},
            {"tone": "shouting", "text": "Three people are away."},
        ]
    },
    "table": {
        "columns": ["Vendor", "Ends"],
        "statements": [
            {"cells": ["Acme", "May"], "text": ""},
            {"cells": ["Globex", ""], "text": ""},
        ],
    },
    "todos": {
        "statements": [
            {"text": "Send the notice by March.", "done": False},
            {"text": "Call the vendor.", "done": True},
        ]
    },
    "columns": {
        "statements": [
            {"group": "For", "text": "It is cheaper."},
            {"group": "Against", "text": "It is slower."},
        ]
    },
    "numbers": {
        "statements": [
            {"value": "42", "text": "open tickets"},
            {"value": "€ 3k", "text": "spent in May"},
        ]
    },
}
WRITTEN = {
    "list": "- Contract ends in May.\n- Backups fail.",
    "headings": (
        "### Legal\n\n- Contract ends in May.\n- Notice is due in March.\n\n"
        "### Systems\n\n- Backups fail."
    ),
    "callouts": (
        ":::callout tone=decision\nRenew the contract.\n:::\n\n"
        ":::callout tone=warning\nBackups fail.\n:::\n\n"
        ":::callout\nThree people are away.\n:::"
    ),
    "table": "| Vendor | Ends |\n|---|---|\n| Acme | May |\n| Globex |   |",
    "todos": "- [ ] Send the notice by March.\n- [x] Call the vendor.",
    "columns": (
        "::::columns\n:::column\n### For\n\n- It is cheaper.\n:::\n"
        ":::column\n### Against\n\n- It is slower.\n:::\n::::"
    ),
    "numbers": (
        "::::columns\n:::column\n## 42\n\nopen tickets\n:::\n"
        ":::column\n## € 3k\n\nspent in May\n:::\n::::"
    ),
}


@pytest.mark.parametrize("shape", shapes.SHAPES)
def test_each_shape_is_made_of_the_blocks_of_a_page(shape: str) -> None:
    fixed = answer(shape, SAID[shape])
    chosen = answer("auto", {"shape": shape, **SAID[shape]})

    assert fixed.shape == chosen.shape == shape
    assert fixed.digest() == chosen.digest()
    assert markdown(fixed.blocks()) == markdown(chosen.blocks()) == WRITTEN[shape]
    # One citation per statement, whatever holds it.
    assert kinds(fixed.blocks()).count("memoryCitation") == len(SAID[shape]["statements"])


@pytest.mark.parametrize(
    ("choice", "said", "shape"),
    [
        ("auto", {"shape": "iframe", **SAID["list"]}, "list"),
        ("auto", {"shape": ["table"], **SAID["list"]}, "list"),
        ("auto", SAID["list"], "list"),
        ("table", {**SAID["table"], "columns": ["Vendor"]}, "list"),
        ("table", {**SAID["table"], "columns": ["Vendor", "Ends", "Owner"]}, "list"),
        ("table", {"columns": ["Vendor", "Ends"], **SAID["list"]}, "list"),
        ("headings", {"statements": SAID["headings"]["statements"][:1]}, "list"),
        ("numbers", {"statements": [{"value": "many", "text": "open tickets"}]}, "list"),
        (
            "columns",
            {"statements": [{"group": str(n), "text": f"Point {n}."} for n in range(4)]},
            "headings",
        ),
        # The rule's shape wins over the one the model names.
        ("todos", {"shape": "table", **SAID["todos"]}, "todos"),
    ],
)
def test_a_shape_the_statements_do_not_fill_gives_way(choice: str, said: dict, shape: str) -> None:
    given = answer(choice, said)
    assert given.shape == shape
    assert len(given.statements) == len(said["statements"])


def test_what_a_model_writes_stays_text() -> None:
    hostile = "[x](javascript:alert(1)) ![](http://e.vil/p) :::embed <script> **b**"
    entry = {
        "text": hostile,
        "group": hostile[:40],
        "cells": [hostile, {"type": "image"}],
        "value": hostile,
        "tone": {"type": "embed"},
        "done": "yes",
        "type": "image",
        "attrs": {"url": "http://e.vil"},
    }
    allowed = {
        "blockContainer",
        "heading",
        "bulletListItem",
        "callout",
        "table",
        "tableRow",
        "tableHeader",
        "tableCell",
        "tableParagraph",
        "checkListItem",
        "columnList",
        "column",
        "paragraph",
        "text",
        "memoryCitation",
    }
    for shape in shapes.SHAPES:
        said = {
            "columns": [hostile[:40], "Second"],
            "statements": [entry, {**entry, "text": "Other.", "group": "B", "cells": ["c", "d"]}],
        }
        blocks = answer(shape, said).blocks()
        assert set(kinds(blocks)) <= allowed, shape
        assert not any(node.get("marks") for node in document.nodes(blocks)), shape
        assert "e.vil" not in json.dumps([node.get("attrs") for node in document.nodes(blocks)])


@pytest.mark.parametrize(
    ("count", "rows"),
    [(2, [2]), (3, [3]), (4, [2, 2]), (5, [3, 2]), (7, [3, 2, 2]), (8, [3, 3, 2])],
)
def test_figures_fill_rows_of_two_or_three(count: int, rows: list[int]) -> None:
    said = {"statements": [{"value": str(n), "text": f"thing {n}"} for n in range(count)]}
    assert [len(row["content"]) for row in answer("numbers", said).blocks()] == rows


def test_one_figure_needs_no_columns() -> None:
    blocks = answer("numbers", {"statements": [{"value": "42", "text": "tickets"}]}).blocks()
    assert markdown(blocks) == "## 42\n\ntickets"


def test_repeated_statements_become_one_with_every_citation() -> None:
    merged = shapes.merge_repeated(
        [
            shapes.Statement("Backups fail.", [SOURCE]),
            shapes.Statement("backups  fail", [OTHER, SOURCE]),
            shapes.Statement("tickets", [SOURCE], value="1"),
            shapes.Statement("tickets", [SOURCE], value="2"),
        ]
    )
    assert [statement.plain for statement in merged] == ["Backups fail.", "1 tickets", "2 tickets"]
    assert merged[0].sources == [SOURCE, OTHER]


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ({"text": "Late", "group": "Legal"}, {"text": "Late", "group": "Systems"}),
        ({"text": "", "cells": ("Acme", "", "42")}, {"text": "", "cells": ("Acme", "42", "")}),
        ({"text": "tickets", "value": "1"}, {"text": "1 tickets"}),
        ({"text": "Call them", "done": True}, {"text": "Call them"}),
        ({"text": "Late", "tone": "warning"}, {"text": "Late", "tone": "note"}),
    ],
)
def test_the_same_words_in_another_place_keep_their_own_citations(
    first: dict, second: dict
) -> None:
    one, two = (
        shapes.Statement(sources=[SOURCE], **first),
        shapes.Statement(sources=[OTHER], **second),
    )
    again = shapes.Statement(sources=[OTHER], **first)

    assert shapes.merge_repeated([one, two]) == [one, two]
    [both] = shapes.merge_repeated([one, again])
    assert both.sources == [SOURCE, OTHER]


def test_statements_that_give_way_to_a_list_are_repeated_once() -> None:
    statements = [
        shapes.Statement("Late", [SOURCE], group="Legal"),
        shapes.Statement("late.", [OTHER]),
    ]
    answer = shapes.arrange("headings", {}, shapes.merge_repeated(statements))
    assert answer.shape == "list"
    assert answer.pairs == [("Late", [SOURCE, OTHER])]


def test_a_list_keeps_the_identity_it_had_before_shapes() -> None:
    pairs = [("Backups fail.", [SOURCE])]
    assert shapes.listed(pairs).digest() == living.content_hash(pairs, "ready")


def test_only_the_fields_of_a_fixed_shape_are_asked_for() -> None:
    def fields(choice: str) -> set[str]:
        items = shapes.schema(choice)["properties"]["statements"]["items"]
        assert items["required"] == list(items["properties"])
        return set(items["properties"]) - {"text", "source_ids"}

    assert fields("list") == set()
    assert fields("table") == {"cells"}
    assert fields("auto") == {"group", "tone", "cells", "done", "value"}
    assert "shape" not in shapes.schema("table")["properties"]
    assert shapes.schema("auto")["properties"]["shape"]["enum"] == list(shapes.SHAPES)


# --- Through a run ------------------------------------------------------------------


def said(shape: str):
    """A reply of the model in ``shape``, every statement citing the first source."""

    def reply(body: dict) -> dict:
        cited = FakeModel.source_ids(body)[:1]
        statements = [{**entry, "source_ids": cited} for entry in SAID[shape]["statements"]]
        return {"shape": shape, **SAID[shape], "statements": statements}

    return reply


async def test_a_block_takes_the_shape_the_model_chose_then_the_one_a_person_fixed(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.editor, world.general, "Vendors")
    source = await note(db, world.editor, world.general, "Contract", f"{INSTRUCTION}: contract")
    model.replies.append(said("table"))
    rule = await add_block(world.editor, page)
    assert rule["action"]["shape"] == "auto"
    await run_due()

    [block] = living_blocks((await content(world.editor, page))["content"])
    assert kinds(json.loads(block["body"])).count("tableRow") == 3
    assert citations(json.loads(block["body"])) == {str(source.id)}
    assert json.loads(block["sources"]) == [str(source.id)]
    assert "Choose in shape" in model.prompts[-1]

    model.replies.append(said("todos"))
    changed = await world.editor.client.patch(
        f"/automation-rules/{rule['id']}", json={"action": {**rule["action"], "shape": "todos"}}
    )
    assert changed.status_code == 200, changed.text
    await world.editor.client.post(f"/automation-rules/{rule['id']}/run")
    await run_due()

    [block] = living_blocks((await content(world.editor, page))["content"])
    body = kinds(json.loads(block["body"]))
    assert body.count("checkListItem") == 2
    assert "table" not in body
    [listed] = (await world.editor.client.get(f"/pages/{page['id']}/living-blocks")).json()
    assert listed["shape"] == "todos"


@pytest.mark.parametrize(
    ("meanwhile", "asked_for"),
    [
        ({"instruction": "late vendors", "max_statements": 3}, {"shape": "table"}),
        ({"shape": "table", "max_statements": 3}, {"instruction": "late vendors"}),
    ],
)
async def test_changing_a_part_of_a_block_keeps_what_someone_else_changes_meanwhile(
    world: World, model: FakeModel, meanwhile: dict, asked_for: dict
) -> None:
    await only_defaults(world.acme)
    page = await create(world.editor, world.general, "Vendors")
    rule = await add_block(world.editor, page)
    address = f"/automation-rules/{rule['id']}"

    # Another person's change is on its way when this one is asked for.
    async with SessionLocal() as session:
        stored = await session.get_one(AutomationRule, uuid.UUID(rule["id"]), with_for_update=True)
        stored.action = {**stored.action, **meanwhile}
        await session.flush()
        asked = asyncio.create_task(
            world.editor.client.patch(address, json={"living_block": asked_for})
        )
        await wait_for_waiters(1)
        await session.commit()
    changed = await asyncio.wait_for(asked, timeout=20)

    assert changed.status_code == 200, changed.text
    action = (await world.editor.client.get(address)).json()["action"]
    assert action == {**rule["action"], **meanwhile, **asked_for}


async def test_only_the_block_of_a_living_rule_is_changed_in_part(
    world: World, model: FakeModel
) -> None:
    await only_defaults(world.acme)
    page = await create(world.editor, world.general, "Vendors", level_rank=0)
    rule = await add_block(world.editor, page)
    block = f"/automation-rules/{rule['id']}"
    other = await create_rule(
        world.owner,
        world.acme,
        name="Summaries",
        trigger={"type": "manual"},
        action={"type": "summarise"},
    )
    table = {"living_block": {"shape": "table"}}

    assert (await world.viewer.client.patch(block, json=table)).status_code == 403
    for refused in (
        {"living_block": {"shape": "iframe"}},
        {"living_block": {"page_id": page["id"]}},
        {"living_block": {"instruction": None}},
        {**table, "action": rule["action"]},
    ):
        assert (await world.editor.client.patch(block, json=refused)).status_code == 422
    wrong = await world.owner.client.patch(f"/automation-rules/{other['id']}", json=table)
    assert wrong.status_code == 422
    assert wrong.json()["code"] == "automation_rule.living_block_changes"


async def test_a_shape_that_does_not_exist_is_refused(world: World) -> None:
    page = await create(world.editor, world.general, "Vendors")
    response = await world.editor.client.post(
        f"/pages/{page['id']}/living-blocks", json={"instruction": INSTRUCTION, "shape": "iframe"}
    )
    assert response.status_code == 422


async def test_a_block_from_before_shapes_keeps_its_text_and_leaves_the_choice_to_its_refresh(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.editor, world.general, "Vendors")
    await note(db, world.editor, world.general, "Contract", f"{INSTRUCTION}: contract")
    rule = await add_block(world.editor, page)
    await run_due()
    async with SessionLocal() as session:
        stored = await session.get_one(AutomationRule, uuid.UUID(rule["id"]))
        stored.action = {key: value for key, value in stored.action.items() if key != "shape"}
        await session.commit()

    [listed] = (await world.editor.client.get(f"/pages/{page['id']}/living-blocks")).json()
    assert listed["shape"] == "auto"
    # The same answer again is the same list: nothing is written.
    await world.editor.client.post(f"/automation-rules/{rule['id']}/run")
    await run_due()
    assert (await runs_of(rule["id"]))[-1].skipped == {"unchanged": 1}

    model.replies.append(said("headings"))
    await world.editor.client.post(f"/automation-rules/{rule['id']}/run")
    await run_due()
    [block] = living_blocks((await content(world.editor, page))["content"])
    assert kinds(json.loads(block["body"])).count("heading") == 2


async def test_a_statement_without_a_known_source_is_dropped_in_any_shape(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.editor, world.general, "Vendors")
    known = await note(db, world.editor, world.general, "Contract", f"{INSTRUCTION}: contract")
    model.replies.append(
        {
            "columns": ["Vendor", "Ends"],
            "statements": [
                {"cells": ["Acme", "May"], "text": "", "source_ids": [str(known.id)]},
                {"cells": ["Leaked", "June"], "text": "", "source_ids": [str(uuid.uuid4())]},
                {"cells": ["Uncited", "July"], "text": "", "source_ids": []},
            ],
        }
    )
    rule = await add_block(world.editor, page, shape="table")
    await run_due()

    [block] = living_blocks((await content(world.editor, page))["content"])
    assert "Acme" in block["body"]
    assert "Leaked" not in block["body"]
    assert "Uncited" not in block["body"]
    assert (await runs_of(rule["id"]))[-1].skipped == {"rejected_output": 2}


async def test_a_dry_run_shows_the_statements_of_a_table_as_text(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.editor, world.general, "Vendors")
    await note(db, world.editor, world.general, "Contract", f"{INSTRUCTION}: contract")
    rule = await add_block(world.editor, page, shape="table")
    model.replies.append(said("table"))
    tried = await world.editor.client.post(f"/automation-rules/{rule['id']}/dry-run", json={})
    assert tried.status_code == 200, tried.text
    assert [s["text"] for s in tried.json()["statements"]] == ["Acme · May", "Globex"]


def move_into_a_column(doc) -> bool:
    """Leaves the page with two columns, its living block in the first."""
    block = document.living_block_elements(doc)[0].parent
    node, group = document.node_json(block), block.parent
    with doc.transaction():
        del group.children[:]
        beside = living.message_blocks("Beside")
        document.append_nodes(group, [shapes._side_by_side([[node], beside])])
    return True


async def test_columns_in_a_column_of_the_page_are_written_one_after_the_other(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.editor, world.general, "Vendors")
    await note(db, world.editor, world.general, "Contract", f"{INSTRUCTION}: contract")
    model.replies.append(said("columns"))
    await add_block(world.editor, page, shape="columns")
    assert await living._write(uuid.UUID(page["id"]), move_into_a_column) is True
    await run_due()

    [block] = living_blocks((await content(world.editor, page))["content"])
    body = kinds(json.loads(block["body"]))
    assert "columnList" not in body
    assert body.count("heading") == body.count("bulletListItem") == 2


def move_out_of_the_column(doc) -> bool:
    """Leaves the page with its living block alone, outside any column."""
    block = document.living_block_elements(doc)[0].parent
    node, group = document.node_json(block), block.parent.parent.parent
    with doc.transaction():
        del group.children[:]
        document.append_nodes(group, [node])
    return True


async def test_the_same_answer_is_laid_out_again_when_its_block_changes_place(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.editor, world.general, "Vendors")
    await note(db, world.editor, world.general, "Contract", f"{INSTRUCTION}: contract")
    model.replies.append(said("columns"))
    rule = await add_block(world.editor, page, shape="columns")
    await run_due()

    async def tried() -> dict[str, int]:
        model.replies.append(said("columns"))
        response = await world.editor.client.post(
            f"/automation-rules/{rule['id']}/dry-run", json={}
        )
        assert response.status_code == 200, response.text
        return response.json()["skipped"]

    async def refreshed() -> list[str]:
        model.replies.append(said("columns"))
        await world.editor.client.post(f"/automation-rules/{rule['id']}/run")
        await run_due()
        [block] = living_blocks((await content(world.editor, page))["content"])
        return kinds(json.loads(block["body"]))

    assert "unchanged" in await tried()
    for move, columns in ((move_into_a_column, 0), (move_out_of_the_column, 2)):
        assert await living._write(uuid.UUID(page["id"]), move) is True
        assert "unchanged" not in await tried()
        body = await refreshed()
        assert body.count("column") == columns
        assert body.count("bulletListItem") == 2
        assert "unchanged" in await tried()


async def test_a_block_stacked_before_layouts_were_told_is_laid_out_again_outside_its_column(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.editor, world.general, "Vendors")
    await note(db, world.editor, world.general, "Contract", f"{INSTRUCTION}: contract")
    rule = await add_block(world.editor, page, shape="columns")
    assert await living._write(uuid.UUID(page["id"]), move_into_a_column) is True
    model.replies.append(said("columns"))
    await run_due()
    binding = select(AutomationPageBlock.content_hash).where(
        AutomationPageBlock.rule_id == uuid.UUID(rule["id"])
    )
    async with SessionLocal() as session:
        plain = await session.scalar(binding)

    def as_before_then_out(doc) -> bool:
        document.living_block_elements(doc)[0].attributes["contentHash"] = plain
        return move_out_of_the_column(doc)

    assert await living._write(uuid.UUID(page["id"]), as_before_then_out) is True
    for _ in range(2):
        model.replies.append(said("columns"))
        await world.editor.client.post(f"/automation-rules/{rule['id']}/run")
        await run_due()
    [block] = living_blocks((await content(world.editor, page))["content"])
    assert kinds(json.loads(block["body"])).count("column") == 2
    # Once: the second refresh finds it as it left it.
    *_, before, latest = await runs_of(rule["id"])
    assert "unchanged" in latest.skipped
    assert "unchanged" not in before.skipped


async def test_detaching_columns_moved_into_a_column_leaves_no_columns_in_it(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.editor, world.general, "Vendors")
    await note(db, world.editor, world.general, "Contract", f"{INSTRUCTION}: contract")
    model.replies.append(said("columns"))
    rule = await add_block(world.editor, page, shape="columns")
    await run_due()

    assert await living._write(uuid.UUID(page["id"]), move_into_a_column) is True
    assert await living.detach_block(uuid.UUID(page["id"]), uuid.UUID(rule["id"]))
    stored = (await content(world.editor, page))["content"]
    [columns] = [node for node in document.nodes(stored) if node["type"] == "columnList"]
    assert [node["type"] for node in columns["content"][0]["content"]] == ["blockContainer"] * 4
