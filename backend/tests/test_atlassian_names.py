"""The name of a page or of a file that not everybody may open is no word of another page.

Every macro the import knows is tried with a closed page named in it, one added later too, and so
is every other way a text of Confluence has to point to one: in a page, in its history, in a
comment, in a template and in the values of a list of pages. The name is then looked for in all
that the import would write, the report included.

So it is for what does not come because it is a draft, in the trash or of a status nobody knows:
its author alone saw the title of a draft, and who could open a page before it was deleted that
of one in the trash.
"""

import io
import itertools
import unicodedata
import uuid
import zipfile
from dataclasses import dataclass, replace
from urllib.parse import quote

import pytest

from syna.atlassian_import.confluence.backup import open_backup
from syna.atlassian_import.confluence.plan import Context, PagePlan, Wiki, plan, plan_template
from syna.atlassian_import.confluence.reports import without_names
from syna.atlassian_import.text.macros import MACROS
from syna.config import get_settings
from syna.pages import document

from .atlassian_support import FakeConfluence, Ref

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
        "as a post": f"<p>{link.replace('<ri:page', '<ri:blog-post')}</p>",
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


# What writers called it themselves, which who reads their page read there too.
TYPED = ("labelled", "with words", "by id", "pasted")


@dataclass(frozen=True)
class Apart:
    """How a page that does not come is written: every one of them is for anna alone, or for
    nobody."""

    status: str
    by: str | None = "anna"
    # Who reads its space, and who it is kept for: by itself, or by the page above.
    space: str = "logged_in"
    kept: str | None = None
    above: str | None = None
    # As the class older versions had for drafts, that says no space.
    old: bool = False
    # What it is on, or in, that the backup does not have; or the page it is changes to.
    without: str | None = None


APART = {
    "a draft": Apart("draft"),
    "a draft of nobody": Apart("draft", by=None),
    "a draft of a closed space": Apart("draft", by="vera", space="user:anna"),
    "a draft of long ago": Apart("draft", old=True),
    "in the trash of a closed space": Apart("deleted", space="user:anna"),
    "in the trash, closed": Apart("deleted", kept="user:anna"),
    "in the trash, under one that is closed": Apart("deleted", above="user:anna"),
    "in the trash, of nobody here": Apart("deleted", kept="user:gone"),
    "of a status not known": Apart("embargoed", kept="user:anna"),
    "changes to a page": Apart("draft", without="originalVersion"),
    "in the trash, under one that is not there": Apart("deleted", without="parent"),
    "of a space that is not there": Apart("current", without="space"),
    "a version of a page that is not there": Apart("current", without="originalVersion"),
}


def tried(page_id: str, apart: Apart | None) -> dict[str, str]:
    """The ways to point to a page that say no words of a writer. What somebody has not published
    of a page has no history of its own."""
    changes = apart is not None and apart.status == "draft" and apart.without
    return {
        name: body
        for name, body in ways(page_id).items()
        if not (apart and name in TYPED) and not (changes and name.endswith("of then"))
    }


def wiki_of(
    tmp_path,
    reader: str,
    bodies: dict[str, str],
    apart: Apart | None = None,
    word: str | None = None,
) -> tuple[Wiki, dict[str, str]]:
    """``reader``: the only one who reads the page the others name; or how that page is written
    when it does not come. ``word``: what stands for "Takeover" in every name."""
    fake = FakeConfluence()
    fake.user("anna", email="owner@example.com")
    fake.user("vera", email="viewer@example.com")
    fake.user("gone", email=None)
    dev = fake.space("DEV", view=["user:anna", "user:vera"])
    shut = fake.space("SHUT", view=[apart.space if apart else reader])
    author = apart.by if apart else "anna"
    closed = fake.page(shut, BEFORE, "<p>a sale?</p>", by=author)
    fake.edit(closed, "<p>the sale</p>", title=TITLE, by="anna")
    for name in (FILE, FILE.replace(".xlsx", ".png")):
        fake.attach(closed, name, b"millions", by="anna")
    near = fake.page(dev, NEAR, "<p>near</p>", by=author)
    if apart is None:
        fake.restrict(near, "view", reader)
    for page, space in ((closed, shut), (near, dev)) if apart else ():
        put_apart(fake, page, space, apart)
    bodies = bodies or tried(closed, apart)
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
    for number, body in enumerate(tried(closed, apart).values()):
        row += f"<tr><th>Way {number}</th><td>{body}</td></tr>"
        row += f"<tr><th><ac:link>{PAGE}</ac:link> {number}</th><td>x</td></tr>"
    listed = fake.page(
        dev, "Facts", f"{macro('details', rich(f'<table>{row}</table>'))}", by="anna"
    )
    fake.label(listed, "decision")
    ids["a list"] = fake.page(
        dev, "List", macro("detailssummary", cql="label = &quot;decision&quot;"), by="anna"
    )
    site = fake.zip() if word is None else spelled(fake.zip(), word)
    backup = open_backup(io.BytesIO(site), tmp_path / "index")
    context = Context(
        uuid.uuid4(),
        "wiki.example.com",
        {space.id: 0 for space in backup.spaces()},
        by_address={f"{name}@example.com": uuid.uuid4() for name in ("owner", "viewer")},
    )
    return Wiki(backup, context), ids


