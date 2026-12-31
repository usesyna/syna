"""Who reads what was brought in from Confluence, by brute force.

Invented wikis with groups in groups, people named one by one, spaces for everybody and pages
kept for some inside others kept for others. Who may read each page there is worked out here by
a second, naive reading of the rules, which knows nothing of the one being tested; then every
member of the workspace asks Syna for everything. The owner, an admin and the one who runs the
import are among them, and often read nothing in the source.
"""

import random
import re
import uuid
from dataclasses import dataclass, field

import pytest
from sqlalchemy import select

from syna import permissions
from syna.atlassian_import.ids import object_id
from syna.atlassian_import.models import AtlassianImport
from syna.auth.principal import principal_of_user
from syna.comments.models import CommentThread
from syna.imports.models import ImportAsset
from syna.pages.models import Page, PageKind, PageRevision
from syna.pages.tasks import sweep_memory_sync

from .atlassian_api import at_work, bring_in
from .atlassian_support import FakeConfluence
from .conftest import Actor
from .leak_walk import fresh_limits
from .route_walk import api_routes
from .search_support import run_jobs

SEEDS = range(12)
GROUPS = ("staff", "board", "sales", "crew", "empty")
# What a list of pages takes from each.
FACTS = (
    '<ac:structured-macro ac:name="details"><ac:rich-text-body><table><tbody><tr><th>Said</th>'
    "<td>{}</td></tr></tbody></table></ac:rich-text-body></ac:structured-macro>"
)
LISTED = (
    '<ac:structured-macro ac:name="{}"><ac:parameter ac:name="cql">label = &quot;decision&quot;'
    "</ac:parameter></ac:structured-macro>"
)


@pytest.fixture(autouse=True)
def _at_work(monkeypatch, tmp_path):
    with at_work(monkeypatch, tmp_path):
        yield


# --- An invented wiki, and what its rules say -------------------------------


@dataclass
class Where:
    """A page or a post: where it is and who it is kept for."""

    space: str
    parent: str | None
    title: str = ""
    once: bool = False
    view: list[str] | None = None
    edit: list[str] | None = None
    files: list[str] = field(default_factory=list)
    comments: list[str] = field(default_factory=list)
    # Of what does not come: "draft", "deleted" or a status nobody knows; and who wrote it.
    status: str = "current"
    by: str | None = None


# In each space, what does not come and the others name.
APART = ("draft", "deleted", "deleted", "embargoed")


