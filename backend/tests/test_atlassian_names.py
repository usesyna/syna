"""The name of a page or of a file that not everybody may open is no word of another page.

Every macro the import knows is tried with a closed page named in it, one added later too, and so
is every other way a text of Confluence has to point to one: in a page, in its history, in a
comment, in a template and in the values of a list of pages. The name is then looked for in all
that the import would write, the report included.
"""

import io
import itertools
import uuid
from dataclasses import replace

import pytest

from syna.atlassian_import.confluence.backup import open_backup
from syna.atlassian_import.confluence.plan import Context, PagePlan, Wiki, plan, plan_template
from syna.atlassian_import.text.macros import MACROS
from syna.config import get_settings
from syna.pages import document

from .atlassian_support import FakeConfluence

TITLE, FILE = "Quiet Takeover", "takeover figures.xlsx"
NAMES = ("takeover",)
# What it was called once: in a version of then a link names it so, and goes nowhere.
BEFORE = "Maybe a Takeover"
PAGE = f'<ri:page ri:space-key="SHUT" ri:content-title="{TITLE}" />'
OF_PAGE = f'<ri:attachment ri:filename="{FILE}">{PAGE}</ri:attachment>'
PICTURE = OF_PAGE.replace(".xlsx", ".png")
# Those a macro names a page with, and a file. What it calls "title" is what it says of itself.
KEYS = ("", "page", "pagetitle", "pagewithexcerpt", "root", "default-parameter", "parent")
FILE_KEYS = ("", "name", "file", "filename", "attachment", "src", "url")
# The page of the same space, which wiki markup names by its title alone.
NEAR = "Near Takeover"


def macro(name: str, inside: str = "", /, **params: str) -> str:
    said = "".join(
        f'<ac:parameter ac:name="{key}">{value}</ac:parameter>' for key, value in params.items()
    )
    return f'<ac:structured-macro ac:name="{name}">{said}{inside}</ac:structured-macro>'


def rich(body: str) -> str:
    return f"<ac:rich-text-body>{body}</ac:rich-text-body>"


def ways(page_id: str) -> dict[str, str]:
    """Every way to point to the page, or to a file of it, that is not a macro."""
    link = f"<ac:link>{PAGE}</ac:link>"
    label = f"<ac:plain-text-link-body><![CDATA[{TITLE}]]></ac:plain-text-link-body>"
    picture = '<ac:image><ri:url ri:value="https://pictures.example.com/a.png" /></ac:image>'
    below = f"<ac:link-body>{picture}</ac:link-body>"
    named = f"/pages/viewpage.action?pageId={page_id}"
    whole = f"https://wiki.example.com/spaces/SHUT/pages/{page_id}/Quiet+Takeover"
    near = f'<ac:link><ri:page ri:content-title="{NEAR}" /></ac:link>'
    return {
        "link": f"<p>as in {link} there</p>",
        "near": f"<h2>{near}</h2><p>{near}</p>{macro('include', **{'': NEAR})}",
        "alone": f"<p>{link}</p>",
        "labelled": f"<p><ac:link>{PAGE}{label}</ac:link></p>",
        "heading": f"<h2>{link}</h2>",
        "bold": f"<p><strong>{link}</strong></p>",
        "code": f"<p><code>{link}</code></p>",
        "list": f"<ul><li>{link}</li></ul>",
        "cell": f"<table><tbody><tr><th>{link}</th><td>{link}</td></tr></tbody></table>",
        "quote": f"<blockquote><p>{link}</p></blockquote>",
        "task": "<ac:task-list><ac:task><ac:task-status>incomplete</ac:task-status>"
        f"<ac:task-body>{link}</ac:task-body></ac:task></ac:task-list>",
        "under a picture": f"<p><ac:link>{PAGE}{below}</ac:link></p>",
        "caption": f"<p><ac:image>{picture[10:-11]}<ac:caption><p>of {link}</p></ac:caption>"
        "</ac:image></p>",
        "caption of its own": f"<p><ac:image>{PICTURE}<ac:caption><p>of {link}</p></ac:caption>"
        "</ac:image></p>",
        "with words": f"<p><ac:link>{PAGE}<ac:plain-text-link-body><![CDATA[as {TITLE} says]]>"
        "</ac:plain-text-link-body></ac:link></p>",
        "by id": f'<p><a href="{named}">{TITLE}</a></p>',
        "by address": f'<p><a href="{whole}">here</a> <a href="/display/SHUT/Quiet+Takeover">'
        "there</a></p>",
        "title of then": link.replace(TITLE, BEFORE),
        "file of then": f"<p><ac:link>{OF_PAGE.replace(TITLE, BEFORE)}</ac:link></p>",
        # As a link. The same address written as mere words is what the author said, which who
        # reads the page read there too.
        "pasted": f'<p><a href="{whole}">{whole}</a> and <a href="{whole}">'
        f"{whole.replace('+', '%20')}</a></p>",
        "file": f"<p><ac:link>{OF_PAGE}</ac:link></p>",
        "no file": f"<p><ac:link>{OF_PAGE.replace('figures', 'plans')}</ac:link></p>",
        "picture": f"<p><ac:image>{PICTURE}</ac:image></p>",
        "in a panel": macro("panel", rich(f"<p>{link}</p>"), title="more"),
        "in a box": macro("expand", rich(f"<h3>{link}</h3>"), title="more"),
        "in a table of facts": macro(
            "details", rich(f"<table><tbody><tr><th>Of</th><td>{link}</td></tr></tbody></table>")
        ),
    }


