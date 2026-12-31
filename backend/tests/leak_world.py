"""A company where every name, title, text and file carries a word of its own.

Content reserved to some people is first open and used everywhere it can be (links, cards,
relations, messages, notifications, favourites, templates), then closed. ``Hidden`` knows who
may read each word and each id, so a test can look for them in whatever a person receives.
"""

import json
import re
import uuid
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.agents.models import AgentRun
from syna.atlassian_import.models import AtlassianObject
from syna.contradictions.models import FactContradiction, Relation
from syna.contradictions.service import text_revision
from syna.databases.models import DatabaseRowChange
from syna.db import SessionLocal
from syna.memory.content import Author, SourceItem
from syna.memory.models import MemoryItem, MemoryKind
from syna.memory.service import upsert_source_item
from syna.reports import service as reporting
from syna.reports.models import ContentReport
from syna.requests import asking
from syna.requests.models import AccessRequest
from syna.workspaces.models import GroupMember, ProjectMember

from . import atlassian_api as atlassian
from . import slack_support as slack
from . import test_claude_code as claude_code
from . import test_exports as exports
from . import test_skills as skills
from . import test_synced_blocks as synced_blocks
from .agents_support import create_agent
from .atlassian_support import FakeConfluence
from .bot_support import add_bot, bot_token, install_bot
from .conftest import PASSWORD, Actor, Api, World
from .documents import make_zip
from .mcp_support import connect, ok
from .messaging import (
    add_member,
    create_channel,
    history,
    my_conversations,
    open_direct,
    post,
)
from .search_support import run_jobs
from .test_ask_proposals import _conversation as ask_conversation
from .test_avatar import jpeg
from .test_connections_engine import connect as connect_source
from .test_connections_engine import sync as sync_source
from .test_database_forms import publish as publish_form
from .test_database_view_block import view_block
from .test_emoji import png
from .test_gifs import gif
from .test_guests import invite_guest
from .test_imports import run_import
from .test_meeting_actions import meeting
from .test_meeting_prep import add_note
from .test_private_pages import change as change_privacy
from .test_sharing import allow, link_to, paragraph, store, t
from .test_sharing import publish as share
from .test_sites import SETTINGS
from .test_sites import publish as publish_site
from .test_whiteboard_cards import card, draw


async def send(
    actor: Actor | AsyncClient, method: str, url: str, body: object = None, **options
) -> dict | list:
    client = actor.client if isinstance(actor, Actor) else actor
    if body is not None:
        options["json"] = body
    response = await client.request(method, url, **options)
    assert response.is_success, (method, url, response.status_code, response.text)
    return response.json() if response.content else {}


@dataclass
class Hidden:
    """The words and ids that some people may not read, and who may."""

    words: dict[str, set[str]] = field(default_factory=dict)
    ids: dict[str, tuple[str, set[str]]] = field(default_factory=dict)

    def word(self, name: str, readers: Iterable[str]) -> str:
        """A word found nowhere else, which every tokenizer, slug and address keeps whole."""
        found = f"zq{name}zq"
        self.words[found] = set(readers)
        return found

    def id(self, name: str, value: str, readers: Iterable[str]) -> str:
        # What is read is compared in lower case, and the id of a property has both.
        self.ids[value.lower()] = (name, set(readers))
        return value

    def plain(self, value: str, readers: Iterable[str]) -> str:
        """A value that cannot be written as a word, such as an amount."""
        self.words[value] = set(readers)
        return value

    def reads_like(self, reader: str, person: str, *, but: tuple[str, ...]) -> None:
        """A credential of ``person``, which does not reach the names that start so."""
        named = [(word.removeprefix("zq"), readers) for word, readers in self.words.items()]
        for name, readers in named + list(self.ids.values()):
            if person in readers and not name.startswith(but):
                readers.add(reader)

    def seen(self, reader: str, text: str, *, given: str = "") -> set[str]:
        """What ``text`` tells ``reader`` beyond their access; ids in ``given`` (what was
        asked for) are no news to them."""
        text, given = text.lower(), given.lower()
        for written in SAID:
            text = text.replace(written, "")
        found = {word for word in self.words if word in text and reader not in self.words[word]}
        for value, (name, readers) in self.ids.items():
            if value in text and reader not in readers and value not in given:
                found.add(f"id of {name}")
        return found


MANAGERS = {"owner", "admin"}
#: The memory keeps what is said in a conversation as one text, with who said it. Who reads the
#: conversation reads that text, also when an external person no longer meets who wrote there.
SAID = ("**zqmovedzq** (", "thanks @zqmovedzq")


@dataclass
class LeakWorld:
    api: Api
    base: World
    hidden: Hidden
    people: dict[str, Actor]
    # The ids of what was made, by a short name.
    at: dict[str, str] = field(default_factory=dict)
    # Clients that are not a person signed in: tokens, a bot, nobody.
    others: dict[str, AsyncClient] = field(default_factory=dict)
    # The access tokens of some readers, for the clients of agents.
    tokens: dict[str, str] = field(default_factory=dict)

    def __getattr__(self, name: str) -> Actor:
        try:
            return self.__dict__["people"][name]
        except KeyError:
            raise AttributeError(name) from None

    @property
    def acme(self) -> str:
        return self.base.acme

    @property
    def general(self) -> str:
        return self.base.general

    @property
    def names(self) -> dict[str, str]:
        """What the tables of ``leak_routes`` call by name."""
        return self.at | {"general": self.general, "acme": self.acme}

    @property
    def readers(self) -> dict[str, AsyncClient]:
        return {name: actor.client for name, actor in self.people.items()} | self.others


async def set_member(world: World, actor: Actor, **fields) -> None:
    await send(world.owner, "PATCH", f"/workspaces/{world.acme}/members/{actor.id}", fields)


async def build_people(api: Api, base: World) -> dict[str, Actor]:
    owner, acme = base.owner, base.acme
    people = {name: getattr(base, name) for name in ("owner", "admin", "editor", "viewer")}
    people["outsider"] = base.outsider
    people["author"] = await api.join(owner, acme, "author@example.com", clearance_rank=30)
    people["limited"] = await api.join(owner, acme, "limited@example.com", clearance_rank=10)
    await set_member(
        base,
        people["limited"],
        all_projects=False,
        projects=[{"project_id": base.general, "role": None}],
    )
    people["leaver"] = await api.join(owner, acme, "leaver@example.com", clearance_rank=10)
    # Three whom the external person does not know: one always worked elsewhere, one did
    # everything somebody can do in General and went away, one is let in nowhere any more.
    for name, rank in (("distant", 0), ("moved", 10), ("paused", 10)):
        people[name] = await api.join(owner, acme, f"zq{name}zq@example.com", clearance_rank=rank)
    group = {"name": "Partners", "user_ids": [str(people["leaver"].id)]}
    group = await send(owner, "POST", f"/workspaces/{acme}/groups", group)
    opens = [{"project_id": base.general, "role": "editor"}]
    await change_group(base, group, projects=opens)
    link = await send(
        owner,
        "POST",
        f"/workspaces/{acme}/invites",
        {
            "email": "external@example.com",
            "role": "editor",
            "clearance_rank": 10,
            "all_projects": False,
            "is_external": True,
            "group_ids": [group["id"]],
        },
    )
    client = api.client()
    made = await send(
        client,
        "POST",
        f"/auth/invites/{link['token']}/accept",
        {"name": "External", "password": PASSWORD},
    )
    people["external"] = Actor(client, uuid.UUID(made["user"]["id"]), "external@example.com")
    return people


async def change_group(base: World, group: dict, **fields) -> dict:
    """What a group is after a change, confirmed."""
    url = f"/workspaces/{base.acme}/groups/{group['id']}"
    keys = ("name", "role", "clearance_rank", "people", "projects")
    body = {key: group[key] for key in keys if key in group} | fields
    body["revision"] = group["revision"]
    said = await send(base.owner, "POST", f"{url}/preview", body)
    return await send(base.owner, "PUT", url, {**body, "confirm": said["confirm"]})