class Invented:
    """The rules as they were invented, and the backup that says them."""

    def __init__(self, seed: int, people: dict[str, dict]) -> None:
        self.random = random.Random(seed)
        # By itself, so that the wikis are those they were before it was there.
        self.chance = random.Random(seed + 1000)
        self.people = people
        self.members: dict[str, set[str]] = {}
        self.inner: dict[str, set[str]] = {}
        self.view: dict[str, list[str]] = {}
        self.edit: dict[str, list[str]] = {}
        self.pages: dict[str, Where] = {}
        self.apart: dict[str, Where] = {}
        self.keys: dict[str, str] = {}
        # The spaces the admin opens to the whole workspace: of those not everybody read, it
        # opens nothing.
        self.opened: set[str] = set()
        style = self.random.choice(("hibernate", "stream"))
        self.wiki = FakeConfluence(style=style)
        self.wiki.directory(nested=True)
        for name, facts in people.items():
            self.wiki.user(name, **{key: facts[key] for key in facts if key != "barred"})
        # Who may come in at all: everybody with an account, or those of a group.
        self.wiki.group(
            "users", *(name for name, facts in people.items() if not facts.get("barred"))
        )
        everybody = not any(facts.get("barred") for facts in people.values())
        whole = everybody and self.random.random() < 0.5
        self.wiki.permit(None, "USECONFLUENCE", "logged_in" if whole else "group:users")
        # Unless who has no account may come in, what a space grants them opens it to nobody.
        self.without_account = self.random.random() < 0.5
        if self.without_account:
            self.wiki.permit(None, "USECONFLUENCE", "anonymous")
        for index, group in enumerate(GROUPS):
            who = self._some(list(people), 0 if group == "empty" else 3)
            # A group may be inside one that comes before it: never in a circle but once.
            inner = self._some(list(GROUPS[index + 1 :]), 1)
            self.members[group], self.inner[group] = set(who), set(inner)
        if self.random.random() < 0.3:
            self.inner["crew"].add("staff")
        for group in reversed(GROUPS):
            self.wiki.group(group, *sorted(self.members[group]), groups=sorted(self.inner[group]))
        for number in range(3):
            self._space(f"S{number}")
        self.opened = {space for space in self.view if self.random.random() < 0.4}
        for space in self.view:
            self._set_apart(space)

    def _some(self, those: list[str], most: int) -> list[str]:
        return self.random.sample(those, min(self.random.randint(0, most), len(those)))

    def _holders(self, *, open_: float = 0.0) -> list[str]:
        if self.random.random() < open_:
            return [self.random.choice(("logged_in", "anonymous"))]
        named = [f"user:{name}" for name in self._some(list(self.people), 2)]
        groups = [f"group:{name}" for name in self._some(list(GROUPS), 2)]
        # Named there and nowhere else: a group that was deleted, somebody who is gone.
        ghosts = ["group:gone"] if self.random.random() < 0.1 else []
        return named + groups + ghosts

    def _space(self, key: str) -> None:
        view = self._holders(open_=0.35)
        edit = self._holders(open_=0.1)
        space = self.wiki.space(key, view=view, edit=edit)
        self.keys[space] = key
        self.view[space], self.edit[space] = view, edit
        pages: list[str | None] = [None]
        for number in range(self.random.randint(2, 7)):
            parent = self.random.choice(pages[-3:])
            pages.append(self._page(space, f"{key} page {number}", parent))
        self._page(space, f"{key} news", None, blog=True)
        # Of the pages of every space, whoever may read them.
        listed = self.random.choice(("detailssummary", "contentbylabel"))
        self._page(space, f"{key} list", self.random.choice(pages), shows=LISTED.format(listed))
        self.wiki.template(f"{key} form", "<p>form</p>", space=space)

    def _set_apart(self, space: str) -> None:
        chance = self.chance
        above = [None, *(id for id, one in self.pages.items() if one.space == space)]
        for number, status in enumerate(APART):
            title, by = f"{self.keys[space]} apart {number}", chance.choice(list(self.people))
            parent = chance.choice(above)
            page = self.wiki.page(space, title, by=by, status=status, parent=parent)
            here = self.apart[page] = Where(space, parent, title, status=status, by=by)
            if chance.random() < 0.4:
                here.view = [f"user:{by}", f"group:{chance.choice(GROUPS)}"]
                self.wiki.restrict(page, "view", *here.view)

    def _names_one_apart(self) -> str:
        if self.chance.random() < 0.3:
            return ""
        title = f"{{}} apart {self.chance.randrange(len(APART))}"
        key = f"S{self.chance.randrange(3)}"
        page = f'<ri:page ri:space-key="{key}" ri:content-title="{title.format(key)}" />'
        link = f"<ac:link>{page}</ac:link>"
        return self.chance.choice(
            (
                f"<p>as in {link}</p>",
                f"<h2>{link}</h2>",
                '<ac:structured-macro ac:name="include"><ac:parameter ac:name="">'
                f"{link}</ac:parameter></ac:structured-macro>",
            )
        )

    def _page(
        self,
        space: str,
        title: str,
        parent: str | None,
        *,
        blog: bool = False,
        shows: str | None = None,
    ) -> str:
        wiki, by = self.wiki, self.random.choice(list(self.people))
        words = f"<p>words of {title}</p>{self._names_one_apart()}"
        body = f"{words}{FACTS.format(words)}{shows or self._shows()}"
        # One in two had another title before, with its own in it.
        once = len(self.pages) % 2 == 0
        page = (wiki.blog if blog else wiki.page)(
            *(space, f"{title} once" if once else title, body),
            by=by,
            **({} if blog else {"parent": parent}),
        )
        if once:
            wiki.edit(page, body, title=title, by=by)
        here = self.pages[page] = Where(space, parent, title, once=once)
        if self.random.random() < 0.6:
            wiki.label(page, "decision")
        for number in range(self.random.randint(0, 2)):
            more = f"<p>more of {title} {number}</p>{shows or self._shows()}"
            more += self._names_one_apart()
            wiki.edit(page, more, by=by)
        for mode, share in (("view", 0.4), ("edit", 0.2)):
            if self.random.random() < share:
                holders = self._holders() or [f"user:{by}"]
                wiki.restrict(page, mode, *holders)
                setattr(here, mode, holders)
        for number in range(self.random.randint(0, 2)):
            name = f"{title}, {number}.txt"
            here.files.append(wiki.attach(page, name, f"inside {title}".encode()))
        if self.random.random() < 0.6:
            said = f"<p>said of {title}</p>{self._shows()}{self._names_one_apart()}"
            here.comments.append(wiki.comment(page, said, by=by))
        return page

    def _shows(self) -> str:
        """Another page, by its title or with its words: to who may not read it, neither."""
        if not self.pages or self.random.random() < 0.4:
            return ""
        id = self.random.choice(list(self.pages))
        other = self.pages[id]
        named = f"{other.title} once" if other.once and len(self.pages) % 3 == 0 else other.title
        page = f'<ri:page ri:space-key="{self.keys[other.space]}" ri:content-title="{named}" />'
        macro = '<ac:structured-macro ac:name="{}"><ac:parameter ac:name="">{}</ac:parameter>{}'
        listed = '<ac:structured-macro ac:name="{}"><ac:parameter ac:name="cql">{}</ac:parameter>{}'
        asked = "label = &quot;decision&quot;"
        if self.random.random() < 0.4:
            asked += f" and space = &quot;{self.keys[other.space]}&quot;"
        return self.random.choice(
            (
                f"<p>as in <ac:link>{page}</ac:link></p>",
                f'<p>as in <a href="/pages/viewpage.action?pageId={id}">there</a></p>',
                macro.format("include", f"<ac:link>{page}</ac:link>", "</ac:structured-macro>"),
                macro.format(
                    "excerpt-include", f"<ac:link>{page}</ac:link>", "</ac:structured-macro>"
                ),
                listed.format("detailssummary", asked, "</ac:structured-macro>"),
                listed.format("contentbylabel", asked, "</ac:structured-macro>"),
            )
        )

    # The rules, read again.

    def _is(self, name: str, holder: str) -> bool:
        kind, _, value = holder.partition(":")
        if kind == "logged_in":
            return True
        if kind == "anonymous":
            return self.without_account
        if kind == "user":
            return value == name
        waiting, seen = [value], set()
        while waiting:
            group = waiting.pop()
            if group in seen or group not in self.members:
                continue
            seen.add(group)
            if name in self.members[group]:
                return True
            waiting += self.inner[group]
        return False

    def open_to_all(self, space: str) -> bool:
        everybody = ("logged_in", "anonymous") if self.without_account else ("logged_in",)
        return any(holder in everybody for holder in self.view[space])

    def path(self, page: str) -> list[Where]:
        found, at = [], page
        while at is not None:
            found.append(self.pages.get(at) or self.apart[at])
            at = found[-1].parent
        return found

    def may_name(self, name: str | None, page: str) -> bool:
        """Of what does not come, whether somebody saw its title."""
        here = self.apart[page]
        return name == here.by if here.status == "draft" else self.may_read(name, page)

    def may_read(self, name: str | None, page: str) -> bool:
        """``name``: somebody of the source, or None for a member who was never there, or was
        shut out: everybody with an account there is not them, unless the admin says so."""
        path = self.path(page)
        if name is None:
            kept = any(one.view is not None for one in path)
            space = path[0].space
            return space in self.opened and self.open_to_all(space) and not kept
        lists = [self.view[path[0].space], *(one.view for one in path if one.view is not None)]
        return all(any(self._is(name, holder) for holder in named) for named in lists)

    def may_write(self, name: str | None, page: str) -> bool:
        path = self.path(page)
        if name is None or not self.may_read(name, page):
            return False
        lists = [self.edit[path[0].space]]
        lists += [one.edit for one in path[:1] if one.edit is not None]
        return all(any(self._is(name, holder) for holder in named) for named in lists)


