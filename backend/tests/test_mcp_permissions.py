"""MCP tools never reveal what the token cannot reach: not in results, titles, counts or errors.

Every piece of content below says "falcon" and carries a code word in its title
and body. Each token is checked against every read tool: the codes it gets are
exactly the ones it may read, no other code word appears anywhere in what the
agent receives, and asking for something out of reach answers exactly like
asking for something that does not exist.
"""

import uuid
from dataclasses import dataclass

import pytest
from mcp.shared.exceptions import MCPError
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audiences import service as audiences
from syna.mcp import server  # noqa: F401
from syna.mcp.tools import TOOLS
from syna.memory import service as memory
from syna.memory.models import FactOrigin
from syna.pages import mirror

from .conftest import Api, World
from .mcp_support import Result, call, connect, ok
from .search_support import imported, note

ITEMS = ("alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "kilo")
PAGES = ("hotel", "india", "juliet", "lima")
CODES = ITEMS + PAGES
EPOCH = "2000-01-01T00:00:00+00:00"


@dataclass
class Corpus:
    ids: dict[str, uuid.UUID]


def _falcon(code: str) -> tuple[str, str]:
    return f"Falcon {code}", f"A falcon was seen near the {code} tower"


async def _page(token: str, project: str, code: str, level: int, markdown: str = "") -> uuid.UUID:
    """A page written by the owner through MCP."""
    async with connect(token) as client:
        created = await ok(
            client,
            "create_page",
            project_id=project,
            title=f"Falcon {code}",
            level_rank=level,
            markdown=markdown or f"A falcon was seen near the {code} tower",
        )
    return uuid.UUID(created.data["page"]["id"])


@pytest.fixture
async def corpus(api: Api, world: World, db: AsyncSession) -> Corpus:
    owner = world.owner
    _, created = await api.token(owner)
    token = created["token"]
    dm = await audiences.create_audience(
        db, uuid.UUID(world.acme), [world.editor.id, world.admin.id]
    )
    queue = await api.create_project(owner, world.acme, "Queue", fact_review_mode="queue")
    await db.commit()
    ids = {
        "alpha": (await note(db, owner, world.general, *_falcon("alpha"), level_rank=0)).id,
        "bravo": (await note(db, owner, world.general, *_falcon("bravo"), level_rank=10)).id,
        "charlie": (await note(db, owner, world.general, *_falcon("charlie"), level_rank=20)).id,
        "delta": (await note(db, owner, world.general, *_falcon("delta"), level_rank=30)).id,
        "echo": (await note(db, owner, world.secret, *_falcon("echo"), level_rank=0)).id,
        "foxtrot": (await imported(db, world.general, *_falcon("foxtrot"), audience_id=dm.id)).id,
        "golf": (await note(db, owner, world.other_general, *_falcon("golf"), level_rank=0)).id,
    }
    kilo = await memory.create_fact(
        db,
        None,
        body=_falcon("kilo")[1],
        title=_falcon("kilo")[0],
        project_id=uuid.UUID(queue["id"]),
        level_rank=0,
        origin=FactOrigin.AUTO,
    )
    await db.commit()
    ids["kilo"] = kilo.id
    ids["hotel"] = await _page(token, world.general, "hotel", 0)
    ids["india"] = await _page(
        token,
        world.general,
        "india",
        30,
        f"The india page cites [x](syna://memory/{ids['alpha']}).",
    )
    ids["juliet"] = await _page(token, world.secret, "juliet", 0)
    ids["lima"] = await _page(
        token,
        world.general,
        "lima",
        0,
        f"Falcon lima cites [a](syna://memory/{ids['alpha']}), [d](syna://memory/{ids['delta']}) "
        f"and links [i](syna://page/{ids['india']}) and [h](syna://page/{ids['hotel']}).",
    )
    for code in PAGES:
        await mirror.sync_page(db, ids[code])
    await db.commit()
    return Corpus(ids)


# Who reads what. The editor of Acme has clearance 10 there, is a viewer with
# clearance 30 in Other, is in the audience of the direct conversation and is
# no member of the private project.
EDITOR_ALL = {"alpha", "bravo", "golf", "hotel", "lima"}
TOKENS = {
    "full": ({}, EDITOR_ALL),
    "read_only": ({"read_only": True}, EDITOR_ALL),
    "conversations": ({"include_conversations": True}, EDITOR_ALL | {"foxtrot"}),
    "workspace": ({"workspace_id": "acme"}, EDITOR_ALL - {"golf"}),
    "project": ({"project_ids": ["general"]}, EDITOR_ALL - {"golf"}),
    "level": ({"max_level_rank": 0}, EDITOR_ALL - {"bravo"}),
}


def _codes(text: str) -> set[str]:
    words = set(text.lower().replace("*", " ").split())
    return {code for code in CODES if code in words}


def _found(result: Result, key: str) -> set[str]:
    return {_codes(entry["title"] or "").pop() for entry in result.data[key]}


def _no_leak(result: Result, visible: set[str]) -> None:
    leaked = _codes(result.dump().replace('"', " ").replace(".", " ")) - visible
    assert not leaked, (leaked, result.text)


def _same_refusal(refused: Result, nonexistent: Result) -> None:
    assert refused.error == nonexistent.error, (refused.text, nonexistent.text)
    assert refused.text == nonexistent.text


@pytest.mark.parametrize("kind", list(TOKENS))
async def test_read_tools_stay_within_the_token(
    api: Api, world: World, corpus: Corpus, kind: str
) -> None:
    fields, visible = TOKENS[kind]
    resolve = {"acme": world.acme, "general": world.general}
    fields = {
        key: [resolve[v] for v in value] if isinstance(value, list) else resolve.get(value, value)
        for key, value in fields.items()
    }
    _, created = await api.token(world.editor, **fields)
    ids = corpus.ids
    async with connect(created["token"]) as client:
        # Search: the hits, their snippets and the rendering.
        found = await ok(client, "search", query="falcon", limit=50)
        assert {_codes(hit["title"]).pop() for hit in found.data["hits"]} == visible
        _no_leak(found, visible)

        # Recent changes.
        changes = await ok(client, "recent_changes", since=EPOCH, limit=200, compact=False)
        assert _found(changes, "changes") == visible
        _no_leak(changes, visible)
        compact = await ok(client, "recent_changes", since=EPOCH, limit=200)
        title_column = compact.data["columns"].index("title")
        assert {_codes(row[title_column]).pop() for row in compact.data["changes"]} == visible
        for field in ("workspace", "project"):
            assert {tuple(place) for place in compact.data["places"][f"{field}s"]} == {
                (entry[field]["id"], entry[field]["name"]) for entry in changes.data["changes"]
            }
        _no_leak(compact, visible)

        # One memory item, and what is related to it.
        absent = str(uuid.uuid4())
        missing_item = await call(client, "get_memory_item", id=absent)
        missing_related = await call(client, "find_related", id=absent)
        for code in ITEMS:
            item = await call(client, "get_memory_item", id=str(ids[code]))
            related = await call(client, "find_related", id=str(ids[code]))
            if code in visible:
                assert not item.is_error, item.text
                assert not related.is_error, related.text
                _no_leak(item, visible)
                _no_leak(related, visible)
            else:
                _same_refusal(item, missing_item)
                _same_refusal(related, missing_related)

        # Pages: reading, listing and what they link to.
        missing_page = await call(client, "get_page", id=absent)
        for code in PAGES:
            page = await call(client, "get_page", id=str(ids[code]))
            related = await call(client, "find_related", id=str(ids[code]))
            if code in visible:
                assert not page.is_error, page.text
                _no_leak(page, visible)
                _no_leak(related, visible)
            else:
                _same_refusal(page, missing_page)
                _same_refusal(related, missing_related)
        lima = await ok(client, "get_page", id=str(ids["lima"]))
        assert str(ids["delta"]) not in lima.dump()
        assert str(ids["india"]) not in lima.dump()
        assert "[Falcon alpha]" in lima.data["markdown"]
        assert "[Falcon hotel]" in lima.data["markdown"]

        alpha = await ok(client, "find_related", id=str(ids["alpha"]))
        assert _found(alpha, "backlinks") == {"lima"}

        roots = await ok(client, "list_pages", project_id=world.general)
        assert _found(roots, "pages") == visible & {"hotel", "lima"}
        _no_leak(roots, visible)
        missing_project = await call(client, "list_pages", project_id=absent)
        hidden_project = await call(client, "list_pages", project_id=world.secret)
        _same_refusal(hidden_project, missing_project)

        # Workspaces and projects.
        projects = await ok(client, "list_projects")
        names = {(p["workspace"]["name"], p["name"]) for p in projects.data["projects"]}
        assert ("Acme", "Secret") not in names
        assert ("Acme", "General") in names
        assert (("Other", "General") in names) == ("golf" in visible)
        assert "Secret" not in projects.dump()
        workspaces = await ok(client, "list_workspaces")
        reached = {w["name"] for w in workspaces.data["workspaces"]}
        assert ("Other" in reached) == ("golf" in visible)
        if kind == "level":
            acme = next(w for w in workspaces.data["workspaces"] if w["name"] == "Acme")
            assert [level["rank"] for level in acme["levels"]] == [0]
        missing_workspace = await call(client, "list_projects", workspace_id=absent)
        if "golf" not in visible:
            other = await call(client, "list_projects", workspace_id=world.other)
            _same_refusal(other, missing_workspace)

        # Resources address the same things with the same limits.
        readable = await client.read_resource(f"syna://memory/{ids['alpha']}")
        assert "Falcon alpha" in readable.contents[0].text


async def test_resources_out_of_reach_are_not_found(api: Api, world: World, corpus: Corpus) -> None:
    _, created = await api.token(world.editor)
    async with connect(created["token"]) as client:
        templates = await client.list_resource_templates()
        assert {t.uri_template for t in templates.resource_templates} == {
            "syna://page/{id}",
            "syna://memory/{id}",
            "skill://{project_id}/{name}/{+path}",
        }
        page = await client.read_resource(f"syna://page/{corpus.ids['lima']}")
        assert str(corpus.ids["india"]) not in page.contents[0].text
        errors = []
        for uri in (
            f"syna://memory/{corpus.ids['delta']}",
            f"syna://memory/{uuid.uuid4()}",
            f"syna://page/{corpus.ids['india']}",
            f"syna://page/{uuid.uuid4()}",
        ):
            with pytest.raises(MCPError) as raised:
                await client.read_resource(uri)
            errors.append(str(raised.value))
        assert len(set(errors)) == 1, errors
        assert "delta" not in errors[0]


# Every tool the server may list, by what it touches. None reaches an external
# system: "MCP" in website/docs/reference/architecture.md rules that external
# systems are never modified through MCP.
INTERNAL_TOOLS = {
    "add_favourite",
    "remove_favourite",
    "reorder_favourites",
    "list_comment_threads",
    "get_comment_thread",
    "list_favourites",
    "list_notifications",
    "create_comment_thread",
    "reply_to_comment_thread",
    "edit_comment",
    "resolve_comment_thread",
    "suggest_edit",
    "decide_suggestion",
    "react_to_comment",
    "move_row",
    "purge_rows",
    "purge_page",
    "set_file_level",
    "mark_notifications_read",
    "ask",
    "list_page_templates",
    "list_project_templates",
    "create_page_from_template",
    "create_database_from_preset",
    "create_synced_database",
    "stop_synced_database",
    "list_workspaces",
    "list_projects",
    "list_members",
    # The guides of the instance and of a project, settings of Syna.
    "get_agent_guide",
    # The skills approved in a project, and a zip imported as a draft of one.
    "get_skill",
    "get_skill_draft",
    "import_skill_zip",
    "search",
    "get_memory_item",
    "list_pages",
    "get_page",
    "find_related",
    "recent_changes",
    "create_note",
    "add_fact",
    # Ask Syna only, for the person who asked it: the person's own memory.
    "remember_about_me",
    "create_page",
    "update_page",
    "upload_file",
    "create_upload_link",
    "set_page_icon",
    "lock_page",
    "list_snippets",
    "save_snippet",
    "get_synced_block",
    "update_synced_block",
    "update_database_form",
    "set_page_cover",
    "move_page",
    "duplicate_page",
    "trash_page",
    "restore_page",
    "set_workspace_icon",
    "set_project_home",
    "set_project_icon",
    "create_project",
    "save_project_template",
    "rename_project",
    # Syna's own review inbox.
    "list_review_items",
    "approve_fact",
    "reject_fact",
    # Summaries: what a page was derived from, a redo asked of a page or a fact.
    "set_derived_from",
    "flag_needs_redo",
    # The sources that feed a project, read only.
    "list_sources",
    "get_source",
    "list_trash",
    "get_backlinks",
    "give_feedback",
    "list_page_revisions",
    "list_page_visits",
    "get_page_revision",
    # Syna's own databases.
    "list_databases",
    "map_databases",
    "list_my_tasks",
    "list_my_pages",
    "get_database",
    "list_database_forms",
    "list_automations",
    "list_agents",
    "list_agent_runs",
    "get_agent_run",
    "get_database_form",
    "query_database",
    "fill_property",
    # It asks the address service and changes nothing there.
    "find_place",
    "get_row",
    "calculate_database",
    "create_rows",
    "update_row",
    "update_rows",
    "trash_rows",
    "merge_rows",
    "close_sprint",
    "restore_rows",
    "duplicate_row",
    "create_database",
    "update_database",
    "add_property",
    "update_property",
    "delete_property",
    "restore_property",
    "create_view",
    "update_view",
    "delete_view",
    "restore_view",
    "save_row_template",
    "import_csv",
    # Syna's own automation rules: none that writes back to an external system.
    "get_automation",
    "create_automation",
    "update_automation",
    "resume_automation",
    "run_automation",
    # HTML pages.
    "get_html_page",
    "create_html_page",
    "update_html_page",
    # Syna's own whiteboards.
    "list_whiteboards",
    "get_whiteboard",
    "list_files",
    "trash_files",
    "restore_files",
    "create_whiteboard",
    "rename_whiteboard",
    "set_whiteboard_icon",
    "move_whiteboard",
    "trash_whiteboard",
    "restore_whiteboard",
    "add_whiteboard_elements",
    "update_whiteboard_elements",
    "delete_whiteboard_elements",
    "add_whiteboard_diagram",
    # Syna's own team conversations, with the conversations option.
    "list_conversations",
    "read_conversation",
    "read_thread",
    "search_messages",
    "post_message",
    "forward_message",
    "list_calls",
    "open_row_conversation",
    "create_row_from_message",
    "get_message",
    "edit_message",
    "delete_message",
    "react_to_message",
    "save_mention_group",
    "delete_mention_group",
    "create_poll",
    "vote_in_poll",
    "close_poll",
    "pin_message",
    "save_message",
    "mark_conversation_read",
    "schedule_message",
    "list_scheduled_messages",
    "update_scheduled_message",
    "cancel_scheduled_message",
    "create_channel",
    "update_channel",
    "archive_channel",
    "join_channel",
    "leave_channel",
    "open_direct_conversation",
    "list_conversation_members",
    "list_mentions",
    "list_my_threads",
    "list_pinned_messages",
    "list_mention_groups",
    "list_conversation_files",
    "list_saved_messages",
}


def test_every_registered_tool_is_one_of_them() -> None:
    assert set(TOOLS) == INTERNAL_TOOLS


@pytest.mark.parametrize("kind", list(TOKENS))
async def test_no_tool_modifies_an_external_system(api: Api, world: World, kind: str) -> None:
    fields, _ = TOKENS[kind]
    resolve = {"acme": world.acme, "general": world.general}
    fields = {
        key: [resolve[v] for v in value] if isinstance(value, list) else resolve.get(value, value)
        for key, value in fields.items()
    }
    # The owner's token reaches every project and connection; the editor's is the usual case.
    for actor in (world.owner, world.editor):
        _, created = await api.token(actor, **fields)
        async with connect(created["token"]) as client:
            listed = {tool.name for tool in (await client.list_tools()).tools}
            refused = await call(
                client, "run_connection_action", connection_id=str(uuid.uuid4()), action="x"
            )
        assert listed <= INTERNAL_TOOLS
        assert refused.error["code"] == "tool.not_found"
