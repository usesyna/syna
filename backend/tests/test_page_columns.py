"""Pages laid out in columns: every server-side reader of a page sees the blocks inside
columns exactly as at the top level, in reading order (the first column top to bottom,
then the next). Layout in ``syna.pages.document`` ("Columns")."""

import json
import uuid

import pytest
from httpx import AsyncClient
from pycrdt import XmlFragment
from sqlalchemy.ext.asyncio import AsyncSession

from syna.automations import living
from syna.comments.targets import anchors
from syna.mcp import content as mcp_content
from syna.pages import document
from syna.pages.markdown import page_content_to_markdown
from syna.sharing import content as sharing

from .automation_support import FakeModel, install_model, only_defaults, run_due
from .conftest import Api, World
from .database_support import create_database, create_row
from .test_database_view_block import view_block
from .test_page_memory import mirror_of
from .test_whiteboards import create as create_board
from .test_whiteboards import label, put_scene
from .test_whiteboards_embedding import board, embed, page, paragraph, store

STYLE = {"backgroundColor": "default", "textColor": "default", "textAlignment": "left"}


# --- Building documents -----------------------------------------------------


def block(content: dict) -> dict:
    return {"type": "blockContainer", "attrs": {"id": str(uuid.uuid4())}, "content": [content]}


def text_block(kind: str, *inline: dict | str, **attrs) -> dict:
    nodes = [{"type": "text", "text": part} if isinstance(part, str) else part for part in inline]
    return block({"type": kind, "attrs": {**STYLE, **attrs}, "content": nodes})


def columns(*blocks_of_each: list[dict], widths: list[float] | None = None) -> dict:
    """A column list as the editor writes it: ``columnList`` > ``column`` {width} > blocks."""
    widths = widths or [1] * len(blocks_of_each)
    return {
        "type": "columnList",
        "attrs": {"id": str(uuid.uuid4())},
        "content": [
            {
                "type": "column",
                "attrs": {"id": str(uuid.uuid4()), "width": width},
                "content": list(blocks),
            }
            for width, blocks in zip(widths, blocks_of_each, strict=True)
        ],
    }


def doc_of(*blocks: dict) -> dict:
    return {"type": "doc", "content": [{"type": "blockGroup", "content": list(blocks)}]}


def loaded(*blocks: dict):
    doc = document.load(None)
    document.replace_content(doc, doc_of(*blocks))
    return doc


def cite(item_id: str) -> dict:
    return {"type": document.MEMORY_CITATION, "attrs": {"itemId": item_id}}


def mention(page_id: str) -> dict:
    return {"type": document.PAGE_MENTION, "attrs": {"pageId": page_id}}


def living_block(rule_id: str, *generated: dict, state: str = "ready") -> dict:
    return {
        "type": "blockContainer",
        "attrs": {"id": str(uuid.uuid4())},
        "content": [
            {
                "type": "livingBlock",
                "attrs": {
                    "ruleId": rule_id,
                    "updatedAt": "2026-11-17T10:00:00+00:00",
                    "sources": "[]",
                    "status": state,
                    "state": state,
                    "contentHash": "abc",
                },
            },
            {"type": "blockGroup", "content": list(generated)},
        ],
    }


def find(snapshot: object, node_type: str) -> list[dict]:
    found, pending = [], [snapshot]
    while pending:
        node = pending.pop()
        if isinstance(node, list):
            pending.extend(reversed(node))
        elif isinstance(node, dict):
            if node.get("type") == node_type:
                found.append(node)
            pending.append(node.get("content") or [])
    return found


def column_texts(snapshot: dict) -> list[list[str]]:
    """The text of the blocks of each column of the first column list."""
    [column_list, *_] = find(snapshot, "columnList")
    return [
        [
            "".join(part.get("text", "") for part in container["content"][0].get("content", []))
            for container in column["content"]
        ]
        for column in column_list["content"]
    ]


