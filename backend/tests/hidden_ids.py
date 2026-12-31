"""Requests that write, each valid, in the company of ``leak_world``.

``@name`` stands for an id: it is put in turn in the place of every hidden one of its kind,
and of one that does not exist. ``$name`` is filled in and left as it is.
"""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from syna.ask.models import AskUnanswered
from syna.db import SessionLocal

from . import atlassian_api as atlassian
from . import slack_support as slack
from . import test_skills as skills
from .atlassian_support import FakeConfluence
from .bot_support import add_bot, bot_token, install_bot
from .documents import make_zip
from .leak_world import (
    MANAGERS,
    LeakWorld,
    _first_block,
    comment_on,
    fact_of,
    page_of,
    property_of,
    row_of,
    send,
    upload,
)
from .messaging import create_channel, post
from .test_emoji import png
from .test_sharing import paragraph, store, t
from .test_whiteboard_cards import card

# What is of a kind: first what everybody in General reads, then what somebody does not.
KINDS: dict[str, tuple[str, str]] = {
    "workspace": ("acme", "other elsewhere"),
    "page": (
        "hub below after html given hub_page",
        "private child row_page deal level_page secret_page beta_page trashed foreign_page",
    ),
    "database": ("tasks cases log", "deals secret_database foreign_database"),
    "row": (
        "task limited_row next_task last_task open_trashed_row open_row",
        "row deal trashed_row foreign_row",
    ),
    "project": ("general shut", "secret beta foreign_project"),
    "conversation": (
        "channel other_channel",
        "closed_channel direct row_channel slack_channel foreign_channel",
    ),
    "message": (
        "message reply editor_message other_message",
        "closed_message direct_message slack_message foreign_message",
    ),
    "file": (
        "given_file channel_file own_file own_upload",
        "row_file deal_file closed_file kept_file foreign_file",
    ),
    "item": (
        "fact other_fact note hub_mirror open_file imported_item meeting",
        "private_mirror private_fact row_mirror deal_fact secret_item secret_file foreign_item",
    ),
    "person": ("me editor owner admin author viewer limited", "foreign_person"),
    "view": ("task_view case_view form own_view", "deals_view deals_form foreign_view"),
    "property": (
        "tasks_case tasks_deal tasks_page tasks_files tasks_person tasks_about tasks_text "
        "tasks_status tasks_due tasks_button tasks_parent "
        "log_task log_note cases_owner cases_note cases_due cases_amount "
        "cases_files cases_status",
        "deals_note foreign_property",
    ),
    "template": ("row_template task_template", "deals_template foreign_template"),
    "board": ("board new_board next_board", "secret_board foreign_board"),
    "connection": ("connection own_connection", "author_connection foreign_connection"),
    "group": ("partners keys", "foreign_group"),
    "skill": ("skill", "level_skill foreign_skill"),
    "version": ("skill_version", "level_skill_version foreign_version"),
    "block": ("block", "private_block"),
    "thread": ("thread", "private_thread row_thread deal_thread"),
    "automation_webhook": ("automation_webhook", "secret_webhook foreign_webhook"),
    "routing_rule": ("routing_rule", "foreign_rule"),
    "page_template": ("page_template", "author_page_template"),
    "project_template": ("project_template", "foreign_project_template"),
    "image": ("board_image", "secret_image row_file"),
    "ask": ("ask_limited", "ask_author"),
    "new_row": ("fresh_row", "row deal foreign_row"),
}
KIND_OF = {name: kind for kind, lists in KINDS.items() for names in lists for name in names.split()}

OWN = {"author"}
ROW = OWN | MANAGERS
# Who reads what ``Hidden`` does not follow, since its id tells nothing by itself.
READERS: dict[str, set[str]] = {
    **dict.fromkeys(("deals", "deals_view", "deals_form", "deals_template", "deals_note"), ROW),
    **dict.fromkeys(
        ("secret_database", "secret_webhook", "secret_board", "secret_image", "kept_file"), MANAGERS
    ),
    "other": {"owner", "editor"},
    **dict.fromkeys(("author_connection", "author_page_template"), OWN),
}


@dataclass
class Ask:
    body: object = None
    by: str = "limited"
    # The names of the parameters of the path, ``project_id=general``.
    path: str = ""
    # What to ask before, for the names it gives.
    first: Callable[[LeakWorld, str], Awaitable[dict[str, str]]] | None = None
    # How the body travels: ``json``, ``data`` (a form, with a file) or ``params`` (the address).
    how: str = "json"
    content: tuple[str, bytes, str] = ("new.txt", b"new", "text/plain")
    # Names of hidden ids that are no secret here, and why in a comment.
    told: str = ""
    # The request is right, and refused for what is not a matter of who reads.
    refused: int | None = None
    # Asked with the first and the last hidden id of each kind: another route, which checks
    # the same body with the same code, is asked with all.
    few: bool = False


ARCHIVE = ("notes.zip", make_zip({"one.md": "# One"}), "application/zip")
PATH = {
    "project_id": "general",
    "page_id": "below",
    "database_id": "tasks",
    "row_id": "task",
    "conversation_id": "channel",
    "message_id": "message",
    "thread_id": "thread",
    "whiteboard_id": "board",
    "item_id": "fact",
    "connection_id": "connection",
    "rule_id": "own_rule",
    "view_id": "own_view",
    "skill_id": "skill",
    "version_id": "skill_version",
    "block_id": "block",
    "workspace_id": "acme",
    "decision": "confirm",
    "emoji": "👍",
    "index": "0",
    "kind": "page",
}


# --- What the company of ``leak_world`` does not have -------------------------