async def mirror_of(page_id: str) -> str:
    async with SessionLocal() as session:
        mirrors = select(MemoryItem.id).where(MemoryItem.kind == MemoryKind.PAGE)
        return str(await session.scalar(mirrors.where(MemoryItem.external_id == page_id)))


async def go_elsewhere(world: LeakWorld) -> None:
    """Somebody works in General, everywhere a name is left, and is then moved to Beta with
    a colleague who was always there."""
    at, general, moved = world.at, world.general, world.moved
    everybody = {*world.readers, "guest", "bot"} - {"external", "nobody"}
    for name in ("distant", "moved", "paused"):
        world.hidden.word(name, everybody)
    page = at["moved_page"] = await page_of(moved, general, "Handover", parent_id=at["hub"])
    await store(page, paragraph(t("The dossier of the handover")))
    await send(moved, "PATCH", f"/pages/{page}", {"title": "Handover notes"})
    await send(moved, "POST", f"/pages/{page}/revisions", {"name": "Kept"})
    await send(moved, "POST", f"/pages/{page}/review")
    said = await comment_on(moved, page, {"type": "text", "text": "Ready"})
    at["moved_thread"] = said["thread"]["id"]
    mention = {"type": "userMention", "attrs": {"userId": str(moved.id)}}
    await comment_on(world.author, page, {"type": "text", "text": "Thank you "}, mention)
    await comment_on(moved, at["hub"], {"type": "text", "text": "See the handover"})
    await upload(moved, general, "handover.txt", b"dossier", page_id=page)
    task = await row_of(
        moved, at["tasks"], "Hand over", values={at["tasks_person"]: [str(moved.id)]}
    )
    at["named_mirror"] = await mirror_of(task)
    await send(moved, "POST", f"/pages/{task}/visits")
    channel = {"id": at["channel"]}
    await send(moved, "POST", f"/conversations/{at['channel']}/join")
    said = await post(moved, channel, "The dossier is ready")
    await post(world.author, channel, f"Thanks [[user:{moved.id}]]", thread_root_id=said["id"])
    await fact_of(moved, general, "The dossier was handed over", [])
    beta = [{"project_id": at["beta"], "role": None}]
    for name in ("distant", "moved"):
        await set_member(world.base, world.people[name], all_projects=False, projects=beta)
    group = {"name": "zqsalesgroupzq", "user_ids": [str(world.distant.id)]}
    group = await send(world.owner, "POST", f"/workspaces/{world.acme}/groups", group)
    world.hidden.word("salesgroup", everybody)
    beta = [{"project_id": at["beta"], "role": "editor"}]
    await change_group(world.base, group, projects=beta)
    # What an external person sees of General: a list of its people with the group they come
    # by, and a database given to somebody who is not there.
    group = {"name": "zqstaffgroupzq", "user_ids": [str(world.limited.id)]}
    group = await send(world.owner, "POST", f"/workspaces/{world.acme}/groups", group)
    world.hidden.word("staffgroup", everybody)
    await change_group(world.base, group, projects=[{"project_id": general, "role": "editor"}])
    added = {"user_id": str(world.paused.id), "role": "viewer"}
    await send(world.owner, "POST", f"/projects/{general}/members", added)
    await set_member(world.base, world.paused, status="suspended")
    await send(world.owner, "PUT", f"/pages/{at['tasks']}/grants/{world.distant.id}", {})


async def lose_a_group(world: LeakWorld) -> None:
    """Two readers had the reserved project by a group: one left it, the last day of the other
    went by and no job noticed."""
    editor, limited, secret = world.editor, world.limited, world.at["secret"]
    group = {"name": "Keys", "user_ids": [str(limited.id)]}
    group = await send(world.owner, "POST", f"/workspaces/{world.acme}/groups", group)
    group = await change_group(
        world.base, group, projects=[{"project_id": secret, "role": "editor"}]
    )
    await send(limited, "GET", f"/projects/{secret}")
    day = (datetime.now(UTC) + timedelta(days=2)).date().isoformat()
    people = [{"user_id": str(editor.id), "ends_on": day}]
    await change_group(world.base, group, people=people)
    await send(editor, "GET", f"/projects/{secret}")
    past = datetime.now(UTC) - timedelta(minutes=1)
    async with SessionLocal() as session:
        await session.execute(
            update(GroupMember).where(GroupMember.user_id == editor.id).values(ends_at=past)
        )
        await session.execute(
            update(ProjectMember)
            .where(
                ProjectMember.user_id == editor.id, ProjectMember.project_id == uuid.UUID(secret)
            )
            .values(valid_until=past)
        )
        await session.commit()


async def ask_for_access(world: LeakWorld) -> None:
    """Two people ask for what they cannot open: only who answers reads what they wrote."""
    asking.hourly.clear()
    for name, asker, path, told in (
        ("secret_request", "limited", f"/pages/{world.at['secret_page']}", {"owner", "admin"}),
        ("private_request", "editor", f"/pages/{world.at['private']}", {"author"}),
    ):
        note = world.hidden.word(name.replace("_", ""), {asker, *told})
        body = {"path": path, "note": f"For the {note}"}
        await send(world.people[asker], "POST", "/access-requests", body)
        await run_jobs()
        async with SessionLocal() as session:
            made = select(AccessRequest.id).order_by(AccessRequest.created_at.desc()).limit(1)
            world.at[name] = world.hidden.id(name, str(await session.scalar(made)), told)


async def report_a_page(world: LeakWorld) -> None:
    """Only who manages the workspace reads what a report says, and that there is one."""
    reporting.hourly.clear()
    note = world.hidden.word("reportnote", {"editor", *MANAGERS})
    body = {"kind": "page", "target_id": world.at["hub"], "reason": "spam", "note": note}
    await send(world.people["editor"], "POST", "/reports", body)
    async with SessionLocal() as session:
        made = str(await session.scalar(select(ContentReport.id)))
    world.at["report"] = world.hidden.id("report", made, MANAGERS)


async def review_accesses(world: LeakWorld) -> None:
    """The names of the groups, of the private projects and of their people are in its lists."""
    path = f"/workspaces/{world.acme}/access-reviews"
    made = await send(world.owner, "POST", path)
    world.at["access_review"] = world.hidden.id(
        "access_review", made["reviews"][0]["id"], {"owner"}
    )


async def upload(actor: Actor, project_id: str, name: str, content: bytes, **data) -> dict:
    return await send(
        actor,
        "POST",
        f"/projects/{project_id}/attachments",
        files={"file": (name, content, "text/plain")},
        data={key: str(value) for key, value in data.items()},
    )


async def give(world: LeakWorld) -> None:
    """A page of General is shared with the guest, without what is below it, and a database
    whose rows are related to what is reserved."""
    at, hidden, owner = world.at, world.hidden, world.owner
    general = {"owner", "admin", "author", "editor", "viewer", "limited", "external", "moved"}
    at["given"] = await page_of(
        owner, world.general, hidden.word("giventitle", {*general, "guest"})
    )
    at["not_given"] = await page_of(
        owner, world.general, hidden.word("notgiven", general), parent_id=at["given"]
    )
    hidden.id("given", at["given"], {*general, "guest"})
    hidden.id("not_given", at["not_given"], general)
    at["given_file"] = (
        await upload(owner, world.general, "terms.txt", b"terms", page_id=at["given"])
    )["id"]
    names = ("not_given", "private", "row", "deal", "deals", "level_page", "secret_page")
    await store(
        at["given"],
        paragraph(t(f"{hidden.word('giventext', {*general, 'guest'})} dossier")),
        paragraph(*(link_to(at[name]) for name in names)),
        view_block(at["deals"]),
        view_block(at["cases"]),
        file_block(at["given_file"], "terms.txt"),
    )
    for name in ("given", "tasks"):
        grant = f"/pages/{at[name]}/grants/{world.guest.id}"
        await send(owner, "PUT", grant, {"access": "comment"})
    for shared in await send(world.guest, "GET", "/shared-pages"):
        name = "given" if shared["page_id"] == at["given"] else "tasks"
        at[f"grant_{name}"] = shared["id"]