# --- The stored text and the JSON snapshot ------------------------------------


def test_the_text_reads_the_columns_in_reading_order() -> None:
    doc = loaded(
        paragraph("Above"),
        columns(
            [paragraph("Left one"), paragraph("Left two"), embed(str(uuid.uuid4()))],
            [paragraph("Right one")],
            widths=[1.4, 0.6],
        ),
        paragraph("Below"),
    )
    text, snapshot = document.derive(doc)

    assert text == "Above\nLeft one\nLeft two\nRight one\nBelow"
    assert snapshot is not None
    [column_list] = find(snapshot, "columnList")
    assert [column["attrs"]["width"] for column in column_list["content"]] == [1.4, 0.6]
    assert column_texts(snapshot) == [["Left one", "Left two", ""], ["Right one"]]


def test_references_and_comment_anchors_inside_columns_are_found() -> None:
    item, other, database = (str(uuid.uuid4()) for _ in range(3))
    first, second = str(uuid.uuid4()), str(uuid.uuid4())
    thread = str(uuid.uuid4())
    anchored = {
        "type": "text",
        "text": "Due Friday",
        "marks": [{"type": "commentAnchor", "attrs": {"threadId": thread}}],
    }
    _, snapshot = document.derive(
        loaded(
            embed(first),
            columns(
                [text_block("paragraph", "See ", cite(item)), embed(second)],
                [text_block("paragraph", anchored, mention(other)), view_block(database)],
            ),
        )
    )

    assert document.references(snapshot) == (
        {uuid.UUID(item)},
        {uuid.UUID(other), uuid.UUID(database)},
    )
    assert document.embedded_whiteboards(snapshot) == [uuid.UUID(first), uuid.UUID(second)]
    assert anchors(snapshot) == {thread}
    assert (
        sharing.embedded_whiteboards(snapshot),
        sharing.embedded_databases(snapshot),
    ) == (2, 1)


# --- Markdown (exports and the agent server) ------------------------------------


def test_markdown_writes_one_column_after_the_other_in_reading_order() -> None:
    _, snapshot = document.derive(
        loaded(
            paragraph("Above"),
            columns(
                [
                    text_block("numberedListItem", "First"),
                    text_block("numberedListItem", "Second"),
                ],
                [text_block("numberedListItem", "Again first"), paragraph("Right")],
                [text_block("heading", "Third", level=2)],
            ),
            paragraph("Below"),
        )
    )

    assert page_content_to_markdown(snapshot) == (
        "Above\n\n1. First\n2. Second\n\n1. Again first\n\nRight\n\n## Third\n\nBelow\n"
    )


def test_agents_read_columns_as_directives_with_embedded_blocks_as_links() -> None:
    board_id, database = str(uuid.uuid4()), str(uuid.uuid4())
    _, snapshot = document.derive(
        loaded(columns([paragraph("Left"), embed(board_id)], [view_block(database)]))
    )
    markdown = mcp_content.to_markdown(
        snapshot, {}, {uuid.UUID(database): "Customers"}, {uuid.UUID(board_id): None}
    )

    assert markdown == (
        "::::columns\n"
        f":::column\nLeft\n\n[restricted](syna://whiteboard/{board_id})\n:::\n"
        f":::column\n[Customers](syna://database/{database})\n:::\n"
        "::::\n"
    )


def test_appending_goes_after_the_columns_and_replacing_replaces_them() -> None:
    doc = loaded(paragraph("Above"), columns([paragraph("Left")], [paragraph("Right")]))
    document.append_content(doc, mcp_content.from_markdown("Appended"))

    _, snapshot = document.derive(doc)
    [group] = snapshot["content"]
    assert [node["type"] for node in group["content"]] == [
        "blockContainer",
        "columnList",
        "blockContainer",
    ]
    assert column_texts(snapshot) == [["Left"], ["Right"]]
    assert document.plain_text(doc) == "Above\nLeft\nRight\nAppended"

    document.replace_content(doc, mcp_content.from_markdown("Only this"))
    _, snapshot = document.derive(doc)
    assert find(snapshot, "columnList") == []
    assert document.plain_text(doc) == "Only this"