def invented_people(rng: random.Random, actors: dict[str, Actor]) -> dict[str, dict]:
    """The people of a wiki: some have an account here, some were shut out there, two may share
    an address."""
    people: dict[str, dict] = {}
    for name, actor in actors.items():
        if rng.random() < 0.8:
            # As people write it there.
            email = actor.email.title() if rng.random() < 0.3 else actor.email
            people[name] = {"email": email, "active": rng.random() < 0.9}
            people[name]["barred"] = rng.random() < 0.1
    people["ghost"] = {"email": "ghost@example.com"}
    people["late"] = {"email": "late@example.com"}
    people["nameless"] = {"email": None}
    if rng.random() < 0.3 and "vera" in people:
        people["twin"] = {"email": people["vera"]["email"]}
    return people


def known_as(people: dict[str, dict], email: str) -> str | None:
    """Who somebody with this address was there, when it can be told."""
    same = [
        name
        for name, facts in people.items()
        if facts["email"] and facts["email"].lower() == email
        if facts.get("active", True) and not facts.get("barred")
    ]
    return same[0] if len(same) == 1 else None


async def readers_of(db, user_ids: list[uuid.UUID]) -> dict[uuid.UUID, set[uuid.UUID]]:
    """The pages each of these reads, by the condition everything in Syna is asked with."""
    found = {}
    for user_id in user_ids:
        principal = await principal_of_user(db, user_id)
        scope = permissions.access_scope_cte(principal)
        found[user_id] = set(
            await db.scalars(
                select(Page.id).join(
                    scope,
                    permissions.content_visible(
                        principal,
                        scope,
                        Page.project_id,
                        Page.level_rank,
                        audience_id=Page.audience_id,
                    ),
                )
            )
        )
    return found