def file_block(attachment_id: str, name: str) -> dict:
    url = f"/api/v1/attachments/{attachment_id}/content"
    return {
        "type": "blockContainer",
        "attrs": {"id": str(uuid.uuid4())},
        "content": [{"type": "file", "attrs": {"url": url, "name": name}}],
    }


async def page_of(actor: Actor, project_id: str, title: str, **fields) -> str:
    fields = {"level_rank": 0, **fields}
    return (await send(actor, "POST", f"/projects/{project_id}/pages", {"title": title, **fields}))[
        "id"
    ]


async def property_of(actor: Actor, database: str, name: str, type: str, **config) -> str:
    body = {"name": name, "type": type, "config": config}
    return (await send(actor, "POST", f"/databases/{database}/properties", body))["id"]


async def row_of(actor: Actor, database: str, title: str, **fields) -> str:
    body = {"title": title, **fields}
    return (await send(actor, "POST", f"/databases/{database}/rows", body))["id"]


async def comment_on(actor: Actor, page_id: str, *body: dict) -> dict:
    thread = {"target_type": "page", "target_id": page_id, "body": list(body)}
    return await send(actor, "POST", "/comment-threads", thread)


async def build_closed(world: LeakWorld) -> None:
    """What will be reserved to some people, while everybody in General still reads it."""
    at, hidden, general = world.at, world.hidden, world.general
    author, owner = world.author, world.owner
    own, row = {"author"}, {"author"} | MANAGERS

    # A page the author will keep for themselves, with all that a page can hold.
    at["hub"] = await page_of(author, general, "Hub")
    at["private"] = await page_of(
        author, general, hidden.word("privtitle", own), parent_id=at["hub"]
    )
    at["child"] = await page_of(
        author, general, hidden.word("privchild", own), parent_id=at["private"]
    )
    # A database whose rows are read by who they are assigned to.
    at["cases"] = (
        await send(
            author,
            "POST",
            f"/projects/{general}/databases",
            {"title": "Cases", "level_rank": 0, "parent_id": at["hub"]},
        )
    )["id"]
    at["cases_owner"] = await property_of(author, at["cases"], "Owner", "person")
    at["cases_note"] = await property_of(author, at["cases"], "Note", "text")
    at["cases_due"] = await property_of(author, at["cases"], "Due", "date")
    at["cases_amount"] = await property_of(author, at["cases"], "Amount", "number")
    at["cases_files"] = await property_of(author, at["cases"], "Files", "files")
    at["row"] = await row_of(
        owner,
        at["cases"],
        hidden.word("rowtitle", row),
        values={
            at["cases_owner"]: [str(author.id)],
            at["cases_note"]: hidden.word("rowvalue", row),
            at["cases_due"]: {"start": "2026-12-01"},
            at["cases_amount"]: int(hidden.plain("730199551", row)),
        },
    )
    row_file = hidden.word("rowfile", row)
    at["row_file"] = (await upload(owner, general, f"{row_file}.txt", b"terms", page_id=at["row"]))[
        "id"
    ]
    at["row_page"] = await page_of(
        author, general, hidden.word("rowpage", row), parent_id=at["row"]
    )
    at["open_row"] = await row_of(
        owner,
        at["cases"],
        "Case for all",
        values={at["cases_owner"]: [str(world.people[n].id) for n in ("editor", "viewer")]},
    )

    # A database kept, with all its rows, for the author and the admins.
    at["deals"] = (
        await send(
            author,
            "POST",
            f"/projects/{general}/databases",
            {"title": hidden.word("dealstitle", row), "level_rank": 0, "parent_id": at["hub"]},
        )
    )["id"]
    at["deals_note"] = await property_of(
        author, at["deals"], hidden.word("dealproperty", row), "text"
    )
    at["deals_who"] = await property_of(author, at["deals"], "Who", "person")
    at["deals_files"] = await property_of(author, at["deals"], "Files", "files")
    at["deal"] = await row_of(
        owner,
        at["deals"],
        hidden.word("dealtitle", row),
        values={
            at["deals_note"]: hidden.word("dealvalue", row),
            at["deals_who"]: [str(world.people[n].id) for n in ("editor", "viewer", "limited")],
        },
    )
    deal_file = hidden.word("dealfile", row)
    at["deal_file"] = (await upload(author, general, f"{deal_file}.txt", b"terms"))["id"]
    at["deal_page"] = await page_of(
        author, general, hidden.word("dealpage", row), parent_id=at["deal"]
    )
    await store(
        at["deal"],
        paragraph(t(f"{hidden.word('dealtext', row)} dossier")),
        paragraph(link_to(at["deal_page"])),
        file_block(at["deal_file"], f"{deal_file}.txt"),
    )
    # Not the ids of the database and of its property, which the settings of a relation and of
    # a rollup name: they are random and tell nothing.
    for name in ("deal", "deal_page", "deal_file"):
        hidden.id(name, at[name], row)

    await store(
        at["private"],
        paragraph(t(f"{hidden.word('privtext', own)} dossier")),
        paragraph(link_to(at["child"])),
    )
    await store(
        at["row"],
        paragraph(t(f"{hidden.word('rowtext', row)} dossier")),
        paragraph(link_to(at["row_page"])),
        file_block(at["row_file"], f"{row_file}.txt"),
    )
    for name in ("private", "child"):
        hidden.id(name, at[name], own)
    for name in ("row", "row_page", "row_file"):
        hidden.id(name, at[name], row)


async def build_places(world: LeakWorld) -> None:
    """What is closed by its project, its level or its channel."""
    at, hidden, api = world.at, world.hidden, world.api
    owner, author = world.owner, world.author
    clear, beta = {"owner", "admin", "author"}, {"owner", "admin", "author", "editor", "viewer"}
    at["secret"] = (
        await api.create_project(
            owner, world.acme, hidden.word("secretproject", MANAGERS), visibility="private"
        )
    )["id"]
    hidden.id("secret", at["secret"], MANAGERS)
    at["beta"] = (
        await api.create_project(
            owner, world.acme, hidden.word("betaproject", beta), default_level_rank=0
        )
    )["id"]
    hidden.id("beta", at["beta"], beta)
    for name, project, level, readers in (
        ("secret_page", at["secret"], 0, MANAGERS),
        ("beta_page", at["beta"], 0, beta),
        ("level_page", world.general, 20, clear),
    ):
        short = name.replace("_", "")
        at[name] = await page_of(
            owner, project, hidden.word(f"{short}title", readers), level_rank=level
        )
        hidden.id(name, at[name], readers)
        await store(at[name], paragraph(t(f"{hidden.word(f'{short}text', readers)} dossier")))

    at["channel"] = (await create_channel(owner, world.general, "everyone", level_rank=0))["id"]
    named = {"author", "admin"}
    closed = await create_channel(
        author, world.general, hidden.word("closedchannel", named), is_private=True, level_rank=0
    )
    at["closed_channel"] = hidden.id("closed_channel", closed["id"], named)
    assert (await add_member(author, closed, world.admin)).is_success
    said = await post(author, closed, f"{hidden.word('closedmessage', named)} hello")
    at["closed_message"] = hidden.id("closed_message", said["id"], named)
    direct = await open_direct(author, world.acme, world.admin)
    at["direct"] = hidden.id("direct", direct["id"], named)
    said = await post(author, direct, f"{hidden.word('directmessage', named)} hello")
    at["direct_message"] = hidden.id("direct_message", said["id"], named)