def spelled(site: bytes, word: str) -> bytes:
    """The same backup with another word in every name, also where an address has it."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(site)) as one, zipfile.ZipFile(out, "w") as other:
        for entry in one.namelist():
            text = one.read(entry)
            if entry.endswith(".xml"):
                for space in ("+", "%20"):
                    text = text.replace(f"{space}Takeover".encode(), (space + quote(word)).encode())
                text = text.replace(b"Takeover", word.encode())
                text = text.replace(b"takeover", word.lower().encode())
            other.writestr(entry, text)
    return out.getvalue()


def put_apart(fake: FakeConfluence, page: str, space: str, apart: Apart) -> None:
    written = fake.find(page)
    if apart.above:
        above = fake.page(space, "Above", "<p>closed</p>", by="vera")
        fake.restrict(above, "view", apart.above)
        written.fields["parent"] = Ref("Page", above)
    # One in a space that others read is kept for who reads that space.
    kept = apart.kept or (apart.space if apart.space != "logged_in" else None)
    if kept and apart.status != "draft":
        fake.restrict(page, "view", kept)
    if apart.without:
        there = apart.status == "draft"
        other = fake.page(space, "Published", by="vera") if there else "987654"
        kind = "Space" if apart.without == "space" else "Page"
        written.fields[apart.without] = Ref(kind, other)
    written.fields["contentStatus"] = apart.status
    if apart.old:
        written.cls = "Draft"
        del written.fields["space"]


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


# Letters that are two, or others, once capitals and small ones are made alike; an accent that is a
# character of its own; the i of Turkish.
WORDS = ["Größe", "Stra\u00dfenplan", "O\ufb03ce", "Caffe\u0301", "\u0130zin", "\u0149ame", "È ora"]


@pytest.mark.parametrize("word", WORDS)
def test_nor_when_its_letters_are_not_those_of_english(tmp_path, word):
    (tmp_path / "all").mkdir()
    (tmp_path / "one").mkdir()

    def said(one: object) -> bool:
        text = repr(one).casefold()
        return any(name.casefold() in text for name in (word, quote(word)))

    everybody, ids = wiki_of(tmp_path / "all", "logged_in", {}, word=word)
    assert sum(said(plan(everybody, id)) for id in ids.values()) > 10
    wiki, ids = wiki_of(tmp_path / "one", "user:anna", {}, word=word)
    wrong = [name for name, id in ids.items() if said(plan(wiki, id))]
    assert not wrong, wrong


def test_a_name_is_found_however_it_is_written():
    """Of every letter there is: small, capital, with its accent apart, as an address has it."""
    wrong = []
    for number in range(0x21, 0x30000):
        letter = chr(number)
        if unicodedata.category(letter)[0] not in "LN":
            continue
        ways = {letter, letter.lower(), letter.upper(), letter.casefold(), quote(letter, safe="")}
        ways |= {unicodedata.normalize(form, letter) for form in ("NFC", "NFD", "NFKC", "NFKD")}
        # Those with one way alone, as most of Chinese, are many: some of them.
        if len(ways) == 2 and number % 50:
            continue
        text = " ".join(f"(ab{way}cd)" for way in ways)
        left, count = without_names(text, [f"ab{letter}cd"], "*")
        if count != len(ways) or left != " ".join(["(*)"] * count):
            wrong.append((hex(number), left))
    assert wrong == []
    for text, name in (("Größen", "größe"), ("naïve", "naive"), ("cafés", "café"), ("a%2", "b")):
        assert without_names(text, [name], "*") == (text, 0)
    assert without_names("of Größe, ok", ["größe"], "*") == ("of *, ok", 1)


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
    mentions = {
        "link",
        "alone",
        "as a post",
        "labelled",
        "bold",
        "code",
        "list",
        "cell",
        "quote",
        "task",
    }
    assert silent <= mentions | {"in a panel", "in a table of facts", "by address"}
    assert plan(wiki, ids["a list"]).reports[0].unsaid == 0


# The macros take their time: with one of each way to know who may.
MACROS_WITH = ("a draft", "a draft of long ago", "in the trash, under one that is closed")


@pytest.mark.parametrize(
    ("what", "how"), [*(("ways", how) for how in APART), *(("macros", how) for how in MACROS_WITH)]
)
def test_no_text_says_the_name_of_what_does_not_come_to_who_could_not_open_it(tmp_path, what, how):
    wiki, ids = wiki_of(tmp_path, "", macros() if what == "macros" else {}, APART[how])
    wrong = [name for name, id in ids.items() if told(plan(wiki, id))]
    assert not wrong, wrong
    space = next(one.id for one in wiki.spaces.values() if one.key == "DEV")
    forms = [one for one in wiki.backup.templates() if told(plan_template(wiki, space, one))]
    assert not forms, [one.name for one in forms]
    (listed,) = plan(wiki, ids["a list"]).reports
    assert listed.rows
    assert listed.unsaid
    said = [one for id in ids.values() for one in plan(wiki, id).outcomes if one.kind == "link"]
    assert any(one.code == "link.hidden_from_some" and one.missing for one in said)


def test_a_reader_is_not_told_which_of_them_it_is(tmp_path):
    """A draft, one in the trash and a page that is only closed: a text says the same of each."""
    said = {}
    for how, apart in {"closed": None, **APART}.items():
        (tmp_path / how).mkdir()
        wiki, ids = wiki_of(tmp_path / how, "user:gone", {}, apart)
        said[how] = {
            name: plan(wiki, id).page["content_text"]
            for name, id in ids.items()
            if name not in TYPED and name != "a list"
        }
    closed = said.pop("closed")
    for how, texts in said.items():
        assert texts == {name: closed[name] for name in texts}, how


@pytest.mark.parametrize("status", ["deleted", "embargoed"])
def test_the_name_of_a_deleted_page_stays_for_who_could_read_it(tmp_path, status):
    wiki, ids = wiki_of(tmp_path, "", {}, Apart(status))
    silent = [name for name, id in ids.items() if not told(plan(wiki, id).page["content_json"])]
    # Under a picture nobody was shown the title there either.
    assert silent == ["under a picture", "a list"]
    outcomes = [one for id in ids.values() for one in plan(wiki, id).outcomes]
    assert not [one for one in outcomes if one.code == "link.hidden_from_some"]


SAID = "as Quiet Takeover says"


@pytest.mark.parametrize("words", [SAID, TITLE, "the plan"])
@pytest.mark.parametrize("heading", [False, True])
def test_the_words_of_a_writer_stay_and_go_nowhere(tmp_path, words, heading):
    """Who read the page read them there. The address is another matter: it has the title."""
    fake = FakeConfluence()
    fake.user("anna", email="owner@example.com")
    fake.user("vera", email="viewer@example.com")
    dev = fake.space("DEV", view=["user:anna", "user:vera"])
    draft = fake.page(dev, TITLE, "<p>hush</p>", by="anna", status="draft")
    named = f'<ri:page ri:content-title="{TITLE}" />'
    typed = f"<ac:plain-text-link-body><![CDATA[{words}]]></ac:plain-text-link-body>"
    tag = "h2" if heading else "p"
    whole = f"https://wiki.example.com/spaces/DEV/pages/{draft}/Quiet+Takeover"
    links = (f"<ac:link>{named}{typed}</ac:link>", f'<a href="{whole}">{words}</a>')
    page = fake.page(dev, "Links", "".join(f"<{tag}>{one}</{tag}>" for one in links), by="anna")
    old = fake.page(dev, "Old", f"[{words}|{TITLE}]", by="anna", wiki=True)
    wiki = opened(fake, tmp_path)
    for id, times in ((page, 2), (old, 1)):
        made = plan(wiki, id)
        assert made.page["content_text"].split("\n") == [words] * times
        assert not goes_to(made.page["content_json"])
        gone = [one for one in made.outcomes if one.kind == "link"]
        assert [(one.code, one.missing) for one in gone] == [("link.not_found", True)] * times


def opened(fake: FakeConfluence, tmp_path) -> Wiki:
    backup = open_backup(io.BytesIO(fake.zip()), tmp_path / "index")
    context = Context(
        uuid.uuid4(),
        "wiki.example.com",
        {space.id: 0 for space in backup.spaces()},
        by_address={f"{name}@example.com": uuid.uuid4() for name in ("owner", "viewer")},
    )
    return Wiki(backup, context)


@pytest.mark.parametrize("reader", ["user:anna", "user:gone", "logged_in"])
def test_a_title_only_a_deleted_version_had_is_of_the_page(tmp_path, reader):
    """It is told to who may open the page, as one of an earlier version that is there."""
    link = f"<ac:link>{PAGE.replace(TITLE, BEFORE)}</ac:link>"
    body = (
        f"<h2>{link}</h2><p>see {link}</p>{macro('include', page=link)}{macro('gadget', page=link)}"
    )
    fake = FakeConfluence()
    fake.user("anna", email="owner@example.com")
    fake.user("vera", email="viewer@example.com")
    fake.user("gone", email=None)
    dev, shut = fake.space("DEV", view=["logged_in"]), fake.space("SHUT", view=["logged_in"])
    named = fake.page(shut, BEFORE, "<p>a sale?</p>", by="anna")
    for title in ("Quiet Matter", TITLE):
        before = fake.edit(named, "<p>the sale</p>", title=title, by="anna")
        if title == "Quiet Matter":
            fake.find(before).fields["contentStatus"] = "deleted"
    if reader != "logged_in":
        fake.restrict(named, "view", reader)
    page = fake.page(dev, "Names it", body, by="anna")
    fake.edit(page, f"<p>again</p>{body}", by="anna")
    fake.comment(page, body, by="anna")
    wiki = opened(fake, tmp_path)
    assert told(plan(wiki, page)) == (reader == "logged_in")


def test_a_link_goes_to_the_page_that_is_there(tmp_path):
    """Of several with one title the current one; else it is told when any of them may be."""
    fake = FakeConfluence()
    fake.user("anna", email="owner@example.com")
    fake.user("vera", email="viewer@example.com")
    dev = fake.space("DEV", view=["user:anna", "user:vera"])
    fake.page(dev, "Budget", by="anna", status="draft")
    here = fake.page(dev, "Budget", by="anna")
    fake.page(dev, "Budget", by="anna", draft_of=here)
    fake.blog(dev, "Party", by="anna", status="draft")
    fake.page(dev, "Party", by="anna", status="deleted")
    fake.blog(dev, "Rumour", by="anna", status="draft")
    renamed = fake.page(dev, "Offer", by="anna")
    fake.edit(renamed, title="Contract", by="anna")
    fake.page(dev, "Offer", by="anna", status="draft")

    def link(title: str) -> str:
        return f'<p><ac:link><ri:page ri:content-title="{title}" /></ac:link></p>'

    names = ("Budget", "Party", "Rumour", "Offer", "Never")
    page = fake.page(dev, "Links", "".join(map(link, names)), by="anna")
    # Of who wrote the draft, for nobody else.
    own = fake.page(dev, "Mine", link("Rumour"), by="anna")
    fake.restrict(own, "view", "user:anna")
    wiki = opened(fake, tmp_path)
    found = plan(wiki, page).page
    assert goes_to(found["content_json"]) == {f"/pages/{wiki.context.id_of('page', here)}"}
    said = found["content_text"].split("\n")
    assert [one for one in said if one] == [
        "Party",
        "(a page not everybody here can open)",
        "Offer",
        "Never",
    ]
    assert plan(wiki, own).page["content_text"] == "Rumour"