# --- Living blocks ----------------------------------------------------------------


def test_living_blocks_inside_columns_are_found_blanked_and_left_out_of_what_people_wrote() -> None:
    rule = str(uuid.uuid4())
    doc = loaded(
        paragraph("Above"),
        columns(
            [paragraph("Left")],
            [living_block(rule, paragraph("Generated secret")), paragraph("Right")],
        ),
    )

    assert living.find_block(doc, uuid.UUID(rule)) is not None
    assert [block.attributes["ruleId"] for block in document.living_block_elements(doc)] == [rule]
    written = living.strip_living(document.to_json(doc))
    assert "Generated secret" not in json.dumps(written)
    assert "Right" in json.dumps(written)

    # What people wrote is the same whatever the rule generates.
    before = living.human_hash(document.to_json(doc))
    assert document.blank_living_blocks(doc) is True
    assert living.human_hash(document.to_json(doc)) == before
    text, snapshot = document.derive(doc)
    assert "Generated secret" not in text
    assert text == f"Above\nLeft\n{document.LIVING_PLACEHOLDER}\nRight"
    [block] = find(snapshot, "livingBlock")
    assert (block["attrs"]["state"], block["attrs"]["sources"]) == ("pending", "[]")
    # The block is still in its column.
    assert column_texts(snapshot)[1][1] == "Right"


def test_a_living_block_is_placed_and_detached_inside_the_column_of_its_place() -> None:
    target = paragraph("Left one")
    doc = loaded(columns([target, paragraph("Left two")], [paragraph("Right")]))
    fragment = doc.get(document.FRAGMENT, type=XmlFragment)
    rule = uuid.uuid4()

    living._insert(doc, rule, target["attrs"]["id"], at_start=False)

    _, snapshot = document.derive(doc)
    [column_list] = find(snapshot, "columnList")
    left = column_list["content"][0]["content"]
    assert [container["content"][0]["type"] for container in left] == [
        "paragraph",
        "livingBlock",
        "paragraph",
    ]
    assert len(find(snapshot, "blockGroup")) == 2  # the page's and the living block's
    assert living._find_container(fragment, target["attrs"]["id"]) is not None

    assert living._detach(doc, rule) is True
    _, snapshot = document.derive(doc)
    assert find(snapshot, "livingBlock") == []
    assert column_texts(snapshot) == [
        ["Left one", "This block is being prepared.", "Left two"],
        ["Right"],
    ]


# --- Public links -------------------------------------------------------------------


def test_the_public_sanitiser_keeps_columns_and_removes_what_it_removes_at_the_top() -> None:
    board_id, database, item, rule = (str(uuid.uuid4()) for _ in range(4))
    _, snapshot = document.derive(
        loaded(
            columns(
                [paragraph("Left by hand"), embed(board_id), view_block(database)],
                [
                    text_block("paragraph", "Right by hand ", cite(item)),
                    living_block(rule, paragraph("Generated secret")),
                ],
                [embed(board_id)],
                widths=[1.5, 1, 0.5],
            )
        )
    )

    public = sharing.sanitize(
        snapshot, attachment_path=str, pages=set(), attachments=set(), names={}
    )

    body = json.dumps(public)
    for hidden in (board_id, database, item, rule, "whiteboard", "databaseView", "livingBlock"):
        assert hidden not in body
    assert "Generated secret" not in body
    # A column left with nothing is dropped, like the container of an embedded block.
    [column_list] = find(public, "columnList")
    assert [column["attrs"]["width"] for column in column_list["content"]] == [1.5, 1]
    assert column_texts(public) == [["Left by hand"], ["Right by hand "]]
    assert find(public, "citationPlaceholder") == []