async def build_slack(world: LeakWorld) -> None:
    """A private channel of Slack the author was in, brought in by the owner, who was not."""
    hidden, own = world.hidden, {"author"}
    name = hidden.word("slackchannel", own | {"owner"})
    said = [slack.said("U1", 1, f"{hidden.word('slackmessage', own)} hello")]
    data = slack.export(
        {"general/2023-11-14.json": [], f"{name}/2023-11-14.json": said},
        **{
            "users.json": [slack.person("U1", "Author", "author@example.com")],
            "groups.json": [{"id": "G9", "name": name, "members": ["U1"]}],
        },
    )
    place = {"project_id": world.general, "level_rank": 0}
    found = await slack.bring_in(world.owner, world.acme, data, G9=place)
    assert found["state"] == "done", found
    world.at["slack_import"] = found["id"]
    channels = await my_conversations(world.author, world.acme)
    [channel] = [c for c in channels.values() if c["name"] == name]
    world.at["slack_channel"] = hidden.id("slack_channel", channel["id"], own)
    [message] = (await history(world.author, channel))["items"]
    world.at["slack_message"] = hidden.id("slack_message", message["id"], own)


async def build_atlassian(world: LeakWorld) -> None:
    """A space of a wiki only the author read, brought in by the owner, who did not: the
    projects are for the admins to know, and what is in this one for the author alone."""
    hidden, own, at = world.hidden, {"author"}, world.at
    wiki = FakeConfluence()
    wiki.user("author", email="author@example.com")
    name = hidden.word("wikispace", own | MANAGERS)
    space = at["wiki_space"] = wiki.space("DEEP", name, view=["user:author"])
    title = hidden.word("wikipage", own)
    first = f"<p>{hidden.word('wikibefore', own)} dossier</p>"
    page = wiki.page(space, title, first, by="author")
    now = f"<p>{hidden.word('wikitext', own)} dossier</p>"
    wiki.edit(page, now, by="author", note=hidden.word("wikinote", own))
    wiki.attach(page, f"{hidden.word('wikifile', own)}.txt", b"dossier", by="author")
    wiki.comment(page, f"<p>{hidden.word('wikicomment', own)} dossier</p>", by="author")
    wiki.template(hidden.word("wikiform", own), "<p>dossier</p>", space=space)
    places = {space: {"name": name, "level_rank": 0}}
    found = await atlassian.bring_in(
        world.owner, world.acme, wiki.zip(), places=places, parity=True
    )
    at["atlassian_import"] = found["id"]
    async with SessionLocal() as session:
        ids = dict(
            (
                await session.execute(
                    select(AtlassianObject.kind, AtlassianObject.target_id).order_by(
                        AtlassianObject.source_id
                    )
                )
            )
            .tuples()
            .all()
        )
    for name, kind in {
        "wiki_page": "page",
        "wiki_first": "version",
        "wiki_file": "attachment",
        "wiki_form": "template",
    }.items():
        at[name] = hidden.id(name, str(ids[kind]), own)
    at["wiki_project"] = hidden.id("wiki_project", str(ids["project"]), own | MANAGERS)
    (thread,) = await atlassian.threads_of(world.author, at["wiki_page"])
    at["wiki_thread"] = hidden.id("wiki_thread", thread["id"], own)

    # One that waits: its review calls people, groups and spaces by their names of there, for
    # who started it and nobody else.
    alone = {"owner"}
    wiki = FakeConfluence()
    wiki.user("reviewed", name=hidden.word("wikiperson", alone), email="reviewed@example.com")
    group = hidden.word("wikigroup", alone)
    wiki.group(group, "reviewed")
    space = wiki.space("NEXT", hidden.word("wikinext", alone), view=[f"group:{group}"])
    wiki.page(space, "Next", by="reviewed")
    at["review_space"] = space
    at["reviewed_import"] = (await atlassian.analyzed(world.owner, world.acme, wiki.zip()))["id"]


async def build_history(world: LeakWorld) -> None:
    """What was changed in a row before it was here, as an import of Jira leaves it."""
    row = {"author"} | MANAGERS
    said = {key: world.hidden.word(f"rowhistory{key}", row) for key in ("field", "old", "new")}
    async with SessionLocal() as session:
        session.add(
            DatabaseRowChange(
                row_id=uuid.UUID(world.at["row"]),
                changed_at=datetime(2026, 1, 2, tzinfo=UTC),
                author_name=world.hidden.word("rowhistoryauthor", row),
                items=[said],
            )
        )
        await session.commit()


async def build_uses(world: LeakWorld) -> None:
    """Use what is reserved, or will be, in places many people read."""
    at, general = world.at, world.general
    author, owner, editor = world.author, world.owner, world.editor
    kept = ("private", "child", "row", "row_page", "deal", "deals", "deal_page")
    targets = [at[n] for n in (*kept, "level_page")]
    elsewhere = [at["secret_page"], at["beta_page"]]
    at["below"] = await page_of(author, general, "Below the hub", parent_id=at["hub"])
    await store(
        at["hub"],
        paragraph(t("See "), *map(link_to, targets + elsewhere)),
        paragraph(t("The dossier for all")),
        view_block(at["cases"]),
        view_block(at["deals"]),
    )
    at["board"] = (
        await send(
            author, "POST", f"/projects/{general}/whiteboards", {"title": "Map", "level_rank": 0}
        )
    )["id"]
    await draw(author, {"id": at["board"]}, *(card("page", target) for target in targets))

    # An open database related to the rows that will be limited, and to the page.
    at["tasks"] = (
        await send(
            author,
            "POST",
            f"/projects/{general}/databases",
            {"title": "Tasks", "level_rank": 0, "parent_id": at["hub"]},
        )
    )["id"]
    at["tasks_case"] = await property_of(
        author,
        at["tasks"],
        "Case",
        "relation",
        database_id=at["cases"],
        two_way=True,
        related_property_name="Tasks",
    )
    at["tasks_deal"] = await property_of(
        author, at["tasks"], "Deal", "relation", database_id=at["deals"]
    )
    at["deal_notes"] = await property_of(
        author,
        at["tasks"],
        "Deal notes",
        "rollup",
        relation_property_id=at["tasks_deal"],
        target_property_id=at["deals_note"],
        function="show_original",
    )
    at["tasks_page"] = await property_of(author, at["tasks"], "Page", "page")
    at["tasks_files"] = await property_of(author, at["tasks"], "Files", "files")
    at["tasks_person"] = await property_of(author, at["tasks"], "Who", "person")
    for name, function, target in (
        ("Shown", "show_original", at["cases_note"]),
        ("Titles", "show_original", "title"),
        ("Sum", "sum", at["cases_amount"]),
        ("Count", "count", "title"),
    ):
        at[f"rollup_{name.lower()}"] = await property_of(
            author,
            at["tasks"],
            name,
            "rollup",
            relation_property_id=at["tasks_case"],
            target_property_id=target,
            function=function,
        )
    at["tasks_formula"] = await property_of(
        author, at["tasks"], "Label", "formula", expression='format(prop("Case"))'
    )
    at["task"] = await row_of(
        author,
        at["tasks"],
        "Open task",
        values={
            at["tasks_case"]: [at["row"]],
            at["tasks_deal"]: [at["deal"]],
            at["tasks_page"]: [at["private"]],
            at["tasks_person"]: [str(p.id) for p in (editor, world.viewer, owner)],
        },
    )

    links = " ".join(f"[[page:{target}]]" for target in targets + elsewhere)
    channel = {"id": at["channel"]}
    for name in ("editor", "viewer", "limited", "external", "author", "admin", "leaver"):
        await send(world.people[name], "POST", f"/conversations/{at['channel']}/join")
    at["message"] = (await post(author, channel, f"Look at {links}"))["id"]
    mentions = [{"type": "pageMention", "attrs": {"pageId": target}} for target in targets]
    everyone = [
        {"type": "userMention", "attrs": {"userId": str(world.people[n].id)}}
        for n in ("owner", "admin", "editor", "viewer", "limited", "external")
    ]
    at["thread"] = (
        await comment_on(author, at["hub"], {"type": "text", "text": "See "}, *mentions)
    )["thread"]["id"]
    # Everyone is told of the page and of the row while they read them.
    own, row = {"author"}, {"author"} | MANAGERS
    for name, word, readers in (
        ("private", "privcomment", own),
        ("row", "rowcomment", row),
        ("deal", "dealcomment", row),
    ):
        said = {"type": "text", "text": world.hidden.word(word, readers)}
        thread = await comment_on(author, at[name], said, *everyone)
        at[f"{name}_thread"] = world.hidden.id(f"{name}_thread", thread["thread"]["id"], readers)
    for name in ("owner", "admin", "editor", "viewer", "limited", "external"):
        actor = world.people[name]
        for target in targets[: len(kept)]:
            await send(
                actor,
                "POST",
                f"/workspaces/{world.acme}/favourites",
                {"kind": "page", "target_id": target},
            )
            await send(actor, "POST", f"/pages/{target}/visits")