async def add_more(world: LeakWorld) -> None:
    """What the requests need besides: things of the person who asks, and of another
    workspace of the same instance."""
    at, hidden, general = world.at, world.hidden, world.general
    owner, author, limited = world.owner, world.author, world.limited
    at |= {name: str(actor.id) for name, actor in world.people.items()}
    at["fresh_row"] = str(uuid.uuid4())
    away: set[str] = set()
    at["other"] = world.base.other

    at["hub_page"] = await page_of(limited, general, "Of somebody limited", parent_id=at["hub"])
    await store(at["hub_page"], paragraph(t("Mine")))
    at["shut"] = (await world.api.create_project(owner, world.acme, "Shut", default_level_rank=0))[
        "id"
    ]
    await send(owner, "POST", f"/projects/{at['shut']}/members", {"user_id": at["limited"]})
    database = {"title": "Kept", "level_rank": 0}
    at["secret_database"] = (
        await send(owner, "POST", f"/projects/{at['secret']}/databases", database)
    )["id"]
    board = {"title": "Kept", "level_rank": 0}
    at["secret_board"] = (
        await send(owner, "POST", f"/projects/{at['secret']}/whiteboards", board)
    )["id"]
    hook = {"name": "Kept", "url": "https://93.184.216.34/b", "level_rank": 0}
    away_hook = dict(hook)
    hook["project_id"] = at["secret"]
    at["secret_webhook"] = (
        await send(owner, "POST", f"/workspaces/{world.acme}/automation-webhooks", hook)
    )["id"]

    # Columns for every kind of step of a rule.
    tasks = at["tasks"]
    at["tasks_text"] = await property_of(author, tasks, "Text", "text")
    at["tasks_due"] = await property_of(author, tasks, "Due", "date")
    status = {"name": "State", "type": "status"}
    status = await send(author, "POST", f"/databases/{tasks}/properties", status)
    at["tasks_status"] = status["id"]
    at["tasks_done"] = status["config"]["options"][-1]["id"]
    at["tasks_button"] = await property_of(author, tasks, "Start", "button")
    at["next_task"] = await row_of(author, tasks, "Next task")
    at["last_task"] = await row_of(author, tasks, "Last task")
    at["open_trashed_row"] = await row_of(author, tasks, "Thrown away")
    await send(author, "DELETE", f"/database-rows/{at['open_trashed_row']}")
    template = {"name": "New task", "title": "T"}
    at["task_template"] = (await send(author, "POST", f"/databases/{tasks}/templates", template))[
        "id"
    ]
    view = {"name": "Mine", "layout": "table"}
    at["own_view"] = (await send(limited, "POST", f"/databases/{tasks}/views", view))["id"]

    at["own_block"] = _first_block(await send(limited, "GET", f"/pages/{at['hub_page']}/content"))
    at["own_private"] = await page_of(owner, general, "Only mine")
    await send(
        owner, "PUT", f"/pages/{at['own_private']}/privacy", {"mode": "self", "confirm": True}
    )
    log = {"title": "Log", "level_rank": 0}
    at["log"] = (await send(author, "POST", f"/projects/{general}/databases", log))["id"]
    at["log_task"] = await property_of(author, at["log"], "Task", "relation", database_id=tasks)
    at["log_note"] = await property_of(author, at["log"], "Note", "text")
    for name in ("own_board", "next_board"):
        board = {"title": name, "level_rank": 0, "parent_page_id": at["hub"]}
        url = f"/projects/{general}/whiteboards"
        at[name] = (await send(limited, "POST", url, board))["id"]
    bot = await install_bot(owner, world.acme, "Runner")
    client, _ = await bot_token(world.api, owner, bot)
    await send(client, "PUT", "/bots/me/commands", [{"name": "deploy"}])

    at["other_channel"] = (await create_channel(limited, general, "other", level_rank=0))["id"]
    added = await add_bot(limited, {"id": at["other_channel"]}, bot)
    assert added.is_success, added.text
    at["other_message"] = (await post(limited, {"id": at["other_channel"]}, "To answer"))["id"]
    at["own_message"] = (await post(limited, {"id": at["channel"]}, "From here"))["id"]
    at["own_file"] = (await upload(limited, general, "own.txt", b"own", page_id=at["hub_page"]))[
        "id"
    ]
    kept = await upload(owner, at["secret"], "kept.txt", b"k", page_id=at["secret_page"])
    at["kept_file"] = kept["id"]
    for name, actor, place in (
        ("own_upload", limited, "channel"),
        ("author_upload", author, "channel"),
    ):
        file = {"file": ("up.txt", b"x", "text/plain")}
        url = f"/conversations/{at[place]}/attachments"
        at[name] = (await send(actor, "POST", url, files=file))["id"]
    at["own_thread"] = (
        await comment_on(limited, at["below"], {"type": "text", "text": "A question"})
    )["thread"]["id"]
    at["own_rule"] = (
        await send(
            limited,
            "POST",
            f"/workspaces/{world.acme}/automation-rules",
            {
                "name": "Mine",
                "project_id": general,
                "trigger": {"type": "manual"},
                "action": {"type": "summarise"},
            },
        )
    )["id"]
    for name, actor in (("own_connection", limited), ("author_connection", author)):
        mine = {"connector": "fake", "name": "Mine", "scope": "personal", "project_id": general}
        mine["secrets"] = {"token": "secret-token"}
        at[name] = (await send(actor, "POST", f"/workspaces/{world.acme}/connections", mine))["id"]
    groups = await send(owner, "GET", f"/workspaces/{world.acme}/groups")
    at["partners"] = next(g["id"] for g in groups if g["name"] == "Partners")
    at["keys"] = next(g["id"] for g in groups if g["name"] == "Keys")

    # A row of the reserved database that who asks reads.
    at["limited_row"] = await row_of(
        author, at["cases"], "For somebody limited", values={at["cases_owner"]: [at["limited"]]}
    )

    # Another workspace, of somebody nobody here knows of.
    stranger = world.base.outsider
    other = (await world.api.create_workspace(stranger, "Elsewhere"))["id"]
    at["elsewhere"] = other
    place = await world.api.create_project(stranger, other, "Away", default_level_rank=0)
    at["foreign_project"] = place["id"]
    away_hook["project_id"] = place["id"]
    at["foreign_webhook"] = (
        await send(stranger, "POST", f"/workspaces/{other}/automation-webhooks", away_hook)
    )["id"]
    at["foreign_page"] = await page_of(stranger, place["id"], hidden.word("foreignpage", away))
    database = {"title": hidden.word("foreigndatabase", away), "level_rank": 0}
    database = await send(stranger, "POST", f"/projects/{place['id']}/databases", database)
    at["foreign_database"] = database["id"]
    at["foreign_property"] = await property_of(stranger, database["id"], "Of others", "text")
    at["foreign_row"] = await row_of(stranger, database["id"], hidden.word("foreignrow", away))
    url = f"/databases/{database['id']}"
    at["foreign_view"] = (await send(stranger, "GET", f"{url}/views"))[0]["id"]
    at["foreign_template"] = (await send(stranger, "POST", f"{url}/templates", template))["id"]
    channel = await create_channel(stranger, place["id"], hidden.word("foreignchannel", away))
    at["foreign_channel"] = channel["id"]
    at["foreign_message"] = (await post(stranger, channel, hidden.word("foreignmessage", away)))[
        "id"
    ]
    at["foreign_file"] = (
        await upload(stranger, place["id"], "f.txt", b"f", page_id=at["foreign_page"])
    )["id"]
    at["foreign_item"] = await fact_of(stranger, place["id"], hidden.word("foreignfact", away), [])
    board = {"title": hidden.word("foreignboard", away), "level_rank": 0}
    at["foreign_board"] = (
        await send(stranger, "POST", f"/projects/{place['id']}/whiteboards", board)
    )["id"]
    url = f"/projects/{place['id']}/project-templates"
    whole = {"name": "Whole", "include_content": False}
    at["foreign_project_template"] = (await send(stranger, "POST", url, whole))["id"]
    group = {"name": hidden.word("foreigngroup", away), "user_ids": []}
    at["foreign_group"] = (await send(stranger, "POST", f"/workspaces/{other}/groups", group))["id"]
    mine = {"connector": "fake", "name": "Theirs", "scope": "shared", "level_rank": 0}
    mine["secrets"] = {"token": "secret-token"}
    at["foreign_connection"] = (
        await send(stranger, "POST", f"/workspaces/{other}/connections", mine)
    )["id"]
    at["foreign_rule"] = (
        await send(
            stranger,
            "POST",
            f"/connections/{at['foreign_connection']}/routing-rules",
            {"conditions": {"labels": ["x"]}, "project_id": place["id"], "level_rank": 0},
        )
    )["id"]
    joined = await world.api.join(stranger, other, "stranger@example.com")
    at["foreign_person"] = str(joined.id)
    skill = hidden.word("foreignskill", away)
    skill = await skills.create(stranger, place["id"], skill, level_rank=0)
    at["foreign_skill"] = skill["id"]
    at["foreign_version"] = (await skills.publish(stranger, stranger, skill))["id"]
    READERS.update(dict.fromkeys((n for n in at if n.startswith("foreign_")), away))
    READERS["elsewhere"] = away


async def _answers(world: LeakWorld) -> None:
    """An answer, what the assistant proposes to write, and a question left without one."""
    at, general, acme, limited = world.at, world.general, world.acme, world.limited
    asked = {"question": "dossier", "workspace_id": acme}
    said = await send(limited, "POST", "/ask", asked)
    at["ask_limited"], at["turn"] = said["conversation_id"], said["id"]
    action = {"action": "save_page", "project_id": general}
    url = f"/ask/conversations/{at['ask_limited']}/turns/{at['turn']}/actions"
    at["proposal"] = (await send(limited, "POST", url, action))["id"]
    now = datetime.now(UTC)
    entry = AskUnanswered(
        workspace_id=uuid.UUID(acme),
        project_id=uuid.UUID(general),
        kind="not_covered",
        question="Where?",
        normalized="where",
        first_asked_at=now,
        last_asked_at=now,
    )
    async with SessionLocal() as session:
        session.add(entry)
        await session.commit()
    at["unanswered"] = str(entry.id)


async def _notes(world: LeakWorld) -> None:
    """A living block, a capture, what a meeting left to do, a comment."""
    at, limited = world.at, world.limited
    living = {"instruction": "Sum up", "trigger": {"type": "manual"}}
    living = await send(limited, "POST", f"/pages/{at['hub_page']}/living-blocks", living)
    at["living_rule"] = living["id"]
    at["own_capture"] = (await send(limited, "POST", "/capture", {"text": "To file"}))["id"]
    thread = await send(world.author, "GET", f"/comment-threads/{at['private_thread']}")
    at["private_comment"] = thread["thread"]["comments"][0]["id"]
    url = f"/memory/items/{at['meeting']}/action-items"
    at["action"] = (await send(limited, "GET", url))["items"][0]["id"]
    thread = await send(limited, "GET", f"/comment-threads/{at['own_thread']}")
    at["own_comment"] = thread["thread"]["comments"][0]["id"]