async def brought_in(api, world, db, seed: int):
    """A wiki invented from this number and brought in by the owner or by an admin."""
    rng = random.Random(seed)
    actors = {
        "anna": world.owner,
        "aldo": world.admin,
        "bruno": world.editor,
        "vera": world.viewer,
    }
    people = invented_people(rng, actors)
    invented = Invented(seed, people)
    runner = rng.choice((world.owner, world.admin))
    levels = {space: rng.choice((0, 0, 0, 10, 20)) for space in invented.view}
    places = {
        space: {
            "name": f"Space {space}",
            "level_rank": level,
            **({"open": True} if space in invented.opened else {}),
        }
        for space, level in levels.items()
    }
    found = await bring_in(runner, world.acme, invented.wiki.zip(), places=places)
    row = await db.get_one(AtlassianImport, uuid.UUID(found["id"]))
    ids = {page: object_id(row.workspace_id, row.site, "page", page) for page in invented.pages}
    return invented, found, runner, levels, ids


CLEARANCE = {
    "owner@example.com": 100,
    "admin@example.com": 20,
    "editor@example.com": 10,
    "viewer@example.com": 0,
    "late@example.com": 0,
}


def expected(invented: Invented, levels: dict[str, int], ids: dict, actor: Actor) -> set[uuid.UUID]:
    name = known_as(invented.people, actor.email)
    return {
        ids[page]
        for page, here in invented.pages.items()
        if invented.may_read(name, page) and levels[here.space] <= CLEARANCE[actor.email]
    }