def test_the_public_sanitiser_drops_a_column_list_left_empty_and_odd_widths() -> None:
    _, snapshot = document.derive(
        loaded(
            paragraph("Kept"),
            columns([embed(str(uuid.uuid4()))], [view_block(str(uuid.uuid4()))]),
            columns([paragraph("A")], [paragraph("B")], widths=["1;color:red", -2]),  # type: ignore[list-item]
        )
    )

    public = sharing.sanitize(
        snapshot, attachment_path=str, pages=set(), attachments=set(), names={}
    )

    [column_list] = find(public, "columnList")
    assert [column.get("attrs", {}).get("width") for column in column_list["content"]] == [
        None,
        None,
    ]
    assert column_texts(public) == [["A"], ["B"]]
    assert "red" not in json.dumps(public)


def test_a_column_left_with_only_emptied_blocks_is_dropped_from_a_public_page() -> None:
    """A block of a type the public may not receive keeps an empty container; in a column
    that container alone would hold an empty column open."""
    _, snapshot = document.derive(
        loaded(
            columns(
                [paragraph("Kept")],
                [block({"type": "iframe", "attrs": {"src": "https://evil.example.com"}})],
                [paragraph("Also kept")],
            )
        )
    )

    public = sharing.sanitize(
        snapshot, attachment_path=str, pages=set(), attachments=set(), names={}
    )

    assert column_texts(public) == [["Kept"], ["Also kept"]]
    assert "evil" not in json.dumps(public)


async def test_a_public_link_serves_columns_without_anything_embedded_or_generated(
    world: World, anonymous: AsyncClient
) -> None:
    """The leak this guards against: a whiteboard, a database or generated text that
    survives in a public page because it sat inside a column."""
    from .test_sharing import allow, publish, read

    await allow(world)
    root = await page(world.owner, world.general, "Handbook", level_rank=0)
    sketch = await board(world.owner, world.general, "Napkin plan", level_rank=0)
    payroll = await create_database(world.owner, world.general, "Payroll", level_rank=0)
    await create_row(world.owner, payroll, "Salary of Ada")
    item_id, rule_id = str(uuid.uuid4()), str(uuid.uuid4())
    await store(
        root["id"],
        paragraph("Written above"),
        columns(
            [paragraph("Left by hand"), embed(sketch["id"])],
            [
                text_block("paragraph", "Right by hand ", cite(item_id)),
                view_block(payroll["id"]),
                living_block(rule_id, paragraph("Generated by a rule")),
            ],
            [embed(sketch["id"])],
            widths=[1.2, 1, 0.8],
        ),
    )

    shown = await world.owner.client.post(f"/pages/{root['id']}/public-link/preview", json={})
    assert shown.status_code == 200, shown.text
    counts = shown.json()
    assert (
        counts["embedded_whiteboards"],
        counts["embedded_databases"],
        counts["living_blocks"],
        counts["citations"],
    ) == (2, 1, 1, 0)
    token = (await publish(world.owner, root["id"]))["link"]["token"]
    served = await read(anonymous, token)
    assert served.status_code == 200, served.text

    body = json.dumps(served.json())
    for hidden in (
        sketch["id"],
        payroll["id"],
        item_id,
        rule_id,
        "whiteboard",
        "databaseView",
        "livingBlock",
        "citationPlaceholder",
        "Napkin plan",
        "Payroll",
        "Salary of Ada",
        "Generated by a rule",
    ):
        assert hidden not in body, hidden
    content = served.json()["content"]
    [column_list] = find(content, "columnList")
    assert [column["attrs"]["width"] for column in column_list["content"]] == [1.2, 1]
    assert column_texts(content) == [["Left by hand"], ["Right by hand "]]


# --- Memory mirror, references and backlinks ----------------------------------------