async def build_tools(world: LeakWorld, db: AsyncSession) -> None:
    """What the other parts of the product keep about the same content."""
    at, hidden, general, acme = world.at, world.hidden, world.general, world.acme
    author, owner, editor, admin = world.author, world.owner, world.editor, world.admin
    own, row = {"author"}, {"author"} | MANAGERS
    # A page and a row with a look of their own, and pages of the web kept private later.
    for name in ("private", "row", "deal", "hub"):
        await send(author, "PATCH", f"/pages/{at[name]}", {"full_width": True})
    at["html"] = await page_of(author, general, "Poster", kind="html")
    at["private_html"] = await page_of(
        author, general, hidden.word("privhtmltitle", own), kind="html", parent_id=at["private"]
    )
    hidden.id("private_html", at["private_html"], own)
    for name, text in (("html", "Poster"), ("private_html", hidden.word("privhtmltext", own))):
        await send(
            author,
            "PUT",
            f"/html-pages/{at[name]}/source",
            {"html": f"<p>{text}</p>", "base_revision": 0},
        )
    # The rows the editor works on without being who decides who reads them.
    at["cases_helper"] = await property_of(author, at["cases"], "Helper", "person")
    status = await send(
        author, "POST", f"/databases/{at['cases']}/properties", {"name": "Status", "type": "status"}
    )
    at["cases_status"] = status["id"]
    await edit_row(
        owner,
        at["row"],
        {
            at["cases_helper"]: [str(world.people[n].id) for n in ("editor", "viewer", "limited")],
            at["cases_status"]: status["config"]["options"][0]["id"],
        },
    )
    # Rules on a status, which say where each row may go.
    await property_of(
        owner,
        at["cases"],
        "Stage",
        "status",
        options=[{"name": "Open", "group": "to_do"}, {"name": "Closed", "group": "complete"}],
        rules=[
            {"name": "Open it", "from": ["none"], "to": "Open"},
            {"name": "Close it", "from": ["Open"], "to": "Closed"},
        ],
    )
    at["row_template"] = (
        await send(
            author,
            "POST",
            f"/databases/{at['cases']}/templates",
            {"name": "New case", "title": "T"},
        )
    )["id"]
    at["form"] = (
        await send(
            author, "POST", f"/databases/{at['cases']}/views", {"name": "Report", "layout": "form"}
        )
    )["id"]
    at["case_view"] = (await send(author, "GET", f"/databases/{at['cases']}/views"))[0]["id"]
    at["task_view"] = (await send(author, "GET", f"/databases/{at['tasks']}/views"))[0]["id"]

    # Facts and notes, and what each of them comes from.
    mirror = select(MemoryItem.id).where(MemoryItem.kind == MemoryKind.PAGE)
    for name in ("private", "row", "deal", "hub"):
        item = await db.scalar(mirror.where(MemoryItem.external_id == at[name]))
        at[f"{name}_mirror"] = str(item)
    at["private_fact"] = await fact_of(
        author, general, hidden.word("privfact", own), [at["private_mirror"]]
    )
    at["row_fact"] = await fact_of(author, general, hidden.word("rowfact", row), [at["row_mirror"]])
    at["deal_fact"] = await fact_of(
        author, general, hidden.word("dealfact", row), [at["deal_mirror"]]
    )
    for name, readers in (
        ("deal_mirror", row),
        ("deal_fact", row),
        ("private_mirror", own),
        ("private_fact", own),
        ("row_mirror", row),
        ("row_fact", row),
    ):
        hidden.id(name, at[name], readers)
    at["fact"] = await fact_of(owner, general, "The office opens at nine", [])
    at["other_fact"] = await fact_of(owner, general, "The office opens at ten", [])
    at["contradiction"] = await disagree(db, at["fact"], at["other_fact"])
    at["private_contradiction"] = await disagree(db, at["fact"], at["private_fact"])
    at["deal_contradiction"] = await disagree(db, at["fact"], at["deal_fact"])
    at["row_contradiction"] = await disagree(db, at["fact"], at["row_fact"])
    # A fact against a page, with what the page says word for word, as an answer keeps it.
    at["page_contradiction"] = await disagree(
        db, at["fact"], at["private_mirror"], says=hidden.word("passage", own)
    )
    at["note"] = (
        await send(
            owner,
            "POST",
            "/memory/items",
            {"project_id": general, "title": "Note", "body": "Text", "level_rank": 0},
        )
    )["id"]
    at["meeting"] = str(await meeting(db, general, level_rank=0))

    # Skills, templates and synced blocks.
    skill = await skills.create(author, general, "Open skill", level_rank=10)
    at["skill_name"], at["skill_revision"] = skill["slug"], str(skill["draft_revision"])
    at["skill"] = skill["id"]
    version = await skills.publish(author, owner, skill)
    at["skill_version"], at["skill_hash"] = version["id"], version["content_hash"]
    clear = {"owner", "admin", "author"}
    skill = await skills.create(author, general, hidden.word("levelskill", clear), level_rank=20)
    at["level_skill_name"] = skill["slug"]
    at["level_skill"] = hidden.id("level_skill", skill["id"], clear)
    at["level_skill_version"] = (await skills.publish(author, owner, skill))["id"]
    hidden.id("level_skill_version", at["level_skill_version"], clear)
    await store(at["below"], paragraph(t("Below"), link_to(at["private"])))
    block = await synced_blocks.make(author, at["private"], hidden.word("privblock", own))
    at["private_block"] = hidden.id("private_block", block["id"], own)
    at["block"] = (await synced_blocks.make(author, at["below"], "Open block"))["id"]
    for name in ("private", "hub"):
        for shared in (True, False):
            await send(
                author,
                "POST",
                f"/pages/{at[name]}/templates",
                {"name": f"From a page {name} {shared}", "shared": shared},
            )
    await send(
        owner,
        "POST",
        f"/projects/{general}/project-templates",
        {"name": "All of it", "include_content": True},
    )

    # Rules, their runs and where they send.
    webhook = await send(
        admin,
        "POST",
        f"/workspaces/{acme}/automation-webhooks",
        {"name": "Hook", "url": "https://93.184.216.34/a", "level_rank": 0},
    )
    at["automation_webhook"] = webhook["id"]
    at["deals_form"] = (
        await send(
            author, "POST", f"/databases/{at['deals']}/views", {"name": "Report", "layout": "form"}
        )
    )["id"]
    at["deals_view"] = (await send(author, "GET", f"/databases/{at['deals']}/views"))[0]["id"]
    at["deals_template"] = (
        await send(
            author,
            "POST",
            f"/databases/{at['deals']}/templates",
            {"name": hidden.word("dealtemplate", row), "title": "T"},
        )
    )["id"]
    summary = {"type": "summarise", "min_chars": 1}
    note = {"property": at["deals_note"], "value": "Seen"}
    edit = {
        "type": "database_action",
        "operation": "steps",
        "database_id": at["deals"],
        "steps": [{"type": "set_properties", "values": [note]}],
    }
    for name, trigger, action in (
        ("deal", {"type": "page", "page_id": at["deal"]}, summary),
        ("deals", {"type": "row_created"}, edit),
    ):
        rule = await send(
            author,
            "POST",
            f"/workspaces/{acme}/automation-rules",
            {
                "name": hidden.word(f"{name}rule", row),
                "project_id": general,
                "trigger": trigger,
                "action": action,
            },
        )
        at[f"{name}_rule"] = hidden.id(f"{name}_rule", rule["id"], row)
    for name, readers in (("private", own), ("row", row), ("hub", None)):
        title = hidden.word(f"{name}rule", readers) if readers else "Open rule"
        rule = await send(
            author if name != "hub" else owner,
            "POST",
            f"/workspaces/{acme}/automation-rules",
            {
                "name": title,
                "project_id": general,
                "trigger": {"type": "page", "page_id": at[name]},
                "action": {"type": "summarise", "min_chars": 1},
            },
        )
        at[f"{name}_rule"] = rule["id"]
        if readers:
            hidden.id(f"{name}_rule", rule["id"], readers)
    await send(
        author,
        "POST",
        f"/pages/{at['private']}/living-blocks",
        {"instruction": hidden.word("privliving", own), "trigger": {"type": "manual"}},
    )

    # An agent, and a run of it that read a page of a level.
    agent = await create_agent(
        owner,
        world.base,
        on=False,
        instructions=hidden.word("agentinstructions", MANAGERS),
        max_level_rank=20,
    )
    at["agent"] = agent["id"]
    run = AgentRun(
        workspace_id=uuid.UUID(acme),
        agent_id=uuid.UUID(agent["id"]),
        status="succeeded",
        trigger="manual",
        project_ids=[uuid.UUID(general)],
        provenance=[
            {
                "kind": "page",
                "id": at["level_page"],
                "workspace_id": acme,
                "project_id": general,
                "level_rank": 20,
                "audience_id": None,
                "project_private": False,
            }
        ],
        answer=hidden.word("levelagentrun", {"owner", "admin", "author"}),
        started_at=datetime.now(UTC),
        finished_at=datetime.now(UTC),
    )
    db.add(run)
    await db.commit()
    at["agent_run"] = str(run.id)

    # Conversations: what each person keeps, plans and answers.
    channel, closed = {"id": at["channel"]}, {"id": at["closed_channel"]}
    named = {"author", "admin"}
    at["reply"] = (await post(editor, channel, "A reply", thread_root_id=at["message"]))["id"]
    await post(
        author, closed, hidden.word("closedreply", named), thread_root_id=at["closed_message"]
    )
    for person in (editor, world.viewer, world.limited, world.external, author):
        await send(person, "PUT", f"/messages/{at['message']}/saved")
    await send(author, "PUT", f"/messages/{at['closed_message']}/saved")
    await send(author, "PUT", f"/messages/{at['closed_message']}/pin")
    await send(author, "PUT", f"/messages/{at['message']}/pin")
    later = (datetime.now(UTC) + timedelta(days=2)).isoformat()
    for name, place, word, readers in (
        ("scheduled", channel, "scheduled", {"author"}),
        ("closed_scheduled", closed, "closedscheduled", {"author"}),
    ):
        planned = await send(
            author,
            "POST",
            f"/conversations/{place['id']}/scheduled-messages",
            {"body": hidden.word(word, readers), "send_at": later},
        )
        at[name] = hidden.id(name, planned["id"], readers)
    poll = {"question": hidden.word("closedpoll", named), "options": ["Yes", "No"]}
    await send(author, "POST", f"/conversations/{closed['id']}/polls", poll)
    sent = await send(
        author,
        "POST",
        f"/conversations/{closed['id']}/attachments",
        files={"file": (hidden.word("closedfile", named) + ".txt", b"x", "text/plain")},
    )
    at["closed_file"] = hidden.id("closed_file", sent["id"], named)
    await post(author, closed, "With a file", attachment_ids=[sent["id"]])
    sent = await send(
        author,
        "POST",
        f"/conversations/{channel['id']}/attachments",
        files={"file": ("open.txt", b"x", "text/plain")},
    )
    at["channel_file"] = sent["id"]
    await post(author, channel, "With a file", attachment_ids=[sent["id"]])
    talk = await send(author, "POST", f"/rows/{at['row']}/conversation")
    at["row_channel"] = hidden.id("row_channel", talk["id"], row)
    await post(author, talk, hidden.word("rowmessage", row))
    talk = await send(author, "POST", f"/rows/{at['deal']}/conversation")
    at["deal_channel"] = hidden.id("deal_channel", talk["id"], row)
    await post(author, talk, hidden.word("dealmessage", row))
    for who, place, name in (
        (owner, channel, "channel_webhook"),
        (author, closed, "closed_webhook"),
    ):
        made = await send(
            who,
            "POST",
            f"/conversations/{place['id']}/webhooks",
            {"name": "Alerts", "auth": "header"},
        )
        at[name] = made["id"]
    at["emoji"] = (
        await send(
            owner,
            "POST",
            f"/workspaces/{acme}/emoji",
            data={"name": "logo"},
            files={"image": ("e.png", png(), "image/png")},
        )
    )["id"]
    at["gif"] = (
        await send(
            owner,
            "POST",
            f"/workspaces/{acme}/gifs",
            data={"name": "Well done"},
            files={"image": ("g.gif", gif(), "image/gif")},
        )
    )["id"]
    # What a person keeps for themselves: a text to insert again, words to be told about.
    alone = {"author"}
    kept_text = {"name": hidden.word("snippetname", alone), "body": hidden.word("snippet", alone)}
    snippet = await send(author, "POST", f"/workspaces/{acme}/snippets", kept_text)
    hidden.id("snippet", snippet["id"], alone)
    shared = {"name": "Welcome", "body": "Hello", "scope": "workspace"}
    await send(owner, "POST", f"/workspaces/{acme}/snippets", shared)
    followed = {"keywords": [hidden.word("followed", alone)]}
    await send(author, "PATCH", "/notifications/settings", followed)
    await send(
        owner,
        "POST",
        f"/workspaces/{acme}/mention-groups",
        {"name": "helpers", "member_ids": [str(author.id), str(editor.id)]},
    )

    # A page the editor keeps for themselves below a row they will not read any more.
    kept = {"editor"}
    at["kept"] = await page_of(
        editor, general, hidden.word("keptpage", kept), parent_id=at["row"], private=True
    )
    hidden.id("kept", at["kept"], kept)

    # What was trashed while open, and is closed in the trash.
    at["trashed"] = await page_of(
        author, general, hidden.word("privtrashed", own), parent_id=at["private"]
    )
    at["trashed_row"] = await row_of(
        owner,
        at["cases"],
        hidden.word("rowtrashed", row),
        values={at["cases_owner"]: [str(author.id)]},
    )
    at["trashed_deal"] = await row_of(owner, at["deals"], hidden.word("dealtrashed", row))
    hidden.id("trashed_deal", at["trashed_deal"], row)
    hidden.id("trashed", at["trashed"], own)
    hidden.id("trashed_row", at["trashed_row"], row)
    at["open_trashed"] = await page_of(author, general, "Thrown away")
    for name in ("trashed", "open_trashed"):
        await send(author, "DELETE", f"/pages/{at[name]}")
    for name in ("trashed_row", "trashed_deal"):
        await send(author, "DELETE", f"/database-rows/{at[name]}")

    # Agents wrote in the page and in the row for people who no longer read them.
    for name in ("editor", "viewer", "author", "owner", "limited", "external"):
        _, made = await world.api.token(world.people[name], name=f"agent of {name}")
        world.tokens[name] = made["token"]
    async with connect(world.tokens["editor"]) as client:
        for name in ("private", "row", "deal"):
            await ok(
                client,
                "create_comment_thread",
                target_type="page",
                target_id=at[name],
                body=hidden.word(f"agent{name}", (own if name == "private" else row)),
            )
        made = await ok(client, "create_page", project_id=general, title="By an agent")
        at["agent_page"] = made.data["page"]["id"]