@pytest.mark.parametrize("seed", SEEDS)
async def test_everybody_reads_what_they_read_there(api, world, db, seed):
    invented, found, _, levels, ids = await brought_in(api, world, db, seed)
    actors = [world.owner, world.admin, world.editor, world.viewer]
    titles = {id: page for page, id in ids.items()}

    async def check(who: list[Actor]) -> None:
        reads = await readers_of(db, [actor.id for actor in who])
        for actor in who:
            of_wiki = {id for id in reads[actor.id] if id in titles}
            wanted = expected(invented, levels, ids, actor)
            more, less = of_wiki - wanted, wanted - of_wiki
            assert not more, (actor.email, "reads more", [titles[id] for id in more])
            assert not less, (actor.email, "reads less", [titles[id] for id in less])

    await check(actors)
    # Who joins later finds what was theirs, and the others nothing more.
    late = await api.join(
        world.owner, world.acme, "late@example.com", role="viewer", clearance_rank=0
    )
    await run_jobs()
    await check([*actors, late])
    assert found["state"] == "done"


# Read with these ids and nothing else; what leaves this server, or is of the caller alone, is
# not for here.
IDS = {"workspace_id", "project_id", "page_id", "revision_id", "attachment_id", "thread_id"}
NOT_ASKED = ("/auth/", "/google/", "/linked", "/instance", "/mcp/", "/sample-workspace")