async def _forms(world: LeakWorld) -> None:
    """Forms, and columns made after the others."""
    at, author, limited, tasks = world.at, world.author, world.limited, world.at["tasks"]
    for name in ("task_form", "open_form"):
        form = {"name": name, "layout": "form"}
        at[name] = (await send(limited, "POST", f"/databases/{tasks}/views", form))["id"]
    form = {
        "enabled": True,
        "allow_internal": True,
        "fields": [
            {"property_id": "title", "property_type": "title", "label": "Title"},
            {"property_id": at["tasks_text"], "property_type": "text", "label": "Text"},
        ],
    }
    manager = f"/databases/{tasks}/forms/{at['open_form']}"
    await send(limited, "PUT", manager, form)
    await send(limited, "PATCH", f"{manager}/accepting", {"enabled": True})
    cases = await send(limited, "GET", f"/databases/{at['cases']}")
    at["cases_tasks"] = next(p["id"] for p in cases["properties"] if p["name"] == "Tasks")
    at["tasks_parent"] = await property_of(
        author, tasks, "Parent", "relation", database_id=tasks, two_way=True
    )
    at["filled"] = await property_of(author, tasks, "Filled", "text", ai_prompt="Sum up")


async def _drafts(world: LeakWorld) -> None:
    """Imports, messages to send, templates and images."""
    at, general, acme = world.at, world.general, world.acme
    owner, author, limited = world.owner, world.author, world.limited
    file = {"file": ARCHIVE}
    waiting = await send(limited, "POST", f"/projects/{general}/imports", files=file)
    at["waiting_import"] = waiting["id"]
    later = {"body": "Later", "send_at": LATER}
    url = f"/conversations/{at['channel']}/scheduled-messages"
    at["own_scheduled"] = (await send(limited, "POST", url, later))["id"]
    groups = await send(owner, "GET", f"/workspaces/{acme}/mention-groups")
    at["helpers"] = groups[0]["id"]
    request = await send(owner, "GET", f"/access-requests/{at['secret_request']}")
    at["shown"] = request["shown"]
    kept = {"name": "Mine", "shared": False}
    url = f"/pages/{at['hub_page']}/templates"
    at["page_template"] = await send(limited, "POST", url, kept)
    url = f"/pages/{at['private']}/templates"
    at["author_page_template"] = await send(author, "POST", url, kept)
    image = {"file": ("a.png", png(), "image/png")}
    at["board_image"] = (
        await send(limited, "POST", f"/whiteboards/{at['board']}/images", files=image)
    )["attachment_id"]
    at["secret_image"] = (
        await send(owner, "POST", f"/whiteboards/{at['secret_board']}/images", files=image)
    )["attachment_id"]


async def _offers(world: LeakWorld) -> None:
    """A skill to approve, a template of a project and an export of Slack."""
    at, general, acme = world.at, world.general, world.acme
    owner, author = world.owner, world.author
    draft = await skills.create(author, general, "Draft skill", level_rank=10)
    at["draft_skill"] = draft["id"]
    template = {"name": "Whole", "include_content": False}
    url = f"/projects/{general}/project-templates"
    at["project_template"] = (await send(owner, "POST", url, template))["id"]
    data = slack.export(
        {"kept/2023-11-14.json": [slack.said("U1", 1, "hello")]},
        **{
            "users.json": [slack.person("U1", "Somebody", "somebody@example.com")],
            "groups.json": [{"id": "G9", "name": "kept", "members": ["U1"]}],
        },
    )
    at["waiting_slack"] = (await slack.analyzed(owner, acme, data))["id"]
    # The export of one space, which names a group and does not say who is in it.
    wiki = FakeConfluence(scope="space", base_url="https://other.example.com")
    wiki.user("ada", email="ada@example.com")
    wiki.space("ONE", view=["group:crew"])
    at["waiting_atlassian"] = (await atlassian.analyzed(owner, acme, wiki.zip()))["id"]


# What is waiting for a decision, or was left half done, by who asks.
WORK = (_answers, _notes, _forms, _drafts, _offers)


async def add_work(world: LeakWorld) -> None:
    for add in WORK:
        await add(world)


# --- What a request needs to be right ----------------------------------------


async def row_version(world: LeakWorld, by: str) -> dict[str, str]:
    row = await send(world.people[by], "GET", f"/database-rows/{world.at['task']}")
    return {"version": row["version"]}


async def view_version(world: LeakWorld, by: str) -> dict[str, str]:
    views = await send(world.people[by], "GET", f"/databases/{world.at['tasks']}/views")
    mine = next(view for view in views if view["id"] == world.at["own_view"])
    database = await send(world.people[by], "GET", f"/databases/{world.at['tasks']}")
    return {"filters": mine["filter_revision"], "schema": database["schema_version"]}


async def scene_version(world: LeakWorld, by: str) -> dict[str, str]:
    scene = await send(world.people[by], "GET", f"/whiteboards/{world.at['board']}/scene")
    return {"version": scene["version"]}


async def group_state(world: LeakWorld, by: str) -> dict[str, str]:
    groups = await send(world.people[by], "GET", f"/workspaces/{world.acme}/groups")
    group = next(entry for entry in groups if entry["id"] == world.at["partners"])
    return {"revision": group["revision"], "group": group["name"]}


async def pair_revisions(world: LeakWorld, by: str) -> dict[str, str]:
    url = f"/memory/contradictions/{world.at['contradiction']}"
    pair = await send(world.people[by], "GET", url)
    first, second = (entry["item"]["review_revision"] for entry in pair["facts"])
    return {"first": first, "second": second}


async def published(world: LeakWorld, by: str) -> dict[str, str]:
    body = PUBLISHED | {"page_ids": [world.at["hub_page"]], "project_id": world.general}
    await send(world.people[by], "POST", f"/pages/{world.at['hub_page']}/public-link", body)
    return {}


async def page_level(world: LeakWorld, by: str) -> dict[str, str]:
    page = await send(world.people[by], "GET", f"/pages/{world.at['hub_page']}")
    return {"level": page["level_rank"]}


async def own_file_away(world: LeakWorld, by: str) -> dict[str, str]:
    url = f"/projects/{world.general}/files/trash"
    await send(world.people[by], "POST", url, {"ids": [world.at["own_file"]]})
    return {}


async def with_calls(world: LeakWorld, by: str) -> dict[str, str]:
    calls = {"calls": "rooms", "call_link_template": "https://meet.example.com/{room}"}
    await send(world.owner, "PATCH", f"/workspaces/{world.acme}/settings", calls)
    return {}


SITE = {"slug": "handbook", "title": "New", "level_rank": 0}


async def site_preview(world: LeakWorld, by: str) -> dict[str, str]:
    settings = SITE | {"root_id": world.at["hub"], "excluded_ids": [world.at["below"]]}
    url = f"/projects/{world.general}/site/preview"
    return {"preview": (await send(world.people[by], "POST", url, settings))["preview"]}


LATER = "2027-06-01T09:00:00Z"
TEXT = {"type": "text", "text": "See "}
MENTIONS = [
    TEXT,
    {"type": "userMention", "attrs": {"userId": "@editor"}},
    {"type": "pageMention", "attrs": {"pageId": "@hub"}},
    {"type": "memoryCitation", "attrs": {"itemId": "@fact"}},
]
MANUAL = {"type": "manual"}
SUMMARISE = {"type": "summarise"}
CREATED = {"type": "row_created"}


def rule(trigger: dict, action: dict, **more) -> dict:
    return {"name": "New", "project_id": "$general", "trigger": trigger, "action": action, **more}


def steps(*made: dict, **more) -> dict:
    action = {"type": "database_action", "operation": "steps", "database_id": "$tasks"}
    return action | {"steps": list(made)} | more


