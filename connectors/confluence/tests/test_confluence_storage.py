import pytest
from syna_connector_confluence.storage import account_ids, storage_to_markdown

SITE = "https://acme.atlassian.net"


def convert(storage: str, **names: str) -> str:
    return storage_to_markdown(storage, site=SITE, names=names)


def macro(name: str, *parts: str) -> str:
    return f'<ac:structured-macro ac:name="{name}">{"".join(parts)}</ac:structured-macro>'


def param(name: str, value: str) -> str:
    return f'<ac:parameter ac:name="{name}">{value}</ac:parameter>'


def rich(content: str) -> str:
    return f"<ac:rich-text-body>{content}</ac:rich-text-body>"


def code(content: str) -> str:
    return f"<ac:plain-text-body><![CDATA[{content}]]></ac:plain-text-body>"


CASES = [
    pytest.param("<p>Plain words.</p>", "Plain words.", id="paragraph"),
    pytest.param(
        "<h1>Title</h1><p>First.</p><h3>Sub</h3><p>Second.</p>",
        "# Title\n\nFirst.\n\n### Sub\n\nSecond.",
        id="headings",
    ),
    pytest.param(
        "<p>A <strong>bold</strong>, <em>italic</em>, <s>gone</s> and <code>x = 1</code> "
        "line<br />and the next</p>",
        "A **bold**, *italic*, ~~gone~~ and `x = 1` line  \nand the next",
        id="marks-and-line-break",
    ),
    pytest.param(
        "<p>Pad<strong> bold </strong>ded</p>", "Pad **bold** ded", id="marks-hug-their-text"
    ),
    pytest.param(
        "<ul><li>One</li><li>Two<ul><li>Nested</li></ul></li></ul>"
        "<ol><li><p>First</p></li><li>Second</li></ol>",
        "- One\n- Two\n  - Nested\n\n1. First\n2. Second",
        id="lists",
    ),
    pytest.param(
        '<ol start="4"><li>Fourth</li><li>Fifth</li></ol>', "4. Fourth\n5. Fifth", id="list-start"
    ),
    pytest.param(
        "<table><tbody><tr><th>Name</th><th>Role</th></tr>"
        "<tr><td>Ada</td><td>a | b</td></tr><tr><td>Grace</td></tr></tbody></table>",
        "| Name | Role |\n| --- | --- |\n| Ada | a \\| b |\n| Grace |  |",
        id="table-with-header-and-short-row",
    ),
    pytest.param(
        "<table><tbody><tr><td><p>One</p><p>Two</p></td><td>x<br />y</td></tr></tbody></table>",
        "| One Two | x y |\n| --- | --- |",
        id="table-cells-are-flattened",
    ),
    pytest.param("<table></table>", "", id="empty-table"),
    pytest.param(
        macro("code", param("language", "python"), code('print("<hi>")\nx = 1')),
        '```python\nprint("<hi>")\nx = 1\n```',
        id="code-macro",
    ),
    pytest.param(
        macro("noformat", code("a ``` b")), "````\na ``` b\n````", id="fence-grows-with-content"
    ),
    pytest.param("<pre>raw  text\nline 2</pre>", "```\nraw  text\nline 2\n```", id="pre"),
    pytest.param(
        macro("info", rich("<p>Careful</p>")), "> **Info**\n>\n> Careful", id="info-panel"
    ),
    pytest.param(
        macro("panel", param("title", "Heads up"), rich("<p>Body</p>")),
        "> **Heads up**\n>\n> Body",
        id="titled-panel",
    ),
    pytest.param(
        macro("expand", param("title", "More"), rich("<p>Hidden</p>")),
        "**More**\n\nHidden",
        id="expand",
    ),
    pytest.param("<blockquote><p>Said</p></blockquote>", "> Said", id="blockquote"),
    pytest.param(
        "<ac:task-list><ac:task><ac:task-status>complete</ac:task-status>"
        "<ac:task-body>Done it</ac:task-body></ac:task><ac:task>"
        "<ac:task-status>incomplete</ac:task-status><ac:task-body>Todo</ac:task-body></ac:task>"
        "</ac:task-list>",
        "- [x] Done it\n- [ ] Todo",
        id="tasks",
    ),
    pytest.param(
        '<p>Ping <ac:link><ri:user ri:account-id="abc"/></ac:link> and '
        '<ac:link><ri:user ri:account-id="gone"/></ac:link></p>',
        "Ping @Ada and @someone",
        id="mentions",
    ),
    pytest.param(
        '<p>See <ac:link><ri:page ri:content-title="Runbook"/></ac:link>, '
        '<ac:link><ri:page ri:content-title="Runbook"/><ac:link-body>the guide</ac:link-body>'
        '</ac:link> and <ac:link><ri:attachment ri:filename="plan.pdf"/></ac:link>.</p>',
        "See Runbook, the guide and plan.pdf.",
        id="links-to-content-keep-their-label",
    ),
    pytest.param(
        '<p><a href="https://example.com/x?a=1&amp;b=2">out</a> <a href="/wiki/spaces/D">in</a> '
        '<a href="#top">top</a> <ac:link><ri:url ri:value="https://example.com/"/>'
        "<ac:plain-text-link-body><![CDATA[site]]></ac:plain-text-link-body></ac:link></p>",
        "[out](https://example.com/x?a=1&b=2) [in](https://acme.atlassian.net/wiki/spaces/D) "
        "top [site](https://example.com/)",
        id="links",
    ),
    pytest.param(
        '<ac:image ac:alt="chart"><ri:attachment ri:filename="c.png"/></ac:image> '
        '<ac:image><ri:attachment ri:filename="d.png"/></ac:image> '
        '<ac:image><ri:url ri:value="https://example.com/i.png"/></ac:image>',
        "_[Image: chart]_ _[Image: d.png]_ ![](https://example.com/i.png)",
        id="images",
    ),
    pytest.param(
        '<p>Mood <ac:emoticon ac:name="smile" ac:emoji-fallback="🙂"/> '
        '<ac:emoticon ac:name="blue-star"/> <time datetime="2026-03-01"/></p>',
        "Mood 🙂 :blue-star: 2026-03-01",
        id="emoticons-and-dates",
    ),
    pytest.param(
        "<p>Status " + macro("status", param("title", "DONE"), param("colour", "Green")) + "</p>",
        "Status [DONE]",
        id="status-lozenge",
    ),
    pytest.param(
        "<p>Fixes " + macro("jira", param("key", "OPS-7")) + "</p>",
        "Fixes Jira issue OPS-7",
        id="jira-macro",
    ),
    pytest.param(
        macro("toc") + macro("children") + "<p>After.</p>", "After.", id="navigation-macros-vanish"
    ),
    pytest.param(
        macro("drawio", param("diagramName", "flow")),
        "_[drawio macro]_",
        id="macro-without-text-leaves-a-placeholder",
    ),
    pytest.param(
        macro("unknown-box", rich("<p>Still readable</p>")),
        "Still readable",
        id="unknown-macro-keeps-its-body",
    ),
    pytest.param(
        macro("html", code("<b>x</b>")), "```\n<b>x</b>\n```", id="unknown-code-like-macro"
    ),
    pytest.param(
        "<ac:layout><ac:layout-section><ac:layout-cell><p>Left</p></ac:layout-cell>"
        "<ac:layout-cell><p>Right</p></ac:layout-cell></ac:layout-section></ac:layout>",
        "Left\n\nRight",
        id="layouts",
    ),
    pytest.param(
        '<ac:adf-extension><ac:adf-node type="panel"><ac:adf-attribute key="panel-type">'
        "note</ac:adf-attribute><ac:adf-content><p>Pay attention</p></ac:adf-content>"
        "</ac:adf-node><ac:adf-fallback><div class='panel'><p>Pay attention</p></div>"
        "</ac:adf-fallback></ac:adf-extension>",
        "> **Note**\n>\n> Pay attention",
        id="new-editor-panel-without-its-fallback",
    ),
    pytest.param(
        '<p>Marked <ac:inline-comment-marker ac:ref="x">passage</ac:inline-comment-marker>'
        "<ac:placeholder>Type here</ac:placeholder>.</p>",
        "Marked passage.",
        id="inline-comment-markers-and-placeholders",
    ),
    pytest.param("<p>a&nbsp;b &amp; c &lt;d&gt;</p>", "a b & c <d>", id="entities"),
    pytest.param("<p>Unclosed <strong>bold", "Unclosed **bold**", id="unclosed-tags"),
    pytest.param("<p>Stray</em> end</p>", "Stray end", id="stray-end-tag"),
    pytest.param("  \n ", "", id="blank"),
    pytest.param("", "", id="empty"),
]


@pytest.mark.parametrize(("storage", "expected"), CASES)
def test_storage_becomes_markdown(storage, expected):
    assert convert(storage, abc="Ada") == expected


def test_mentions_use_the_names_given():
    storage = '<p><ac:link><ri:user ri:account-id="abc"/></ac:link></p>'
    assert convert(storage, abc="Ada Lovelace") == "@Ada Lovelace"
    assert storage_to_markdown(storage) == "@someone"


def test_accounts_mentioned_are_listed():
    storage = (
        '<p><ac:link><ri:user ri:account-id="abc"/></ac:link>'
        '<ac:link><ri:user ri:account-id="def"/></ac:link>'
        '<ac:link><ri:user ri:account-id="abc"/></ac:link></p>'
    )
    assert account_ids(storage) == {"abc", "def"}
    assert account_ids("") == set()


def test_text_that_looks_like_markup_stays_text():
    assert convert("<p>&lt;script&gt;alert(1)&lt;/script&gt;</p>") == "<script>alert(1)</script>"