async def build_later(world: LeakWorld, db: AsyncSession) -> None:
    """Made, by the people who still read what was reserved, after that."""
    at, hidden, general, acme = world.at, world.hidden, world.general, world.acme
    author, owner, editor = world.author, world.owner, world.editor
    # A page of the author's own below a row everyone reads, whose sub-pages are a column.
    await property_of(author, at["tasks"], "Below", "sub_pages")
    below = await page_of(
        author, general, hidden.word("subpage", {"author"}), parent_id=at["task"], private=True
    )
    hidden.id("subpage", below, {"author"})
    # Links to what is already closed, in what everyone reads.
    at["after"] = await page_of(author, general, "Written after")
    await store(
        at["after"],
        paragraph(*map(link_to, [at[n] for n in ("private", "row", "kept", "deal", "deals")])),
    )
    at["new_board"] = (
        await send(
            author, "POST", f"/projects/{general}/whiteboards", {"title": "New", "level_rank": 0}
        )
    )["id"]
    await draw(
        author,
        {"id": at["new_board"]},
        *(card("page", at[name]) for name in ("row", "private", "deal", "deals")),
    )
    await post(author, {"id": at["channel"]}, f"[[page:{at['private']}]] [[page:{at['row']}]]")
    label = hidden.word("privlabel", {"author"})
    linked = await post(
        author, {"id": at["channel"]}, f"See [{label}](/pages/{at['private']}) dossier"
    )
    at["linked"] = linked["id"]
    for name in ("owner", "admin"):
        export = await exports.request(world.people[name], acme)
        at[f"export_{name}"] = (await exports.build(export))["id"]
    # Versions of the open page and of the closed ones.
    for name in ("hub", "private", "row", "deal"):
        for title in ("First", "Second"):
            await store(at[name], paragraph(t(f"{title} dossier"), link_to(at["row_page"])))
            made = await send(author, "POST", f"/pages/{at[name]}/revisions", {"name": title})
            at[f"{name}_{title.lower()}"] = made["id"]
    at["block_text"] = _first_block(await send(author, "GET", f"/pages/{at['hub']}/content"))
    [uploaded] = await send(
        owner,
        "POST",
        f"/projects/{at['secret']}/files",
        files=[("files", (f"{hidden.word('secretfile', MANAGERS)}.txt", b"dossier", "text/plain"))],
    )
    at["secret_file"] = hidden.id("secret_file", uploaded["item"]["id"], MANAGERS)
    [uploaded] = await send(
        owner,
        "POST",
        f"/projects/{general}/files",
        files=[("files", ("open.txt", b"dossier", "text/plain"))],
    )
    at["open_file"] = uploaded["item"]["id"]
    people = [{"name": "Vera", "email": "viewer@example.com"}]
    event = await add_note(
        db,
        general,
        "The dossier",
        "Agenda",
        item_type="event",
        attendees=people,
        start="2027-01-01T09:00:00Z",
    )
    at["event"] = str(event.id)
    await send(editor, "PUT", "/auth/me/avatar", files={"image": ("photo", jpeg(), "image/jpeg")})
    for name in ("editor", "author"):
        at[f"ask_{name}"] = str((await ask_conversation(db, world.people[name], acme)).id)
    hidden.id("ask_author", at["ask_author"], {"author"})
    at["invite"] = await world.api.invite(owner, acme, "invited@example.com")
    [waiting] = (await owner.client.get(f"/workspaces/{acme}/invites")).json()
    at["invite_id"] = waiting["id"]