ROW_ACTION = {"type": "database_action", "database_id": "$tasks"}
# Every kind of trigger, condition and action that names something.
RULES = [
    rule(MANUAL, SUMMARISE) | {"project_id": "@general"},
    rule({"type": "page", "page_id": "@below"}, SUMMARISE),
    rule(
        {"type": "property_changed", "property": "@tasks_status"},
        steps({"type": "notify", "user_ids": ["$editor"]}),
    ),
    rule(
        {"type": "date_reached", "property": "@tasks_due"},
        steps({"type": "notify", "user_ids": ["$editor"]}),
    ),
    rule(
        {"type": "button_clicked", "property": "@tasks_button"},
        steps({"type": "notify", "user_ids": ["$editor"]}),
    ),
    rule(
        {"type": "memory_item"},
        SUMMARISE,
        conditions={"project_ids": ["@general"], "connection_ids": ["@own_connection"]},
    ),
    rule(
        {"type": "schedule", "every": "daily", "time": "09:00"},
        {
            "type": "digest",
            "target": "page",
            "page_id": "@below",
            "rows": {
                "database_id": "@tasks",
                "filters": [
                    {"property": "@tasks_status", "operator": "equals", "value": "$tasks_done"}
                ],
            },
            "approval": {"approver_id": "@editor"},
        },
    ),
    rule(
        {"type": "schedule", "every": "daily", "time": "09:00"},
        {"type": "digest", "target": "channel", "conversation_id": "@other_channel"},
    ),
    rule({"type": "memory_item"}, {"type": "notify", "user_ids": ["@editor"]}),
    rule({"type": "memory_item"}, {"type": "notify", "conversation_id": "@other_channel"}),
    rule(
        {"type": "memory_item"},
        {"type": "webhook", "webhook_id": "@automation_webhook"},
    ),
    rule(
        {"type": "memory_item"},
        {
            "type": "connection_action",
            "connection_id": "@own_connection",
            "action": "create_note",
            "inputs": {"title": "New"},
        },
    ),
    rule(
        CREATED,
        steps(
            {
                "type": "connection_action",
                "connection_id": "@own_connection",
                "action": "create_note",
                "inputs": {},
                "property_inputs": {"title": "@tasks_text"},
            }
        ),
    ),
    rule(CREATED, steps({"type": "notify", "user_ids": ["$editor"]}) | {"database_id": "@tasks"}),
    rule(
        CREATED,
        steps(
            {"type": "set_properties", "values": [{"property": "@tasks_text", "value": "x"}]},
            {"type": "notify", "user_ids": ["@editor"], "recipient_property": "@tasks_person"},
            {"type": "notify", "conversation_id": "@other_channel"},
            {"type": "fill_property", "property": "@tasks_text", "instruction": "Sum up"},
            {"type": "webhook", "webhook_id": "@automation_webhook", "properties": ["@tasks_text"]},
            filter={"property": "@tasks_status", "operator": "equals", "value": "$tasks_done"},
        ),
    ),
    rule(
        CREATED,
        steps(
            {
                "type": "set_properties",
                "values": [{"property": "$tasks_person", "value": ["@editor"]}],
            },
        ),
    ),
    rule(
        CREATED,
        steps(
            {
                "type": "create_row",
                "target_database_id": "@log",
                "relation_property": "@log_task",
                "values": [{"property": "@log_note", "value": "x"}],
            }
        ),
    ),
    rule(
        {"type": "schedule", "every": "daily", "time": "09:00"},
        ROW_ACTION
        | {
            "operation": "notify",
            "recipient_property": "@tasks_person",
            "date_property": "@tasks_due",
            "filters": [
                {"property": "@tasks_status", "operator": "equals", "value": "$tasks_done"}
            ],
        },
    ),
    rule(
        {"type": "schedule", "every": "daily", "time": "09:00"},
        ROW_ACTION
        | {
            "operation": "create_row",
            "title": "Every day",
            "template_id": "@task_template",
            "values": {
                "@tasks_text": "x",
                "$tasks_page": ["@hub"],
                "$tasks_case": ["@limited_row"],
            },
        },
    ),
]


def by_whom(body: dict) -> dict[str, str]:
    """What is sent to another service is for administrators."""
    return {"by": "admin"} if "webhook_id" in str(body) else {}


def draft(body: dict) -> dict:
    return {key: value for key, value in body.items() if key != "name"}


# What the cells of a row can name.
VALUES = {
    "$tasks_case": ["@limited_row"],
    "$tasks_page": ["@hub"],
    "$tasks_about": ["@hub"],
    "$tasks_person": ["@editor"],
    "$tasks_files": ["@own_file"],
    "@tasks_text": "x",
}
FILTER = {"property": "@tasks_text", "operator": "is_not_empty"}
BY_CASE = {"property": "$tasks_case", "operator": "contains", "value": "@limited_row"}
ROLLUP = {
    "relation_property_id": "@tasks_case",
    "target_property_id": "@cases_note",
    "function": "show_original",
}
COLUMNS = [
    {"name": "To", "type": "relation", "config": {"database_id": "@cases"}},
    {
        "name": "To and from",
        "type": "relation",
        "config": {"database_id": "@cases", "two_way": True, "related_property_name": "From"},
    },
    {"name": "Up", "type": "rollup", "config": ROLLUP},
]
QUERY = {
    "view_id": "@task_view",
    "page_id": "@hub",
    "filter": FILTER,
    "narrow": [BY_CASE],
    "sorts": [{"property": "@tasks_text", "direction": "ascending"}],
    "group_by": "@tasks_status",
}
SIDEBAR = {
    "layout": {
        "projects": ["@general"],
        "hidden_projects": ["@shut"],
        "conversations": ["@channel"],
        "hidden_conversations": ["@other_channel"],
        "conversation_sections": [{"id": "one", "name": "One", "ids": ["@other_channel"]}],
        "project_moves": [{"id": "@general", "anchor": "@shut", "side": "after"}],
    }
}
REACH = {"role": "editor", "clearance_rank": 0, "all_projects": False}
INVITED = REACH | {"projects": [{"project_id": "@general"}], "group_ids": ["@partners"]}
MESSAGE = {"body": "Hello", "thread_root_id": "@message"}
AGENT = {
    "name": "Helper",
    "instructions": "Help",
    "read_project_ids": ["@general"],
    "write_project_ids": ["@general"],
    "monthly_budget_usd": 1,
    "max_level_rank": 0,
}
EVENTS = [
    {"type": "page_changed", "page_id": "@below"},
    {"type": "row_created", "database_id": "@tasks"},
    {"type": "row_changed", "database_id": "$tasks", "property": "@tasks_status"},
    {"type": "item_added", "project_id": "@general"},
]

PUBLISHED = {
    "confirm": True,
    "page_ids": ["@hub_page"],
    "attachment_ids": [],
    "project_id": "@general",
    "level_rank": 0,
}