def macros() -> dict[str, str]:
    """Each macro with a closed page, and with a file of it, in each of its parameters."""
    found = {}
    for name in (*MACROS, "no-such-macro"):
        pages = (f"<ac:link>{PAGE}</ac:link>", PAGE, f"SHUT:{TITLE}", NEAR)
        tried = [*itertools.product(KEYS, pages), *itertools.product(FILE_KEYS, (OF_PAGE,))]
        # A title alone in the parameter without a name may be any word of the macro's own.
        found[name] = "".join(
            macro(name, **{key: value}) for key, value in tried if (key, value) != ("", NEAR)
        )
    return found


def wiki_of(tmp_path, reader: str, bodies: dict[str, str]) -> tuple[Wiki, dict[str, str]]:
    """``reader``: the only one who reads the page the others name."""
    fake = FakeConfluence()
    fake.user("anna", email="owner@example.com")
    fake.user("vera", email="viewer@example.com")
    fake.user("gone", email=None)
    dev = fake.space("DEV", view=["user:anna", "user:vera"])
    shut = fake.space("SHUT", view=[reader])
    closed = fake.page(shut, BEFORE, "<p>a sale?</p>", by="anna")
    fake.edit(closed, "<p>the sale</p>", title=TITLE, by="anna")
    for name in (FILE, FILE.replace(".xlsx", ".png")):
        fake.attach(closed, name, b"millions", by="anna")
    fake.restrict(fake.page(dev, NEAR, "<p>near</p>", by="anna"), "view", reader)
    bodies = bodies or ways(closed)
    ids = {}
    for number, (name, body) in enumerate(bodies.items()):
        ids[name] = page = fake.page(dev, f"Page {number}", body, by="anna")
        # Also in what was there before, and in what is said of it.
        fake.edit(page, f"<p>again</p>{body}", by="anna")
        fake.comment(page, body, by="anna")
        # On a passage that is the link.
        named = {
            "near": NEAR,
            "title of then": BEFORE,
            "file": FILE,
            "file of then": FILE,
            "no file": FILE.replace("figures", "plans"),
            "picture": FILE.replace(".xlsx", ".png"),
        }.get(name, TITLE)
        marked = f'<ac:inline-comment-marker ac:ref="m{number}">{body}</ac:inline-comment-marker>'
        fake.edit(page, f"<p>last</p>{marked if name == 'link' else body}", by="anna")
        fake.comment(page, "<p>Why?</p>", by="anna", marker=f"m{number}", quote=f"in {named} there")
        fake.template(f"Form {number}", body, space=dev)
    row = f"<tr><th>As {PAGE}</th><td>x</td></tr>"
    for number, body in enumerate(ways(closed).values()):
        row += f"<tr><th>Way {number}</th><td>{body}</td></tr>"
        row += f"<tr><th><ac:link>{PAGE}</ac:link> {number}</th><td>x</td></tr>"
    listed = fake.page(
        dev, "Facts", f"{macro('details', rich(f'<table>{row}</table>'))}", by="anna"
    )
    fake.label(listed, "decision")
    ids["a list"] = fake.page(
        dev, "List", macro("detailssummary", cql="label = &quot;decision&quot;"), by="anna"
    )
    backup = open_backup(io.BytesIO(fake.zip()), tmp_path / "index")
    context = Context(
        uuid.uuid4(),
        "wiki.example.com",
        {space.id: 0 for space in backup.spaces()},
        by_address={f"{name}@example.com": uuid.uuid4() for name in ("owner", "viewer")},
    )
    return Wiki(backup, context), ids


