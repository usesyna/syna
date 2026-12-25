"""What the agent server does for a call that is nearly right: a block written wrong is
reported, and the id of what a tool works on goes by any of its usual names."""

import json
import re
import time

import pytest

from syna.config import get_settings
from syna.pages.markdown import directive_problems, markdown_to_page_content

from .conftest import Api, World
from .database_support import create_database, create_row
from .mcp_support import call, connect, ok
from .test_pages import create


def test_blocks_that_read_as_written_have_no_problems() -> None:
    assert (
        directive_problems(
            ":::callout tone=warning icon=flag color=red\nCareful\n:::\n\n"
            "::::columns\n:::column width=1.4\nA\n:::\n:::column\nB\n:::\n::::\n\n"
            "::::tabs\n:::tab\nOne\n\nText\n:::\n::::\n\n"
            ":::toggle empty\n:::\n\n:::child-pages\n:::\n\n"
            "```\n:::callout {tone=x}\n```\n\nA list::: of colons, `:::callout`\n\n\\:::callout"
        )
        == []
    )


def test_options_in_braces_or_quotes_read_like_plain_ones() -> None:
    def bare(content: dict) -> str:
        return re.sub(r'"id": "[^"]*"', "", json.dumps(content))

    plain = bare(markdown_to_page_content(":::callout icon=check color=blue\nText\n:::"))
    for written in (
        ":::callout{icon=check color=blue}",
        ":::callout { icon=check color=blue }",
        """:::callout {icon="check" color='blue'}""",
        ':::callout icon="check" color=blue',
    ):
        assert bare(markdown_to_page_content(f"{written}\nText\n:::")) == plain, written
        assert directive_problems(f"{written}\nText\n:::") == []


def test_each_block_written_wrong_says_its_line_and_why() -> None:
    cases = {
        "Text\n\n:::callout tone: warning\nCareful\n:::": ("line 3", "name=value"),
        ":::callout Careful with this\n:::": ("line 1", "on the next line"),
        ":::callout\nCareful": ("line 1", "never closed"),
        ":::warning\nCareful\n:::": ("line 1", "no such block"),
        ":::callout tone=danger\nCareful\n:::": ("line 1", "tone is one of: note, decision"),
        ":::callout mood=good\nCareful\n:::": ("line 1", "no option mood"),
        "::::columns\n:::column\nAlone\n:::\n::::": ("line 1", "two or more :::column"),
        "::::tabs\nText\n::::": ("line 1", "holds only :::tab"),
    }
    for written, (line, why) in cases.items():
        problems = directive_problems(written)
        assert problems, written
        assert problems[0].startswith(line), (written, problems)
        assert why in problems[0], (written, problems)
    assert len(directive_problems(":::nothing\n\n" * 30)) == 11


async def test_a_write_says_which_blocks_do_not_show_as_meant(api: Api, world: World) -> None:
    database = await create_database(world.editor, world.general)
    _, token = await api.token(world.editor)
    wrong = ":::callout tone: warning\nCareful\n:::"
    async with connect(token["token"]) as client:
        made = await ok(
            client, "create_page", project_id=world.general, title="Plan", markdown=wrong
        )
        assert "line 1" in made.data["warnings"][0]
        assert "does not show as meant" in made.text
        page_id = made.data["page"]["id"]
        fixed = await ok(
            client,
            "update_page",
            id=page_id,
            base_version=made.data["page"]["version"],
            markdown=":::callout tone=warning\nCareful\n:::",
        )
        assert "warnings" not in fixed.data
        rows = await ok(
            client,
            "create_rows",
            database_id=database["id"],
            rows=[{"title": "Fine"}, {"title": "Not fine", "body": wrong}],
        )
        assert rows.data["warnings"][0].startswith("row 2, line 1")


async def test_the_id_of_a_page_goes_by_any_of_its_names(api: Api, world: World) -> None:
    page = await create(world.editor, world.general, "Plan")
    database = await create_database(world.editor, world.general)
    row = await create_row(world.editor, database, "First")
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        for name in ("id", "page_id"):
            read = await ok(client, "get_page", **{name: page["id"]})
            assert read.data["page"]["id"] == page["id"]
        for name in ("id", "page_id", "row_id"):
            await ok(client, "get_page", **{name: row["id"]})
            await ok(client, "get_row", **{name: row["id"]})
            await ok(client, "update_row", **{name: row["id"]}, page_layout="panel")
        for name in ("id", "page_id", "database_id"):
            await ok(client, "get_database", **{name: database["id"]})
        await ok(client, "query_database", id=database["id"])
        # Two names at once, or the name of something else, are still refused.
        both = await call(client, "get_page", id=page["id"], page_id=row["id"])
        other = await call(client, "get_page", whiteboard_id=page["id"])
        assert both.error["code"] == other.error["code"] == "request.invalid"


def test_a_long_unclosed_brace_is_read_at_once() -> None:
    start = time.perf_counter()
    markdown_to_page_content(f":::callout {{{'a' * 5000}\nText\n:::")
    markdown_to_page_content(f":::callout {{{'a ' * 5000}\nText\n:::")
    assert time.perf_counter() - start < 2


async def test_upload_file_says_the_upload_limit_of_the_instance(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "upload_max_mb", 7)
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        tools = {tool.name: tool.description for tool in (await client.list_tools()).tools}
    assert "at most 7 MB" in tools["upload_file"]
    assert "create_upload_link" in tools["upload_file"]


async def test_the_page_writing_tools_say_how_blocks_nest(api: Api, world: World) -> None:
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        tools = {tool.name: tool.description for tool in (await client.list_tools()).tools}
        assert "more colons" in client.instructions
    for name in ("create_page", "update_page"):
        assert "more colons" in tools[name]


async def test_a_callout_in_a_column_with_the_same_colons_is_not_saved_in_silence(
    api: Api, world: World
) -> None:
    page = await create(world.editor, world.general, "Plan")
    _, token = await api.token(world.editor)
    wrong = "::::columns\n:::column\n:::callout\nMind this\n:::\n:::\n:::column\nOther\n:::\n::::"
    async with connect(token["token"]) as client:
        saved = await ok(
            client, "update_page", id=page["id"], markdown=wrong, mode="append", title="Plan"
        )
        assert any("more colons" in warning for warning in saved.data["warnings"])
        assert any("::::columns needs" in warning for warning in saved.data["warnings"])
        right = wrong.replace("::::columns", ":::::columns").replace(":::column\n", "::::column\n")
        right = right.replace("Mind this\n:::\n:::\n", "Mind this\n:::\n::::\n")
        right = right.replace("Other\n:::\n::::", "Other\n::::\n:::::")
        nested = await ok(client, "update_page", id=page["id"], markdown=right, mode="append")
        assert "warnings" not in nested.data, nested.data