async def test_the_mirror_and_the_references_see_inside_columns(
    world: World, db: AsyncSession
) -> None:
    host = await page(world.owner, world.general, "Host", level_rank=0)
    target = await page(world.owner, world.general, "Target", level_rank=0)
    sketch = await board(world.owner, world.general, "Napkin plan", level_rank=0)
    customers = await create_database(world.owner, world.general, "Customers", level_rank=0)
    item = (
        await world.owner.client.post(
            "/memory/items",
            json={"project_id": world.general, "title": "Note", "body": "x", "level_rank": 0},
        )
    ).json()
    await store(
        host["id"],
        paragraph("Intro"),
        columns(
            [text_block("paragraph", "Left cites ", cite(item["id"])), embed(sketch["id"])],
            [text_block("paragraph", "Right links ", mention(target["id"]))],
            [view_block(customers["id"])],
        ),
    )

    mirror = await mirror_of(db, host["id"])
    assert mirror is not None
    assert mirror.body == "Intro\nLeft cites \nRight links "
    references = (await world.owner.client.get(f"/pages/{host['id']}/references")).json()
    assert [c["item_id"] for c in references["citations"]] == [item["id"]]
    assert {m["page_id"] for m in references["mentions"]} == {target["id"], customers["id"]}
    assert [w["whiteboard_id"] for w in references["whiteboards"]] == [sketch["id"]]
    for linked in (target["id"], customers["id"]):
        backlinks = (await world.owner.client.get(f"/pages/{linked}/backlinks")).json()
        assert [p["title"] for p in backlinks] == ["Host"]


# --- Revisions -----------------------------------------------------------------------


async def test_revisions_keep_and_restore_columns(world: World) -> None:
    host = await page(world.editor, world.general, "Spec")
    await store(
        host["id"],
        paragraph("Above"),
        columns([paragraph("Left")], [paragraph("Right")], widths=[1.4, 0.6]),
    )
    url = f"/pages/{host['id']}/revisions"
    saved = await world.editor.client.post(url, json={"label": "Two columns"})
    assert saved.status_code == 201, saved.text
    await store(host["id"], paragraph("Flat now"))

    detail = (await world.editor.client.get(f"{url}/{saved.json()['id']}")).json()
    assert detail["text"] == "Above\nLeft\nRight"
    assert column_texts(detail["content"]) == [["Left"], ["Right"]]
    restored = await world.editor.client.post(f"{url}/{saved.json()['id']}/restore")
    assert restored.status_code == 201, restored.text

    content = (await world.editor.client.get(f"/pages/{host['id']}/content")).json()
    assert content["text"] == "Above\nLeft\nRight"
    [column_list] = find(content["content"], "columnList")
    assert [column["attrs"]["width"] for column in column_list["content"]] == [1.4, 0.6]
    assert column_texts(content["content"]) == [["Left"], ["Right"]]


# --- Living blocks through the API ------------------------------------------------------


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> FakeModel:
    return install_model(monkeypatch)