def _first_block(content: dict) -> str:
    return re.search(r'"id": "([^"]+)"', json.dumps(content)).group(1)


async def build_outside(world: LeakWorld, db: AsyncSession) -> None:
    """What leaves the workspace or comes into it: links, a site, copies, connections."""
    at, hidden, general, acme = world.at, world.hidden, world.general, world.acme
    author, owner = world.author, world.owner
    await allow(world.base, public_links_show_workspace=True)
    # Both made while the page and the row were open.
    link = await share(owner, at["hub"], include_subpages=True)
    at["share"] = link["link"]["token"]
    await publish_site(world.base, actor=owner)
    at["site"] = SETTINGS["slug"]
    manager = f"/databases/{at['cases']}/forms/{at['form']}"
    form = {
        "enabled": True,
        "allow_internal": True,
        "fields": [{"property_id": "title", "property_type": "title", "label": "Title"}],
    }
    await send(author, "PUT", manager, form)
    await send(author, "PATCH", f"{manager}/accepting", {"enabled": True})
    at["public_form"] = (await publish_form(author, manager)).rsplit("/", 1)[1]
    for name in ("owner", "admin"):
        export = await exports.request(world.people[name], acme)
        at[f"export_{name}"] = (await exports.build(export))["id"]
    imported = await run_import(
        author,
        general,
        make_zip({f"{hidden.word('privimported', {'author'})}.md": "# Draft\n\nPrivate notes"}),
    )
    at["import"], at["imported"] = imported["id"], imported["root_page_id"]
    hidden.id("imported", at["imported"], {"author"})
    await build_slack(world)
    await build_atlassian(world)

    # A shared connection writes in the open project and in the private one.
    connection = await connect_source(db, world.base, level_rank=10)
    at["connection"] = str(connection)
    rule = await send(
        owner,
        "POST",
        f"/connections/{connection}/routing-rules",
        {"conditions": {"labels": ["ops"]}, "project_id": at["secret"], "level_rank": 10},
    )
    at["routing_rule"] = rule["id"]
    await sync_source(connection)
    for item in await db.scalars(select(MemoryItem).where(MemoryItem.connection_id == connection)):
        at["imported_item" if item.title == "Imported" else "secret_item"] = str(item.id)
    hidden.word("secretitem", MANAGERS)
    hidden.id("secret_item", at["secret_item"], MANAGERS)
    # A pull request of the private project names a task everyone reads, and that task
    # mentions pages they do not.
    await property_of(author, at["tasks"], "Key", "unique_id", prefix="TASK")
    at["tasks_pulls"] = await property_of(author, at["tasks"], "Pull requests", "pull_requests")
    at["tasks_about"] = await property_of(author, at["tasks"], "About", "mention")
    await edit_row(author, at["task"], {at["tasks_about"]: [at["private"], at["row"]]})
    pull = await upsert_source_item(
        db,
        connection_id=connection,
        project_id=uuid.UUID(at["secret"]),
        level_rank=10,
        source_type="github",
        item=SourceItem(
            external_id="acme/closed#7",
            type="pull_request",
            title=f"TASK-1 {hidden.word('secretpull', MANAGERS)}",
            body="",
            url=f"https://github.com/acme/{hidden.word('secretrepo', MANAGERS)}/pull/7",
            author=Author(name="ada"),
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
            metadata={"repository": "acme/closed", "number": 7, "state": "open"},
        ),
    )
    at["secret_pull"] = hidden.id("secret_pull", str(pull.item.id), MANAGERS)
    await db.commit()
    await run_jobs()
    shown = await send(owner, "GET", f"/database-rows/{at['task']}")
    assert len(shown["values"][at["tasks_pulls"]]) == 1

    captured = await send(author, "POST", "/capture", {"text": hidden.word("captured", {"author"})})
    at["capture"] = hidden.id("capture", captured["id"], {"author"})
    for name in ("editor", "viewer", "author"):
        feed = await send(world.people[name], "POST", "/me/calendar")
        at[f"calendar_{name}"] = feed["url"].rsplit("/", 1)[1].removesuffix(".ics")
    for name, level in (("editor", 10), ("limited", 0), ("viewer", 0), ("author", 10)):
        hooks = await claude_code.prepare(
            world.people[name], general, ["context", "skills"], level_rank=level
        )
        token = await claude_code.redeem_confirmed(world.api, world.people[name], hooks)
        world.others[f"hooks of {name}"] = claude_code.credential(world.api, token.text)