# Wikis where the members of Acme read lists of pages with some rows, and with some left out.
@pytest.mark.parametrize("seed", [25, 29, 30, 32, 36, 39])
async def test_no_answer_holds_what_is_closed(api, world, db, seed):
    """Everybody asks every route that is read, about every page, version, comment and file of
    the import. What is of a page opens to who read it there, and to nobody else; no answer has
    a word of the others: titles, texts, comments, names of files."""
    invented, found, runner, levels, ids = await brought_in(api, world, db, seed)
    # What the import marked goes in the memory each minute: now, for the search below.
    await sweep_memory_sync.func()
    await run_jobs()
    actors = (world.owner, world.admin, world.editor, world.viewer)
    of_page: dict[str, dict[str, list[str]]] = {page: {} for page in ids}
    pages = {id: page for page, id in ids.items()}
    for name, query in {
        "revision_id": select(PageRevision.page_id, PageRevision.id),
        "attachment_id": select(ImportAsset.page_id, ImportAsset.attachment_id),
        "thread_id": select(CommentThread.target_id, CommentThread.id),
    }.items():
        for page_id, id in await db.execute(query):
            if page_id in pages:
                of_page[pages[page_id]].setdefault(name, []).append(str(id))
    # The lists of pages, and their rows: for who reads the page they are in.
    lists = {
        page.id: page.parent_id
        for page in await db.scalars(select(Page).where(Page.kind == PageKind.DATABASE))
    }
    assert lists
    assert {id for actor in actors for id in expected(invented, levels, ids, actor)} & set(
        lists.values()
    )
    assert set(lists.values()) <= pages.keys()
    rows = list(await db.scalars(select(Page).where(Page.kind == PageKind.ROW)))
    assert rows
    projects = list(await db.scalars(select(Page.project_id).where(Page.id.in_(pages)).distinct()))
    routes = [
        (route, set(re.findall(r"\{(\w+)", route.path)))
        for route in api_routes()
        if route.method == "GET" and not route.path.startswith(NOT_ASKED)
    ]
    routes = [(route, names) for route, names in routes if names <= IDS]
    searched = 0
    for actor in actors:
        reads = expected(invented, levels, ids, actor)
        closed = {invented.pages[page].title for page, id in ids.items() if id not in reads}
        name = known_as(invented.people, actor.email)
        closed |= {
            one.title for page, one in invented.apart.items() if not invented.may_name(name, page)
        }
        answers: list[tuple[str, int, str]] = []

        async def ask(url: str, actor=actor, answers=answers, **params) -> int:
            response = await actor.client.get(url, params=params)
            assert response.status_code < 500, (url, response.text)
            answers.append((url, response.status_code, response.text))
            return response.status_code

        for route, names in routes:
            fresh_limits()
            everywhere = {"workspace_id": world.acme, "q": "words"}
            if "project_id" in names:
                for project in projects:
                    await ask(route.url({"project_id": str(project)}), **everywhere)
            elif not names & {"page_id", "revision_id", "attachment_id", "thread_id"}:
                about = [{}]
                if route.path.startswith("/comment-threads"):
                    about = [{"target_type": "page", "target_id": str(id)} for id in pages]
                for more in about:
                    await ask(route.url({"workspace_id": world.acme}), **everywhere, **more)
            else:
                # Of one page: with each of what it has, and what is there opens to its readers.
                (inner,) = names - {"page_id"} or {"page_id"}
                for page, page_id in ids.items():
                    for id in of_page[page].get(inner, []) if inner != "page_id" else [page_id]:
                        status = await ask(route.url({"page_id": str(page_id), inner: str(id)}))
                        if page_id not in reads:
                            # 422: it asks for more than an id, whatever this one is of.
                            assert status in (403, 404, 422), (actor.email, route.path, page)
                        elif route.path in OPEN:
                            assert status == 200, (actor.email, route.path, page)
        for list_id, page_id in lists.items():
            wanted = 200 if page_id in reads else 404
            assert await ask(f"/databases/{list_id}") == wanted, (actor.email, page_id)
            url = f"/databases/{list_id}/query"
            response = await actor.client.post(url, json={})
            assert response.status_code == wanted, (actor.email, page_id)
            answers.append((url, response.status_code, response.text))
        for row in rows:
            wanted = 200 if lists[row.parent_id] in reads else 404
            assert await ask(f"/pages/{row.id}") == wanted, (actor.email, row.title)
        for page, page_id in ids.items():
            title = invented.pages[page].title
            status = await ask("/search", q=f'"{title}"', limit=50)
            there = str(page_id) in answers.pop()[2]
            assert status == 200
            assert not there or page_id in reads, (actor.email, "finds", title)
            searched += there
        # The people of the backup are only there until it is brought in.
        for tail, told in (("", 200), ("/people", 409), ("/report", 200), ("/report/totals", 200)):
            status = await ask(f"/atlassian-imports/{found['id']}{tail}")
            assert status == (told if actor is runner else 404), tail
        for url, status, text in answers:
            told = {title for title in closed if title in text}
            assert not told, (actor.email, url, status, told)
    assert searched


async def test_a_space_opened_here_tells_nothing_of_one_that_is_not(world, db):
    """Everybody there read both; here who was never there reads only the one the admin opened,
    and in it neither the title nor the words of a page of the other."""
    wiki = FakeConfluence()
    wiki.user("anna", email="owner@example.com")
    hall, house = wiki.space("HALL", view=["logged_in"]), wiki.space("HOUSE", view=["logged_in"])
    facts = (
        '<ac:structured-macro ac:name="details"><ac:rich-text-body><table><tbody><tr>'
        "<th>Price</th><td>millions</td></tr></tbody></table></ac:rich-text-body>"
        "</ac:structured-macro>"
    )
    kept = wiki.page(house, "Takeover", f"<p>the sale</p>{facts}", by="anna")
    wiki.label(kept, "decision")
    page = '<ri:page ri:space-key="HOUSE" ri:content-title="Takeover" />'
    shows = {
        "link": f"<p><ac:link>{page}</ac:link></p>",
        "include": '<ac:structured-macro ac:name="include"><ac:parameter ac:name="">'
        f"<ac:link>{page}</ac:link></ac:parameter></ac:structured-macro>",
        "list": '<ac:structured-macro ac:name="detailssummary"><ac:parameter ac:name="cql">'
        "label = &quot;decision&quot;</ac:parameter></ac:structured-macro>",
    }
    for name, body in shows.items():
        wiki.page(hall, f"Hall {name}", body, by="anna")
        wiki.page(house, f"House {name}", body, by="anna")
    places = {
        hall: {"name": "Hall", "level_rank": 0, "open": True},
        house: {"name": "House", "level_rank": 0},
    }
    await bring_in(world.owner, world.acme, wiki.zip(), places=places)
    said = {}
    for page in await db.scalars(select(Page)):
        for actor in (world.owner, world.viewer):
            for tail in ("", "/content"):
                response = await actor.client.get(f"/pages/{page.id}{tail}")
                if response.status_code == 200:
                    said.setdefault(actor.email, []).append(response.text)
    told = "".join(said["viewer@example.com"])
    assert all(f"Hall {name}" in told for name in shows)
    for word in ("Takeover", "the sale", "millions", "House"):
        assert word not in told, word
        assert word in "".join(said["owner@example.com"])