async def test_a_living_block_placed_in_a_column_lives_and_is_blanked_there(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    from .search_support import note

    await only_defaults(world.acme)
    owner = world.owner
    host = await page(owner, world.general, "Risks")
    sketch = await create_board(owner, world.general, "Reorg-board", level_rank=20)
    assert (await put_scene(owner, sketch, [label("t1", "vendor risk: who leaves")])).status_code
    left = paragraph("vendor risk: left column")
    await store(
        host["id"],
        columns([left, embed(sketch["id"])], [paragraph("Right column")]),
    )
    source = await note(db, owner, world.general, "Supplier", "vendor risk: supplier")

    placed = await owner.client.post(
        f"/pages/{host['id']}/living-blocks",
        json={
            "instruction": "vendor risk",
            "trigger": {"type": "manual"},
            "after_block_id": left["attrs"]["id"],
        },
    )
    assert placed.status_code == 201, placed.text
    await run_due()

    content = (await owner.client.get(f"/pages/{host['id']}/content")).json()
    [column_list] = find(content["content"], "columnList")
    first_column = column_list["content"][0]["content"]
    assert [container["content"][0]["type"] for container in first_column] == [
        "paragraph",
        "livingBlock",
        "whiteboard",
    ]
    assert "Everything is on track." in content["text"]
    states = (await owner.client.get(f"/pages/{host['id']}/living-blocks")).json()
    assert [entry["content_state"] for entry in states] == ["ready"]
    # What the model received holds nothing of the whiteboard inside the column.
    sent = " ".join(model.prompts)
    assert "who leaves" not in sent
    assert "Reorg-board" not in sent

    raised = await owner.client.put(f"/memory/items/{source.id}/level", json={"level_rank": 20})
    assert raised.status_code == 200, raised.text
    content = (await world.editor.client.get(f"/pages/{host['id']}/content")).json()
    assert "on track" not in json.dumps(content)
    [block] = find(content["content"], "livingBlock")
    assert block["attrs"]["state"] == "pending"
    assert len(find(content["content"], "column")) == 2


# --- Exports and the agent server ----------------------------------------------------------


async def test_an_export_writes_the_columns_in_reading_order(world: World, tmp_path, monkeypatch):
    from syna.config import get_settings

    from .test_exports import build, download, page_file, request

    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path / "blobs")
    handbook = await page(world.owner, world.general, "Handbook", level_rank=0)
    sketch = await board(world.owner, world.general, "Sketch", level_rank=0)
    await store(
        handbook["id"],
        paragraph("Above"),
        columns([paragraph("Left"), embed(sketch["id"])], [paragraph("Right")]),
        paragraph("Below"),
    )

    archive = await download(world.owner, await build(await request(world.owner, world.acme)))

    text = page_file(archive, "general/Handbook.md")
    assert text.index("Above") < text.index("Left") < text.index("Sketch")
    assert text.index("Sketch") < text.index("Right") < text.index("Below")


async def test_agents_read_and_write_pages_laid_out_in_columns(world: World, api: Api) -> None:
    from .mcp_support import connect, ok

    host = await page(world.owner, world.general, "Host", level_rank=0)
    sketch = await board(world.owner, world.general, "Sketch", level_rank=0)
    await store(
        host["id"],
        paragraph("Above"),
        columns([paragraph("Left"), embed(sketch["id"])], [paragraph("Right")]),
    )
    _, created = await api.token(world.editor)

    async with connect(created["token"]) as client:
        read = await ok(client, "get_page", id=host["id"])
        assert read.data["markdown"] == (
            "Above\n\n::::columns\n"
            f":::column\nLeft\n\n[Sketch](syna://whiteboard/{sketch['id']})\n:::\n"
            ":::column\nRight\n:::\n::::"
        )
        # Written back as it was read, the columns stay.
        written = await ok(
            client,
            "update_page",
            id=host["id"],
            markdown=read.data["markdown"],
            base_version=read.data["page"]["version"],
        )
        content = (await world.owner.client.get(f"/pages/{host['id']}/content")).json()
        assert column_texts(content["content"]) == [["Left", ""], ["Right"]]
        assert document.embedded_whiteboards(content["content"]) == [uuid.UUID(sketch["id"])]

        appended = await ok(
            client,
            "update_page",
            id=host["id"],
            markdown="Added",
            mode="append",
            base_version=written.data["page"]["version"],
        )
        content = (await world.owner.client.get(f"/pages/{host['id']}/content")).json()
        assert content["text"] == "Above\nLeft\nRight\nAdded"
        assert column_texts(content["content"]) == [["Left", ""], ["Right"]]
        assert document.embedded_whiteboards(content["content"]) == [uuid.UUID(sketch["id"])]

        await ok(
            client,
            "update_page",
            id=host["id"],
            markdown="Replaced",
            base_version=appended.data["page"]["version"],
        )
    content = (await world.owner.client.get(f"/pages/{host['id']}/content")).json()
    assert content["text"] == "Replaced"
    assert find(content["content"], "columnList") == []