def told(written: object) -> bool:
    """Whether the name is anywhere in this: its text, its stored document, its report."""
    said = repr(written).casefold()
    return any(name in said for name in NAMES)


# Read by one of those who read the others, or by nobody here: then it does not come at all.
@pytest.mark.parametrize("reader", ["user:anna", "user:gone"])
@pytest.mark.parametrize("what", ["ways", "macros"])
def test_no_text_says_the_name_of_what_not_everybody_may_open(tmp_path, reader, what):
    wiki, ids = wiki_of(tmp_path, reader, macros() if what == "macros" else {})
    wrong = [name for name, id in ids.items() if told(plan(wiki, id))]
    assert not wrong, wrong
    space = next(one.id for one in wiki.spaces.values() if one.key == "DEV")
    forms = [one for one in wiki.backup.templates() if told(plan_template(wiki, space, one))]
    assert not forms, [one.name for one in forms]
    listed = plan(wiki, ids["a list"]).reports
    assert [bool(one.rows) for one in listed] == [True]
    assert listed[0].unsaid
    # What it points to is said to be there, without which.
    hidden = [one for id in ids.values() for one in plan(wiki, id).outcomes if one.kind == "link"]
    assert any(one.code == "link.hidden_from_some" for one in hidden)


def goes_to(content: object) -> set[str]:
    """The addresses a stored text goes to, by a link, a mention or a file it shows."""
    here = get_settings().public_base_url.rstrip("/")
    found, waiting = set(), [content]
    while waiting:
        node = waiting.pop()
        if isinstance(node, list | tuple):
            waiting += node
        elif isinstance(node, dict):
            if node.get("type") == "pageMention":
                found.add(f"/pages/{node['attrs']['pageId']}")
            found |= {
                value.removeprefix(here).partition("#")[0]
                for key, value in node.items()
                if key in ("href", "url") and isinstance(value, str)
            }
            waiting += node.values()
    return found


def texts(one: PagePlan) -> list[object]:
    """What a page says now, what it said before, and what is said of it."""
    before = [document.derive(document.load(row["state"]))[1] for row in one.revisions]
    return [one.page["content_json"], *before, *(row["body"] for row in one.comments)]


def test_who_may_open_it_still_goes_there(tmp_path):
    """Not everybody is told the name, and the link is there: the text goes to all it goes to
    when everybody may open that."""
    (tmp_path / "all").mkdir()
    (tmp_path / "some").mkdir()
    everybody, ids = wiki_of(tmp_path / "all", "logged_in", {})
    some, same = wiki_of(tmp_path / "some", "user:anna", {})
    assert ids == same
    here = everybody.context.workspace_id
    some.context = replace(some.context, workspace_id=here)
    lost, nowhere = [], ("a list", "no file", "title of then", "file of then")
    for name, id in ids.items():
        there = [goes_to(text) for text in texts(plan(everybody, id))]
        assert name in nowhere or any(there), name
        # A file that is not on its page has an address all the same: nobody is told that it is
        # not there.
        lost += [
            (name, number, wanted - found)
            for number, (wanted, found) in enumerate(
                zip(there, [goes_to(text) for text in texts(plan(some, id))], strict=True)
            )
            if wanted - found
        ]
    assert not lost, lost


def test_a_name_everybody_may_read_is_there(tmp_path):
    """The same texts, for who may open what they name: the test above looks in the right place."""
    wiki, ids = wiki_of(tmp_path, "logged_in", {})
    silent = {name for name, id in ids.items() if not told(plan(wiki, id))}
    # A mention has only the id of its page.
    mentions = {"link", "alone", "labelled", "bold", "code", "list", "cell", "quote", "task"}
    assert silent <= mentions | {"in a panel", "in a table of facts", "by address"}
    assert plan(wiki, ids["a list"]).reports[0].unsaid == 0