# What every reader of a page may ask about it.
OPEN = {
    "/pages/{page_id}",
    "/pages/{page_id}/content",
    "/pages/{page_id}/children",
    "/pages/{page_id}/references",
    "/pages/{page_id}/revisions",
    "/pages/{page_id}/revisions/{revision_id}",
    "/attachments/{attachment_id}",
    "/attachments/{attachment_id}/content",
    "/comment-threads/{thread_id}",
}


@pytest.mark.parametrize("seed", range(20, 26))
async def test_who_writes_wrote_there(api, world, db, seed):
    """Nobody but the admins of the workspace changes what they could not change there. A page
    only some could change is locked, and who could change its space may take the lock off."""
    invented, _, _, levels, ids = await brought_in(api, world, db, seed)
    for actor in (world.editor, world.viewer):
        name = known_as(invented.people, actor.email)
        for page_id in expected(invented, levels, ids, actor):
            page = next(page for page, id in ids.items() if id == page_id)
            response = await actor.client.patch(f"/pages/{page_id}", json={"title": "Changed"})
            wrote = invented.may_write(name, page)
            if response.is_success:
                assert wrote, (actor.email, page)
            elif wrote:
                # Said in the report: Syna has one lock for everybody.
                assert invented.pages[page].edit is not None, (actor.email, page, response.text)


async def test_the_invented_wikis_hold_every_case():
    """What the other tests check happens in them: they would pass on empty wikis."""
    actors = {
        name: Actor(None, uuid.uuid4(), email)
        for name, email in (
            ("anna", "owner@example.com"),
            ("aldo", "admin@example.com"),
            ("bruno", "editor@example.com"),
            ("vera", "viewer@example.com"),
        )
    }
    seen: dict[str, int] = {}
    for seed in SEEDS:
        people = invented_people(random.Random(seed), actors)
        wiki = Invented(seed, people)
        for page, here in wiki.pages.items():
            path = wiki.path(page)
            readers = {name for name in people if wiki.may_read(name, page)}
            above = {name for name in people if here.parent and wiki.may_read(name, here.parent)}
            kept = sum(one.view is not None for one in path)
            for case, happens in {
                "read": readers,
                "read by nobody": not readers,
                "open there": wiki.open_to_all(here.space) and not kept,
                "opened here": wiki.may_read(None, page),
                "opened in vain": here.space in wiki.opened and not wiki.open_to_all(here.space),
                "anonymous and closed": wiki.view[here.space] == ["anonymous"]
                and not wiki.without_account,
                "kept twice": kept > 1,
                "narrower than above": here.parent and readers and readers < above,
                "not by the owner": known_as(people, "owner@example.com") not in readers,
                "by the owner": known_as(people, "owner@example.com") in readers,
            }.items():
                seen[case] = seen.get(case, 0) + bool(happens)
    assert all(count >= 5 for count in seen.values()), seen