ASKS: dict[str, list[Ask]] = {
    # Agents, questions and rules.
    "POST /workspaces/{workspace_id}/agents": [
        *(Ask(AGENT | {"event": event}, by="admin") for event in EVENTS),
    ],
    "PUT /agents/{agent_id}": [
        Ask(AGENT | {"event": event}, by="owner", path="agent_id=agent") for event in EVENTS
    ],
    "POST /ask": [
        Ask({"question": "dossier", "workspace_id": "@acme"}),
        Ask({"question": "dossier", "workspace_id": "$acme", "project_id": "@general"}),
        Ask({"question": "dossier", "conversation_id": "@ask_limited"}),
        Ask(
            {
                "question": "How many?",
                "workspace_id": "$acme",
                "database": {
                    "id": "@tasks",
                    "view_id": "@task_view",
                    "row_ids": ["@task"],
                    "unsaved": {"filter": FILTER, "group_by": "@tasks_status"},
                },
            }
        ),
    ],
    "POST /auth/tokens": [
        Ask({"name": "New", "workspace_id": "@acme"}),
        Ask({"name": "New", "workspace_id": "$acme", "project_ids": ["@general"]}),
    ],
    "POST /ask/conversations/{conversation_id}/proposals/{proposal_id}/apply": [
        Ask(
            {"edits": {"project_id": "@general"}},
            path="conversation_id=ask_limited proposal_id=proposal",
        )
    ],
    "POST /ask/conversations/{conversation_id}/turns/{turn_id}/actions": [
        *(
            Ask(body, path="conversation_id=ask_limited turn_id=turn")
            for body in (
                {"action": "save_page", "project_id": "@general"},
                {"action": "save_page", "project_id": "$general", "parent_id": "@hub"},
                {"action": "add_fact", "project_id": "@general"},
            )
        ),
        # The answer is more confidential than the database.
        Ask(
            {"action": "create_task", "database_id": "@tasks"},
            path="conversation_id=ask_limited turn_id=turn",
            refused=422,
        ),
    ],
    "PATCH /workspaces/{workspace_id}/ask/unanswered/{entry_id}": [
        Ask({"status": "addressed", "page_id": "@hub"}, path="entry_id=unanswered")
    ],
    "POST /workspaces/{workspace_id}/automation-rules": [
        Ask(body, **by_whom(body)) for body in RULES
    ],
    "POST /workspaces/{workspace_id}/automation-rules/dry-run": [
        Ask({**draft(RULES[0]), "item_id": "@fact"}),
        *(Ask(draft(body) | {"item_id": "$fact"}, few=True, **by_whom(body)) for body in RULES),
    ],
    "POST /workspaces/{workspace_id}/automation-rules/matches": [
        Ask(draft(body), few=True, **by_whom(body)) for body in RULES
    ],
    "PATCH /automation-rules/{rule_id}": [
        *(
            Ask(
                {k: body[k] for k in ("trigger", "action", "conditions") if k in body},
                few=True,
                **by_whom(body),
            )
            for body in RULES[1:]
        ),
        Ask({"living_block": {"project_ids": ["@general"]}}, path="rule_id=living_rule"),
    ],
    "POST /automation-rules/{rule_id}/dry-run": [Ask({"item_id": "@fact"})],
    "POST /pages/{page_id}/living-blocks": [
        Ask({"instruction": "Sum up", "project_ids": ["@general"]}),
        Ask({"instruction": "Sum up", "trigger": {"type": "page", "page_id": "@hub"}}),
    ],
    "POST /workspaces/{workspace_id}/automation-webhooks": [
        Ask(
            {
                "name": "New",
                "url": "https://93.184.216.34/c",
                "project_id": "@general",
                "level_rank": 0,
            },
            by="admin",
        )
    ],
    # What comes in.
    "POST /capture/{capture_id}/file": [
        Ask(
            {"project_id": "@general", "file_as": "page", "parent_page_id": "@hub"},
            path="capture_id=own_capture",
        )
    ],
    "POST /mcp/claude-code/install": [
        Ask(
            {
                "project_id": "@general",
                "level_rank": 0,
                "scope": "repository",
                "hooks": ["context", "diary", "tasks"],
                "channel_id": "@channel",
            }
        )
    ],
    "POST /workspaces/{workspace_id}/connections": [
        Ask(
            {
                "connector": "fake",
                "name": "New",
                "scope": "personal",
                "project_id": "@general",
                "secrets": {"token": "secret-token"},
            }
        )
    ],
    "POST /instance/connections": [
        Ask(
            {
                "connector": "fake",
                "name": "New",
                "level_rank": 0,
                "project_id": "@general",
                "workspace_id": "$acme",
                "secrets": {"token": "secret-token"},
            },
            by="owner",
        ),
        Ask(
            {
                "connector": "fake",
                "name": "New",
                "level_rank": 0,
                "workspace_id": "@acme",
                "secrets": {"token": "secret-token"},
            },
            by="owner",
        ),
    ],
    "PATCH /connections/{connection_id}": [
        Ask({"project_id": "@shut"}, path="connection_id=own_connection"),
        Ask({"workspace_id": "@acme"}, by="owner"),
    ],
    "PUT /connections/{connection_id}/routing-rules/order": [
        Ask({"rule_ids": ["@routing_rule"]}, by="admin")
    ],
    "POST /connections/{connection_id}/memory/items/move": [
        Ask({"target_project_id": "@shut"}, by="admin")
    ],
    "POST /connections/{connection_id}/routing-rules": [
        Ask({"conditions": {"labels": ["x"]}, "project_id": "@general"}, by="admin"),
    ],
    "POST /connections/{connection_id}/routing-rules/preview": [
        Ask({"conditions": {"labels": ["x"]}, "rule_id": "@routing_rule"}, by="admin")
    ],
    "PATCH /connections/{connection_id}/routing-rules/{rule_id}": [
        Ask({"project_id": "@general"}, by="admin", path="rule_id=routing_rule")
    ],
    "POST /memory/items": [
        Ask({"project_id": "@general", "body": "It is so", "kind": "fact"}),
        Ask(
            {
                "project_id": "$general",
                "body": "It is so",
                "kind": "fact",
                "evidence_ids": ["@hub_mirror"],
            }
        ),
    ],
    "POST /ingest": [Ask({"project_id": "@general", "title": "One", "body": "Text"})],
    "POST /ingest/batch": [
        Ask({"items": [{"project_id": "@general", "title": "One", "body": "Text"}]})
    ],
    "POST /projects/{project_id}/memory/items/move": [
        Ask({"target_project_id": "@shut", "item_ids": ["@imported_item"]}, by="admin"),
        Ask(
            {
                "target_project_id": "$shut",
                "filters": {"author_user_id": "@editor", "parent_id": "@imported_item"},
            },
            by="admin",
        ),
        Ask({"target_project_id": "$shut", "connection_id": "@connection"}, by="admin"),
    ],
    "POST /memory/items/{item_id}/action-items": [
        Ask(
            {
                "database_id": "@tasks",
                "items": [{"id": "$action", "title": "Do it", "values": VALUES}],
            },
            path="item_id=meeting",
            first=None,
        )
    ],
    "PUT /memory/items/{item_id}/summary/sources": [Ask({"source_ids": ["@hub_mirror"]})],
    "PUT /pages/{page_id}/summary/sources": [
        Ask({"source_ids": ["@fact"]}, path="page_id=hub_page")
    ],
    "POST /memory/review/decisions": [
        Ask({"decisions": [{"decision": "approve", "item_id": "@fact"}]})
    ],
    "POST /memory/contradictions/{contradiction_id}/resolve": [
        Ask(
            {
                "resolution": "keep",
                "winner_id": "@fact",
                "revisions": ["$first", "$second"],
            },
            path="contradiction_id=contradiction",
            first=pair_revisions,
        )
    ],
    "POST /me/memory": [Ask({"workspace_id": "@acme", "text": "I like tea"})],
    # Comments.
    "POST /comment-threads": [
        Ask({"target_type": "page", "target_id": "@hub", "body": MENTIONS}),
        Ask({"target_type": "memory_item", "target_id": "@fact", "body": [TEXT]}),
        # Chosen by who opens the thread, so that a second attempt does not open two: an id
        # that is taken cannot be given again, whoever took it.
        Ask(
            {"id": "@thread", "target_type": "page", "target_id": "$hub", "body": [TEXT]},
            told="private_thread row_thread deal_thread",
            refused=409,
        ),
    ],
    "POST /comment-threads/{thread_id}/comments": [Ask({"body": MENTIONS})],
    "POST /pages/{page_id}/suggestions": [
        Ask(
            {"block_id": "$own_block", "markdown": "Better", "note": MENTIONS},
            path="page_id=hub_page",
        )
    ],
    "PATCH /comments/{comment_id}": [Ask({"body": MENTIONS}, path="comment_id=own_comment")],
    # Databases.
    "PUT /databases/{database_id}/forms/{view_id}": [
        Ask(
            {
                "enabled": True,
                "fields": [
                    {"property_id": "title", "property_type": "title", "label": "Title"},
                    {
                        "property_id": "$tasks_status",
                        "property_type": "status",
                        "option_ids": ["$tasks_done"],
                    },
                    {
                        "property_id": "@tasks_text",
                        "property_type": "text",
                        "show_when": {"property_id": "@tasks_status", "values": ["$tasks_done"]},
                    },
                ],
                "notify_user_ids": ["@editor"],
            },
            path="view_id=task_form",
        )
    ],
    "POST /database-forms/{view_id}/submissions": [
        Ask({"values": {"title": "New", "@tasks_text": "x"}}, path="view_id=open_form")
    ],
    "POST /public/forms/{token}/submissions": [
        Ask({"values": {"title": "New", "@cases_note": "x"}}, path="token=public_form", refused=422)
    ],
    "POST /projects/{project_id}/databases": [
        Ask({"title": "New", "parent_id": "@hub", "properties": COLUMNS[:1]})
    ],
    "POST /projects/{project_id}/databases/synced": [
        Ask({"connection_id": "@connection", "item_types": ["issue"], "parent_id": "@hub"})
    ],
    "POST /projects/{project_id}/databases/from-preset": [
        Ask({"preset": "crm", "parent_id": "@hub"})
    ],
    "PATCH /databases/{database_id}": [
        Ask({"restricted_by": ["@tasks_person"]}, by="admin"),
        Ask({"restricted_to": ["@owner"]}, by="admin", path="database_id=secret_database"),
        Ask({"task_settings": {"assigned_property": "@tasks_person"}}),
        Ask({"task_settings": {"done_property": "@tasks_status", "done_option": "$tasks_done"}}),
    ],
    "POST /databases/{database_id}/properties": [
        *(Ask(column) for column in COLUMNS),
        Ask({"name": "Before", "type": "text", "before_id": "@tasks_text"}),
    ],
    "PATCH /databases/{database_id}/properties/{property_id}": [
        Ask({"config": {"database_id": "@cases"}}, path="property_id=tasks_case"),
        Ask({"config": ROLLUP}, path="property_id=rollup_shown"),
    ],
    "POST /databases/{database_id}/properties/{property_id}/move": [
        Ask({"before_id": "@tasks_case"}, path="property_id=tasks_text")
    ],
    "POST /databases/{database_id}/properties/{property_id}/fill": [
        Ask({"row_ids": ["@task", "@next_task"]}, path="property_id=filled")
    ],
    "POST /databases/{database_id}/properties/{property_id}/convert": [
        Ask(
            {"type": "relation", "config": {"database_id": "@cases"}, "dry_run": True},
            path="property_id=tasks_text",
        )
    ],
    "POST /databases/{database_id}/views": [
        Ask({"name": "New", "page_id": "@hub", "source_view_id": "@task_view"}),
        Ask(
            {
                "name": "New",
                "layout": "board",
                "config": {
                    "filter": {"and": [FILTER, BY_CASE]},
                    "sorts": [{"property": "@tasks_text", "direction": "ascending"}],
                    "group_by": "@tasks_status",
                },
            }
        ),
    ],
    "PATCH /database-views/{view_id}": [
        Ask(
            {
                "config": {
                    "filter": {"and": [FILTER, BY_CASE]},
                    "sorts": [{"property": "@tasks_text", "direction": "ascending"}],
                },
                "filter_revision": "$filters",
                "schema_version": "$schema",
            },
            first=view_version,
        ),
        Ask(
            {
                "set_property_visibility": {
                    "property_id": "@tasks_text",
                    "visible": True,
                    "before_id": "@tasks_case",
                }
            }
        ),
        Ask({"move_visible_property": {"property_id": "@tasks_text", "before_id": "@tasks_case"}}),
        Ask({"set_property_width": {"property_id": "@tasks_text", "width": 200}}),
        Ask({"set_property_wrap_limit": {"property_id": "@tasks_text", "limit": 2}}),
    ],
    "POST /database-views/{view_id}/move": [Ask({"before_id": "@task_view"})],
    "POST /databases/{database_id}/query": [
        Ask(QUERY),
        Ask({"within": {"property": "@tasks_status", "key": None}}),
        Ask({"roots_by": "@tasks_parent"}),
    ],
    "POST /databases/{database_id}/queries": [
        Ask({"queries": [QUERY]}),
        Ask({"queries": [{"within": {"property": "@tasks_status", "key": None}}]}),
        Ask({"queries": [{"roots_by": "@tasks_parent"}]}),
    ],
    "POST /databases/{database_id}/calculations": [
        Ask({k: v for k, v in QUERY.items() if k != "sorts"}),
        Ask({"within": {"property": "@tasks_status", "key": None}}),
    ],
    "POST /databases/{database_id}/rows": [
        Ask({"title": "New", "values": VALUES}),
        Ask({"title": "New", "template_id": "@task_template", "before_id": "@next_task"}),
    ],
    "PATCH /database-rows/{row_id}": [
        Ask({"base_version": "$version", "values": VALUES}, first=row_version)
    ],
    "POST /database-rows/{row_id}/move": [
        Ask({"before_id": "@last_task"}),
        Ask({"after_id": "@last_task"}),
    ],
    "POST /database-rows/{row_id}/carry-over": [Ask({"into_id": "@next_task"})],
    "POST /databases/{database_id}/rows/spreadsheet": [
        Ask(
            {
                "cells": [
                    {
                        "row_id": "@task",
                        "property_id": "@tasks_text",
                        "expected_version": "$version",
                        "expected_value": None,
                        "value": "x",
                        "sources": [0],
                    }
                ],
                "sources": [
                    {
                        "row_id": "@next_task",
                        "property_id": "@tasks_text",
                        "expected_version": 1,
                        "level_rank": 0,
                        "expected_value": None,
                    }
                ],
            },
            first=row_version,
        ),
        Ask(
            {
                "cells": [{"append_index": 0, "property_id": "title", "value": "New"}],
                "defaults": VALUES,
                "placement": {"after_id": "@next_task", "row_id": "$fresh"},
            }
        ),
        Ask(
            {
                "cells": [{"append_index": 0, "property_id": "title", "value": "New"}],
                "placement": {"before_id": "@next_task", "row_id": "$fresh"},
            }
        ),
        Ask(
            {
                "cells": [{"append_index": 0, "property_id": "title", "value": "New"}],
                "placement": {"row_id": "@fresh_row"},
            }
        ),
    ],
    # Of the database that has a hidden row beside the open one, and rules on a status.
    "POST /databases/{database_id}/rows/moves": [
        Ask({"row_ids": ["@open_row"]}, path="database_id=cases"),
        Ask({"row_ids": ["@open_row"]}, by="editor", path="database_id=cases"),
    ],
    "POST /databases/{database_id}/rows/bulk-update": [
        Ask({"row_ids": ["@task", "@next_task"], "values": VALUES})
    ],
    "POST /databases/{database_id}/rows/merge": [
        Ask({"keep_id": "@next_task", "row_ids": ["@next_task", "@last_task"]}),
    ],
    "POST /databases/{database_id}/rows/bulk-trash": [Ask({"row_ids": ["@task", "@next_task"]})],
    "POST /databases/{database_id}/rows/bulk-restore": [Ask({"row_ids": ["@open_trashed_row"]})],
    "POST /databases/{database_id}/templates": [Ask({"name": "New", "values": VALUES})],
    "POST /database-rows/{row_id}/template": [Ask({"template_id": "@task_template"})],
    "PATCH /database-templates/{template_id}": [
        Ask({"values": VALUES}, path="template_id=task_template")
    ],
    "POST /databases/{database_id}/import": [
        Ask({"csv": "Title,Who\nOne,Ann\n", "people": {"Ann": "@editor"}})
    ],
    "POST /messages/{message_id}/rows": [
        Ask({"database_id": "@tasks", "template_id": "@task_template", "values": VALUES})
    ],
    # Lists of a person.
    "POST /workspaces/{workspace_id}/exports": [Ask({"project_id": "@general"}, by="admin")],
    "POST /workspaces/{workspace_id}/favourites": [
        Ask({"kind": "project", "target_id": "@general"}),
        Ask({"kind": "page", "target_id": "@below"}),
        Ask({"kind": "whiteboard", "target_id": "@board"}),
        Ask({"kind": "conversation", "target_id": "@channel"}),
    ],
    "PUT /workspaces/{workspace_id}/favourites/order": [
        # Kept from when they were read, and put in order with the others: nothing says so.
        Ask(
            {"items": [{"kind": "page", "target_id": "@below"}]},
            told="child row_page deal",
        )
    ],
    "POST /me/home/briefing/summary": [Ask({"snoozed": ["@task"]}, how="params")],
    "PUT /workspaces/{workspace_id}/sidebar": [Ask(SIDEBAR)],
    "PUT /me/sidebar": [Ask(SIDEBAR)],
    "PATCH /notifications/settings": [Ask({"briefing_hidden_projects": ["@general"]})],
    "POST /notifications/read": [
        Ask({name: ref})
        for name, ref in (
            ("workspace_id", "@acme"),
            ("conversation_id", "@channel"),
            ("page_id", "@hub"),
            ("thread_id", "@thread"),
            ("target_id", "@fact"),
        )
    ],
    "POST /messaging/notifications/read": [
        Ask({"workspace_id": "@acme"}),
        Ask({"conversation_id": "@channel"}),
        Ask({"thread_root_id": "@message"}),
        Ask({"message_id": "@message"}),
    ],
    "PUT /auth/me/meeting-link": [
        Ask({"url": "https://meet.example.com/a", "workspace_id": "@acme"})
    ],
    # Files.
    "POST /projects/{project_id}/files/trash": [Ask({"ids": ["@own_file"]})],
    "POST /projects/{project_id}/files/restore": [Ask({"ids": ["@own_file"]}, first=own_file_away)],
    "POST /projects/{project_id}/files/{file_id}/insert": [
        Ask({"page_id": "@hub"}, path="file_id=own_file")
    ],
    "POST /projects/{project_id}/attachments": [Ask({"page_id": "@hub"}, how="data")],
    "POST /projects/{project_id}/imports": [
        Ask({"parent_page_id": "@hub"}, how="data", content=ARCHIVE)
    ],
    "PATCH /imports/{import_id}": [
        Ask({"parent_page_id": "@hub"}, path="import_id=waiting_import")
    ],
    # Messages.
    "POST /workspaces/{workspace_id}/direct-conversations": [Ask({"user_ids": ["@editor"]})],
    "POST /conversations/{conversation_id}/can-read": [Ask({"user_ids": ["@editor"]})],
    "POST /global-messages/direct": [
        Ask({"user_ids": ["@editor"], "current_workspace_id": "@acme"})
    ],
    "POST /conversations/{conversation_id}/messages": [
        Ask({"body": "Hello", "attachment_ids": ["@own_upload"]}),
        Ask(MESSAGE),
    ],
    "POST /global-messages/conversations/{conversation_id}/messages": [
        Ask({"body": "Hello", "attachment_ids": ["@own_upload"]}),
        Ask(
            {
                "body": "Hello",
                "attachment_ids": ["$own_upload"],
                "attachment_conversation_id": "@channel",
            }
        ),
        Ask(MESSAGE),
    ],
    "POST /conversations/{conversation_id}/scheduled-messages": [
        Ask({"body": "Hello", "send_at": LATER, "attachment_ids": ["@own_upload"]}),
        Ask(MESSAGE | {"send_at": LATER}),
    ],
    "POST /global-messages/conversations/{conversation_id}/scheduled-messages": [
        Ask(
            {
                "body": "Hello",
                "send_at": LATER,
                "attachment_ids": ["@own_upload"],
                "attachment_conversation_id": "@channel",
            }
        ),
        Ask(MESSAGE | {"send_at": LATER}),
    ],
    "PATCH /scheduled-messages/{scheduled_id}": [
        Ask({"attachment_ids": ["@own_upload"]}, path="scheduled_id=own_scheduled")
    ],
    "POST /global-messages/conversations/{conversation_id}/catch-up": [Ask({"since": "@message"})],
    "POST /messages/{message_id}/forward": [Ask({"conversation_id": "@other_channel"})],
    "POST /conversations/{conversation_id}/polls": [
        Ask({"question": "When?", "options": ["Now", "Then"], "thread_root_id": "@message"})
    ],
    "POST /conversations/{conversation_id}/read": [Ask({"message_id": "@message"})],
    "POST /conversations/{conversation_id}/unread": [Ask({"message_id": "@message"})],
    "POST /conversations/{conversation_id}/typing": [Ask({"thread_root_id": "@message"})],
    "POST /conversations/{conversation_id}/calls": [
        Ask({"thread_root_id": "@message"}, first=with_calls)
    ],
    "POST /conversations/{conversation_id}/commands": [
        Ask(
            {"text": "/deploy now", "thread_root_id": "@other_message"},
            path="conversation_id=other_channel",
        )
    ],
    "POST /message-references": [Ask({"message_ids": ["@message"]})],
    "POST /workspaces/{workspace_id}/guests": [
        Ask({"emails": ["new@example.com"], "conversation_ids": ["@channel"]}, by="owner")
    ],
    "POST /workspaces/{workspace_id}/mention-groups": [
        Ask({"name": "others", "member_ids": ["@editor"]}, by="admin")
    ],
    "PUT /workspaces/{workspace_id}/mention-groups/{group_id}": [
        Ask({"name": "others", "member_ids": ["@editor"]}, by="admin", path="group_id=helpers"),
        # Not what the group is now, whoever is named.
        Ask(
            {
                "name": "others",
                "member_ids": ["$editor"],
                "before": {"name": "others", "member_ids": ["@owner"]},
            },
            by="admin",
            path="group_id=helpers",
            refused=409,
        ),
    ],
    # Pages and whiteboards.
    "POST /projects/{project_id}/pages": [Ask({"title": "New", "parent_id": "@hub"})],
    "PUT /pages/{page_id}/privacy": [
        Ask({"mode": "members", "member_ids": ["@editor"]}, by="owner", path="page_id=own_private")
    ],
    "PUT /pages/{page_id}/owner": [Ask({"owner_id": "@editor"}, path="page_id=hub_page")],
    "POST /pages/{page_id}/move": [
        Ask({"parent_id": "@after", "before_id": None}),
        Ask({"parent_id": "@hub", "before_id": "@hub_page"}),
        Ask({"parent_id": None, "project_id": "@shut"}, by="owner"),
    ],
    "PUT /projects/{project_id}/home": [Ask({"page_id": "@hub"}, by="admin")],
    "POST /pages/{page_id}/writing/check": [
        Ask(
            {"project_id": "@general", "level_rank": "$level", "item_ids": ["@hub_mirror"]},
            path="page_id=hub_page",
            first=page_level,
        )
    ],
    "POST /pages/{page_id}/link-preview": [Ask({"url": "http://localhost:5180/pages/@hub"})],
    "POST /reports": [
        Ask({"kind": "page", "target_id": "@hub", "reason": "spam"}),
        Ask({"kind": "message", "target_id": "@message", "reason": "spam"}),
        Ask(
            {
                "kind": "person",
                "target_id": "@editor",
                "workspace_id": "@acme",
                "reason": "spam",
            }
        ),
    ],
    "POST /access-requests": [
        Ask({"path": "/pages/@hub"}),
        Ask({"path": "/projects/@general"}),
    ],
    "POST /access-requests/{request_id}/answer": [
        Ask(
            {"answer": "group", "shown": "$shown", "group_id": "@keys"},
            by="owner",
            path="request_id=secret_request",
            # What changes is shown before it is confirmed.
            refused=409,
        )
    ],
    "POST /pages/{page_id}/public-link": [
        Ask(PUBLISHED, by="editor", path="page_id=hub_page"),
        # Files of a page without any: refused with a new preview, whichever they are.
        Ask(
            PUBLISHED | {"attachment_ids": ["@own_file"]},
            by="editor",
            path="page_id=hub_page",
            refused=409,
        ),
    ],
    "PATCH /pages/{page_id}/public-link": [
        Ask(PUBLISHED | {"resume": True}, by="editor", path="page_id=hub_page", first=published),
        Ask(
            PUBLISHED | {"resume": True, "attachment_ids": ["@own_file"]},
            by="editor",
            path="page_id=hub_page",
            first=published,
            refused=409,
        ),
    ],
    "POST /projects/{project_id}/site/preview": [
        Ask({"slug": "new", "title": "New", "level_rank": 0, "root_id": "@hub"}, by="editor"),
        Ask(
            {"slug": "new", "title": "New", "level_rank": 0, "excluded_ids": ["@hub"]}, by="editor"
        ),
    ],
    "PUT /projects/{project_id}/site": [
        Ask(
            {
                "settings": SITE | {"root_id": "@hub", "excluded_ids": ["@below"]},
                "preview": "$preview",
                "confirm": True,
            },
            by="editor",
            first=site_preview,
        )
    ],
    "POST /synced-blocks/{block_id}/detach": [
        # The page does not show the block: what is asked first is who reads both.
        Ask({"page_id": "@hub_page", "container_id": "x", "base_version": 1}, refused=409)
    ],
    "POST /projects/{project_id}/pages/from-template": [
        Ask({"template_id": "$page_template", "parent_id": "@hub"}),
        Ask({"template_id": "@page_template"}),
    ],
    "POST /projects/{project_id}/whiteboards": [Ask({"title": "New", "parent_page_id": "@hub"})],
    "POST /whiteboards/{whiteboard_id}/move": [
        Ask({"parent_page_id": "@after"}),
        Ask({"parent_page_id": "$hub", "before_id": "@next_board"}, path="whiteboard_id=own_board"),
        Ask({"project_id": "@shut"}),
    ],
    "PUT /whiteboards/{whiteboard_id}/scene": [
        Ask(
            {
                "base_version": "$version",
                "elements": [card("page", "@hub"), card("whiteboard", "@new_board")],
                "files": {"one": {"attachmentId": "@board_image", "mimeType": "image/png"}},
            },
            first=scene_version,
        )
    ],
    # Skills.
    "POST /skills/{skill_id}/propose": [
        Ask({"reviewer_id": "@owner"}, by="author", path="skill_id=draft_skill")
    ],
    "POST /skills/{skill_id}/rollback": [
        Ask({"version_id": "@skill_version", "reviewer_id": "@owner"}, by="author", refused=409)
    ],
    "POST /skills/{skill_id}/duplicate": [Ask({"project_id": "@shut"})],
    # People and settings.
    "PATCH /workspaces/{workspace_id}/settings": [
        Ask({"call_database_id": "@tasks"}, by="owner"),
        Ask({"export": "groups", "allowed_groups": {"export": ["@partners"]}}, by="owner"),
    ],
    "POST /workspaces/{workspace_id}/settings/preview": [
        Ask({"call_database_id": "@tasks"}, by="owner"),
        Ask({"export": "groups", "allowed_groups": {"export": ["@partners"]}}, by="owner"),
    ],
    "PATCH /workspaces/{workspace_id}/members/{user_id}": [
        Ask(
            {"all_projects": False, "projects": [{"project_id": "@general"}]},
            by="admin",
            path="user_id=viewer",
        ),
        # Not what the person reaches now, whatever is named.
        Ask(
            {
                "all_projects": False,
                "before": {
                    "all_projects": False,
                    "projects": [{"project_id": "@general"}],
                    "open_projects": ["@general"],
                },
            },
            by="admin",
            path="user_id=viewer",
            refused=409,
        ),
    ],
    "POST /workspaces/{workspace_id}/groups": [
        Ask({"name": "New", "user_ids": ["@editor"]}, by="admin")
    ],
    "POST /workspaces/{workspace_id}/groups/{group_id}/preview": [
        Ask(
            {
                "name": "$group",
                "people": [{"user_id": "@editor"}],
                "projects": [{"project_id": "@general", "role": "editor"}],
                "revision": "$revision",
            },
            by="admin",
            path="group_id=partners",
            first=group_state,
        )
    ],
    "PUT /workspaces/{workspace_id}/groups/{group_id}": [
        Ask(
            {
                "name": "$group",
                "people": [{"user_id": "@editor"}],
                "projects": [{"project_id": "@general", "role": "editor"}],
                "revision": "$revision",
            },
            by="admin",
            path="group_id=partners",
            first=group_state,
            refused=409,
        )
    ],
    "POST /workspaces/{workspace_id}/invites": [
        Ask({"email": "new@example.com", **INVITED}, by="admin")
    ],
    "POST /workspaces/{workspace_id}/invites/bulk": [
        Ask({"emails": ["new@example.com"], **INVITED}, by="admin")
    ],
    "POST /workspaces/{workspace_id}/invites/preview": [Ask(INVITED, by="admin")],
    "DELETE /workspaces/{workspace_id}/invites/{invite_id}": [
        Ask({"reassign_to": "@editor"}, by="admin", path="invite_id=invite_id", how="params")
    ],
    "POST /workspaces/{workspace_id}/projects": [
        Ask(
            {"name": "New", "default_level_rank": 0, "template": {"id": "@project_template"}},
            by="admin",
        )
    ],
    "POST /projects/{project_id}/merge-into": [
        Ask(
            {"target_project_id": "@general", "confirm_name": "Shut"},
            by="owner",
            path="project_id=shut",
        ),
        Ask(
            {"target_workspace_id": "@other", "confirm_name": "Shut"},
            by="owner",
            path="project_id=shut",
        ),
    ],
    "POST /projects/{project_id}/members": [
        Ask({"user_id": "@viewer"}, by="admin", path="project_id=secret")
    ],
    "POST /trash/{kind}/{target_id}": [
        Ask(
            {"name": "General", "new_default_project_id": "@shut"},
            by="owner",
            path="kind=project target_id=general",
        )
    ],
    "PATCH /atlassian-imports/{import_id}": [
        # The first person of an invented wiki has this key.
        Ask({"people": {f"{1:032x}": "@author"}}, by="owner", path="import_id=waiting_atlassian"),
        Ask({"groups": {"crew": "@partners"}}, by="owner", path="import_id=waiting_atlassian"),
    ],
    "PATCH /slack-imports/{import_id}": [
        Ask({"people": {"U1": "@author"}}, by="owner", path="import_id=waiting_slack"),
        Ask(
            {"channels": {"G9": {"project_id": "@general", "level_rank": 0}}},
            by="owner",
            path="import_id=waiting_slack",
        ),
    ],
}