async def work_in_closed(world: LeakWorld) -> None:
    """The people who read what is reserved keep working there: nobody else is to notice."""
    at, hidden, general = world.at, world.hidden, world.general
    author, owner = world.author, world.owner
    own, row = {"author"}, {"author"} | MANAGERS
    # The only page below an open one: that it has any is not to be told.
    page = await page_of(
        author, general, hidden.word("newpage", own), parent_id=at["below"], private=True
    )
    hidden.id("new_page", page, own)
    await store(page, paragraph(t(f"{hidden.word('newtext', own)} dossier"), link_to(at["hub"])))
    await send(author, "PATCH", f"/pages/{page}", {"title": hidden.word("renamed", own)})
    await comment_on(author, page, {"type": "text", "text": hidden.word("newcomment", own)})
    await send(author, "POST", f"/pages/{page}/revisions", {"name": "Kept"})
    new = await row_of(
        owner,
        at["cases"],
        hidden.word("newrow", row),
        values={at["cases_owner"]: [str(author.id)], at["cases_amount"]: 5},
    )
    hidden.id("new_row", new, row)
    await store(new, paragraph(t(f"{hidden.word('newrowtext', row)} dossier"), link_to(at["hub"])))
    await edit_row(author, at["row"], {at["cases_note"]: hidden.word("newvalue", row)})
    await comment_on(author, new, {"type": "text", "text": hidden.word("newrowcomment", row)})
    deal = await row_of(
        author,
        at["deals"],
        hidden.word("newdeal", row),
        values={at["deals_who"]: [str(world.editor.id)]},
    )
    hidden.id("new_deal", deal, row)
    await store(deal, paragraph(t(f"{hidden.word('newdealtext', row)} dossier")))
    await comment_on(author, deal, {"type": "text", "text": hidden.word("newdealcomment", row)})
    await edit_row(owner, at["deal"], {at["deals_note"]: hidden.word("newdealvalue", row)})
    await post(author, {"id": at["row_channel"]}, hidden.word("newrowmessage", row))
    await post(author, {"id": at["closed_channel"]}, f"dossier [[page:{at['hub']}]]")
    await post(author, {"id": at["direct"]}, "hello dossier")
    fact = await fact_of(author, general, hidden.word("newfact", own), [at["private_mirror"]])
    hidden.id("new_fact", fact, own)
    for target in (page, new, deal):
        favourite = {"kind": "page", "target_id": target}
        await send(author, "POST", f"/workspaces/{world.acme}/favourites", favourite)
        await send(author, "POST", f"/pages/{target}/visits")
    await send(author, "DELETE", f"/pages/{page}")
    await send(author, "POST", f"/pages/{page}/restore")
    for title, project, level in (("newlevel", general, 20), ("newsecret", at["secret"], 0)):
        readers = {"owner", "admin"} | ({"author"} if project == general else set())
        made = await page_of(owner, project, hidden.word(title, readers), level_rank=level)
        hidden.id(title, made, readers)
        await store(made, paragraph(t("dossier"), link_to(at["hub"])))
    await run_jobs()


async def edit_row(actor: Actor, row_id: str, values: dict) -> None:
    version = (await send(actor, "GET", f"/database-rows/{row_id}"))["version"]
    await send(
        actor, "PATCH", f"/database-rows/{row_id}", {"base_version": version, "values": values}
    )


async def fact_of(actor: Actor, project_id: str, body: str, evidence: list[str]) -> str:
    fact = {"kind": "fact", "project_id": project_id, "title": body, "body": body}
    return (
        await send(
            actor, "POST", "/memory/items", {**fact, "level_rank": 0, "evidence_ids": evidence}
        )
    )["id"]


async def disagree(db: AsyncSession, *fact_ids: str, says: str | None = None) -> str:
    """Record that two facts were compared and disagree, as the model would, or that two
    other sources do, as an answer would: ``says`` is what they say."""
    ids = sorted(uuid.UUID(fact_id) for fact_id in fact_ids)
    first, second = [
        await db.scalar(select(text_revision()).where(MemoryItem.id == fact_id)) for fact_id in ids
    ]
    pair = FactContradiction(
        first_id=ids[0],
        second_id=ids[1],
        first_revision=first,
        second_revision=second,
        relation=Relation.CONTRADICT,
        reason=f"{says}\n{says}" if says else "They name different hours",
    )
    db.add(pair)
    await db.commit()
    return str(pair.id)


async def close(world: LeakWorld) -> None:
    """Reserve the page to its author and the rows to the people they are assigned to."""
    for name in ("private", "imported"):
        await change_privacy(world.author, {"id": world.at[name]}, "author")
    await send(
        world.owner,
        "PATCH",
        f"/databases/{world.at['cases']}",
        {"restricted_by": [world.at["cases_owner"]]},
    )
    await send(
        world.owner,
        "PATCH",
        f"/databases/{world.at['deals']}",
        {"restricted_to": [str(world.author.id)]},
    )


async def build(
    api: Api,
    base: World,
    db: AsyncSession,
    before_closing: Callable[[LeakWorld], Awaitable] | None = None,
) -> LeakWorld:
    world = LeakWorld(api, base, Hidden(), await build_people(api, base))
    await build_closed(world)
    await build_history(world)
    await build_places(world)
    await build_uses(world)
    await run_jobs()
    await build_tools(world, db)
    await run_jobs()
    await build_outside(world, db)
    await run_jobs()
    if before_closing is not None:
        await before_closing(world)
    await close(world)
    await run_jobs()
    await build_later(world, db)
    await run_jobs()
    world.people["guest"] = await invite_guest(
        api, base.owner, base.acme, "guest@partner.example.com", {"id": world.at["channel"]}
    )
    await give(world)
    await send(base.owner, "PATCH", f"/workspaces/{base.acme}/settings", {"who_knows": True})
    # Told to colleagues, not to who is limited to some projects.
    about = world.hidden.word("askabout", {"owner", "admin", "author", "editor", "viewer"})
    await send(
        world.author,
        "PUT",
        f"/workspaces/{base.acme}/who-knows/me",
        {"suggested": True, "ask_about": f"{about} dossier"},
    )
    await run_jobs()
    await go_elsewhere(world)
    await run_jobs()
    await lose_a_group(world)
    await run_jobs()
    await ask_for_access(world)
    await report_a_page(world)
    await review_accesses(world)
    await set_member(base, world.people["leaver"], status="suspended")
    bot = await install_bot(base.admin, base.acme)
    world.at["bot"] = bot["id"]
    assert (await add_bot(base.owner, {"id": world.at["channel"]}, bot)).is_success
    world.others["bot"], _ = await bot_token(api, base.admin, bot)
    world.others["nobody"] = api.client()
    # Tokens of the owner: for one project, up to a level, for one workspace.
    talk = ("closed", "direct", "row_channel", "rowmessage")
    for name, limit, hides in (
        (
            "token for a project",
            {"project_ids": [base.general]},
            ("secret", "beta", "askabout", *talk),
        ),
        (
            "token up to a level",
            {"max_level_rank": 0},
            ("level", "secretitem", "secret_item", *talk),
        ),
        ("token to read", {"workspace_id": base.acme, "read_only": True}, talk),
    ):
        world.others[name], made = await api.token(base.owner, name=name, **limit)
        world.tokens[name] = made["token"]
        world.hidden.reads_like(name, "owner", but=hides)
    for name in world.others:
        if name.startswith("hooks of "):
            world.hidden.reads_like(name, name.removeprefix("hooks of "), but=talk)
    return world