# --- What the address of a request can name ----------------------------------

# The hidden ids of a parameter, beside those of the kind of what stands there in ``PATH``.
HIDDEN = {
    "attachment_id": "row_file deal_file closed_file foreign_file",
    "comment_id": "private_comment",
    "connection_id": "author_connection foreign_connection",
    "contradiction_id": "private_contradiction row_contradiction deal_contradiction",
    "conversation_id": "deal_channel",
    "fact_id": "private_fact foreign_item",
    "file_id": "row_file closed_file foreign_file",
    "grant_id": "grant_given grant_tasks",
    "group_id": "foreign_group",
    "import_id": "slack_import import atlassian_import",
    "item_id": "row_fact deal_mirror",
    "page_id": "private_html imported deal_page",
    "property_id": "deals_note foreign_property",
    "report_id": "report",
    "request_id": "private_request",
    "revision_id": "private_first row_first deal_first",
    "rule_id": "private_rule row_rule deal_rule deals_rule foreign_rule",
    "skill_id": "level_skill foreign_skill",
    "target_id": "secret_page foreign_page foreign_project",
    "template_id": "deals_template foreign_template author_page_template foreign_project_template",
    "unrouted_id": "secret_item",
    "user_id": "foreign_person",
    "view_id": "deals_view deals_form foreign_view",
    "webhook_id": "secret_webhook foreign_webhook closed_webhook",
    "workspace_id": "other elsewhere",
}
READERS |= {
    "private_comment": OWN,
    "private_contradiction": OWN,
    "row_contradiction": ROW,
    "deal_contradiction": ROW,
    "grant_given": {"guest"},
    "grant_tasks": {"guest"},
    "import": ROW,
    "slack_import": {"owner"},
    # Any admin may take it out; the rest of it is of who started it.
    "atlassian_import": MANAGERS,
    "private_first": OWN,
    "row_first": ROW,
    "deal_first": ROW,
    "closed_webhook": OWN | MANAGERS,
}
# What is sent where the first request of ``ASKS`` is none: the rest needs nothing.
TITLED = {"title": "New"}
REVISED = {"expected_updated_at": "2026-12-01T00:00:00Z"}
DECIDED = {"content_hash": "0" * 64}
SAID = {"text": "New"}
SENT: dict[str, Ask] = {
    "POST /databases/{database_id}/properties/{property_id}/undo-conversion": Ask(
        {"undo_id": "$fresh"}
    ),
    "POST /pages/{page_id}/revisions/{revision_id}/restore-block": Ask(
        {"block_id": "x", "base_version": 1}
    ),
    "POST /trash/{kind}/{target_id}/restore": Ask({}, path="kind=project", by="owner"),
    "POST /memory/reports/{report_id}/resolve": Ask({"resolution": "dismissed"}),
    "PUT /agents/{agent_id}/enabled": Ask({"enabled": True}),
    "PUT /agents/{agent_id}/budget": Ask({"monthly_budget_usd": 1}),
    "PUT /projects/{project_id}/files/{file_id}/level": Ask({"level_rank": 10}),
    "POST /shared-pages/{grant_id}/pages/{page_id}/discussions": Ask(SAID),
    "POST /shared-pages/{grant_id}/pages/{page_id}/discussions/{thread_id}/replies": Ask(SAID),
    "POST /me/inbox/facts/{fact_id}/review": Ask({"decision": "approve"} | REVISED),
    "PATCH /ask/conversations/{conversation_id}": Ask(TITLED),
    "PUT /ask/conversations/{conversation_id}/turns/{turn_id}/feedback": Ask(
        {"vote": "up"}, path="conversation_id=ask_limited turn_id=turn"
    ),
    "PUT /automation-rules/{rule_id}/waiting-items": Ask({"latest": 1}),
    "POST /comment-threads/{thread_id}/anchor": Ask({"block_id": "x", "start": 0, "end": 1}),
    "DELETE /connections/{connection_id}": Ask({"items": "keep"}, how="params"),
    "DELETE /connections/{connection_id}/routing-rules/{rule_id}": Ask(
        REVISED, how="params", path="rule_id=routing_rule"
    ),
    "POST /connections/{connection_id}/routing-rules/{rule_id}/accept": Ask(
        REVISED, how="params", path="rule_id=routing_rule"
    ),
    "POST /unrouted-items/{unrouted_id}/file": Ask({"project_id": "$general"}),
    "PATCH /databases/{database_id}/forms/{view_id}/accepting": Ask({"enabled": True}),
    "POST /databases/{database_id}/forms/{view_id}/public-link": Ask(
        {"confirm": True, "digest": "0" * 64}
    ),
    "POST /database-views/{view_id}/duplicate": Ask({"name": "New"}),
    "PUT /html-pages/{page_id}/source": Ask({"html": "<p>x</p>", "base_revision": 0}),
    "PUT /memory/items/{item_id}/level": Ask({"level_rank": 10}),
    "PUT /memory/items/{item_id}/verified": Ask({"verified": True}),
    "POST /memory/items/{item_id}/confirm": Ask({"revision": "x"}),
    "POST /memory/items/{item_id}/review": Ask({"decision": "approve"}),
    "POST /memory/items/{item_id}/reports": Ask({"reason": "wrong"}),
    "PATCH /me/memory/{item_id}": Ask(SAID),
    "PUT /messages/{message_id}/reminder": Ask({"due_at": LATER}),
    "POST /messages/{message_id}/translation": Ask({"language": "en"}),
    "POST /conversations/{conversation_id}/attachments": Ask({}, how="data"),
    "PUT /skill-versions/{version_id}/seen": Ask(
        {"path": "SKILL.md", "sha256": "0" * 64, "old_sha256": None}
    ),
    "POST /skill-versions/{version_id}/comments": Ask(
        {"revision": 1, "path": "SKILL.md", "body": "x"}
    ),
    "POST /skill-versions/{version_id}/approve": Ask(DECIDED),
    "POST /skill-versions/{version_id}/request-changes": Ask(DECIDED),
    "PUT /synced-blocks/{block_id}": Ask({"base_version": 1, "lines": ["x"]}),
    "POST /synced-blocks/{block_id}/revisions/{revision_id}/restore": Ask({"base_version": 1}),
    "POST /pages/{page_id}/templates": Ask({"name": "New"}),
}
